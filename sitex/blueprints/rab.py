from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, send_file, session, url_for
from flask_login import current_user

from sitex.db import db_execute
from sitex.security import (
    active_subscription_required,
    auth_required,
    parse_float,
    role_required,
    sanitize_filename_download,
)
from sitex.services.audit_service import audit_log
from sitex.services.export_service import export_rab_pdf_bytes, export_xlsx
from sitex.services.project_service import get_project, get_projects

bp = Blueprint("rab", __name__)


def _load_rab_data(pid: int, owner_id: int):
    items = db_execute(
        "SELECT * FROM rab_items WHERE project_id=? AND owner_id=? ORDER BY id",
        (pid, owner_id),
        fetch="all",
    ) or []
    total_anggaran = sum((it["volume"] or 0) * (it["harga_satuan"] or 0) for it in items)
    total_realisasi = sum(it["realisasi"] or 0 for it in items)
    pct_terpakai = (total_realisasi / total_anggaran * 100) if total_anggaran else 0.0
    for it in items:
        total = (it["volume"] or 0) * (it["harga_satuan"] or 0)
        it["bobot_otomatis"] = round(total / total_anggaran * 100, 2) if total_anggaran else 0.0
    return items, total_anggaran, total_realisasi, pct_terpakai


@bp.route("/rab")
@auth_required
@role_required("admin", "engineer", "qc", "viewer")
def rab_index():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    pid = request.args.get("project_id", type=int)
    if not pid and session.get("last_project_id"):
        pid = session.get("last_project_id")
    if not pid and len(projects) == 1:
        pid = projects[0]["id"]
    project = get_project(pid, tid) if pid else None
    if project:
        session["last_project_id"] = project["id"]
    items, total_anggaran, total_realisasi, pct_terpakai = ([], 0.0, 0.0, 0.0)
    ahsp_list = db_execute("SELECT * FROM ahsp_items ORDER BY kode", fetch="all") or []
    if project:
        items, total_anggaran, total_realisasi, pct_terpakai = _load_rab_data(project["id"], tid)
    return render_template(
        "rab/index.html",
        title="RAB & Biaya",
        projects=projects,
        project=project,
        items=items,
        ahsp_list=ahsp_list,
        total_anggaran=total_anggaran,
        total_realisasi=total_realisasi,
        pct_terpakai=pct_terpakai,
    )


@bp.route("/rab/project/<int:pid>/item/new", methods=["GET", "POST"])
@bp.route("/rab/item/<int:iid>/edit", methods=["GET", "POST"])
@role_required("admin", "engineer")
@active_subscription_required
def rab_item_form(pid=None, iid=None):
    tid = current_user.tenant_id
    item = db_execute("SELECT * FROM rab_items WHERE id=? AND owner_id=?", (iid, tid), fetch="one") if iid else None
    if iid and not item:
        flash("Item RAB tidak ditemukan.", "danger")
        return redirect(url_for("rab.rab_index"))
    if item:
        pid = item["project_id"]
    project = get_project(pid, tid) if pid else None
    if not project:
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("rab.rab_index"))

    ahsp_list = db_execute("SELECT * FROM ahsp_items ORDER BY kode", fetch="all") or []

    if request.method == "POST":
        uraian = request.form.get("uraian", "").strip()
        satuan = request.form.get("satuan", "").strip()
        kode = request.form.get("kode", "").strip() or None
        if not uraian or not satuan:
            flash("Uraian pekerjaan dan satuan wajib diisi.", "danger")
            return redirect(request.url)
        try:
            volume = parse_float(request.form.get("volume", 1), "Volume", min_val=0)
            harga_satuan = parse_float(request.form.get("harga_satuan", 0), "Harga satuan", min_val=0, default=0.0)
            realisasi = parse_float(request.form.get("realisasi", 0), "Realisasi", min_val=0, default=0.0)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(request.url)

        if item:
            db_execute(
                """UPDATE rab_items SET kode=?, uraian=?, volume=?, satuan=?,
                   harga_satuan=?, realisasi=? WHERE id=? AND owner_id=?""",
                (kode, uraian, volume, satuan, harga_satuan, realisasi, iid, tid),
            )
            audit_log("update", "rab_items", iid, {"uraian": uraian})
        else:
            new_id = db_execute(
                """INSERT INTO rab_items
                   (owner_id, project_id, kode, uraian, volume, satuan, harga_satuan, realisasi, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (tid, pid, kode, uraian, volume, satuan, harga_satuan, realisasi, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            )
            audit_log("create", "rab_items", new_id, {"uraian": uraian, "project_id": pid})
        session["last_project_id"] = pid
        flash("Item RAB disimpan.", "success")
        if request.form.get("next_tab") == "rab":
            return redirect(url_for("projects.project_detail", pid=pid, tab="rab"))
        return redirect(url_for("rab.rab_index", project_id=pid))

    return render_template("rab/form.html", title="Form Item RAB", project=project, item=item, ahsp_list=ahsp_list)


@bp.route("/rab/item/<int:iid>/delete", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def rab_item_delete(iid):
    tid = current_user.tenant_id
    item = db_execute("SELECT * FROM rab_items WHERE id=? AND owner_id=?", (iid, tid), fetch="one")
    if item:
        return_url = (
            url_for("projects.project_detail", pid=item["project_id"], tab="rab")
            if request.form.get("next_tab") == "rab"
            else url_for("rab.rab_index", project_id=item["project_id"])
        )
        session["undo_action"] = {
            "type": "delete_rab_item",
            "label": f"Item RAB '{item['uraian']}' dihapus",
            "data": item,
            "return_url": return_url,
        }
        db_execute("DELETE FROM rab_items WHERE id=? AND owner_id=?", (iid, tid))
        audit_log("delete", "rab_items", iid)
        flash("Item RAB dihapus.", "success")
        return redirect(return_url)
    flash("Item tidak ditemukan.", "danger")
    return redirect(url_for("rab.rab_index"))


@bp.route("/rab/project/<int:pid>/export")
@role_required("admin", "engineer", "qc", "viewer")
def rab_export(pid):
    tid = current_user.tenant_id
    project = get_project(pid, tid)
    if not project:
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("rab.rab_index"))
    items, total_anggaran, total_realisasi, _ = _load_rab_data(pid, tid)
    rows = []
    for it in items:
        total = (it["volume"] or 0) * (it["harga_satuan"] or 0)
        rows.append({
            "kode": it["kode"] or "",
            "uraian": it["uraian"],
            "volume": it["volume"],
            "satuan": it["satuan"],
            "harga": it["harga_satuan"],
            "total": total,
            "bobot": it["bobot_otomatis"],
            "realisasi": it["realisasi"] or 0,
        })
    bio = export_xlsx(
        rows,
        [
            ("kode", "Kode"),
            ("uraian", "Uraian"),
            ("volume", "Volume"),
            ("satuan", "Satuan"),
            ("harga", "Harga Satuan"),
            ("total", "Total"),
            ("bobot", "Bobot (%)"),
            ("realisasi", "Realisasi"),
        ],
        sheet_name="RAB",
        currency_keys={"harga", "total", "realisasi"},
        totals_row={"uraian": "TOTAL", "total": total_anggaran, "bobot": 100.0 if items else 0.0, "realisasi": total_realisasi},
    )
    if bio is None:
        flash("openpyxl belum terpasang.", "warning")
        return redirect(url_for("rab.rab_index", project_id=pid))
    fname = sanitize_filename_download(f"RAB_{project['nama']}", "RAB") + ".xlsx"
    return send_file(
        bio,
        as_attachment=True,
        download_name=fname,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route("/rab/project/<int:pid>/export-pdf")
@role_required("admin", "engineer", "qc", "viewer")
def rab_export_pdf(pid):
    tid = current_user.tenant_id
    project = get_project(pid, tid)
    if not project:
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("rab.rab_index"))
    items, total_anggaran, total_realisasi, _ = _load_rab_data(pid, tid)
    bio = export_rab_pdf_bytes(project, items, total_anggaran, total_realisasi)
    if bio is None:
        flash("ReportLab belum terpasang untuk ekspor PDF.", "warning")
        return redirect(url_for("rab.rab_index", project_id=pid))
    fname = sanitize_filename_download(f"RAB_{project['nama']}", "RAB") + ".pdf"
    return send_file(bio, as_attachment=True, download_name=fname, mimetype="application/pdf")


@bp.route("/rab/kirim", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def rab_kirim_dari_kalkulator():
    tid = current_user.tenant_id
    pid = request.form.get("project_id", type=int)
    uraian = request.form.get("uraian", "").strip()
    satuan = request.form.get("satuan", "").strip() or "unit"
    if not pid or not uraian:
        flash("Pilih proyek & isi uraian pekerjaan.", "danger")
        return redirect(request.referrer or url_for("rab.rab_index"))
    project = get_project(pid, tid)
    if not project:
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("rab.rab_index"))
    try:
        volume = parse_float(request.form.get("volume", 1), "Volume", min_val=0, default=1.0)
        harga = parse_float(request.form.get("harga_satuan", 0), "Harga satuan", min_val=0, default=0.0)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(request.referrer or url_for("rab.rab_index"))

    db_execute(
        """INSERT INTO rab_items
           (owner_id, project_id, uraian, volume, satuan, harga_satuan, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (tid, pid, uraian, volume, satuan, harga, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    audit_log("create", "rab_items", pid, {"uraian": uraian, "source": "calculator"})
    flash("Item dikirim ke RAB.", "success")
    return redirect(url_for("rab.rab_index", project_id=pid))
