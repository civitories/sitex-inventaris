import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

from sitex.db import open_connection
from sitex.services.billing_service import _parse_emv_tlv, build_dynamic_qris_payload, crc16_ccitt
from tests.base import SiteXTestCase


class HighPriorityFeaturesTests(SiteXTestCase):
    def test_project_bmkg_adm4_and_daily_report_weather_autofill(self):
        uid_a = self.register_user("proj_bmkg_a", activate_days=30)
        self.register_user("proj_bmkg_b", activate_days=30)

        ca = self.app.test_client()
        self.login_client(ca, "proj_bmkg_a")
        csrf = self.get_csrf(ca, "/projects/new")

        res_new = ca.post("/projects/new", data={
            "csrf_token": csrf,
            "nama": "Proyek Gedung UNMUL",
            "lokasi": "Samarinda",
            "adm4_code": "64.72.03.1007",
            "adm4_label": "Gunung Kelua, Samarinda Ulu, Kota Samarinda, Kalimantan Timur",
        }, follow_redirects=False)
        self.assertEqual(res_new.status_code, 302)

        conn = open_connection(self.db_path)
        try:
            proj = conn.execute("SELECT id, adm4_code FROM projects WHERE owner_id=?", (uid_a,)).fetchone()
            self.assertEqual(proj["adm4_code"], "64.72.03.1007")
            pid = proj["id"]
        finally:
            conn.close()

        sample_bmkg = {
            "lokasi": {
                "adm1": "64", "adm2": "64.72", "adm3": "64.72.03", "adm4": "64.72.03.1007",
                "provinsi": "Kalimantan Timur", "kotkab": "Kota Samarinda", "kecamatan": "Samarinda Ulu", "desa": "Gunung Kelua",
            },
            "data": [{"cuaca": [[{
                "local_datetime": "2026-12-16 12:00:00",
                "t": 29, "hu": 85, "tp": 4.2, "ws": 15.0, "wd": "N", "tcc": 90,
                "vs_text": "6 km", "weather_desc": "Hujan Sedang",
            }]]}],
        }
        nowcast_xml = """<?xml version="1.0"?><rss><channel><item>
          <title>Peringatan Dini Kalimantan Timur</title>
          <description>Hujan sedang disertai kilat di Samarinda.</description>
        </item></channel></rss>"""

        def fake_get(url, params=None, headers=None, timeout=None):
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status.return_value = None
            if "api.bmkg.go.id" in url:
                resp.json.return_value = sample_bmkg
            else:
                resp.text = nowcast_xml
            return resp

        with patch("sitex.services.weather_service.requests.get", side_effect=fake_get):
            api_res = ca.get(f"/laporan/api/project-weather/{pid}")
        self.assertEqual(api_res.status_code, 200)
        j = api_res.get_json()
        self.assertTrue(j["success"])
        self.assertEqual(j["weather_option"], "Hujan Ringan")
        self.assertIn("Kalimantan Timur", j["nowcast_title"])

        # Cross-tenant isolation: user B gets 404
        cb = self.app.test_client()
        self.login_client(cb, "proj_bmkg_b")
        self.assertEqual(cb.get(f"/laporan/api/project-weather/{pid}").status_code, 404)

    def test_self_service_password_change_and_reset_token_flow(self):
        from sitex.db import seed_demo_users

        seed_demo_users(self.db_path)
        self.register_user("pw_user", password="OldPassword123!", activate_days=30)

        c1 = self.app.test_client()
        self.login_client(c1, "pw_user", password="OldPassword123!")

        # 1) Wrong current password fails
        csrf = self.get_csrf(c1, "/account/password")
        r_bad = c1.post("/account/password", data={
            "csrf_token": csrf,
            "current_password": "WrongPassword",
            "new_password": "NewPassword123!",
            "confirm_password": "NewPassword123!",
        })
        self.assertEqual(r_bad.status_code, 400)

        # 2) Valid change updates password and keeps c1 logged in
        r_ok = c1.post("/account/password", data={
            "csrf_token": csrf,
            "current_password": "OldPassword123!",
            "new_password": "NewPassword123!",
            "confirm_password": "NewPassword123!",
        }, follow_redirects=False)
        self.assertEqual(r_ok.status_code, 302)
        self.assertEqual(c1.get("/dashboard").status_code, 200)

        # 3) Admin sitex generates a single-use reset password link for pw_user
        c_admin = self.app.test_client()
        self.login_client(c_admin, "sitex", password="admin123")
        conn = open_connection(self.db_path)
        try:
            uid = conn.execute("SELECT id FROM users WHERE username='pw_user'").fetchone()["id"]
        finally:
            conn.close()

        csrf_adm = self.get_csrf(c_admin, "/users")
        res_link = c_admin.post(f"/admin/users/{uid}/reset-password-link", data={"csrf_token": csrf_adm}, follow_redirects=True)
        self.assertEqual(res_link.status_code, 200)
        html = res_link.get_data(as_text=True)
        import re
        m = re.search(r"/reset-password/([A-Za-z0-9_-]+)", html)
        self.assertIsNotNone(m, "Admin reset password URL must be generated in flash")
        reset_path = f"/reset-password/{m.group(1)}"

        # 4) Reset password via token invalidates old session c1 and rejects token reuse
        anon = self.app.test_client()
        csrf_rst = self.get_csrf(anon, reset_path)
        r_rst = anon.post(reset_path, data={
            "csrf_token": csrf_rst,
            "password": "FinalPassword123!",
            "confirm_password": "FinalPassword123!",
        }, follow_redirects=False)
        self.assertEqual(r_rst.status_code, 302)

        # Old session c1 invalidated
        self.assertEqual(c1.get("/dashboard", follow_redirects=False).status_code, 302)
        # Token cannot be reused
        self.assertEqual(anon.get(reset_path).status_code, 400)
        # New password works
        self.assertEqual(self.login_client(c1, "pw_user", password="FinalPassword123!").status_code, 302)

    def test_qris_checkout_image_crc16_and_midtrans_tripay_webhooks(self):
        # Verify EMVCo CRC16-CCITT dynamic QRIS generation & strict Tag-62 preservation on GoPay Merchant QRIS
        gopay_static = self.app.config["QRIS_STATIC_STRING"]
        self.assertIn("ID1026665385492", gopay_static)
        qris_gopay = build_dynamic_qris_payload(gopay_static, 9900, "STX-20261216-ABCD1234", "SITEX INVENTARIS")
        self.assertTrue(qris_gopay.startswith("000201010212"))
        self.assertIn("54049900", qris_gopay)
        self.assertEqual(qris_gopay[-4:], crc16_ccitt(qris_gopay[:-4]))
        tlvs = dict(_parse_emv_tlv(qris_gopay))
        self.assertEqual(tlvs.get("62"), "0703A01")

        qris = build_dynamic_qris_payload("", 9900, "STX-20261216-ABCD1234", "SITEX UNMUL")
        self.assertTrue(qris.startswith("000201010212"))
        self.assertIn("54049900", qris)
        self.assertEqual(qris[-4:], crc16_ccitt(qris[:-4]))

        uid1 = self.register_user("qris_user1", activate_days=None)
        uid2 = self.register_user("qris_user2", activate_days=None)
        c1 = self.app.test_client()
        c2 = self.app.test_client()
        self.login_client(c1, "qris_user1")
        self.login_client(c2, "qris_user2")

        csrf1 = self.get_csrf(c1, "/billing")
        res_co = c1.post("/billing/checkout", data={"csrf_token": csrf1}, follow_redirects=False)
        self.assertEqual(res_co.status_code, 302)
        self.assertIn("/billing/pay/STX-", res_co.headers["Location"])

        conn = open_connection(self.db_path)
        try:
            pay1 = conn.execute("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid1,)).fetchone()
            order1 = pay1["order_id"]
            self.assertEqual(pay1["payment_method"], "qris")
            self.assertTrue(pay1["qris_payload"])
        finally:
            conn.close()

        # QRIS page & PNG render for owner, 404 for another user
        pay_html = c1.get(f"/billing/pay/{order1}").get_data(as_text=True)
        self.assertIn("ID1026665385492", pay_html)
        qr_img = c1.get(f"/billing/pay/{order1}/qr.png")
        self.assertEqual(qr_img.status_code, 200)
        self.assertTrue(qr_img.data.startswith(b"\x89PNG"))
        qr_img.close()
        qr_static_img = c1.get(f"/billing/pay/{order1}/qr-static.png")
        self.assertEqual(qr_static_img.status_code, 200)
        self.assertTrue(qr_static_img.data.startswith(b"\x89PNG"))
        qr_static_img.close()
        # Submit customer proof
        proof_res = c1.post(
            f"/billing/pay/{order1}/confirm-proof",
            data={"csrf_token": csrf1, "payment_ref": "GOPAY-REF-8899"},
            follow_redirects=True,
        )
        self.assertEqual(proof_res.status_code, 200)
        self.assertIn("GOPAY-REF-8899", proof_res.get_data(as_text=True))
        self.assertEqual(c2.get(f"/billing/pay/{order1}").status_code, 404)
        self.assertEqual(c2.get(f"/billing/pay/{order1}/qr.png").status_code, 404)

        # Midtrans webhook verification (bad signature -> 401, valid SHA512 -> 200 PAID)
        self.app.config["MIDTRANS_SERVER_KEY"] = "SB-Mid-server-testkey123"
        bad_mid = self.client.post(
            "/webhook/midtrans",
            data=json.dumps({"order_id": order1, "status_code": "200", "gross_amount": "9900.00", "transaction_status": "settlement", "signature_key": "bad"}).encode("utf-8"),
            content_type="application/json",
        )
        self.assertEqual(bad_mid.status_code, 401)

        valid_sig_mid = hashlib.sha512(f"{order1}2009900.00SB-Mid-server-testkey123".encode("utf-8")).hexdigest()
        ok_mid = self.client.post(
            "/webhook/midtrans",
            data=json.dumps({"order_id": order1, "status_code": "200", "gross_amount": "9900.00", "transaction_status": "settlement", "transaction_id": "MID-1", "signature_key": valid_sig_mid}).encode("utf-8"),
            content_type="application/json",
        )
        self.assertEqual(ok_mid.status_code, 200)
        self.assertTrue(c1.get(f"/billing/api/status/{order1}").get_json()["is_paid"])
        self.assertEqual(c1.get("/projects/new").status_code, 200)

        # Tripay webhook verification for user 2
        csrf2 = self.get_csrf(c2, "/billing")
        c2.post("/billing/checkout", data={"csrf_token": csrf2}, follow_redirects=False)
        conn = open_connection(self.db_path)
        try:
            order2 = conn.execute("SELECT order_id FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid2,)).fetchone()["order_id"]
        finally:
            conn.close()

        self.app.config["TRIPAY_PRIVATE_KEY"] = "tripay-priv-secret-xyz"
        tripay_body = json.dumps({"merchant_ref": order2, "reference": "T123", "status": "PAID", "total_amount": 9900}).encode("utf-8")
        self.assertEqual(
            self.client.post("/webhook/tripay", data=tripay_body, content_type="application/json", headers={"X-Callback-Signature": "bad"}).status_code,
            401,
        )
        good_tripay_sig = hmac.new(b"tripay-priv-secret-xyz", tripay_body, hashlib.sha256).hexdigest()
        ok_tripay = self.client.post(
            "/webhook/tripay",
            data=tripay_body,
            content_type="application/json",
            headers={"X-Callback-Signature": good_tripay_sig},
        )
        self.assertEqual(ok_tripay.status_code, 200)
        self.assertEqual(c2.get("/projects/new").status_code, 200)

    def test_warehouse_qr_scanner_lookup_and_tenant_isolation(self):
        uid_a = self.register_user("qr_wh_a", activate_days=30)
        self.register_user("qr_wh_b", activate_days=30)

        ca = self.app.test_client()
        cb = self.app.test_client()
        self.login_client(ca, "qr_wh_a")
        self.login_client(cb, "qr_wh_b")

        csrf_a = self.get_csrf(ca, "/warehouse/materials/add")
        ca.post("/warehouse/materials/add", data={
            "csrf_token": csrf_a,
            "code": "MAT-SMN-01",
            "name": "Semen Tonasa 50kg",
            "unit": "sak",
            "stock": "40",
            "min_stock": "10",
            "location": "Rak A1",
        })
        conn = open_connection(self.db_path)
        try:
            mid = conn.execute("SELECT id FROM materials WHERE owner_id=?", (uid_a,)).fetchone()["id"]
        finally:
            conn.close()

        csrf_scan_a = self.get_csrf(ca, "/warehouse/scan")
        # 1) New QR format SiteX|MAT|<id>|<code>|...
        r_new = ca.post(
            "/warehouse/api/qr-lookup",
            json={"code": f"SiteX|MAT|{mid}|MAT-SMN-01|Semen Tonasa 50kg|sak|Rak A1"},
            headers={"X-CSRFToken": csrf_scan_a},
        )
        self.assertEqual(r_new.status_code, 200)
        self.assertEqual(r_new.get_json()["material"]["id"], mid)

        # 2) Legacy QR format SiteX|MAT|<code>|<name>|...
        r_old = ca.post(
            "/warehouse/api/qr-lookup",
            json={"code": "SiteX|MAT|MAT-SMN-01|Semen Tonasa 50kg|sak|Rak A1"},
            headers={"X-CSRFToken": csrf_scan_a},
        )
        self.assertEqual(r_old.status_code, 200)
        self.assertEqual(r_old.get_json()["material"]["code"], "MAT-SMN-01")

        # 3) Cross-tenant isolation: user B cannot lookup user A's material QR
        csrf_scan_b = self.get_csrf(cb, "/warehouse/scan")
        r_cross = cb.post(
            "/warehouse/api/qr-lookup",
            json={"code": f"SiteX|MAT|{mid}|MAT-SMN-01|Semen Tonasa 50kg|sak|Rak A1"},
            headers={"X-CSRFToken": csrf_scan_b},
        )
        self.assertEqual(r_cross.status_code, 404)

    def test_pwa_download_page_windows_zip_service_worker_and_assetlinks(self):
        import io
        import zipfile

        anon = self.app.test_client()
        dl = anon.get("/download")
        self.assertEqual(dl.status_code, 200)
        self.assertIn("SiteX_Inventaris_Desktop_App.zip", dl.get_data(as_text=True))

        sw = anon.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertEqual(sw.headers.get("Service-Worker-Allowed"), "/")
        self.assertIn("sitex-inventaris", sw.get_data(as_text=True))

        zip_resp = anon.get("/download/windows-app")
        self.assertEqual(zip_resp.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(zip_resp.data), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("SiteX Inventaris.bat", names)
            self.assertIn("SiteX Inventaris.vbs", names)
            self.assertIn("PANDUAN_INSTALL.txt", names)
        zip_resp.close()

        qr_dl = anon.get("/download/qr.png")
        self.assertEqual(qr_dl.status_code, 200)
        self.assertTrue(qr_dl.data.startswith(b"\x89PNG"))
        qr_dl.close()

        self.app.config["ANDROID_ASSETLINKS_PACKAGE"] = "com.sitex.inventaris"
        self.app.config["ANDROID_ASSETLINKS_SHA256"] = "AA:BB:CC"
        al = anon.get("/.well-known/assetlinks.json")
        self.assertEqual(al.status_code, 200)
        self.assertEqual(al.get_json()[0]["target"]["package_name"], "com.sitex.inventaris")
