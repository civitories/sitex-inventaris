import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime

import requests

from sitex.constants import (
    BMKG_CITY_TO_PROV,
    BMKG_FORECAST_URL,
    BMKG_NOWCAST_RSS_URL,
    BMKG_POPULAR_LOCATIONS,
    BMKG_PROVINCES,
    BULAN_ID,
    DAY_NAMES,
    OPEN_METEO_FORECAST_URL,
    OPEN_METEO_GEOCODE_URL,
    PAPUA_LEGACY_PROV_MAP,
    WEATHER_CODE_MAP,
    WILAYAH_EMSIFA_BASE_URL,
    WILAYAH_ID_BASE_URL,
)

log = logging.getLogger("sitex.weather")

_HTTP_HEADERS = {"User-Agent": "SiteX-Inventaris/4.2 (+https://bmkg.go.id-attribution)"}
_MAX_CACHE_SIZE = 300
_WILAYAH_TTL_SEC = 86400
_FORECAST_TTL_SEC = 1800
_NOWCAST_TTL_SEC = 900

_wilayah_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}
_bmkg_forecast_cache: dict[str, tuple[float, dict]] = {}
_bmkg_nowcast_cache: dict[str, tuple[float, list[dict]]] = {}

_RE_PROV = re.compile(r"^\d{2}$")
_RE_REG = re.compile(r"^\d{2}\.\d{2}$")
_RE_DIST = re.compile(r"^\d{2}\.\d{2}\.\d{2}$")
_RE_ADM4 = re.compile(r"^\d{2}\.\d{2}\.\d{2}\.\d{4}$")

_PARENT_RULES = {
    "provinces": None,
    "regencies": _RE_PROV,
    "districts": _RE_REG,
    "villages": _RE_DIST,
}

_PROV_NAME_BY_CODE = {p["code"]: p["name"] for p in BMKG_PROVINCES}


def _cache_set(cache: dict, key, value) -> None:
    if len(cache) >= _MAX_CACHE_SIZE:
        oldest_key = min(cache, key=lambda k: cache[k][0])
        cache.pop(oldest_key, None)
    cache[key] = (datetime.now().timestamp(), value)


def _cache_get(cache: dict, key, ttl_sec: int):
    cached = cache.get(key)
    if cached and (datetime.now().timestamp() - cached[0] < ttl_sec):
        return cached[1]
    return None


def format_tanggal_id(dt, panjang: bool = True) -> str:
    hari = DAY_NAMES[dt.weekday()]
    if panjang:
        return f"{hari}, {dt.day} {BULAN_ID[dt.month]} {dt.year}"
    return f"{hari[:3]}, {dt.day} {BULAN_ID[dt.month][:3]}"


def deskripsi_cuaca(code) -> tuple[str, str]:
    if code is None:
        return ("Data tidak tersedia", "-")
    try:
        return WEATHER_CODE_MAP.get(int(code), ("Tidak diketahui", "-"))
    except (ValueError, TypeError):
        return ("Data tidak tersedia", "-")


def map_bmkg_desc_to_daily_weather(desc: str) -> str:
    """Map BMKG weather description into DAILY_WEATHER_OPTIONS values."""
    d = (desc or "").lower()
    if any(k in d for k in ("petir", "lebat", "badai", "ekstrem")):
        return "Hujan Lebat"
    if "hujan" in d:
        return "Hujan Ringan"
    if "gerimis" in d:
        return "Gerimis"
    if any(k in d for k in ("berawan tebal", "mendung", "kabut", "asap", "udara kabur")):
        return "Mendung"
    if "cerah berawan" in d or "berawan sebagian" in d:
        return "Cerah Berawan"
    if "berawan" in d:
        return "Mendung"
    return "Cerah"


def is_valid_wilayah_code(code: str, level: str) -> bool:
    c = (code or "").strip()
    if level == "provinces":
        return bool(_RE_PROV.fullmatch(c))
    if level == "regencies":
        return bool(_RE_REG.fullmatch(c))
    if level == "districts":
        return bool(_RE_DIST.fullmatch(c))
    if level in ("villages", "adm4"):
        return bool(_RE_ADM4.fullmatch(c))
    return False


def normalize_emsifa_code(raw_code: str, level: str) -> str:
    digits = re.sub(r"\D", "", str(raw_code or ""))
    if level == "provinces" and len(digits) >= 2:
        return digits[:2]
    if level == "regencies" and len(digits) >= 4:
        return f"{digits[:2]}.{digits[2:4]}"
    if level == "districts" and len(digits) >= 6:
        return f"{digits[:2]}.{digits[2:4]}.{digits[4:6]}"
    if level in ("villages", "adm4") and len(digits) >= 10:
        return f"{digits[:2]}.{digits[2:4]}.{digits[4:6]}.{digits[6:10]}"
    return str(raw_code or "").strip()


