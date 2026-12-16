import io
import zipfile
from datetime import date, datetime
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, send_from_directory, session, url_for
from flask_login import current_user

try:
    import qrcode
    from qrcode.image.pil import PilImage
    QRCODE_AVAILABLE = True
except ImportError:
    QRCODE_AVAILABLE = False

from sitex.constants import UPLOAD_BUCKETS
from sitex.db import db_execute, db_transaction
from sitex.security import _reject_unauthenticated, active_subscription_required, auth_required, verify_active_session_and_device
from sitex.services.audit_service import audit_log
from sitex.services.project_service import get_project_status_info, get_projects_summaries_bulk

bp = Blueprint("dashboard", __name__)


def _public_base_url() -> str:
    configured = (current_app.config.get("SITE_URL") or "").strip().rstrip("/")
    if configured:
        return configured
    return request.url_root.rstrip("/")


@bp.route("/robots.txt")
def robots_txt():
    base = _public_base_url()
    lines = [
        "User-agent: *",
        "Allow: /",
        "Allow: /splash",
        "Allow: /about",
        "Allow: /pricing",
        "Allow: /download",
        "Allow: /login",
        "Allow: /register",
        "Disallow: /admin/",
        "Disallow: /billing/",
        "Disallow: /webhook/",
        "Disallow: /files/",
        "Disallow: /undo",
        f"Sitemap: {base}/sitemap.xml",
    ]
    return Response("\n".join(lines) + "\n", mimetype="text/plain; charset=utf-8")


@bp.route("/sitemap.xml")
def sitemap_xml():
    base = _public_base_url()
    today_iso = date.today().isoformat()
    pages = [
        ("/", "weekly", "1.0"),
        ("/splash", "weekly", "0.9"),
        ("/pricing", "weekly", "0.9"),
        ("/download", "weekly", "0.9"),
        ("/about", "monthly", "0.8"),
        ("/login", "monthly", "0.7"),
        ("/register", "monthly", "0.7"),
    ]
    url_nodes = "\n".join(
        f"  <url>\n    <loc>{base}{path}</loc>\n    <lastmod>{today_iso}</lastmod>\n"
        f"    <changefreq>{freq}</changefreq>\n    <priority>{prio}</priority>\n  </url>"
        for path, freq, prio in pages
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{url_nodes}\n"
        "</urlset>\n"
    )
    return Response(xml, mimetype="application/xml; charset=utf-8")


@bp.route("/manifest.webmanifest")
def web_manifest():
    manifest = {
        "id": "/",
        "name": current_app.config.get("APP_NAME", "SiteX Inventaris"),
        "short_name": "SiteX",
        "description": current_app.config.get("APP_FULL_NAME", "Manajemen Gudang, Material & Rekayasa Konstruksi"),
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#12122E",
        "theme_color": "#12122E",
        "categories": ["business", "productivity", "utilities"],
        "icons": [
            {
                "src": url_for("static", filename="icons/icon-192.png"),
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": url_for("static", filename="icons/icon-512.png"),
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": url_for("static", filename="favicon.svg"),
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any",
            },
        ],
        "shortcuts": [
            {"name": "Buat Laporan Harian", "url": "/laporan/form"},
            {"name": "Scan QR Gudang", "url": "/warehouse/scan"},
            {"name": "Prakiraan Cuaca BMKG", "url": "/cuaca"},
        ],
    }
    resp = Response(
        jsonify(manifest).get_data(as_text=True),
        mimetype="application/manifest+json; charset=utf-8",
    )
    return resp


@bp.route("/sw.js")
def service_worker():
    sw_code = """const CACHE_NAME = 'sitex-inventaris-v4-2';
const PRECACHE_URLS = [
  '/offline',
  '/static/css/app.css?v=retro3',
  '/static/css/fonts.css?v=retro3',
  '/static/favicon.svg',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_URLS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.match(req).then((cached) =>
        cached || fetch(req).then((resp) => {
          if (resp && resp.ok) {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, copy));
          }
          return resp;
        })
      )
    );
    return;
  }

  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).catch(() => caches.match('/offline'))
    );
  }
});
"""
    resp = Response(sw_code, mimetype="application/javascript; charset=utf-8")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.route("/offline")
def offline_page():
    return render_template("offline.html", title="Koneksi Terputus")


