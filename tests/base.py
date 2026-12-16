import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PIL import Image
from sitex import create_app
from sitex.db import open_connection
from sitex.services.billing_service import activate_user_subscription, compute_webhook_signature


class SiteXTestCase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        self.db_path = self.tmp_path / "test.db"
        self.app = create_app("testing", {
            "DB_PATH": self.db_path,
            "DATA_DIR": self.tmp_path,
            "UPLOAD_DIR": self.tmp_path / "uploads",
            "DOCUMENT_DIR": self.tmp_path / "docs",
            "EXPORT_DIR": self.tmp_path / "exports",
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self._tmpdir.cleanup()

    def get_csrf(self, client, path="/login") -> str:
        resp = client.get(path)
        html = resp.get_data(as_text=True)
        m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
        if not m:
            m = re.search(r'name="csrf-token"\s+content="([^"]+)"', html)
        self.assertIsNotNone(m, f"CSRF token tidak ditemukan di {path}")
        return m.group(1)

    def register_user(self, username: str, password: str = "Rahasia123!", nama: str = "Kontraktor Uji", activate_days: int | None = 30) -> int:
        c = self.app.test_client()
        token = self.get_csrf(c, "/register")
        resp = c.post("/register", data={
            "csrf_token": token,
            "username": username,
            "nama_lengkap": nama,
            "email": f"{username}@example.com",
            "password": password,
            "confirm_password": password,
        }, follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        conn = open_connection(self.db_path)
        try:
            uid = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()["id"]
        finally:
            conn.close()
        if activate_days is not None and activate_days > 0:
            with self.app.app_context():
                activate_user_subscription(uid, activate_days, actor_username="test_setup")
        return uid

    def login_client(self, client, username: str, password: str = "Rahasia123!", switch_device: bool = False, next_url: str | None = None):
        path = "/login" + (f"?next={next_url}" if next_url else "")
        token = self.get_csrf(client, "/login")
        data = {"csrf_token": token, "username": username, "password": password}
        if switch_device:
            data["switch_device"] = "1"
        return client.post(path, data=data, follow_redirects=False)

    def make_png_bytes(self) -> io.BytesIO:
        bio = io.BytesIO()
        img = Image.new("RGB", (64, 64), color=(30, 80, 160))
        img.save(bio, format="PNG")
        bio.seek(0)
        return bio

    def sign_webhook(self, raw_bytes: bytes) -> str:
        return compute_webhook_signature(raw_bytes, self.app.config["PAYMENT_WEBHOOK_SECRET"])
