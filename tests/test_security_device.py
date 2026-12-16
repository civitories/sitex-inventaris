from datetime import datetime, timedelta

from sitex import create_app
from sitex.db import open_connection
from tests.base import SiteXTestCase


class SecurityAndDeviceTests(SiteXTestCase):
    def test_single_device_enforcement_and_7_day_switch_limit(self):
        uid = self.register_user("kontraktor1", activate_days=30)

        # Device 1 login succeeds and binds device cookie
        c1 = self.app.test_client()
        r1 = self.login_client(c1, "kontraktor1")
        self.assertEqual(r1.status_code, 302)
        set_cookies = r1.headers.getlist("Set-Cookie")
        dev_cookie_hdr = [h for h in set_cookies if "sitex_device=" in h]
        self.assertTrue(dev_cookie_hdr, "Cookie sitex_device wajib diset")
        self.assertIn("HttpOnly", dev_cookie_hdr[0])
        self.assertIn("SameSite=Lax", dev_cookie_hdr[0])

        # Device 1 can access dashboard
        self.assertEqual(c1.get("/").status_code, 200)

        # Device 2 (fresh client, different/no device cookie) tries normal login -> BLOCKED 403
        c2 = self.app.test_client()
        r2_blocked = self.login_client(c2, "kontraktor1", switch_device=False)
        self.assertEqual(r2_blocked.status_code, 403)
        self.assertIn("perangkat lain", r2_blocked.get_data(as_text=True).lower())

        # Device 1 is still valid because switch was not executed
        self.assertEqual(c1.get("/").status_code, 200)

        # Device 2 explicitly requests device switch (1st time allowed) -> succeeds
        r2_switch = self.login_client(c2, "kontraktor1", switch_device=True)
        self.assertEqual(r2_switch.status_code, 302)
        self.assertEqual(c2.get("/").status_code, 200)

        # Device 1 MUST immediately be invalidated on server on its next request!
        r1_kicked = c1.get("/", follow_redirects=False)
        self.assertEqual(r1_kicked.status_code, 302)
        self.assertIn("/login", r1_kicked.headers.get("Location", ""))

        # Device 1 attempts to switch back within 7 days -> REJECTED 403
        r1_cooldown = self.login_client(c1, "kontraktor1", switch_device=True)
        self.assertEqual(r1_cooldown.status_code, 403)
        self.assertIn("7 hari", r1_cooldown.get_data(as_text=True))

        # Simulate 8 days elapsed -> switching back is allowed again
        conn = open_connection(self.db_path)
        try:
            old_ts = (datetime.now() - timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("UPDATE users SET last_device_switch_at=? WHERE id=?", (old_ts, uid))
            conn.commit()
        finally:
            conn.close()

        r1_after_7d = self.login_client(c1, "kontraktor1", switch_device=True)
        self.assertEqual(r1_after_7d.status_code, 302)
        self.assertEqual(c1.get("/").status_code, 200)

    def test_tampered_device_cookie_is_rejected(self):
        self.register_user("kontraktor_cookie", activate_days=30)
        c1 = self.app.test_client()
        r1 = self.login_client(c1, "kontraktor_cookie")
        self.assertEqual(r1.status_code, 302)
        self.assertEqual(c1.get("/").status_code, 200)

        # Tamper device cookie value on client
        c1.set_cookie("sitex_device", "tampered-invalid-device-token-value")
        res = c1.get("/", follow_redirects=False)
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login", res.headers.get("Location", ""))

    def test_production_config_requires_secrets_and_secure_cookie(self):
        with self.assertRaises(RuntimeError):
            create_app("production", {
                "DB_PATH": self.tmp_path / "prod_fail.db",
                "DATA_DIR": self.tmp_path,
                "SECRET_KEY": "short",
                "PAYMENT_WEBHOOK_SECRET": "",
            })

        prod_app = create_app("production", {
            "DB_PATH": self.tmp_path / "prod_ok.db",
            "DATA_DIR": self.tmp_path,
            "UPLOAD_DIR": self.tmp_path / "puploads",
            "DOCUMENT_DIR": self.tmp_path / "pdocs",
            "EXPORT_DIR": self.tmp_path / "pexports",
            "SECRET_KEY": "prod-super-secret-key-at-least-32-characters-long",
            "PAYMENT_WEBHOOK_SECRET": "prod-webhook-secret-123456",
        })
        self.assertTrue(prod_app.config["COOKIE_SECURE"])
        self.assertTrue(prod_app.config["SESSION_COOKIE_SECURE"])
        self.assertTrue(prod_app.config["SESSION_COOKIE_HTTPONLY"])

    def test_csrf_blocks_unprotected_post(self):
        self.register_user("user_csrf", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "user_csrf")
        res = c.post("/projects/new", data={"nama": "Proyek Tanpa CSRF"})
        self.assertEqual(res.status_code, 400)

    def test_login_rate_limiting_blocks_brute_force(self):
        self.register_user("user_rl", activate_days=30)
        c = self.app.test_client()
        token = self.get_csrf(c, "/login")
        for _ in range(5):
            r = c.post("/login", data={"csrf_token": token, "username": "user_rl", "password": "wrong-password"})
            self.assertEqual(r.status_code, 401)
        r6 = c.post("/login", data={"csrf_token": token, "username": "user_rl", "password": "wrong-password"})
        self.assertEqual(r6.status_code, 429)

    def test_open_redirect_and_svg_xss_prevented(self):
        self.register_user("user_xss", activate_days=30)
        c = self.app.test_client()
        r = self.login_client(c, "user_xss", next_url="https://evil.example/phish")
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("evil.example", r.headers.get("Location", ""))

        csrf = self.get_csrf(c, "/engineering/kalkulator/struktur/plat")
        res = c.post("/engineering/kalkulator/struktur/plat", data={
            "csrf_token": csrf,
            "panjang": "10", "lebar": "8", "tebal": "12",
            "diameter_tulangan": "10", "jarak_tulangan": "15",
            "diameter_tulangan_bagi": "8", "jarak_tulangan_bagi": "20",
            "selimut": "2", "waste": "5",
            "arah": "<script>alert(1)</script>",
            "mutu_beton": "K-225",
        })
        html = res.get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", html)

    def test_admin_sitex_allows_5_concurrent_devices_and_blocks_6th(self):
        from sitex.db import seed_demo_users

        seed_demo_users(self.db_path)
        conn = open_connection(self.db_path)
        try:
            admin_row = conn.execute("SELECT id, username, role FROM users WHERE username='sitex'").fetchone()
            self.assertIsNotNone(admin_row)
            self.assertEqual(admin_row["role"], "admin")
            admin_uid = admin_row["id"]
        finally:
            conn.close()

        # Public /register rejects reserved username 'sitex'
        reg_client = self.app.test_client()
        reg_csrf = self.get_csrf(reg_client, "/register")
        reg_res = reg_client.post("/register", data={
            "csrf_token": reg_csrf,
            "username": "sitex",
            "nama_lengkap": "Penyusup",
            "password": "Password123!",
            "confirm_password": "Password123!",
        })
        self.assertEqual(reg_res.status_code, 400)

        # 5 developer devices log in simultaneously -> all 5 succeed and stay valid concurrently
        dev_clients = [self.app.test_client() for _ in range(5)]
        for i, dc in enumerate(dev_clients):
            res = self.login_client(dc, "sitex", password="admin123")
            self.assertEqual(res.status_code, 302, f"Developer device {i + 1} should log in")
        for i, dc in enumerate(dev_clients):
            self.assertEqual(dc.get("/dashboard").status_code, 200, f"Developer device {i + 1} should stay active concurrently")

        # 6th device is blocked with 403 even if switch_device=1 is posted
        c6 = self.app.test_client()
        r6 = self.login_client(c6, "sitex", password="admin123", switch_device=True)
        self.assertEqual(r6.status_code, 403)
        self.assertIn("5 perangkat aktif", r6.get_data(as_text=True))

        # Logging out device 1 invalidates only device 1; devices 2..5 stay active!
        dev_clients[0].get("/logout", follow_redirects=False)
        r1_after_logout = dev_clients[0].get("/dashboard", follow_redirects=False)
        self.assertEqual(r1_after_logout.status_code, 302)
        self.assertIn("/login", r1_after_logout.headers.get("Location", ""))
        for i in range(1, 5):
            self.assertEqual(dev_clients[i].get("/dashboard").status_code, 200)

        # Device 6 is still blocked while slot 1 remains bound to device 1
        self.assertEqual(self.login_client(c6, "sitex", password="admin123").status_code, 403)

        # Device 1 can log back in on its already-bound cookie without taking a new slot
        self.assertEqual(self.login_client(dev_clients[0], "sitex", password="admin123").status_code, 302)
        self.assertEqual(dev_clients[0].get("/dashboard").status_code, 200)

        # Device 2 revokes device 1 slot via /account/device/<id>/revoke -> device 6 can now log in!
        conn = open_connection(self.db_path)
        try:
            first_dev_id = conn.execute(
                "SELECT id FROM user_devices WHERE user_id=? AND is_active=1 ORDER BY id ASC LIMIT 1",
                (admin_uid,),
            ).fetchone()["id"]
        finally:
            conn.close()

        csrf_d2 = self.get_csrf(dev_clients[1], "/account/device")
        rev_res = dev_clients[1].post(
            f"/account/device/{first_dev_id}/revoke",
            data={"csrf_token": csrf_d2},
            follow_redirects=False,
        )
        self.assertEqual(rev_res.status_code, 302)

        # Device 1 is now rejected on next request, and device 6 can take the freed 5th slot
        self.assertEqual(dev_clients[0].get("/dashboard", follow_redirects=False).status_code, 302)
        self.assertEqual(self.login_client(c6, "sitex", password="admin123").status_code, 302)
        self.assertEqual(c6.get("/dashboard").status_code, 200)

        # Tampered device cookie on admin client is rejected
        c6.set_cookie("sitex_device", "tampered-admin-device-token")
        self.assertEqual(c6.get("/dashboard", follow_redirects=False).status_code, 302)

    def test_bootstrap_admin_creation_and_idempotency(self):
        import tempfile
        from pathlib import Path
        from werkzeug.security import check_password_hash
        from sitex.db import ensure_bootstrap_admin, init_db

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_p = Path(tmp_dir)
            db_file = tmp_p / "prod_bootstrap.db"
            create_app(
                "production",
                {
                    "DB_PATH": db_file,
                    "DATA_DIR": tmp_p,
                    "UPLOAD_DIR": tmp_p / "uploads",
                    "DOCUMENT_DIR": tmp_p / "documents",
                    "EXPORT_DIR": tmp_p / "exports",
                    "SECRET_KEY": "prod-super-secret-key-at-least-32-characters-long",
                    "PAYMENT_WEBHOOK_SECRET": "whsec-test",
                    "ADMIN_BOOTSTRAP_PASSWORD": "SiteXProd2026!",
                },
            )
            conn = open_connection(db_file)
            try:
                row = conn.execute(
                    "SELECT username, password_hash, role, aktif, is_premium, subscription_status "
                    "FROM users WHERE username='sitex'"
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["role"], "admin")
                self.assertEqual(row["aktif"], 1)
                self.assertEqual(row["is_premium"], 1)
                self.assertEqual(row["subscription_status"], "active")
                self.assertTrue(check_password_hash(row["password_hash"], "SiteXProd2026!"))
            finally:
                conn.close()

            # Re-running with a different password must be idempotent and never overwrite existing admin
            self.assertFalse(ensure_bootstrap_admin(db_file, "sitex", "PasswordBaru999!"))
            conn2 = open_connection(db_file)
            try:
                row2 = conn2.execute("SELECT password_hash FROM users WHERE username='sitex'").fetchone()
                self.assertTrue(check_password_hash(row2["password_hash"], "SiteXProd2026!"))
            finally:
                conn2.close()

            # Short password (< 8 chars) must be rejected
            short_db = tmp_p / "prod_short.db"
            init_db(short_db)
            self.assertFalse(ensure_bootstrap_admin(short_db, "sitex", "12345"))
            conn3 = open_connection(short_db)
            try:
                self.assertIsNone(
                    conn3.execute("SELECT id FROM users WHERE username='sitex'").fetchone()
                )
            finally:
                conn3.close()