def ambil_daftar_wilayah(level: str, parent_code: str = "") -> list[dict]:
    """Fetch Indonesian administrative regions (provinces -> regencies -> districts -> villages)."""
    if level not in _PARENT_RULES:
        raise ValueError("Level wilayah tidak valid.")

    parent_clean = (parent_code or "").strip()
    parent_re = _PARENT_RULES[level]
    if parent_re is not None and not parent_re.fullmatch(parent_clean):
        raise ValueError("Format kode wilayah induk tidak valid.")

    cache_key = (level, parent_clean)
    cached = _cache_get(_wilayah_cache, cache_key, _WILAYAH_TTL_SEC)
    if cached is not None:
        return cached

    items: list[dict] = []
    if level == "provinces":
        try:
            r = requests.get(f"{WILAYAH_ID_BASE_URL}/provinces.json", headers=_HTTP_HEADERS, timeout=10)
            r.raise_for_status()
            raw_list = r.json().get("data") or []
            items = [
                {"code": str(x["code"]).strip(), "name": str(x["name"]).strip()}
                for x in raw_list
                if x.get("code") and x.get("name")
            ]
        except Exception as exc:
            log.warning("Gagal mengambil provinsi dari wilayah.id, gunakan daftar statis: %s", exc)
        if not items:
            items = [dict(p) for p in BMKG_PROVINCES]
    else:
        try:
            r = requests.get(
                f"{WILAYAH_ID_BASE_URL}/{level}/{parent_clean}.json",
                headers=_HTTP_HEADERS,
                timeout=12,
            )
            r.raise_for_status()
            raw_list = r.json().get("data") or []
            items = [
                {"code": str(x["code"]).strip(), "name": str(x["name"]).strip()}
                for x in raw_list
                if x.get("code") and x.get("name")
            ]
        except Exception as exc:
            log.warning("wilayah.id %s/%s gagal (%s), mencoba fallback emsifa.", level, parent_clean, exc)

        if not items:
            try:
                emsifa_parent = parent_clean.replace(".", "")
                r = requests.get(
                    f"{WILAYAH_EMSIFA_BASE_URL}/{level}/{emsifa_parent}.json",
                    headers=_HTTP_HEADERS,
                    timeout=12,
                )
                r.raise_for_status()
                raw_list = r.json() or []
                items = [
                    {
                        "code": normalize_emsifa_code(x.get("id") or x.get("code"), level),
                        "name": str(x["name"]).strip().title(),
                    }
                    for x in raw_list
                    if (x.get("id") or x.get("code")) and x.get("name")
                ]
            except Exception as exc:
                log.warning("Fallback emsifa %s/%s juga gagal: %s", level, parent_clean, exc)
                raise

    items.sort(key=lambda x: x["name"])
    _cache_set(_wilayah_cache, cache_key, items)
    return items


def _format_location_label(loc: dict) -> str:
    parts = [loc.get("desa"), loc.get("kecamatan"), loc.get("kotkab"), loc.get("provinsi")]
    return ", ".join(p for p in parts if p)


def _resolve_prov_code_by_name(name: str) -> tuple[str, str] | None:
    nl = (name or "").strip().lower()
    if not nl:
        return None
    for p in BMKG_PROVINCES:
        pn = p["name"].lower()
        if nl == pn or nl in pn or pn in nl:
            return p["code"], p["name"]
    return None


def _resolve_adm4_in_province(pcode: str, pname: str, ql: str, seen: set[str]) -> list[dict]:
    found: list[dict] = []
    regs = ambil_daftar_wilayah("regencies", pcode)
    matched_regs = [r for r in regs if ql in r["name"].lower()]
    if not matched_regs and ql in pname.lower():
        matched_regs = regs[:2]
    if not matched_regs and regs:
        matched_regs = regs[:1]
    for reg in matched_regs[:2]:
        dists = ambil_daftar_wilayah("districts", reg["code"])
        if not dists:
            continue
        matched_dists = [d for d in dists if ql in d["name"].lower()] or [dists[0]]
        dist = matched_dists[0]
        vils = ambil_daftar_wilayah("villages", dist["code"])
        if not vils:
            continue
        vil = vils[0]
        if vil["code"] not in seen:
            seen.add(vil["code"])
            item = {
                "adm4": vil["code"],
                "desa": vil["name"],
                "kecamatan": dist["name"],
                "kotkab": reg["name"],
                "provinsi": pname,
            }
            item["label"] = _format_location_label(item)
            found.append(item)
    return found