@bp.route("/.well-known/assetlinks.json")
def android_assetlinks():
    pkg = (current_app.config.get("ANDROID_ASSETLINKS_PACKAGE") or "").strip()
    sha = (current_app.config.get("ANDROID_ASSETLINKS_SHA256") or "").strip()
    if not pkg or not sha:
        return jsonify([])
    return jsonify([
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": pkg,
                "sha256_cert_fingerprints": [s.strip() for s in sha.split(",") if s.strip()],
            },
        }
    ])


@bp.route("/download")
def download_app_page():
    base_url = _public_base_url()
    return render_template(
        "download.html",
        title="Download Aplikasi",
        public_url=base_url,
        qr_ready=QRCODE_AVAILABLE,
    )


@bp.route("/download/qr.png")
def download_qr_image():
    if not QRCODE_AVAILABLE:
        abort(404)
    target_url = _public_base_url() + url_for("dashboard.download_app_page")
    img = qrcode.make(target_url, image_factory=PilImage)
    bio = io.BytesIO()
    img.save(bio, "PNG")
    bio.seek(0)
    return send_file(bio, mimetype="image/png", download_name="sitex_download_qr.png")


@bp.route("/download/windows-app")
def download_windows_app():
    base_url = _public_base_url()
    bat_content = (
        "@echo off\r\n"
        f"set APP_URL={base_url}\r\n"
        "where msedge >nul 2>nul\r\n"
        "if %errorlevel%==0 (\r\n"
        '  start "" msedge --app=%APP_URL%\r\n'
        "  exit /b 0\r\n"
        ")\r\n"
        "where chrome >nul 2>nul\r\n"
        "if %errorlevel%==0 (\r\n"
        '  start "" chrome --app=%APP_URL%\r\n'
        "  exit /b 0\r\n"
        ")\r\n"
        'start "" "%APP_URL%"\r\n'
    )
    vbs_content = (
        'Set WshShell = CreateObject("WScript.Shell")\r\n'
        'Set FSO = CreateObject("Scripting.FileSystemObject")\r\n'
        'curDir = FSO.GetParentFolderName(WScript.ScriptFullName)\r\n'
        'WshShell.Run Chr(34) & curDir & "\\SiteX Inventaris.bat" & Chr(34), 0, False\r\n'
    )
    readme_content = (
        "SITEX INVENTARIS - DESKTOP APP LAUNCHER (WINDOWS)\r\n"
        "===================================================\r\n"
        f"Domain Web Aplikasi : {base_url}\r\n\n"
        "Cara Menggunakan:\r\n"
        "1. Ekstrak seluruh isi file ZIP ini ke folder pilihan Anda.\r\n"
        "2. Klik dua kali 'SiteX Inventaris.vbs' (tanpa jendela CMD) atau 'SiteX Inventaris.bat'.\r\n"
        "3. Aplikasi akan terbuka sebagai jendela aplikasi mandiri (standalone window).\r\n"
        "4. Untuk install permanen ke Start Menu / Desktop Windows, buka link di Edge/Chrome\r\n"
        "   lalu klik ikon Install di ujung kanan address bar.\r\n"
    )
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("SiteX Inventaris.bat", bat_content)
        zf.writestr("SiteX Inventaris.vbs", vbs_content)
        zf.writestr("PANDUAN_INSTALL.txt", readme_content)
    bio.seek(0)
    return send_file(
        bio,
        as_attachment=True,
        download_name="SiteX_Inventaris_Desktop_App.zip",
        mimetype="application/zip",
    )


@bp.route("/healthz")
def healthz():
    try:
        db_execute("SELECT 1", fetch="one")
        return jsonify({"status": "ok"}), 200
    except Exception:
        return jsonify({"status": "error"}), 500


@bp.route("/")
def index():
    if not current_user.is_authenticated:
        return render_template("splash.html", title="Smart Construction & Warehouse", is_landing=True)
    ok, msg = verify_active_session_and_device()
    if not ok:
        return _reject_unauthenticated(msg or "Silakan login terlebih dahulu.")
    return _render_dashboard()


@bp.route("/dashboard")
@auth_required
def dashboard_home():
    return _render_dashboard()


