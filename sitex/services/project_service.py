import logging
from datetime import date, datetime, timedelta

from sitex.constants import DEFAULT_WORKING_DAYS_TEXT
from sitex.db import db_execute, db_transaction
from sitex.services.audit_service import audit_log

log = logging.getLogger("sitex.projects")


def parse_working_days(text: str | None) -> list[int]:
    if not text:
        return list(range(7))
    days = []
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            d = int(part)
        except ValueError:
            continue
        if 0 <= d <= 6:
            days.append(d)
    return sorted(set(days)) or list(range(7))


def working_days_to_text(days: list[int]) -> str:
    valid = sorted({d for d in days if 0 <= d <= 6})
    return ",".join(str(d) for d in valid) or DEFAULT_WORKING_DAYS_TEXT


def is_working_day(d: date, wd: list[int]) -> bool:
    return d.weekday() in wd


def next_working_day(d: date, wd: list[int]) -> date:
    while not is_working_day(d, wd):
        d += timedelta(days=1)
    return d


def calculate_finish_date(start: date, dur: int, wd: list[int]) -> date:
    dur = max(1, int(dur))
    cur, fin, c = start, start, 0
    while c < dur:
        if is_working_day(cur, wd):
            c += 1
            fin = cur
        if c < dur:
            cur += timedelta(days=1)
    return fin


def count_working_days(s: date, e: date, wd: list[int]) -> int:
    if s > e:
        return 0
    c, cur = 0, s
    while cur <= e:
        if is_working_day(cur, wd):
            c += 1
        cur += timedelta(days=1)
    return c


def get_projects(owner_id: int) -> list[dict]:
    return db_execute(
        "SELECT * FROM projects WHERE owner_id=? ORDER BY id DESC",
        (owner_id,),
        fetch="all",
    ) or []


def get_project(pid: int, owner_id: int) -> dict | None:
    return db_execute(
        "SELECT * FROM projects WHERE id=? AND owner_id=?",
        (pid, owner_id),
        fetch="one",
    )


