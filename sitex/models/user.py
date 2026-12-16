from datetime import date
from flask_login import UserMixin

from sitex.db import open_connection


class User(UserMixin):
    """Authenticated user model backed by SQLite users table."""

    def __init__(self, row):
        data = dict(row) if not isinstance(row, dict) else row
        self.id = data.get("id")
        self.username = data.get("username", "")
        self.email = data.get("email") or ""
        self.nama_lengkap = data.get("nama_lengkap") or ""
        self.role = data.get("role") or "engineer"
        self.owner_id = data.get("owner_id")
        self.aktif = int(data.get("aktif") or 0)
        self.is_premium = int(data.get("is_premium") or 0)
        self.subscription_status = data.get("subscription_status") or "inactive"
        self.premium_since = data.get("premium_since")
        self.premium_until = data.get("premium_until")
        self.active_session_hash = data.get("active_session_hash")
        self.active_device_hash = data.get("active_device_hash")
        self.device_label = data.get("device_label")
        self.device_bound_at = data.get("device_bound_at")
        self.last_device_switch_at = data.get("last_device_switch_at")

    @property
    def is_active(self) -> bool:
        return bool(self.aktif)

    @property
    def tenant_id(self) -> int:
        return int(self.owner_id or self.id)

    @property
    def effective_subscription_status(self) -> str:
        """Strictly fail-closed subscription status check."""
        if self.role == "admin":
            return "active"
        if not self.is_premium or not self.premium_until:
            if self.subscription_status == "expired" or self.premium_until:
                return "expired"
            return "inactive"
        try:
            exp = date.fromisoformat(str(self.premium_until)[:10])
            if exp >= date.today():
                return "active"
            return "expired"
        except (ValueError, TypeError):
            return "expired"

    @property
    def has_active_subscription(self) -> bool:
        return self.effective_subscription_status == "active"

    # Backward-compatible alias for templates
    @property
    def has_premium(self) -> bool:
        return self.has_active_subscription

    @property
    def is_read_only(self) -> bool:
        return not self.has_active_subscription


def load_user_by_id(user_id: int | str, db_path=None) -> User | None:
    try:
        uid = int(user_id)
    except (ValueError, TypeError):
        return None
    conn = open_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM users WHERE id=? AND aktif=1", (uid,)).fetchone()
        return User(row) if row else None
    finally:
        conn.close()
