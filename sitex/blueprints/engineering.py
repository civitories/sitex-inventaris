import logging
from datetime import date, datetime, timedelta

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import plotly.io as pio
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from flask_login import current_user

from sitex.constants import WORKING_DAY_PRESETS
from sitex.db import db_execute, db_transaction
from sitex.security import active_subscription_required, auth_required, parse_float, parse_int, parse_iso_date, role_required
from sitex.services.audit_service import audit_log
from sitex.services.calc_service import CALC_CONFIG, SKETSA_MAP, validate_calc_input
from sitex.services.project_service import (
    generate_s_curve,
    generate_schedule,
    get_project,
    get_project_status_info,
    get_projects,
    get_projects_summaries_bulk,
    get_wbs_tasks,
    parse_working_days,
    tracker_get_views,
    tracker_total,
    working_days_to_text,
    would_create_cycle,
)

bp = Blueprint("engineering", __name__)
log = logging.getLogger("sitex.engineering")


@bp.route("/engineering")
@auth_required
def engineering_hub():
    return render_template("engineering/hub.html", title="Engineering")


@bp.route("/engineering/kalkulator")
@auth_required
def menu_kalkulator():
    return render_template("engineering/calc_menu.html", title="Kalkulator Teknik", calc_config=CALC_CONFIG)


@bp.route("/engineering/kalkulator/<kategori>")
@auth_required
def hub(kategori):
    if kategori not in CALC_CONFIG:
        abort(404)
    data = CALC_CONFIG[kategori]
    return render_template("engineering/calc_hub.html", title=data["title"], kategori=kategori, data=data)


@bp.route("/engineering/kalkulator/<kategori>/<sub>", methods=["GET", "POST"])
@auth_required
def kalkulator(kategori, sub):
    if kategori not in CALC_CONFIG or sub not in CALC_CONFIG[kategori]["sub_items"]:
        abort(404)
    tid = current_user.tenant_id
    item = CALC_CONFIG[kategori]["sub_items"][sub]
    values = {field["name"]: field["default"] for field in item["fields"]}
    for sk, sm in (item.get("selects") or {}).items():
        values[sk] = sm.get("default", "")

    error = None
    results = None
    breakdown = None
    asumsi = None
    detail_tulangan = None
    sketsa_svg = None
    prefill_rab = {"uraian": item["title"], "volume": 1, "satuan": "unit"}

    if request.method == "POST":
        values, errors = validate_calc_input(item, request.form)
        if errors:
            error = "Periksa input: " + "; ".join(errors)
        else:
            try:
                data = {field["name"]: float(values[field["name"]]) for field in item["fields"]}
                for sk in (item.get("selects") or {}):
                    data[sk] = values.get(sk, "")
                calc_out = item["compute"](data)
                results = calc_out["results"]
                breakdown = calc_out.get("breakdown", [])
                asumsi = calc_out.get("asumsi", [])
                detail_tulangan = calc_out.get("detail_tulangan")
                # Pick a sensible primary numeric output for one-click Send to RAB
                for res in results:
                    if isinstance(res.get("value"), (int, float)) and res.get("unit"):
                        prefill_rab = {
                            "uraian": f"Pekerjaan {item['title']} — {res['label']}",
                            "volume": res["value"],
                            "satuan": res["unit"],
                        }
                        break
            except (ValueError, ZeroDivisionError) as exc:
                error = f"Input tidak valid: {exc}"

    sketsa_data = {}
    for field in item["fields"]:
        raw = values.get(field["name"], field["default"])
        try:
            sketsa_data[field["name"]] = float(raw)
        except (TypeError, ValueError):
            sketsa_data[field["name"]] = float(field["default"])
    for sk in (item.get("selects") or {}):
        sketsa_data[sk] = values.get(sk, "")
    sketsa_fn = SKETSA_MAP.get(sub)
    if sketsa_fn:
        try:
            sketsa_svg = sketsa_fn(sketsa_data)
        except Exception as exc:
            log.warning("Sketsa error [%s]: %s", sub, exc)

    projects = get_projects(tid)
    return render_template(
        "engineering/calc_detail.html",
        title=item["title"],
        kategori=kategori,
        item=item,
        values=values,
        results=results,
        breakdown=breakdown,
        asumsi=asumsi,
        detail_tulangan=detail_tulangan,
        sketsa_svg=sketsa_svg,
        error=error,
        projects=projects,
        prefill_rab=prefill_rab,
    )


