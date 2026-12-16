from datetime import datetime

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from werkzeug.security import generate_password_hash

from sitex.constants import ROLE_COLOR, USER_ROLES
from sitex.db import db_execute, db_transaction
from sitex.security import admin_only, create_password_reset_token, validate_password_strength
from sitex.services.audit_service import audit_log
from sitex.services.billing_service import activate_user_subscription, revoke_user_subscription

bp = Blueprint("admin", __name__)


@bp.route("/users", methods=["GET", "POST"])
@admin_only
def users_admin():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        nama = request.form.get("nama_lengkap", "").strip()
        email = request.form.get("email", "").strip() or None
        role = request.form.get("role", "engineer").strip()
        if role not in USER_ROLES:
            flash("Peran user tidak valid.", "danger")
            return redirect(url_for("admin.users_admin"))
        if not username:
            flash("Username wajib diisi.", "danger")
            return redirect(url_for("admin.users_admin"))

        existing = db_execute("SELECT * FROM users WHERE username=?", (username,), fetch="one")
        if existing:
            if password:
                pw_err = validate_password_strength(password)
                if pw_err:
                    flash(pw_err, "danger")
                    return redirect(url_for("admin.users_admin"))
                db_execute(
                    "UPDATE users SET password_hash=?, nama_lengkap=?, email=?, role=? WHERE id=?",
                    (generate_password_hash(password), nama, email, role, existing["id"]),
                )
            else:
                db_execute(
                    "UPDATE users SET nama_lengkap=?, email=?, role=? WHERE id=?",
                    (nama, email, role, existing["id"]),
                )
            audit_log("update", "users", existing["id"], {"username": username, "role": role})
            flash(f"User {username} diperbarui.", "success")
        else:
            pw_err = validate_password_strength(password)
            if pw_err:
                flash(f"Untuk user baru: {pw_err}", "danger")
                return redirect(url_for("admin.users_admin"))
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            uid = db_execute(
                """INSERT INTO users (username, email, password_hash, nama_lengkap, role, aktif, subscription_status, created_at)
                   VALUES (?, ?, ?, ?, ?, 1, 'inactive', ?)""",
                (username, email, generate_password_hash(password), nama, role, now),
            )
            audit_log("create", "users", uid, {"username": username, "role": role})
            flash(f"User {username} berhasil ditambahkan.", "success")
        return redirect(url_for("admin.users_admin"))

    rows = db_execute(
        """SELECT u.id, u.username, u.email, u.nama_lengkap, u.role, u.aktif,
                  COALESCE(u.is_premium, 0) AS is_premium, u.subscription_status,
                  u.premium_until, u.last_login, u.device_bound_at,
                  (SELECT COUNT(*) FROM user_devices d WHERE d.user_id=u.id AND d.is_active=1) AS active_device_count
           FROM users u ORDER BY u.id""",
        fetch="all",
    ) or []
    return render_template(
        "admin/users.html",
        title="Manajemen User",
        users=rows,
        roles=USER_ROLES,
        role_colors=ROLE_COLOR,
        admin_max_devices=max(1, int(current_app.config.get("ADMIN_MAX_CONCURRENT_DEVICES", 5))),
    )


@bp.route("/users/<int:uid>/toggle", methods=["POST"])
@admin_only
def users_admin_toggle(uid):
    if uid == current_user.id:
        flash("Tidak dapat menonaktifkan akun sendiri.", "danger")
        return redirect(url_for("admin.users_admin"))
    row = db_execute("SELECT id, aktif FROM users WHERE id=?", (uid,), fetch="one")
    if row:
        new_val = 0 if row["aktif"] else 1
        with db_transaction() as conn:
            conn.execute("UPDATE users SET aktif=?, active_session_hash=NULL WHERE id=?", (new_val, uid))
            conn.execute("UPDATE user_devices SET session_hash=NULL WHERE user_id=?", (uid,))
        audit_log("toggle_active", "users", uid, {"aktif": new_val})
        flash("Status aktif user diperbarui.", "success")
    return redirect(url_for("admin.users_admin"))


