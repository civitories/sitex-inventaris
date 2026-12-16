from unittest.mock import MagicMock, patch

from sitex.services import weather_service
from tests.base import SiteXTestCase


class BmkgWeatherTests(SiteXTestCase):
    def setUp(self):
        super().setUp()
        weather_service._wilayah_cache.clear()
        weather_service._bmkg_forecast_cache.clear()
        weather_service._bmkg_nowcast_cache.clear()

    def test_wilayah_provinces_and_code_validation(self):
        self.register_user("cuaca_user", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "cuaca_user")

        with patch("sitex.services.weather_service.requests.get", side_effect=OSError("offline")):
            resp = c.get("/cuaca/api/wilayah/provinces")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(len(data["data"]), 38)

        bad_reg = c.get("/cuaca/api/wilayah/regencies/bad;code")
        self.assertEqual(bad_reg.status_code, 400)
        bad_dist = c.get("/cuaca/api/wilayah/districts/99")
        self.assertEqual(bad_dist.status_code, 400)
        bad_vil = c.get("/cuaca/api/wilayah/villages/99.01")
        self.assertEqual(bad_vil.status_code, 400)

    def test_wilayah_cascading_fallback_and_search(self):
        self.register_user("cuaca_search", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "cuaca_search")

        search_res = c.get("/cuaca/api/search?q=Samarinda")
        self.assertEqual(search_res.status_code, 200)
        sjson = search_res.get_json()
        self.assertTrue(sjson["success"])
        self.assertTrue(any(item["adm4"].startswith("64.72.") for item in sjson["data"]))

        mock_wilayah_resp = MagicMock()
        mock_wilayah_resp.raise_for_status.return_value = None
        mock_wilayah_resp.json.return_value = {
            "data": [
                {"code": "64.72", "name": "Kota Samarinda"},
                {"code": "64.71", "name": "Kota Balikpapan"},
            ]
        }
        with patch("sitex.services.weather_service.requests.get", return_value=mock_wilayah_resp):
            reg_res = c.get("/cuaca/api/wilayah/regencies/64")
        self.assertEqual(reg_res.status_code, 200)
        self.assertEqual(len(reg_res.get_json()["data"]), 2)

    def test_bmkg_forecast_and_nowcast_rendering(self):
        self.register_user("cuaca_bmkg", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "cuaca_bmkg")
        csrf = self.get_csrf(c, "/cuaca")

        sample_bmkg_json = {
            "lokasi": {
                "adm1": "64",
                "adm2": "64.72",
                "adm3": "64.72.03",
                "adm4": "64.72.03.1007",
                "provinsi": "Kalimantan Timur",
                "kotkab": "Kota Samarinda",
                "kecamatan": "Samarinda Ulu",
                "desa": "Gunung Kelua",
                "lat": -0.469,
                "lon": 117.149,
                "timezone": "Asia/Makassar",
            },
            "data": [
                {
                    "cuaca": [
                        [
                            {
                                "local_datetime": "2026-12-16 12:00:00",
                                "t": 31,
                                "hu": 72,
                                "tp": 0.0,
                                "ws": 12.5,
                                "wd": "NE",
                                "tcc": 45,
                                "vs_text": "> 10 km",
                                "weather_desc": "Cerah Berawan",
                            },
                            {
                                "local_datetime": "2026-12-16 15:00:00",
                                "t": 27,
                                "hu": 88,
                                "tp": 8.4,
                                "ws": 32.0,
                                "wd": "W",
                                "tcc": 92,
                                "vs_text": "4 km",
                                "weather_desc": "Hujan Lebat",
                            },
                        ]
                    ]
                }
            ],
        }
        sample_nowcast_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <title>BMKG Nowcast Indonesia</title>
            <item>
              <title>Peringatan Dini Cuaca Kalimantan Timur</title>
              <description>Berpotensi terjadi hujan sedang hingga lebat disertai angin kencang di Kota Samarinda.</description>
              <link>https://www.bmkg.go.id/alerts/nowcast/id/kaltim_alert.xml</link>
              <pubDate>Wed, 16 Dec 2026 06:00:00 GMT</pubDate>
            </item>
          </channel>
        </rss>"""

        def fake_get(url, params=None, headers=None, timeout=None):
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            if "api.bmkg.go.id" in url:
                resp.json.return_value = sample_bmkg_json
            elif "alerts/nowcast" in url:
                resp.text = sample_nowcast_xml
            return resp

        with patch("sitex.services.weather_service.requests.get", side_effect=fake_get):
            res = c.post("/cuaca", data={
                "csrf_token": csrf,
                "adm4": "64.72.03.1007",
            })

        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Gunung Kelua", html)
        self.assertIn("64.72.03.1007", html)
        self.assertIn("Hujan Lebat", html)
        self.assertIn("Angin Kencang", html)
        self.assertIn("Peringatan Dini Cuaca Kalimantan Timur", html)
        self.assertIn("SESUAI PROVINSI", html)
        self.assertIn("BMKG (Badan Meteorologi, Klimatologi, dan Geofisika)", html)

    def test_nowcast_xml_xxe_rejected(self):
        malicious_xml = """<?xml version="1.0"?>
        <!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]>
        <rss><channel><item><title>&xxe;</title></item></channel></rss>"""
        self.assertEqual(weather_service.parse_bmkg_nowcast_xml(malicious_xml), [])

    def test_bmkg_tier2_nearest_village_and_tier3_papua_fallback(self):
        sample_ok = {
            "lokasi": {
                "adm1": "91", "adm2": "91.01", "adm3": "91.01.01", "adm4": "91.01.01.1001",
                "provinsi": "Papua Selatan", "kotkab": "Kab. Merauke", "kecamatan": "Merauke", "desa": "Samkai",
                "timezone": "Asia/Jayapura",
            },
            "data": [{"cuaca": [[{
                "local_datetime": "2026-12-16 12:00:00",
                "t": 30, "hu": 78, "tp": 0.5, "ws": 14.0, "wd": "E", "tcc": 55,
                "vs_text": "> 10 km", "weather_desc": "Berawan",
            }]]}],
        }

        def fake_get_tier3(url, params=None, headers=None, timeout=None):
            resp = MagicMock()
            if "api.bmkg.go.id" in url:
                if params.get("adm4") == "91.01.01.1001":
                    resp.status_code = 200
                    resp.raise_for_status.return_value = None
                    resp.json.return_value = sample_ok
                    return resp
                resp.status_code = 404
                return resp
            if "wilayah.id" in url:
                resp.status_code = 200
                resp.raise_for_status.return_value = None
                resp.json.return_value = {"data": []}
                return resp
            resp.status_code = 404
            return resp

        with patch("sitex.services.weather_service.requests.get", side_effect=fake_get_tier3):
            res = weather_service.ambil_prakiraan_bmkg("93.01.01.2099", fallback_label="Merauke")
        self.assertTrue(res["fallback_info"]["used"])
        self.assertEqual(res["fallback_info"]["mode"], "bmkg_nearest_district")
        self.assertEqual(res["lokasi"]["adm4"], "91.01.01.1001")

    def test_bmkg_tier4_open_meteo_fallback_for_unindexed_region(self):
        om_geo = {"results": [{"name": "Wamena", "latitude": -4.09, "longitude": 138.94, "admin1": "Papua Pegunungan"}]}
        om_fc = {
            "timezone": "Asia/Jayapura",
            "hourly": {
                "time": ["2026-12-16T09:00", "2026-12-16T12:00", "2026-12-16T15:00"],
                "temperature_2m": [20.0, 24.0, 22.0],
                "relative_humidity_2m": [82, 70, 85],
                "precipitation": [0.0, 0.2, 2.5],
                "weathercode": [2, 3, 61],
                "windspeed_10m": [8.0, 12.0, 10.0],
                "winddirection_10m": [90, 135, 180],
                "cloudcover": [40, 75, 90],
            },
        }

        def fake_get_t4(url, params=None, headers=None, timeout=None):
            resp = MagicMock()
            if "api.bmkg.go.id" in url:
                resp.status_code = 404
                return resp
            if "geocoding-api.open-meteo.com" in url:
                resp.status_code = 200
                resp.raise_for_status.return_value = None
                resp.json.return_value = om_geo
                return resp
            if "api.open-meteo.com" in url:
                resp.status_code = 200
                resp.raise_for_status.return_value = None
                resp.json.return_value = om_fc
                return resp
            resp.status_code = 404
            return resp

        with patch("sitex.services.weather_service.requests.get", side_effect=fake_get_t4):
            res = weather_service.ambil_prakiraan_bmkg("95.01.99.2099", fallback_label="Wamena, Papua Pegunungan")
        self.assertTrue(res["fallback_info"]["used"])
        self.assertEqual(res["fallback_info"]["mode"], "open_meteo_fallback")
        self.assertGreaterEqual(len(res["harian_list"]), 1)
        self.assertEqual(res["harian_list"][0]["desc"], "Hujan Ringan")

    def test_universal_search_with_geocode_fallback(self):
        om_geo = {"results": [{"name": "Nusantara", "admin2": "Kabupaten Penajam Paser Utara", "admin1": "Kalimantan Timur", "latitude": -0.97, "longitude": 116.71}]}
        wilayah_regs = {"data": [{"code": "64.09", "name": "Kabupaten Penajam Paser Utara"}]}
        wilayah_dists = {"data": [{"code": "64.09.04", "name": "Sepaku"}]}
        wilayah_vils = {"data": [{"code": "64.09.04.2007", "name": "Bumi Harapan"}]}

        def fake_search(url, params=None, headers=None, timeout=None):
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status.return_value = None
            if "geocoding-api.open-meteo.com" in url:
                resp.json.return_value = om_geo
            elif "regencies/64.json" in url:
                resp.json.return_value = wilayah_regs
            elif "districts/64.09.json" in url:
                resp.json.return_value = wilayah_dists
            elif "villages/64.09.04.json" in url:
                resp.json.return_value = wilayah_vils
            else:
                resp.json.return_value = {"data": []}
            return resp

        with patch("sitex.services.weather_service.requests.get", side_effect=fake_search):
            found = weather_service.cari_wilayah_bmkg("Bumi Harapan Unlisted")
        self.assertTrue(found)
        self.assertEqual(found[0]["adm4"], "64.09.04.2007")
