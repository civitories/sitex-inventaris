import math
from datetime import date, datetime
from uuid import uuid4

from flask import Blueprint, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from sitex.constants import (
    ALLOWED_IMAGE_EXT,
    ATTENDANCE_STATUSES,
    BMKG_POPULAR_LOCATIONS,
    BMKG_PROVINCES,
    WORKER_KEAKTIFAN,
    WORKER_STATUS_KERJA,
)
from sitex.db import db_execute
from sitex.security import (
    active_subscription_required,
    auth_required,
    parse_int,
    role_required,
    save_private_upload,
)
from sitex.services.audit_service import audit_log
from sitex.services.export_service import export_xlsx
from sitex.services.project_service import get_project, get_projects
from sitex.services.weather_service import (
    ambil_daftar_wilayah,
    ambil_peringatan_dini_bmkg,
    ambil_prakiraan_bmkg,
    cari_wilayah_bmkg,
    is_valid_wilayah_code,
)

bp = Blueprint("field", __name__)


def _get_attendance_stats(owner_id: int):
    total = db_execute("SELECT COUNT(*) c FROM attendance WHERE owner_id=?", (owner_id,), fetch="one")["c"]
    today = db_execute(
        "SELECT COUNT(*) c FROM attendance WHERE owner_id=? AND date=?",
        (owner_id, date.today().isoformat()),
        fetch="one",
    )["c"]
    workers = db_execute(
        "SELECT COUNT(DISTINCT LOWER(name)) c FROM attendance WHERE owner_id=?", (owner_id,), fetch="one"
    )["c"]
    last = db_execute("SELECT * FROM attendance WHERE owner_id=? ORDER BY id DESC LIMIT 1", (owner_id,), fetch="one")
    return {"total": total, "today": today, "workers": workers, "last": last}


@bp.route("/absensi")
@auth_required
def absensi_dashboard():
    stats = _get_attendance_stats(current_user.tenant_id)
    return render_template("field/absensi_dash.html", title="Absensi Lapangan", stats=stats)


@bp.route("/absensi/form")
@auth_required
def absensi_form():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    workers = db_execute(
        "SELECT * FROM workers WHERE owner_id=? AND keaktifan='Aktif' ORDER BY nama",
        (tid,),
        fetch="all",
    ) or []
    return render_template("field/absensi_form.html", title="Form Absensi", projects=projects, workers=workers)


@bp.route("/absensi/admin")
@auth_required
def absensi_admin():
    return render_template("field/absensi_admin.html", title="Riwayat Absensi")