def _render_dashboard():
    tid = current_user.tenant_id
    today_iso = date.today().isoformat()
    stats = {}
    stats["projects"] = db_execute("SELECT COUNT(*) c FROM projects WHERE owner_id=?", (tid,), fetch="one")["c"]
    stats["projects_aktif"] = db_execute(
        "SELECT COUNT(*) c FROM projects WHERE owner_id=? AND status='Berjalan'", (tid,), fetch="one"
    )["c"]
    stats["qc_total"] = db_execute("SELECT COUNT(*) c FROM qc_inspections WHERE owner_id=?", (tid,), fetch="one")["c"]
    stats["qc_fail"] = db_execute(
        "SELECT COUNT(*) c FROM qc_inspections WHERE owner_id=? AND result='FAIL'", (tid,), fetch="one"
    )["c"]
    stats["materials"] = db_execute("SELECT COUNT(*) c FROM materials WHERE owner_id=?", (tid,), fetch="one")["c"]
    stats["low_stock"] = db_execute(
        "SELECT COUNT(*) c FROM materials WHERE owner_id=? AND stock <= min_stock", (tid,), fetch="one"
    )["c"]
    stats["equipment_total"] = db_execute("SELECT COUNT(*) c FROM equipment WHERE owner_id=?", (tid,), fetch="one")["c"]
    stats["loans_active"] = db_execute(
        "SELECT COUNT(*) c FROM equipment_loans WHERE owner_id=? AND status='DIPINJAM'", (tid,), fetch="one"
    )["c"]
    stats["att_today"] = db_execute(
        "SELECT COUNT(*) c FROM attendance WHERE owner_id=? AND date=?",
        (tid, today_iso),
        fetch="one",
    )["c"]
    stats["ncr_open"] = db_execute(
        "SELECT COUNT(*) c FROM qc_ncr WHERE owner_id=? AND status!='SELESAI'", (tid,), fetch="one"
    )["c"]
    stats["mr_open"] = db_execute(
        "SELECT COUNT(*) c FROM material_requests WHERE owner_id=? AND status='DIAJUKAN'", (tid,), fetch="one"
    )["c"]

    rab_row = db_execute(
        """SELECT COUNT(*) AS rab_count,
                  COALESCE(SUM(volume * harga_satuan), 0) AS total_anggaran,
                  COALESCE(SUM(realisasi), 0) AS total_realisasi
           FROM rab_items WHERE owner_id=?""",
        (tid,),
        fetch="one",
    ) or {"rab_count": 0, "total_anggaran": 0, "total_realisasi": 0}
    stats["total_anggaran"] = float(rab_row["total_anggaran"] or 0)
    stats["total_realisasi"] = float(rab_row["total_realisasi"] or 0)
    stats["sisa_anggaran"] = stats["total_anggaran"] - stats["total_realisasi"]
    stats["pct_anggaran"] = round((stats["total_realisasi"] / stats["total_anggaran"] * 100), 1) if stats["total_anggaran"] else 0.0

    # Bulk RAB totals per project to spot overbudget projects
    rab_by_proj = {}
    for rr in (db_execute(
        """SELECT project_id,
                  COALESCE(SUM(volume * harga_satuan), 0) AS angg,
                  COALESCE(SUM(realisasi), 0) AS real
           FROM rab_items WHERE owner_id=? GROUP BY project_id""",
        (tid,),
        fetch="all",
    ) or []):
        rab_by_proj[int(rr["project_id"])] = (float(rr["angg"]), float(rr["real"]))

    # Open findings per project
    open_ncr_by_proj = {}
    for nr in (db_execute(
        "SELECT project_id, COUNT(*) c FROM qc_ncr WHERE owner_id=? AND status!='SELESAI' AND project_id IS NOT NULL GROUP BY project_id",
        (tid,),
        fetch="all",
    ) or []):
        open_ncr_by_proj[int(nr["project_id"])] = int(nr["c"])

    # Reports made today per project
    reports_today_pids = {
        int(r["project_id"])
        for r in (db_execute(
            "SELECT DISTINCT project_id FROM reports WHERE owner_id=? AND date=? AND project_id IS NOT NULL",
            (tid, today_iso),
            fetch="all",
        ) or [])
    }

    all_projects = db_execute("SELECT * FROM projects WHERE owner_id=? ORDER BY id DESC LIMIT 20", (tid,), fetch="all") or []
    summaries = get_projects_summaries_bulk(tid)
    attention_projects = []
    projects_missing_report = []
    prog_sum = 0.0
    active_count = 0

    for p in all_projects:
        s = summaries.get(p["id"], {"progres": 0.0, "total_task": 0})
        p["progress"] = s["progres"]
        p["schedule_info"] = get_project_status_info(p["id"], tid)
        angg, real = rab_by_proj.get(p["id"], (0.0, 0.0))
        p["rab_anggaran"] = angg
        p["rab_realisasi"] = real
        p["open_findings"] = open_ncr_by_proj.get(p["id"], 0)
        p["has_report_today"] = p["id"] in reports_today_pids

        if p["status"] == "Berjalan":
            prog_sum += p["progress"]
            active_count += 1
            if not p["has_report_today"]:
                projects_missing_report.append(p)

        reasons = []
        if p["schedule_info"]["status"] == "TERLAMBAT":
            reasons.append(p["schedule_info"]["summary_text"])
        if angg > 0 and real > angg:
            reasons.append("Realisasi melebihi anggaran RAB")
        if p["open_findings"] > 0:
            reasons.append(f"{p['open_findings']} temuan belum selesai")
        if reasons:
            p["attention_reasons"] = reasons
            attention_projects.append(p)

    stats["avg_progress"] = round(prog_sum / active_count, 1) if active_count else 0.0
    stats["reports_today"] = db_execute(
        "SELECT COUNT(*) c FROM reports WHERE owner_id=? AND date=?", (tid, today_iso), fetch="one"
    )["c"]
    total_reports = db_execute("SELECT COUNT(*) c FROM reports WHERE owner_id=?", (tid,), fetch="one")["c"]

    onboarding = {
        "has_project": stats["projects"] > 0,
        "has_rab": int(rab_row["rab_count"] or 0) > 0,
        "has_report": total_reports > 0,
    }
    onboarding["completed"] = sum(1 for v in onboarding.values() if v)
    onboarding["show"] = onboarding["completed"] < 3

    open_findings = db_execute(
        """SELECT n.*, p.nama AS _project_nama
           FROM qc_ncr n LEFT JOIN projects p ON p.id=n.project_id
           WHERE n.owner_id=? AND n.status!='SELESAI'
           ORDER BY CASE n.prioritas WHEN 'Tinggi' THEN 1 WHEN 'Sedang' THEN 2 ELSE 3 END, n.id DESC LIMIT 5""",
        (tid,),
        fetch="all",
    ) or []

    low_stock_items = db_execute(
        "SELECT * FROM materials WHERE owner_id=? AND stock <= min_stock ORDER BY stock ASC LIMIT 4",
        (tid,),
        fetch="all",
    ) or []

    return render_template(
        "dashboard/index.html",
        title="Dashboard",
        stats=stats,
        recent_projects=all_projects[:5],
        attention_projects=attention_projects[:5],
        projects_missing_report=projects_missing_report[:4],
        open_findings=open_findings,
        low_stock_items=low_stock_items,
        onboarding=onboarding,
    )


