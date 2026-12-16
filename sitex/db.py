import logging
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import current_app, g
from werkzeug.security import generate_password_hash

from sitex.constants import DEFAULT_AHSP_ITEMS

log = logging.getLogger("sitex.db")

CURRENT_SCHEMA_VERSION = 8

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    email TEXT,
    password_hash TEXT NOT NULL,
    nama_lengkap TEXT,
    role TEXT NOT NULL DEFAULT 'engineer',
    owner_id INTEGER,
    aktif INTEGER NOT NULL DEFAULT 1,
    is_premium INTEGER DEFAULT 0,
    subscription_status TEXT DEFAULT 'inactive',
    premium_since TEXT,
    premium_until TEXT,
    active_session_hash TEXT,
    active_device_hash TEXT,
    device_label TEXT,
    device_bound_at TEXT,
    last_device_switch_at TEXT,
    created_at TEXT NOT NULL,
    last_login TEXT
);

CREATE TABLE IF NOT EXISTS user_devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    device_hash TEXT NOT NULL,
    session_hash TEXT,
    device_label TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rate_key TEXT NOT NULL,
    username TEXT,
    ip_address TEXT,
    success INTEGER NOT NULL DEFAULT 0,
    attempted_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'IDR',
    duration_days INTEGER NOT NULL DEFAULT 30,
    provider TEXT NOT NULL DEFAULT 'manual_hmac',
    payment_method TEXT DEFAULT 'qris',
    status TEXT NOT NULL DEFAULT 'PENDING',
    external_ref TEXT,
    qris_payload TEXT,
    payment_url TEXT,
    expires_at TEXT,
    signature_valid INTEGER DEFAULT 0,
    payload_json TEXT,
    created_at TEXT NOT NULL,
    paid_at TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    kode TEXT,
    nama TEXT NOT NULL,
    lokasi TEXT,
    adm4_code TEXT,
    adm4_label TEXT,
    klien TEXT,
    nilai_kontrak REAL DEFAULT 0,
    tanggal_mulai TEXT,
    tanggal_selesai TEXT,
    status TEXT DEFAULT 'Berjalan',
    pm TEXT,
    deskripsi TEXT,
    default_working_days TEXT DEFAULT '0,1,2,3,4,5,6',
    created_at TEXT NOT NULL,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS wbs_stages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    project_id INTEGER NOT NULL,
    nama TEXT NOT NULL,
    bobot REAL NOT NULL DEFAULT 0,
    position INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS wbs_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    project_id INTEGER NOT NULL,
    stage_id INTEGER,
    nama TEXT NOT NULL,
    bobot REAL NOT NULL DEFAULT 0,
    progress REAL NOT NULL DEFAULT 0,
    start_date TEXT,
    duration INTEGER DEFAULT 1,
    predecessor_id INTEGER,
    working_days TEXT,
    lokasi TEXT DEFAULT 'Dalam',
    position INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (stage_id) REFERENCES wbs_stages(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS wbs_progress (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    task_id INTEGER NOT NULL,
    tanggal TEXT NOT NULL,
    actual REAL NOT NULL DEFAULT 0,
    catatan TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(task_id, tanggal),
    FOREIGN KEY (task_id) REFERENCES wbs_tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS qc_inspections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    project_id INTEGER,
    form_code TEXT NOT NULL,
    project TEXT,
    location TEXT,
    inspector TEXT,
    inspection_date TEXT,
    category TEXT,
    status TEXT DEFAULT 'OPEN',
    result TEXT,
    notes TEXT,
    photo TEXT,
    doc_number TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS qc_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NOT NULL,
    item TEXT NOT NULL,
    result TEXT,
    note TEXT,
    kritis INTEGER DEFAULT 0,
    photo TEXT,
    FOREIGN KEY (inspection_id) REFERENCES qc_inspections(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS qc_ncr (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    inspection_id INTEGER,
    item_id INTEGER,
    project_id INTEGER,
    judul TEXT,
    kategori TEXT DEFAULT 'Lainnya',
    prioritas TEXT DEFAULT 'Sedang',
    deskripsi TEXT NOT NULL,
    pic TEXT,
    tenggat TEXT,
    status TEXT DEFAULT 'OPEN',
    photo TEXT,
    bukti_perbaikan TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    FOREIGN KEY (inspection_id) REFERENCES qc_inspections(id) ON DELETE CASCADE,
    FOREIGN KEY (item_id) REFERENCES qc_items(id) ON DELETE SET NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS qc_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    form_code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    category TEXT,
    items_json TEXT NOT NULL,
    manual INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    project_id INTEGER,
    code TEXT,
    name TEXT NOT NULL,
    category TEXT DEFAULT 'Umum',
    unit TEXT NOT NULL,
    stock REAL NOT NULL DEFAULT 0,
    min_stock REAL NOT NULL DEFAULT 0,
    location TEXT,
    notes TEXT,
    harga_satuan REAL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS material_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    material_id INTEGER NOT NULL,
    project_id INTEGER,
    type TEXT NOT NULL,
    qty REAL NOT NULL,
    note TEXT,
    no_dokumen TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE CASCADE,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS material_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    project_id INTEGER,
    pemohon TEXT NOT NULL,
    material_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    satuan TEXT,
    keterangan TEXT,
    status TEXT DEFAULT 'DIAJUKAN',
    created_at TEXT NOT NULL,
    updated_at TEXT,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL,
    FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS equipment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    name TEXT NOT NULL,
    code TEXT,
    quantity INTEGER NOT NULL DEFAULT 1,
    condition TEXT DEFAULT 'Baik',
    status TEXT DEFAULT 'Tersedia',
    location TEXT,
    notes TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS equipment_loans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    equipment_id INTEGER NOT NULL,
    project_id INTEGER,
    peminjam TEXT NOT NULL,
    tanggal_pinjam TEXT NOT NULL,
    tanggal_kembali TEXT,
    kondisi_kembali TEXT,
    status TEXT DEFAULT 'DIPINJAM',
    created_at TEXT NOT NULL,
    FOREIGN KEY (equipment_id) REFERENCES equipment(id) ON DELETE CASCADE,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS attendance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    project_id INTEGER,
    worker_id TEXT,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    date TEXT NOT NULL,
    time TEXT NOT NULL,
    latitude REAL,
    longitude REAL,
    location TEXT,
    photo TEXT,
    jarak_m REAL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    owner_id INTEGER,
    project_id INTEGER,
    type TEXT,
    project TEXT,
    date TEXT,
    pic TEXT,
    weather TEXT,
    worker_count INTEGER DEFAULT 0,
    activities TEXT,
    obstacles TEXT,
    location TEXT,
    plan REAL DEFAULT 0,
    actual REAL DEFAULT 0,
    notes TEXT,
    status TEXT DEFAULT 'Draft',
    created_at TEXT,
    updated_at TEXT,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS report_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id TEXT NOT NULL,
    owner_id INTEGER,
    file_name TEXT NOT NULL,
    caption TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (report_id) REFERENCES reports(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    owner_id INTEGER,
    project_id INTEGER,
    title TEXT,
    project TEXT,
    category TEXT,
    file_name TEXT,
    file_path TEXT,
    uploaded_by TEXT,
    uploaded_at TEXT,
    updated_at TEXT,
    current_version INTEGER DEFAULT 1,
    versions_json TEXT,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS workers (
    id TEXT PRIMARY KEY,
    owner_id INTEGER,
    nama TEXT NOT NULL,
    id_pekerja TEXT,
    umur INTEGER,
    jabatan TEXT,
    kontak TEXT,
    status_kerja TEXT,
    keaktifan TEXT,
    keterangan TEXT,
    photo TEXT,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS calc_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    project_id INTEGER,
    kategori TEXT NOT NULL,
    sub TEXT NOT NULL,
    judul TEXT,
    input_json TEXT NOT NULL,
    output_json TEXT NOT NULL,
    asumsi_json TEXT,
    created_at TEXT NOT NULL,
    created_by TEXT DEFAULT 'user',
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS ahsp_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kode TEXT UNIQUE,
    uraian TEXT NOT NULL,
    satuan TEXT NOT NULL,
    harga_satuan REAL NOT NULL DEFAULT 0,
    kategori TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rab_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    project_id INTEGER NOT NULL,
    kode TEXT,
    uraian TEXT NOT NULL,
    volume REAL NOT NULL DEFAULT 0,
    satuan TEXT NOT NULL,
    harga_satuan REAL NOT NULL DEFAULT 0,
    bobot_otomatis REAL DEFAULT 0,
    realisasi REAL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    owner_id INTEGER,
    user TEXT,
    aksi TEXT NOT NULL,
    entitas TEXT NOT NULL,
    entitas_id TEXT,
    ip_address TEXT,
    user_agent TEXT,
    device_prefix TEXT,
    detail TEXT,
    waktu TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    user_role TEXT,
    kategori TEXT,
    judul TEXT,
    pesan TEXT,
    link TEXT,
    is_read INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_wbs_tasks_project ON wbs_tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_wbs_progress_task ON wbs_progress(task_id);
CREATE INDEX IF NOT EXISTS idx_qc_project ON qc_inspections(project_id);
CREATE INDEX IF NOT EXISTS idx_qc_ncr_insp ON qc_ncr(inspection_id);
CREATE INDEX IF NOT EXISTS idx_mat_trans_project ON material_transactions(project_id);
CREATE INDEX IF NOT EXISTS idx_rab_project ON rab_items(project_id);
CREATE INDEX IF NOT EXISTS idx_mr_project ON material_requests(project_id);
CREATE INDEX IF NOT EXISTS idx_loan_equipment ON equipment_loans(equipment_id);
CREATE INDEX IF NOT EXISTS idx_att_worker ON attendance(worker_id);
CREATE INDEX IF NOT EXISTS idx_login_attempts_key_time ON login_attempts(rate_key, attempted_at);
CREATE INDEX IF NOT EXISTS idx_payments_user ON payments(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_report_photos_report ON report_photos(report_id);
CREATE INDEX IF NOT EXISTS idx_user_devices_user_active ON user_devices(user_id, is_active);
CREATE INDEX IF NOT EXISTS idx_pw_reset_user ON password_reset_tokens(user_id, created_at);
"""


def open_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    target = Path(db_path or current_app.config["DB_PATH"])
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.OperationalError:
        pass
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = open_connection()
    return g.db


def close_db(exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def db_execute(query: str, params=(), fetch: str | None = None, commit: bool = True):
    conn = get_db()
    cur = conn.execute(query, params)
    if commit and not getattr(g, "_in_tx", False):
        conn.commit()
    if fetch == "one":
        row = cur.fetchone()
        return dict(row) if row else None
    if fetch == "all":
        return [dict(r) for r in cur.fetchall()]
    return cur.lastrowid


@contextmanager
def db_transaction():
    conn = get_db()
    prev_in_tx = getattr(g, "_in_tx", False)
    g._in_tx = True
    try:
        if not prev_in_tx:
            conn.execute("BEGIN")
        yield conn
        if not prev_in_tx:
            conn.commit()
    except Exception:
        if not prev_in_tx:
            conn.rollback()
        raise
    finally:
        g._in_tx = prev_in_tx


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [r[1] for r in rows]


def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, coltype: str, default_sql: str | None = None) -> bool:
    cols = _table_columns(conn, table)
    if column not in cols:
        sql = f"ALTER TABLE {table} ADD COLUMN {column} {coltype}"
        if default_sql is not None:
            sql += f" DEFAULT {default_sql}"
        conn.execute(sql)
        log.info("Migrasi: kolom %s.%s ditambahkan.", table, column)
        return True
    return False


def _migrate_qc_ncr_nullable_inspection(conn: sqlite3.Connection) -> None:
    """Allow standalone field findings without requiring a parent qc_inspections row."""
    info = conn.execute("PRAGMA table_info(qc_ncr)").fetchall()
    insp_col = next((r for r in info if r[1] == "inspection_id"), None)
    if insp_col and insp_col[3] == 1:  # notnull == 1
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("""
            CREATE TABLE qc_ncr_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER,
                inspection_id INTEGER,
                item_id INTEGER,
                project_id INTEGER,
                judul TEXT,
                kategori TEXT DEFAULT 'Lainnya',
                prioritas TEXT DEFAULT 'Sedang',
                deskripsi TEXT NOT NULL,
                pic TEXT,
                tenggat TEXT,
                status TEXT DEFAULT 'OPEN',
                photo TEXT,
                bukti_perbaikan TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT,
                FOREIGN KEY (inspection_id) REFERENCES qc_inspections(id) ON DELETE CASCADE,
                FOREIGN KEY (item_id) REFERENCES qc_items(id) ON DELETE SET NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
            )
        """)
        existing_cols = set(_table_columns(conn, "qc_ncr"))
        copy_cols = [c for c in (
            "id", "owner_id", "inspection_id", "item_id", "project_id",
            "judul", "kategori", "prioritas", "deskripsi", "pic", "tenggat",
            "status", "photo", "bukti_perbaikan", "created_at", "updated_at"
        ) if c in existing_cols]
        col_list = ", ".join(copy_cols)
        conn.execute(f"INSERT INTO qc_ncr_new ({col_list}) SELECT {col_list} FROM qc_ncr")
        conn.execute("DROP TABLE qc_ncr")
        conn.execute("ALTER TABLE qc_ncr_new RENAME TO qc_ncr")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_qc_ncr_insp ON qc_ncr(inspection_id)")
        conn.execute("PRAGMA foreign_keys = ON")
        log.info("Migrasi: tabel qc_ncr diperbarui (inspection_id nullable untuk temuan mandiri).")


def _migrate_to_v6(conn: sqlite3.Connection) -> None:
    """Idempotent schema migration from legacy v4/v5 to v6 (multi-tenant, device lock, billing, daily report photos)."""
    legacy_migrations = [
        ("attendance", "worker_id", "TEXT", None),
        ("attendance", "jarak_m", "REAL", None),
        ("qc_inspections", "doc_number", "TEXT", None),
        ("qc_items", "kritis", "INTEGER", "0"),
        ("qc_items", "photo", "TEXT", None),
        ("materials", "harga_satuan", "REAL", "0"),
        ("material_transactions", "no_dokumen", "TEXT", None),
        ("users", "is_premium", "INTEGER", "0"),
        ("users", "premium_since", "TEXT", None),
        ("users", "premium_until", "TEXT", None),
    ]
    for tbl, col, ctype, dflt in legacy_migrations:
        _add_column_if_missing(conn, tbl, col, ctype, dflt)

    v6_user_cols = [
        ("email", "TEXT", None),
        ("owner_id", "INTEGER", None),
        ("subscription_status", "TEXT", "'inactive'"),
        ("active_session_hash", "TEXT", None),
        ("active_device_hash", "TEXT", None),
        ("device_label", "TEXT", None),
        ("device_bound_at", "TEXT", None),
        ("last_device_switch_at", "TEXT", None),
    ]
    for col, ctype, dflt in v6_user_cols:
        _add_column_if_missing(conn, "users", col, ctype, dflt)

    for tbl in (
        "projects", "wbs_stages", "wbs_tasks", "wbs_progress",
        "qc_inspections", "qc_ncr", "materials", "material_transactions",
        "material_requests", "equipment", "equipment_loans",
        "attendance", "reports", "documents", "workers",
        "calc_results", "rab_items", "notifications",
    ):
        _add_column_if_missing(conn, tbl, "owner_id", "INTEGER", None)

    _add_column_if_missing(conn, "materials", "project_id", "INTEGER", None)
    _add_column_if_missing(conn, "qc_ncr", "judul", "TEXT", None)
    _add_column_if_missing(conn, "qc_ncr", "kategori", "TEXT", "'Lainnya'")
    _add_column_if_missing(conn, "qc_ncr", "prioritas", "TEXT", "'Sedang'")
    _migrate_qc_ncr_nullable_inspection(conn)

    for col, ctype, dflt in (
        ("weather", "TEXT", None),
        ("worker_count", "INTEGER", "0"),
        ("activities", "TEXT", None),
        ("obstacles", "TEXT", None),
        ("location", "TEXT", None),
    ):
        _add_column_if_missing(conn, "reports", col, ctype, dflt)

    for col, ctype, dflt in (
        ("user_id", "INTEGER", None),
        ("owner_id", "INTEGER", None),
        ("ip_address", "TEXT", None),
        ("user_agent", "TEXT", None),
        ("device_prefix", "TEXT", None),
    ):
        _add_column_if_missing(conn, "audit_log", col, ctype, dflt)

    # Indexes added for tenant isolation & lookups
    for idx_sql in (
        "CREATE INDEX IF NOT EXISTS idx_projects_owner ON projects(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_qc_owner ON qc_inspections(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_ncr_owner ON qc_ncr(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_materials_owner ON materials(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_reports_owner ON reports(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_rab_owner ON rab_items(owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_audit_owner ON audit_log(owner_id, waktu)",
    ):
        conn.execute(idx_sql)

    # Backfill subscription_status accurately for existing users
    today_str = date.today().isoformat()
    rows = conn.execute("SELECT id, is_premium, premium_until, subscription_status FROM users").fetchall()
    for r in rows:
        is_prem = bool(r["is_premium"])
        until = r["premium_until"]
        if is_prem and until:
            try:
                status = "active" if date.fromisoformat(str(until)[:10]) >= date.fromisoformat(today_str) else "expired"
            except ValueError:
                status = "expired"
        elif is_prem and not until:
            status = "expired"  # fail-closed when missing expiry date
        else:
            status = r["subscription_status"] or "inactive"
        conn.execute("UPDATE users SET subscription_status=? WHERE id=?", (status, r["id"]))

    # Backfill owner_id on legacy orphaned records (if any existed prior to v6)
    first_admin = conn.execute("SELECT id FROM users ORDER BY id ASC LIMIT 1").fetchone()
    if first_admin:
        default_owner = first_admin["id"]
        for tbl in (
            "projects", "wbs_stages", "wbs_tasks", "wbs_progress",
            "qc_inspections", "qc_ncr", "materials", "material_transactions",
            "material_requests", "equipment", "equipment_loans",
            "attendance", "reports", "documents", "workers",
            "calc_results", "rab_items",
        ):
            conn.execute(f"UPDATE {tbl} SET owner_id=? WHERE owner_id IS NULL", (default_owner,))


def _migrate_to_v7(conn: sqlite3.Connection) -> None:
    """Idempotent migration to v7: per-device session tracking + rename admin username to 'sitex'."""
    _add_column_if_missing(conn, "user_devices", "session_hash", "TEXT", None)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_user_devices_user_active ON user_devices(user_id, is_active)")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    user_rows = conn.execute(
        """SELECT id, active_device_hash, active_session_hash, device_label, device_bound_at, last_login
           FROM users WHERE active_device_hash IS NOT NULL"""
    ).fetchall()
    for u in user_rows:
        if u["active_session_hash"]:
            conn.execute(
                """UPDATE user_devices SET session_hash=?
                   WHERE user_id=? AND device_hash=? AND is_active=1 AND session_hash IS NULL""",
                (u["active_session_hash"], u["id"], u["active_device_hash"]),
            )
        exists = conn.execute(
            "SELECT id FROM user_devices WHERE user_id=? AND device_hash=? AND is_active=1",
            (u["id"], u["active_device_hash"]),
        ).fetchone()
        if not exists:
            conn.execute(
                """INSERT INTO user_devices
                   (user_id, device_hash, session_hash, device_label, first_seen_at, last_seen_at, is_active)
                   VALUES (?, ?, ?, ?, ?, ?, 1)""",
                (
                    u["id"],
                    u["active_device_hash"],
                    u["active_session_hash"],
                    u["device_label"] or "Browser",
                    u["device_bound_at"] or now_str,
                    u["last_login"] or now_str,
                ),
            )

    legacy_admin = conn.execute(
        "SELECT id, nama_lengkap FROM users WHERE LOWER(username)='admin' AND role='admin'"
    ).fetchone()
    if legacy_admin:
        conflict = conn.execute(
            "SELECT id FROM users WHERE LOWER(username)='sitex' AND id!=?",
            (legacy_admin["id"],),
        ).fetchone()
        if not conflict:
            new_nama = legacy_admin["nama_lengkap"]
            if not new_nama or str(new_nama).strip() == "Administrator":
                new_nama = "Tim Pengembang SiteX"
            conn.execute(
                "UPDATE users SET username='sitex', nama_lengkap=? WHERE id=?",
                (new_nama, legacy_admin["id"]),
            )
            log.info("Migrasi: akun admin ID=%s diubah username menjadi 'sitex'.", legacy_admin["id"])


def _migrate_to_v8(conn: sqlite3.Connection) -> None:
    """Idempotent migration to v8: project BMKG ADM4, QRIS payment fields, password reset tokens."""
    _add_column_if_missing(conn, "projects", "adm4_code", "TEXT", None)
    _add_column_if_missing(conn, "projects", "adm4_label", "TEXT", None)
    _add_column_if_missing(conn, "payments", "payment_method", "TEXT", "'qris'")
    _add_column_if_missing(conn, "payments", "qris_payload", "TEXT", None)
    _add_column_if_missing(conn, "payments", "payment_url", "TEXT", None)
    _add_column_if_missing(conn, "payments", "expires_at", "TEXT", None)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS password_reset_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            token_hash TEXT UNIQUE NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pw_reset_user ON password_reset_tokens(user_id, created_at)")


def seed_ahsp_items(conn: sqlite3.Connection) -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for kode, uraian, satuan, harga, kategori in DEFAULT_AHSP_ITEMS:
        row = conn.execute("SELECT id FROM ahsp_items WHERE kode=?", (kode,)).fetchone()
        if not row:
            conn.execute(
                """INSERT INTO ahsp_items (kode, uraian, satuan, harga_satuan, kategori, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (kode, uraian, satuan, harga, kategori, now),
            )


def seed_demo_users(db_path: Path | str | None = None) -> None:
    """Only for explicit development/demo setup (never called in production)."""
    conn = open_connection(db_path)
    try:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        today = date.today().isoformat()
        until = (date.today() + timedelta(days=365)).isoformat()
        demo_users = [
            ("sitex", "admin123", "Tim Pengembang SiteX", "admin", 1, "active", today, until),
            ("engineer", "eng123", "Kontraktor Proyek", "engineer", 1, "active", today, until),
            ("qc", "qc123", "Pengawas Lapangan", "qc", 1, "active", today, until),
            ("gudang", "gdg123", "Kepala Gudang", "gudang", 1, "active", today, until),
            ("viewer", "view123", "Viewer (Baca Saja)", "viewer", 0, "inactive", None, None),
        ]
        for username, pw, nama, role, is_prem, sub_stat, p_since, p_until in demo_users:
            row = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
            if not row:
                conn.execute(
                    """INSERT INTO users
                       (username, password_hash, nama_lengkap, role, aktif,
                        is_premium, subscription_status, premium_since, premium_until, created_at)
                       VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?)""",
                    (username, generate_password_hash(pw), nama, role, is_prem, sub_stat, p_since, p_until, now),
                )
        conn.commit()
    finally:
        conn.close()


def ensure_bootstrap_admin(
    db_path: Path | str | None,
    username: str,
    password: str,
    full_name: str = "Tim Pengembang SiteX",
) -> bool:
    """Create the initial admin account idempotently from env bootstrap password."""
    import time

    clean_username = (username or "sitex").strip().lower()
    clean_password = (password or "").strip()
    clean_name = (full_name or "Tim Pengembang SiteX").strip() or "Tim Pengembang SiteX"
    if not clean_password:
        return False
    if len(clean_password) < 8:
        log.warning("ADMIN_BOOTSTRAP_PASSWORD diabaikan karena kurang dari 8 karakter.")
        return False

    for attempt in range(5):
        conn = open_connection(db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT id FROM users WHERE LOWER(username)=?",
                (clean_username,),
            ).fetchone()
            if existing:
                conn.rollback()
                return False

            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            today = date.today().isoformat()
            until = (date.today() + timedelta(days=3650)).isoformat()
            conn.execute(
                """INSERT INTO users
                   (username, password_hash, nama_lengkap, role, aktif,
                    is_premium, subscription_status, premium_since, premium_until, created_at)
                   VALUES (?, ?, ?, 'admin', 1, 1, 'active', ?, ?, ?)""",
                (
                    clean_username,
                    generate_password_hash(clean_password),
                    clean_name,
                    today,
                    until,
                    now,
                ),
            )
            conn.commit()
            log.info("Bootstrap admin '%s' berhasil dibuat.", clean_username)
            return True
        except sqlite3.OperationalError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            if "locked" in str(exc).lower() and attempt < 4:
                time.sleep(0.2 * (attempt + 1))
                continue
            raise
        finally:
            conn.close()
    return False


def init_db(db_path: Path | str | None = None) -> None:
    import time

    for attempt in range(5):
        conn = open_connection(db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.executescript(SCHEMA_SQL)
            row = conn.execute("SELECT MAX(version) v FROM schema_version").fetchone()
            cur_ver = row["v"] if row and row["v"] is not None else 0
            if cur_ver < CURRENT_SCHEMA_VERSION:
                if cur_ver < 6:
                    _migrate_to_v6(conn)
                if cur_ver < 7:
                    _migrate_to_v7(conn)
                if cur_ver < 8:
                    _migrate_to_v8(conn)
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                conn.execute(
                    "INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (?, ?)",
                    (CURRENT_SCHEMA_VERSION, now),
                )
            seed_ahsp_items(conn)
            conn.commit()
            return
        except sqlite3.OperationalError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            if "locked" in str(exc).lower() and attempt < 4:
                time.sleep(0.2 * (attempt + 1))
                continue
            raise
        finally:
            conn.close()
