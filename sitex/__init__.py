import logging
from datetime import timedelta
from pathlib import Path

from flask import Flask, jsonify, render_template, request, session
from flask_login import LoginManager, current_user
from flask_wtf import CSRFProtect
from flask_wtf.csrf import CSRFError, generate_csrf
from werkzeug.middleware.proxy_fix import ProxyFix

from config import get_config_class
from sitex.constants import ROLE_COLOR, ROLE_LABEL
from sitex.db import close_db, ensure_bootstrap_admin, init_db, seed_demo_users
from sitex.models.user import load_user_by_id
from sitex.security import format_rupiah, is_api_request, nice_date
from sitex.services.audit_service import count_unread_notifications, get_unread_notifications

log = logging.getLogger("sitex")
csrf = CSRFProtect()
login_manager = LoginManager()


def create_app(config_name: str | None = None, config_overrides: dict | None = None) -> Flask:
    cfg_cls = get_config_class(config_name)
    base_dir = Path(__file__).resolve().parent.parent

    app = Flask(
        __name__,
        template_folder=str(base_dir / "templates"),
        static_folder=str(base_dir / "static"),
    )
    app.config.from_object(cfg_cls)
    if config_overrides:
        app.config.update(config_overrides)

    # Fail-fast validation in production
    if app.config.get("ENV_NAME") == "production":
        sk = str(app.config.get("SECRET_KEY") or "")
        if len(sk) < 32 or sk.startswith("ganti-dengan"):
            raise RuntimeError("SECRET_KEY wajib diisi minimal 32 karakter melalui environment variable di produksi.")
        if not app.config.get("PAYMENT_WEBHOOK_SECRET"):
            raise RuntimeError("PAYMENT_WEBHOOK_SECRET wajib diisi melalui environment variable di produksi.")

    app.permanent_session_lifetime = timedelta(days=int(app.config.get("PERMANENT_SESSION_LIFETIME_DAYS", 7)))

    # Ensure required directories exist
    for key in ("DATA_DIR", "UPLOAD_DIR", "DOCUMENT_DIR", "EXPORT_DIR"):
        Path(app.config[key]).mkdir(parents=True, exist_ok=True)

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Silakan login terlebih dahulu."
    login_manager.login_message_category = "warning"

    @login_manager.user_loader
    def _load_user(user_id):
        return load_user_by_id(user_id, db_path=app.config["DB_PATH"])

    app.teardown_appcontext(close_db)

    # Initialize database schema cleanly (and demo users only if explicitly requested in dev)
    init_db(app.config["DB_PATH"])
    bootstrap_pw = app.config.get("ADMIN_BOOTSTRAP_PASSWORD", "")
    if bootstrap_pw:
        ensure_bootstrap_admin(
            app.config["DB_PATH"],
            username=app.config.get("ADMIN_USERNAME", "sitex"),
            password=bootstrap_pw,
            full_name=app.config.get("ADMIN_BOOTSTRAP_NAME", "Tim Pengembang SiteX"),
        )
    if app.config.get("SEED_DEMO") and app.config.get("ENV_NAME") != "production":
        seed_demo_users(app.config["DB_PATH"])

    # Register Jinja helpers & filters
    app.jinja_env.filters["rupiah"] = format_rupiah
    app.jinja_env.filters["nice_date"] = nice_date

    @app.context_processor
    def inject_globals():
        cu = current_user
        is_auth = bool(cu and getattr(cu, "is_authenticated", False))
        role_color = ROLE_COLOR.get(cu.role, "#64748B") if is_auth else "#64748B"
        role_label = ROLE_LABEL.get(cu.role, cu.role) if is_auth else "-"
        notifs = get_unread_notifications(cu.tenant_id, cu.role) if is_auth else []
        unread_count = count_unread_notifications(cu.tenant_id, cu.role) if is_auth else 0
        return {
            "app_name": app.config.get("APP_NAME", "SiteX Inventaris"),
            "app_tagline": app.config.get("APP_TAGLINE", "Smart Construction & Warehouse Management"),
            "app_full_name": app.config.get("APP_FULL_NAME", "SiteX Inventaris — Manajemen Gudang, Material & Rekayasa Konstruksi"),
            "site_url": app.config.get("SITE_URL", ""),
            "google_site_verification": app.config.get("GOOGLE_SITE_VERIFICATION", ""),
            "version": app.config.get("APP_VERSION", "4.2"),
            "role_color": role_color,
            "role_label": role_label,
            "notifications": notifs,
            "unread_notif_count": unread_count,
            "csrf_token": generate_csrf,
            "subscription_price_idr": int(app.config.get("SUBSCRIPTION_PRICE_IDR", 9900)),
            "undo_action": session.get("undo_action") if is_auth else None,
            "last_project_id": session.get("last_project_id") if is_auth else None,
        }

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    # Register Blueprints
    from sitex.blueprints.admin import bp as admin_bp
    from sitex.blueprints.auth import bp as auth_bp
    from sitex.blueprints.billing import bp as billing_bp, midtrans_webhook, payment_webhook, tripay_webhook
    from sitex.blueprints.dashboard import bp as dashboard_bp
    from sitex.blueprints.engineering import bp as engineering_bp
    from sitex.blueprints.field import bp as field_bp
    from sitex.blueprints.projects import bp as projects_bp
    from sitex.blueprints.qc import bp as qc_bp
    from sitex.blueprints.rab import bp as rab_bp
    from sitex.blueprints.reports import bp as reports_bp
    from sitex.blueprints.warehouse import bp as warehouse_bp

    csrf.exempt(payment_webhook)
    csrf.exempt(midtrans_webhook)
    csrf.exempt(tripay_webhook)

    for bp_obj in (
        auth_bp,
        billing_bp,
        admin_bp,
        dashboard_bp,
        projects_bp,
        engineering_bp,
        rab_bp,
        qc_bp,
        warehouse_bp,
        reports_bp,
        field_bp,
    ):
        app.register_blueprint(bp_obj)

    # Error handlers (JSON for API routes, HTML for browser)
    @app.errorhandler(404)
    def err_404(e):
        if is_api_request():
            return jsonify({"success": False, "error": "not_found", "message": "Endpoint tidak ditemukan."}), 404
        return render_template("error.html", title="Halaman Tidak Ditemukan", code=404, message="Alamat yang Anda tuju tidak tersedia."), 404

    @app.errorhandler(413)
    def err_413(e):
        if is_api_request():
            return jsonify({"success": False, "error": "payload_too_large", "message": "Ukuran file melebihi 16 MB."}), 413
        return render_template("error.html", title="File Terlalu Besar", code=413, message="Ukuran file melebihi batas maksimal 16 MB."), 413

    @app.errorhandler(500)
    def err_500(e):
        log.exception("Internal Server Error on %s", request.path)
        if is_api_request():
            return jsonify({"success": False, "error": "internal_error", "message": "Terjadi kesalahan pada server."}), 500
        return render_template("error.html", title="Kesalahan Server", code=500, message="Terjadi kesalahan internal. Silakan coba lagi."), 500

    @app.errorhandler(CSRFError)
    def err_csrf(e):
        if is_api_request():
            return jsonify({"success": False, "error": "csrf_error", "message": "Token keamanan kedaluwarsa. Muat ulang halaman."}), 400
        return render_template("error.html", title="Sesi Kedaluwarsa", code=400, message="Token keamanan formulir kedaluwarsa. Silakan muat ulang halaman dan coba lagi."), 400

    # CLI commands
    @app.cli.command("init-db")
    def cli_init_db():
        init_db(app.config["DB_PATH"])
        print("Database initialized & migrated.")

    @app.cli.command("seed-demo")
    def cli_seed_demo():
        if app.config.get("ENV_NAME") == "production":
            raise RuntimeError("Tidak boleh menjalankan seed-demo di mode produksi.")
        seed_demo_users(app.config["DB_PATH"])
        print("Demo users seeded.")

    return app
