import io
import math
from datetime import date, datetime

from flask import Blueprint, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from sitex.constants import MATERIAL_TX_TYPES
from sitex.db import db_execute, db_transaction
from sitex.security import (
    active_subscription_required,
    auth_required,
    parse_float,
    parse_int,
    parse_iso_date,
    role_required,
)
from sitex.services.audit_service import audit_log, create_notification
from sitex.services.export_service import export_xlsx
from sitex.services.project_service import get_project, get_projects

try:
    import qrcode
    from qrcode.image.pil import PilImage
    QRCODE_AVAILABLE = True
except ImportError:
    QRCODE_AVAILABLE = False

bp = Blueprint("warehouse", __name__)


def _inv_counts(owner_id: int):
    mc = db_execute("SELECT COUNT(*) c FROM materials WHERE owner_id=?", (owner_id,), fetch="one")["c"]
    ec = db_execute("SELECT COUNT(*) c FROM equipment WHERE owner_id=?", (owner_id,), fetch="one")["c"]
    lsc = db_execute("SELECT COUNT(*) c FROM materials WHERE owner_id=? AND stock <= min_stock", (owner_id,), fetch="one")["c"]
    iuc = db_execute("SELECT COUNT(*) c FROM equipment WHERE owner_id=? AND status='Digunakan'", (owner_id,), fetch="one")["c"]
    val = db_execute("SELECT COALESCE(SUM(stock * harga_satuan), 0) v FROM materials WHERE owner_id=?", (owner_id,), fetch="one")["v"]
    return mc, ec, lsc, iuc, val


@bp.route("/warehouse")
@auth_required
def wh_hub():
    tid = current_user.tenant_id
    mc, ec, lsc, iuc, total_val = _inv_counts(tid)
    return render_template(
        "warehouse/hub.html",
        title="Gudang & Material",
        material_count=mc,
        equipment_count=ec,
        low_stock_count=lsc,
        in_use_count=iuc,
        total_value=total_val,
    )


@bp.route("/warehouse/kalkulator", methods=["GET", "POST"])
@auth_required
def wh_kalkulator():
    tid = current_user.tenant_id
    form = {
        "nama_material": request.form.get("nama_material", "Semen Portland 50 kg"),
        "avg_use": request.form.get("avg_use", "20"),
        "max_use": request.form.get("max_use", "30"),
        "lead_time": request.form.get("lead_time", "3"),
        "annual_demand": request.form.get("annual_demand", "5000"),
        "order_cost": request.form.get("order_cost", "250000"),
        "holding_cost": request.form.get("holding_cost", "5000"),
    }
    hasil = None
    if request.method == "POST":
        try:
            avg_use = parse_float(form["avg_use"], "Pemakaian rata-rata", min_val=0)
            max_use = max(avg_use, parse_float(form["max_use"], "Pemakaian maksimal", min_val=0))
            lead_time = parse_float(form["lead_time"], "Lead time", min_val=0)
            annual_demand = parse_float(form["annual_demand"], "Kebutuhan tahunan", min_val=1)
            order_cost = parse_float(form["order_cost"], "Biaya pesan", min_val=1)
            holding_cost = parse_float(form["holding_cost"], "Biaya simpan", min_val=1)

            safety_stock = (max_use - avg_use) * lead_time
            rop = (avg_use * lead_time) + safety_stock
            eoq = math.sqrt((2.0 * annual_demand * order_cost) / holding_cost)
            frekuensi = annual_demand / eoq if eoq > 0 else 0.0
            total_biaya = (frekuensi * order_cost) + ((eoq / 2.0) * holding_cost)
            hasil = {
                "nama_material": form["nama_material"].strip() or "Material Proyek",
                "safety_stock": safety_stock,
                "rop": rop,
                "eoq": eoq,
                "frekuensi": frekuensi,
                "total_biaya_persediaan": total_biaya,
            }
        except ValueError as exc:
            flash(str(exc), "danger")

    total_nilai = db_execute("SELECT COALESCE(SUM(stock * harga_satuan), 0) v FROM materials WHERE owner_id=?", (tid,), fetch="one")["v"]
    total_item = db_execute("SELECT COUNT(*) c FROM materials WHERE owner_id=?", (tid,), fetch="one")["c"]
    low_count = db_execute("SELECT COUNT(*) c FROM materials WHERE owner_id=? AND stock <= min_stock", (tid,), fetch="one")["c"]
    total_alat = db_execute("SELECT COALESCE(SUM(quantity), 0) c FROM equipment WHERE owner_id=?", (tid,), fetch="one")["c"]
    top_materials = db_execute(
        "SELECT *, (stock * harga_satuan) AS total_val FROM materials WHERE owner_id=? ORDER BY total_val DESC, id DESC LIMIT 10",
        (tid,),
        fetch="all",
    ) or []
    return render_template(
        "warehouse/kalkulator.html",
        title="Kalkulator Inventaris",
        form=form,
        hasil=hasil,
        valuasi={"total_nilai": total_nilai, "total_item": total_item, "low_count": low_count, "total_alat": total_alat},
        top_materials=top_materials,
    )