def create_project(
    owner_id: int,
    nama: str,
    kode: str | None = None,
    lokasi: str | None = None,
    klien: str | None = None,
    nilai_kontrak: float = 0.0,
    tanggal_mulai: str | None = None,
    tanggal_selesai: str | None = None,
    status: str = "Berjalan",
    pm: str | None = None,
    deskripsi: str | None = None,
    wd: list[int] | None = None,
    adm4_code: str | None = None,
    adm4_label: str | None = None,
) -> int:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pid = db_execute(
        """INSERT INTO projects
           (owner_id, kode, nama, lokasi, adm4_code, adm4_label, klien, nilai_kontrak, tanggal_mulai, tanggal_selesai,
            status, pm, deskripsi, default_working_days, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            owner_id,
            kode,
            nama,
            lokasi,
            adm4_code,
            adm4_label,
            klien,
            float(nilai_kontrak or 0),
            tanggal_mulai,
            tanggal_selesai,
            status,
            pm,
            deskripsi,
            working_days_to_text(wd) if wd else DEFAULT_WORKING_DAYS_TEXT,
            now,
        ),
    )
    audit_log("create", "projects", pid, {"nama": nama})
    return pid


def delete_project(pid: int, owner_id: int) -> bool:
    proj = get_project(pid, owner_id)
    if not proj:
        return False
    with db_transaction() as conn:
        conn.execute("DELETE FROM projects WHERE id=? AND owner_id=?", (pid, owner_id))
    audit_log("delete", "projects", pid, {"nama": proj["nama"]})
    return True


def get_wbs_stages(pid: int, owner_id: int) -> list[dict]:
    return db_execute(
        "SELECT * FROM wbs_stages WHERE project_id=? AND owner_id=? ORDER BY position, id",
        (pid, owner_id),
        fetch="all",
    ) or []


def get_wbs_tasks(pid: int, owner_id: int) -> list[dict]:
    return db_execute(
        "SELECT * FROM wbs_tasks WHERE project_id=? AND owner_id=? ORDER BY id",
        (pid, owner_id),
        fetch="all",
    ) or []


def get_project_status_summary(pid: int, owner_id: int) -> dict:
    tasks = get_wbs_tasks(pid, owner_id)
    if not tasks:
        return {"total_task": 0, "total_bobot": 0.0, "progres": 0.0}
    tb = sum(t["bobot"] or 0 for t in tasks)
    prog = sum((t["bobot"] or 0) * (t["progress"] or 0) / 100.0 for t in tasks)
    return {"total_task": len(tasks), "total_bobot": round(tb, 2), "progres": round(prog, 2)}


def get_projects_summaries_bulk(owner_id: int) -> dict[int, dict]:
    """Avoids N+1 queries when listing projects."""
    rows = db_execute(
        """SELECT project_id,
                  COUNT(*) AS total_task,
                  COALESCE(SUM(bobot), 0) AS total_bobot,
                  COALESCE(SUM(bobot * progress / 100.0), 0) AS progres
           FROM wbs_tasks
           WHERE owner_id=?
           GROUP BY project_id""",
        (owner_id,),
        fetch="all",
    ) or []
    return {
        int(r["project_id"]): {
            "total_task": int(r["total_task"]),
            "total_bobot": round(float(r["total_bobot"]), 2),
            "progres": round(float(r["progres"]), 2),
        }
        for r in rows
    }


def _safe_date(raw: str | None, fallback: date) -> date:
    if not raw:
        return fallback
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return fallback


def generate_schedule(pid: int, owner_id: int) -> list[dict]:
    tasks = get_wbs_tasks(pid, owner_id)
    if not tasks:
        return []
    project = get_project(pid, owner_id)
    if not project:
        return []
    ddefault = parse_working_days(project.get("default_working_days"))
    proj_start = _safe_date(project.get("tanggal_mulai"), date.today())
    tdict = {t["id"]: t for t in tasks}
    sched = {}
    rem = set(tdict.keys())
    while rem:
        prog = False
        for tid in list(rem):
            t = tdict[tid]
            pred = t.get("predecessor_id")
            if pred is not None and pred not in tdict:
                pred = None
            wd = parse_working_days(t.get("working_days")) if t.get("working_days") else ddefault
            base_start = _safe_date(t.get("start_date"), proj_start)
            if pred is None:
                start = next_working_day(base_start, wd)
            elif pred in sched:
                cand = max(base_start, sched[pred]["finish_date"] + timedelta(days=1))
                start = next_working_day(cand, wd)
            else:
                continue
            dur = max(1, int(t.get("duration") or 1))
            finish = calculate_finish_date(start, dur, wd)
            sched[tid] = {
                "id": t["id"],
                "name": t["nama"],
                "start_date": start,
                "finish_date": finish,
                "duration": dur,
                "weight": float(t.get("bobot") or 0),
                "actual_progress": float(t.get("progress") or 0),
                "predecessor_id": pred,
                "working_days": wd,
                "lokasi": t.get("lokasi") or "Dalam",
            }
            rem.remove(tid)
            prog = True
        if not prog:
            sisa = [tdict[i]["nama"] for i in rem]
            raise ValueError("Dependensi predecessor membentuk siklus pada: " + ", ".join(sisa))
    return list(sched.values())


def generate_periods(sched: list[dict]) -> list[dict]:
    if not sched:
        return []
    ps = min(t["start_date"] for t in sched)
    pf = max(t["finish_date"] for t in sched)
    periods, cur = [], ps
    while cur <= pf:
        pe = min(cur + timedelta(days=6), pf)
        periods.append({"start": cur, "end": pe})
        cur = pe + timedelta(days=1)
    return periods


def _load_progress_map(pid: int, owner_id: int) -> dict[int, list[tuple[date, float]]]:
    rows = db_execute(
        """SELECT p.task_id, p.tanggal AS date, p.actual
           FROM wbs_progress p
           JOIN wbs_tasks t ON t.id = p.task_id
           WHERE t.project_id=? AND t.owner_id=?
           ORDER BY p.task_id, p.tanggal""",
        (pid, owner_id),
        fetch="all",
    ) or []
    out_map = {}
    for r in rows:
        try:
            d = date.fromisoformat(str(r["date"])[:10])
            out_map.setdefault(r["task_id"], []).append((d, float(r["actual"])))
        except (ValueError, TypeError):
            continue
    return out_map


def _actual_at(progress_list: list[tuple[date, float]], cutoff: date) -> float | None:
    val = None
    for d, a in progress_list:
        if d <= cutoff:
            val = a
        else:
            break
    return val


def generate_s_curve(pid: int, owner_id: int) -> list[dict]:
    try:
        sched = generate_schedule(pid, owner_id)
    except ValueError as e:
        log.warning("generate_s_curve gagal: %s", e)
        return []
    if not sched:
        return []
    periods = generate_periods(sched)
    today = date.today()
    prog_map = _load_progress_map(pid, owner_id)
    sched_by_id = {t["id"]: t for t in sched}
    data = []
    cum_planned = 0.0
    prev_actual = 0.0

    for p in periods:
        weekly = 0.0
        for t in sched:
            s = max(t["start_date"], p["start"])
            e = min(t["finish_date"], p["end"])
            if s <= e and t["duration"] > 0:
                wd_o = count_working_days(s, e, t["working_days"])
                weekly += t["weight"] * wd_o / t["duration"]
        cum_planned += weekly
        planned_cum = round(min(cum_planned, 100.0), 2)

        if p["start"] > today:
            actual_cum = None
            actual_weekly = None
            deviation = None
        else:
            cutoff = min(p["end"], today)
            total_act = 0.0
            for tid, task in sched_by_id.items():
                hist = prog_map.get(tid, [])
                if hist:
                    # Strictly use historical progress <= cutoff (never leak future progress backward!)
                    val = _actual_at(hist, cutoff)
                    if val is None:
                        val = 0.0
                else:
                    # Legacy task with no dated wbs_progress entry: only apply in/after current date
                    val = (task["actual_progress"] or 0.0) if cutoff >= today else 0.0
                total_act += task["weight"] * (val or 0.0) / 100.0
            actual_cum = round(min(total_act, 100.0), 2)
            actual_weekly = round(actual_cum - prev_actual, 2)
            deviation = round(actual_cum - planned_cum, 2)
            prev_actual = actual_cum

        data.append({
            "period": p["end"].isoformat(),
            "planned_weekly": round(weekly, 2),
            "planned_cumulative": planned_cum,
            "actual_weekly": actual_weekly,
            "actual_cumulative": actual_cum,
            "deviation": deviation,
        })
    return data


def get_project_status_info(pid: int, owner_id: int) -> dict:
    data = generate_s_curve(pid, owner_id)
    if not data:
        return {"status": "BELUM ADA DATA", "deviation": 0.0, "summary_text": "Belum ada jadwal atau bobot pekerjaan."}
    today = date.today()
    cur_row = None
    for row in data:
        try:
            end_dt = date.fromisoformat(row["period"])
        except ValueError:
            continue
        if end_dt <= today:
            cur_row = row
        else:
            break
    if cur_row is None:
        # Project hasn't reached first period end yet; check first active period if started
        first_row = data[0]
        if first_row.get("deviation") is not None:
            cur_row = first_row
    if cur_row is None or cur_row.get("deviation") is None:
        return {"status": "BELUM ADA DATA", "deviation": 0.0, "summary_text": "Jadwal belum dimulai atau belum ada progres."}
    dev = float(cur_row["deviation"])
    dev_str = f"{abs(dev):.1f}".replace(".", ",")
    if dev > 1:
        return {"status": "LEBIH CEPAT", "deviation": dev, "summary_text": f"Lebih cepat {dev_str}% dari rencana."}
    if dev < -1:
        return {"status": "TERLAMBAT", "deviation": dev, "summary_text": f"Terlambat {dev_str}% dari rencana."}
    return {"status": "SESUAI RENCANA", "deviation": dev, "summary_text": f"Sesuai rencana (deviasi {dev:+.1f}%)."}


def get_project_status(pid: int, owner_id: int) -> str:
    return get_project_status_info(pid, owner_id)["status"]


def would_create_cycle(pid: int, owner_id: int, tid: int | None, new_pred_id: int | None):
    if new_pred_id is None or tid is None:
        return False, []
    if new_pred_id == tid:
        return True, [str(tid)]
    rows = db_execute(
        "SELECT id, predecessor_id, nama FROM wbs_tasks WHERE project_id=? AND owner_id=?",
        (pid, owner_id),
        fetch="all",
    ) or []
    g = {r["id"]: r["predecessor_id"] for r in rows}
    names = {r["id"]: r["nama"] for r in rows}
    g[tid] = new_pred_id
    seen = set()
    cur = tid
    while cur is not None:
        if cur in seen:
            return True, [names.get(i, str(i)) for i in seen]
        seen.add(cur)
        cur = g.get(cur)
    return False, []


def tracker_get_views(pid: int, owner_id: int) -> list[dict]:
    stages = get_wbs_stages(pid, owner_id)
    all_tasks = get_wbs_tasks(pid, owner_id)
    views = []
    for s in stages:
        tasks = [t for t in all_tasks if t["stage_id"] == s["id"]]
        if tasks:
            tw = sum(t["bobot"] or 0 for t in tasks)
            eff = sum((t["bobot"] or 0) * (t["progress"] or 0) for t in tasks) / tw if tw else 0.0
        else:
            eff = 0.0
        views.append({"stage": s, "tasks": tasks, "effective_progress": eff})
    return views


def tracker_total(views: list[dict]) -> float:
    tw = sum(v["stage"]["bobot"] or 0 for v in views)
    if tw == 0:
        return 0.0
    return sum((v["stage"]["bobot"] or 0) * v["effective_progress"] for v in views) / tw
