import json
from datetime import date, timedelta

from sitex.db import open_connection
from tests.base import SiteXTestCase


class SubscriptionAndWebhookTests(SiteXTestCase):
    def test_expired_subscription_enforces_readonly_and_preserves_data(self):
        uid = self.register_user("kontraktor_exp", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "kontraktor_exp")

        # Create a project and RAB item while subscription is active
        csrf = self.get_csrf(c, "/projects/new")
        rp = c.post("/projects/new", data={
            "csrf_token": csrf,
            "nama": "Proyek Jalan Beton",
            "lokasi": "Samarinda",
            "nilai_kontrak": "500000000",
        }, follow_redirects=False)
        self.assertEqual(rp.status_code, 302)

        conn = open_connection(self.db_path)
        try:
            pid = conn.execute("SELECT id FROM projects WHERE owner_id=?", (uid,)).fetchone()["id"]
            # Expire the subscription in DB (yesterday)
            yesterday = (date.today() - timedelta(days=1)).isoformat()
            conn.execute("UPDATE users SET premium_until=? WHERE id=?", (yesterday, uid))
            conn.commit()
        finally:
            conn.close()

        # Read-only mode: GET views and exports still work and data is preserved!
        dash_res = c.get("/")
        self.assertEqual(dash_res.status_code, 200)
        self.assertIn("Mode Baca Saja", dash_res.get_data(as_text=True))
        self.assertEqual(c.get("/projects").status_code, 200)
        self.assertIn("Proyek Jalan Beton", c.get(f"/projects/{pid}").get_data(as_text=True))
        self.assertEqual(c.get(f"/rab?project_id={pid}").status_code, 200)
        self.assertEqual(c.get(f"/rab/project/{pid}/export-pdf").status_code, 200)

        # Write attempts (create project / create RAB / create finding) MUST be blocked with 403
        self.assertEqual(c.get("/projects/new").status_code, 403)
        post_blocked = c.post("/projects/new", data={"csrf_token": csrf, "nama": "Proyek Ilegal"})
        self.assertEqual(post_blocked.status_code, 403)
        self.assertIn("Masa Langganan Telah Berakhir", post_blocked.get_data(as_text=True))

        rab_blocked = c.post(f"/rab/project/{pid}/item/new", data={
            "csrf_token": csrf, "uraian": "Cor Beton", "volume": "10", "satuan": "m3", "harga_satuan": "850000"
        })
        self.assertEqual(rab_blocked.status_code, 403)

        conn = open_connection(self.db_path)
        try:
            proj_count = conn.execute("SELECT COUNT(*) c FROM projects WHERE owner_id=?", (uid,)).fetchone()["c"]
            self.assertEqual(proj_count, 1)
        finally:
            conn.close()

    def test_fake_webhook_rejected_and_valid_webhook_activates_subscription(self):
        uid = self.register_user("user_pay", activate_days=None)
        c = self.app.test_client()
        self.login_client(c, "user_pay")

        # User cannot create projects before paying
        self.assertEqual(c.get("/projects/new").status_code, 403)

        # Initiate Rp 9.900 checkout invoice
        csrf = self.get_csrf(c, "/billing")
        res_co = c.post("/billing/checkout", data={"csrf_token": csrf}, follow_redirects=False)
        self.assertEqual(res_co.status_code, 302)

        conn = open_connection(self.db_path)
        try:
            pay = conn.execute("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
            self.assertIsNotNone(pay)
            self.assertEqual(pay["amount"], 9900)
            self.assertEqual(pay["status"], "PENDING")
            order_id = pay["order_id"]
        finally:
            conn.close()

        payload = json.dumps({"order_id": order_id, "status": "PAID", "amount": 9900, "external_ref": "TRX-001"}).encode("utf-8")

        # 1. Missing signature -> 401
        r_no_sig = self.client.post("/webhook/payment", data=payload, content_type="application/json")
        self.assertEqual(r_no_sig.status_code, 401)

        # 2. Forged signature -> 401
        r_bad_sig = self.client.post(
            "/webhook/payment",
            data=payload,
            content_type="application/json",
            headers={"X-Signature": "deadbeef1234567890"},
        )
        self.assertEqual(r_bad_sig.status_code, 401)

        # Verify user still inactive
        self.assertEqual(c.get("/projects/new").status_code, 403)

        # 3. Tampered nominal with valid signature -> 400
        tampered_payload = json.dumps({"order_id": order_id, "status": "PAID", "amount": 100}).encode("utf-8")
        r_tampered = self.client.post(
            "/webhook/payment",
            data=tampered_payload,
            content_type="application/json",
            headers={"X-Signature": self.sign_webhook(tampered_payload)},
        )
        self.assertEqual(r_tampered.status_code, 400)

        # 4. Valid HMAC signature + exact amount -> 200 PAID & activates subscription
        r_valid = self.client.post(
            "/webhook/payment",
            data=payload,
            content_type="application/json",
            headers={"X-Signature": self.sign_webhook(payload)},
        )
        self.assertEqual(r_valid.status_code, 200)
        self.assertTrue(r_valid.get_json()["ok"])

        # User now has full active access!
        self.assertEqual(c.get("/projects/new").status_code, 200)

        # Audit log recorded webhook_rejected and payment_paid
        conn = open_connection(self.db_path)
        try:
            actions = [r["aksi"] for r in conn.execute("SELECT aksi FROM audit_log").fetchall()]
            self.assertIn("webhook_rejected", actions)
            self.assertIn("payment_paid", actions)
        finally:
            conn.close()