@bp.route("/warehouse/low-stock")
@auth_required
def wh_low_stock():
    tid = current_user.tenant_id
    mats = db_execute(
        "SELECT * FROM materials WHERE owner_id=? AND stock <= min_stock ORDER BY stock ASC",
        (tid,),
        fetch="all",
    ) or []
    return render_template("warehouse/low_stock.html", title="Stok Menipis", materials=mats)


@bp.route("/warehouse/materials")
@auth_required
def wh_materials():
    tid = current_user.tenant_id
    q = request.args.get("q", "").strip()
    if q:
        rows = db_execute(
            """SELECT * FROM materials
               WHERE owner_id=? AND (name LIKE ? OR code LIKE ? OR category LIKE ? OR location LIKE ?)
               ORDER BY name""",
            (tid,) + (f"%{q}%",) * 4,
            fetch="all",
        ) or []
    else:
        rows = db_execute("SELECT * FROM materials WHERE owner_id=? ORDER BY name", (tid,), fetch="all") or []
    return render_template("warehouse/materials.html", title="Database Material", materials=rows, q=q)


@bp.route("/warehouse/materials/export")
@auth_required
def wh_materials_export():
    tid = current_user.tenant_id
    rows = db_execute("SELECT * FROM materials WHERE owner_id=? ORDER BY name", (tid,), fetch="all") or []
    bio = export_xlsx(
        rows,
        [
            ("code", "Kode"), ("name", "Nama"), ("category", "Kategori"), ("unit", "Satuan"),
            ("stock", "Stok"), ("min_stock", "Min Stok"), ("harga_satuan", "Harga Satuan"),
            ("location", "Lokasi"), ("notes", "Catatan"),
        ],
        sheet_name="Materials",
        currency_keys={"harga_satuan"},
    )
    if bio is None:
        flash("openpyxl belum terpasang.", "danger")
        return redirect(url_for("warehouse.wh_materials"))
    return send_file(
        bio, as_attachment=True, download_name="materials.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route("/warehouse/materials/<int:mid>/qr")
@auth_required
def wh_material_qr(mid):
    tid = current_user.tenant_id
    mat = db_execute("SELECT * FROM materials WHERE id=? AND owner_id=?", (mid, tid), fetch="one")
    if not mat:
        flash("Material tidak ditemukan.", "danger")
        return redirect(url_for("warehouse.wh_materials"))
    if not QRCODE_AVAILABLE:
        flash("Library qrcode belum terpasang.", "warning")
        return redirect(url_for("warehouse.wh_material_detail", mid=mid))
    content = f"SiteX|MAT|{mat['id']}|{mat['code'] or ''}|{mat['name']}|{mat['unit']}|{mat['location'] or ''}"
    img = qrcode.make(content, image_factory=PilImage)
    bio = io.BytesIO()
    img.save(bio, "PNG")
    bio.seek(0)
    return send_file(bio, mimetype="image/png", download_name=f"qr_{mat['code'] or mid}.png")


@bp.route("/warehouse/scan")
@auth_required
def wh_scan():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    can_mutate = current_user.role in ("admin", "engineer", "gudang") and current_user.has_active_subscription
    return render_template(
        "warehouse/scan.html",
        title="Scan QR Material Gudang",
        projects=projects,
        can_mutate=can_mutate,
    )


def _lookup_material_by_qr(tid: int, raw_code: str) -> dict | None:
    text = (raw_code or "").strip()
    if not text:
        return None

    if text.startswith("SiteX|MAT|"):
        parts = text.split("|")
        # New format: SiteX|MAT|<id>|<code>|<name>|<unit>|<location>
        if len(parts) >= 5 and parts[2].isdigit():
            mat = db_execute("SELECT * FROM materials WHERE id=? AND owner_id=?", (int(parts[2]), tid), fetch="one")
            if mat:
                return mat
            code_part = parts[3].strip()
            name_part = parts[4].strip()
        else:
            # Legacy format: SiteX|MAT|<code>|<name>|<unit>|<location>
            code_part = parts[2].strip() if len(parts) > 2 else ""
            name_part = parts[3].strip() if len(parts) > 3 else ""

        if code_part:
            mat = db_execute(
                "SELECT * FROM materials WHERE LOWER(code)=LOWER(?) AND owner_id=?",
                (code_part, tid),
                fetch="one",
            )
            if mat:
                return mat
        if name_part:
            mat = db_execute(
                "SELECT * FROM materials WHERE LOWER(name)=LOWER(?) AND owner_id=?",
                (name_part, tid),
                fetch="one",
            )
            if mat:
                return mat
        return None

    if text.isdigit():
        mat = db_execute("SELECT * FROM materials WHERE id=? AND owner_id=?", (int(text), tid), fetch="one")
        if mat:
            return mat

    mat = db_execute("SELECT * FROM materials WHERE LOWER(code)=LOWER(?) AND owner_id=?", (text, tid), fetch="one")
    if mat:
        return mat

    mat = db_execute("SELECT * FROM materials WHERE LOWER(name)=LOWER(?) AND owner_id=?", (text, tid), fetch="one")
    if mat:
        return mat

    return db_execute(
        "SELECT * FROM materials WHERE (code LIKE ? OR name LIKE ?) AND owner_id=? ORDER BY id ASC LIMIT 1",
        (f"%{text}%", f"%{text}%", tid),
        fetch="one",
    )


@bp.route("/warehouse/api/qr-lookup", methods=["POST"])
@auth_required
def wh_api_qr_lookup():
    tid = current_user.tenant_id
    payload = request.get_json(silent=True) or {}
    code = (payload.get("code") if isinstance(payload, dict) else None) or request.form.get("code") or ""
    code = str(code).strip()
    if not code:
        return jsonify({"success": False, "message": "Kode QR atau nama material wajib diisi."}), 400

    mat = _lookup_material_by_qr(tid, code)
    if not mat:
        return jsonify({"success": False, "message": "Material tidak ditemukan di gudang akun Anda."}), 404

    return jsonify({
        "success": True,
        "material": {
            "id": mat["id"],
            "code": mat.get("code") or "-",
            "name": mat["name"],
            "category": mat.get("category") or "Umum",
            "unit": mat["unit"],
            "stock": float(mat.get("stock") or 0),
            "min_stock": float(mat.get("min_stock") or 0),
            "location": mat.get("location") or "-",
            "harga_satuan": float(mat.get("harga_satuan") or 0),
            "is_low_stock": float(mat.get("stock") or 0) <= float(mat.get("min_stock") or 0),
            "detail_url": url_for("warehouse.wh_material_detail", mid=mat["id"]),
            "tx_url": url_for("warehouse.wh_material_transaction", mid=mat["id"]),
        },
    })


@bp.route("/warehouse/materials/add", methods=["GET", "POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_material_add():
    tid = current_user.tenant_id
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        unit = request.form.get("unit", "").strip()
        if not name or not unit:
            flash("Nama material dan satuan wajib diisi.", "danger")
            return redirect(url_for("warehouse.wh_material_add"))
        try:
            stock = parse_float(request.form.get("stock", 0), "Stok awal", min_val=0, default=0.0)
            min_stock = parse_float(request.form.get("min_stock", 0), "Minimum stok", min_val=0, default=0.0)
            harga = parse_float(request.form.get("harga_satuan", 0), "Harga satuan", min_val=0, default=0.0)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("warehouse.wh_material_add"))

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with db_transaction() as conn:
            cur = conn.execute(
                """INSERT INTO materials
                   (owner_id, code, name, category, unit, stock, min_stock, location, notes, harga_satuan, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    tid,
                    request.form.get("code", "").strip() or None,
                    name,
                    request.form.get("category", "Umum"),
                    unit,
                    stock,
                    min_stock,
                    request.form.get("location", "").strip() or None,
                    request.form.get("notes", "").strip() or None,
                    harga,
                    now_str,
                ),
            )
            mid = cur.lastrowid
            if stock > 0:
                conn.execute(
                    """INSERT INTO material_transactions (owner_id, material_id, project_id, type, qty, note, created_at)
                       VALUES (?, ?, NULL, 'masuk', ?, 'Stok awal', ?)""",
                    (tid, mid, stock, now_str),
                )
        audit_log("create", "materials", mid, {"name": name})
        flash("Material ditambahkan.", "success")
        return redirect(url_for("warehouse.wh_materials"))

    return render_template("warehouse/material_form.html", title="Tambah Material", material=None)


@bp.route("/warehouse/materials/<int:mid>/edit", methods=["GET", "POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_material_edit(mid):
    tid = current_user.tenant_id
    mat = db_execute("SELECT * FROM materials WHERE id=? AND owner_id=?", (mid, tid), fetch="one")
    if not mat:
        flash("Material tidak ditemukan.", "danger")
        return redirect(url_for("warehouse.wh_materials"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        unit = request.form.get("unit", "").strip()
        if not name or not unit:
            flash("Nama material dan satuan wajib diisi.", "danger")
            return redirect(url_for("warehouse.wh_material_edit", mid=mid))
        try:
            min_stock = parse_float(request.form.get("min_stock", 0), "Minimum stok", min_val=0, default=0.0)
            harga = parse_float(request.form.get("harga_satuan", 0), "Harga satuan", min_val=0, default=0.0)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("warehouse.wh_material_edit", mid=mid))

        db_execute(
            """UPDATE materials SET code=?, name=?, category=?, unit=?, min_stock=?,
               location=?, notes=?, harga_satuan=? WHERE id=? AND owner_id=?""",
            (
                request.form.get("code", "").strip() or None,
                name,
                request.form.get("category", "Umum"),
                unit,
                min_stock,
                request.form.get("location", "").strip() or None,
                request.form.get("notes", "").strip() or None,
                harga,
                mid,
                tid,
            ),
        )
        audit_log("update", "materials", mid)
        flash("Material diperbarui.", "success")
        return redirect(url_for("warehouse.wh_materials"))
    return render_template("warehouse/material_form.html", title="Edit Material", material=mat)


@bp.route("/warehouse/materials/<int:mid>/detail")
@auth_required
def wh_material_detail(mid):
    tid = current_user.tenant_id
    mat = db_execute("SELECT * FROM materials WHERE id=? AND owner_id=?", (mid, tid), fetch="one")
    if not mat:
        flash("Material tidak ditemukan.", "danger")
        return redirect(url_for("warehouse.wh_materials"))
    txs = db_execute(
        """SELECT mt.*, p.nama AS _project_nama
           FROM material_transactions mt
           LEFT JOIN projects p ON p.id = mt.project_id
           WHERE mt.material_id=? AND mt.owner_id=?
           ORDER BY mt.id DESC LIMIT 100""",
        (mid, tid),
        fetch="all",
    ) or []
    projects = get_projects(tid)
    return render_template("warehouse/material_detail.html", title=mat["name"], material=mat, transactions=txs, projects=projects)


@bp.route("/warehouse/materials/<int:mid>/transaction", methods=["POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_material_transaction(mid):
    tid = current_user.tenant_id
    mat = db_execute("SELECT * FROM materials WHERE id=? AND owner_id=?", (mid, tid), fetch="one")
    if not mat:
        flash("Material tidak ditemukan.", "danger")
        return redirect(url_for("warehouse.wh_materials"))

    ttype = request.form.get("type", "").strip()
    if ttype not in MATERIAL_TX_TYPES:
        flash("Jenis transaksi tidak valid.", "danger")
        return redirect(url_for("warehouse.wh_material_detail", mid=mid))

    try:
        qty = parse_float(request.form.get("qty", 0), "Jumlah", min_val=0.0001)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("warehouse.wh_material_detail", mid=mid))

    pid = request.form.get("project_id", type=int)
    if pid and not get_project(pid, tid):
        flash("Proyek tujuan tidak valid.", "danger")
        return redirect(url_for("warehouse.wh_material_detail", mid=mid))

    note = request.form.get("note", "").strip()
    no_dokumen = request.form.get("no_dokumen", "").strip()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with db_transaction() as conn:
        if ttype in ("masuk", "retur"):
            conn.execute("UPDATE materials SET stock = stock + ? WHERE id=? AND owner_id=?", (qty, mid, tid))
        else:
            cur = conn.execute(
                "UPDATE materials SET stock = stock - ? WHERE id=? AND owner_id=? AND stock >= ?",
                (qty, mid, tid, qty),
            )
            if cur.rowcount == 0:
                flash("Stok tidak mencukupi.", "danger")
                return redirect(url_for("warehouse.wh_material_detail", mid=mid))

        conn.execute(
            """INSERT INTO material_transactions
               (owner_id, material_id, project_id, type, qty, note, no_dokumen, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (tid, mid, pid, ttype, qty, note, no_dokumen, now_str),
        )
        updated = conn.execute("SELECT stock, min_stock, name, unit FROM materials WHERE id=?", (mid,)).fetchone()

    audit_log("transaction", "materials", mid, {"type": ttype, "qty": qty})
    if updated and updated["stock"] <= updated["min_stock"]:
        create_notification(
            tid, "gudang", "Stok Menipis",
            f"{updated['name']} tersisa {updated['stock']} {updated['unit']}",
            url_for("warehouse.wh_material_detail", mid=mid),
        )
    flash("Transaksi stok disimpan.", "success")
    return redirect(url_for("warehouse.wh_material_detail", mid=mid))


@bp.route("/warehouse/materials/<int:mid>/delete", methods=["POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_material_delete(mid):
    tid = current_user.tenant_id
    db_execute("DELETE FROM materials WHERE id=? AND owner_id=?", (mid, tid))
    audit_log("delete", "materials", mid)
    flash("Material dihapus.", "success")
    return redirect(url_for("warehouse.wh_materials"))


# ============================================================
#  MATERIAL REQUEST
# ============================================================
@bp.route("/warehouse/mr")
@auth_required
def wh_mr_list():
    tid = current_user.tenant_id
    mrs = db_execute(
        """SELECT mr.*, p.nama AS _project_nama, m.name AS _material_nama
           FROM material_requests mr
           LEFT JOIN projects p ON p.id=mr.project_id
           LEFT JOIN materials m ON m.id=mr.material_id
           WHERE mr.owner_id=?
           ORDER BY mr.id DESC LIMIT 100""",
        (tid,),
        fetch="all",
    ) or []
    return render_template("warehouse/mr_list.html", title="Material Request", mrs=mrs)


@bp.route("/warehouse/mr/new", methods=["GET", "POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_mr_new():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    materials = db_execute("SELECT * FROM materials WHERE owner_id=? ORDER BY name", (tid,), fetch="all") or []

    if request.method == "POST":
        pid = request.form.get("project_id", type=int)
        mat_id = request.form.get("material_id", type=int)
        pemohon = request.form.get("pemohon", "").strip()
        if not pid or not mat_id or not pemohon:
            flash("Proyek, material, dan pemohon wajib diisi.", "danger")
            return redirect(url_for("warehouse.wh_mr_new"))
        if not get_project(pid, tid) or not db_execute("SELECT id FROM materials WHERE id=? AND owner_id=?", (mat_id, tid), fetch="one"):
            flash("Proyek atau material tidak ditemukan.", "danger")
            return redirect(url_for("warehouse.wh_mr_new"))
        try:
            qty = parse_float(request.form.get("qty", 0), "Qty", min_val=0.0001)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("warehouse.wh_mr_new"))

        mrid = db_execute(
            """INSERT INTO material_requests
               (owner_id, project_id, pemohon, material_id, qty, satuan, keterangan, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'DIAJUKAN', ?)""",
            (tid, pid, pemohon, mat_id, qty, request.form.get("satuan", ""), request.form.get("keterangan", ""), datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        audit_log("create", "material_requests", mrid)
        create_notification(tid, "gudang", "MR Baru", f"{pemohon} mengajukan material", url_for("warehouse.wh_mr_list"))
        flash("Material Request diajukan.", "success")
        return redirect(url_for("warehouse.wh_mr_list"))

    return render_template("warehouse/mr_form.html", title="Material Request Baru", projects=projects, materials=materials)


@bp.route("/warehouse/mr/<int:mrid>/<action>", methods=["POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_mr_action(mrid, action):
    tid = current_user.tenant_id
    if action not in ("setujui", "tolak", "keluarkan"):
        flash("Aksi tidak valid.", "danger")
        return redirect(url_for("warehouse.wh_mr_list"))

    mr = db_execute("SELECT * FROM material_requests WHERE id=? AND owner_id=?", (mrid, tid), fetch="one")
    if not mr:
        flash("MR tidak ditemukan.", "danger")
        return redirect(url_for("warehouse.wh_mr_list"))

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if action in ("setujui", "tolak"):
        new_status = "DISETUJUI" if action == "setujui" else "DITOLAK"
        with db_transaction() as conn:
            cur = conn.execute(
                "UPDATE material_requests SET status=?, updated_at=? WHERE id=? AND owner_id=? AND status='DIAJUKAN'",
                (new_status, now_str, mrid, tid),
            )
            if cur.rowcount == 0:
                flash("MR hanya bisa diproses saat berstatus DIAJUKAN.", "warning")
                return redirect(url_for("warehouse.wh_mr_list"))
        audit_log("update", "material_requests", mrid, {"status": new_status})
        flash(f"MR {new_status.lower()}.", "success")
    elif action == "keluarkan":
        with db_transaction() as conn:
            if mr["status"] != "DISETUJUI":
                flash("MR harus berstatus DISETUJUI sebelum dikeluarkan.", "warning")
                return redirect(url_for("warehouse.wh_mr_list"))
            mat = conn.execute("SELECT * FROM materials WHERE id=? AND owner_id=?", (mr["material_id"], tid)).fetchone()
            if not mat:
                flash("Material tidak ditemukan.", "danger")
                return redirect(url_for("warehouse.wh_mr_list"))
            cur = conn.execute(
                "UPDATE materials SET stock = stock - ? WHERE id=? AND owner_id=? AND stock >= ?",
                (mr["qty"], mat["id"], tid, mr["qty"]),
            )
            if cur.rowcount == 0:
                flash("Stok tidak mencukupi.", "danger")
                return redirect(url_for("warehouse.wh_mr_list"))
            mr_cur = conn.execute(
                "UPDATE material_requests SET status='DIKELUARKAN', updated_at=? WHERE id=? AND owner_id=? AND status='DISETUJUI'",
                (now_str, mrid, tid),
            )
            if mr_cur.rowcount == 0:
                raise RuntimeError("Concurrent MR issue conflict")
            conn.execute(
                """INSERT INTO material_transactions (owner_id, material_id, project_id, type, qty, note, created_at)
                   VALUES (?, ?, ?, 'keluar', ?, ?, ?)""",
                (tid, mat["id"], mr["project_id"], mr["qty"], f"MR #{mrid} - {mr['pemohon']}", now_str),
            )
            new_stock = mat["stock"] - mr["qty"]
        audit_log("issue", "material_requests", mrid, {"qty": mr["qty"]})
        if new_stock <= mat["min_stock"]:
            create_notification(
                tid, "gudang", "Stok Menipis",
                f"{mat['name']} tersisa {new_stock} {mat['unit']}",
                url_for("warehouse.wh_material_detail", mid=mat["id"]),
            )
        flash("Material dikeluarkan.", "success")
    return redirect(url_for("warehouse.wh_mr_list"))


# ============================================================
#  EQUIPMENT & LOANS
# ============================================================
@bp.route("/warehouse/equipment")
@auth_required
def wh_equipment():
    tid = current_user.tenant_id
    q = request.args.get("q", "").strip()
    if q:
        rows = db_execute(
            """SELECT * FROM equipment
               WHERE owner_id=? AND (name LIKE ? OR code LIKE ? OR location LIKE ? OR status LIKE ?)
               ORDER BY name""",
            (tid,) + (f"%{q}%",) * 4,
            fetch="all",
        ) or []
    else:
        rows = db_execute("SELECT * FROM equipment WHERE owner_id=? ORDER BY name", (tid,), fetch="all") or []
    return render_template("warehouse/equipment.html", title="Alat & Workshop", equipment=rows, q=q)


@bp.route("/warehouse/equipment/add", methods=["GET", "POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_equipment_add():
    tid = current_user.tenant_id
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Nama alat wajib diisi.", "danger")
            return redirect(url_for("warehouse.wh_equipment_add"))
        try:
            qty = parse_int(request.form.get("quantity", 1), "Jumlah", min_val=1, default=1)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("warehouse.wh_equipment_add"))
        eid = db_execute(
            """INSERT INTO equipment (owner_id, name, code, quantity, condition, status, location, notes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                tid, name, request.form.get("code", "").strip() or None, qty,
                request.form.get("condition", "Baik"), request.form.get("status", "Tersedia"),
                request.form.get("location", "").strip() or None, request.form.get("notes", "").strip() or None,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        audit_log("create", "equipment", eid)
        flash("Alat ditambahkan.", "success")
        return redirect(url_for("warehouse.wh_equipment"))
    return render_template("warehouse/equipment_form.html", title="Tambah Alat", item=None)


@bp.route("/warehouse/equipment/<int:eid>/edit", methods=["GET", "POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_equipment_edit(eid):
    tid = current_user.tenant_id
    item = db_execute("SELECT * FROM equipment WHERE id=? AND owner_id=?", (eid, tid), fetch="one")
    if not item:
        flash("Alat tidak ditemukan.", "danger")
        return redirect(url_for("warehouse.wh_equipment"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Nama alat wajib diisi.", "danger")
            return redirect(url_for("warehouse.wh_equipment_edit", eid=eid))
        try:
            qty = parse_int(request.form.get("quantity", 1), "Jumlah", min_val=1, default=1)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("warehouse.wh_equipment_edit", eid=eid))
        db_execute(
            """UPDATE equipment SET name=?, code=?, quantity=?, condition=?, status=?, location=?, notes=?
               WHERE id=? AND owner_id=?""",
            (
                name, request.form.get("code", "").strip() or None, qty,
                request.form.get("condition", "Baik"), request.form.get("status", "Tersedia"),
                request.form.get("location", "").strip() or None, request.form.get("notes", "").strip() or None,
                eid, tid,
            ),
        )
        audit_log("update", "equipment", eid)
        flash("Alat diperbarui.", "success")
        return redirect(url_for("warehouse.wh_equipment"))
    return render_template("warehouse/equipment_form.html", title="Edit Alat", item=item)


@bp.route("/warehouse/equipment/<int:eid>/delete", methods=["POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_equipment_delete(eid):
    tid = current_user.tenant_id
    db_execute("DELETE FROM equipment WHERE id=? AND owner_id=?", (eid, tid))
    audit_log("delete", "equipment", eid)
    flash("Alat dihapus.", "success")
    return redirect(url_for("warehouse.wh_equipment"))


@bp.route("/warehouse/equipment/<int:eid>/loan/new", methods=["GET", "POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_equipment_loan_new(eid):
    tid = current_user.tenant_id
    item = db_execute("SELECT * FROM equipment WHERE id=? AND owner_id=?", (eid, tid), fetch="one")
    if not item:
        flash("Alat tidak ditemukan.", "danger")
        return redirect(url_for("warehouse.wh_equipment"))
    projects = get_projects(tid)

    if request.method == "POST":
        peminjam = request.form.get("peminjam", "").strip()
        if not peminjam:
            flash("Nama peminjam wajib diisi.", "danger")
            return redirect(url_for("warehouse.wh_equipment_loan_new", eid=eid))
        try:
            tgl_pinjam = parse_iso_date(request.form.get("tanggal_pinjam"), "Tanggal pinjam", required=True)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("warehouse.wh_equipment_loan_new", eid=eid))
        pid = request.form.get("project_id", type=int)
        if pid and not get_project(pid, tid):
            flash("Proyek tidak ditemukan.", "danger")
            return redirect(url_for("warehouse.wh_equipment_loan_new", eid=eid))

        with db_transaction() as conn:
            active_loans = conn.execute(
                "SELECT COUNT(*) c FROM equipment_loans WHERE equipment_id=? AND owner_id=? AND status='DIPINJAM'",
                (eid, tid),
            ).fetchone()["c"]
            if active_loans >= int(item["quantity"] or 1):
                flash("Seluruh unit alat ini sedang dipinjam.", "warning")
                return redirect(url_for("warehouse.wh_equipment"))
            cur = conn.execute(
                """INSERT INTO equipment_loans (owner_id, equipment_id, project_id, peminjam, tanggal_pinjam, status, created_at)
                   VALUES (?, ?, ?, ?, ?, 'DIPINJAM', ?)""",
                (tid, eid, pid, peminjam, tgl_pinjam, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            )
            lid = cur.lastrowid
            if active_loans + 1 >= int(item["quantity"] or 1):
                conn.execute("UPDATE equipment SET status='Digunakan' WHERE id=? AND owner_id=?", (eid, tid))
        audit_log("create", "equipment_loans", lid)
        flash("Peminjaman alat dicatat.", "success")
        return redirect(url_for("warehouse.wh_equipment_loans"))

    return render_template(
        "warehouse/equipment_loan_form.html",
        title="Pinjam Alat",
        item=item,
        projects=projects,
        today=date.today().isoformat(),
    )


@bp.route("/warehouse/equipment/loans")
@auth_required
def wh_equipment_loans():
    tid = current_user.tenant_id
    rows = db_execute(
        """SELECT l.*, e.name AS _equipment_nama, p.nama AS _project_nama
           FROM equipment_loans l
           LEFT JOIN equipment e ON e.id=l.equipment_id
           LEFT JOIN projects p ON p.id=l.project_id
           WHERE l.owner_id=?
           ORDER BY l.id DESC LIMIT 100""",
        (tid,),
        fetch="all",
    ) or []
    return render_template("warehouse/equipment_loans.html", title="Riwayat Peminjaman Alat", loans=rows, today=date.today().isoformat())


@bp.route("/warehouse/equipment/loans/<int:lid>/return", methods=["POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def wh_equipment_loan_return(lid):
    tid = current_user.tenant_id
    loan = db_execute("SELECT * FROM equipment_loans WHERE id=? AND owner_id=?", (lid, tid), fetch="one")
    if not loan:
        flash("Data peminjaman tidak ditemukan.", "danger")
        return redirect(url_for("warehouse.wh_equipment_loans"))
    try:
        tanggal = parse_iso_date(request.form.get("tanggal_kembali"), "Tanggal kembali", required=True)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("warehouse.wh_equipment_loans"))
    kondisi = request.form.get("kondisi", "Baik")
    if kondisi not in ("Baik", "Perlu Perbaikan", "Rusak"):
        kondisi = "Baik"

    with db_transaction() as conn:
        cur = conn.execute(
            """UPDATE equipment_loans SET tanggal_kembali=?, kondisi_kembali=?, status='DIKEMBALIKAN'
               WHERE id=? AND owner_id=? AND status='DIPINJAM'""",
            (tanggal, kondisi, lid, tid),
        )
        if cur.rowcount == 0:
            flash("Alat sudah dikembalikan sebelumnya.", "info")
            return redirect(url_for("warehouse.wh_equipment_loans"))
        conn.execute("UPDATE equipment SET status='Tersedia', condition=? WHERE id=? AND owner_id=?", (kondisi, loan["equipment_id"], tid))

    audit_log("update", "equipment_loans", lid, {"status": "DIKEMBALIKAN"})
    flash("Alat dikembalikan.", "success")
    return redirect(url_for("warehouse.wh_equipment_loans"))
