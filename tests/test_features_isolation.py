import re
from datetime import date, timedelta

from sitex.db import open_connection
from sitex.services.project_service import generate_s_curve
from tests.base import SiteXTestCase


class FeaturesAndIsolationTests(SiteXTestCase):
    def test_tenant_isolation_blocks_cross_user_access(self):
        uid_a = self.register_user("tenant_a", activate_days=30)
        uid_b = self.register_user("tenant_b", activate_days=30)

        ca = self.app.test_client()
        self.login_client(ca, "tenant_a")
        csrf_a = self.get_csrf(ca, "/projects/new")
        ca.post("/projects/new", data={"csrf_token": csrf_a, "nama": "Proyek Rahasia A"})

        conn = open_connection(self.db_path)
        try:
            pid_a = conn.execute("SELECT id FROM projects WHERE owner_id=?", (uid_a,)).fetchone()["id"]
        finally:
            conn.close()

        # Upload daily report + photo as Tenant A
        ca.post("/laporan/form", data={
            "csrf_token": csrf_a,
            "project_id": str(pid_a),
            "date": date.today().isoformat(),
            "type": "Laporan Harian",
            "weather": "Cerah",
            "worker_count": "12",
            "activities": "Pengecoran pondasi",
            "photos": (self.make_png_bytes(), "lapangan.png"),
        }, content_type="multipart/form-data")

        conn = open_connection(self.db_path)
        try:
            photo_a = conn.execute("SELECT file_name FROM report_photos WHERE owner_id=?", (uid_a,)).fetchone()["file_name"]
            rid_a = conn.execute("SELECT id FROM reports WHERE owner_id=?", (uid_a,)).fetchone()["id"]
        finally:
            conn.close()

        # Tenant B logs in and tries accessing Tenant A's project, report, and uploaded photo
        cb = self.app.test_client()
        self.login_client(cb, "tenant_b")

        self.assertNotIn("Proyek Rahasia A", cb.get("/projects").get_data(as_text=True))
        res_proj = cb.get(f"/projects/{pid_a}", follow_redirects=False)
        self.assertEqual(res_proj.status_code, 302)
        res_rep = cb.get(f"/laporan/detail/{rid_a}", follow_redirects=False)
        self.assertEqual(res_rep.status_code, 302)
        res_file = cb.get(f"/files/reports/{photo_a}")
        self.assertEqual(res_file.status_code, 404)

    def test_daily_report_photo_pdf_and_standalone_finding_and_rab_pdf(self):
        uid = self.register_user("kontraktor_full", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "kontraktor_full")
        csrf = self.get_csrf(c, "/projects/new")

        c.post("/projects/new", data={"csrf_token": csrf, "nama": "Jembatan & Drainase"})
        conn = open_connection(self.db_path)
        try:
            pid = conn.execute("SELECT id FROM projects WHERE owner_id=?", (uid,)).fetchone()["id"]
        finally:
            conn.close()

        # RAB item + Excel + PDF export
        c.post(f"/rab/project/{pid}/item/new", data={
            "csrf_token": csrf,
            "kode": "A.1",
            "uraian": "Beton K-225 & Bekisting",
            "volume": "15",
            "satuan": "m3",
            "harga_satuan": "850000",
        })
        rab_pdf = c.get(f"/rab/project/{pid}/export-pdf")
        self.assertEqual(rab_pdf.status_code, 200)
        self.assertTrue(rab_pdf.data.startswith(b"%PDF-"))
        rab_xlsx = c.get(f"/rab/project/{pid}/export")
        self.assertEqual(rab_xlsx.status_code, 200)

        # Daily report with photo + PDF
        c.post("/laporan/form", data={
            "csrf_token": csrf,
            "project_id": str(pid),
            "date": date.today().isoformat(),
            "type": "Laporan Harian",
            "weather": "Cerah",
            "worker_count": "8",
            "activities": "Pemasangan tulangan D16",
            "photos": (self.make_png_bytes(), "foto_beton.png"),
        }, content_type="multipart/form-data")

        conn = open_connection(self.db_path)
        try:
            rid = conn.execute("SELECT id FROM reports WHERE owner_id=?", (uid,)).fetchone()["id"]
        finally:
            conn.close()

        rep_pdf = c.get(f"/laporan/{rid}/pdf")
        self.assertEqual(rep_pdf.status_code, 200)
        self.assertTrue(rep_pdf.data.startswith(b"%PDF-"))

        # Standalone finding (Catat Temuan) + PDF
        c.post("/temuan/new", data={
            "csrf_token": csrf,
            "project_id": str(pid),
            "judul": "Selimut beton kurang",
            "kategori": "Struktur",
            "prioritas": "Tinggi",
            "deskripsi": "Selimut beton sisi luar < 3 cm",
            "pic": "Mandor Budi",
            "photo": (self.make_png_bytes(), "temuan.png"),
        }, content_type="multipart/form-data")
        find_pdf = c.get(f"/temuan/export-pdf?project_id={pid}")
        self.assertEqual(find_pdf.status_code, 200)
        self.assertTrue(find_pdf.data.startswith(b"%PDF-"))

    def test_s_curve_historical_progress_is_not_distorted(self):
        uid = self.register_user("pm_user", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "pm_user")
        csrf = self.get_csrf(c, "/projects/new")

        start_past = (date.today() - timedelta(days=14)).isoformat()
        c.post("/projects/new", data={
            "csrf_token": csrf,
            "nama": "Proyek Kurva S",
            "tanggal_mulai": start_past,
        })
        conn = open_connection(self.db_path)
        try:
            pid = conn.execute("SELECT id FROM projects WHERE owner_id=?", (uid,)).fetchone()["id"]
        finally:
            conn.close()

        c.post(f"/engineering/pm/project/{pid}/task/create", data={
            "csrf_token": csrf,
            "name": "Galian & Pondasi",
            "start_date": start_past,
            "duration": "21",
            "weight": "100",
        })
        conn = open_connection(self.db_path)
        try:
            tid = conn.execute("SELECT id FROM wbs_tasks WHERE project_id=?", (pid,)).fetchone()["id"]
        finally:
            conn.close()

        # Log 100% progress only on TODAY
        c.post(f"/engineering/pm/task/{tid}/progress", data={
            "csrf_token": csrf,
            "progress_date": date.today().isoformat(),
            "actual": "100",
        })

        with self.app.app_context():
            curve = generate_s_curve(pid, uid)
        self.assertGreaterEqual(len(curve), 2)
        # First week (14..8 days ago, before today's progress) MUST have 0 actual, not 100!
        self.assertEqual(curve[0]["actual_cumulative"], 0.0)
        # Current period includes today's 100% progress
        active_actuals = [row["actual_cumulative"] for row in curve if row["actual_cumulative"] is not None]
        self.assertEqual(active_actuals[-1], 100.0)

    def test_mr_issue_cannot_be_replayed_twice(self):
        uid = self.register_user("wh_user", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "wh_user")
        csrf = self.get_csrf(c, "/projects/new")

        c.post("/projects/new", data={"csrf_token": csrf, "nama": "Gudang A"})
        c.post("/warehouse/materials/add", data={
            "csrf_token": csrf, "name": "Semen", "unit": "sak", "stock": "10", "min_stock": "2"
        })
        conn = open_connection(self.db_path)
        try:
            pid = conn.execute("SELECT id FROM projects WHERE owner_id=?", (uid,)).fetchone()["id"]
            mid = conn.execute("SELECT id FROM materials WHERE owner_id=?", (uid,)).fetchone()["id"]
        finally:
            conn.close()

        c.post("/warehouse/mr/new", data={
            "csrf_token": csrf, "project_id": str(pid), "pemohon": "Mandor", "material_id": str(mid), "qty": "4"
        })
        conn = open_connection(self.db_path)
        try:
            mrid = conn.execute("SELECT id FROM material_requests WHERE owner_id=?", (uid,)).fetchone()["id"]
        finally:
            conn.close()

        # Cannot issue while DIAJUKAN
        c.post(f"/warehouse/mr/{mrid}/keluarkan", data={"csrf_token": csrf})
        conn = open_connection(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT stock FROM materials WHERE id=?", (mid,)).fetchone()["stock"], 10.0)
        finally:
            conn.close()

        # Approve, then issue once -> stock becomes 6, second issue replay does nothing
        c.post(f"/warehouse/mr/{mrid}/setujui", data={"csrf_token": csrf})
        c.post(f"/warehouse/mr/{mrid}/keluarkan", data={"csrf_token": csrf})
        c.post(f"/warehouse/mr/{mrid}/keluarkan", data={"csrf_token": csrf})
        conn = open_connection(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT stock FROM materials WHERE id=?", (mid,)).fetchone()["stock"], 6.0)
        finally:
            conn.close()

    def test_all_core_routes_render_cleanly_for_authenticated_user(self):
        self.register_user("smoke_user", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "smoke_user")
        routes = [
            "/", "/projects", "/projects/new", "/rab",
            "/engineering", "/engineering/kalkulator", "/engineering/kalkulator/struktur",
            "/engineering/kalkulator/struktur/kolom", "/engineering/tracker",
            "/engineering/pm", "/engineering/pm/jadwal", "/engineering/pm/kurva-s", "/engineering/pm/dashboard",
            "/qc", "/qc/form", "/qc/history", "/qc/templates", "/qc/ncr", "/temuan", "/temuan/new",
            "/warehouse", "/warehouse/kalkulator", "/warehouse/low-stock", "/warehouse/materials",
            "/warehouse/materials/add", "/warehouse/scan", "/warehouse/mr", "/warehouse/mr/new",
            "/warehouse/equipment", "/warehouse/equipment/add", "/warehouse/equipment/loans",
            "/laporan", "/laporan/form", "/dokumen", "/dokumen/form",
            "/absensi", "/absensi/form", "/absensi/admin", "/absensi/rekap",
            "/tenaga-kerja", "/tenaga-kerja/form", "/cuaca",
            "/billing", "/billing/expired", "/pricing", "/account/device", "/account/password", "/download", "/offline", "/about", "/splash",
        ]
        for url in routes:
            with self.subTest(url=url):
                res = c.get(url)
                self.assertEqual(res.status_code, 200, f"Unexpected status {res.status_code} on {url}")

    def test_legacy_v5_database_migrates_cleanly_to_v6(self):
        import shutil
        from pathlib import Path
        from sitex import create_app

        src_db = Path(__file__).resolve().parent.parent / "data" / "sitex_inventaris.db"
        if not src_db.exists():
            self.skipTest("Legacy sitex_inventaris.db not present")
        copied_db = self.tmp_path / "legacy_copy.db"
        shutil.copy2(src_db, copied_db)
        migrated_app = create_app("testing", {
            "DB_PATH": copied_db,
            "DATA_DIR": self.tmp_path,
            "UPLOAD_DIR": self.tmp_path / "muploads",
            "DOCUMENT_DIR": self.tmp_path / "mdocs",
            "EXPORT_DIR": self.tmp_path / "mexports",
        })
        conn = open_connection(copied_db)
        try:
            ver = conn.execute("SELECT MAX(version) v FROM schema_version").fetchone()["v"]
            self.assertEqual(ver, 8)
            cols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
            self.assertIn("active_device_hash", cols)
            self.assertIn("subscription_status", cols)
            dev_cols = [r[1] for r in conn.execute("PRAGMA table_info(user_devices)").fetchall()]
            self.assertIn("session_hash", dev_cols)
            proj_cols = [r[1] for r in conn.execute("PRAGMA table_info(projects)").fetchall()]
            self.assertIn("adm4_code", proj_cols)
            pay_cols = [r[1] for r in conn.execute("PRAGMA table_info(payments)").fetchall()]
            self.assertIn("qris_payload", pay_cols)
            prt = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='password_reset_tokens'").fetchone()
            self.assertIsNotNone(prt)
            admin_row = conn.execute("SELECT username FROM users WHERE role='admin'").fetchone()
            if admin_row:
                self.assertEqual(admin_row["username"], "sitex")
        finally:
            conn.close()
        self.assertEqual(migrated_app.test_client().get("/healthz").status_code, 200)

    def test_undo_restores_deleted_rab_item_and_daily_report_with_photo(self):
        uid = self.register_user("undo_user", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "undo_user")
        csrf = self.get_csrf(c, "/projects/new")

        c.post("/projects/new", data={"csrf_token": csrf, "nama": "Proyek Undo Uji"})
        conn = open_connection(self.db_path)
        try:
            pid = conn.execute("SELECT id FROM projects WHERE owner_id=?", (uid,)).fetchone()["id"]
        finally:
            conn.close()

        # 1) Create RAB item -> delete -> undo -> restored
        c.post(f"/rab/project/{pid}/item/new", data={
            "csrf_token": csrf,
            "kode": "A.1",
            "uraian": "Cor Beton Sloof K-225",
            "volume": "5",
            "satuan": "m3",
            "harga_satuan": "1000000",
        })
        conn = open_connection(self.db_path)
        try:
            iid = conn.execute("SELECT id FROM rab_items WHERE project_id=? AND owner_id=?", (pid, uid)).fetchone()["id"]
        finally:
            conn.close()

        c.post(f"/rab/item/{iid}/delete", data={"csrf_token": csrf})
        conn = open_connection(self.db_path)
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) c FROM rab_items WHERE project_id=? AND owner_id=?", (pid, uid)).fetchone()["c"],
                0,
            )
        finally:
            conn.close()

        res_undo_rab = c.post("/undo", data={"csrf_token": csrf}, follow_redirects=True)
        self.assertEqual(res_undo_rab.status_code, 200)
        conn = open_connection(self.db_path)
        try:
            restored_rab = conn.execute(
                "SELECT uraian, volume FROM rab_items WHERE project_id=? AND owner_id=?", (pid, uid)
            ).fetchone()
            self.assertIsNotNone(restored_rab)
            self.assertEqual(restored_rab["uraian"], "Cor Beton Sloof K-225")
            self.assertEqual(restored_rab["volume"], 5.0)
        finally:
            conn.close()

        # 2) Create Daily Report with photo -> delete -> undo -> report & photo restored
        c.post(
            "/laporan/form",
            data={
                "csrf_token": csrf,
                "project_id": str(pid),
                "date": date.today().isoformat(),
                "weather": "Cerah",
                "worker_count": "8",
                "pic": "Mandor Budi",
                "activities": "Pemasangan bekisting balok",
                "status": "Final",
                "photos": (self.make_png_bytes(), "lapangan.png"),
            },
            content_type="multipart/form-data",
        )
        conn = open_connection(self.db_path)
        try:
            rep = conn.execute("SELECT id FROM reports WHERE project_id=? AND owner_id=?", (pid, uid)).fetchone()
            self.assertIsNotNone(rep)
            rid = rep["id"]
            photo_before = conn.execute("SELECT file_name FROM report_photos WHERE report_id=?", (rid,)).fetchone()
            self.assertIsNotNone(photo_before)
        finally:
            conn.close()

        c.post(f"/laporan/{rid}/delete", data={"csrf_token": csrf})
        conn = open_connection(self.db_path)
        try:
            self.assertIsNone(conn.execute("SELECT id FROM reports WHERE id=?", (rid,)).fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) c FROM report_photos WHERE report_id=?", (rid,)).fetchone()["c"], 0)
        finally:
            conn.close()

        res_undo_rep = c.post("/undo", data={"csrf_token": csrf}, follow_redirects=True)
        self.assertEqual(res_undo_rep.status_code, 200)
        conn = open_connection(self.db_path)
        try:
            restored_rep = conn.execute("SELECT activities FROM reports WHERE id=? AND owner_id=?", (rid, uid)).fetchone()
            restored_photo = conn.execute("SELECT file_name FROM report_photos WHERE report_id=?", (rid,)).fetchone()
            self.assertIsNotNone(restored_rep)
            self.assertEqual(restored_rep["activities"], "Pemasangan bekisting balok")
            self.assertIsNotNone(restored_photo)
            self.assertEqual(restored_photo["file_name"], photo_before["file_name"])
        finally:
            conn.close()
        # Restored private upload photo still serves cleanly (HTTP 200)
        with c.get(f"/files/reports/{restored_photo['file_name']}") as photo_resp:
            self.assertEqual(photo_resp.status_code, 200)

    def test_dashboard_onboarding_and_attention_budget_summary(self):
        uid = self.register_user("onboard_user", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "onboard_user")

        # Empty account: onboarding 3 steps shown (0/3 selesai)
        dash0 = c.get("/").get_data(as_text=True)
        self.assertIn("Langkah Awal (0/3 selesai)", dash0)
        self.assertIn("1. Buat Proyek", dash0)
        self.assertIn("2. Isi RAB", dash0)
        self.assertIn("3. Laporan Pertama", dash0)

        csrf = self.get_csrf(c, "/projects/new")
        c.post("/projects/new", data={"csrf_token": csrf, "nama": "Ruko 3 Lantai", "status": "Berjalan"})
        conn = open_connection(self.db_path)
        try:
            pid = conn.execute("SELECT id FROM projects WHERE owner_id=?", (uid,)).fetchone()["id"]
        finally:
            conn.close()

        dash1 = c.get("/").get_data(as_text=True)
        self.assertIn("Langkah Awal (1/3 selesai)", dash1)

        # Add overbudget RAB item & an open finding so project shows in "Proyek yang Membutuhkan Perhatian"
        c.post(f"/rab/project/{pid}/item/new", data={
            "csrf_token": csrf,
            "uraian": "Galian Tanah",
            "volume": "2",
            "satuan": "m3",
            "harga_satuan": "100000",
            "realisasi": "350000",
        })
        c.post("/temuan/new", data={
            "csrf_token": csrf,
            "project_id": str(pid),
            "judul": "Besi tulangan belum diikat",
            "deskripsi": "Area balok B1 perlu kawat bendrat tambahan",
            "prioritas": "Tinggi",
        })
        c.post("/laporan/form", data={
            "csrf_token": csrf,
            "project_id": str(pid),
            "date": date.today().isoformat(),
            "activities": "Pemasangan bekisting pondasi",
            "status": "Final",
        })

        dash3 = c.get("/").get_data(as_text=True)
        self.assertNotIn("Langkah Awal (", dash3)
        self.assertIn("Ruko 3 Lantai", dash3)
        self.assertIn("Realisasi melebihi anggaran RAB", dash3)
        self.assertIn("temuan belum selesai", dash3)
        self.assertIn("Sisa Anggaran RAB", dash3)

    def test_project_detail_six_tabs_and_kurva_s_svg(self):
        uid = self.register_user("tabs_user", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "tabs_user")
        csrf = self.get_csrf(c, "/projects/new")

        start_past = (date.today() - timedelta(days=14)).isoformat()
        c.post("/projects/new", data={"csrf_token": csrf, "nama": "Jembatan Desa", "tanggal_mulai": start_past})
        conn = open_connection(self.db_path)
        try:
            pid = conn.execute("SELECT id FROM projects WHERE owner_id=?", (uid,)).fetchone()["id"]
        finally:
            conn.close()

        c.post(f"/engineering/pm/project/{pid}/task/create", data={
            "csrf_token": csrf,
            "name": "Abutment Beton",
            "start_date": start_past,
            "duration": "28",
            "weight": "100",
        })

        for tab in ("ringkasan", "rab", "jadwal", "laporan", "material", "temuan"):
            with self.subTest(tab=tab):
                resp = c.get(f"/projects/{pid}?tab={tab}")
                self.assertEqual(resp.status_code, 200)
                body = resp.get_data(as_text=True)
                self.assertIn("Jembatan Desa", body)
                if tab in ("ringkasan", "jadwal"):
                    self.assertIn("<svg", body)
                    self.assertIn("Rencana Kumulatif", body)
                    self.assertIn("Realisasi Kumulatif", body)
                if tab == "jadwal":
                    self.assertTrue(
                        any(w in body for w in ("TERLAMBAT", "SESUAI RENCANA", "LEBIH CEPAT", "BELUM ADA")),
                        f"Missing schedule deviation summary on jadwal tab",
                    )

    def test_last_project_id_smart_default_and_no_emojis_in_main_pages(self):
        uid = self.register_user("smart_user", activate_days=30)
        c = self.app.test_client()
        self.login_client(c, "smart_user")
        csrf = self.get_csrf(c, "/projects/new")

        c.post("/projects/new", data={"csrf_token": csrf, "nama": "Proyek Alpha"})
        c.post("/projects/new", data={"csrf_token": csrf, "nama": "Proyek Beta"})
        conn = open_connection(self.db_path)
        try:
            rows = conn.execute("SELECT id, nama FROM projects WHERE owner_id=? ORDER BY id ASC", (uid,)).fetchall()
            pid_alpha, pid_beta = rows[0]["id"], rows[1]["id"]
        finally:
            conn.close()

        # Visiting Proyek Alpha remembers it as smart default
        c.get(f"/projects/{pid_alpha}")
        rab_html = c.get("/rab").get_data(as_text=True)
        lap_html = c.get("/laporan/form").get_data(as_text=True)
        self.assertRegex(rab_html, rf'<option value="{pid_alpha}"\s+selected>')
        self.assertRegex(lap_html, rf'<option value="{pid_alpha}"\s+selected>')

        # Visiting Proyek Beta updates smart default
        c.get(f"/projects/{pid_beta}")
        rab_html_2 = c.get("/rab").get_data(as_text=True)
        lap_html_2 = c.get("/laporan/form").get_data(as_text=True)
        self.assertRegex(rab_html_2, rf'<option value="{pid_beta}"\s+selected>')
        self.assertRegex(lap_html_2, rf'<option value="{pid_beta}"\s+selected>')

        emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
        for path in ("/", "/splash", "/about", "/pricing", "/download", "/offline", "/projects", f"/projects/{pid_beta}", "/rab", "/laporan", "/laporan/form", "/cuaca", "/warehouse/scan", "/account/password", "/billing", "/billing/expired"):
            html = c.get(path).get_data(as_text=True)
            self.assertEqual(emoji_re.findall(html), [], f"Unexpected emoji found in rendered HTML of {path}")

    def test_public_landing_website_seo_retro_theme_and_about_roles(self):
        # Anonymous browser visitor gets public Retro Web landing page at / and /splash
        anon = self.app.test_client()
        landing = anon.get("/")
        self.assertEqual(landing.status_code, 200)
        landing_html = landing.get_data(as_text=True)
        self.assertIn("SITEX", landing_html)
        self.assertIn("INVENTARIS", landing_html)
        self.assertIn("OLD SCHOOL RETRO VIBES", landing_html)
        self.assertIn("HELLO!", landing_html)
        self.assertIn("Pixelify Sans", landing_html)
        self.assertIn("VT323", landing_html)
        self.assertIn("Silkscreen", landing_html)
        self.assertIn("fonts.css", landing_html)
        self.assertNotIn("Space Mono", landing_html)
        self.assertIn("Rp 9.900", landing_html)
        self.assertIn('name="description"', landing_html)
        self.assertIn("application/ld+json", landing_html)
        for dev_name in (
            "Aldy Feryangsa Aly",
            "Rafliandra Mirza Ardinova",
            "Nadira Juliana",
            "Haikal",
            "Aninda Nurrizki Lutfieta",
        ):
            self.assertIn(dev_name, landing_html)
        splash_html = anon.get("/splash").get_data(as_text=True)
        for dev_name in (
            "Aldy Feryangsa Aly",
            "Rafliandra Mirza Ardinova",
            "Nadira Juliana",
            "Haikal",
            "Aninda Nurrizki Lutfieta",
        ):
            self.assertIn(dev_name, splash_html)

        # SEO endpoints work for search engines & browsers
        robots = anon.get("/robots.txt")
        self.assertEqual(robots.status_code, 200)
        self.assertIn("Sitemap:", robots.get_data(as_text=True))

        sitemap = anon.get("/sitemap.xml")
        self.assertEqual(sitemap.status_code, 200)
        sitemap_xml = sitemap.get_data(as_text=True)
        self.assertIn("<urlset", sitemap_xml)
        self.assertIn("/about</loc>", sitemap_xml)
        self.assertIn("/pricing</loc>", sitemap_xml)

        manifest = anon.get("/manifest.webmanifest")
        self.assertEqual(manifest.status_code, 200)
        mjson = manifest.get_json()
        self.assertEqual(mjson["short_name"], "SiteX")
        self.assertTrue(any(ic.get("sizes") == "192x192" for ic in mjson["icons"]))
        self.assertTrue(any(ic.get("sizes") == "512x512" for ic in mjson["icons"]))

        # About Us displays Aldy Feryangsa Aly as Project Leader and Nadira Juliana as Warehouse
        about = anon.get("/about")
        self.assertEqual(about.status_code, 200)
        about_html = about.get_data(as_text=True)
        self.assertRegex(about_html, r"01\s*&bull;\s*PROJECT LEADER[\s\S]*?Aldy Feryangsa Aly")
        self.assertRegex(about_html, r"03\s*&bull;\s*WAREHOUSE[\s\S]*?Nadira Juliana")
        self.assertIn("retro-window-cream", about_html)

        # Retro Web CSS palette & self-hosted pixel fonts present
        css_res = anon.get("/static/css/app.css")
        self.assertEqual(css_res.status_code, 200)
        css_txt = css_res.get_data(as_text=True)
        for token in ("#12122E", "#523B92", "#F27824", "#EB7B2D", "#36BDB0", "#F8F1DE", "#5B9193", "#10373A", "VT323", "Pixelify Sans", "Silkscreen"):
            self.assertIn(token, css_txt)
        self.assertNotIn("Space Mono", css_txt)
        css_res.close()

        fonts_css = anon.get("/static/css/fonts.css")
        self.assertEqual(fonts_css.status_code, 200)
        fonts_txt = fonts_css.get_data(as_text=True)
        for fam in ("Pixelify Sans", "Silkscreen", "VT323"):
            self.assertIn(fam, fonts_txt)
        fonts_css.close()

        for font_file in ("vt323_400_latin.woff2", "pixelify_sans_700_latin.woff2", "silkscreen_700_latin.woff2"):
            fres = anon.get(f"/static/fonts/{font_file}")
            self.assertEqual(fres.status_code, 200)
            fres.close()
