import re
from datetime import datetime

from flask import (
    Blueprint,
    current_app,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from sitex.db import db_execute, open_connection
from sitex.models.user import User
from sitex.security import (
    auth_required,
    bind_device_and_session_on_login,
    check_login_rate_limit,
    clear_current_device_session,
    consume_password_reset_token,
    create_password_reset_token,
    evaluate_device_switch_cooldown,
    get_max_devices_for_user,
    hash_token,
    is_safe_redirect_url,
    record_login_attempt,
    rotate_current_device_session,
    try_send_reset_email,
    validate_password_strength,
    verify_password_reset_token,
)
from sitex.services.audit_service import audit_log

bp = Blueprint("auth", __name__)

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
_RESERVED_USERNAMES = {"sitex", "admin", "administrator", "root", "superadmin"}


@bp.route("/splash")
def splash():
    return render_template("splash.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    error = None
    device_locked = False
    can_switch = False
    username_val = ""

    if request.method == "POST":
        username_val = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        switch_device = request.form.get("switch_device") == "1"
        ip_addr = request.remote_addr or "unknown"

        allowed, retry_sec = check_login_rate_limit(username_val, ip_addr)
        if not allowed:
            audit_log("login_rate_limited", "users", username_val, {"retry_after_sec": retry_sec}, username=username_val or "anon")
            mins = max(1, (retry_sec + 59) // 60)
            error = f"Terlalu banyak percobaan login gagal. Coba lagi dalam {mins} menit."
            return render_template(
                "auth/login.html",
                title="Masuk",
                error=error,
                username=username_val,
                device_locked=False,
                can_switch=False,
            ), 429

        conn = open_connection()
        try:
            row = conn.execute(
                "SELECT * FROM users WHERE username=? AND aktif=1",
                (username_val,),
            ).fetchone()
            user_row = dict(row) if row else None
        finally:
            conn.close()

        if not user_row or not check_password_hash(user_row["password_hash"], password):
            record_login_attempt(username_val, ip_addr, success=False)
            audit_log("login_failed", "users", username_val, {"ip": ip_addr}, username=username_val or "anon")
            error = "Username atau password salah."
            return render_template(
                "auth/login.html",
                title="Masuk",
                error=error,
                username=username_val,
                device_locked=False,
                can_switch=False,
            ), 401

        cookie_name = current_app.config.get("DEVICE_COOKIE_NAME", "sitex_device")
        cookie_dev = request.cookies.get(cookie_name)
        ua = request.headers.get("User-Agent") or "Browser"

        ok, err_code, err_msg, dev_tok, sess_tok = bind_device_and_session_on_login(
            user_row, cookie_dev, switch_device, ua
        )
        if not ok:
            is_dev_locked = err_code == "DEVICE_LOCKED"
            can_sw = False
            if is_dev_locked:
                can_sw, _ = evaluate_device_switch_cooldown(user_row)
            return render_template(
                "auth/login.html",
                title="Masuk",
                error=err_msg,
                username=username_val,
                device_locked=is_dev_locked,
                can_switch=can_sw,
            ), 403

        record_login_attempt(username_val, ip_addr, success=True)
        # Refresh row after binding
        conn = open_connection()
        try:
            fresh = dict(conn.execute("SELECT * FROM users WHERE id=?", (user_row["id"],)).fetchone())
        finally:
            conn.close()

        user = User(fresh)
        login_user(user)
        session.permanent = True
        session["sid"] = sess_tok

        audit_log("login", "users", user.id, {"role": user.role}, user_id=user.id, owner_id=user.tenant_id, username=user.username, device_token=dev_tok)
        flash(f"Selamat datang, {user.nama_lengkap or user.username}.", "success")

        next_url = request.args.get("next") or request.form.get("next")
        target = next_url if is_safe_redirect_url(next_url) else url_for("dashboard.index")
        resp = make_response(redirect(target))
        resp.set_cookie(
            cookie_name,
            dev_tok,
            max_age=current_app.config.get("DEVICE_COOKIE_MAX_AGE", 365 * 24 * 3600),
            httponly=True,
            secure=bool(current_app.config.get("COOKIE_SECURE", False)),
            samesite="Lax",
        )
        return resp

    return render_template(
        "auth/login.html",
        title="Masuk",
        error=error,
        username=username_val,
        device_locked=device_locked,
        can_switch=can_switch,
    )


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    error = None
    form_data = {"username": "", "nama_lengkap": "", "email": ""}
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        nama_lengkap = request.form.get("nama_lengkap", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        form_data = {"username": username, "nama_lengkap": nama_lengkap, "email": email}

        if not _USERNAME_RE.match(username):
            error = "Username harus 3–32 karakter (huruf, angka, titik, garis bawah, atau tanda hubung)."
        elif username.lower() in _RESERVED_USERNAMES:
            error = "Username tersebut khusus untuk sistem. Silakan pilih username lain."
        elif not nama_lengkap:
            error = "Nama lengkap wajib diisi."
        else:
            pw_err = validate_password_strength(password)
            if pw_err:
                error = pw_err
            elif password != confirm:
                error = "Konfirmasi password tidak cocok."

        if not error:
            existing = db_execute("SELECT id FROM users WHERE LOWER(username)=LOWER(?)", (username,), fetch="one")
            if existing:
                error = "Username sudah digunakan. Silakan pilih username lain."

        if error:
            return render_template("auth/register.html", title="Daftar Akun", error=error, form=form_data), 400

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uid = db_execute(
            """INSERT INTO users
               (username, email, password_hash, nama_lengkap, role, aktif,
                is_premium, subscription_status, created_at)
               VALUES (?, ?, ?, ?, 'engineer', 1, 0, 'inactive', ?)""",
            (username, email or None, generate_password_hash(password), nama_lengkap, now),
        )
        audit_log("register", "users", uid, {"username": username}, user_id=uid, owner_id=uid, username=username)
        flash("Akun berhasil dibuat. Silakan login dan aktifkan paket Rp 9.900/bulan.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html", title="Daftar Akun", error=error, form=form_data)


@bp.route("/logout", methods=["GET", "POST"])
def logout():
    if current_user.is_authenticated:
        uid = current_user.id
        owner_id = current_user.tenant_id
        uname = current_user.username
        cookie_name = current_app.config.get("DEVICE_COOKIE_NAME", "sitex_device")
        clear_current_device_session(uid, current_user.role, request.cookies.get(cookie_name))
        audit_log("logout", "users", uid, user_id=uid, owner_id=owner_id, username=uname)
        logout_user()
    session.clear()
    flash("Anda telah keluar.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/account/device")
@auth_required
def account_device():
    can_switch, next_allowed = evaluate_device_switch_cooldown(current_user)
    max_devices = get_max_devices_for_user(current_user)
    cookie_name = current_app.config.get("DEVICE_COOKIE_NAME", "sitex_device")
    cookie_dev = request.cookies.get(cookie_name)
    current_device_hash = hash_token(cookie_dev) if cookie_dev else None
    devices = db_execute(
        "SELECT * FROM user_devices WHERE user_id=? ORDER BY is_active DESC, id DESC LIMIT 20",
        (current_user.id,),
        fetch="all",
    ) or []
    active_device_count = sum(1 for d in devices if d.get("is_active"))
    return render_template(
        "auth/device.html",
        title="Keamanan Perangkat",
        devices=devices,
        can_switch=can_switch,
        next_allowed=next_allowed,
        cooldown_days=current_app.config.get("DEVICE_SWITCH_COOLDOWN_DAYS", 7),
        max_devices=max_devices,
        active_device_count=active_device_count,
        current_device_hash=current_device_hash,
    )


@bp.route("/account/device/<int:device_id>/revoke", methods=["POST"])
@auth_required
def revoke_admin_device(device_id):
    if current_user.role != "admin":
        flash("Hanya akun admin yang dapat mencabut perangkat tambahan.", "danger")
        return redirect(url_for("auth.account_device"))
    row = db_execute(
        "SELECT id, device_label FROM user_devices WHERE id=? AND user_id=? AND is_active=1",
        (device_id, current_user.id),
        fetch="one",
    )
    if not row:
        flash("Perangkat aktif tidak ditemukan.", "warning")
        return redirect(url_for("auth.account_device"))
    db_execute(
        "UPDATE user_devices SET is_active=0, session_hash=NULL WHERE id=? AND user_id=?",
        (device_id, current_user.id),
    )
    audit_log(
        "admin_revoke_device",
        "user_devices",
        device_id,
        {"device_label": row.get("device_label")},
    )
    flash("Perangkat berhasil dicabut dari slot tim pengembang.", "success")
    return redirect(url_for("auth.account_device"))


@bp.route("/account/password", methods=["GET", "POST"])
@auth_required
def change_password():
    error = None
    if request.method == "POST":
        current_pw = request.form.get("current_password", "")
        new_pw = request.form.get("new_password", "")
        confirm_pw = request.form.get("confirm_password", "")

        row = db_execute("SELECT id, password_hash FROM users WHERE id=?", (current_user.id,), fetch="one")
        if not row or not check_password_hash(row["password_hash"], current_pw):
            error = "Password saat ini tidak cocok."
        else:
            pw_err = validate_password_strength(new_pw)
            if pw_err:
                error = pw_err
            elif new_pw != confirm_pw:
                error = "Konfirmasi password baru tidak cocok."
            elif new_pw == current_pw:
                error = "Password baru tidak boleh sama dengan password lama."

        if error:
            return render_template("auth/password.html", title="Ganti Password", error=error), 400

        db_execute(
            "UPDATE users SET password_hash=? WHERE id=?",
            (generate_password_hash(new_pw), current_user.id),
        )
        cookie_name = current_app.config.get("DEVICE_COOKIE_NAME", "sitex_device")
        rotate_current_device_session(current_user.id, current_user.role, request.cookies.get(cookie_name))
        audit_log("password_changed", "users", current_user.id)
        flash("Password berhasil diperbarui.", "success")
        return redirect(url_for("auth.change_password"))

    return render_template("auth/password.html", title="Ganti Password", error=error)


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.dashboard_home"))

    submitted = False
    error = None
    email_sent = False
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        ip_addr = request.remote_addr or "unknown"
        allowed, retry_sec = check_login_rate_limit(f"pwreset:{identifier}", ip_addr)
        if not allowed:
            mins = max(1, (retry_sec + 59) // 60)
            error = f"Terlalu banyak permintaan reset. Coba lagi dalam {mins} menit."
            return render_template("auth/forgot_password.html", title="Lupa Password", error=error, submitted=False), 429

        if not identifier:
            error = "Masukkan username atau email akun Anda."
            return render_template("auth/forgot_password.html", title="Lupa Password", error=error, submitted=False), 400

        record_login_attempt(f"pwreset:{identifier}", ip_addr, success=False)
        user_row = db_execute(
            "SELECT id, username, email FROM users WHERE aktif=1 AND (LOWER(username)=LOWER(?) OR (email IS NOT NULL AND LOWER(email)=LOWER(?)))",
            (identifier, identifier),
            fetch="one",
        )
        if user_row:
            raw_tok, expires_at = create_password_reset_token(user_row["id"], created_by="self")
            reset_url = url_for("auth.reset_password", token=raw_tok, _external=True)
            email_sent = try_send_reset_email(user_row.get("email"), reset_url, user_row["username"])
            audit_log(
                "password_reset_requested",
                "users",
                user_row["id"],
                {"email_sent": email_sent, "expires_at": expires_at},
                user_id=user_row["id"],
                owner_id=user_row["id"],
                username=user_row["username"],
            )
        submitted = True

    return render_template(
        "auth/forgot_password.html",
        title="Lupa Password",
        error=error,
        submitted=submitted,
        email_sent=email_sent,
    )


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    tok_row = verify_password_reset_token(token)
    if not tok_row:
        return render_template(
            "auth/reset_password.html",
            title="Reset Password",
            invalid_token=True,
            error="Tautan reset password tidak valid atau sudah kedaluwarsa.",
        ), 400

    error = None
    if request.method == "POST":
        new_pw = request.form.get("password", "")
        confirm_pw = request.form.get("confirm_password", "")
        pw_err = validate_password_strength(new_pw)
        if pw_err:
            error = pw_err
        elif new_pw != confirm_pw:
            error = "Konfirmasi password tidak cocok."

        if error:
            return render_template(
                "auth/reset_password.html",
                title="Reset Password",
                invalid_token=False,
                username=tok_row["username"],
                error=error,
            ), 400

        consume_password_reset_token(tok_row["id"], tok_row["user_id"], generate_password_hash(new_pw))
        audit_log(
            "password_reset_completed",
            "users",
            tok_row["user_id"],
            user_id=tok_row["user_id"],
            owner_id=tok_row["user_id"],
            username=tok_row["username"],
        )
        flash("Password berhasil direset. Silakan login dengan password baru Anda.", "success")
        return redirect(url_for("auth.login"))

    return render_template(
        "auth/reset_password.html",
        title="Reset Password",
        invalid_token=False,
        username=tok_row["username"],
        error=error,
    )