def cari_wilayah_bmkg(query: str) -> list[dict]:
    """Search BMKG ADM4 locations across all Indonesian regions or direct ADM4 code."""
    q = (query or "").strip()
    if not q:
        return []

    if _RE_ADM4.fullmatch(q):
        return [{
            "adm4": q,
            "desa": q,
            "kecamatan": "",
            "kotkab": "",
            "provinsi": "",
            "label": f"Kode Wilayah BMKG {q}",
        }]

    ql = q.lower()
    matches: list[dict] = []
    seen: set[str] = set()

    for loc in BMKG_POPULAR_LOCATIONS:
        haystack = " ".join([
            loc.get("desa", ""),
            loc.get("kecamatan", ""),
            loc.get("kotkab", ""),
            loc.get("provinsi", ""),
            loc.get("aliases", ""),
        ]).lower()
        if ql in haystack and loc["adm4"] not in seen:
            seen.add(loc["adm4"])
            matches.append({
                "adm4": loc["adm4"],
                "desa": loc["desa"],
                "kecamatan": loc["kecamatan"],
                "kotkab": loc["kotkab"],
                "provinsi": loc["provinsi"],
                "label": _format_location_label(loc),
            })

    if not matches:
        prov_candidates: list[tuple[str, str]] = []
        for key, pcode in BMKG_CITY_TO_PROV.items():
            if ql in key or key in ql:
                pname = _PROV_NAME_BY_CODE.get(pcode, "")
                if (pcode, pname) not in prov_candidates:
                    prov_candidates.append((pcode, pname))
        for p in BMKG_PROVINCES:
            if ql in p["name"].lower() and (p["code"], p["name"]) not in prov_candidates:
                prov_candidates.append((p["code"], p["name"]))

        for pcode, pname in prov_candidates[:2]:
            try:
                matches.extend(_resolve_adm4_in_province(pcode, pname, ql, seen))
            except Exception as exc:
                log.warning("Pencarian dinamis BMKG untuk '%s' gagal: %s", q, exc)

    if not matches:
        try:
            r = requests.get(
                OPEN_METEO_GEOCODE_URL,
                params={"name": q, "count": 5, "language": "id", "countryCode": "ID", "format": "json"},
                headers=_HTTP_HEADERS,
                timeout=10,
            )
            r.raise_for_status()
            for g in r.json().get("results") or []:
                admin1 = g.get("admin1") or ""
                prov_match = _resolve_prov_code_by_name(admin1)
                if not prov_match:
                    continue
                pcode, pname = prov_match
                term = (g.get("admin2") or g.get("name") or q).lower()
                term_clean = re.sub(r"^(kabupaten|kota|kab\.?)\s+", "", term).strip()
                resolved = _resolve_adm4_in_province(pcode, pname, term_clean or ql, seen)
                for item in resolved:
                    item["lat"] = g.get("latitude")
                    item["lon"] = g.get("longitude")
                matches.extend(resolved)
                if matches:
                    break
        except Exception as exc:
            log.warning("Pencarian fallback geocode untuk '%s' gagal: %s", q, exc)

    return matches


def _risiko_hujan_dari_bmkg(weather_desc: str, tp: float) -> int:
    desc = (weather_desc or "").lower()
    if "petir" in desc or "lebat" in desc or "ekstrem" in desc:
        return max(85, min(100, round(70 + tp * 3)))
    if "hujan sedang" in desc:
        return max(65, min(95, round(55 + tp * 4)))
    if "hujan ringan" in desc or "hujan lokal" in desc or "gerimis" in desc:
        return max(45, min(85, round(40 + tp * 5)))
    if "hujan" in desc:
        return max(50, min(90, round(45 + tp * 4)))
    if "berawan tebal" in desc or "mendung" in desc:
        return 30 if tp == 0 else min(75, round(30 + tp * 10))
    if "cerah berawan" in desc:
        return 10 if tp == 0 else min(60, round(15 + tp * 10))
    if "berawan" in desc:
        return 20 if tp == 0 else min(70, round(25 + tp * 10))
    if "cerah" in desc:
        return 5 if tp == 0 else min(50, round(10 + tp * 10))
    return min(100, round(tp * 15)) if tp > 0 else 15


def _weather_severity(desc: str) -> int:
    d = (desc or "").lower()
    if "petir" in d or "ekstrem" in d:
        return 7
    if "lebat" in d:
        return 6
    if "hujan sedang" in d:
        return 5
    if "hujan" in d or "gerimis" in d:
        return 4
    if "kabut" in d or "asap" in d or "udara kabur" in d:
        return 3
    if "berawan" in d and "cerah" not in d:
        return 2
    if "cerah berawan" in d:
        return 1
    return 0


