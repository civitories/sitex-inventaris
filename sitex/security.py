import hashlib
import hmac
import math
import secrets
import time
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from flask import (
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, logout_user
from werkzeug.utils import secure_filename

from sitex.constants import ALLOWED_DOC_EXT, ALLOWED_IMAGE_EXT, UPLOAD_BUCKETS
from sitex.db import db_execute, db_transaction, open_connection
from sitex.services.audit_service import audit_log

try:
    from PIL import Image as PILImage, ImageOps
    PILLOW_AVAILABLE = True
except ImportError:
    PILImage = None
    ImageOps = None
    PILLOW_AVAILABLE = False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def is_safe_redirect_url(target: str | None) -> bool:
    if not target:
        return False
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc:
        return False
    return target.startswith("/") and not target.startswith("//")


def is_api_request() -> bool:
    if request.path.startswith("/api/") or "/api/" in request.path or request.path.startswith("/webhook/"):
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return best == "application/json" and request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]


# ============================================================
#  FORMAT & INPUT VALIDATION
# ============================================================
def format_rupiah(value) -> str:
    try:
        num = float(value or 0)
        if not math.isfinite(num):
            num = 0.0
    except (ValueError, TypeError):
        num = 0.0
    sign = "-" if num < 0 else ""
    formatted = f"{abs(round(num)):,}".replace(",", ".")
    return f"{sign}Rp {formatted}"


def nice_date(v) -> str:
    if not v:
        return "-"
    try:
        return date.fromisoformat(str(v)[:10]).strftime("%d %b %Y")
    except (ValueError, TypeError):
        return str(v)


def sanitize_filename_download(name: str, fallback: str = "export") -> str:
    cleaned = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in (name or ""))
    cleaned = cleaned.strip("._")
    return cleaned or fallback


def sanitize_excel_cell(val):
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + val
    return val


def parse_float(raw, field_label: str, min_val: float | None = None, max_val: float | None = None, default: float | None = None) -> float:
    if raw is None or str(raw).strip() == "":
        if default is not None:
            return default
        raise ValueError(f"{field_label} wajib diisi.")
    try:
        val = float(str(raw).strip().replace(",", ".")) if "," in str(raw) and "." not in str(raw) else float(str(raw).strip())
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{field_label} harus berupa angka yang valid.") from exc
    if not math.isfinite(val):
        raise ValueError(f"{field_label} harus berupa angka terbatas.")
    if min_val is not None and val < min_val:
        raise ValueError(f"{field_label} minimal {min_val}.")
    if max_val is not None and val > max_val:
        raise ValueError(f"{field_label} maksimal {max_val}.")
    return val


def parse_int(raw, field_label: str, min_val: int | None = None, max_val: int | None = None, default: int | None = None) -> int:
    if raw is None or str(raw).strip() == "":
        if default is not None:
            return default
        raise ValueError(f"{field_label} wajib diisi.")
    try:
        val = int(str(raw).strip())
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{field_label} harus berupa bilangan bulat.") from exc
    if min_val is not None and val < min_val:
        raise ValueError(f"{field_label} minimal {min_val}.")
    if max_val is not None and val > max_val:
        raise ValueError(f"{field_label} maksimal {max_val}.")
    return val


def parse_iso_date(raw, field_label: str, required: bool = False) -> str | None:
    s = (raw or "").strip()
    if not s:
        if required:
            raise ValueError(f"{field_label} wajib diisi.")
        return None
    try:
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError as exc:
        raise ValueError(f"{field_label} format tanggal tidak valid (YYYY-MM-DD).") from exc


def validate_password_strength(password: str) -> str | None:
    if not password or len(password) < 8:
        return "Password minimal 8 karakter."
    return None


# ============================================================
#  UPLOAD SECURITY (PRIVATE STORAGE + VALIDATION)
# ============================================================
def _ext_ok(filename: str, allowed: set[str]) -> bool:
    return Path(filename).suffix.lower() in allowed


