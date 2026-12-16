import json
from datetime import date, datetime

from flask import Blueprint, flash, redirect, render_template, request, send_file, session, url_for
from flask_login import current_user

from sitex.constants import (
    ALLOWED_IMAGE_EXT,
    NCR_CATEGORIES,
    NCR_PRIORITIES,
    NCR_STATUS,
    QC_INSPECTION_TEMPLATES,
    QC_STATUS_FLOW,
)
from sitex.db import db_execute, db_transaction
from sitex.security import (
    active_subscription_required,
    auth_required,
    parse_iso_date,
    role_required,
    sanitize_filename_download,
    save_private_upload,
)
from sitex.services.audit_service import audit_log, create_notification
from sitex.services.export_service import export_findings_pdf_bytes, export_qc_blank_pdf_bytes, export_qc_pdf_bytes
from sitex.services.project_service import get_project, get_projects

bp = Blueprint("qc", __name__)


def _tpl_items_texts(tpl: dict) -> list[str]:
    return [it.get("text", "") if isinstance(it, dict) else str(it) for it in tpl.get("items", [])]


def _tpl_is_kritis(tpl: dict, idx: int) -> bool:
    items = tpl.get("items", [])
    if idx < len(items) and isinstance(items[idx], dict):
        return bool(items[idx].get("kritis"))
    return False


def _get_qc_templates_for_ui() -> dict:
    combined = dict(QC_INSPECTION_TEMPLATES)
    rows = db_execute("SELECT * FROM qc_templates", fetch="all") or []
    for r in rows:
        try:
            items = json.loads(r["items_json"])
        except Exception:
            items = []
        combined[r["form_code"]] = {
            "name": r["name"],
            "category": r["category"],
            "items": items,
            "manual": bool(r["manual"]),
        }
    return combined


def _next_doc_number(form_code: str, owner_id: int) -> str:
    y = datetime.now().year
    row = db_execute(
        "SELECT COUNT(*) c FROM qc_inspections WHERE form_code=? AND owner_id=?",
        (form_code, owner_id),
        fetch="one",
    )
    seq = (row["c"] if row else 0) + 1
    return f"{form_code}/{y}/{seq:04d}"


@bp.route("/qc")
@auth_required
def qc_hub():
    return render_template("qc/hub.html", title="Quality Control & Temuan")