# ============================================================
#  TRACKER PEKERJAAN
# ============================================================
@bp.route("/engineering/tracker")
@auth_required
def tracker_pekerjaan():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    summaries = get_projects_summaries_bulk(tid)
    for p in projects:
        p["_progress"] = summaries.get(p["id"], {}).get("progres", 0.0)
    return render_template("engineering/tracker_list.html", title="Tracker Pekerjaan", projects=projects)


@bp.route("/engineering/tracker/<int:pid>")
@auth_required
def tracker_project_detail(pid):
    tid = current_user.tenant_id
    project = get_project(pid, tid)
    if not project:
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("engineering.tracker_pekerjaan"))
    views = tracker_get_views(pid, tid)
    total = tracker_total(views)
    total_w = sum(v["stage"]["bobot"] or 0 for v in views)
    return render_template(
        "engineering/tracker_detail.html",
        title=f"Tracker — {project['nama']}",
        project=project,
        stage_views=views,
        total_progress=total,
        total_weight=total_w,
    )


@bp.route("/engineering/tracker/<int:pid>/stage/new", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def tracker_new_stage(pid):
    tid = current_user.tenant_id
    if not get_project(pid, tid):
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("engineering.tracker_pekerjaan"))
    name = request.form.get("name", "").strip()
    try:
        w = parse_float(request.form.get("weight", 0), "Bobot", min_val=0, max_val=100, default=0.0)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("engineering.tracker_project_detail", pid=pid))
    if not name:
        flash("Nama tahapan wajib diisi.", "danger")
        return redirect(url_for("engineering.tracker_project_detail", pid=pid))

    np = db_execute(
        "SELECT COALESCE(MAX(position),-1)+1 n FROM wbs_stages WHERE project_id=? AND owner_id=?",
        (pid, tid),
        fetch="one",
    )["n"]
    sid = db_execute(
        """INSERT INTO wbs_stages (owner_id, project_id, nama, bobot, position, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (tid, pid, name, w, np, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    audit_log("create", "wbs_stages", sid, {"nama": name, "project_id": pid})
    flash("Tahapan ditambah.", "success")
    return redirect(url_for("engineering.tracker_project_detail", pid=pid))


@bp.route("/engineering/tracker/<int:pid>/stage/<int:sid>/delete", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def tracker_delete_stage(pid, sid):
    tid = current_user.tenant_id
    with db_transaction() as conn:
        conn.execute("DELETE FROM wbs_tasks WHERE stage_id=? AND project_id=? AND owner_id=?", (sid, pid, tid))
        conn.execute("DELETE FROM wbs_stages WHERE id=? AND project_id=? AND owner_id=?", (sid, pid, tid))
    audit_log("delete", "wbs_stages", sid)
    flash("Tahapan dihapus.", "success")
    return redirect(url_for("engineering.tracker_project_detail", pid=pid))


@bp.route("/engineering/tracker/<int:pid>/stage/<int:sid>/task/new", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def tracker_new_task(pid, sid):
    tid = current_user.tenant_id
    proj = get_project(pid, tid)
    stage = db_execute("SELECT id FROM wbs_stages WHERE id=? AND project_id=? AND owner_id=?", (sid, pid, tid), fetch="one")
    if not proj or not stage:
        flash("Tahapan atau proyek tidak ditemukan.", "danger")
        return redirect(url_for("engineering.tracker_pekerjaan"))
    name = request.form.get("name", "").strip()
    if not name:
        flash("Nama pekerjaan wajib diisi.", "danger")
        return redirect(url_for("engineering.tracker_project_detail", pid=pid))
    try:
        w = parse_float(request.form.get("weight", 0), "Bobot", min_val=0, max_val=100, default=0.0)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("engineering.tracker_project_detail", pid=pid))
    lokasi = request.form.get("lokasi", "Dalam")
    if lokasi not in ("Dalam", "Luar"):
        lokasi = "Dalam"

    np = db_execute(
        "SELECT COALESCE(MAX(position),-1)+1 n FROM wbs_tasks WHERE stage_id=? AND owner_id=?",
        (sid, tid),
        fetch="one",
    )["n"]
    default_start = proj.get("tanggal_mulai") or date.today().isoformat()
    task_id = db_execute(
        """INSERT INTO wbs_tasks
           (owner_id, project_id, stage_id, nama, bobot, progress, start_date, duration, lokasi, position, created_at)
           VALUES (?, ?, ?, ?, ?, 0, ?, 1, ?, ?, ?)""",
        (tid, pid, sid, name, w, default_start, lokasi, np, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    audit_log("create", "wbs_tasks", task_id, {"nama": name, "project_id": pid})
    flash("Rincian pekerjaan ditambah.", "success")
    return redirect(url_for("engineering.tracker_project_detail", pid=pid))


@bp.route("/engineering/tracker/<int:pid>/task/<int:task_id>/update", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def tracker_update_task(pid, task_id):
    tid = current_user.tenant_id
    task = db_execute("SELECT id FROM wbs_tasks WHERE id=? AND project_id=? AND owner_id=?", (task_id, pid, tid), fetch="one")
    if not task:
        flash("Pekerjaan tidak ditemukan.", "danger")
        return redirect(url_for("engineering.tracker_pekerjaan"))
    try:
        p = parse_float(request.form.get("progress", 0), "Progres", min_val=0, max_val=100, default=0.0)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("engineering.tracker_project_detail", pid=pid))
    today = date.today().isoformat()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db_transaction() as conn:
        conn.execute("UPDATE wbs_tasks SET progress=? WHERE id=? AND project_id=? AND owner_id=?", (p, task_id, pid, tid))
        conn.execute(
            """INSERT INTO wbs_progress (owner_id, task_id, tanggal, actual, created_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(task_id, tanggal) DO UPDATE SET actual=excluded.actual""",
            (tid, task_id, today, p, now_str),
        )
    audit_log("update_progress", "wbs_tasks", task_id, {"progress": p})
    return redirect(url_for("engineering.tracker_project_detail", pid=pid))


@bp.route("/engineering/tracker/<int:pid>/task/<int:task_id>/delete", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def tracker_delete_task(pid, task_id):
    tid = current_user.tenant_id
    with db_transaction() as conn:
        conn.execute("UPDATE wbs_tasks SET predecessor_id=NULL WHERE predecessor_id=? AND owner_id=?", (task_id, tid))
        conn.execute("DELETE FROM wbs_tasks WHERE id=? AND project_id=? AND owner_id=?", (task_id, pid, tid))
    audit_log("delete", "wbs_tasks", task_id)
    flash("Rincian dihapus.", "success")
    return redirect(url_for("engineering.tracker_project_detail", pid=pid))


# ============================================================
#  PROJECT MANAGER (JADWAL / GANTT / KURVA-S)
# ============================================================
@bp.route("/engineering/pm")
@auth_required
def pm_index():
    return render_template("engineering/pm_index.html", title="Jadwal & Kurva-S")


@bp.route("/engineering/pm/project/<int:pid>")
@auth_required
def pm_project_detail(pid):
    tid = current_user.tenant_id
    project = get_project(pid, tid)
    if not project:
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("projects.projects_list"))
    tasks = get_wbs_tasks(pid, tid)
    tw = sum(t["bobot"] or 0 for t in tasks)
    pred_opts = [(None, "Tidak ada predecessor")] + [(t["id"], t["nama"]) for t in tasks]
    edit_opts = [{"id": t["id"], "nama": t["nama"]} for t in tasks]
    return render_template(
        "engineering/pm_project_detail.html",
        title=f"Jadwal — {project['nama']}",
        project=project,
        tasks=tasks,
        total_weight=tw,
        predecessor_options=pred_opts,
        predecessor_edit_options=edit_opts,
        presets=WORKING_DAY_PRESETS,
        today=date.today().isoformat(),
    )


@bp.route("/engineering/pm/project/<int:pid>/task/create", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def pm_create_task_route(pid):
    tid = current_user.tenant_id
    if not get_project(pid, tid):
        flash("Proyek tidak ditemukan.", "danger")
        return redirect(url_for("projects.projects_list"))
    try:
        name = request.form.get("name", "").strip()
        if not name:
            raise ValueError("Nama pekerjaan wajib diisi.")
        s = parse_iso_date(request.form.get("start_date"), "Tanggal mulai", required=True)
        dur = parse_int(request.form.get("duration", 1), "Durasi", min_val=1, max_val=3650)
        w = parse_float(request.form.get("weight", 0), "Bobot", min_val=0, max_val=100)
        pred_raw = request.form.get("predecessor_id", "").strip()
        pred = parse_int(pred_raw, "Predecessor", min_val=1) if pred_raw else None
        if pred is not None:
            pred_row = db_execute("SELECT id FROM wbs_tasks WHERE id=? AND project_id=? AND owner_id=?", (pred, pid, tid), fetch="one")
            if not pred_row:
                raise ValueError("Predecessor tidak valid.")
        wd_raw = request.form.get("working_days", "").strip()
        wd = parse_working_days(wd_raw) if wd_raw else None
        lokasi = request.form.get("lokasi", "Dalam")
        if lokasi not in ("Dalam", "Luar"):
            lokasi = "Dalam"
    except ValueError as exc:
        flash(f"Data tidak valid: {exc}", "danger")
        return redirect(url_for("engineering.pm_project_detail", pid=pid))

    new_tid = db_execute(
        """INSERT INTO wbs_tasks (owner_id, project_id, nama, bobot, progress, start_date, duration,
           predecessor_id, working_days, lokasi, position, created_at)
           VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, 0, ?)""",
        (
            tid, pid, name, w, s, dur, pred,
            working_days_to_text(wd) if wd else None,
            lokasi,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    audit_log("create", "wbs_tasks", new_tid, {"nama": name, "project_id": pid})
    flash("Pekerjaan ditambah.", "success")
    return redirect(url_for("engineering.pm_project_detail", pid=pid))


@bp.route("/engineering/pm/task/<int:task_id>/update", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def pm_update_task_route(task_id):
    tid = current_user.tenant_id
    task = db_execute("SELECT * FROM wbs_tasks WHERE id=? AND owner_id=?", (task_id, tid), fetch="one")
    if not task:
        flash("Pekerjaan tidak ditemukan.", "danger")
        return redirect(url_for("projects.projects_list"))
    pid = task["project_id"]
    try:
        name = request.form.get("name", "").strip()
        if not name:
            raise ValueError("Nama pekerjaan wajib diisi.")
        s = parse_iso_date(request.form.get("start_date"), "Tanggal mulai", required=True)
        dur = parse_int(request.form.get("duration", 1), "Durasi", min_val=1, max_val=3650)
        w = parse_float(request.form.get("weight", 0), "Bobot", min_val=0, max_val=100)
        pred_raw = request.form.get("predecessor_id", "").strip()
        pred = parse_int(pred_raw, "Predecessor", min_val=1) if pred_raw else None
        if pred is not None:
            pred_row = db_execute("SELECT id FROM wbs_tasks WHERE id=? AND project_id=? AND owner_id=?", (pred, pid, tid), fetch="one")
            if not pred_row:
                raise ValueError("Predecessor tidak valid.")
        wd_raw = request.form.get("working_days", "").strip()
        wd = parse_working_days(wd_raw) if wd_raw else None
        lokasi = request.form.get("lokasi", "Dalam")
        if lokasi not in ("Dalam", "Luar"):
            lokasi = "Dalam"
    except ValueError as exc:
        flash(f"Data tidak valid: {exc}", "danger")
        return redirect(url_for("engineering.pm_project_detail", pid=pid))

    is_cycle, cyc = would_create_cycle(pid, tid, task_id, pred)
    if is_cycle:
        flash("Predecessor membentuk siklus: " + " → ".join(cyc), "danger")
        return redirect(url_for("engineering.pm_project_detail", pid=pid))

    db_execute(
        """UPDATE wbs_tasks SET nama=?, start_date=?, duration=?, bobot=?,
           predecessor_id=?, working_days=?, lokasi=? WHERE id=? AND owner_id=?""",
        (name, s, dur, w, pred, working_days_to_text(wd) if wd else None, lokasi, task_id, tid),
    )
    audit_log("update", "wbs_tasks", task_id)
    flash("Pekerjaan diperbarui.", "success")
    return redirect(url_for("engineering.pm_project_detail", pid=pid))


@bp.route("/engineering/pm/task/<int:task_id>/delete", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def pm_delete_task_route(task_id):
    tid = current_user.tenant_id
    task = db_execute("SELECT * FROM wbs_tasks WHERE id=? AND owner_id=?", (task_id, tid), fetch="one")
    if not task:
        return redirect(url_for("projects.projects_list"))
    pid = task["project_id"]
    session["undo_action"] = {
        "type": "delete_wbs_task",
        "label": f"Pekerjaan '{task['nama']}' dihapus",
        "data": task,
        "return_url": url_for("engineering.pm_project_detail", pid=pid),
    }
    with db_transaction() as conn:
        conn.execute("UPDATE wbs_tasks SET predecessor_id=NULL WHERE predecessor_id=? AND owner_id=?", (task_id, tid))
        conn.execute("DELETE FROM wbs_tasks WHERE id=? AND owner_id=?", (task_id, tid))
    audit_log("delete", "wbs_tasks", task_id)
    flash("Pekerjaan dihapus.", "success")
    return redirect(url_for("engineering.pm_project_detail", pid=pid))


@bp.route("/engineering/pm/task/<int:task_id>/progress", methods=["POST"])
@role_required("admin", "engineer")
@active_subscription_required
def pm_save_progress_route(task_id):
    tid = current_user.tenant_id
    task = db_execute("SELECT * FROM wbs_tasks WHERE id=? AND owner_id=?", (task_id, tid), fetch="one")
    if not task:
        return redirect(url_for("projects.projects_list"))
    pid = task["project_id"]
    try:
        pd_date = parse_iso_date(request.form.get("progress_date"), "Tanggal progres", required=True)
        actual = parse_float(request.form.get("actual", 0), "Progress (%)", min_val=0, max_val=100)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("engineering.pm_project_detail", pid=pid))

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db_transaction() as conn:
        conn.execute(
            """INSERT INTO wbs_progress (owner_id, task_id, tanggal, actual, created_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(task_id, tanggal) DO UPDATE SET actual=excluded.actual""",
            (tid, task_id, pd_date, actual, now_str),
        )
        # Update task.progress from latest progress entry
        latest = conn.execute(
            "SELECT actual FROM wbs_progress WHERE task_id=? ORDER BY tanggal DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        latest_val = latest["actual"] if latest else actual
        conn.execute("UPDATE wbs_tasks SET progress=? WHERE id=? AND owner_id=?", (latest_val, task_id, tid))
    audit_log("update_progress", "wbs_tasks", task_id, {"tanggal": pd_date, "actual": actual})
    flash("Progress disimpan.", "success")
    return redirect(url_for("engineering.pm_project_detail", pid=pid))


@bp.route("/engineering/pm/jadwal")
@auth_required
def pm_jadwal_proyek():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    pid = request.args.get("project_id", type=int)
    if not pid and projects:
        pid = projects[0]["id"]
    project = get_project(pid, tid) if pid else None
    schedule_data = []
    gantt_html = ""
    error = None
    if project:
        try:
            sched = generate_schedule(project["id"], tid)
            if sched:
                df = pd.DataFrame(sched)
                df["start_dt"] = pd.to_datetime(df["start_date"])
                # Add +1 day visually so 1-day tasks remain visible in Gantt timeline
                df["plot_end"] = pd.to_datetime([s["finish_date"] + timedelta(days=1) for s in sched])
                df["actual_progress"] = df["actual_progress"].fillna(0)
                schedule_data = sched
                fig = px.timeline(
                    df,
                    x_start="start_dt",
                    x_end="plot_end",
                    y="name",
                    color="actual_progress",
                    color_continuous_scale=[(0, "#D94842"), (0.5, "#F27824"), (1, "#36BDB0")],
                    range_color=[0, 100],
                )
                fig.update_yaxes(autorange="reversed", gridcolor="#523B92", title="")
                fig.update_xaxes(gridcolor="#523B92", title="Tanggal")
                fig.update_layout(
                    plot_bgcolor="#12122E",
                    paper_bgcolor="#12122E",
                    font=dict(family="Pixelify Sans, monospace", color="#F4EAD2"),
                    margin=dict(l=10, r=10, t=20, b=10),
                )
                gantt_html = pio.to_html(fig, include_plotlyjs="cdn", full_html=False)
        except ValueError as exc:
            error = str(exc)
        except Exception:
            error = "Gagal membuat grafik jadwal."
            log.exception("Jadwal error")

    return render_template(
        "engineering/pm_jadwal.html",
        title="Jadwal Proyek",
        projects=projects,
        project=project,
        schedule_data=schedule_data,
        gantt_html=gantt_html,
        error=error,
    )


@bp.route("/engineering/pm/kurva-s")
@auth_required
def pm_kurva_s():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    pid = request.args.get("project_id", type=int)
    if not pid and projects:
        pid = projects[0]["id"]
    project = get_project(pid, tid) if pid else None
    data = []
    chart_html = ""
    error = None
    status_info = {"status": "BELUM ADA DATA", "deviation": 0.0, "summary_text": "Belum ada data."}

    if project:
        try:
            data = generate_s_curve(project["id"], tid)
            if data:
                status_info = get_project_status_info(project["id"], tid)
                df = pd.DataFrame(data)
                fig = go.Figure()
                fig.add_trace(go.Scatter(
                    x=df["period"], y=df["planned_cumulative"],
                    mode="lines+markers", name="Rencana (%)",
                    line=dict(color="#36BDB0", width=3, dash="dash"),
                ))
                fig.add_trace(go.Scatter(
                    x=df["period"], y=df["actual_cumulative"],
                    mode="lines+markers", name="Realisasi (%)",
                    line=dict(color="#F27824", width=3), connectgaps=False,
                ))
                fig.update_layout(
                    plot_bgcolor="#12122E",
                    paper_bgcolor="#12122E",
                    font=dict(family="Pixelify Sans, monospace", color="#F4EAD2"),
                    legend=dict(orientation="h", y=1.08),
                    margin=dict(l=10, r=10, t=30, b=10),
                )
                fig.update_yaxes(range=[0, 105], title="Progres (%)", gridcolor="#523B92")
                fig.update_xaxes(title="Periode", gridcolor="#523B92")
                chart_html = pio.to_html(fig, include_plotlyjs="cdn", full_html=False, config={"responsive": True})
        except ValueError as exc:
            error = str(exc)
        except Exception:
            error = "Gagal membuat Kurva-S."
            log.exception("Kurva-S error")

    return render_template(
        "engineering/pm_kurva_s.html",
        title="Kurva S",
        projects=projects,
        project=project,
        data=data,
        chart_html=chart_html,
        error=error,
        status=status_info["status"],
        latest_dev=status_info["deviation"],
        summary_text=status_info["summary_text"],
    )


@bp.route("/engineering/pm/dashboard")
@auth_required
def pm_dashboard():
    tid = current_user.tenant_id
    projects = get_projects(tid)
    pid = request.args.get("project_id", type=int)
    if not pid and projects:
        pid = projects[0]["id"]
    project = get_project(pid, tid) if pid else None
    tasks = get_wbs_tasks(project["id"], tid) if project else []
    tw = sum(t["bobot"] or 0 for t in tasks)
    ta = sum((t["bobot"] or 0) * (t["progress"] or 0) / 100.0 for t in tasks)
    status_info = get_project_status_info(project["id"], tid) if project else {"status": "BELUM ADA DATA", "summary_text": "-"}
    return render_template(
        "engineering/pm_dashboard.html",
        title="Ringkasan Jadwal Proyek",
        projects=projects,
        project=project,
        tasks=tasks,
        total_weight=tw,
        total_actual=ta,
        status=status_info["status"],
        summary_text=status_info["summary_text"],
    )
