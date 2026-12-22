from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

import database as db
import owner_youtube
import security
import services


class TrackerSmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.old_data_dir = db.DATA_DIR
        self.old_db_path = db.DB_PATH
        db.DATA_DIR = root / "data"
        db.DB_PATH = db.DATA_DIR / "tracker.db"
        db.init_db()
        import app as app_module

        self.client = app_module.created_app.test_client()

    def tearDown(self):
        db.DATA_DIR = self.old_data_dir
        db.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def test_first_run_has_no_seeded_channels_or_personal_data(self):
        response = self.client.get("/api/overview")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["channels"], [])
        self.assertEqual(payload["total_channels"], 0)


    def test_home_and_dashboard_routes_are_separate(self):
        home = self.client.get("/")
        dashboard = self.client.get("/dashboard")
        self.assertEqual(home.status_code, 200)
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Know what is working across YouTube and TikTok", home.data)
        self.assertIn(b"Creator command center", dashboard.data)
        self.assertIn(b'href="/dashboard"', home.data)
        home.close()
        dashboard.close()

    def test_settings_include_universal_calendar_and_format_rules(self):
        response = self.client.get("/api/settings")
        self.assertEqual(response.status_code, 200)
        settings = response.get_json()["settings"]
        self.assertIn("clip_calendar_path", settings)
        self.assertIn("format_rules", settings)
        self.assertEqual(settings["clip_calendar_path"], "")
        self.assertEqual(settings["format_rules"], "")

    def test_posting_calendar_import_uses_user_format_rules(self):
        calendar = Path(self.tmp.name) / "calendar.json"
        calendar.write_text(json.dumps({
            "items": [{
                "id": "story_test_ep1",
                "caption_text": "A test episode",
                "hook_text": "TEST HOOK",
                "platform_status": {"tiktok": "scheduled", "youtube": "scheduled"},
            }]
        }), encoding="utf-8")
        response = self.client.post("/api/settings", json={
            "clip_calendar_path": str(calendar),
            "format_rules": "story_test=Test Story",
        })
        self.assertEqual(response.status_code, 200)
        response = self.client.post("/api/import-calendar", json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["imported"], 1)
        items = self.client.get("/api/calendar").get_json()["items"]
        self.assertEqual(items[0]["format_label"], "Test Story")

    def test_oauth_redirect_uri_follows_configured_port(self):
        old_port = os.environ.get("TRACKER_PORT")
        old_base = os.environ.get("TRACKER_PUBLIC_BASE_URL")
        try:
            os.environ["TRACKER_PORT"] = "8899"
            os.environ.pop("TRACKER_PUBLIC_BASE_URL", None)
            self.assertEqual(owner_youtube.redirect_uri(), "http://127.0.0.1:8899/oauth/youtube/callback")
            os.environ["TRACKER_PUBLIC_BASE_URL"] = "https://tracker.example.com/"
            self.assertEqual(owner_youtube.redirect_uri(), "https://tracker.example.com/oauth/youtube/callback")
        finally:
            if old_port is None:
                os.environ.pop("TRACKER_PORT", None)
            else:
                os.environ["TRACKER_PORT"] = old_port
            if old_base is None:
                os.environ.pop("TRACKER_PUBLIC_BASE_URL", None)
            else:
                os.environ["TRACKER_PUBLIC_BASE_URL"] = old_base

    def test_secret_encryption_round_trip(self):
        token = security.protect_secret("smoke-test-secret")
        self.assertTrue(security.is_protected(token))
        self.assertEqual(security.unprotect_secret(token), "smoke-test-secret")

    def test_generic_format_fallback_has_no_creator_specific_labels(self):
        self.assertEqual(services.infer_format("story_example", None), "Original story")
        self.assertEqual(services.infer_format("clip_example", None), "Compilation clip")
        self.assertEqual(services.infer_format("clip_unknown_creator", None), "Compilation clip")
        self.assertEqual(services.infer_format("case_example", None), "Clip")


if __name__ == "__main__":
    unittest.main()