@bp.route("/absensi/export")
@auth_required
def absensi_export():
    tid = current_user.tenant_id
    rows = db_execute(
        """SELECT a.*, p.nama AS _project_nama
           FROM attendance a LEFT JOIN projects p ON p.id=a.project_id
           WHERE a.owner_id=?
           ORDER BY a.id DESC LIMIT 2000""",
        (tid,),
        fetch="all",
    ) or []
    bio = export_xlsx(
        rows,
        [
            ("date", "Tanggal"), ("time", "Jam"), ("name", "Nama"), ("status", "Status"),
            ("_project_nama", "Proyek"), ("location", "Lokasi"), ("jarak_m", "Jarak (m)"),
        ],
        sheet_name="Absensi",
    )
    if bio is None:
        flash("openpyxl belum terpasang.", "danger")
        return redirect(url_for("field.absensi_admin"))
    return send_file(
        bio, as_attachment=True, download_name="absensi.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route("/absensi/rekap")
@auth_required
def absensi_rekap():
    tid = current_user.tenant_id
    bulan = request.args.get("bulan", date.today().strftime("%Y-%m"))
    project_id = request.args.get("project_id", type=int)
    query = """SELECT name,
        SUM(CASE WHEN status='HADIR' THEN 1 ELSE 0 END) hadir,
        SUM(CASE WHEN status='IZIN' THEN 1 ELSE 0 END) izin,
        SUM(CASE WHEN status='SAKIT' THEN 1 ELSE 0 END) sakit,
        SUM(CASE WHEN status='PULANG' THEN 1 ELSE 0 END) pulang,
        COUNT(*) total
        FROM attendance
        WHERE owner_id=? AND strftime('%Y-%m', date) = ?"""
    params = [tid, bulan]
    if project_id:
        query += " AND project_id=?"
        params.append(project_id)
    query += " GROUP BY LOWER(name) ORDER BY name"
    rows = db_execute(query, tuple(params), fetch="all") or []
    projects = get_projects(tid)
    return render_template(
        "field/absensi_rekap.html",
        title="Rekap Absensi Bulanan",
        rekap=rows,
        bulan=bulan,
        project_id=project_id,
        projects=projects,
    )


@bp.route("/absensi/api/list")
@auth_required
def absensi_api_list():
    tid = current_user.tenant_id
    rows = db_execute("SELECT * FROM attendance WHERE owner_id=? ORDER BY id DESC LIMIT 200", (tid,), fetch="all") or []
    return jsonify({"success": True, "data": rows})


@bp.route("/absensi/api/create", methods=["POST"])
@role_required("admin", "engineer", "qc", "gudang")
@active_subscription_required
def absensi_api_create():
    tid = current_user.tenant_id
    name = request.form.get("name", "").strip()
    if not name:
        return jsonify({"success": False, "message": "Nama pekerja wajib diisi."}), 400
    status = request.form.get("status", "HADIR").strip()
    if status not in ATTENDANCE_STATUSES:
        return jsonify({"success": False, "message": "Status absensi tidak valid."}), 400

    lat_raw = request.form.get("latitude")
    lon_raw = request.form.get("longitude")
    lat = lon = None
    try:
        if lat_raw:
            lat = float(lat_raw)
            if not math.isfinite(lat) or not (-90 <= lat <= 90):
                raise ValueError
        if lon_raw:
            lon = float(lon_raw)
            if not math.isfinite(lon) or not (-180 <= lon <= 180):
                raise ValueError
    except ValueError:
        return jsonify({"success": False, "message": "Koordinat GPS tidak valid."}), 400

    pid = request.form.get("project_id", type=int)
    if pid and not get_project(pid, tid):
        return jsonify({"success": False, "message": "Proyek tidak valid."}), 400

    worker_id = request.form.get("worker_id") or None
    if status in ("HADIR", "PULANG"):
        dup = db_execute(
            "SELECT id FROM attendance WHERE owner_id=? AND LOWER(name)=LOWER(?) AND date=? AND status=?",
            (tid, name, date.today().isoformat(), status),
            fetch="one",
        )
        if dup:
            return jsonify({"success": False, "message": f"Sudah ada absensi {status} untuk nama ini hari ini."}), 400

    photo = request.files.get("photo")
    if not photo or not photo.filename:
        return jsonify({"success": False, "message": "Foto absensi wajib."}), 400
    try:
        fname = save_private_upload(photo, "attendance", ALLOWED_IMAGE_EXT, verify_image=True)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400

    now = datetime.now()
    aid = db_execute(
        """INSERT INTO attendance
           (owner_id, project_id, worker_id, name, status, date, time, latitude, longitude,
            location, photo, jarak_m, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            tid, pid, worker_id, name, status,
            now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"),
            lat, lon, request.form.get("location", "")[:150], fname, None,
            now.strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    audit_log("create", "attendance", aid, {"name": name, "status": status})
    return jsonify({"success": True})


# ============================================================
#  TENAGA KERJA
# ============================================================
@bp.route("/tenaga-kerja")
@role_required("admin", "engineer", "qc", "gudang")
def tenaga_kerja():
    tid = current_user.tenant_id
    workers = db_execute("SELECT * FROM workers WHERE owner_id=? ORDER BY created_at DESC", (tid,), fetch="all") or []
    return render_template("field/tenaga_kerja.html", title="Tenaga Kerja", workers=workers)


@bp.route("/tenaga-kerja/export")
@role_required("admin", "engineer", "qc", "gudang")
def tenaga_kerja_export():
    tid = current_user.tenant_id
    rows = db_execute("SELECT * FROM workers WHERE owner_id=? ORDER BY nama", (tid,), fetch="all") or []
    bio = export_xlsx(
        rows,
        [
            ("id_pekerja", "ID"), ("nama", "Nama"), ("umur", "Umur"), ("jabatan", "Jabatan"),
            ("kontak", "Kontak"), ("status_kerja", "Status Kerja"), ("keaktifan", "Keaktifan"),
            ("keterangan", "Keterangan"),
        ],
        sheet_name="Workers",
    )
    if bio is None:
        flash("openpyxl belum terpasang.", "danger")
        return redirect(url_for("field.tenaga_kerja"))
    return send_file(
        bio, as_attachment=True, download_name="tenaga_kerja.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route("/tenaga-kerja/form", methods=["GET", "POST"])
@bp.route("/tenaga-kerja/form/<wid>", methods=["GET", "POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def tenaga_kerja_form(wid=None):
    tid = current_user.tenant_id
    old = db_execute("SELECT * FROM workers WHERE id=? AND owner_id=?", (wid, tid), fetch="one") if wid else None
    if wid and not old:
        flash("Data pekerja tidak ditemukan.", "danger")
        return redirect(url_for("field.tenaga_kerja"))

    if request.method == "POST":
        nama = request.form.get("nama", "").strip()
        id_pekerja = request.form.get("id_pekerja", "").strip()
        jabatan = request.form.get("jabatan", "").strip()
        if not nama or not id_pekerja or not jabatan:
            flash("Nama, ID Pekerja, dan Jabatan wajib diisi.", "danger")
            return redirect(request.url)
        try:
            umur = parse_int(request.form.get("umur"), "Umur", min_val=15, max_val=90)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(request.url)

        photo_filename = old["photo"] if old else None
        file = request.files.get("photo")
        if file and file.filename:
            try:
                photo_filename = save_private_upload(file, "workers", ALLOWED_IMAGE_EXT, verify_image=True)
            except ValueError as exc:
                flash(f"Foto tidak valid: {exc}", "danger")
                return redirect(request.url)

        now = datetime.now().isoformat(timespec="seconds")
        new_id = wid or f"WRK-{uuid4().hex[:8].upper()}"
        status_kerja = request.form.get("status_kerja", "Tetap")
        if status_kerja not in WORKER_STATUS_KERJA:
            status_kerja = "Tetap"
        keaktifan = request.form.get("keaktifan", "Aktif")
        if keaktifan not in WORKER_KEAKTIFAN:
            keaktifan = "Aktif"

        if old:
            db_execute(
                """UPDATE workers SET nama=?, id_pekerja=?, umur=?, jabatan=?, kontak=?,
                   status_kerja=?, keaktifan=?, keterangan=?, photo=?, updated_at=?
                   WHERE id=? AND owner_id=?""",
                (nama, id_pekerja, umur, jabatan, request.form.get("kontak", "").strip(), status_kerja, keaktifan, request.form.get("keterangan", "").strip(), photo_filename, now, wid, tid),
            )
        else:
            db_execute(
                """INSERT INTO workers
                   (id, owner_id, nama, id_pekerja, umur, jabatan, kontak, status_kerja, keaktifan,
                    keterangan, photo, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (new_id, tid, nama, id_pekerja, umur, jabatan, request.form.get("kontak", "").strip(), status_kerja, keaktifan, request.form.get("keterangan", "").strip(), photo_filename, now, now),
            )
        audit_log("upsert", "workers", new_id)
        flash("Data personil disimpan.", "success")
        return redirect(url_for("field.tenaga_kerja"))

    id_auto = "TK 001"
    if not old:
        rows = db_execute("SELECT id_pekerja FROM workers WHERE owner_id=?", (tid,), fetch="all") or []
        mx = 0
        for w in rows:
            idp = w.get("id_pekerja") or ""
            if idp.startswith("TK"):
                try:
                    mx = max(mx, int(idp.replace("TK", "").replace("-", "").strip() or "0"))
                except ValueError:
                    pass
        id_auto = f"TK {mx + 1:03d}"

    return render_template(
        "field/tenaga_kerja_form.html",
        title="Form Tenaga Kerja",
        worker=old,
        id_auto=id_auto,
        status_opsi=WORKER_STATUS_KERJA,
        keaktifan_opsi=WORKER_KEAKTIFAN,
    )


@bp.route("/tenaga-kerja/delete/<wid>", methods=["POST"])
@role_required("admin", "engineer", "gudang")
@active_subscription_required
def tenaga_kerja_delete(wid):
    tid = current_user.tenant_id
    db_execute("DELETE FROM workers WHERE id=? AND owner_id=?", (wid, tid))
    audit_log("delete", "workers", wid)
    flash("Data tenaga kerja dihapus.", "success")
    return redirect(url_for("field.tenaga_kerja"))


# ============================================================
#  CUACA (INTEGRASI DATA SELURUH BMKG)
# ============================================================
@bp.route("/cuaca", methods=["GET", "POST"])
@auth_required
def cuaca_index():
    kota_input = ""
    lokasi_options = []
    lokasi_selected = 0
    lokasi = None
    error = None
    harian_list = []
    minggu_rekomendasi = []
    nowcast_alerts = []

    prov_code = (request.values.get("prov_code") or "").strip()
    reg_code = (request.values.get("reg_code") or "").strip()
    dist_code = (request.values.get("dist_code") or "").strip()
    selected_adm4 = (request.values.get("adm4") or "").strip()
    fallback_label = (request.values.get("fallback_label") or "").strip()
    fallback_coords = None
    fallback_info = None
    sumber_cuaca = "BMKG (api.bmkg.go.id)"

    try:
        provinces = ambil_daftar_wilayah("provinces")
    except Exception:
        provinces = [dict(p) for p in BMKG_PROVINCES]

    if request.method == "POST":
        kota_input = request.form.get("kota", "").strip()
        idx_str = request.form.get("lokasi_idx", "").strip()

        if selected_adm4:
            if not is_valid_wilayah_code(selected_adm4, "adm4"):
                error = "Format kode wilayah ADM4 BMKG tidak valid (contoh: 64.72.03.1007)."
                selected_adm4 = ""
        elif kota_input:
            try:
                hasil = cari_wilayah_bmkg(kota_input)
            except Exception:
                error = "Gagal mencari wilayah BMKG."
                hasil = []
            if hasil:
                lokasi_options = hasil
                if idx_str != "":
                    try:
                        lokasi_selected = int(idx_str)
                        if not (0 <= lokasi_selected < len(lokasi_options)):
                            lokasi_selected = 0
                    except (ValueError, TypeError):
                        lokasi_selected = 0
                chosen = lokasi_options[lokasi_selected]
                selected_adm4 = chosen["adm4"]
                if not fallback_label:
                    fallback_label = chosen.get("label") or kota_input
                if chosen.get("lat") is not None and chosen.get("lon") is not None:
                    fallback_coords = (chosen["lat"], chosen["lon"])
            elif not error:
                error = (
                    "Lokasi tidak ditemukan pada pencarian cepat. "
                    "Gunakan pemilih wilayah lengkap seluruh Indonesia (Provinsi s/d Kelurahan/Desa) "
                    "atau masukkan kode ADM4."
                )
        else:
            error = "Pilih wilayah hingga Kelurahan/Desa atau masukkan nama kota / kode ADM4."
    elif selected_adm4 and not is_valid_wilayah_code(selected_adm4, "adm4"):
        error = "Format kode wilayah ADM4 BMKG tidak valid."
        selected_adm4 = ""

    if selected_adm4 and not error:
        try:
            forecast = ambil_prakiraan_bmkg(
                selected_adm4,
                fallback_label=fallback_label,
                fallback_coords=fallback_coords,
            )
            lokasi = forecast["lokasi"]
            harian_list = forecast["harian_list"]
            minggu_rekomendasi = forecast["rekomendasi"]
            fallback_info = forecast.get("fallback_info")
            sumber_cuaca = forecast.get("sumber") or sumber_cuaca
            if not prov_code and lokasi.get("adm1"):
                prov_code = str(lokasi["adm1"])
            if not reg_code and lokasi.get("adm2"):
                reg_code = str(lokasi["adm2"])
            if not dist_code and lokasi.get("adm3"):
                dist_code = str(lokasi["adm3"])
        except ValueError as exc:
            error = str(exc)
        except Exception:
            error = "Gagal mengambil data prakiraan cuaca dari server BMKG. Silakan coba lagi."

    nowcast_alerts = ambil_peringatan_dini_bmkg(lokasi.get("provinsi") if lokasi else None)

    quick_presets = [
        loc for loc in BMKG_POPULAR_LOCATIONS
        if loc["adm4"] in {
            "64.72.03.1007", "64.71.06.1001", "64.09.04.1001", "31.71.01.1001",
            "32.73.11.1001", "35.78.05.1003", "73.71.02.1001", "12.71.01.1001",
        }
    ]

    return render_template(
        "field/cuaca.html",
        title="Prakiraan Cuaca BMKG",
        kota_input=kota_input,
        lokasi_options=lokasi_options,
        lokasi_selected=lokasi_selected,
        lokasi=lokasi,
        error=error,
        harian_list=harian_list,
        minggu_rekomendasi=minggu_rekomendasi,
        nowcast_alerts=nowcast_alerts,
        provinces=provinces,
        prov_code=prov_code,
        reg_code=reg_code,
        dist_code=dist_code,
        selected_adm4=selected_adm4,
        fallback_info=fallback_info,
        sumber_cuaca=sumber_cuaca,
        quick_presets=quick_presets,
    )


@bp.route("/cuaca/api/wilayah/provinces")
@auth_required
def cuaca_api_provinces():
    try:
        data = ambil_daftar_wilayah("provinces")
        return jsonify({"success": True, "data": data})
    except Exception:
        return jsonify({"success": True, "data": [dict(p) for p in BMKG_PROVINCES]})


@bp.route("/cuaca/api/wilayah/regencies/<prov_code>")
@auth_required
def cuaca_api_regencies(prov_code):
    if not is_valid_wilayah_code(prov_code, "provinces"):
        return jsonify({"success": False, "message": "Kode provinsi tidak valid."}), 400
    try:
        data = ambil_daftar_wilayah("regencies", prov_code)
        return jsonify({"success": True, "data": data})
    except Exception:
        return jsonify({"success": False, "message": "Gagal memuat daftar kabupaten/kota."}), 502


@bp.route("/cuaca/api/wilayah/districts/<reg_code>")
@auth_required
def cuaca_api_districts(reg_code):
    if not is_valid_wilayah_code(reg_code, "regencies"):
        return jsonify({"success": False, "message": "Kode kabupaten/kota tidak valid."}), 400
    try:
        data = ambil_daftar_wilayah("districts", reg_code)
        return jsonify({"success": True, "data": data})
    except Exception:
        return jsonify({"success": False, "message": "Gagal memuat daftar kecamatan."}), 502


@bp.route("/cuaca/api/wilayah/villages/<dist_code>")
@auth_required
def cuaca_api_villages(dist_code):
    if not is_valid_wilayah_code(dist_code, "districts"):
        return jsonify({"success": False, "message": "Kode kecamatan tidak valid."}), 400
    try:
        data = ambil_daftar_wilayah("villages", dist_code)
        return jsonify({"success": True, "data": data})
    except Exception:
        return jsonify({"success": False, "message": "Gagal memuat daftar kelurahan/desa."}), 502


@bp.route("/cuaca/api/search")
@auth_required
def cuaca_api_search():
    q = request.args.get("q", "").strip()
    return jsonify({"success": True, "data": cari_wilayah_bmkg(q)})


@bp.route("/cuaca/api/nowcast")
@auth_required
def cuaca_api_nowcast():
    prov = request.args.get("provinsi", "").strip() or None
    return jsonify({"success": True, "data": ambil_peringatan_dini_bmkg(prov)})