def _to_float(val, default: float = 0.0) -> float:
    try:
        return float(val) if val is not None and str(val).strip() != "" else default
    except (ValueError, TypeError):
        return default


def _build_harian_list_from_grouped(grouped: dict[str, list[dict]]) -> list[dict]:
    today_iso = datetime.now().date().isoformat()
    harian_list: list[dict] = []
    for idx, date_iso in enumerate(sorted(grouped.keys()), start=1):
        slots = sorted(grouped[date_iso], key=lambda s: s["jam"])
        if not slots:
            continue
        try:
            dt = datetime.strptime(date_iso, "%Y-%m-%d")
        except ValueError:
            continue
        dominant = max(slots, key=lambda s: (_weather_severity(s["weather_desc"]), s["risiko_hujan"]))
        tmin = min(s["t"] for s in slots)
        tmax = max(s["t"] for s in slots)
        hu_min = min(s["hu"] for s in slots)
        hu_max = max(s["hu"] for s in slots)
        tp_total = round(sum(s["tp"] for s in slots), 1)
        ws_max = round(max(s["ws"] for s in slots), 1)
        tcc_avg = round(sum(s["tcc"] for s in slots) / len(slots))
        hujan_max = max(s["risiko_hujan"] for s in slots)
        harian_list.append({
            "idx": idx,
            "date_iso": date_iso,
            "tanggal_pendek": format_tanggal_id(dt, False),
            "tanggal_panjang": format_tanggal_id(dt, True),
            "desc": dominant["weather_desc"],
            "ikon": dominant["weather_desc"],
            "tmin": tmin,
            "tmax": tmax,
            "hu_min": hu_min,
            "hu_max": hu_max,
            "tp_total": tp_total,
            "ws_max": ws_max,
            "tcc_avg": tcc_avg,
            "hujan": hujan_max,
            "angin_kencang": ws_max >= 30.0,
            "is_today": date_iso == today_iso,
            "slots": slots,
        })
    return harian_list


def parse_bmkg_forecast_payload(payload: dict, adm4: str) -> dict:
    """Normalize BMKG /publik/prakiraan-cuaca JSON into daily summaries, 3-hourly slots, and advice."""
    data_list = payload.get("data") or []
    first_item = data_list[0] if data_list and isinstance(data_list[0], dict) else {}
    raw_lok = payload.get("lokasi") or first_item.get("lokasi") or {}

    lokasi = {
        "adm1": raw_lok.get("adm1", ""),
        "adm2": raw_lok.get("adm2", ""),
        "adm3": raw_lok.get("adm3", ""),
        "adm4": raw_lok.get("adm4") or adm4,
        "provinsi": raw_lok.get("provinsi", ""),
        "kotkab": raw_lok.get("kotkab", ""),
        "kecamatan": raw_lok.get("kecamatan", ""),
        "desa": raw_lok.get("desa", ""),
        "lat": raw_lok.get("lat"),
        "lon": raw_lok.get("lon"),
        "timezone": raw_lok.get("timezone", "Asia/Jakarta"),
    }

    grouped: dict[str, list[dict]] = {}
    for item in data_list:
        if not isinstance(item, dict):
            continue
        for day_group in item.get("cuaca") or []:
            entries = day_group if isinstance(day_group, list) else [day_group]
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                local_dt = str(entry.get("local_datetime") or entry.get("datetime") or "").strip()
                if len(local_dt) < 10:
                    continue
                date_iso = local_dt[:10]
                jam = local_dt[11:16] if len(local_dt) >= 16 else "-"
                desc = str(entry.get("weather_desc") or "Tidak diketahui").strip()
                tp = _to_float(entry.get("tp"), 0.0)
                t_val = _to_float(entry.get("t"), 0.0)
                hu_val = round(_to_float(entry.get("hu"), 0.0))
                ws_val = round(_to_float(entry.get("ws"), 0.0), 1)
                tcc_val = round(_to_float(entry.get("tcc"), 0.0))
                slot = {
                    "jam": jam,
                    "local_datetime": local_dt,
                    "t": round(t_val),
                    "hu": hu_val,
                    "tp": round(tp, 1),
                    "ws": ws_val,
                    "wd": str(entry.get("wd") or "-").strip(),
                    "tcc": tcc_val,
                    "vs_text": str(entry.get("vs_text") or "-").strip(),
                    "weather_desc": desc,
                    "risiko_hujan": _risiko_hujan_dari_bmkg(desc, tp),
                }
                grouped.setdefault(date_iso, []).append(slot)

    harian_list = _build_harian_list_from_grouped(grouped)
    rekomendasi = rekomendasi_pekerjaan_mingguan(harian_list)
    return {
        "lokasi": lokasi,
        "harian_list": harian_list,
        "rekomendasi": rekomendasi,
        "sumber": "BMKG (api.bmkg.go.id)",
        "fallback_info": {
            "used": False,
            "mode": "bmkg_exact",
            "requested_adm4": adm4,
            "resolved_adm4": lokasi.get("adm4") or adm4,
            "note": "",
        },
    }