def _check_magic_bytes(path: Path, ext: str) -> None:
    header = path.read_bytes()[:16]
    if ext == ".pdf" and not header.startswith(b"%PDF-"):
        raise ValueError("File bukan dokumen PDF yang valid.")
    if ext in {".docx", ".xlsx"} and not header.startswith(b"PK"):
        raise ValueError("File Office bukan arsip ZIP/OOXML yang valid.")


def save_private_upload(file_storage, bucket: str, allowed_ext=ALLOWED_IMAGE_EXT, verify_image: bool = False) -> str | None:
    if bucket not in UPLOAD_BUCKETS:
        raise ValueError("Bucket upload tidak valid.")
    if not file_storage or not file_storage.filename:
        return None
    if not _ext_ok(file_storage.filename, allowed_ext):
        raise ValueError(f"Ekstensi file tidak diizinkan: {Path(file_storage.filename).suffix}")

    ext = Path(file_storage.filename).suffix.lower()
    target_dir = Path(current_app.config["UPLOAD_DIR"]) / bucket
    target_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{uuid4().hex}{ext}"
    dest = target_dir / fname
    file_storage.save(dest)

    if verify_image and PILLOW_AVAILABLE:
        try:
            with PILImage.open(dest) as im:
                im.verify()
            with PILImage.open(dest) as im:
                im = ImageOps.exif_transpose(im)
                # Re-save stripped of EXIF metadata to prevent privacy leaks / polyglots
                fmt_map = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}
                fmt = fmt_map.get(ext, "PNG")
                if fmt == "JPEG" and im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                im.thumbnail((2048, 2048))
                im.save(dest, format=fmt)
        except Exception as exc:
            dest.unlink(missing_ok=True)
            raise ValueError(f"File bukan gambar valid: {exc}") from exc
    return fname


def save_document_upload(file_storage, doc_id: str, version: int) -> tuple[str, Path]:
    if not file_storage or not file_storage.filename:
        raise ValueError("File wajib diupload.")
    if not _ext_ok(file_storage.filename, ALLOWED_DOC_EXT):
        raise ValueError(f"Jenis file tidak diizinkan: {Path(file_storage.filename).suffix}")

    ext = Path(file_storage.filename).suffix.lower()
    safe_base = secure_filename(Path(file_storage.filename).stem) or "dokumen"
    stored_name = f"v{version}_{uuid4().hex[:8]}_{safe_base}{ext}"
    folder = Path(current_app.config["DOCUMENT_DIR"]) / doc_id
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / stored_name
    file_storage.save(target)

    try:
        _check_magic_bytes(target, ext)
        if ext in ALLOWED_IMAGE_EXT and PILLOW_AVAILABLE:
            with PILImage.open(target) as im:
                im.verify()
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise ValueError(str(exc)) from exc

    return file_storage.filename, target


# ============================================================
#  LOGIN RATE LIMITER (DB-BACKED, MULTI-WORKER SAFE)
# ============================================================
def check_login_rate_limit(username: str, ip_address: str) -> tuple[bool, int]:
    max_attempts = int(current_app.config.get("LOGIN_RATE_LIMIT_MAX", 5))
    window_sec = int(current_app.config.get("LOGIN_RATE_LIMIT_WINDOW_SEC", 300))
    now_ts = int(time.time())
    cutoff = now_ts - window_sec
    rate_key = f"{ip_address}:{(username or '').lower()}"

    rows = db_execute(
        """SELECT attempted_at FROM login_attempts
           WHERE (rate_key=? OR ip_address=?) AND success=0 AND attempted_at >= ?
           ORDER BY attempted_at ASC""",
        (rate_key, ip_address, cutoff),
        fetch="all",
    ) or []

    # Prune old entries opportunistically
    db_execute("DELETE FROM login_attempts WHERE attempted_at < ?", (now_ts - 86400,))

    if len(rows) >= max_attempts:
        oldest = int(rows[0]["attempted_at"])
        retry_after = max(1, (oldest + window_sec) - now_ts)
        return False, retry_after
    return True, 0