@bp.route("/qc/form", methods=["GET", "POST"])
@role_required("admin", "engineer", "qc")
@active_subscription_required
def qc_form():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    templates_ui = _get_qc_templates_for_ui()

    if request.method == "POST":
        form_code = request.form.get("form_code", "")
        tpl = templates_ui.get(form_code)
        if not tpl:
            flash("Template QC tidak valid.", "danger")
            return redirect(url_for("qc.qc_form"))

        pid_raw = request.form.get("project_id", "").strip()
        project_id = None
        project_nama = request.form.get("project", "").strip()
        if pid_raw:
            try:
                p = get_project(int(pid_raw), tid)
                if p:
                    project_id = p["id"]
                    project_nama = p["nama"]
            except ValueError:
                pass

        location = request.form.get("location", "").strip()
        inspector = request.form.get("inspector", "").strip()
        if not location or not inspector:
            flash("Lokasi dan nama inspector wajib diisi.", "danger")
            return redirect(url_for("qc.qc_form"))

        try:
            insp_date = parse_iso_date(request.form.get("inspection_date"), "Tanggal inspeksi", required=True)
            photo_name = save_private_upload(request.files.get("photo"), "qc", ALLOWED_IMAGE_EXT, verify_image=True)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("qc.qc_form"))

        notes = request.form.get("notes", "")
        items_texts = _tpl_items_texts(tpl)
        items = []
        any_kritis_nok = False
        for i, item_text in enumerate(items_texts):
            if tpl.get("manual"):
                manual_item = request.form.get(f"item_manual_{i}", "").strip()
                item_text_final = manual_item if manual_item else item_text
            else:
                item_text_final = item_text
            res = request.form.get(f"item_result_{i}", "N/A")
            if res not in ("OK", "NOK", "N/A"):
                res = "N/A"
            note = request.form.get(f"item_note_{i}", "")
            is_kritis = _tpl_is_kritis(tpl, i)
            items.append({"item": item_text_final, "result": res, "note": note, "kritis": 1 if is_kritis else 0})
            if res == "NOK" and is_kritis:
                any_kritis_nok = True

        result_status = "FAIL" if any_kritis_nok else "PASS"
        doc_number = _next_doc_number(form_code, tid)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with db_transaction() as conn:
            cur = conn.execute(
                """INSERT INTO qc_inspections
                   (owner_id, project_id, form_code, project, location, inspector, inspection_date,
                    category, status, result, notes, photo, doc_number, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?)""",
                (tid, project_id, form_code, project_nama, location, inspector, insp_date, tpl["category"], result_status, notes, photo_name, doc_number, now_str),
            )
            insp_id = cur.lastrowid
            for it in items:
                it_cur = conn.execute(
                    "INSERT INTO qc_items (inspection_id, item, result, note, kritis) VALUES (?, ?, ?, ?, ?)",
                    (insp_id, it["item"], it["result"], it["note"], it["kritis"]),
                )
                if it["result"] == "NOK":
                    conn.execute(
                        """INSERT INTO qc_ncr
                           (owner_id, inspection_id, item_id, project_id, judul, kategori, prioritas, deskripsi, status, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)""",
                        (
                            tid, insp_id, it_cur.lastrowid, project_id,
                            f"Temuan QC {form_code}: {it['item'][:80]}",
                            tpl["category"] if tpl["category"] in NCR_CATEGORIES else "Lainnya",
                            "Tinggi" if it["kritis"] else "Sedang",
                            f"[{form_code}] {it['item']}" + (f" — {it['note']}" if it["note"] else ""),
                            now_str,
                        ),
                    )

        audit_log("create", "qc_inspections", insp_id, {"form_code": form_code, "result": result_status})
        if result_status == "FAIL":
            create_notification(
                tid, "qc", "Inspeksi QC FAIL",
                f"{doc_number} - {project_nama or '-'} ({location}) memiliki item kritis NOK",
                url_for("qc.qc_detail", inspection_id=insp_id),
            )
        flash(f"Inspeksi disimpan. No: {doc_number}. Hasil: {result_status}", "success")
        return redirect(url_for("qc.qc_history"))

    return render_template(
        "qc/form.html",
        title="Form Inspeksi QC",
        qc_templates=templates_ui,
        projects=projects,
        today=date.today().isoformat(),
    )


@bp.route("/qc/history")
@auth_required
def qc_history():
    tid = current_user.tenant_id
    q = request.args.get("q", "").strip()
    result_filter = request.args.get("result", "").strip()
    project_id = request.args.get("project_id", type=int)
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()

    query = "SELECT * FROM qc_inspections WHERE owner_id=?"
    params = [tid]
    if q:
        query += " AND (project LIKE ? OR location LIKE ? OR inspector LIKE ?)"
        params += [f"%{q}%"] * 3
    if result_filter in ("PASS", "FAIL"):
        query += " AND result=?"
        params.append(result_filter)
    if project_id:
        query += " AND project_id=?"
        params.append(project_id)
    if date_from:
        query += " AND inspection_date >= ?"
        params.append(date_from)
    if date_to:
        query += " AND inspection_date <= ?"
        params.append(date_to)
    query += " ORDER BY id DESC LIMIT 200"

    rows = db_execute(query, tuple(params), fetch="all") or []
    projects = get_projects(tid)
    return render_template(
        "qc/history.html",
        title="Riwayat Inspeksi QC",
        inspections=rows,
        q=q,
        result_filter=result_filter,
        project_id=project_id,
        date_from=date_from,
        date_to=date_to,
        projects=projects,
    )


@bp.route("/qc/detail/<int:inspection_id>")
@auth_required
def qc_detail(inspection_id):
    tid = current_user.tenant_id
    insp = db_execute("SELECT * FROM qc_inspections WHERE id=? AND owner_id=?", (inspection_id, tid), fetch="one")
    if not insp:
        flash("Inspeksi tidak ditemukan.", "danger")
        return redirect(url_for("qc.qc_history"))
    items = db_execute("SELECT * FROM qc_items WHERE inspection_id=?", (inspection_id,), fetch="all") or []
    ncrs = db_execute("SELECT * FROM qc_ncr WHERE inspection_id=? AND owner_id=? ORDER BY id DESC", (inspection_id, tid), fetch="all") or []
    return render_template(
        "qc/detail.html",
        title="Detail Inspeksi QC",
        insp=insp,
        items=items,
        ncrs=ncrs,
        status_flow=QC_STATUS_FLOW,
    )


