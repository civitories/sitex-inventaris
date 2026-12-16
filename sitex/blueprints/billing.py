import io

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from sitex.security import auth_required
from sitex.services.billing_service import (
    create_checkout_invoice,
    ensure_qris_payload_for_payment,
    get_payment_by_order_id,
    get_user_payments,
    process_midtrans_webhook,
    process_payment_webhook,
    process_tripay_webhook,
    revoke_user_subscription,
    submit_manual_qris_proof,
)

try:
    import qrcode
    from qrcode.image.pil import PilImage
    QRCODE_AVAILABLE = True
except ImportError:
    QRCODE_AVAILABLE = False

bp = Blueprint("billing", __name__)


def _get_owned_payment_or_404(order_id: str) -> dict:
    payment = get_payment_by_order_id(order_id)
    if not payment:
        abort(404)
    if payment["user_id"] != current_user.id and current_user.role != "admin":
        abort(404)
    return payment


@bp.route("/pricing", methods=["GET"])
def pricing():
    price_idr = int(current_app.config.get("SUBSCRIPTION_PRICE_IDR", 9900))
    days = int(current_app.config.get("SUBSCRIPTION_DAYS", 30))
    return render_template("billing/pricing.html", title="Paket Langganan", price_idr=price_idr, days=days)


@bp.route("/billing", methods=["GET"])
@auth_required
def billing_home():
    payments = get_user_payments(current_user.id)
    price_idr = int(current_app.config.get("SUBSCRIPTION_PRICE_IDR", 9900))
    days = int(current_app.config.get("SUBSCRIPTION_DAYS", 30))
    return render_template(
        "billing/index.html",
        title="Langganan & Tagihan",
        payments=payments,
        price_idr=price_idr,
        days=days,
    )


@bp.route("/billing/checkout", methods=["POST"])
@auth_required
def billing_checkout():
    invoice = create_checkout_invoice(current_user.id, current_user.tenant_id, current_user.username)
    flash(
        f"Tagihan QRIS {invoice['order_id']} (Rp {invoice['amount']:,}) dibuat. "
        "Scan QRIS di bawah untuk mengaktifkan paket secara otomatis.",
        "info",
    )
    return redirect(url_for("billing.pay_qris", order_id=invoice["order_id"]))


@bp.route("/billing/pay/<order_id>", methods=["GET"])
@auth_required
def pay_qris(order_id):
    payment = ensure_qris_payload_for_payment(_get_owned_payment_or_404(order_id))
    return render_template(
        "billing/pay_qris.html",
        title=f"Pembayaran QRIS {payment['order_id']}",
        payment=payment,
        merchant_name=current_app.config.get("QRIS_MERCHANT_NAME", "SITEX INVENTARIS"),
        merchant_nmid=current_app.config.get("QRIS_NMID", "ID1026665385492"),
        has_static_qris=bool((current_app.config.get("QRIS_STATIC_STRING") or "").strip()),
        qr_ready=QRCODE_AVAILABLE,
    )


@bp.route("/billing/pay/<order_id>/qr.png", methods=["GET"])
@auth_required
def pay_qris_image(order_id):
    payment = ensure_qris_payload_for_payment(_get_owned_payment_or_404(order_id))
    if not QRCODE_AVAILABLE:
        abort(404)
    payload = payment.get("qris_payload") or payment["order_id"]
    img = qrcode.make(payload, image_factory=PilImage)
    bio = io.BytesIO()
    img.save(bio, "PNG")
    bio.seek(0)
    return send_file(bio, mimetype="image/png", download_name=f"qris_{payment['order_id']}.png")


@bp.route("/billing/pay/<order_id>/qr-static.png", methods=["GET"])
@auth_required
def pay_qris_static_image(order_id):
    payment = _get_owned_payment_or_404(order_id)
    static_qris = (current_app.config.get("QRIS_STATIC_STRING") or "").strip()
    if not QRCODE_AVAILABLE or not static_qris:
        abort(404)
    img = qrcode.make(static_qris, image_factory=PilImage)
    bio = io.BytesIO()
    img.save(bio, "PNG")
    bio.seek(0)
    return send_file(bio, mimetype="image/png", download_name=f"qris_static_{payment['order_id']}.png")


@bp.route("/billing/pay/<order_id>/confirm-proof", methods=["POST"])
@auth_required
def pay_qris_confirm_proof(order_id):
    payment = _get_owned_payment_or_404(order_id)
    if payment["status"] == "PAID":
        flash("Tagihan ini sudah berstatus LUNAS.", "success")
        return redirect(url_for("billing.pay_qris", order_id=order_id))
    ref_note = request.form.get("payment_ref", "")
    try:
        submit_manual_qris_proof(payment, current_user.id, current_user.username, ref_note)
        flash("Konfirmasi pembayaran terkirim ke admin SiteX. Akun akan segera aktif setelah diverifikasi.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("billing.pay_qris", order_id=order_id))


@bp.route("/billing/api/status/<order_id>", methods=["GET"])
@auth_required
def billing_api_status(order_id):
    payment = _get_owned_payment_or_404(order_id)
    return jsonify({
        "success": True,
        "order_id": payment["order_id"],
        "status": payment["status"],
        "paid_at": payment.get("paid_at"),
        "is_paid": payment["status"] == "PAID",
    })


@bp.route("/pricing/subscribe", methods=["POST"])
@auth_required
def pricing_subscribe():
    return billing_checkout()


@bp.route("/pricing/cancel", methods=["POST"])
@auth_required
def pricing_cancel():
    revoke_user_subscription(current_user.id, actor_username=current_user.username)
    flash("Langganan dihentikan. Data Anda tetap tersimpan dan masih dapat dilihat dalam mode baca saja.", "warning")
    return redirect(url_for("billing.billing_home"))


@bp.route("/billing/expired", methods=["GET"])
@auth_required
def expired():
    price_idr = int(current_app.config.get("SUBSCRIPTION_PRICE_IDR", 9900))
    days = int(current_app.config.get("SUBSCRIPTION_DAYS", 30))
    return render_template("billing/expired.html", title="Langganan Berakhir", price_idr=price_idr, days=days)


@bp.route("/webhook/payment", methods=["POST"])
def payment_webhook():
    raw_body = request.get_data()
    sig_header = request.headers.get("X-Signature") or request.headers.get("X-Callback-Signature")
    status_code, payload = process_payment_webhook(raw_body, sig_header)
    return jsonify(payload), status_code


@bp.route("/webhook/midtrans", methods=["POST"])
def midtrans_webhook():
    status_code, payload = process_midtrans_webhook(request.get_data())
    return jsonify(payload), status_code


@bp.route("/webhook/tripay", methods=["POST"])
def tripay_webhook():
    sig_header = request.headers.get("X-Callback-Signature")
    status_code, payload = process_tripay_webhook(request.get_data(), sig_header)
    return jsonify(payload), status_code