def record_login_attempt(username: str, ip_address: str, success: bool) -> None:
    now_ts = int(time.time())
    rate_key = f"{ip_address}:{(username or '').lower()}"
    if success:
        db_execute("DELETE FROM login_attempts WHERE rate_key=? AND success=0", (rate_key,))
    db_execute(
        """INSERT INTO login_attempts (rate_key, username, ip_address, success, attempted_at)
           VALUES (?, ?, ?, ?, ?)""",
        (rate_key, (username or "").lower(), ip_address, 1 if success else 0, now_ts),
    )


# ============================================================
#  1 AKUN = 1 DEVICE (PELANGGAN) / MAX 5 DEVICE (ADMIN TIM PENGEMBANG)
# ============================================================
def get_max_devices_for_user(user_row: dict | object) -> int:
    role = user_row.get("role") if isinstance(user_row, dict) else getattr(user_row, "role", "engineer")
    if role == "admin":
        return max(1, int(current_app.config.get("ADMIN_MAX_CONCURRENT_DEVICES", 5)))
    return 1


def evaluate_device_switch_cooldown(user_row: dict | object) -> tuple[bool, datetime | None]:
    last_raw = user_row.get("last_device_switch_at") if isinstance(user_row, dict) else getattr(user_row, "last_device_switch_at", None)
    if not last_raw:
        return True, None
    cooldown_days = int(current_app.config.get("DEVICE_SWITCH_COOLDOWN_DAYS", 7))
    try:
        last_dt = datetime.fromisoformat(str(last_raw))
    except ValueError:
        return True, None
    next_allowed = last_dt + timedelta(days=cooldown_days)
    return datetime.now() >= next_allowed, next_allowed


def _bind_admin_multi_device_on_login(
    user_row: dict,
    cookie_device_token: str | None,
    user_agent: str,
    max_devices: int,
) -> tuple[bool, str | None, str | None, str | None, str | None]:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    uid = user_row["id"]
    uname = user_row["username"]
    owner_id = user_row.get("owner_id") or uid

    cookie_valid = bool(cookie_device_token and len(cookie_device_token) >= 24)
    cookie_hash = hash_token(cookie_device_token) if cookie_valid else None

    conn = open_connection()
    try:
        active_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, device_hash, session_hash FROM user_devices WHERE user_id=? AND is_active=1 ORDER BY id ASC",
                (uid,),
            ).fetchall()
        ]
    finally:
        conn.close()

    matched_row = None
    if cookie_hash:
        for row in active_rows:
            if row.get("device_hash") and hmac.compare_digest(cookie_hash, row["device_hash"]):
                matched_row = row
                break

    if matched_row:
        sess_tok = secrets.token_urlsafe(32)
        sess_hash = hash_token(sess_tok)
        with db_transaction() as conn:
            conn.execute(
                "UPDATE user_devices SET session_hash=?, device_label=?, last_seen_at=? WHERE id=?",
                (sess_hash, user_agent[:120], now_str, matched_row["id"]),
            )
            conn.execute("UPDATE users SET last_login=? WHERE id=?", (now_str, uid))
        return True, None, None, cookie_device_token, sess_tok

    if len(active_rows) >= max_devices:
        audit_log(
            "login_blocked_admin_limit",
            "users",
            uid,
            {"active_devices": len(active_rows), "max_devices": max_devices},
            user_id=uid,
            owner_id=owner_id,
            username=uname,
        )
        msg = (
            f"Akun admin {uname} sudah mencapai batas maksimal {max_devices} perangkat aktif "
            "(5 anggota tim pengembang). Cabut salah satu perangkat lama melalui menu "
            "Keamanan Perangkat dari perangkat yang sedang login."
        )
        return False, "ADMIN_DEVICE_LIMIT", msg, None, None

    dev_tok = cookie_device_token if cookie_valid else secrets.token_urlsafe(32)
    dev_hash = hash_token(dev_tok)
    sess_tok = secrets.token_urlsafe(32)
    sess_hash = hash_token(sess_tok)
    with db_transaction() as conn:
        conn.execute(
            """INSERT INTO user_devices
               (user_id, device_hash, session_hash, device_label, first_seen_at, last_seen_at, is_active)
               VALUES (?, ?, ?, ?, ?, ?, 1)""",
            (uid, dev_hash, sess_hash, user_agent[:120], now_str, now_str),
        )
        conn.execute(
            "UPDATE users SET device_label=?, device_bound_at=COALESCE(device_bound_at, ?), last_login=? WHERE id=?",
            (user_agent[:120], now_str, now_str, uid),
        )
    audit_log(
        "device_bind",
        "users",
        uid,
        {"mode": "admin_multi_device", "active_devices": len(active_rows) + 1, "max_devices": max_devices},
        user_id=uid,
        owner_id=owner_id,
        username=uname,
        device_token=dev_tok,
    )
    return True, None, None, dev_tok, sess_tok