@bp.route("/qc/detail/<int:inspection_id>/status", methods=["POST"])
@role_required("admin", "engineer", "qc")
@active_subscription_required
def qc_update_status(inspection_id):
    tid = current_user.tenant_id
    insp = db_execute("SELECT id FROM qc_inspections WHERE id=? AND owner_id=?", (inspection_id, tid), fetch="one")
    if not insp:
        flash("Inspeksi tidak ditemukan.", "danger")
        return redirect(url_for("qc.qc_history"))
    new_status = request.form.get("new_status", "")
    if new_status not in QC_STATUS_FLOW:
        flash("Status tidak valid.", "danger")
        return redirect(url_for("qc.qc_detail", inspection_id=inspection_id))
    db_execute("UPDATE qc_inspections SET status=? WHERE id=? AND owner_id=?", (new_status, inspection_id, tid))
    audit_log("update", "qc_inspections", inspection_id, {"status": new_status})
    flash("Status inspeksi diperbarui.", "success")
    return redirect(url_for("qc.qc_detail", inspection_id=inspection_id))


@bp.route("/qc/detail/<int:inspection_id>/pdf")
@auth_required
def qc_download_pdf(inspection_id):
    tid = current_user.tenant_id
    insp = db_execute("SELECT * FROM qc_inspections WHERE id=? AND owner_id=?", (inspection_id, tid), fetch="one")
    if not insp:
        flash("Inspeksi tidak ditemukan.", "danger")
        return redirect(url_for("qc.qc_history"))
    items = db_execute("SELECT * FROM qc_items WHERE inspection_id=?", (inspection_id,), fetch="all") or []
    bio = export_qc_pdf_bytes(insp, items)
    if bio is None:
        flash("ReportLab tidak tersedia, gunakan mode cetak.", "warning")
        return redirect(url_for("qc.qc_print_view", inspection_id=inspection_id))
    fname = sanitize_filename_download(f"QC_{insp.get('form_code', 'QC')}_{inspection_id}", "QC") + ".pdf"
    return send_file(bio, as_attachment=True, download_name=fname, mimetype="application/pdf")


@bp.route("/qc/detail/<int:inspection_id>/print")
@auth_required
def qc_print_view(inspection_id):
    tid = current_user.tenant_id
    insp = db_execute("SELECT * FROM qc_inspections WHERE id=? AND owner_id=?", (inspection_id, tid), fetch="one")
    if not insp:
        flash("Inspeksi tidak ditemukan.", "danger")
        return redirect(url_for("qc.qc_history"))
    items = db_execute("SELECT * FROM qc_items WHERE inspection_id=?", (inspection_id,), fetch="all") or []
    ok_count = sum(1 for it in items if it["result"] == "OK")
    nok_count = sum(1 for it in items if it["result"] == "NOK")
    na_count = sum(1 for it in items if it["result"] == "N/A")
    total = len(items)
    pass_pct = round((ok_count / total) * 100, 1) if total else 0
    return render_template(
        "qc/print.html",
        insp=insp,
        items=items,
        ok_count=ok_count,
        nok_count=nok_count,
        na_count=na_count,
        total=total,
        pass_pct=pass_pct,
        now_str=datetime.now().strftime("%d %b %Y %H:%M"),
    )


@bp.route("/qc/templates")
@auth_required
def qc_template_manage():
    templates_ui = _get_qc_templates_for_ui()
    return render_template("qc/templates.html", title="Template Checklist QC", qc_templates=templates_ui)


@bp.route("/qc/templates/<form_code>/blank-pdf")
@auth_required
def qc_blank_pdf(form_code):
    tpl = _get_qc_templates_for_ui().get(form_code)
    if not tpl:
        flash("Template tidak ditemukan.", "danger")
        return redirect(url_for("qc.qc_template_manage"))
    bio = export_qc_blank_pdf_bytes(form_code, tpl)
    if bio is None:
        return redirect(url_for("qc.qc_blank_print", form_code=form_code))
    fname = sanitize_filename_download(f"QC_KOSONG_{form_code}", "QC_Form") + ".pdf"
    return send_file(bio, as_attachment=True, download_name=fname, mimetype="application/pdf")


