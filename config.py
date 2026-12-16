import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv(env_path: Path) -> None:
    """Load simple KEY=VALUE pairs from .env without overriding real environment variables."""
    if not env_path.exists():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


_load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _resolve_db_path() -> Path:
    custom = os.environ.get("SITEX_DB_PATH")
    if custom:
        return Path(custom).expanduser().resolve()
    db_url = os.environ.get("DATABASE_URL", "")
    if db_url.startswith("sqlite:///"):
        return Path(db_url[len("sqlite:///"):]).expanduser().resolve()
    return BASE_DIR / "data" / "sitex_inventaris.db"


class Config:
    APP_NAME = os.environ.get("APP_NAME", "SiteX Inventaris").strip() or "SiteX Inventaris"
    APP_TAGLINE = "Smart Construction & Warehouse Management"
    APP_FULL_NAME = "SiteX Inventaris — Manajemen Gudang, Material & Rekayasa Konstruksi"
    APP_VERSION = "4.2"
    SITE_URL = os.environ.get("SITE_URL", "").strip().rstrip("/")
    GOOGLE_SITE_VERIFICATION = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip()

    BASE_DIR = BASE_DIR
    DATA_DIR = Path(os.environ.get("SITEX_DATA_DIR", str(BASE_DIR / "data"))).resolve()
    DB_PATH = _resolve_db_path()
    UPLOAD_DIR = Path(os.environ.get("SITEX_UPLOAD_DIR", str(DATA_DIR / "uploads"))).resolve()
    DOCUMENT_DIR = Path(os.environ.get("SITEX_DOCUMENT_DIR", str(DATA_DIR / "documents"))).resolve()
    EXPORT_DIR = Path(os.environ.get("SITEX_EXPORT_DIR", str(BASE_DIR / "exports"))).resolve()

    SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    PAYMENT_WEBHOOK_SECRET = os.environ.get("PAYMENT_WEBHOOK_SECRET", "")

    DEBUG = _env_bool("FLASK_DEBUG", False)
    TESTING = False

    MAX_CONTENT_LENGTH = 16 * 1024 * 1024
    WTF_CSRF_ENABLED = _env_bool("WTF_CSRF_ENABLED", True)
    WTF_CSRF_TIME_LIMIT = 3600

    COOKIE_SECURE = _env_bool("COOKIE_SECURE", False)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", COOKIE_SECURE)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE

    DEVICE_COOKIE_NAME = "sitex_device"
    DEVICE_COOKIE_MAX_AGE = 365 * 24 * 3600
    DEVICE_SWITCH_COOLDOWN_DAYS = _env_int("DEVICE_SWITCH_COOLDOWN_DAYS", 7)
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "sitex").strip() or "sitex"
    ADMIN_MAX_CONCURRENT_DEVICES = _env_int("ADMIN_MAX_CONCURRENT_DEVICES", 5)
    ADMIN_BOOTSTRAP_PASSWORD = os.environ.get("ADMIN_BOOTSTRAP_PASSWORD", "").strip()
    ADMIN_BOOTSTRAP_NAME = os.environ.get("ADMIN_BOOTSTRAP_NAME", "Tim Pengembang SiteX").strip() or "Tim Pengembang SiteX"

    LOGIN_RATE_LIMIT_MAX = _env_int("LOGIN_RATE_LIMIT_MAX", 5)
    LOGIN_RATE_LIMIT_WINDOW_SEC = _env_int("LOGIN_RATE_LIMIT_WINDOW_SEC", 300)

    SUBSCRIPTION_PRICE_IDR = _env_int("SUBSCRIPTION_PRICE_IDR", 9900)
    SUBSCRIPTION_DAYS = _env_int("SUBSCRIPTION_DAYS", 30)

    PAYMENT_GATEWAY_PROVIDER = os.environ.get("PAYMENT_GATEWAY_PROVIDER", "qris_static_hmac").strip().lower()
    MIDTRANS_SERVER_KEY = os.environ.get("MIDTRANS_SERVER_KEY", "").strip()
    MIDTRANS_IS_PRODUCTION = _env_bool("MIDTRANS_IS_PRODUCTION", False)
    TRIPAY_API_KEY = os.environ.get("TRIPAY_API_KEY", "").strip()
    TRIPAY_PRIVATE_KEY = os.environ.get("TRIPAY_PRIVATE_KEY", "").strip()
    TRIPAY_MERCHANT_CODE = os.environ.get("TRIPAY_MERCHANT_CODE", "").strip()
    TRIPAY_IS_PRODUCTION = _env_bool("TRIPAY_IS_PRODUCTION", False)
    QRIS_MERCHANT_NAME = os.environ.get("QRIS_MERCHANT_NAME", "SITEX INVENTARIS").strip()
    QRIS_NMID = os.environ.get("QRIS_NMID", "ID1026665385492").strip()
    QRIS_STATIC_STRING = os.environ.get(
        "QRIS_STATIC_STRING",
        "00020101021126610014COM.GO-JEK.WWW01189360091439052673440210G9052673440303UMI51440014ID.CO.QRIS.WWW0215ID10266653854920303UMI5204573453033605802ID5916Sitex Inventaris6005MEDAN61052023362070703A0163040943",
    ).strip()

    ANDROID_ASSETLINKS_PACKAGE = os.environ.get("ANDROID_ASSETLINKS_PACKAGE", "").strip()
    ANDROID_ASSETLINKS_SHA256 = os.environ.get("ANDROID_ASSETLINKS_SHA256", "").strip()

    PASSWORD_RESET_EXPIRY_MINUTES = _env_int("PASSWORD_RESET_EXPIRY_MINUTES", 30)
    SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
    SMTP_PORT = _env_int("SMTP_PORT", 587)
    SMTP_USER = os.environ.get("SMTP_USER", "").strip()
    SMTP_PASS = os.environ.get("SMTP_PASS", "").strip()
    SMTP_FROM = os.environ.get("SMTP_FROM", "").strip()

    SEED_DEMO = _env_bool("SEED_DEMO", False)
    PERMANENT_SESSION_LIFETIME_DAYS = 7


class DevelopmentConfig(Config):
    ENV_NAME = "development"
    PAYMENT_WEBHOOK_SECRET = os.environ.get("PAYMENT_WEBHOOK_SECRET") or "dev-webhook-secret-change-in-prod"


class TestingConfig(Config):
    ENV_NAME = "testing"
    TESTING = True
    DEBUG = False
    SECRET_KEY = "test-secret-key-for-automated-tests-only-32chars"
    PAYMENT_WEBHOOK_SECRET = "test-webhook-secret-hmac-256"
    WTF_CSRF_ENABLED = True
    COOKIE_SECURE = False
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False
    SEED_DEMO = False


class ProductionConfig(Config):
    ENV_NAME = "production"
    DEBUG = False
    COOKIE_SECURE = _env_bool("COOKIE_SECURE", True)
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", True)
    REMEMBER_COOKIE_SECURE = _env_bool("REMEMBER_COOKIE_SECURE", True)
    WTF_CSRF_ENABLED = True
    SEED_DEMO = False


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def get_config_class(name: str | None = None):
    env_name = (name or os.environ.get("APP_ENV") or os.environ.get("FLASK_ENV") or "development").strip().lower()
    return CONFIG_MAP.get(env_name, DevelopmentConfig)
