import json
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, send_file, send_from_directory, session, url_for
from flask_login import current_user

from sitex.constants import (
    ALLOWED_IMAGE_EXT,
    DAILY_WEATHER_OPTIONS,
    DOC_CATEGORIES,
    REPORT_STATUSES,
    REPORT_TYPES,
)
from sitex.db import db_execute, db_transaction
from sitex.security import (
    active_subscription_required,
    auth_required,
    parse_float,
    parse_int,
    parse_iso_date,
    role_required,
    sanitize_filename_download,
    save_document_upload,
    save_private_upload,
)
from sitex.services.audit_service import audit_log
from sitex.services.export_service import export_report_pdf_bytes
from sitex.services.project_service import get_project, get_project_status_summary, get_projects
from sitex.services.weather_service import (
    ambil_peringatan_dini_bmkg,
    ambil_prakiraan_bmkg,
    cari_wilayah_bmkg,
    map_bmkg_desc_to_daily_weather,
)

bp = Blueprint("reports", __name__)


@bp.route("/laporan")
@auth_required
def laporan_dashboard():
    tid = current_user.tenant_id
    pid = request.args.get("project_id", type=int)
    query = "SELECT * FROM reports WHERE owner_id=?"
    params = [tid]
    if pid:
        query += " AND project_id=?"
        params.append(pid)
    query += " ORDER BY date DESC, id DESC LIMIT 50"
    reports = db_execute(query, tuple(params), fetch="all") or []
    projects = get_projects(tid)

    # Photo count per report
    photo_counts = {}
    pc_rows = db_execute("SELECT report_id, COUNT(*) c FROM report_photos WHERE owner_id=? GROUP BY report_id", (tid,), fetch="all") or []
    for r in pc_rows:
        photo_counts[r["report_id"]] = int(r["c"])

    return render_template(
        "reports/laporan_list.html",
        title="Laporan Harian & Proyek",
        reports=reports,
        projects=projects,
        project_id=pid,
        photo_counts=photo_counts,
    )


@bp.route("/laporan/auto-prefill", methods=["POST"])
@role_required("admin", "engineer", "qc")
@active_subscription_required
def laporan_auto_prefill():
    tid = current_user.tenant_id
    today = date.today().isoformat()
    projects = get_projects(tid)
    created_ids = []
    now_iso = datetime.now().isoformat(timespec="seconds")

    for p in projects:
        s = get_project_status_summary(p["id"], tid)
        qc_count = db_execute(
            "SELECT COUNT(*) c FROM qc_inspections WHERE project_id=? AND owner_id=? AND inspection_date=?",
            (p["id"], tid, today),
            fetch="one",
        )["c"]
        mr_count = db_execute(
            "SELECT COUNT(*) c FROM material_requests WHERE project_id=? AND owner_id=? AND date(created_at)=?",
            (p["id"], tid, today),
            fetch="one",
        )["c"]
        att_count = db_execute(
            "SELECT COUNT(*) c FROM attendance WHERE project_id=? AND owner_id=? AND date=?",
            (p["id"], tid, today),
            fetch="one",
        )["c"]
        activities = f"Ringkasan otomatis: progres {s['progres']:.1f}%, {qc_count} inspeksi QC, {mr_count} MR, {att_count} absensi."
        weather_auto = "Cerah"
        if p.get("adm4_code"):
            try:
                fc = ambil_prakiraan_bmkg(p["adm4_code"], fallback_label=p.get("adm4_label") or p.get("lokasi") or "")
                hlist = fc.get("harian_list") or []
                today_entry = next((h for h in hlist if h.get("is_today")), hlist[0] if hlist else None)
                if today_entry:
                    weather_auto = map_bmkg_desc_to_daily_weather(today_entry.get("desc", ""))
            except Exception:
                weather_auto = "Cerah"
        rid = f"RPT-{datetime.now():%Y%m%d}-{uuid4().hex[:6].upper()}"
        db_execute(
            """INSERT INTO reports
               (id, owner_id, project_id, type, project, date, pic, weather, worker_count,
                activities, obstacles, plan, actual, notes, status, created_at, updated_at)
               VALUES (?, ?, ?, 'Laporan Harian', ?, ?, ?, ?, ?, ?, '', 0, ?, ?, 'Draft', ?, ?)""",
            (rid, tid, p["id"], p["nama"], today, current_user.nama_lengkap or current_user.username, weather_auto, att_count, activities, s["progres"], activities, now_iso, now_iso),
        )
        created_ids.append(rid)

    audit_log("auto_prefill", "reports", None, {"count": len(created_ids)})
    flash(f"Berhasil membuat {len(created_ids)} draft laporan harian.", "success")
    return redirect(url_for("reports.laporan_dashboard"))


@bp.route("/laporan/api/project-weather/<int:pid>")
@auth_required
def laporan_api_project_weather(pid):
    tid = current_user.tenant_id
    project = get_project(pid, tid)
    if not project:
        return jsonify({"success": False, "message": "Proyek tidak ditemukan."}), 404

    adm4 = (project.get("adm4_code") or "").strip()
    fallback_label = (project.get("adm4_label") or project.get("lokasi") or "").strip()
    if not adm4 and fallback_label:
        try:
            found = cari_wilayah_bmkg(fallback_label)
            if found:
                adm4 = found[0]["adm4"]
                fallback_label = found[0].get("label") or fallback_label
        except Exception:
            adm4 = ""

    if not adm4:
        return jsonify({
            "success": False,
            "message": "Proyek ini belum memiliki kode wilayah BMKG ADM4. Atur di menu Edit Proyek.",
        })

    try:
        fc = ambil_prakiraan_bmkg(adm4, fallback_label=fallback_label)
    except Exception as exc:
        return jsonify({"success": False, "message": f"Gagal mengambil cuaca BMKG: {exc}"}), 502

    hlist = fc.get("harian_list") or []
    today_entry = next((h for h in hlist if h.get("is_today")), hlist[0] if hlist else None)
    if not today_entry:
        return jsonify({"success": False, "message": "Data harian BMKG tidak tersedia."})

    lok = fc.get("lokasi") or {}
    alerts = ambil_peringatan_dini_bmkg(lok.get("provinsi"))
    matched_alert = next((a for a in alerts if a.get("is_match")), None)
    lokasi_label = ", ".join(p for p in (lok.get("desa"), lok.get("kecamatan"), lok.get("kotkab"), lok.get("provinsi")) if p) or fallback_label

    return jsonify({
        "success": True,
        "adm4": lok.get("adm4") or adm4,
        "lokasi_label": lokasi_label,
        "weather_option": map_bmkg_desc_to_daily_weather(today_entry.get("desc", "")),
        "weather_desc": today_entry.get("desc", ""),
        "tmin": today_entry.get("tmin"),
        "tmax": today_entry.get("tmax"),
        "tp_total": today_entry.get("tp_total"),
        "ws_max": today_entry.get("ws_max"),
        "sumber": fc.get("sumber", "BMKG"),
        "nowcast_title": matched_alert["title"] if matched_alert else None,
        "nowcast_desc": matched_alert["description"] if matched_alert else None,
    })


@bp.route("/laporan/form", methods=["GET", "POST"])
@bp.route("/laporan/form/<rid>", methods=["GET", "POST"])
@role_required("admin", "engineer", "qc")
@active_subscription_required
def laporan_form(rid=None):
    tid = current_user.tenant_id
    projects = get_projects(tid)
    old = db_execute("SELECT * FROM reports WHERE id=? AND owner_id=?", (rid, tid), fetch="one") if rid else None
    if rid and not old:
        flash("Laporan tidak ditemukan.", "danger")
        return redirect(url_for("reports.laporan_dashboard"))

    if request.method == "POST":
        now = datetime.now().isoformat(timespec="seconds")
        rtype = request.form.get("type", "Laporan Harian")
        if rtype not in REPORT_TYPES:
            rtype = "Laporan Harian"
        rstatus = request.form.get("status", "Draft")
        if rstatus not in REPORT_STATUSES:
            rstatus = "Draft"
        weather = request.form.get("weather", "Cerah")
        if weather not in DAILY_WEATHER_OPTIONS:
            weather = "Cerah"

        pid = request.form.get("project_id", type=int)
        project_nama = request.form.get("project_nama", "").strip()
        if pid:
            p = get_project(pid, tid)
            if not p:
                flash("Proyek tidak valid.", "danger")
                return redirect(request.url)
            project_nama = p["nama"]

        try:
            rdate = parse_iso_date(request.form.get("date"), "Tanggal laporan", required=True)
            worker_count = parse_int(request.form.get("worker_count", 0), "Jumlah pekerja", min_val=0, max_val=10000, default=0)
            plan = parse_float(request.form.get("plan", 0), "Rencana (%)", min_val=0, max_val=100, default=0.0)
            actual = parse_float(request.form.get("actual", 0), "Realisasi (%)", min_val=0, max_val=100, default=0.0)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(request.url)

        uploaded_files = request.files.getlist("photos") + request.files.getlist("photo")
        saved_photos = []
        try:
            for fs in uploaded_files:
                if fs and fs.filename:
                    fname = save_private_upload(fs, "reports", ALLOWED_IMAGE_EXT, verify_image=True)
                    if fname:
                        saved_photos.append(fname)
        except ValueError as exc:
            flash(f"Foto tidak valid: {exc}", "danger")
            return redirect(request.url)

        pic = request.form.get("pic", "").strip() or (current_user.nama_lengkap or current_user.username)
        activities = request.form.get("activities", "").strip()
        obstacles = request.form.get("obstacles", "").strip()
        notes = request.form.get("notes", "").strip()
        location = request.form.get("location", "").strip()
        new_id = rid or f"RPT-{datetime.now():%Y%m%d}-{uuid4().hex[:6].upper()}"

        with db_transaction() as conn:
            if old:
                conn.execute(
                    """UPDATE reports SET type=?, project=?, project_id=?, date=?, pic=?,
                       weather=?, worker_count=?, activities=?, obstacles=?, location=?,
                       plan=?, actual=?, notes=?, status=?, updated_at=?
                       WHERE id=? AND owner_id=?""",
                    (rtype, project_nama, pid, rdate, pic, weather, worker_count, activities, obstacles, location, plan, actual, notes, rstatus, now, rid, tid),
                )
            else:
                conn.execute(
                    """INSERT INTO reports
                       (id, owner_id, project_id, type, project, date, pic, weather, worker_count,
                        activities, obstacles, location, plan, actual, notes, status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (new_id, tid, pid, rtype, project_nama, rdate, pic, weather, worker_count, activities, obstacles, location, plan, actual, notes, rstatus, now, now),
                )
            for fname in saved_photos:
                conn.execute(
                    "INSERT INTO report_photos (report_id, owner_id, file_name, caption, created_at) VALUES (?, ?, ?, ?, ?)",
                    (new_id, tid, fname, request.form.get("photo_caption", "").strip() or None, now),
                )

        if pid:
            session["last_project_id"] = pid
        audit_log("upsert", "reports", new_id, {"photos": len(saved_photos), "project_id": pid})
        flash("Laporan berhasil disimpan.", "success")
        return redirect(url_for("reports.laporan_detail", rid=new_id))

    photos = db_execute("SELECT * FROM report_photos WHERE report_id=? AND owner_id=? ORDER BY id", (rid, tid), fetch="all") or [] if rid else []
    pre_pid = request.args.get("project_id", type=int) or session.get("last_project_id")
    if not pre_pid and len(projects) == 1:
        pre_pid = projects[0]["id"]
    return render_template(
        "reports/laporan_form.html",
        title="Form Laporan Lapangan",
        report=old,
        photos=photos,
        projects=projects,
        pre_pid=pre_pid,
        weather_options=DAILY_WEATHER_OPTIONS,
        report_types=REPORT_TYPES,
        report_statuses=REPORT_STATUSES,
        today=date.today().isoformat(),
    )


@bp.route("/laporan/detail/<rid>")
@auth_required
def laporan_detail(rid):
    tid = current_user.tenant_id
    r = db_execute("SELECT * FROM reports WHERE id=? AND owner_id=?", (rid, tid), fetch="one")
    if not r:
        flash("Laporan tidak ditemukan.", "danger")
        return redirect(url_for("reports.laporan_dashboard"))
    photos = db_execute("SELECT * FROM report_photos WHERE report_id=? AND owner_id=? ORDER BY id", (rid, tid), fetch="all") or []
    return render_template("reports/laporan_detail.html", title=r["type"] or "Detail Laporan", r=r, photos=photos)


@bp.route("/laporan/<rid>/delete", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def laporan_delete(rid):
    tid = current_user.tenant_id
    r = db_execute("SELECT * FROM reports WHERE id=? AND owner_id=?", (rid, tid), fetch="one")
    if r:
        photos = db_execute("SELECT * FROM report_photos WHERE report_id=? AND owner_id=?", (rid, tid), fetch="all") or []
        session["undo_action"] = {
            "type": "delete_report",
            "label": f"Laporan {r.get('date') or ''} dihapus",
            "data": r,
            "photos": photos,
            "return_url": url_for("reports.laporan_dashboard"),
        }
        db_execute("DELETE FROM reports WHERE id=? AND owner_id=?", (rid, tid))
        audit_log("delete", "reports", rid)
        flash("Laporan dihapus.", "success")
    return redirect(url_for("reports.laporan_dashboard"))


@bp.route("/laporan/<rid>/pdf")
@auth_required
def laporan_pdf(rid):
    tid = current_user.tenant_id
    r = db_execute("SELECT * FROM reports WHERE id=? AND owner_id=?", (rid, tid), fetch="one")
    if not r:
        flash("Laporan tidak ditemukan.", "danger")
        return redirect(url_for("reports.laporan_dashboard"))
    photos = db_execute("SELECT * FROM report_photos WHERE report_id=? AND owner_id=? ORDER BY id", (rid, tid), fetch="all") or []
    bio = export_report_pdf_bytes(r, photos)
    if bio is None:
        flash("ReportLab belum terpasang.", "warning")
        return redirect(url_for("reports.laporan_detail", rid=rid))
    fname = sanitize_filename_download(f"Laporan_{r.get('date', '')}_{rid}", "Laporan") + ".pdf"
    return send_file(bio, as_attachment=True, download_name=fname, mimetype="application/pdf")


# ============================================================
#  DOKUMEN PROYEK
# ============================================================
@bp.route("/dokumen")
@auth_required
def dokumen_dashboard():
    tid = current_user.tenant_id
    docs = db_execute("SELECT * FROM documents WHERE owner_id=? ORDER BY uploaded_at DESC LIMIT 50", (tid,), fetch="all") or []
    return render_template("reports/dokumen_list.html", title="Dokumen Proyek", documents=docs)


@bp.route("/dokumen/form", methods=["GET", "POST"])
@role_required("admin", "engineer", "qc", "gudang")
@active_subscription_required
def dokumen_form():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        if not title:
            flash("Judul dokumen wajib diisi.", "danger")
            return redirect(request.url)

        did = f"DOC-{datetime.now():%Y%m%d}-{uuid4().hex[:6].upper()}"
        try:
            orig_name, target = save_document_upload(request.files.get("file"), did, version=1)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(request.url)

        pid = request.form.get("project_id", type=int)
        project_nama = None
        if pid:
            p = get_project(pid, tid)
            if p:
                project_nama = p["nama"]

        now = datetime.now().isoformat(timespec="seconds")
        uploader = request.form.get("uploader", "").strip() or current_user.username
        versions = [{
            "version": 1,
            "file_name": orig_name,
            "file_path": str(target),
            "uploaded_by": uploader,
            "uploaded_at": now,
            "note": "Initial",
        }]
        db_execute(
            """INSERT INTO documents
               (id, owner_id, project_id, title, project, category, file_name, file_path,
                uploaded_by, uploaded_at, updated_at, current_version, versions_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
            (did, tid, pid, title, project_nama, request.form.get("category", "Lainnya"), orig_name, str(target), uploader, now, now, json.dumps(versions, ensure_ascii=False)),
        )
        audit_log("create", "documents", did, {"title": title})
        flash("Dokumen berhasil diupload.", "success")
        return redirect(url_for("reports.dokumen_dashboard"))

    return render_template("reports/dokumen_form.html", title="Upload Dokumen", categories=DOC_CATEGORIES, projects=projects)


@bp.route("/dokumen/detail/<did>")
@auth_required
def dokumen_detail(did):
    tid = current_user.tenant_id
    doc = db_execute("SELECT * FROM documents WHERE id=? AND owner_id=?", (did, tid), fetch="one")
    if not doc:
        flash("Dokumen tidak ditemukan.", "danger")
        return redirect(url_for("reports.dokumen_dashboard"))
    try:
        versions = json.loads(doc.get("versions_json") or "[]")
    except Exception:
        versions = []
    return render_template("reports/dokumen_detail.html", title=doc["title"], doc=doc, versions=versions)


@bp.route("/dokumen/detail/<did>/new-version", methods=["POST"])
@role_required("admin", "engineer", "qc", "gudang")
@active_subscription_required
def dokumen_new_version(did):
    tid = current_user.tenant_id
    doc = db_execute("SELECT * FROM documents WHERE id=? AND owner_id=?", (did, tid), fetch="one")
    if not doc:
        flash("Dokumen tidak ditemukan.", "danger")
        return redirect(url_for("reports.dokumen_dashboard"))
    try:
        versions = json.loads(doc.get("versions_json") or "[]")
    except Exception:
        versions = []
    new_ver = (doc.get("current_version") or 1) + 1
    try:
        orig_name, target = save_document_upload(request.files.get("file"), did, version=new_ver)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("reports.dokumen_detail", did=did))

    now = datetime.now().isoformat(timespec="seconds")
    uploader = current_user.username
    versions.append({
        "version": new_ver,
        "file_name": orig_name,
        "file_path": str(target),
        "uploaded_by": uploader,
        "uploaded_at": now,
        "note": "Revisi",
    })
    db_execute(
        """UPDATE documents SET file_name=?, file_path=?, current_version=?,
           versions_json=?, updated_at=? WHERE id=? AND owner_id=?""",
        (orig_name, str(target), new_ver, json.dumps(versions, ensure_ascii=False), now, did, tid),
    )
    audit_log("update", "documents", did, {"version": new_ver})
    flash(f"Versi v{new_ver} diupload tanpa menimpa versi lama.", "success")
    return redirect(url_for("reports.dokumen_detail", did=did))


@bp.route("/dokumen/download/<did>")
@auth_required
def dokumen_download(did):
    tid = current_user.tenant_id
    doc = db_execute("SELECT * FROM documents WHERE id=? AND owner_id=?", (did, tid), fetch="one")
    if not doc:
        flash("Dokumen tidak ditemukan.", "danger")
        return redirect(url_for("reports.dokumen_dashboard"))

    ver_req = request.args.get("v", type=int)
    file_path = doc["file_path"]
    dl_name = doc["file_name"]
    if ver_req:
        try:
            versions = json.loads(doc.get("versions_json") or "[]")
            match = next((v for v in versions if v.get("version") == ver_req), None)
            if match:
                file_path = match["file_path"]
                dl_name = match["file_name"]
        except Exception:
            pass

    p = Path(file_path)
    if not p.exists():
        flash("File tidak ditemukan di penyimpanan.", "danger")
        return redirect(url_for("reports.dokumen_detail", did=did))
    resp = send_from_directory(p.parent, p.name, as_attachment=True, download_name=dl_name)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp
