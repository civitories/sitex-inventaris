import math
from markupsafe import escape as html_escape

from sitex.constants import (
    BERAT_BESI_STANDAR,
    KOEFISIEN_BATA,
    KOEFISIEN_BETON,
    PANJANG_STANDAR_BESI,
)


def _f(name, label, unit="", default="", step="any"):
    return {"name": name, "label": label, "unit": unit, "default": default, "step": step}


def _r(label, value, unit=""):
    return {"label": label, "value": value, "unit": unit}


def _out(results, breakdown, asumsi=None, detail_tulangan=None):
    return {
        "results": results,
        "breakdown": breakdown,
        "asumsi": asumsi or [],
        "detail_tulangan": detail_tulangan,
    }


def berat_besi_per_m(diameter_mm: float) -> float:
    d = float(diameter_mm)
    if int(d) in BERAT_BESI_STANDAR and abs(d - int(d)) < 0.01:
        return BERAT_BESI_STANDAR[int(d)]
    return 0.00617 * d * d


def cutting_stock(potongan_list, panjang_batang=PANJANG_STANDAR_BESI):
    items = []
    for p in potongan_list:
        for _ in range(int(p["jumlah"])):
            items.append({"label": p["label"], "panjang": float(p["panjang"])})
    items.sort(key=lambda x: -x["panjang"])
    batang = []
    for it in items:
        for b in batang:
            if b["sisa"] >= it["panjang"] - 1e-9:
                b["isi"].append(it)
                b["sisa"] -= it["panjang"]
                break
        else:
            batang.append({"isi": [it], "sisa": panjang_batang - it["panjang"]})
    total_panjang = sum(it["panjang"] for it in items)
    total_tersedia = len(batang) * panjang_batang
    sisa_persen = (1 - total_panjang / total_tersedia) * 100 if total_tersedia > 0 else 0
    detail = []
    for i, b in enumerate(batang, 1):
        panjang_terpakai = panjang_batang - b["sisa"]
        detail.append({
            "batang": i,
            "terpakai": round(panjang_terpakai, 2),
            "sisa": round(b["sisa"], 2),
            "potongan": [f"{p['label']} ({p['panjang']:.2f}m)" for p in b["isi"]],
        })
    return len(batang), round(sisa_persen, 2), detail


def kebutuhan_material_beton(volume_m3: float, mutu: str = "K-225") -> dict:
    if mutu not in KOEFISIEN_BETON:
        mutu = "K-225"
    semen, pasir, kerikil, air = KOEFISIEN_BETON[mutu]
    asumsi = [
        f"Mutu beton: {mutu}",
        f"Koefisien per m³: semen {semen} sak, pasir {pasir} m³, kerikil {kerikil} m³, air {air} L",
        "Sumber: pendekatan AHSP Permen PUPR No. 28/2016",
        "Belum termasuk waste (tambahkan 5–10% sesuai kondisi lapangan)",
    ]
    return {
        "semen_sak": round(semen * volume_m3, 2),
        "pasir_m3": round(pasir * volume_m3, 3),
        "kerikil_m3": round(kerikil * volume_m3, 3),
        "air_liter": round(air * volume_m3, 1),
        "asumsi": asumsi,
    }


# ============================================================
#  SKETSA SVG (XSS-SAFE)
# ============================================================
SVG_STROKE = "#F27824"
SVG_DIM = "#36BDB0"
SVG_TEXT = "#F4EAD2"
SVG_REBAR = "#F2B63D"
SVG_FILL = "rgba(54,189,176,0.16)"
DOT_R_MAIN = 4.5


def _svg(inner: str, viewbox: str = "0 0 520 340") -> str:
    disclaimer = (
        '<text x="260" y="332" fill="#C2BCE0" font-size="9" text-anchor="middle" '
        'font-style="italic">Sketsa skematik, bukan gambar kerja/shop drawing.</text>'
    )
    return (
        f'<svg viewBox="{viewbox}" xmlns="http://www.w3.org/2000/svg" '
        f'style="width:100%;height:auto;display:block;background:#12122E;border:2px solid #523B92;border-radius:3px;">'
        f"{inner}{disclaimer}</svg>"
    )


def _dot(cx, cy, r=DOT_R_MAIN, fill=SVG_REBAR):
    return f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r}" fill="{fill}" stroke="#8B6914" stroke-width="1"/>'


def _spread(cnt, x1, x2):
    if cnt <= 1:
        return [(x1 + x2) / 2]
    return [x1 + i * (x2 - x1) / (cnt - 1) for i in range(cnt)]