@bp.route("/undo", methods=["POST"])
@active_subscription_required
def undo_last_action():
    tid = current_user.tenant_id
    act = session.pop("undo_action", None)
    if not act:
        flash("Tidak ada aksi yang dapat dibatalkan.", "info")
        return redirect(request.referrer or url_for("dashboard.index"))

    atype = act.get("type")
    data = act.get("data") or {}
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if atype == "delete_rab_item" and data.get("owner_id") == tid:
        new_id = db_execute(
            """INSERT INTO rab_items
               (owner_id, project_id, kode, uraian, volume, satuan, harga_satuan, realisasi, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                tid, data["project_id"], data.get("kode"), data["uraian"],
                data["volume"], data["satuan"], data["harga_satuan"],
                data.get("realisasi", 0), data.get("created_at") or now_str,
            ),
        )
        audit_log("undo_delete", "rab_items", new_id, {"uraian": data["uraian"]})
        flash(f"Item RAB '{data['uraian']}' berhasil dikembalikan.", "success")
    elif atype == "delete_report" and data.get("owner_id") == tid:
        with db_transaction() as conn:
            conn.execute(
                """INSERT INTO reports
                   (id, owner_id, project_id, type, project, date, pic, weather, worker_count,
                    activities, obstacles, location, plan, actual, notes, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    data["id"], tid, data.get("project_id"), data.get("type"), data.get("project"),
                    data.get("date"), data.get("pic"), data.get("weather"), data.get("worker_count", 0),
                    data.get("activities"), data.get("obstacles"), data.get("location"),
                    data.get("plan", 0), data.get("actual", 0), data.get("notes"),
                    data.get("status", "Draft"), data.get("created_at") or now_str, now_str,
                ),
            )
            for p in act.get("photos") or []:
                conn.execute(
                    "INSERT INTO report_photos (report_id, owner_id, file_name, caption, created_at) VALUES (?, ?, ?, ?, ?)",
                    (data["id"], tid, p["file_name"], p.get("caption"), p.get("created_at") or now_str),
                )
        audit_log("undo_delete", "reports", data["id"])
        flash("Laporan yang dihapus berhasil dikembalikan.", "success")
    elif atype == "delete_wbs_task" and data.get("owner_id") == tid:
        new_id = db_execute(
            """INSERT INTO wbs_tasks
               (owner_id, project_id, stage_id, nama, bobot, progress, start_date, duration,
                predecessor_id, working_days, lokasi, position, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                tid, data["project_id"], data.get("stage_id"), data["nama"],
                data.get("bobot", 0), data.get("progress", 0), data.get("start_date"),
                data.get("duration", 1), data.get("predecessor_id"),
                data.get("working_days"), data.get("lokasi", "Dalam"),
                data.get("position", 0), data.get("created_at") or now_str,
            ),
        )
        audit_log("undo_delete", "wbs_tasks", new_id, {"nama": data["nama"]})
        flash(f"Pekerjaan '{data['nama']}' berhasil dikembalikan.", "success")
    else:
        flash("Aksi tidak dapat diurungkan.", "warning")

    return redirect(act.get("return_url") or request.referrer or url_for("dashboard.index"))


@bp.route("/about")
def about_us():
    return render_template("about.html", title="Tentang Aplikasi")


@bp.route("/notifications/read-all", methods=["GET", "POST"])
@auth_required
def notifications_read_all():
    tid = current_user.tenant_id
    role = current_user.role
    db_execute(
        """UPDATE notifications SET is_read=1
           WHERE owner_id=? AND (user_role IS NULL OR user_role=?)""",
        (tid, role),
    )
    return redirect(request.referrer or url_for("dashboard.index"))


@bp.route("/files/<bucket>/<path:filename>")
@auth_required
def serve_private_upload(bucket, filename):
    if bucket not in UPLOAD_BUCKETS or "/" in filename or "\\" in filename or ".." in filename:
        abort(404)
    tid = current_user.tenant_id

    # Verify tenant ownership in DB before serving file
    owner_checks = {
        "qc": ("SELECT 1 FROM qc_inspections WHERE photo=? AND owner_id=?", (filename, tid)),
        "ncr": ("SELECT 1 FROM qc_ncr WHERE (photo=? OR bukti_perbaikan=?) AND owner_id=?", (filename, filename, tid)),
        "attendance": ("SELECT 1 FROM attendance WHERE photo=? AND owner_id=?", (filename, tid)),
        "workers": ("SELECT 1 FROM workers WHERE photo=? AND owner_id=?", (filename, tid)),
        "reports": ("SELECT 1 FROM report_photos WHERE file_name=? AND owner_id=?", (filename, tid)),
        "mr": ("SELECT 1 FROM material_requests WHERE 1=0 AND owner_id=?", (tid,)),
    }
    sql, params = owner_checks[bucket]
    if not db_execute(sql, params, fetch="one"):
        abort(404)

    target_dir = Path(current_app.config["UPLOAD_DIR"]) / bucket
    if not (target_dir / filename).exists():
        # Legacy fallback only if file exists inside old static/uploads and DB row belongs to tenant
        legacy_dir = Path(current_app.config["BASE_DIR"]) / "static" / "uploads" / bucket
        if (legacy_dir / filename).exists():
            resp = send_from_directory(legacy_dir, filename)
            resp.headers["X-Content-Type-Options"] = "nosniff"
            return resp
        abort(404)

    resp = send_from_directory(target_dir, filename)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp
