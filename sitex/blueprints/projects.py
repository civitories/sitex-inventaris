import sqlite3
from datetime import date, datetime, timedelta

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user

from sitex.constants import DEFAULT_WORKING_DAYS_TEXT, PROJECT_STATUS, WORKING_DAY_PRESETS
from sitex.db import db_execute
from sitex.security import (
    active_subscription_required,
    auth_required,
    parse_float,
    parse_iso_date,
    role_required,
)
from sitex.services.audit_service import audit_log
from sitex.services.weather_service import is_valid_wilayah_code
from sitex.services.project_service import (
    create_project,
    delete_project,
    generate_s_curve,
    get_project,
    get_project_status_info,
    get_project_status_summary,
    get_projects_summaries_bulk,
    parse_working_days,
    working_days_to_text,
)

bp = Blueprint("projects", __name__)


@bp.route("/projects")
@auth_required
def projects_list():
    tid = current_user.tenant_id
    q = request.args.get("q", "").strip()
    if q:
        projects = db_execute(
            """SELECT * FROM projects
               WHERE owner_id=? AND (nama LIKE ? OR kode LIKE ? OR lokasi LIKE ? OR klien LIKE ?)
               ORDER BY id DESC""",
            (tid, f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%"),
            fetch="all",
        ) or []
    else:
        projects = db_execute("SELECT * FROM projects WHERE owner_id=? ORDER BY id DESC", (tid,), fetch="all") or []

    summaries = get_projects_summaries_bulk(tid)
    for p in projects:
        s = summaries.get(p["id"], {"total_task": 0, "progres": 0.0})
        p["_task_count"] = s["total_task"]
        p["_progress"] = s["progres"]
    return render_template("projects/list.html", title="Daftar Proyek", projects=projects, q=q)


@bp.route("/projects/new", methods=["GET", "POST"])
@role_required("admin", "engineer")
@active_subscription_required
def project_new():
    tid = current_user.tenant_id
    if request.method == "POST":
        nama = request.form.get("nama", "").strip()
        kode = request.form.get("kode", "").strip() or None
        status = request.form.get("status", "Berjalan")
        if status not in PROJECT_STATUS:
            status = "Berjalan"
        if not nama:
            flash("Nama proyek wajib diisi.", "danger")
            return redirect(url_for("projects.project_new"))
        try:
            nilai = parse_float(request.form.get("nilai_kontrak", 0), "Nilai kontrak", min_val=0, default=0.0)
            tgl_mulai = parse_iso_date(request.form.get("tanggal_mulai"), "Tanggal mulai")
            tgl_selesai = parse_iso_date(request.form.get("tanggal_selesai"), "Tanggal selesai")
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("projects.project_new"))

        if kode:
            dup = db_execute("SELECT id FROM projects WHERE owner_id=? AND kode=?", (tid, kode), fetch="one")
            if dup:
                flash(f"Kode proyek '{kode}' sudah digunakan.", "danger")
                return redirect(url_for("projects.project_new"))

        adm4_code = request.form.get("adm4_code", "").strip() or None
        adm4_label = request.form.get("adm4_label", "").strip() or None
        if adm4_code and not is_valid_wilayah_code(adm4_code, "adm4"):
            flash("Format kode wilayah BMKG ADM4 tidak valid (contoh: 64.72.03.1007).", "danger")
            return redirect(url_for("projects.project_new"))

        wd = parse_working_days(request.form.get("default_working_days", DEFAULT_WORKING_DAYS_TEXT))
        try:
            pid = create_project(
                owner_id=tid,
                nama=nama,
                kode=kode,
                lokasi=request.form.get("lokasi", "").strip() or None,
                adm4_code=adm4_code,
                adm4_label=adm4_label,
                klien=request.form.get("klien", "").strip() or None,
                nilai_kontrak=nilai,
                tanggal_mulai=tgl_mulai,
                tanggal_selesai=tgl_selesai,
                status=status,
                pm=request.form.get("pm", "").strip() or None,
                deskripsi=request.form.get("deskripsi", "").strip() or None,
                wd=wd,
            )
        except sqlite3.IntegrityError:
            flash("Kode proyek sudah digunakan.", "danger")
            return redirect(url_for("projects.project_new"))

        session["last_project_id"] = pid
        flash("Proyek berhasil dibuat.", "success")
        return redirect(url_for("projects.project_detail", pid=pid))

    return render_template(
        "projects/form.html",
        title="Proyek Baru",
        project=None,
        status_list=PROJECT_STATUS,
        presets=WORKING_DAY_PRESETS,
        today=date.today().isoformat(),
        default_end=(date.today() + timedelta(days=90)).isoformat(),
    )


