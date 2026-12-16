from pathlib import Path

ALLOWED_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_DOC_EXT = {".pdf", ".docx", ".xlsx", ".dwg", ".jpg", ".jpeg", ".png", ".txt", ".csv"}

UPLOAD_BUCKETS = ("qc", "attendance", "workers", "ncr", "mr", "reports")

DEFAULT_WORKING_DAYS_TEXT = "0,1,2,3,4,5,6"
WORKING_DAY_PRESETS = {
    "Setiap Hari (Senin-Minggu)": [0, 1, 2, 3, 4, 5, 6],
    "Senin - Sabtu": [0, 1, 2, 3, 4, 5],
    "Senin - Jumat": [0, 1, 2, 3, 4],
}

DOC_CATEGORIES = [
    "Gambar Kerja",
    "Spesifikasi",
    "Laporan",
    "Kontrak",
    "Foto Dokumentasi",
    "Sertifikat",
    "Manual",
    "Lainnya",
]

WORKER_STATUS_KERJA = ["Tetap", "Kontrak", "Harian", "Borongan", "Magang"]
WORKER_KEAKTIFAN = ["Aktif", "Cuti", "Selesai", "Non-aktif"]

WEATHER_CODE_MAP = {
    0: ("Cerah", "Cerah"),
    1: ("Cerah Berawan", "Cerah Berawan"),
    2: ("Berawan Sebagian", "Berawan Sebagian"),
    3: ("Berawan", "Berawan"),
    45: ("Berkabut", "Berkabut"),
    48: ("Kabut Tebal", "Kabut"),
    51: ("Gerimis Ringan", "Gerimis"),
    53: ("Gerimis Sedang", "Gerimis"),
    55: ("Gerimis Lebat", "Gerimis"),
    61: ("Hujan Ringan", "Hujan"),
    63: ("Hujan Sedang", "Hujan"),
    65: ("Hujan Lebat", "Hujan"),
    71: ("Salju Ringan", "Salju"),
    73: ("Salju Sedang", "Salju"),
    75: ("Salju Lebat", "Salju"),
    80: ("Hujan Rintik Ringan", "Hujan"),
    81: ("Hujan Rintik Sedang", "Hujan"),
    82: ("Hujan Rintik Lebat", "Hujan"),
    95: ("Badai Petir", "Badai"),
    96: ("Badai Petir + Hujan Es", "Badai"),
    99: ("Badai Petir + Hujan Es Lebat", "Badai"),
}

DAILY_WEATHER_OPTIONS = ["Cerah", "Cerah Berawan", "Mendung", "Gerimis", "Hujan Ringan", "Hujan Lebat"]

BULAN_ID = [
    "", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
]
DAY_NAMES = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]

BERAT_BESI_STANDAR = {
    6: 0.222, 8: 0.395, 10: 0.617, 12: 0.888, 13: 1.042, 14: 1.208,
    16: 1.578, 19: 2.226, 22: 2.984, 25: 3.853, 28: 4.834, 32: 6.313,
}

KOEFISIEN_BETON = {
    "K-175": (6.5, 0.52, 0.78, 215),
    "K-225": (7.5, 0.51, 0.77, 215),
    "K-275": (8.5, 0.50, 0.76, 215),
    "K-300": (9.0, 0.49, 0.75, 215),
    "K-350": (10.5, 0.48, 0.74, 215),
}

KOEFISIEN_BATA = {
    "Bata Merah 5x11x22 cm": (70, 0.020, "Bata merah + spesi 1:4"),
    "Bata Merah 5x11x23 cm": (70, 0.020, "Bata merah + spesi 1:4"),
    "Bata Ringan/Hebel 7.5 cm": (8.3, 0.008, "Hebel + thin bed mortar"),
    "Bata Ringan/Hebel 10 cm": (8.3, 0.010, "Hebel + thin bed mortar"),
    "Batako 8x20x40 cm": (12.5, 0.018, "Batako + spesi 1:4"),
    "Batako 10x20x40 cm": (12.5, 0.020, "Batako + spesi 1:4"),
}

PANJANG_STANDAR_BESI = 12.0

PROJECT_STATUS = ["Perencanaan", "Berjalan", "Selesai", "Ditunda", "Batal"]
USER_ROLES = ["admin", "engineer", "qc", "gudang", "viewer"]
ROLE_LABEL = {
    "admin": "Administrator",
    "engineer": "Kontraktor / Engineer",
    "qc": "Pengawas / QC",
    "gudang": "Gudang / Logistik",
    "viewer": "Viewer (Baca Saja)",
}
ROLE_COLOR = {
    "admin": "#F27824",
    "engineer": "#36BDB0",
    "qc": "#523B92",
    "gudang": "#F2B63D",
    "viewer": "#C2BCE0",
}

QC_STATUS_FLOW = ["OPEN", "DALAM PERBAIKAN", "CLOSED"]
NCR_STATUS = ["OPEN", "PROSES", "SELESAI"]
NCR_CATEGORIES = ["Struktur", "Finishing", "MEP", "K3", "Material", "Lainnya"]
NCR_PRIORITIES = ["Rendah", "Sedang", "Tinggi"]
MR_STATUS = ["DIAJUKAN", "DISETUJUI", "DIKELUARKAN", "DITOLAK"]
MATERIAL_TX_TYPES = ("masuk", "keluar", "retur")
ATTENDANCE_STATUSES = ("HADIR", "PULANG", "IZIN", "SAKIT")
REPORT_TYPES = ("Laporan Harian", "Laporan Mingguan", "Laporan Bulanan")
REPORT_STATUSES = ("Draft", "Diajukan", "Direview", "Disetujui")

QC_INSPECTION_TEMPLATES = {
    "QC-STR-01": {
        "name": "Inspeksi Pekerjaan Struktur Beton",
        "category": "Struktur",
        "items": [
            {"text": "Dimensi kolom/balok sesuai gambar kerja", "kritis": True},
            {"text": "Mutu beton sesuai spesifikasi (uji slump)", "kritis": True},
            {"text": "Penulangan sesuai jumlah & jarak sengkang", "kritis": True},
            {"text": "Selimut beton sesuai SNI", "kritis": False},
            {"text": "Bekisting kokoh, rapat, dan siku", "kritis": False},
            {"text": "Perawatan beton (curing) dilakukan", "kritis": False},
            {"text": "Tidak ada honeycomb / keropos", "kritis": True},
        ],
    },
    "QC-FIN-01": {
        "name": "Inspeksi Pekerjaan Finishing",
        "category": "Finishing",
        "items": [
            {"text": "Permukaan dinding rata & tidak retak", "kritis": False},
            {"text": "Pemasangan keramik nat lurus & rata air", "kritis": False},
            {"text": "Pengecatan merata tanpa belang", "kritis": False},
            {"text": "Plafon rata, tidak melendut", "kritis": False},
            {"text": "Kusen & pintu terpasang presisi", "kritis": False},
        ],
    },
    "QC-POND-01": {
        "name": "Inspeksi Pondasi & Galian",
        "category": "Struktur",
        "items": [
            {"text": "Kedalaman galian sesuai rencana", "kritis": True},
            {"text": "Dasar galian bersih & padat", "kritis": True},
            {"text": "Dimensi pondasi sesuai gambar", "kritis": True},
            {"text": "Pembesian pondasi sesuai spesifikasi", "kritis": True},
            {"text": "Elevasi/level pondasi sudah dicek", "kritis": False},
        ],
    },
    "QC-BESI-01": {
        "name": "Inspeksi Pembesian / Tulangan",
        "category": "Struktur",
        "items": [
            {"text": "Diameter tulangan sesuai gambar", "kritis": True},
            {"text": "Jumlah tulangan sesuai gambar", "kritis": True},
            {"text": "Jarak sengkang sesuai gambar", "kritis": True},
            {"text": "Selimut beton sesuai spesifikasi", "kritis": False},
            {"text": "Sambungan tulangan sesuai panjang lewatan (ld)", "kritis": True},
        ],
    },
    "QC-K3-01": {
        "name": "Inspeksi K3 Area Kerja",
        "category": "K3",
        "items": [
            {"text": "APD lengkap digunakan pekerja", "kritis": True},
            {"text": "Area kerja rapi & bebas bahaya", "kritis": False},
            {"text": "Rambu & barricade terpasang", "kritis": False},
            {"text": "APAR tersedia & mudah diakses", "kritis": True},
        ],
    },
    "QC-MANUAL-01": {
        "name": "Form Inspeksi Manual (Isi Bebas)",
        "category": "Manual",
        "items": [{"text": f"Item {i} (isi manual)", "kritis": False} for i in range(1, 11)],
        "manual": True,
    },
}

DEFAULT_AHSP_ITEMS = [
    ("A.1", "Beton K-225 (1 m³)", "m³", 850000, "Struktur"),
    ("A.2", "Bekisting (1 m²)", "m²", 150000, "Struktur"),
    ("A.3", "Pembesian (1 kg)", "kg", 18000, "Struktur"),
    ("B.1", "Pasangan Bata Merah (1 m²)", "m²", 95000, "Finishing"),
    ("B.2", "Plesteran (1 m²)", "m²", 45000, "Finishing"),
    ("B.3", "Acian (1 m²)", "m²", 25000, "Finishing"),
    ("C.1", "Keramik 40x40 (1 m²)", "m²", 120000, "Finishing"),
    ("C.2", "Pengecatan (1 m²)", "m²", 35000, "Finishing"),
    ("C.3", "Plafon Gypsum (1 m²)", "m²", 110000, "Finishing"),
    ("D.1", "Galian Tanah (1 m³)", "m³", 60000, "Tanah"),
    ("D.2", "Urugan Tanah (1 m³)", "m³", 85000, "Tanah"),
]

BMKG_FORECAST_URL = "https://api.bmkg.go.id/publik/prakiraan-cuaca"
BMKG_NOWCAST_RSS_URL = "https://www.bmkg.go.id/alerts/nowcast/id"
WILAYAH_ID_BASE_URL = "https://wilayah.id/api"
WILAYAH_EMSIFA_BASE_URL = "https://www.emsifa.com/api-wilayah-indonesia/api"
OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
PAPUA_LEGACY_PROV_MAP = {"93": "91", "94": "91", "95": "91", "96": "92"}

BMKG_PROVINCES = [
    {"code": "11", "name": "Aceh"},
    {"code": "12", "name": "Sumatera Utara"},
    {"code": "13", "name": "Sumatera Barat"},
    {"code": "14", "name": "Riau"},
    {"code": "15", "name": "Jambi"},
    {"code": "16", "name": "Sumatera Selatan"},
    {"code": "17", "name": "Bengkulu"},
    {"code": "18", "name": "Lampung"},
    {"code": "19", "name": "Kepulauan Bangka Belitung"},
    {"code": "21", "name": "Kepulauan Riau"},
    {"code": "31", "name": "DKI Jakarta"},
    {"code": "32", "name": "Jawa Barat"},
    {"code": "33", "name": "Jawa Tengah"},
    {"code": "34", "name": "DI Yogyakarta"},
    {"code": "35", "name": "Jawa Timur"},
    {"code": "36", "name": "Banten"},
    {"code": "51", "name": "Bali"},
    {"code": "52", "name": "Nusa Tenggara Barat"},
    {"code": "53", "name": "Nusa Tenggara Timur"},
    {"code": "61", "name": "Kalimantan Barat"},
    {"code": "62", "name": "Kalimantan Tengah"},
    {"code": "63", "name": "Kalimantan Selatan"},
    {"code": "64", "name": "Kalimantan Timur"},
    {"code": "65", "name": "Kalimantan Utara"},
    {"code": "71", "name": "Sulawesi Utara"},
    {"code": "72", "name": "Sulawesi Tengah"},
    {"code": "73", "name": "Sulawesi Selatan"},
    {"code": "74", "name": "Sulawesi Tenggara"},
    {"code": "75", "name": "Gorontalo"},
    {"code": "76", "name": "Sulawesi Barat"},
    {"code": "81", "name": "Maluku"},
    {"code": "82", "name": "Maluku Utara"},
    {"code": "91", "name": "Papua"},
    {"code": "92", "name": "Papua Barat"},
    {"code": "93", "name": "Papua Selatan"},
    {"code": "94", "name": "Papua Tengah"},
    {"code": "95", "name": "Papua Pegunungan"},
    {"code": "96", "name": "Papua Barat Daya"},
]

BMKG_POPULAR_LOCATIONS = [
    {"adm4": "64.72.03.1007", "desa": "Gunung Kelua", "kecamatan": "Samarinda Ulu", "kotkab": "Kota Samarinda", "provinsi": "Kalimantan Timur", "aliases": "samarinda unmul kaltim"},
    {"adm4": "64.72.09.1001", "desa": "Bugis", "kecamatan": "Samarinda Kota", "kotkab": "Kota Samarinda", "provinsi": "Kalimantan Timur", "aliases": "samarinda kota pusat"},
    {"adm4": "64.71.06.1001", "desa": "Klandasan Ulu", "kecamatan": "Balikpapan Kota", "kotkab": "Kota Balikpapan", "provinsi": "Kalimantan Timur", "aliases": "balikpapan kaltim"},
    {"adm4": "64.09.04.1001", "desa": "Sepaku", "kecamatan": "Sepaku", "kotkab": "Kabupaten Penajam Paser Utara", "provinsi": "Kalimantan Timur", "aliases": "ikn ibu kota negara nusantara sepaku ppu"},
    {"adm4": "64.74.01.1006", "desa": "Api-Api", "kecamatan": "Bontang Utara", "kotkab": "Kota Bontang", "provinsi": "Kalimantan Timur", "aliases": "bontang kaltim"},
    {"adm4": "64.02.06.1001", "desa": "Melayu", "kecamatan": "Tenggarong", "kotkab": "Kabupaten Kutai Kartanegara", "provinsi": "Kalimantan Timur", "aliases": "tenggarong kukar kutai kartanegara"},
    {"adm4": "31.71.01.1001", "desa": "Gambir", "kecamatan": "Gambir", "kotkab": "Kota Adm. Jakarta Pusat", "provinsi": "DKI Jakarta", "aliases": "jakarta dki jakarta pusat"},
    {"adm4": "32.73.11.1001", "desa": "Cigereleng", "kecamatan": "Regol", "kotkab": "Kota Bandung", "provinsi": "Jawa Barat", "aliases": "bandung jabar"},
    {"adm4": "35.78.05.1003", "desa": "Kedungdoro", "kecamatan": "Tegalsari", "kotkab": "Kota Surabaya", "provinsi": "Jawa Timur", "aliases": "surabaya jatim"},
    {"adm4": "33.74.01.1001", "desa": "Miroto", "kecamatan": "Semarang Tengah", "kotkab": "Kota Semarang", "provinsi": "Jawa Tengah", "aliases": "semarang jateng"},
    {"adm4": "34.71.04.1001", "desa": "Ngupasan", "kecamatan": "Gondomanan", "kotkab": "Kota Yogyakarta", "provinsi": "DI Yogyakarta", "aliases": "yogyakarta jogja diy"},
    {"adm4": "12.71.01.1001", "desa": "Kesawan", "kecamatan": "Medan Barat", "kotkab": "Kota Medan", "provinsi": "Sumatera Utara", "aliases": "medan sumut"},
    {"adm4": "73.71.02.1001", "desa": "Pisang Selatan", "kecamatan": "Ujung Pandang", "kotkab": "Kota Makassar", "provinsi": "Sulawesi Selatan", "aliases": "makassar sulsel"},
    {"adm4": "51.71.01.1001", "desa": "Dauh Puri", "kecamatan": "Denpasar Barat", "kotkab": "Kota Denpasar", "provinsi": "Bali", "aliases": "denpasar bali"},
    {"adm4": "91.71.02.1003", "desa": "Entrop", "kecamatan": "Jayapura Selatan", "kotkab": "Kota Jayapura", "provinsi": "Papua", "aliases": "jayapura papua"},
]

BMKG_CITY_TO_PROV = {
    "banda aceh": "11", "aceh": "11", "lhokseumawe": "11", "sabang": "11", "langsa": "11", "meulaboh": "11",
    "medan": "12", "binjai": "12", "pematangsiantar": "12", "deli serdang": "12", "asahan": "12", "simalungun": "12", "langkat": "12", "karo": "12", "nias": "12", "tapanuli": "12", "sibolga": "12", "padangsidimpuan": "12",
    "padang": "13", "bukittinggi": "13", "agam": "13", "solok": "13", "pariaman": "13", "payakumbuh": "13",
    "pekanbaru": "14", "dumai": "14", "kampar": "14", "siak": "14", "bengkalis": "14", "rokan": "14", "pelalawan": "14", "indragiri": "14",
    "jambi": "15", "bungo": "15", "kerinci": "15", "muaro jambi": "15", "sungai penuh": "15",
    "palembang": "16", "lubuklinggau": "16", "banyuasin": "16", "ogan": "16", "muara enim": "16", "lahat": "16", "musi": "16", "prabumulih": "16",
    "bengkulu": "17", "rejang lebong": "17",
    "bandar lampung": "18", "lampung": "18", "metro": "18", "pringsewu": "18", "lampung selatan": "18", "lampung tengah": "18", "lampung timur": "18",
    "pangkalpinang": "19", "bangka": "19", "belitung": "19",
    "tanjungpinang": "21", "batam": "21", "bintan": "21", "karimun": "21", "natuna": "21",
    "jakarta": "31", "kepulauan seribu": "31",
    "bandung": "32", "bekasi": "32", "bogor": "32", "depok": "32", "cirebon": "32", "tasikmalaya": "32", "karawang": "32", "garut": "32", "sukabumi": "32", "cianjur": "32", "subang": "32", "indramayu": "32", "kuningan": "32", "majalengka": "32", "purwakarta": "32", "cimahi": "32", "sumedang": "32", "banjar": "32",
    "semarang": "33", "solo": "33", "surakarta": "33", "magelang": "33", "purwokerto": "33", "tegal": "33", "klaten": "33", "cilacap": "33", "banyumas": "33", "kebumen": "33", "wonogiri": "33", "kudus": "33", "pati": "33", "pekalongan": "33", "pemalang": "33", "brebes": "33", "salatiga": "33", "jepara": "33",
    "yogyakarta": "34", "jogja": "34", "sleman": "34", "bantul": "34", "gunungkidul": "34", "kulon progo": "34",
    "surabaya": "35", "malang": "35", "sidoarjo": "35", "gresik": "35", "kediri": "35", "madiun": "35", "banyuwangi": "35", "batu": "35", "pasuruan": "35", "probolinggo": "35", "mojokerto": "35", "blitar": "35", "tulungagung": "35", "bojonegoro": "35", "tuban": "35", "lamongan": "35", "bangkalan": "35", "pamekasan": "35", "sumenep": "35", "jember": "35", "lumajang": "35", "ngawi": "35", "ponorogo": "35",
    "serang": "36", "tangerang": "36", "cilegon": "36", "lebak": "36", "pandeglang": "36",
    "denpasar": "51", "badung": "51", "gianyar": "51", "tabanan": "51", "buleleng": "51", "karangasem": "51", "klungkung": "51", "jembrana": "51",
    "mataram": "52", "lombok": "52", "bima": "52", "sumbawa": "52", "dompu": "52",
    "kupang": "53", "labuan bajo": "53", "sikka": "53", "ende": "53", "manggarai": "53", "sumba": "53", "flores": "53", "belu": "53", "alor": "53", "maumere": "53",
    "pontianak": "61", "singkawang": "61", "sanggau": "61", "ketapang": "61", "sintang": "61", "sambas": "61", "kapuas hulu": "61", "kubu raya": "61",
    "palangka raya": "62", "palangkaraya": "62", "kapuas": "62", "kotawaringin": "62", "barito": "62", "sampit": "62", "pangkalan bun": "62",
    "banjarmasin": "63", "banjarbaru": "63", "kotabaru": "63", "tanah laut": "63", "hulu sungai": "63", "martapura": "63", "tabalong": "63",
    "samarinda": "64", "balikpapan": "64", "bontang": "64", "tenggarong": "64", "kutai": "64", "kutai barat": "64", "kutai timur": "64", "sangatta": "64", "berau": "64", "penajam": "64", "sepaku": "64", "paser": "64", "mahakam ulu": "64", "sendawar": "64",
    "tarakan": "65", "bulungan": "65", "nunukan": "65", "malinau": "65", "tana tidung": "65",
    "manado": "71", "bitung": "71", "minahasa": "71", "tomohon": "71", "kotamobagu": "71",
    "palu": "72", "poso": "72", "banggai": "72", "morowali": "72", "luwuk": "72", "tolitoli": "72",
    "makassar": "73", "parepare": "73", "bone": "73", "gowa": "73", "maros": "73", "palopo": "73", "toraja": "73", "tana toraja": "73", "bulukumba": "73",
    "kendari": "74", "baubau": "74", "kolaka": "74", "konawe": "74", "wakatobi": "74", "muna": "74",
    "gorontalo": "75", "mamuju": "76", "polewali": "76", "majene": "76",
    "ambon": "81", "seram": "81", "maluku tengah": "81", "maluku tenggara": "81", "tual": "81",
    "ternate": "82", "tidore": "82", "sofifi": "82", "halmahera": "82",
    "jayapura": "91", "biak": "91", "sarmi": "91", "keerom": "91",
    "manokwari": "92", "fakfak": "92", "kaimana": "92", "teluk bintuni": "92",
    "merauke": "93", "asmat": "93", "boven digoel": "93", "mappi": "93",
    "nabire": "94", "mimika": "94", "timika": "94", "dogiyai": "94", "paniai": "94", "puncak": "94",
    "jayawijaya": "95", "wamena": "95", "yahukimo": "95", "tolikara": "95",
    "sorong": "96", "raja ampat": "96", "maybrat": "96", "tambrauw": "96",
}