@bp.route("/admin/users/<int:uid>/reset-device", methods=["POST"])
@admin_only
def reset_user_device(uid):
    row = db_execute("SELECT id, username FROM users WHERE id=?", (uid,), fetch="one")
    if row:
        with db_transaction() as conn:
            conn.execute(
                """UPDATE users SET active_device_hash=NULL, active_session_hash=NULL,
                   device_label=NULL, last_device_switch_at=NULL WHERE id=?""",
                (uid,),
            )
            conn.execute("UPDATE user_devices SET is_active=0, session_hash=NULL WHERE user_id=?", (uid,))
        audit_log("admin_reset_device", "users", uid, {"target_username": row["username"]})
        flash(f"Ikatan perangkat untuk {row['username']} direset.", "success")
    return redirect(url_for("admin.users_admin"))


@bp.route("/admin/users/<int:uid>/reset-password-link", methods=["POST"])
@admin_only
def admin_reset_password_link(uid):
    row = db_execute("SELECT id, username FROM users WHERE id=? AND aktif=1", (uid,), fetch="one")
    if not row:
        flash("User aktif tidak ditemukan.", "danger")
        return redirect(url_for("admin.users_admin"))
    raw_tok, expires_at = create_password_reset_token(uid, created_by=current_user.username)
    reset_url = url_for("auth.reset_password", token=raw_tok, _external=True)
    audit_log("admin_reset_password_link", "users", uid, {"target_username": row["username"], "expires_at": expires_at})
    flash(f"Tautan reset password untuk {row['username']} (berlaku s/d {expires_at}): {reset_url}", "info")
    return redirect(url_for("admin.users_admin"))


@bp.route("/admin/subscriptions")
@admin_only
def admin_subscriptions():
    rows = db_execute(
        """SELECT id, username, nama_lengkap, role,
                  COALESCE(is_premium,0) AS is_premium, subscription_status, premium_until
           FROM users ORDER BY id""",
        fetch="all",
    ) or []
    payments = db_execute(
        """SELECT p.*, u.username FROM payments p
           JOIN users u ON u.id = p.user_id
           ORDER BY p.id DESC LIMIT 50""",
        fetch="all",
    ) or []
    return render_template(
        "admin/subscriptions.html",
        title="Manajemen Langganan",
        users=rows,
        payments=payments,
        role_colors=ROLE_COLOR,
    )


@bp.route("/admin/subscriptions/<int:uid>/toggle", methods=["POST"])
@admin_only
def admin_subscriptions_toggle(uid):
    row = db_execute("SELECT id, is_premium, role, subscription_status FROM users WHERE id=?", (uid,), fetch="one")
    if row and row["role"] != "admin":
        if row["is_premium"] and row["subscription_status"] == "active":
            revoke_user_subscription(uid, actor_username=current_user.username)
            flash("Langganan user dicabut (mode baca saja).", "warning")
        else:
            until = activate_user_subscription(uid, 30, actor_username=current_user.username, source="admin_toggle")
            flash(f"Langganan aktif 30 hari sampai {until}.", "success")
    return redirect(url_for("admin.admin_subscriptions"))


@bp.route("/admin/payments/<order_id>/confirm", methods=["POST"])
@admin_only
def admin_confirm_payment(order_id):
    payment = db_execute("SELECT * FROM payments WHERE order_id=?", (order_id,), fetch="one")
    if not payment:
        flash("Invoice tidak ditemukan.", "danger")
        return redirect(url_for("admin.admin_subscriptions"))
    if payment["status"] == "PAID":
        flash("Invoice sudah lunas sebelumnya.", "info")
        return redirect(url_for("admin.admin_subscriptions"))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db_execute(
        "UPDATE payments SET status='PAID', provider='manual_admin', paid_at=? WHERE id=?",
        (now_str, payment["id"]),
    )
    until = activate_user_subscription(
        payment["user_id"],
        int(payment["duration_days"] or 30),
        actor_username=current_user.username,
        source="admin_manual_confirm",
    )
    audit_log("payment_confirmed_admin", "payments", order_id, {"until": until, "user_id": payment["user_id"]})
    flash(f"Pembayaran {order_id} dikonfirmasi. Aktif sampai {until}.", "success")
    return redirect(url_for("admin.admin_subscriptions"))


@bp.route("/audit")
@admin_only
def audit_log_view():
    q = request.args.get("q", "").strip()
    if q:
        logs = db_execute(
            """SELECT * FROM audit_log
               WHERE user LIKE ? OR entitas LIKE ? OR aksi LIKE ? OR ip_address LIKE ?
               ORDER BY id DESC LIMIT 200""",
            (f"%{q}%",) * 4,
            fetch="all",
        ) or []
    else:
        logs = db_execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 200", fetch="all") or []
    return render_template("admin/audit.html", title="Audit Log", logs=logs, q=q)
