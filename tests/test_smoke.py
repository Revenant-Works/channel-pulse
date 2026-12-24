from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import database as db
import owner_youtube
import security
import services
import updater
import updates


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

    def test_deep_analytics_endpoint_summarizes_tracked_videos(self):
        channel_id = db.create_channel("youtube", "@sample", "sample")
        now = datetime.now(timezone.utc)
        for index in range(3):
            video_id = db.upsert_video(channel_id, {
                "platform_video_id": f"sample-{index}",
                "url": f"https://example.com/watch/{index}",
                "title": f"Sample video {index}",
                "caption": "sample caption",
                "published_at": (now - timedelta(days=index + 1, hours=2)).isoformat(timespec="seconds"),
                "duration": 25 + index * 8,
                "format_label": "Compilation clip" if index else "Original story",
            })
            db.insert_video_snapshot(video_id, {
                "views": (index + 1) * 100,
                "likes": (index + 1) * 8,
                "comments": index,
                "shares": index,
                "saves": 0,
            })
        response = self.client.get("/api/analytics")
        self.assertEqual(response.status_code, 200)
        analytics = response.get_json()["analytics"]
        self.assertEqual(analytics["summary"]["count"], 3)
        self.assertEqual(analytics["summary"]["total_views"], 600)
        self.assertEqual(len(analytics["hours"]), 24)
        self.assertEqual(len(analytics["weekdays"]), 7)
        self.assertIn("fastest_rising", analytics["momentum"])
        self.assertTrue(any(row["label"] == "Compilation clip" and row["count"] == 2 for row in analytics["formats"]))
        detail = self.client.get("/api/videos/1").get_json()["video"]
        self.assertIn("likes_per_1000_views", detail)
        self.assertIn("channel_view_rank", detail)

    def test_update_check_endpoint_summarizes_release_and_compares_versions(self):
        release_body = "Update release.\n\n## Added\n- Automatic update checking\n\n## Windows x64 checksums\n```text\nSHA256 ChaosTracker-portable.zip\n" + "a" * 64 + "\n```"
        fake_release = {
            "tag": "v9.9.9",
            "version": "9.9.9",
            "name": "Test release",
            "body": release_body,
            "notes_summary": updates.summarize_release_notes(release_body),
            "html_url": "https://example.com/release",
            "published_at": "2026-01-01T00:00:00Z",
            "assets": {
                "ChaosTracker-portable.zip": {
                    "name": "ChaosTracker-portable.zip",
                    "size": 100,
                    "download_url": "https://example.com/download.zip",
                    "digest": "sha256:" + "a" * 64,
                }
            },
        }
        old_fetch = updates.fetch_latest_release
        old_state = copy.deepcopy(updates.STATE)
        updates.fetch_latest_release = lambda: fake_release
        try:
            response = self.client.post("/api/updates/check", json={})
            self.assertEqual(response.status_code, 200)
            update = response.get_json()["update"]
            self.assertTrue(update["update_available"])
            self.assertEqual(update["latest_version"], "9.9.9")
            self.assertEqual(update["asset"]["digest"], "sha256:" + "a" * 64)
            self.assertIn("Automatic update checking", update["release"]["notes_summary"])
            self.assertNotIn("Added", update["release"]["notes_summary"])
            self.assertNotIn("a" * 64, update["release"]["notes_summary"])
            self.assertTrue(updates.version_key("1.10.0") > updates.version_key("1.9.9"))
        finally:
            updates.fetch_latest_release = old_fetch
            updates.STATE.clear()
            updates.STATE.update(old_state)

    def test_whats_new_marker_is_returned_and_dismissed_once(self):
        marker = db.DATA_DIR / "whats-new.json"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"version": "9.9.9", "notes_summary": ["Test update note"]}), encoding="utf-8")
        response = self.client.get("/api/updates/whats-new")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["pending"]["version"], "9.9.9")
        response = self.client.post("/api/updates/whats-new/dismiss", json={})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.client.get("/api/updates/whats-new").get_json()["pending"])

    def test_portable_updater_replaces_install_tree(self):
        root = Path(self.tmp.name) / "portable-test"
        install = root / "ChaosTracker"
        (install / "_internal").mkdir(parents=True)
        (install / "ChaosTracker.exe").write_text("old", encoding="utf-8")
        (install / "ChaosTrackerUpdater.exe").write_text("old updater", encoding="utf-8")
        (install / "_internal" / "old.txt").write_text("old", encoding="utf-8")
        (install / "user-note.txt").write_text("keep me", encoding="utf-8")
        package = root / "update.zip"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("ChaosTracker/ChaosTracker.exe", "new")
            archive.writestr("ChaosTracker/ChaosTrackerUpdater.exe", "new updater")
            archive.writestr("ChaosTracker/_internal/new.txt", "new")
        updater.replace_portable_install(package, install)
        self.assertEqual((install / "ChaosTracker.exe").read_text(encoding="utf-8"), "new")
        self.assertEqual((install / "ChaosTrackerUpdater.exe").read_text(encoding="utf-8"), "new updater")
        self.assertEqual((install / "user-note.txt").read_text(encoding="utf-8"), "keep me")
        self.assertTrue((install / "_internal" / "new.txt").exists())
        self.assertFalse((install / "_internal" / "old.txt").exists())
        self.assertEqual(list(root.glob("*.update-backup-*")), [])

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
