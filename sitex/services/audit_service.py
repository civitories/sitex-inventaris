import hashlib
import json
import logging
from datetime import datetime

from flask import has_request_context, request
from flask_login import current_user

from sitex.db import db_execute

log = logging.getLogger("sitex.audit")


def _device_prefix(raw_token: str | None) -> str | None:
    if not raw_token:
        return None
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()[:12]


def audit_log(
    aksi: str,
    entitas: str,
    entitas_id=None,
    detail: dict | None = None,
    user_id: int | None = None,
    owner_id: int | None = None,
    username: str | None = None,
    device_token: str | None = None,
) -> None:
    """Record security, billing, and data mutation events to audit_log."""
    uid = user_id
    oid = owner_id
    uname = username
    ip_addr = None
    ua = None
    dev_pref = None

    if has_request_context():
        ip_addr = request.remote_addr
        ua = (request.headers.get("User-Agent") or "")[:200]
        if device_token is None:
            from flask import current_app
            device_token = request.cookies.get(current_app.config.get("DEVICE_COOKIE_NAME", "sitex_device"))
        dev_pref = _device_prefix(device_token)
        try:
            if current_user and current_user.is_authenticated:
                uid = uid if uid is not None else current_user.id
                oid = oid if oid is not None else current_user.tenant_id
                uname = uname or current_user.username
        except Exception:
            pass
    elif device_token:
        dev_pref = _device_prefix(device_token)

    uname = uname or "anon"
    try:
        db_execute(
            """INSERT INTO audit_log
               (user_id, owner_id, user, aksi, entitas, entitas_id,
                ip_address, user_agent, device_prefix, detail, waktu)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                uid,
                oid,
                uname,
                aksi,
                entitas,
                str(entitas_id) if entitas_id is not None else None,
                ip_addr,
                ua,
                dev_pref,
                json.dumps(detail or {}, ensure_ascii=False)[:2000],
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
    except Exception as e:
        log.warning("audit_log gagal: %s", e)


def create_notification(
    owner_id: int | None,
    kategori: str,
    judul: str,
    pesan: str,
    link: str | None = None,
    user_role: str | None = None,
) -> None:
    try:
        db_execute(
            """INSERT INTO notifications
               (owner_id, user_role, kategori, judul, pesan, link, is_read, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 0, ?)""",
            (
                owner_id,
                user_role,
                kategori,
                judul,
                pesan,
                link,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
    except Exception as e:
        log.warning("create_notification gagal: %s", e)


def get_unread_notifications(owner_id: int | None, role: str | None = None) -> list[dict]:
    if not owner_id:
        return []
    try:
        if role:
            return db_execute(
                """SELECT * FROM notifications
                   WHERE is_read=0 AND owner_id=? AND (user_role IS NULL OR user_role=?)
                   ORDER BY id DESC LIMIT 20""",
                (owner_id, role),
                fetch="all",
            ) or []
        return db_execute(
            """SELECT * FROM notifications
               WHERE is_read=0 AND owner_id=?
               ORDER BY id DESC LIMIT 20""",
            (owner_id,),
            fetch="all",
        ) or []
    except Exception:
        return []


def count_unread_notifications(owner_id: int | None, role: str | None = None) -> int:
    if not owner_id:
        return 0
    try:
        if role:
            row = db_execute(
                """SELECT COUNT(*) c FROM notifications
                   WHERE is_read=0 AND owner_id=? AND (user_role IS NULL OR user_role=?)""",
                (owner_id, role),
                fetch="one",
            )
        else:
            row = db_execute(
                "SELECT COUNT(*) c FROM notifications WHERE is_read=0 AND owner_id=?",
                (owner_id,),
                fetch="one",
            )
        return int(row["c"]) if row else 0
    except Exception:
        return 0