def _fetch_bmkg_raw_once(adm4: str) -> dict | None:
    try:
        r = requests.get(
            BMKG_FORECAST_URL,
            params={"adm4": adm4},
            headers=_HTTP_HEADERS,
            timeout=12,
        )
        if r.status_code == 404:
            return None
        r.raise_for_status()
        parsed = parse_bmkg_forecast_payload(r.json(), adm4)
        return parsed if parsed["harian_list"] else None
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            return None
        log.warning("BMKG HTTP error untuk %s: %s", adm4, exc)
        return None
    except Exception as exc:
        log.warning("Gagal mengambil BMKG untuk %s: %s", adm4, exc)
        return None


def _deg_to_compass(deg) -> str:
    if deg is None:
        return "-"
    dirs = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    idx = round((float(deg) % 360) / 45.0) % 8
    return dirs[idx]


def _resolve_region_label_from_adm4(adm4: str, fallback_label: str = "") -> str:
    if fallback_label and fallback_label.strip():
        return fallback_label.strip()
    prov_code = adm4[:2]
    reg_code = adm4[:5]
    prov_name = _PROV_NAME_BY_CODE.get(prov_code, "")
    try:
        regs = ambil_daftar_wilayah("regencies", prov_code)
        reg = next((r for r in regs if r["code"] == reg_code), None)
        if reg:
            return f"{reg['name']}, {prov_name}".strip(", ")
    except Exception:
        pass
    return prov_name


def _fetch_open_meteo_fallback(
    query_label: str,
    adm4: str,
    coords: tuple[float, float] | None = None,
) -> dict | None:
    lat = lon = None
    place_info = {}
    if coords and coords[0] is not None and coords[1] is not None:
        lat, lon = float(coords[0]), float(coords[1])

    label = _resolve_region_label_from_adm4(adm4, query_label)
    if lat is None or lon is None:
        raw_parts = [p.strip() for p in re.split(r"[,/]+", label) if p.strip()]
        candidates: list[str] = []
        for p in reversed(raw_parts):
            cleaned = re.sub(r"^(desa|kelurahan|kel\.?|kecamatan|kec\.?|kabupaten|kab\.?|kota\s+adm\.?|kota)\s+", "", p, flags=re.I).strip()
            if cleaned and cleaned not in candidates:
                candidates.append(cleaned)
        # Prefer Kabupaten/Kota before Provinsi
        if len(candidates) >= 2:
            candidates = candidates[1:] + [candidates[0]]
        prov_name = _PROV_NAME_BY_CODE.get(adm4[:2], "")
        if prov_name and prov_name not in candidates:
            candidates.append(prov_name)

        for term in candidates:
            try:
                gr = requests.get(
                    OPEN_METEO_GEOCODE_URL,
                    params={"name": term, "count": 3, "language": "id", "countryCode": "ID", "format": "json"},
                    headers=_HTTP_HEADERS,
                    timeout=10,
                )
                gr.raise_for_status()
                results = gr.json().get("results") or []
                if results:
                    place_info = results[0]
                    lat = float(place_info["latitude"])
                    lon = float(place_info["longitude"])
                    break
            except Exception as exc:
                log.warning("Geocode cadangan gagal untuk '%s': %s", term, exc)

    if lat is None or lon is None:
        return None

    try:
        fr = requests.get(
            OPEN_METEO_FORECAST_URL,
            params={
                "latitude": lat,
                "longitude": lon,
                "hourly": "temperature_2m,relative_humidity_2m,precipitation,weathercode,windspeed_10m,winddirection_10m,cloudcover",
                "daily": "weathercode,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,windspeed_10m_max",
                "timezone": "auto",
                "forecast_days": 4,
            },
            headers=_HTTP_HEADERS,
            timeout=15,
        )
        fr.raise_for_status()
        data = fr.json()
    except Exception as exc:
        log.warning("Forecast cadangan Open-Meteo gagal untuk (%s, %s): %s", lat, lon, exc)
        return None

    hourly = data.get("hourly") or {}
    times = hourly.get("time") or []
    temps = hourly.get("temperature_2m") or []
    hums = hourly.get("relative_humidity_2m") or []
    precs = hourly.get("precipitation") or []
    codes = hourly.get("weathercode") or []
    winds = hourly.get("windspeed_10m") or []
    wdirs = hourly.get("winddirection_10m") or []
    clouds = hourly.get("cloudcover") or []

    grouped: dict[str, list[dict]] = {}
    for i, ts in enumerate(times):
        if len(ts) < 16:
            continue
        hour_str = ts[11:13]
        try:
            if int(hour_str) % 3 != 0:
                continue
        except ValueError:
            continue
        date_iso = ts[:10]
        jam = ts[11:16]
        wcode = codes[i] if i < len(codes) else None
        desc, _ = deskripsi_cuaca(wcode)
        tp = _to_float(precs[i] if i < len(precs) else 0.0, 0.0)
        slot = {
            "jam": jam,
            "local_datetime": f"{date_iso} {jam}:00",
            "t": round(_to_float(temps[i] if i < len(temps) else 27.0, 27.0)),
            "hu": round(_to_float(hums[i] if i < len(hums) else 75.0, 75.0)),
            "tp": round(tp, 1),
            "ws": round(_to_float(winds[i] if i < len(winds) else 5.0, 5.0), 1),
            "wd": _deg_to_compass(wdirs[i] if i < len(wdirs) else None),
            "tcc": round(_to_float(clouds[i] if i < len(clouds) else 40.0, 40.0)),
            "vs_text": "> 10 km",
            "weather_desc": desc,
            "risiko_hujan": _risiko_hujan_dari_bmkg(desc, tp),
        }
        grouped.setdefault(date_iso, []).append(slot)

    harian_list = _build_harian_list_from_grouped(grouped)
    if not harian_list:
        return None

    parts = [p.strip() for p in label.split(",") if p.strip()]
    lokasi = {
        "adm1": adm4[:2],
        "adm2": adm4[:5],
        "adm3": adm4[:8],
        "adm4": adm4,
        "provinsi": _PROV_NAME_BY_CODE.get(adm4[:2], place_info.get("admin1", "")),
        "kotkab": parts[-2] if len(parts) >= 2 else (place_info.get("name") or ""),
        "kecamatan": parts[-3] if len(parts) >= 3 else "",
        "desa": parts[0] if parts else (place_info.get("name") or adm4),
        "lat": lat,
        "lon": lon,
        "timezone": data.get("timezone") or "Asia/Jakarta",
    }
    return {
        "lokasi": lokasi,
        "harian_list": harian_list,
        "rekomendasi": rekomendasi_pekerjaan_mingguan(harian_list),
        "sumber": "Open-Meteo (Cadangan wilayah belum terindeks BMKG)",
        "fallback_info": {
            "used": True,
            "mode": "open_meteo_fallback",
            "requested_adm4": adm4,
            "resolved_adm4": adm4,
            "note": (
                "Titik kelurahan/desa ini belum tersedia di server API BMKG "
                "(umumnya wilayah pemekaran baru atau terpencil). "
                "Menampilkan prakiraan cuaca cadangan berbasis koordinat wilayah."
            ),
        },
    }


