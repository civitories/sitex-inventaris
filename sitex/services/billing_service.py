import base64
import hashlib
import hmac
import json
import logging
from datetime import date, datetime, timedelta
from uuid import uuid4

import requests
from flask import current_app

from sitex.db import db_execute, db_transaction
from sitex.services.audit_service import audit_log, create_notification

log = logging.getLogger("sitex.billing")


def crc16_ccitt(data: str) -> str:
    """Compute EMVCo standard CRC-16/CCITT-FALSE checksum (4 uppercase hex chars)."""
    crc = 0xFFFF
    for byte in data.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def _tlv(tag: str, value: str) -> str:
    return f"{tag}{len(value):02d}{value}"


def _parse_emv_tlv(raw: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    idx = 0
    while idx + 4 <= len(raw):
        tag = raw[idx:idx + 2]
        len_str = raw[idx + 2:idx + 4]
        if not len_str.isdigit():
            return []
        length = int(len_str)
        val_start = idx + 4
        val_end = val_start + length
        if val_end > len(raw):
            return []
        items.append((tag, raw[val_start:val_end]))
        idx = val_end
    return items if idx == len(raw) else []


def build_dynamic_qris_payload(static_qris: str, amount: int, order_id: str, merchant_name: str) -> str:
    """
    Convert a static QRIS string into an exact-amount dynamic QRIS payload while
    strictly preserving acquirer tags (including Tag 62 terminal label e.g. 0703A01).
    """
    amt_str = str(int(amount))
    static_clean = (static_qris or "").strip()
    if static_clean.startswith("000201"):
        tlvs = _parse_emv_tlv(static_clean)
        if tlvs:
            out_pairs: list[tuple[str, str]] = []
            inserted_54 = False
            for tag, val in tlvs:
                if tag == "63":
                    continue
                if tag == "01":
                    out_pairs.append(("01", "12"))
                    continue
                if tag == "54":
                    continue
                if tag == "58" and not inserted_54:
                    out_pairs.append(("54", amt_str))
                    inserted_54 = True
                out_pairs.append((tag, val))
            if not inserted_54:
                out_pairs.append(("54", amt_str))
            body = "".join(_tlv(t, v) for t, v in out_pairs) + "6304"
            return body + crc16_ccitt(body)

    m_name = re_clean_merchant(merchant_name or "SITEX INVENTARIS")[:25]
    parts = [
        _tlv("00", "01"),
        _tlv("01", "12"),
        _tlv("26", _tlv("00", "ID.CO.QRIS.WWW") + _tlv("01", "936009140000000001") + _tlv("02", "SITEX") + _tlv("03", "UMI")),
        _tlv("52", "7372"),
        _tlv("53", "360"),
        _tlv("54", amt_str),
        _tlv("58", "ID"),
        _tlv("59", m_name),
        _tlv("60", "SAMARINDA"),
        _tlv("61", "75119"),
        _tlv("62", _tlv("05", order_id[:25])),
    ]
    body = "".join(parts) + "6304"
    return body + crc16_ccitt(body)


def re_clean_merchant(text: str) -> str:
    cleaned = "".join(c for c in text.upper() if c.isalnum() or c == " ").strip()
    return cleaned or "SITEX INVENTARIS"


def _charge_midtrans_qris(order_id: str, amount: int, server_key: str, is_prod: bool) -> tuple[str | None, str | None, str | None]:
    base = "https://api.midtrans.com" if is_prod else "https://api.sandbox.midtrans.com"
    auth_b64 = base64.b64encode(f"{server_key}:".encode("utf-8")).decode("ascii")
    try:
        r = requests.post(
            f"{base}/v2/charge",
            headers={"Authorization": f"Basic {auth_b64}", "Content-Type": "application/json", "Accept": "application/json"},
            json={
                "payment_type": "qris",
                "transaction_details": {"order_id": order_id, "gross_amount": int(amount)},
                "qris": {"acquirer": "gopay"},
            },
            timeout=10,
        )
        r.raise_for_status()
        data = r.json()
        qr_str = data.get("qr_string")
        qr_url = next((a.get("url") for a in (data.get("actions") or []) if a.get("name") == "generate-qr-code"), None)
        return qr_str, qr_url, data.get("transaction_id")
    except Exception as exc:
        log.warning("Midtrans QRIS charge gagal, gunakan QRIS lokal fallback: %s", exc)
        return None, None, None


def _charge_tripay_qris(
    order_id: str,
    amount: int,
    username: str,
    api_key: str,
    private_key: str,
    merchant_code: str,
    is_prod: bool,
) -> tuple[str | None, str | None, str | None]:
    base = "https://tripay.co.id/api" if is_prod else "https://tripay.co.id/api-sandbox"
    sig = hmac.new(private_key.encode("utf-8"), f"{merchant_code}{order_id}{int(amount)}".encode("utf-8"), hashlib.sha256).hexdigest()
    try:
        r = requests.post(
            f"{base}/transaction/create",
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            json={
                "method": "QRIS",
                "merchant_ref": order_id,
                "amount": int(amount),
                "customer_name": username,
                "customer_email": f"{username}@sitex.local",
                "order_items": [{"name": "Langganan SiteX Inventaris 30 Hari", "price": int(amount), "quantity": 1}],
                "signature": sig,
            },
            timeout=10,
        )
        r.raise_for_status()
        data = r.json().get("data") or {}
        return data.get("qr_string"), data.get("checkout_url") or data.get("qr_url"), data.get("reference")
    except Exception as exc:
        log.warning("Tripay QRIS create gagal, gunakan QRIS lokal fallback: %s", exc)
        return None, None, None


def create_checkout_invoice(user_id: int, owner_id: int, username: str) -> dict:
    amount = int(current_app.config.get("SUBSCRIPTION_PRICE_IDR", 9900))
    days = int(current_app.config.get("SUBSCRIPTION_DAYS", 30))
    order_id = f"STX-{datetime.now():%Y%m%d}-{uuid4().hex[:8].upper()}"
    now_dt = datetime.now()
    now = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    expires_at = (now_dt + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")

    provider = (current_app.config.get("PAYMENT_GATEWAY_PROVIDER") or "qris_static_hmac").strip().lower()
    qris_payload = None
    payment_url = None
    external_ref = None
    active_provider = "qris_hmac"

    if provider == "midtrans" and current_app.config.get("MIDTRANS_SERVER_KEY"):
        qris_payload, payment_url, external_ref = _charge_midtrans_qris(
            order_id,
            amount,
            current_app.config["MIDTRANS_SERVER_KEY"],
            bool(current_app.config.get("MIDTRANS_IS_PRODUCTION")),
        )
        if qris_payload or payment_url:
            active_provider = "midtrans_qris"
    elif (
        provider == "tripay"
        and current_app.config.get("TRIPAY_API_KEY")
        and current_app.config.get("TRIPAY_PRIVATE_KEY")
        and current_app.config.get("TRIPAY_MERCHANT_CODE")
    ):
        qris_payload, payment_url, external_ref = _charge_tripay_qris(
            order_id,
            amount,
            username,
            current_app.config["TRIPAY_API_KEY"],
            current_app.config["TRIPAY_PRIVATE_KEY"],
            current_app.config["TRIPAY_MERCHANT_CODE"],
            bool(current_app.config.get("TRIPAY_IS_PRODUCTION")),
        )
        if qris_payload or payment_url:
            active_provider = "tripay_qris"

    if not qris_payload:
        qris_payload = build_dynamic_qris_payload(
            current_app.config.get("QRIS_STATIC_STRING", ""),
            amount,
            order_id,
            current_app.config.get("QRIS_MERCHANT_NAME", "SITEX INVENTARIS UNMUL"),
        )

    db_execute(
        """INSERT INTO payments
           (order_id, user_id, amount, currency, duration_days, provider, payment_method,
            status, external_ref, qris_payload, payment_url, expires_at, created_at)
           VALUES (?, ?, ?, 'IDR', ?, ?, 'qris', 'PENDING', ?, ?, ?, ?, ?)""",
        (order_id, user_id, amount, days, active_provider, external_ref, qris_payload, payment_url, expires_at, now),
    )
    audit_log(
        "payment_initiated",
        "payments",
        order_id,
        {"amount": amount, "duration_days": days, "provider": active_provider},
        user_id=user_id,
        owner_id=owner_id,
        username=username,
    )
    return {
        "order_id": order_id,
        "amount": amount,
        "duration_days": days,
        "provider": active_provider,
        "payment_method": "qris",
        "qris_payload": qris_payload,
        "payment_url": payment_url,
        "expires_at": expires_at,
        "status": "PENDING",
        "created_at": now,
    }


def get_payment_by_order_id(order_id: str) -> dict | None:
    return db_execute("SELECT * FROM payments WHERE order_id=?", (order_id,), fetch="one")


def ensure_qris_payload_for_payment(payment: dict) -> dict:
    """Refresh pending local QRIS payload if static QRIS config was updated."""
    static_qris = (current_app.config.get("QRIS_STATIC_STRING") or "").strip()
    if (
        payment
        and payment.get("status") == "PENDING"
        and payment.get("provider") in ("qris_hmac", "manual_hmac")
        and static_qris.startswith("000201")
        and "ID1026665385492" not in (payment.get("qris_payload") or "")
    ):
        updated_qris = build_dynamic_qris_payload(
            static_qris,
            int(payment["amount"]),
            payment["order_id"],
            current_app.config.get("QRIS_MERCHANT_NAME", "SITEX INVENTARIS"),
        )
        db_execute("UPDATE payments SET qris_payload=? WHERE id=?", (updated_qris, payment["id"]))
        payment = dict(payment)
        payment["qris_payload"] = updated_qris
    return payment


def submit_manual_qris_proof(payment: dict, user_id: int, username: str, ref_note: str) -> None:
    cleaned = (ref_note or "").strip()[:120]
    if not cleaned:
        raise ValueError("Masukkan nomor referensi transaksi atau nama pengirim QRIS.")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    meta = json.dumps({"customer_proof": cleaned, "submitted_at": now_str, "by": username}, ensure_ascii=False)
    db_execute(
        "UPDATE payments SET external_ref=?, payload_json=? WHERE id=? AND status='PENDING'",
        (cleaned, meta, payment["id"]),
    )
    audit_log(
        "payment_proof_submitted",
        "payments",
        payment["order_id"],
        {"ref": cleaned},
        user_id=user_id,
        owner_id=user_id,
        username=username,
    )
    admins = db_execute("SELECT id FROM users WHERE role='admin' AND aktif=1", fetch="all") or []
    for adm in admins:
        create_notification(
            adm["id"],
            "billing",
            f"Konfirmasi Bayar QRIS {payment['order_id']}",
            f"User {username} mengirim bukti/ref '{cleaned}' (Rp {int(payment['amount']):,}).",
            "/admin/subscriptions",
            user_role="admin",
        )


def compute_webhook_signature(raw_body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def verify_webhook_signature(raw_body: bytes, provided_sig: str | None) -> bool:
    secret = current_app.config.get("PAYMENT_WEBHOOK_SECRET", "")
    if not secret or not provided_sig:
        return False
    sig = provided_sig.strip()
    if sig.lower().startswith("sha256="):
        sig = sig[7:].strip()
    expected = compute_webhook_signature(raw_body, secret)
    return hmac.compare_digest(expected.lower(), sig.lower())


def activate_user_subscription(user_id: int, duration_days: int, actor_username: str | None = None, source: str = "webhook") -> str:
    today = date.today()
    with db_transaction() as conn:
        user = conn.execute(
            "SELECT id, username, owner_id, premium_since, premium_until FROM users WHERE id=?",
            (user_id,),
        ).fetchone()
        if not user:
            raise ValueError("User tidak ditemukan.")
        base_date = today
        if user["premium_until"]:
            try:
                cur_until = date.fromisoformat(str(user["premium_until"])[:10])
                if cur_until >= today:
                    base_date = cur_until
            except ValueError:
                pass
        new_until = (base_date + timedelta(days=duration_days)).isoformat()
        since = user["premium_since"] or today.isoformat()
        conn.execute(
            """UPDATE users SET is_premium=1, subscription_status='active',
               premium_since=?, premium_until=? WHERE id=?""",
            (since, new_until, user_id),
        )
    audit_log(
        "subscription_activated",
        "users",
        user_id,
        {"until": new_until, "duration_days": duration_days, "source": source},
        user_id=user_id,
        owner_id=user["owner_id"] or user_id,
        username=actor_username or user["username"],
    )
    return new_until


def revoke_user_subscription(user_id: int, actor_username: str | None = None) -> None:
    with db_transaction() as conn:
        user = conn.execute("SELECT id, username, owner_id, role FROM users WHERE id=?", (user_id,)).fetchone()
        if not user or user["role"] == "admin":
            return
        conn.execute(
            "UPDATE users SET is_premium=0, subscription_status='expired' WHERE id=?",
            (user_id,),
        )
    audit_log(
        "subscription_revoked",
        "users",
        user_id,
        {},
        user_id=user_id,
        owner_id=user["owner_id"] or user_id,
        username=actor_username or user["username"],
    )


def _finalize_paid_payment(payment: dict, paid_amount: int, external_ref: str | None, payload: dict, source_label: str) -> tuple[int, dict]:
    order_id = payment["order_id"]
    if paid_amount != int(payment["amount"]):
        audit_log(
            "webhook_rejected",
            "payments",
            order_id,
            {"reason": "amount_mismatch", "expected": payment["amount"], "got": paid_amount, "source": source_label},
            user_id=payment["user_id"],
        )
        return 400, {"ok": False, "error": "Nominal pembayaran tidak sesuai."}

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db_transaction() as conn:
        conn.execute(
            """UPDATE payments SET status='PAID', external_ref=COALESCE(?, external_ref), signature_valid=1,
               payload_json=?, paid_at=? WHERE id=?""",
            (external_ref, json.dumps(payload, ensure_ascii=False)[:2000], now_str, payment["id"]),
        )
    new_until = activate_user_subscription(
        payment["user_id"],
        int(payment["duration_days"] or 30),
        actor_username=source_label,
        source=source_label,
    )
    audit_log(
        "payment_paid",
        "payments",
        order_id,
        {"amount": paid_amount, "premium_until": new_until, "external_ref": external_ref, "source": source_label},
        user_id=payment["user_id"],
    )
    return 200, {"ok": True, "order_id": order_id, "status": "PAID", "premium_until": new_until}


def process_payment_webhook(raw_body: bytes, signature_header: str | None) -> tuple[int, dict]:
    if not verify_webhook_signature(raw_body, signature_header):
        audit_log("webhook_rejected", "payments", None, {"reason": "invalid_signature"})
        return 401, {"ok": False, "error": "Signature webhook tidak valid."}

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        audit_log("webhook_rejected", "payments", None, {"reason": "invalid_json"})
        return 400, {"ok": False, "error": "Payload JSON tidak valid."}

    order_id = str(payload.get("order_id", "")).strip()
    status_raw = str(payload.get("status", "")).strip().upper()
    external_ref = str(payload.get("external_ref", "")).strip() or None
    try:
        paid_amount = int(payload.get("amount", 0))
    except (ValueError, TypeError):
        paid_amount = 0

    if not order_id:
        return 400, {"ok": False, "error": "order_id wajib diisi."}

    payment = get_payment_by_order_id(order_id)
    if not payment:
        audit_log("webhook_rejected", "payments", order_id, {"reason": "order_not_found"})
        return 404, {"ok": False, "error": "Order tidak ditemukan."}

    if payment["status"] == "PAID":
        return 200, {"ok": True, "already_processed": True, "order_id": order_id}

    if status_raw in {"PAID", "SETTLED", "SUCCESS"}:
        return _finalize_paid_payment(payment, paid_amount, external_ref, payload, "payment_webhook")

    if status_raw in {"FAILED", "EXPIRED", "CANCELLED"}:
        db_execute(
            """UPDATE payments SET status=?, external_ref=?, signature_valid=1, payload_json=? WHERE id=?""",
            (status_raw, external_ref, json.dumps(payload, ensure_ascii=False)[:2000], payment["id"]),
        )
        audit_log(
            "payment_failed",
            "payments",
            order_id,
            {"status": status_raw},
            user_id=payment["user_id"],
        )
        return 200, {"ok": True, "order_id": order_id, "status": status_raw}

    return 400, {"ok": False, "error": "Status pembayaran tidak dikenali."}


def process_midtrans_webhook(raw_body: bytes) -> tuple[int, dict]:
    server_key = (current_app.config.get("MIDTRANS_SERVER_KEY") or "").strip()
    if not server_key:
        return 503, {"ok": False, "error": "MIDTRANS_SERVER_KEY belum dikonfigurasi."}
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return 400, {"ok": False, "error": "Payload JSON tidak valid."}

    order_id = str(payload.get("order_id", "")).strip()
    status_code = str(payload.get("status_code", "")).strip()
    gross_amount = str(payload.get("gross_amount", "")).strip()
    sig_key = str(payload.get("signature_key", "")).strip().lower()
    expected_sig = hashlib.sha512(f"{order_id}{status_code}{gross_amount}{server_key}".encode("utf-8")).hexdigest().lower()

    if not sig_key or not hmac.compare_digest(expected_sig, sig_key):
        audit_log("webhook_rejected", "payments", order_id or None, {"reason": "midtrans_invalid_signature"})
        return 401, {"ok": False, "error": "Signature Midtrans tidak valid."}

    payment = get_payment_by_order_id(order_id)
    if not payment:
        return 404, {"ok": False, "error": "Order tidak ditemukan."}
    if payment["status"] == "PAID":
        return 200, {"ok": True, "already_processed": True, "order_id": order_id}

    tx_status = str(payload.get("transaction_status", "")).strip().lower()
    fraud_status = str(payload.get("fraud_status", "accept")).strip().lower()
    ext_ref = str(payload.get("transaction_id", "")).strip() or None
    try:
        paid_amount = round(float(gross_amount))
    except (ValueError, TypeError):
        paid_amount = 0

    if (tx_status == "settlement" or (tx_status == "capture" and fraud_status == "accept")):
        return _finalize_paid_payment(payment, paid_amount, ext_ref, payload, "midtrans_webhook")
    if tx_status in {"expire", "cancel", "deny"}:
        mapped = "EXPIRED" if tx_status == "expire" else "FAILED"
        db_execute(
            "UPDATE payments SET status=?, external_ref=COALESCE(?, external_ref), signature_valid=1, payload_json=? WHERE id=?",
            (mapped, ext_ref, json.dumps(payload, ensure_ascii=False)[:2000], payment["id"]),
        )
        return 200, {"ok": True, "order_id": order_id, "status": mapped}
    return 200, {"ok": True, "order_id": order_id, "status": tx_status.upper() or "PENDING"}


def process_tripay_webhook(raw_body: bytes, callback_sig: str | None) -> tuple[int, dict]:
    private_key = (current_app.config.get("TRIPAY_PRIVATE_KEY") or "").strip()
    if not private_key:
        return 503, {"ok": False, "error": "TRIPAY_PRIVATE_KEY belum dikonfigurasi."}
    expected_sig = hmac.new(private_key.encode("utf-8"), raw_body, hashlib.sha256).hexdigest().lower()
    if not callback_sig or not hmac.compare_digest(expected_sig, callback_sig.strip().lower()):
        audit_log("webhook_rejected", "payments", None, {"reason": "tripay_invalid_signature"})
        return 401, {"ok": False, "error": "Signature Tripay tidak valid."}

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return 400, {"ok": False, "error": "Payload JSON tidak valid."}

    order_id = str(payload.get("merchant_ref", "")).strip()
    if not order_id:
        return 400, {"ok": False, "error": "merchant_ref wajib diisi."}

    payment = get_payment_by_order_id(order_id)
    if not payment:
        return 404, {"ok": False, "error": "Order tidak ditemukan."}
    if payment["status"] == "PAID":
        return 200, {"ok": True, "already_processed": True, "order_id": order_id}

    status_raw = str(payload.get("status", "")).strip().upper()
    ext_ref = str(payload.get("reference", "")).strip() or None
    try:
        paid_amount = int(payload.get("total_amount") or payload.get("amount") or 0)
    except (ValueError, TypeError):
        paid_amount = 0

    if status_raw == "PAID":
        return _finalize_paid_payment(payment, paid_amount, ext_ref, payload, "tripay_webhook")
    if status_raw in {"EXPIRED", "FAILED"}:
        db_execute(
            "UPDATE payments SET status=?, external_ref=COALESCE(?, external_ref), signature_valid=1, payload_json=? WHERE id=?",
            (status_raw, ext_ref, json.dumps(payload, ensure_ascii=False)[:2000], payment["id"]),
        )
        return 200, {"ok": True, "order_id": order_id, "status": status_raw}
    return 200, {"ok": True, "order_id": order_id, "status": status_raw or "PENDING"}


def get_user_payments(user_id: int) -> list[dict]:
    return db_execute(
        "SELECT * FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 30",
        (user_id,),
        fetch="all",
    ) or []