def bind_device_and_session_on_login(
    user_row: dict,
    cookie_device_token: str | None,
    switch_device: bool,
    user_agent: str,
) -> tuple[bool, str | None, str | None, str | None, str | None]:
    """
    Enforces 1 account = 1 active device + 1 active session for customers,
    and up to ADMIN_MAX_CONCURRENT_DEVICES (5) concurrent developer devices for admin.
    Returns (ok, error_code, message, device_token_for_cookie, session_token).
    """
    max_devices = get_max_devices_for_user(user_row)
    if max_devices > 1:
        return _bind_admin_multi_device_on_login(user_row, cookie_device_token, user_agent, max_devices)

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    existing_dev_hash = user_row.get("active_device_hash")
    uid = user_row["id"]
    uname = user_row["username"]
    owner_id = user_row.get("owner_id") or uid

    cookie_valid = bool(cookie_device_token and len(cookie_device_token) >= 24)
    cookie_hash = hash_token(cookie_device_token) if cookie_valid else None

    # Case 1: First-time device binding
    if not existing_dev_hash:
        dev_tok = cookie_device_token if cookie_valid else secrets.token_urlsafe(32)
        dev_hash = hash_token(dev_tok)
        sess_tok = secrets.token_urlsafe(32)
        sess_hash = hash_token(sess_tok)
        with db_transaction() as conn:
            conn.execute(
                """UPDATE users SET active_device_hash=?, active_session_hash=?,
                   device_label=?, device_bound_at=?, last_login=? WHERE id=?""",
                (dev_hash, sess_hash, user_agent[:120], now_str, now_str, uid),
            )
            conn.execute(
                """INSERT INTO user_devices
                   (user_id, device_hash, session_hash, device_label, first_seen_at, last_seen_at, is_active)
                   VALUES (?, ?, ?, ?, ?, ?, 1)""",
                (uid, dev_hash, sess_hash, user_agent[:120], now_str, now_str),
            )
        audit_log("device_bind", "users", uid, {"mode": "initial"}, user_id=uid, owner_id=owner_id, username=uname, device_token=dev_tok)
        return True, None, None, dev_tok, sess_tok

    # Case 2: Same registered device
    if cookie_hash and hmac.compare_digest(cookie_hash, existing_dev_hash):
        sess_tok = secrets.token_urlsafe(32)
        sess_hash = hash_token(sess_tok)
        with db_transaction() as conn:
            conn.execute(
                "UPDATE users SET active_session_hash=?, device_label=?, last_login=? WHERE id=?",
                (sess_hash, user_agent[:120], now_str, uid),
            )
            conn.execute(
                "UPDATE user_devices SET session_hash=?, device_label=?, last_seen_at=? WHERE user_id=? AND device_hash=? AND is_active=1",
                (sess_hash, user_agent[:120], now_str, uid, existing_dev_hash),
            )
        return True, None, None, cookie_device_token, sess_tok

    # Case 3: Different device detected
    cooldown_days = int(current_app.config.get("DEVICE_SWITCH_COOLDOWN_DAYS", 7))
    can_switch, next_allowed = evaluate_device_switch_cooldown(user_row)

    if not switch_device:
        audit_log(
            "login_blocked_device",
            "users",
            uid,
            {"can_switch": can_switch, "next_allowed": next_allowed.isoformat() if next_allowed else None},
            user_id=uid,
            owner_id=owner_id,
            username=uname,
        )
        if can_switch:
            msg = (
                "Akun ini sedang terikat pada perangkat lain (maksimal 1 perangkat aktif). "
                "Centang opsi pindahkan akun ke perangkat ini jika Anda berganti perangkat."
            )
        else:
            msg = (
                f"Akun ini terikat di perangkat lain dan batas ganti perangkat ({cooldown_days} hari) "
                f"masih aktif hingga {next_allowed.strftime('%d %b %Y %H:%M')}."
            )
        return False, "DEVICE_LOCKED", msg, None, None

    if not can_switch:
        audit_log(
            "device_switch_denied",
            "users",
            uid,
            {"next_allowed": next_allowed.isoformat() if next_allowed else None},
            user_id=uid,
            owner_id=owner_id,
            username=uname,
        )
        return (
            False,
            "SWITCH_COOLDOWN",
            f"Ganti perangkat maksimal 1x per {cooldown_days} hari. Coba lagi setelah {next_allowed.strftime('%d %b %Y %H:%M')}.",
            None,
            None,
        )

    # Perform authorized device switch (invalidates previous device & session immediately)
    new_dev_tok = secrets.token_urlsafe(32)
    new_dev_hash = hash_token(new_dev_tok)
    sess_tok = secrets.token_urlsafe(32)
    sess_hash = hash_token(sess_tok)
    with db_transaction() as conn:
        conn.execute(
            """UPDATE users SET active_device_hash=?, active_session_hash=?,
               device_label=?, device_bound_at=?, last_device_switch_at=?, last_login=? WHERE id=?""",
            (new_dev_hash, sess_hash, user_agent[:120], now_str, now_str, now_str, uid),
        )
        conn.execute("UPDATE user_devices SET is_active=0, session_hash=NULL WHERE user_id=?", (uid,))
        conn.execute(
            """INSERT INTO user_devices
               (user_id, device_hash, session_hash, device_label, first_seen_at, last_seen_at, is_active)
               VALUES (?, ?, ?, ?, ?, ?, 1)""",
            (uid, new_dev_hash, sess_hash, user_agent[:120], now_str, now_str),
        )
    audit_log(
        "device_switch",
        "users",
        uid,
        {"device_label": user_agent[:120]},
        user_id=uid,
        owner_id=owner_id,
        username=uname,
        device_token=new_dev_tok,
    )
    return True, None, None, new_dev_tok, sess_tok