def ambil_prakiraan_bmkg(
    adm4: str,
    fallback_label: str = "",
    fallback_coords: tuple[float, float] | None = None,
) -> dict:
    """
    Fetch weather forecast for any Indonesian ADM4 code with 4-tier resilience:
      1. Exact ADM4 on BMKG API
      2. Nearest available village/kelurahan within same Kecamatan (adm3) on BMKG API
      3. Legacy Papua DOB prefix mapping or neighboring Kecamatan in same Kab/Kota (adm2) on BMKG API
      4. Coordinate-based Open-Meteo fallback normalized to BMKG schema
    """
    code = (adm4 or "").strip()
    if not _RE_ADM4.fullmatch(code):
        raise ValueError("Kode wilayah ADM4 tidak valid (format harus XX.YY.ZZ.AAAA).")

    cached = _cache_get(_bmkg_forecast_cache, code, _FORECAST_TTL_SEC)
    if cached is not None:
        return cached

    # Tier 1: exact BMKG ADM4
    result = _fetch_bmkg_raw_once(code)
    if result:
        _cache_set(_bmkg_forecast_cache, code, result)
        return result

    # Tier 2: nearest village in the same kecamatan (adm3)
    adm3 = code[:8]
    try:
        sibling_villages = ambil_daftar_wilayah("villages", adm3)
    except Exception:
        sibling_villages = []

    candidates_t2: list[str] = []
    if sibling_villages:
        sample_indices = sorted({0, len(sibling_villages) // 2, len(sibling_villages) - 1})
        for idx in sample_indices:
            cand = sibling_villages[idx]["code"]
            if cand != code and cand not in candidates_t2:
                candidates_t2.append(cand)
        for sv in sibling_villages:
            if len(candidates_t2) >= 4:
                break
            if sv["code"] != code and sv["code"] not in candidates_t2:
                candidates_t2.append(sv["code"])
    for suffix in ("1001", "2001"):
        cand = f"{adm3}.{suffix}"
        if cand != code and cand not in candidates_t2:
            candidates_t2.append(cand)

    for cand in candidates_t2[:4]:
        res = _fetch_bmkg_raw_once(cand)
        if res:
            res["fallback_info"] = {
                "used": True,
                "mode": "bmkg_nearest_village",
                "requested_adm4": code,
                "resolved_adm4": cand,
                "note": (
                    f"Titik {code} belum terindeks di server BMKG; menampilkan data resmi BMKG "
                    f"dari wilayah terdekat dalam kecamatan yang sama ({cand})."
                ),
            }
            _cache_set(_bmkg_forecast_cache, code, res)
            return res

    # Tier 3: Papua DOB legacy prefix (93/94/95 -> 91, 96 -> 92) & neighboring kecamatan in adm2
    adm2 = code[:5]
    candidates_t3: list[str] = []
    legacy_prov = PAPUA_LEGACY_PROV_MAP.get(code[:2])
    if legacy_prov:
        candidates_t3.append(f"{legacy_prov}{code[2:]}")
        candidates_t3.append(f"{legacy_prov}{code[2:8]}.1001")

    try:
        dists = ambil_daftar_wilayah("districts", adm2)
    except Exception:
        dists = []
    for d in dists[:3]:
        if d["code"] == adm3:
            continue
        try:
            vils = ambil_daftar_wilayah("villages", d["code"])
            if vils:
                candidates_t3.append(vils[0]["code"])
        except Exception:
            pass

    for cand in candidates_t3[:4]:
        res = _fetch_bmkg_raw_once(cand)
        if res:
            res["fallback_info"] = {
                "used": True,
                "mode": "bmkg_nearest_district",
                "requested_adm4": code,
                "resolved_adm4": cand,
                "note": (
                    f"Titik {code} belum tersedia di BMKG; menampilkan data resmi BMKG "
                    f"dari kecamatan terdekat dalam kabupaten/kota yang sama ({cand})."
                ),
            }
            _cache_set(_bmkg_forecast_cache, code, res)
            return res

    # Tier 4: Open-Meteo coordinate safety net
    res_om = _fetch_open_meteo_fallback(fallback_label, code, fallback_coords)
    if res_om:
        _cache_set(_bmkg_forecast_cache, code, res_om)
        return res_om

    raise ValueError("Data prakiraan cuaca BMKG maupun layanan cadangan untuk wilayah ini tidak dapat diakses saat ini.")


def parse_bmkg_nowcast_xml(xml_text: str, provinsi: str | None = None) -> list[dict]:
    """Safely parse BMKG Nowcast CAP/RSS XML (with XXE guard) and prioritize matching province."""
    if not xml_text:
        return []
    upper_head = xml_text[:2048].upper()
    if "<!DOCTYPE" in upper_head or "<!ENTITY" in upper_head:
        log.warning("Menolak payload XML Nowcast BMKG yang mengandung DOCTYPE/ENTITY.")
        return []

    root = ET.fromstring(xml_text)
    alerts: list[dict] = []
    prov_norm = (provinsi or "").strip().lower()
    prov_tokens = [t for t in re.split(r"\s+", prov_norm) if len(t) > 2]

    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        desc = (item.findtext("description") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        if not title and not desc:
            continue
        combined = f"{title} {desc}".lower()
        is_match = False
        if prov_norm:
            if prov_norm in combined:
                is_match = True
            elif prov_tokens and all(tok in combined for tok in prov_tokens):
                is_match = True
        alerts.append({
            "title": title,
            "description": desc,
            "link": link,
            "pub_date": pub_date,
            "is_match": is_match,
        })

    alerts.sort(key=lambda a: (0 if a["is_match"] else 1))
    return alerts


def ambil_peringatan_dini_bmkg(provinsi: str | None = None) -> list[dict]:
    """Fetch active BMKG Nowcast early warnings across Indonesia (fail-safe)."""
    raw_alerts = _cache_get(_bmkg_nowcast_cache, "id", _NOWCAST_TTL_SEC)
    if raw_alerts is None:
        try:
            r = requests.get(BMKG_NOWCAST_RSS_URL, headers=_HTTP_HEADERS, timeout=10)
            r.raise_for_status()
            raw_alerts = parse_bmkg_nowcast_xml(r.text, provinsi=None)
            _cache_set(_bmkg_nowcast_cache, "id", raw_alerts)
        except Exception as exc:
            log.warning("Gagal mengambil peringatan dini Nowcast BMKG: %s", exc)
            return []

    prov_norm = (provinsi or "").strip().lower()
    prov_tokens = [t for t in re.split(r"\s+", prov_norm) if len(t) > 2]
    enriched: list[dict] = []
    for a in raw_alerts:
        combined = f"{a['title']} {a['description']}".lower()
        is_match = False
        if prov_norm:
            if prov_norm in combined or (prov_tokens and all(tok in combined for tok in prov_tokens)):
                is_match = True
        enriched.append({**a, "is_match": is_match})

    enriched.sort(key=lambda a: (0 if a["is_match"] else 1))
    return enriched


def rekomendasi_pekerjaan_mingguan(harian_list: list[dict]) -> list[dict]:
    pekerjaan_dalam = [
        "Pekerjaan Finishing (cat, keramik, plafon)",
        "Pekerjaan MEP / Instalasi listrik & plumbing",
        "Pekerjaan Interior / Partisi dalam",
        "Pekerjaan Kusen & Pintu",
        "Pekerjaan Pengecatan dalam",
    ]
    pekerjaan_luar = [
        "Pengecoran struktur (kolom/balok/plat)",
        "Pekerjaan Galian tanah",
        "Pekerjaan Pondasi & Sloof",
        "Pekerjaan Pasangan bata & plester",
        "Pekerjaan Atap & Rangka Baja",
        "Pekerjaan Jalan / Paving",
    ]
    minggu_list = []
    hari_ke = [d for d in harian_list if d.get("idx", 0) != 0]
    for i in range(0, len(hari_ke), 7):
        grup = hari_ke[i: i + 7]
        if not grup:
            break
        hujan_avg = sum(g["hujan"] for g in grup) / len(grup)
        tmax_avg = sum(g["tmax"] for g in grup) / len(grup)
        ws_peak = max(g.get("ws_max", 0) for g in grup)
        tp_sum = round(sum(g.get("tp_total", 0) for g in grup), 1)
        rekomendasi = []
        if hujan_avg >= 60 or tp_sum >= 35:
            rekomendasi.append({
                "jenis": "DALAM",
                "pekerjaan": pekerjaan_dalam[:4],
                "catatan": "Risiko hujan tinggi — prioritaskan pekerjaan dalam ruangan & lindungi material (semen/besi).",
            })
            rekomendasi.append({
                "jenis": "LUAR",
                "pekerjaan": pekerjaan_luar[:2],
                "catatan": "Tunda pengecoran terbuka saat hujan; siapkan terpal & pompa drainase galian.",
            })
        elif hujan_avg >= 35:
            rekomendasi.append({
                "jenis": "DALAM",
                "pekerjaan": pekerjaan_dalam[:3],
                "catatan": "Peluang hujan sedang — siapkan pekerjaan dalam sebagai cadangan.",
            })
            rekomendasi.append({
                "jenis": "LUAR",
                "pekerjaan": pekerjaan_luar[:4],
                "catatan": "Pekerjaan luar dapat dilanjutkan pada jendela jam cerah BMKG.",
            })
        else:
            rekomendasi.append({
                "jenis": "LUAR",
                "pekerjaan": pekerjaan_luar,
                "catatan": "Cuaca relatif kondusif — pengecoran, galian, dan pekerjaan luar dapat dijadwalkan optimal.",
            })
            rekomendasi.append({
                "jenis": "DALAM",
                "pekerjaan": pekerjaan_dalam[:2],
                "catatan": "Pekerjaan dalam tetap berjalan paralel sesuai jadwal.",
            })
        if ws_peak >= 30:
            rekomendasi.append({
                "jenis": "K3",
                "pekerjaan": [
                    "Periksa keamanan perancah (scaffolding) dan terpal",
                    "Batasi pekerjaan ketinggian / atap / tower crane saat hembusan >= 30 km/jam",
                ],
                "catatan": f"Waspada angin kencang hingga {ws_peak} km/jam pada periode ini.",
            })
        minggu_list.append({
            "label": "Periode Prakiraan BMKG" if len(hari_ke) <= 7 else f"Minggu {i // 7 + 1}",
            "mulai": grup[0]["tanggal_pendek"],
            "akhir": grup[-1]["tanggal_pendek"],
            "hujan_avg": round(hujan_avg),
            "tmax_avg": round(tmax_avg),
            "ws_peak": ws_peak,
            "tp_sum": tp_sum,
            "rekomendasi": rekomendasi,
        })
    return minggu_list