@bp.route("/projects/<int:pid>")
@auth_required
def project_detail(pid):
    tid = current_user.tenant_id
    project = get_project(pid, tid)
    if not project:
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("projects.projects_list"))

    session["last_project_id"] = pid
    tab = request.args.get("tab", "ringkasan")
    summary = get_project_status_summary(pid, tid)
    status_info = get_project_status_info(pid, tid)
    s_curve_data = generate_s_curve(pid, tid) if tab in ("ringkasan", "jadwal") else []

    rab_items = db_execute(
        "SELECT * FROM rab_items WHERE project_id=? AND owner_id=? ORDER BY id", (pid, tid), fetch="all"
    ) or []
    total_anggaran = sum((it["volume"] or 0) * (it["harga_satuan"] or 0) for it in rab_items)
    total_realisasi = sum(it["realisasi"] or 0 for it in rab_items)
    for it in rab_items:
        tot = (it["volume"] or 0) * (it["harga_satuan"] or 0)
        it["bobot_otomatis"] = round(tot / total_anggaran * 100, 2) if total_anggaran else 0
    ahsp_list = db_execute("SELECT * FROM ahsp_items ORDER BY kode", fetch="all") or []

    reports = db_execute(
        "SELECT * FROM reports WHERE project_id=? AND owner_id=? ORDER BY date DESC, id DESC LIMIT 30",
        (pid, tid),
        fetch="all",
    ) or []
    findings = db_execute(
        "SELECT * FROM qc_ncr WHERE project_id=? AND owner_id=? ORDER BY id DESC LIMIT 30",
        (pid, tid),
        fetch="all",
    ) or []
    materials = db_execute(
        """SELECT m.*, COALESCE(SUM(CASE WHEN mt.type='keluar' THEN mt.qty ELSE 0 END), 0) AS used_qty
           FROM materials m
           LEFT JOIN material_transactions mt ON mt.material_id=m.id AND mt.project_id=?
           WHERE m.owner_id=?
           GROUP BY m.id
           ORDER BY m.name LIMIT 50""",
        (pid, tid),
        fetch="all",
    ) or []
    tasks = db_execute(
        "SELECT * FROM wbs_tasks WHERE project_id=? AND owner_id=? ORDER BY id", (pid, tid), fetch="all"
    ) or []

    return render_template(
        "projects/detail.html",
        title=project["nama"],
        project=project,
        tab=tab,
        summary=summary,
        status_info=status_info,
        project_status=status_info["status"],
        s_curve_data=s_curve_data,
        rab_items=rab_items,
        ahsp_list=ahsp_list,
        total_anggaran=total_anggaran,
        total_realisasi=total_realisasi,
        reports=reports,
        findings=findings,
        materials=materials,
        tasks=tasks,
    )


@bp.route("/projects/<int:pid>/edit", methods=["GET", "POST"])
@role_required("admin", "engineer")
@active_subscription_required
def project_edit(pid):
    tid = current_user.tenant_id
    project = get_project(pid, tid)
    if not project:
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("projects.projects_list"))

    if request.method == "POST":
        nama = request.form.get("nama", "").strip()
        kode = request.form.get("kode", "").strip() or None
        status = request.form.get("status", "Berjalan")
        if status not in PROJECT_STATUS:
            status = "Berjalan"
        if not nama:
            flash("Nama proyek wajib diisi.", "danger")
            return redirect(url_for("projects.project_edit", pid=pid))
        try:
            nilai = parse_float(request.form.get("nilai_kontrak", 0), "Nilai kontrak", min_val=0, default=0.0)
            tgl_mulai = parse_iso_date(request.form.get("tanggal_mulai"), "Tanggal mulai")
            tgl_selesai = parse_iso_date(request.form.get("tanggal_selesai"), "Tanggal selesai")
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("projects.project_edit", pid=pid))

        if kode:
            dup = db_execute("SELECT id FROM projects WHERE owner_id=? AND kode=? AND id!=?", (tid, kode, pid), fetch="one")
            if dup:
                flash(f"Kode proyek '{kode}' sudah digunakan proyek lain.", "danger")
                return redirect(url_for("projects.project_edit", pid=pid))

        adm4_code = request.form.get("adm4_code", "").strip() or None
        adm4_label = request.form.get("adm4_label", "").strip() or None
        if adm4_code and not is_valid_wilayah_code(adm4_code, "adm4"):
            flash("Format kode wilayah BMKG ADM4 tidak valid (contoh: 64.72.03.1007).", "danger")
            return redirect(url_for("projects.project_edit", pid=pid))

        wd = parse_working_days(request.form.get("default_working_days", DEFAULT_WORKING_DAYS_TEXT))
        try:
            db_execute(
                """UPDATE projects SET kode=?, nama=?, lokasi=?, adm4_code=?, adm4_label=?, klien=?, nilai_kontrak=?,
                   tanggal_mulai=?, tanggal_selesai=?, status=?, pm=?, deskripsi=?,
                   default_working_days=?, updated_at=? WHERE id=? AND owner_id=?""",
                (
                    kode,
                    nama,
                    request.form.get("lokasi", "").strip() or None,
                    adm4_code,
                    adm4_label,
                    request.form.get("klien", "").strip() or None,
                    nilai,
                    tgl_mulai,
                    tgl_selesai,
                    status,
                    request.form.get("pm", "").strip() or None,
                    request.form.get("deskripsi", "").strip() or None,
                    working_days_to_text(wd),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    pid,
                    tid,
                ),
            )
        except sqlite3.IntegrityError:
            flash("Kode proyek bentrok dengan data lain.", "danger")
            return redirect(url_for("projects.project_edit", pid=pid))

        audit_log("update", "projects", pid, {"nama": nama})
        flash("Data proyek diperbarui.", "success")
        return redirect(url_for("projects.project_detail", pid=pid))

    return render_template(
        "projects/form.html",
        title="Edit Proyek",
        project=project,
        status_list=PROJECT_STATUS,
        presets=WORKING_DAY_PRESETS,
        today=date.today().isoformat(),
        default_end=(date.today() + timedelta(days=90)).isoformat(),
    )


@bp.route("/projects/<int:pid>/delete", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def project_delete(pid):
    tid = current_user.tenant_id
    project = get_project(pid, tid)
    if not project:
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("projects.projects_list"))
    confirm = request.form.get("confirm_name", "").strip()
    if confirm != project["nama"]:
        flash("Nama konfirmasi tidak cocok.", "danger")
        return redirect(url_for("projects.project_detail", pid=pid))
    delete_project(pid, tid)
    flash("Proyek dihapus.", "success")
    return redirect(url_for("projects.projects_list"))