def clear_current_device_session(user_id: int, role: str, device_token: str | None) -> None:
    """Clear only the current device's active session on logout."""
    if role == "admin":
        if device_token:
            dev_hash = hash_token(device_token)
            db_execute(
                "UPDATE user_devices SET session_hash=NULL WHERE user_id=? AND device_hash=? AND is_active=1",
                (user_id, dev_hash),
            )
    else:
        db_execute("UPDATE users SET active_session_hash=NULL WHERE id=?", (user_id,))


def verify_active_session_and_device() -> tuple[bool, str | None]:
    """Server-side verification on every protected request."""
    if not current_user or not current_user.is_authenticated:
        return False, "Silakan login terlebih dahulu."
    if not current_user.aktif:
        return False, "Akun Anda dinonaktifkan."

    sid = session.get("sid")
    cookie_name = current_app.config.get("DEVICE_COOKIE_NAME", "sitex_device")
    dev_tok = request.cookies.get(cookie_name)

    conn = open_connection()
    try:
        row = conn.execute(
            "SELECT role, aktif, active_session_hash, active_device_hash FROM users WHERE id=?",
            (current_user.id,),
        ).fetchone()
        if not row or not row["aktif"]:
            return False, "Akun tidak aktif."

        if row["role"] == "admin":
            if not dev_tok:
                audit_log("device_rejected", "users", current_user.id, {"reason": "admin_device_cookie_missing"})
                return False, "Perangkat admin tidak terdaftar atau telah dicabut. Silakan login ulang."
            dev_hash = hash_token(dev_tok)
            dev_rows = conn.execute(
                "SELECT id, device_hash, session_hash FROM user_devices WHERE user_id=? AND is_active=1",
                (current_user.id,),
            ).fetchall()
            matched = None
            for dr in dev_rows:
                if dr["device_hash"] and hmac.compare_digest(dev_hash, dr["device_hash"]):
                    matched = dr
                    break
            if not matched:
                audit_log("device_rejected", "users", current_user.id, {"reason": "admin_device_mismatch"})
                return False, "Perangkat admin tidak terdaftar atau telah dicabut. Silakan login ulang."
            expected_sid_hash = matched["session_hash"]
            if not sid or not expected_sid_hash or not hmac.compare_digest(hash_token(sid), expected_sid_hash):
                audit_log("session_rejected", "users", current_user.id, {"reason": "admin_session_mismatch"})
                return False, "Sesi Anda berakhir. Silakan login ulang."
            return True, None
    finally:
        conn.close()

    expected_sid_hash = row["active_session_hash"]
    expected_dev_hash = row["active_device_hash"]

    if not sid or not expected_sid_hash or not hmac.compare_digest(hash_token(sid), expected_sid_hash):
        audit_log("session_rejected", "users", current_user.id, {"reason": "session_mismatch"})
        return False, "Sesi Anda berakhir karena akun digunakan di perangkat atau sesi lain."

    if not dev_tok or not expected_dev_hash or not hmac.compare_digest(hash_token(dev_tok), expected_dev_hash):
        audit_log("device_rejected", "users", current_user.id, {"reason": "device_mismatch"})
        return False, "Perangkat tidak dikenali. Silakan login ulang."

    return True, None


def _reject_unauthenticated(message: str):
    logout_user()
    session.clear()
    if is_api_request():
        return jsonify({"success": False, "error": "unauthorized", "message": message}), 401
    flash(message, "warning")
    next_path = request.full_path if request.query_string else request.path
    return redirect(url_for("auth.login", next=next_path))


def _reject_expired_subscription():
    if is_api_request():
        return jsonify({
            "success": False,
            "error": "subscription_expired",
            "message": "Langganan Anda berakhir (mode baca saja). Perpanjang untuk mengedit atau menambah data.",
        }), 403
    return render_template("billing/expired.html", title="Langganan Habis — Mode Baca Saja"), 403


def auth_required(fn):
    """Requires authenticated user + valid server-side session token + valid device cookie."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        ok, msg = verify_active_session_and_device()
        if not ok:
            return _reject_unauthenticated(msg or "Silakan login terlebih dahulu.")
        return fn(*args, **kwargs)
    return wrapper


def role_required(*roles):
    def deco(fn):
        @wraps(fn)
        @auth_required
        def wrapper(*args, **kwargs):
            if current_user.role == "admin" or current_user.role in roles:
                return fn(*args, **kwargs)
            if is_api_request():
                return jsonify({"success": False, "error": "forbidden", "message": "Akses ditolak."}), 403
            flash("Anda tidak memiliki izin untuk mengakses halaman ini.", "danger")
            return redirect(url_for("dashboard.index"))
        return wrapper
    return deco


def admin_only(fn):
    return role_required("admin")(fn)


def subscription_write_required(fn):
    """
    Allows GET/HEAD browsing in read-only mode when subscription is expired/inactive,
    and blocks mutations (or explicit write-only views when write_methods='ALL') with 403.
    """
    @wraps(fn)
    @auth_required
    def wrapper(*args, **kwargs):
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and not current_user.has_active_subscription:
            return _reject_expired_subscription()
        return fn(*args, **kwargs)
    return wrapper


def active_subscription_required(fn):
    """Blocks both GET and POST for mutation-only pages (like /new forms) when subscription is inactive/expired."""
    @wraps(fn)
    @auth_required
    def wrapper(*args, **kwargs):
        if not current_user.has_active_subscription:
            return _reject_expired_subscription()
        return fn(*args, **kwargs)
    return wrapper


# ============================================================
#  PASSWORD MANAGEMENT & RESET TOKENS
# ============================================================
def rotate_current_device_session(user_id: int, role: str, device_token: str | None) -> str:
    """Rotate current device session token and invalidate all other sessions after password change."""
    new_sid = secrets.token_urlsafe(32)
    new_sid_hash = hash_token(new_sid)
    dev_hash = hash_token(device_token) if device_token else None
    with db_transaction() as conn:
        if role == "admin":
            conn.execute("UPDATE user_devices SET session_hash=NULL WHERE user_id=?", (user_id,))
            if dev_hash:
                conn.execute(
                    "UPDATE user_devices SET session_hash=? WHERE user_id=? AND device_hash=? AND is_active=1",
                    (new_sid_hash, user_id, dev_hash),
                )
        else:
            conn.execute("UPDATE users SET active_session_hash=? WHERE id=?", (new_sid_hash, user_id))
            if dev_hash:
                conn.execute(
                    "UPDATE user_devices SET session_hash=? WHERE user_id=? AND device_hash=? AND is_active=1",
                    (new_sid_hash, user_id, dev_hash),
                )
    session["sid"] = new_sid
    return new_sid


def create_password_reset_token(user_id: int, created_by: str = "self") -> tuple[str, str]:
    raw_tok = secrets.token_urlsafe(32)
    tok_hash = hash_token(raw_tok)
    exp_mins = max(5, int(current_app.config.get("PASSWORD_RESET_EXPIRY_MINUTES", 30)))
    now_dt = datetime.now()
    expires_at = (now_dt + timedelta(minutes=exp_mins)).strftime("%Y-%m-%d %H:%M:%S")
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    with db_transaction() as conn:
        conn.execute(
            "UPDATE password_reset_tokens SET used_at=? WHERE user_id=? AND used_at IS NULL",
            (now_str, user_id),
        )
        conn.execute(
            """INSERT INTO password_reset_tokens (user_id, token_hash, expires_at, created_by, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (user_id, tok_hash, expires_at, created_by[:64], now_str),
        )
    return raw_tok, expires_at


def verify_password_reset_token(raw_token: str) -> dict | None:
    tok = (raw_token or "").strip()
    if len(tok) < 16:
        return None
    tok_hash = hash_token(tok)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row = db_execute(
        """SELECT t.id, t.user_id, t.expires_at, u.username, u.email, u.aktif
           FROM password_reset_tokens t
           JOIN users u ON u.id = t.user_id
           WHERE t.token_hash=? AND t.used_at IS NULL AND t.expires_at >= ? AND u.aktif=1""",
        (tok_hash, now_str),
        fetch="one",
    )
    return row


def consume_password_reset_token(token_id: int, user_id: int, new_password_hash: str) -> None:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db_transaction() as conn:
        conn.execute("UPDATE password_reset_tokens SET used_at=? WHERE id=?", (now_str, token_id))
        conn.execute(
            "UPDATE users SET password_hash=?, active_session_hash=NULL WHERE id=?",
            (new_password_hash, user_id),
        )
        conn.execute("UPDATE user_devices SET session_hash=NULL WHERE user_id=?", (user_id,))


def try_send_reset_email(to_email: str | None, reset_url: str, username: str) -> bool:
    host = (current_app.config.get("SMTP_HOST") or "").strip()
    user = (current_app.config.get("SMTP_USER") or "").strip()
    pw = (current_app.config.get("SMTP_PASS") or "").strip()
    sender = (current_app.config.get("SMTP_FROM") or user).strip()
    port = int(current_app.config.get("SMTP_PORT", 587))
    if not (host and user and pw and to_email):
        return False
    try:
        import smtplib
        from email.message import EmailMessage

        msg = EmailMessage()
        msg["Subject"] = f"Reset Password {current_app.config.get('APP_NAME', 'SiteX Inventaris')}"
        msg["From"] = sender
        msg["To"] = to_email
        msg.set_content(
            f"Halo {username},\n\n"
            f"Klik tautan berikut untuk membuat password baru (berlaku sementara):\n{reset_url}\n\n"
            "Jika Anda tidak meminta reset password, abaikan email ini."
        )
        with smtplib.SMTP(host, port, timeout=10) as srv:
            srv.starttls()
            srv.login(user, pw)
            srv.send_message(msg)
        return True
    except Exception:
        return False