@bp.route("/qc/templates/<form_code>/blank-print")
@auth_required
def qc_blank_print(form_code):
    tpl = _get_qc_templates_for_ui().get(form_code)
    if not tpl:
        flash("Template tidak ditemukan.", "danger")
        return redirect(url_for("qc.qc_template_manage"))
    return render_template(
        "qc/blank_print.html",
        form_code=form_code,
        tpl=tpl,
        items=_tpl_items_texts(tpl),
        now_str=datetime.now().strftime("%d %b %Y %H:%M"),
    )


# ============================================================
#  CATATAN TEMUAN & NCR (MANDIRI + DARI QC)
# ============================================================
@bp.route("/qc/ncr")
@bp.route("/temuan")
@auth_required
def qc_ncr_list():
    tid = current_user.tenant_id
    project_id = request.args.get("project_id", type=int)
    status_filter = request.args.get("status", "").strip()
    q = request.args.get("q", "").strip()

    query = """SELECT n.*, p.nama AS _project_nama
               FROM qc_ncr n LEFT JOIN projects p ON p.id=n.project_id
               WHERE n.owner_id=?"""
    params = [tid]
    if project_id:
        query += " AND n.project_id=?"
        params.append(project_id)
    if status_filter in NCR_STATUS:
        query += " AND n.status=?"
        params.append(status_filter)
    if q:
        query += " AND (n.deskripsi LIKE ? OR n.judul LIKE ? OR n.pic LIKE ?)"
        params += [f"%{q}%"] * 3
    query += " ORDER BY n.id DESC LIMIT 200"

    ncrs = db_execute(query, tuple(params), fetch="all") or []
    all_rows = db_execute("SELECT status FROM qc_ncr WHERE owner_id=?", (tid,), fetch="all") or []
    stats = {
        "total": len(all_rows),
        "open": sum(1 for n in all_rows if n["status"] == "OPEN"),
        "proses": sum(1 for n in all_rows if n["status"] == "PROSES"),
        "selesai": sum(1 for n in all_rows if n["status"] == "SELESAI"),
    }
    projects = get_projects(tid)
    return render_template(
        "qc/ncr_list.html",
        title="Catatan Temuan & NCR",
        ncrs=ncrs,
        stats=stats,
        projects=projects,
        project_id=project_id,
        status_filter=status_filter,
        q=q,
        statuses=NCR_STATUS,
    )


@bp.route("/qc/ncr/new", methods=["GET", "POST"])
@bp.route("/temuan/new", methods=["GET", "POST"])
@role_required("admin", "engineer", "qc")
@active_subscription_required
def qc_ncr_new():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    pre_pid = request.args.get("project_id", type=int) or session.get("last_project_id")
    if not pre_pid and len(projects) == 1:
        pre_pid = projects[0]["id"]

    if request.method == "POST":
        pid = request.form.get("project_id", type=int)
        if pid and not get_project(pid, tid):
            flash("Proyek tidak ditemukan.", "danger")
            return redirect(url_for("qc.qc_ncr_list"))
        judul = request.form.get("judul", "").strip()
        deskripsi = request.form.get("deskripsi", "").strip()
        if not deskripsi:
            flash("Deskripsi temuan wajib diisi.", "danger")
            return redirect(request.url)
        kategori = request.form.get("kategori", "Lainnya")
        if kategori not in NCR_CATEGORIES:
            kategori = "Lainnya"
        prioritas = request.form.get("prioritas", "Sedang")
        if prioritas not in NCR_PRIORITIES:
            prioritas = "Sedang"
        pic = request.form.get("pic", "").strip() or None
        try:
            tenggat = parse_iso_date(request.form.get("tenggat"), "Tenggat")
            photo = save_private_upload(request.files.get("photo"), "ncr", ALLOWED_IMAGE_EXT, verify_image=True)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(request.url)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        nid = db_execute(
            """INSERT INTO qc_ncr
               (owner_id, inspection_id, project_id, judul, kategori, prioritas, deskripsi,
                pic, tenggat, status, photo, created_at)
               VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)""",
            (tid, pid, judul or deskripsi[:80], kategori, prioritas, deskripsi, pic, tenggat, photo, now_str),
        )
        audit_log("create", "qc_ncr", nid, {"judul": judul or deskripsi[:50], "project_id": pid})
        flash("Catatan temuan berhasil dibuat.", "success")
        return redirect(url_for("qc.qc_ncr_detail", nid=nid))

    return render_template(
        "qc/ncr_new.html",
        title="Catat Temuan Baru",
        projects=projects,
        pre_pid=pre_pid,
        categories=NCR_CATEGORIES,
        priorities=NCR_PRIORITIES,
    )