def _distribusi_tulangan_keliling(n, x0, y0, w, h):
    if n <= 0:
        return []
    pts = [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)]
    if n <= 4:
        return pts[:n]
    sisa = n - 4
    per_sisi = [sisa // 4] * 4
    for i in range(sisa % 4):
        per_sisi[i] += 1
    for i in range(per_sisi[0]):
        t = (i + 1) / (per_sisi[0] + 1)
        pts.append((x0 + w * t, y0))
    for i in range(per_sisi[1]):
        t = (i + 1) / (per_sisi[1] + 1)
        pts.append((x0 + w, y0 + h * t))
    for i in range(per_sisi[2]):
        t = (i + 1) / (per_sisi[2] + 1)
        pts.append((x0 + w - w * t, y0 + h))
    for i in range(per_sisi[3]):
        t = (i + 1) / (per_sisi[3] + 1)
        pts.append((x0, y0 + h - h * t))
    return pts


def sketsa_kolom(d):
    L = max(1.0, float(d.get("lebar", 30)))
    T = max(1.0, float(d.get("tebal", 30)))
    H = max(0.5, float(d.get("tinggi", 3.5)))
    n_utama = int(d.get("jumlah_tulangan_utama", 8))
    d_utama = float(d.get("diameter_utama", 16))
    d_seng = float(d.get("diameter_sengkang", 8))
    jarak_s = max(1.0, float(d.get("jarak_sengkang", 15)))
    selimut = float(d.get("selimut", 4))

    scale_p = 130 / max(L, T)
    wp, hp = L * scale_p, T * scale_p
    x0p, y0p = 60, 100
    pts = _distribusi_tulangan_keliling(
        n_utama,
        x0p + selimut * scale_p,
        y0p + selimut * scale_p,
        max(10.0, wp - 2 * selimut * scale_p),
        max(10.0, hp - 2 * selimut * scale_p),
    )
    rebar = "".join(_dot(px, py) for px, py in pts)
    seng = (
        f'<rect x="{x0p + selimut * scale_p:.1f}" y="{y0p + selimut * scale_p:.1f}" '
        f'width="{max(10.0, wp - 2 * selimut * scale_p):.1f}" height="{max(10.0, hp - 2 * selimut * scale_p):.1f}" '
        f'fill="none" stroke="{SVG_REBAR}" stroke-width="1.5"/>'
    )
    scale_h = 200 / max(H, 1)
    wh, hh = wp, H * scale_h
    x0h, y0h = 320, 100
    n_seng_vis = min(int(H * 100 / jarak_s), 14)
    seng_lines = "".join(
        f'<line x1="{x0h:.1f}" y1="{y0h + i * hh / max(n_seng_vis, 1):.1f}" '
        f'x2="{x0h + wh:.1f}" y2="{y0h + i * hh / max(n_seng_vis, 1):.1f}" '
        f'stroke="{SVG_REBAR}" stroke-width="0.7" stroke-dasharray="2,2"/>'
        for i in range(n_seng_vis + 1)
    )
    tul_v = "".join(
        f'<line x1="{xo:.1f}" y1="{y0h}" x2="{xo:.1f}" y2="{y0h + hh:.1f}" '
        f'stroke="{SVG_REBAR}" stroke-width="3"/>'
        for xo in [x0h + selimut * scale_p, x0h + wh / 2, x0h + wh - selimut * scale_p]
    )
    inner = f"""
    <text x="260" y="22" fill="{SVG_STROKE}" font-size="14" font-weight="700" text-anchor="middle">SKETSA KOLOM — Tampak Depan &amp; Potongan</text>
    <text x="{x0p + wp / 2:.0f}" y="70" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">POTONGAN A-A</text>
    <rect x="{x0p}" y="{y0p}" width="{wp:.1f}" height="{hp:.1f}" fill="{SVG_FILL}" stroke="{SVG_STROKE}" stroke-width="2.5"/>
    {seng}{rebar}
    <line x1="{x0p}" y1="{y0p + hp + 22:.1f}" x2="{x0p + wp:.1f}" y2="{y0p + hp + 22:.1f}" stroke="{SVG_DIM}" stroke-width="1"/>
    <text x="{x0p + wp / 2:.0f}" y="{y0p + hp + 38:.0f}" fill="{SVG_DIM}" font-size="11" text-anchor="middle">b = {L:g} cm</text>
    <line x1="{x0p - 14}" y1="{y0p}" x2="{x0p - 14}" y2="{y0p + hp:.1f}" stroke="{SVG_DIM}" stroke-width="1"/>
    <text x="{x0p - 18}" y="{y0p + hp / 2:.0f}" fill="{SVG_DIM}" font-size="11" text-anchor="end">h = {T:g} cm</text>
    <text x="{x0h + wh / 2:.0f}" y="70" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">TAMPAK DEPAN</text>
    <rect x="{x0h}" y="{y0h}" width="{wh:.1f}" height="{hh:.1f}" fill="{SVG_FILL}" stroke="{SVG_STROKE}" stroke-width="2.5"/>
    {tul_v}{seng_lines}
    <line x1="{x0h + wh + 20:.1f}" y1="{y0h}" x2="{x0h + wh + 20:.1f}" y2="{y0h + hh:.1f}" stroke="{SVG_DIM}" stroke-width="1"/>
    <text x="{x0h + wh + 24:.0f}" y="{y0h + hh / 2:.0f}" fill="{SVG_DIM}" font-size="11">H = {H:g} m</text>
    <g transform="translate(20, 300)">
        <text x="0" y="0" fill="{SVG_TEXT}" font-size="11" font-weight="700">KETERANGAN TULANGAN:</text>
        <text x="0" y="18" fill="{SVG_TEXT}" font-size="10">• Tulangan utama: {n_utama}D{d_utama:g}</text>
        <text x="180" y="18" fill="{SVG_TEXT}" font-size="10">• Sengkang: Ø{d_seng:g} - jarak {jarak_s:g} cm</text>
        <text x="380" y="18" fill="{SVG_TEXT}" font-size="10">• Selimut: {selimut:g} cm</text>
    </g>
    """
    return _svg(inner)


def sketsa_balok(d):
    L = max(1.0, float(d.get("lebar", 20)))
    T = max(1.0, float(d.get("tinggi", 40)))
    P = max(0.5, float(d.get("panjang", 4)))
    n_utama = int(d.get("jumlah_tulangan_utama", 4))
    d_utama = float(d.get("diameter_utama", 16))
    d_seng = float(d.get("diameter_sengkang", 8))
    jarak_s = max(1.0, float(d.get("jarak_sengkang", 15)))
    selimut = float(d.get("selimut", 4))

    scale_p = 120 / max(L, T)
    wp, hp = L * scale_p, T * scale_p
    x0p, y0p = 60, 100
    n_atas = max(2, n_utama // 2)
    n_bawah = max(2, n_utama - n_atas)
    x_atas = _spread(n_atas, x0p + selimut * scale_p, x0p + wp - selimut * scale_p)
    x_bawah = _spread(n_bawah, x0p + selimut * scale_p, x0p + wp - selimut * scale_p)
    circles = "".join(_dot(x, y0p + selimut * scale_p) for x in x_atas) + "".join(
        _dot(x, y0p + hp - selimut * scale_p) for x in x_bawah
    )
    seng = (
        f'<rect x="{x0p + selimut * scale_p:.1f}" y="{y0p + selimut * scale_p:.1f}" '
        f'width="{max(8.0, wp - 2 * selimut * scale_p):.1f}" height="{max(8.0, hp - 2 * selimut * scale_p):.1f}" '
        f'fill="none" stroke="{SVG_REBAR}" stroke-width="1.5"/>'
    )
    scale_l = 220 / max(P, 1)
    wl, hl = P * scale_l, hp
    x0l, y0l = 300, 100
    n_s = min(int(P * 100 / jarak_s), 22)
    seng_v = "".join(
        f'<line x1="{x0l + i * wl / max(n_s, 1):.1f}" y1="{y0l}" x2="{x0l + i * wl / max(n_s, 1):.1f}" '
        f'y2="{y0l + hl:.1f}" stroke="{SVG_REBAR}" stroke-width="0.7"/>'
        for i in range(n_s + 1)
    )
    tul_h = "".join(
        f'<line x1="{x0l}" y1="{yo:.1f}" x2="{x0l + wl:.1f}" y2="{yo:.1f}" stroke="{SVG_REBAR}" stroke-width="3"/>'
        for yo in [y0l + selimut * scale_p, y0l + hl - selimut * scale_p]
    )
    inner = f"""
    <text x="260" y="22" fill="{SVG_STROKE}" font-size="14" font-weight="700" text-anchor="middle">SKETSA BALOK</text>
    <text x="{x0p + wp / 2:.0f}" y="80" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">POTONGAN</text>
    <rect x="{x0p}" y="{y0p}" width="{wp:.1f}" height="{hp:.1f}" fill="{SVG_FILL}" stroke="{SVG_STROKE}" stroke-width="2.5"/>
    {seng}{circles}
    <line x1="{x0p}" y1="{y0p + hp + 22:.1f}" x2="{x0p + wp:.1f}" y2="{y0p + hp + 22:.1f}" stroke="{SVG_DIM}" stroke-width="1"/>
    <text x="{x0p + wp / 2:.0f}" y="{y0p + hp + 38:.0f}" fill="{SVG_DIM}" font-size="11" text-anchor="middle">b = {L:g} cm</text>
    <text x="{x0l + wl / 2:.0f}" y="80" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">TAMPAK SAMPING</text>
    <rect x="{x0l}" y="{y0l}" width="{wl:.1f}" height="{hl:.1f}" fill="{SVG_FILL}" stroke="{SVG_STROKE}" stroke-width="2.5"/>
    {tul_h}{seng_v}
    <line x1="{x0l}" y1="{y0l + hl + 22:.1f}" x2="{x0l + wl:.1f}" y2="{y0l + hl + 22:.1f}" stroke="{SVG_DIM}" stroke-width="1"/>
    <text x="{x0l + wl / 2:.0f}" y="{y0l + hl + 38:.0f}" fill="{SVG_DIM}" font-size="11" text-anchor="middle">L = {P:g} m</text>
    <g transform="translate(20, 300)">
        <text x="0" y="0" fill="{SVG_TEXT}" font-size="11" font-weight="700">KETERANGAN:</text>
        <text x="0" y="18" fill="{SVG_TEXT}" font-size="10">• Tulangan atas: {n_atas}D{d_utama:g}</text>
        <text x="180" y="18" fill="{SVG_TEXT}" font-size="10">• Tulangan bawah: {n_bawah}D{d_utama:g}</text>
        <text x="380" y="18" fill="{SVG_TEXT}" font-size="10">• Sengkang: Ø{d_seng:g}-{jarak_s:g}</text>
    </g>
    """
    return _svg(inner)


def sketsa_plat(d):
    P = max(0.5, float(d.get("panjang", 10)))
    L = max(0.5, float(d.get("lebar", 8)))
    T = max(1.0, float(d.get("tebal", 12)))
    arah_raw = str(d.get("arah", "1"))
    arah = "2" if arah_raw == "2" else "1"
    d_tul = float(d.get("diameter_tulangan", 10))
    jarak = max(1.0, float(d.get("jarak_tulangan", 15)))

    scale = 200 / max(P, L)
    wp, hp = P * scale, L * scale
    x0, y0 = 40, 95
    n_x = min(int(L * 100 / jarak), 22)
    tul_x = "".join(
        f'<line x1="{x0 + i * wp / max(n_x, 1):.1f}" y1="{y0}" x2="{x0 + i * wp / max(n_x, 1):.1f}" '
        f'y2="{y0 + hp:.1f}" stroke="{SVG_REBAR}" stroke-width="1" opacity="0.7"/>'
        for i in range(n_x + 1)
    )
    tul_y = ""
    if arah == "2":
        n_y = min(int(P * 100 / jarak), 22)
        tul_y = "".join(
            f'<line x1="{x0}" y1="{y0 + i * hp / max(n_y, 1):.1f}" x2="{x0 + wp:.1f}" '
            f'y2="{y0 + i * hp / max(n_y, 1):.1f}" stroke="{SVG_REBAR}" stroke-width="1" opacity="0.7"/>'
            for i in range(n_y + 1)
        )
    x0s, y0s, ws = 320, 110, 160
    t_px = max(10, T * 4)
    tul_bawah = f'<line x1="{x0s}" y1="{y0s + t_px - 8:.1f}" x2="{x0s + ws}" y2="{y0s + t_px - 8:.1f}" stroke="{SVG_REBAR}" stroke-width="2.5"/>'
    tul_atas = (
        f'<line x1="{x0s}" y1="{y0s + 8}" x2="{x0s + ws}" y2="{y0s + 8}" stroke="{SVG_REBAR}" stroke-width="2.5"/>'
        if arah == "2"
        else ""
    )
    inner = f"""
    <text x="260" y="22" fill="{SVG_STROKE}" font-size="14" font-weight="700" text-anchor="middle">SKETSA PLAT LANTAI — {html_escape(arah)} Arah</text>
    <text x="{x0 + wp / 2:.0f}" y="80" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">TAMPAK ATAS</text>
    <rect x="{x0}" y="{y0}" width="{wp:.1f}" height="{hp:.1f}" fill="{SVG_FILL}" stroke="{SVG_STROKE}" stroke-width="2"/>
    {tul_x}{tul_y}
    <line x1="{x0}" y1="{y0 + hp + 20:.1f}" x2="{x0 + wp:.1f}" y2="{y0 + hp + 20:.1f}" stroke="{SVG_DIM}" stroke-width="1"/>
    <text x="{x0 + wp / 2:.0f}" y="{y0 + hp + 36:.0f}" fill="{SVG_DIM}" font-size="11" text-anchor="middle">P = {P:g} m</text>
    <line x1="{x0 - 12}" y1="{y0}" x2="{x0 - 12}" y2="{y0 + hp:.1f}" stroke="{SVG_DIM}" stroke-width="1"/>
    <text x="{x0 - 16}" y="{y0 + hp / 2:.0f}" fill="{SVG_DIM}" font-size="11" text-anchor="end">L = {L:g} m</text>
    <text x="{x0s + ws / 2:.0f}" y="80" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">POTONGAN</text>
    <rect x="{x0s}" y="{y0s}" width="{ws}" height="{t_px:.1f}" fill="{SVG_FILL}" stroke="{SVG_STROKE}" stroke-width="2"/>
    {tul_bawah}{tul_atas}
    <text x="{x0s + ws + 24:.0f}" y="{y0s + t_px / 2:.0f}" fill="{SVG_DIM}" font-size="11">t = {T:g} cm</text>
    <g transform="translate(20, 300)">
        <text x="0" y="0" fill="{SVG_TEXT}" font-size="11" font-weight="700">KETERANGAN:</text>
        <text x="0" y="18" fill="{SVG_TEXT}" font-size="10">• Tulangan: D{d_tul:g} — jarak {jarak:g} cm</text>
    </g>
    """
    return _svg(inner)


def sketsa_sloof(d):
    L = max(1.0, float(d.get("lebar", 20)))
    T = max(1.0, float(d.get("tinggi", 25)))
    P = max(1.0, float(d.get("panjang", 40)))
    n = int(d.get("jumlah_tulangan_utama", 4))
    d_u = float(d.get("diameter_utama", 12))
    d_s = float(d.get("diameter_sengkang", 8))
    jarak = max(1.0, float(d.get("jarak_sengkang", 20)))
    selimut = float(d.get("selimut", 3))

    scale_p = 110 / max(L, T)
    wp, hp = L * scale_p, T * scale_p
    x0p, y0p = 60, 100
    n_atas = max(2, n // 2)
    n_bawah = max(2, n - n_atas)
    x_atas = _spread(n_atas, x0p + selimut * scale_p, x0p + wp - selimut * scale_p)
    x_bawah = _spread(n_bawah, x0p + selimut * scale_p, x0p + wp - selimut * scale_p)
    circles = "".join(_dot(x, y0p + selimut * scale_p) for x in x_atas) + "".join(
        _dot(x, y0p + hp - selimut * scale_p) for x in x_bawah
    )
    seng = (
        f'<rect x="{x0p + selimut * scale_p:.1f}" y="{y0p + selimut * scale_p:.1f}" '
        f'width="{max(8.0, wp - 2 * selimut * scale_p):.1f}" height="{max(8.0, hp - 2 * selimut * scale_p):.1f}" '
        f'fill="none" stroke="{SVG_REBAR}" stroke-width="1.5"/>'
    )
    scale_l = 260 / max(P, 1)
    wl, x0l, y0l, hl = P * scale_l, 240, 100, hp
    n_s = min(int(P * 100 / jarak), 28)
    seng_v = "".join(
        f'<line x1="{x0l + i * wl / max(n_s, 1):.1f}" y1="{y0l}" x2="{x0l + i * wl / max(n_s, 1):.1f}" '
        f'y2="{y0l + hl:.1f}" stroke="{SVG_REBAR}" stroke-width="0.7"/>'
        for i in range(n_s + 1)
    )
    tul_h = "".join(
        f'<line x1="{x0l}" y1="{yo:.1f}" x2="{x0l + wl:.1f}" y2="{yo:.1f}" stroke="{SVG_REBAR}" stroke-width="2.5"/>'
        for yo in [y0l + selimut * scale_p, y0l + hl - selimut * scale_p]
    )
    inner = f"""
    <text x="260" y="22" fill="{SVG_STROKE}" font-size="14" font-weight="700" text-anchor="middle">SKETSA SLOOF</text>
    <text x="{x0p + wp / 2:.0f}" y="80" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">POTONGAN</text>
    <rect x="{x0p}" y="{y0p}" width="{wp:.1f}" height="{hp:.1f}" fill="{SVG_FILL}" stroke="{SVG_STROKE}" stroke-width="2.5"/>
    {seng}{circles}
    <text x="{x0l + wl / 2:.0f}" y="80" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">TAMPAK SAMPING</text>
    <rect x="{x0l}" y="{y0l}" width="{wl:.1f}" height="{hl:.1f}" fill="{SVG_FILL}" stroke="{SVG_STROKE}" stroke-width="2.5"/>
    {tul_h}{seng_v}
    <g transform="translate(20, 300)">
        <text x="0" y="0" fill="{SVG_TEXT}" font-size="11" font-weight="700">KETERANGAN:</text>
        <text x="0" y="18" fill="{SVG_TEXT}" font-size="10">• Tulangan atas: {n_atas}D{d_u:g}</text>
        <text x="180" y="18" fill="{SVG_TEXT}" font-size="10">• Tulangan bawah: {n_bawah}D{d_u:g}</text>
        <text x="380" y="18" fill="{SVG_TEXT}" font-size="10">• Sengkang: Ø{d_s:g}-{jarak:g}</text>
    </g>
    """
    return _svg(inner)


def sketsa_besi(d):
    dia = float(d.get("diameter", 12))
    jml = int(d.get("jumlah_batang", 20))
    pj = float(d.get("panjang_batang", 4))
    inner = f"""
    <text x="260" y="22" fill="{SVG_STROKE}" font-size="14" font-weight="700" text-anchor="middle">SKETSA DETAIL BESI TULANGAN</text>
    <text x="260" y="70" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">PENAMPANG</text>
    {_dot(260, 130)}
    <line x1="310" y1="130" x2="360" y2="130" stroke="{SVG_DIM}" stroke-width="1"/>
    <text x="365" y="134" fill="{SVG_DIM}" font-size="11">Ø {dia:g} mm</text>
    <text x="260" y="210" fill="{SVG_TEXT}" font-size="12" text-anchor="middle" font-weight="600">TAMPAK SAMPING</text>
    <rect x="120" y="230" width="280" height="14" fill="{SVG_REBAR}" stroke="#78350F"/>
    <line x1="120" y1="265" x2="400" y2="265" stroke="{SVG_DIM}" stroke-width="1"/>
    <text x="260" y="280" fill="{SVG_DIM}" font-size="11" text-anchor="middle">Panjang = {pj:g} m per batang</text>
    <g transform="translate(20, 305)">
        <text x="0" y="0" fill="{SVG_TEXT}" font-size="11" font-weight="700">JUMLAH: {jml} batang</text>
    </g>
    """
    return _svg(inner)


SKETSA_MAP = {
    "kolom": sketsa_kolom,
    "balok": sketsa_balok,
    "plat": sketsa_plat,
    "sloof": sketsa_sloof,
    "besi": sketsa_besi,
}


# ============================================================
#  KALKULATOR TEKNIK
# ============================================================
def _detail_tulangan(diameter, panjang, jumlah, label="Tulangan", catatan=""):
    total_panjang = panjang * jumlah
    berat = total_panjang * berat_besi_per_m(diameter)
    return {
        "label": label,
        "diameter": diameter,
        "panjang_per_batang": round(panjang, 2),
        "jumlah": jumlah,
        "total_panjang": round(total_panjang, 2),
        "berat": round(berat, 2),
        "catatan": catatan,
    }


def _hitung_sengkang_keliling(lebar_m, tinggi_m, selimut_m, diameter_sengkang_m, kait_per_ujung_d=6.0):
    keliling = 2 * (max(0.02, lebar_m - 2 * selimut_m) + max(0.02, tinggi_m - 2 * selimut_m))
    kait = max(0.06, kait_per_ujung_d * diameter_sengkang_m) * 2
    return keliling + kait


def hitung_kolom(d):
    lebar, tebal, tinggi = d["lebar"] / 100, d["tebal"] / 100, d["tinggi"]
    jumlah = int(d.get("jumlah", 1))
    selimut = d["selimut"] / 100
    d_utama, d_seng = float(d["diameter_utama"]), float(d["diameter_sengkang"])
    jarak_s = float(d["jarak_sengkang"]) / 100
    n_utama = int(d["jumlah_tulangan_utama"])
    ld = float(d.get("panjang_lewatan", 40)) * d_utama / 1000.0
    n_sambung = int(d.get("jumlah_sambungan", 0))
    stek_pondasi = float(d.get("stek_pondasi", 40)) * d_utama / 1000.0
    luas_penampang = lebar * tebal
    volume_beton = luas_penampang * tinggi * jumlah
    luas_bekisting = 2 * (lebar + tebal) * tinggi * jumlah
    keliling_sengkang = _hitung_sengkang_keliling(lebar, tebal, selimut, d_seng / 1000.0)
    jumlah_sengkang = math.ceil(tinggi / jarak_s) + 1
    panjang_utama_per_kolom = tinggi + n_sambung * ld + stek_pondasi
    detail = [
        _detail_tulangan(d_utama, panjang_utama_per_kolom, n_utama * jumlah, "Tulangan Utama", f"termasuk {n_sambung} lap splice (40d) + stek pondasi"),
        _detail_tulangan(d_seng, keliling_sengkang, jumlah_sengkang * jumlah, "Sengkang/Begel", "termasuk kait 135° (6d per ujung)"),
    ]
    total_besi = sum(x["berat"] for x in detail)
    mutu = d.get("mutu_beton", "K-225")
    mat = kebutuhan_material_beton(volume_beton, mutu)
    results = [
        _r("Luas penampang kolom", round(luas_penampang, 4), "m²"),
        _r("Volume beton total", round(volume_beton, 3), "m³"),
        _r("Luas bekisting total", round(luas_bekisting, 3), "m²"),
        _r("Jumlah sengkang per kolom", jumlah_sengkang, "buah"),
        _r("Panjang tulangan utama/kolom", round(panjang_utama_per_kolom, 2), "m"),
        _r("Total kebutuhan besi", round(total_besi, 2), "kg"),
        _r("Semen (estimasi)", mat["semen_sak"], "sak 50 kg"),
        _r("Pasir (estimasi)", mat["pasir_m3"], "m³"),
        _r("Kerikil (estimasi)", mat["kerikil_m3"], "m³"),
        _r("Air (estimasi)", mat["air_liter"], "liter"),
    ]
    asumsi = [
        f"Mutu beton: {mutu}",
        f"Selimut beton: {d['selimut']:g} cm",
        "Kait sengkang: 6d per ujung (min 6 cm)",
        f"Panjang lewatan (lap splice): {d.get('panjang_lewatan', 40)}d = {ld:.3f} m",
        f"Stek ke pondasi: {d.get('stek_pondasi', 40)}d = {stek_pondasi:.3f} m",
        "Berat besi: 0.00617·d² (kg/m), dicek terhadap tabel SNI 2052:2017",
        "Jumlah sengkang: ceil(L/s) + 1",
    ] + mat["asumsi"]
    return _out(results, [], asumsi, detail)


def hitung_balok(d):
    lebar, tinggi, panjang = d["lebar"] / 100, d["tinggi"] / 100, d["panjang"]
    jumlah = int(d.get("jumlah", 1))
    selimut = d["selimut"] / 100
    d_utama, d_seng = float(d["diameter_utama"]), float(d["diameter_sengkang"])
    jarak_s = float(d["jarak_sengkang"]) / 100
    n_utama = int(d["jumlah_tulangan_utama"])
    ld = float(d.get("panjang_lewatan", 40)) * d_utama / 1000.0
    n_sambung = int(d.get("jumlah_sambungan", 0))
    volume_beton = lebar * tinggi * panjang * jumlah
    luas_bekisting = (2 * tinggi + lebar) * panjang * jumlah
    keliling_sengkang = _hitung_sengkang_keliling(lebar, tinggi, selimut, d_seng / 1000.0)
    jumlah_sengkang = math.ceil(panjang / jarak_s) + 1
    panjang_utama_per_balok = panjang + n_sambung * ld
    detail = [
        _detail_tulangan(d_utama, panjang_utama_per_balok, n_utama * jumlah, "Tulangan Utama", f"termasuk {n_sambung} lap splice (40d)"),
        _detail_tulangan(d_seng, keliling_sengkang, jumlah_sengkang * jumlah, "Sengkang/Begel", "termasuk kait 135° (6d per ujung)"),
    ]
    total_besi = sum(x["berat"] for x in detail)
    mutu = d.get("mutu_beton", "K-225")
    mat = kebutuhan_material_beton(volume_beton, mutu)
    results = [
        _r("Volume beton balok", round(volume_beton, 3), "m³"),
        _r("Luas bekisting", round(luas_bekisting, 3), "m²"),
        _r("Jumlah sengkang per balok", jumlah_sengkang, "buah"),
        _r("Total kebutuhan besi", round(total_besi, 2), "kg"),
        _r("Semen (estimasi)", mat["semen_sak"], "sak 50 kg"),
        _r("Pasir (estimasi)", mat["pasir_m3"], "m³"),
        _r("Kerikil (estimasi)", mat["kerikil_m3"], "m³"),
        _r("Air (estimasi)", mat["air_liter"], "liter"),
    ]
    asumsi = [
        f"Mutu beton: {mutu}",
        f"Selimut beton: {d['selimut']:g} cm",
        "Kait sengkang: 6d per ujung (min 6 cm)",
        f"Panjang lewatan: {d.get('panjang_lewatan', 40)}d = {ld:.3f} m",
        "Berat besi: 0.00617·d² (kg/m)",
    ] + mat["asumsi"]
    return _out(results, [], asumsi, detail)


def hitung_plat(d):
    panjang, lebar, tebal = d["panjang"], d["lebar"], d["tebal"] / 100
    arah = str(d.get("arah", "1"))
    luas = panjang * lebar
    volume = luas * tebal
    diameter = float(d["diameter_tulangan"])
    jarak_m = float(d["jarak_tulangan"]) / 100.0
    waste = float(d.get("waste", 5)) / 100.0
    detail = []
    luas_bekisting = luas + 2 * (panjang + lebar) * tebal
    if arah == "2":
        jumlah_x = math.ceil(lebar / jarak_m) + 1
        jumlah_y = math.ceil(panjang / jarak_m) + 1
        detail.append(_detail_tulangan(diameter, panjang, jumlah_x, "Tulangan Arah-X"))
        detail.append(_detail_tulangan(diameter, lebar, jumlah_y, "Tulangan Arah-Y"))
        results = [
            _r("Tipe plat", "2 Arah (two-way slab)"),
            _r("Luas plat", round(luas, 2), "m²"),
            _r("Volume beton", round(volume, 3), "m³"),
            _r("Luas bekisting", round(luas_bekisting, 2), "m²"),
            _r("Tulangan arah-X", jumlah_x, "batang"),
            _r("Tulangan arah-Y", jumlah_y, "batang"),
        ]
        asumsi = ["Plat 2 arah: tulangan X dan Y sama", f"Jarak tulangan: {d['jarak_tulangan']:g} cm", "Berat besi: 0.00617·d² (kg/m)"]
    else:
        diameter_bagi = float(d.get("diameter_tulangan_bagi", 8))
        jarak_bagi_cm = float(d.get("jarak_tulangan_bagi", 20))
        jarak_bagi_m = jarak_bagi_cm / 100.0
        jumlah_utama = math.ceil(lebar / jarak_m) + 1
        jumlah_bagi = math.ceil(panjang / jarak_bagi_m) + 1
        detail.append(_detail_tulangan(diameter, panjang, jumlah_utama, "Tulangan Utama"))
        detail.append(_detail_tulangan(diameter_bagi, lebar, jumlah_bagi, "Tulangan Bagi"))
        results = [
            _r("Tipe plat", "1 Arah (one-way slab)"),
            _r("Luas plat", round(luas, 2), "m²"),
            _r("Volume beton", round(volume, 3), "m³"),
            _r("Luas bekisting", round(luas_bekisting, 2), "m²"),
            _r("Tulangan utama", jumlah_utama, "batang"),
            _r("Tulangan bagi", jumlah_bagi, "batang"),
        ]
        asumsi = [
            "Plat 1 arah: tulangan utama searah bentang pendek",
            f"Jarak tulangan utama: {d['jarak_tulangan']:g} cm, D{diameter:g}",
            f"Jarak tulangan bagi: {jarak_bagi_cm:g} cm, D{diameter_bagi:g}",
            "Berat besi: 0.00617·d² (kg/m)",
        ]
    if waste > 0:
        for x in detail:
            x["berat"] = round(x["berat"] * (1 + waste), 2)
        asumsi.append(f"Waste ditambahkan: {waste * 100:.0f}%")
    total_berat = sum(x["berat"] for x in detail)
    results.append(_r("Total berat besi", round(total_berat, 2), "kg"))
    mutu = d.get("mutu_beton", "K-225")
    mat = kebutuhan_material_beton(volume, mutu)
    results += [
        _r("Semen (estimasi)", mat["semen_sak"], "sak 50 kg"),
        _r("Pasir (estimasi)", mat["pasir_m3"], "m³"),
        _r("Kerikil (estimasi)", mat["kerikil_m3"], "m³"),
    ]
    asumsi += mat["asumsi"]
    return _out(results, [], asumsi, detail)


def hitung_sloof(d):
    lebar, tinggi, panjang = d["lebar"] / 100, d["tinggi"] / 100, d["panjang"]
    selimut = d["selimut"] / 100
    d_u, d_s = float(d["diameter_utama"]), float(d["diameter_sengkang"])
    jarak_s = float(d["jarak_sengkang"]) / 100
    n = int(d["jumlah_tulangan_utama"])
    ld = float(d.get("panjang_lewatan", 40)) * d_u / 1000.0
    n_sambung = int(d.get("jumlah_sambungan", 0))
    volume = lebar * tinggi * panjang
    luas_bekisting = 2 * tinggi * panjang
    keliling_sengkang = _hitung_sengkang_keliling(lebar, tinggi, selimut, d_s / 1000.0)
    jumlah_sengkang = math.ceil(panjang / jarak_s) + 1
    panjang_utama = panjang + n_sambung * ld
    detail = [
        _detail_tulangan(d_u, panjang_utama, n, "Tulangan Utama", f"termasuk {n_sambung} lap splice (40d)"),
        _detail_tulangan(d_s, keliling_sengkang, jumlah_sengkang, "Sengkang/Begel", "termasuk kait 135° (6d/ujung)"),
    ]
    total_besi = sum(x["berat"] for x in detail)
    mutu = d.get("mutu_beton", "K-225")
    mat = kebutuhan_material_beton(volume, mutu)
    results = [
        _r("Volume beton sloof", round(volume, 3), "m³"),
        _r("Luas bekisting", round(luas_bekisting, 3), "m²"),
        _r("Jumlah sengkang", jumlah_sengkang, "buah"),
        _r("Total kebutuhan besi", round(total_besi, 2), "kg"),
        _r("Semen (estimasi)", mat["semen_sak"], "sak 50 kg"),
    ]
    asumsi = [f"Mutu beton: {mutu}", "Kait sengkang 6d/ujung"] + mat["asumsi"]
    return _out(results, [], asumsi, detail)


def hitung_besi(d):
    dia, jumlah, panjang = float(d["diameter"]), int(d["jumlah_batang"]), float(d["panjang_batang"])
    berat_per_m = berat_besi_per_m(dia)
    total_panjang = jumlah * panjang
    berat_total = berat_per_m * total_panjang
    n_batang, sisa_persen, _ = cutting_stock([{"label": f"D{dia:g}", "panjang": panjang, "jumlah": jumlah}], PANJANG_STANDAR_BESI)
    detail = [_detail_tulangan(dia, panjang, jumlah, "Tulangan")]
    results = [
        _r("Berat per meter", round(berat_per_m, 3), "kg/m"),
        _r("Total panjang", round(total_panjang, 2), "m"),
        _r("Jumlah lonjor optimal (@12m)", n_batang, "batang"),
        _r("Sisa/waste", sisa_persen, "%"),
        _r("Total berat", round(berat_total, 2), "kg"),
    ]
    asumsi = [
        f"Diameter nominal: D{dia:g}",
        "Berat besi: 0.00617·d² (kg/m), dicek terhadap tabel SNI 2052:2017",
        f"Panjang standar batang: {PANJANG_STANDAR_BESI:g} m",
        "Cutting stock: First-Fit Decreasing",
    ]
    return _out(results, [], asumsi, detail)


def hitung_galian(d):
    v = d["panjang"] * d["lebar"] * d["kedalaman"]
    return _out(
        [_r("Volume galian", round(v, 3), "m³")],
        [f"Volume = {d['panjang']:g} × {d['lebar']:g} × {d['kedalaman']:g} = {v:.3f} m³"],
        ["Volume = P × L × Kedalaman", "Tidak termasuk faktor gembur"],
    )


def hitung_cutfill(d):
    vc, vf = d["luas"] * d["tinggi_cut"], d["luas"] * d["tinggi_fill"]
    s = vc - vf
    st = "Kelebihan (cut > fill)" if s > 0 else ("Kekurangan (perlu tanah datang)" if s < 0 else "Seimbang")
    return _out(
        [_r("Volume cut", round(vc, 3), "m³"), _r("Volume fill", round(vf, 3), "m³"), _r("Selisih", round(s, 3), "m³"), _r("Status", st)],
        [],
        ["Cut = area × tinggi cut", "Faktor pemadatan tipikal 1.1–1.25×"],
    )


def hitung_corjalan(d):
    luas = d["panjang"] * d["lebar"]
    v = luas * (d["tebal"] / 100)
    mutu = d.get("mutu_beton", "K-225")
    mat = kebutuhan_material_beton(v, mutu)
    return _out(
        [_r("Luas jalan", round(luas, 2), "m²"), _r("Volume beton", round(v, 3), "m³"), _r("Semen", mat["semen_sak"], "sak"), _r("Pasir", mat["pasir_m3"], "m³"), _r("Kerikil", mat["kerikil_m3"], "m³")],
        [],
        [f"Mutu beton: {mutu}"] + mat["asumsi"],
    )


def hitung_paving(d):
    lu = d["luas_per_unit"] / 10000
    j = math.ceil((d["luas"] / lu) * (1 + d["waste"] / 100))
    return _out(
        [_r("Luas area", round(d["luas"], 2), "m²"), _r("Kebutuhan paving", j, "unit")],
        [],
        [f"Luas 1 unit: {d['luas_per_unit']:g} cm²", f"Waste: {d['waste']:g}%"],
    )


def hitung_drainase(d):
    luas = ((d["lebar_atas"] + d["lebar_bawah"]) / 2) * d["tinggi"]
    v = luas * d["panjang"]
    return _out(
        [_r("Luas penampang", round(luas, 3), "m²"), _r("Volume galian", round(v, 3), "m³")],
        [],
        ["Penampang trapesium: ((La + Lb)/2) × tinggi"],
    )


def hitung_dinding(d):
    panjang, tinggi = float(d["panjang"]), float(d["tinggi"])
    bukaan = float(d.get("luas_bukaan", 0))
    jenis_bata = d.get("jenis_bata", "Bata Merah 5x11x22 cm")
    waste = float(d.get("waste", 5)) / 100.0
    lk = panjang * tinggi
    lb = max(lk - bukaan, 0)
    bata_per_m2, mortar_per_m2, deskripsi = KOEFISIEN_BATA.get(jenis_bata, (70, 0.020, "default"))
    jb = math.ceil(lb * bata_per_m2 * (1 + waste))
    vol_mortar = lb * mortar_per_m2 * (1 + waste)
    semen_sak = vol_mortar * 7.5
    pasir_m3 = vol_mortar * 0.6
    asumsi = [
        f"Jenis bata: {jenis_bata} ({deskripsi})",
        f"Koefisien bata: {bata_per_m2} buah/m²",
        f"Mortar: {mortar_per_m2} m³/m²",
        f"Waste: {waste * 100:.0f}%",
        "Mortar 1:4 → 7.5 sak semen + 0.6 m³ pasir per m³ mortar",
    ]
    return _out(
        [
            _r("Luas dinding kotor", round(lk, 2), "m²"),
            _r("Luas dinding bersih", round(lb, 2), "m²"),
            _r("Kebutuhan bata", jb, "buah"),
            _r("Volume mortar", round(vol_mortar, 3), "m³"),
            _r("Semen (mortar)", round(semen_sak, 2), "sak 50 kg"),
            _r("Pasir (mortar)", round(pasir_m3, 3), "m³"),
        ],
        [],
        asumsi,
    )


def hitung_cat(d):
    t = d["luas"] * d["jumlah_lapis"]
    k = t / d["daya_sebar"]
    waste = float(d.get("waste", 5)) / 100.0
    k_waste = k * (1 + waste)
    plamir = d["luas"] * 0.1
    return _out(
        [
            _r("Total luas dicat", round(t, 2), "m²"),
            _r("Kebutuhan cat (tanpa waste)", round(k, 2), "liter"),
            _r("Kebutuhan cat (+waste)", round(k_waste, 2), "liter"),
            _r("Plamir (opsional)", round(plamir, 2), "kg"),
        ],
        [],
        [f"Jumlah lapis: {d['jumlah_lapis']:g}", f"Daya sebar: {d['daya_sebar']:g} m²/L", f"Waste: {waste * 100:.0f}%"],
    )


def hitung_keramik(d):
    uk = d["ukuran"] / 100.0
    lk = uk * uk
    waste = float(d.get("waste", 8)) / 100.0
    j = math.ceil((d["luas"] / lk) * (1 + waste))
    return _out(
        [_r("Luas per keping", round(lk, 4), "m²"), _r("Kebutuhan keramik", j, "keping"), _r("Perekat", round(d["luas"] * 4.0, 2), "kg"), _r("Nat", round(d["luas"] * 0.5, 2), "kg")],
        [],
        [f"Ukuran: {d['ukuran']:g} cm", f"Waste: {waste * 100:.0f}%"],
    )


def hitung_plafon(d):
    luas = d["panjang"] * d["lebar"]
    rangka = luas * 2
    lg = 2.44 * 1.22
    waste = float(d.get("waste", 10)) / 100.0
    jg = math.ceil((luas / lg) * (1 + waste))
    return _out(
        [_r("Luas plafon", round(luas, 2), "m²"), _r("Rangka hollow", round(rangka, 2), "m"), _r("Gypsum board", jg, "lembar")],
        [],
        ["Rangka hollow: 2 m/m²", f"Waste: {waste * 100:.0f}%"],
    )


def hitung_selimut(d):
    dia_cm = d["diameter"] / 10.0
    de = d["tinggi_elemen"] - d["selimut"] - (dia_cm / 2)
    return _out(
        [_r("Tinggi efektif (d)", round(de, 2), "cm"), _r("Selimut beton", d["selimut"], "cm")],
        [],
        ["d efektif = h − selimut − (Ø/2)"],
    )


CALC_CONFIG = {
    "struktur": {
        "title": "Kalkulator Struktur",
        "subtitle": "Beton, bekisting & pembesian (SNI 2847, AHSP)",
        "sub_items": {
            "kolom": {
                "title": "Kolom", "desc": "Volume beton, bekisting & pembesian kolom",
                "fields": [
                    _f("lebar", "Lebar", "cm", 30), _f("tebal", "Tebal", "cm", 30),
                    _f("tinggi", "Tinggi", "m", 3.5), _f("jumlah", "Jumlah", "buah", 10),
                    _f("diameter_utama", "D utama", "mm", 16), _f("jumlah_tulangan_utama", "Jml utama", "batang", 8),
                    _f("diameter_sengkang", "D sengkang", "mm", 8), _f("jarak_sengkang", "Jarak sengkang", "cm", 15),
                    _f("selimut", "Selimut", "cm", 4), _f("panjang_lewatan", "Panjang lewatan (×d)", "×d", 40),
                    _f("jumlah_sambungan", "Jml sambungan", "buah", 0), _f("stek_pondasi", "Stek ke pondasi (×d)", "×d", 40),
                ],
                "selects": {"mutu_beton": {"label": "Mutu beton", "options": [(k, k) for k in KOEFISIEN_BETON.keys()], "default": "K-225"}},
                "compute": hitung_kolom,
            },
            "balok": {
                "title": "Balok", "desc": "Volume beton & pembesian balok",
                "fields": [
                    _f("lebar", "Lebar", "cm", 20), _f("tinggi", "Tinggi", "cm", 40),
                    _f("panjang", "Panjang", "m", 4), _f("jumlah", "Jumlah", "buah", 8),
                    _f("diameter_utama", "D utama", "mm", 16), _f("jumlah_tulangan_utama", "Jml utama", "batang", 4),
                    _f("diameter_sengkang", "D sengkang", "mm", 8), _f("jarak_sengkang", "Jarak sengkang", "cm", 15),
                    _f("selimut", "Selimut", "cm", 4), _f("panjang_lewatan", "Panjang lewatan (×d)", "×d", 40),
                    _f("jumlah_sambungan", "Jml sambungan", "buah", 0),
                ],
                "selects": {"mutu_beton": {"label": "Mutu beton", "options": [(k, k) for k in KOEFISIEN_BETON.keys()], "default": "K-225"}},
                "compute": hitung_balok,
            },
            "plat": {
                "title": "Plat Lantai", "desc": "Volume & pembesian plat lantai (1/2 arah)",
                "fields": [
                    _f("panjang", "Panjang", "m", 10), _f("lebar", "Lebar", "m", 8), _f("tebal", "Tebal", "cm", 12),
                    _f("diameter_tulangan", "D tulangan utama", "mm", 10), _f("jarak_tulangan", "Jarak tulangan utama", "cm", 15),
                    _f("diameter_tulangan_bagi", "D tulangan bagi (1 arah)", "mm", 8), _f("jarak_tulangan_bagi", "Jarak tulangan bagi (1 arah)", "cm", 20),
                    _f("selimut", "Selimut", "cm", 2), _f("waste", "Waste", "%", 5),
                ],
                "selects": {
                    "arah": {"label": "Arah plat", "options": [("1", "1 Arah"), ("2", "2 Arah")], "default": "1"},
                    "mutu_beton": {"label": "Mutu beton", "options": [(k, k) for k in KOEFISIEN_BETON.keys()], "default": "K-225"},
                },
                "compute": hitung_plat,
            },
            "sloof": {
                "title": "Sloof", "desc": "Volume & pembesian sloof",
                "fields": [
                    _f("lebar", "Lebar", "cm", 20), _f("tinggi", "Tinggi", "cm", 25), _f("panjang", "Panjang", "m", 40),
                    _f("diameter_utama", "D utama", "mm", 12), _f("jumlah_tulangan_utama", "Jml utama", "batang", 4),
                    _f("diameter_sengkang", "D sengkang", "mm", 8), _f("jarak_sengkang", "Jarak", "cm", 20),
                    _f("selimut", "Selimut", "cm", 3), _f("panjang_lewatan", "Panjang lewatan (×d)", "×d", 40),
                    _f("jumlah_sambungan", "Jml sambungan", "buah", 0),
                ],
                "selects": {"mutu_beton": {"label": "Mutu beton", "options": [(k, k) for k in KOEFISIEN_BETON.keys()], "default": "K-225"}},
                "compute": hitung_sloof,
            },
            "besi": {
                "title": "Detail Besi", "desc": "Berat & cutting stock tulangan",
                "fields": [_f("diameter", "Diameter", "mm", 12), _f("jumlah_batang", "Jumlah batang", "batang", 20), _f("panjang_batang", "Panjang/batang", "m", 4)],
                "compute": hitung_besi,
            },
        },
    },
    "volume": {
        "title": "Kalkulator Volume",
        "subtitle": "Volume tanah & konstruksi",
        "sub_items": {
            "galian": {"title": "Volume Galian", "desc": "Volume galian tanah", "fields": [_f("panjang", "Panjang", "m", 10), _f("lebar", "Lebar", "m", 1), _f("kedalaman", "Kedalaman", "m", 1)], "compute": hitung_galian},
            "cutfill": {"title": "Cut & Fill", "desc": "Galian & timbunan", "fields": [_f("luas", "Luas area", "m²", 100), _f("tinggi_cut", "Tinggi cut", "m", 0.5), _f("tinggi_fill", "Tinggi fill", "m", 0.3)], "compute": hitung_cutfill},
            "corjalan": {"title": "Cor Jalan", "desc": "Volume rigid pavement", "fields": [_f("panjang", "Panjang", "m", 50), _f("lebar", "Lebar", "m", 4), _f("tebal", "Tebal", "cm", 15)], "selects": {"mutu_beton": {"label": "Mutu beton", "options": [(k, k) for k in KOEFISIEN_BETON.keys()], "default": "K-225"}}, "compute": hitung_corjalan},
            "paving": {"title": "Paving Block", "desc": "Kebutuhan paving", "fields": [_f("luas", "Luas area", "m²", 50), _f("luas_per_unit", "Luas 1 unit", "cm²", 400), _f("waste", "Waste", "%", 10)], "compute": hitung_paving},
            "drainase": {"title": "Saluran Drainase", "desc": "Volume galian drainase", "fields": [_f("lebar_atas", "Lebar atas", "m", 0.6), _f("lebar_bawah", "Lebar bawah", "m", 0.4), _f("tinggi", "Tinggi", "m", 0.5), _f("panjang", "Panjang", "m", 30)], "compute": hitung_drainase},
        },
    },
    "finishing": {
        "title": "Kalkulator Finishing",
        "subtitle": "Kebutuhan material finishing",
        "sub_items": {
            "dinding": {"title": "Dinding", "desc": "Bata, mortar & plester", "fields": [_f("panjang", "Panjang", "m", 6), _f("tinggi", "Tinggi", "m", 3), _f("luas_bukaan", "Luas bukaan", "m²", 2), _f("waste", "Waste", "%", 5)], "selects": {"jenis_bata": {"label": "Jenis bata", "options": [(k, k) for k in KOEFISIEN_BATA.keys()], "default": "Bata Merah 5x11x22 cm"}}, "compute": hitung_dinding},
            "cat": {"title": "Cat", "desc": "Kebutuhan cat & plamir", "fields": [_f("luas", "Luas", "m²", 50), _f("jumlah_lapis", "Jumlah lapis", "lapis", 2), _f("daya_sebar", "Daya sebar", "m²/liter", 10), _f("waste", "Waste", "%", 5)], "compute": hitung_cat},
            "keramik": {"title": "Keramik", "desc": "Kebutuhan keramik + perekat", "fields": [_f("luas", "Luas", "m²", 30), _f("ukuran", "Ukuran sisi", "cm", 40), _f("waste", "Waste", "%", 8)], "compute": hitung_keramik},
            "plafon": {"title": "Plafon", "desc": "Rangka & gypsum", "fields": [_f("panjang", "Panjang", "m", 6), _f("lebar", "Lebar", "m", 5), _f("waste", "Waste", "%", 10)], "compute": hitung_plafon},
            "selimut": {"title": "Selimut Beton", "desc": "Tinggi efektif tulangan", "fields": [_f("tinggi_elemen", "Tinggi elemen", "cm", 40), _f("diameter", "D tulangan", "mm", 16), _f("selimut", "Selimut", "cm", 4)], "compute": hitung_selimut},
        },
    },
}


def validate_calc_input(item: dict, form) -> tuple[dict, list[str]]:
    values = {}
    errors = []
    zero_ok = {"luas_bukaan", "waste", "tinggi_cut", "tinggi_fill", "jumlah_sambungan", "stek_pondasi"}
    for field in item["fields"]:
        raw = form.get(field["name"], "")
        values[field["name"]] = raw
        try:
            v = float(raw)
        except (ValueError, TypeError):
            errors.append(f"{field['label']}: nilai tidak valid")
            continue
        if not math.isfinite(v):
            errors.append(f"{field['label']}: nilai harus berupa angka terbatas")
            continue
        if field["name"] not in zero_ok and v <= 0:
            errors.append(f"{field['label']}: harus > 0")
        if field["name"] == "jumlah_tulangan_utama" and v < 4:
            errors.append("Jumlah tulangan utama minimal 4 batang")
        if field["name"].startswith("diameter") and v < 6:
            errors.append(f"{field['label']}: diameter minimal 6 mm")
    for key, meta in (item.get("selects") or {}).items():
        allowed_vals = {opt_val for opt_val, _ in meta.get("options", [])}
        raw = form.get(key, meta.get("default", ""))
        if allowed_vals and raw not in allowed_vals:
            errors.append(f"{meta['label']}: pilihan tidak valid")
            values[key] = meta.get("default", "")
        else:
            values[key] = raw
    return values, errors