@bp.route("/qc/ncr/<int:nid>")
@bp.route("/temuan/<int:nid>")
@auth_required
def qc_ncr_detail(nid):
    tid = current_user.tenant_id
    ncr = db_execute("SELECT * FROM qc_ncr WHERE id=? AND owner_id=?", (nid, tid), fetch="one")
    if not ncr:
        flash("Temuan tidak ditemukan.", "danger")
        return redirect(url_for("qc.qc_ncr_list"))
    project = get_project(ncr["project_id"], tid) if ncr["project_id"] else None
    insp = (
        db_execute("SELECT * FROM qc_inspections WHERE id=? AND owner_id=?", (ncr["inspection_id"], tid), fetch="one")
        if ncr["inspection_id"]
        else None
    )
    return render_template(
        "qc/ncr_detail.html",
        title="Detail Temuan",
        ncr=ncr,
        project=project,
        insp=insp,
        statuses=NCR_STATUS,
    )


@bp.route("/qc/ncr/<int:nid>/update", methods=["POST"])
@role_required("admin", "engineer", "qc")
@active_subscription_required
def qc_ncr_update(nid):
    tid = current_user.tenant_id
    ncr = db_execute("SELECT * FROM qc_ncr WHERE id=? AND owner_id=?", (nid, tid), fetch="one")
    if not ncr:
        flash("Temuan tidak ditemukan.", "danger")
        return redirect(url_for("qc.qc_ncr_list"))
    pic = request.form.get("pic", "").strip()
    status = request.form.get("status", "OPEN")
    if status not in NCR_STATUS:
        status = "OPEN"
    try:
        tenggat = parse_iso_date(request.form.get("tenggat"), "Tenggat")
        file = request.files.get("bukti")
        bukti = ncr["bukti_perbaikan"]
        if file and file.filename:
            bukti = save_private_upload(file, "ncr", ALLOWED_IMAGE_EXT, verify_image=True)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("qc.qc_ncr_detail", nid=nid))

    db_execute(
        """UPDATE qc_ncr SET pic=?, tenggat=?, status=?, bukti_perbaikan=?, updated_at=?
           WHERE id=? AND owner_id=?""",
        (pic, tenggat, status, bukti, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), nid, tid),
    )
    audit_log("update", "qc_ncr", nid, {"status": status})
    flash("Temuan diperbarui.", "success")
    return redirect(url_for("qc.qc_ncr_detail", nid=nid))


@bp.route("/qc/ncr/export-pdf")
@bp.route("/temuan/export-pdf")
@auth_required
def qc_ncr_export_pdf():
    tid = current_user.tenant_id
    pid = request.args.get("project_id", type=int)
    project_name = "Semua Proyek"
    query = """SELECT n.*, p.nama AS _project_nama
               FROM qc_ncr n LEFT JOIN projects p ON p.id=n.project_id
               WHERE n.owner_id=?"""
    params = [tid]
    if pid:
        proj = get_project(pid, tid)
        if proj:
            project_name = proj["nama"]
            query += " AND n.project_id=?"
            params.append(pid)
    query += " ORDER BY n.id DESC LIMIT 200"
    findings = db_execute(query, tuple(params), fetch="all") or []
    bio = export_findings_pdf_bytes(findings, project_name)
    if bio is None:
        flash("ReportLab belum terpasang.", "warning")
        return redirect(url_for("qc.qc_ncr_list"))
    return send_file(bio, as_attachment=True, download_name="daftar_temuan.pdf", mimetype="application/pdf")
