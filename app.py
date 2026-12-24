from __future__ import annotations

import html
import os
import threading
import time
from datetime import datetime, timezone

from flask import Flask, jsonify, request, send_from_directory

import database as db
import owner_youtube
import services
import updates
from security import is_protected, protect_secret

app = Flask(__name__, static_folder="static", static_url_path="")
AUTO_LOOP_STARTED = False


def json_error(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/dashboard")
@app.get("/dashboard/")
def dashboard():
    return send_from_directory(app.static_folder, "dashboard.html")


@app.get("/api/status")
def api_status():
    return jsonify({"ok": True, **services.status(), "desktop_instance": os.environ.get("TRACKER_DESKTOP_INSTANCE") == "1"})


@app.get("/api/updates/status")
def api_update_status():
    return jsonify({"ok": True, "update": updates.public_state()})


@app.post("/api/updates/check")
def api_update_check():
    try:
        return jsonify({"ok": True, "update": updates.check_for_update()})
    except Exception as exc:
        return json_error(f"Update check failed: {exc}", 502)


@app.post("/api/updates/download")
def api_update_download():
    payload = request.get_json(silent=True) or {}
    if not updates.valid_token(payload):
        return json_error("Invalid update action token", 403)
    try:
        return jsonify({"ok": True, "update": updates.start_download()})
    except Exception as exc:
        return json_error(str(exc))


@app.post("/api/updates/apply")
def api_update_apply():
    payload = request.get_json(silent=True) or {}
    if not updates.valid_token(payload):
        return json_error("Invalid update action token", 403)
    try:
        return jsonify({"ok": True, "update": updates.apply_update()})
    except Exception as exc:
        return json_error(str(exc))


@app.get("/api/updates/whats-new")
def api_update_whats_new():
    return jsonify({"ok": True, "pending": updates.pending_whats_new()})


@app.post("/api/updates/whats-new/dismiss")
def api_update_whats_new_dismiss():
    updates.dismiss_whats_new()
    return jsonify({"ok": True})


@app.get("/api/overview")
def api_overview():
    return jsonify({"ok": True, **services.overview()})


@app.get("/api/channels")
def api_channels():
    return jsonify({"ok": True, "channels": [services.channel_summary(ch) for ch in db.list_channels()]})


@app.post("/api/channels")
def api_add_channel():
    payload = request.get_json(silent=True) or {}
    value = (payload.get("input") or payload.get("url") or payload.get("handle") or "").strip()
    platform = payload.get("platform") or None
    if not value:
        return json_error("Enter a channel handle, username, or URL")
    try:
        result = services.add_channel(value, platform=platform, start=True)
        return jsonify({"ok": True, **result})
    except Exception as exc:
        return json_error(str(exc))


@app.delete("/api/channels/<int:channel_id>")
def api_delete_channel(channel_id: int):
    if not db.get_channel(channel_id):
        return json_error("Channel not found", 404)
    db.delete_channel(channel_id)
    return jsonify({"ok": True})


@app.get("/api/channels/<int:channel_id>")
def api_channel_detail(channel_id: int):
    try:
        return jsonify({"ok": True, **services.channel_detail(channel_id)})
    except ValueError as exc:
        return json_error(str(exc), 404)


@app.post("/api/channels/<int:channel_id>/refresh")
def api_refresh_channel(channel_id: int):
    if not db.get_channel(channel_id):
        return json_error("Channel not found", 404)
    payload = request.get_json(silent=True) or {}
    max_videos = payload.get("max_videos")
    try:
        job_id = services.start_refresh(channel_id, max_videos=max_videos)
        return jsonify({"ok": True, "job_id": job_id, "already_running": bool(job_id)})
    except Exception as exc:
        return json_error(str(exc))


@app.post("/api/refresh-all")
def api_refresh_all():
    payload = request.get_json(silent=True) or {}
    return jsonify({"ok": True, "job_ids": services.refresh_all(max_videos=payload.get("max_videos"))})


@app.get("/api/videos")
def api_videos():
    channel_id = request.args.get("channel_id", type=int)
    videos = services.list_videos(channel_id)
    return jsonify({"ok": True, "videos": videos, "count": len(videos)})


@app.get("/api/videos/<int:video_id>")
def api_video_detail(video_id: int):
    try:
        return jsonify({"ok": True, **services.video_detail(video_id)})
    except ValueError as exc:
        return json_error(str(exc), 404)


@app.get("/api/comparisons")
def api_comparisons():
    rows = services.comparisons()
    return jsonify({"ok": True, "comparisons": rows, "count": len(rows)})


@app.get("/api/calendar")
def api_calendar():
    rows = services.calendar_entries()
    return jsonify({"ok": True, "items": rows, "count": len(rows)})


@app.post("/api/import-calendar")
def api_import_calendar():
    count = services.import_posting_calendar()
    matched = services.match_videos_to_calendar()
    return jsonify({"ok": True, "imported": count, "matched": matched})


@app.get("/api/analytics")
def api_analytics():
    return jsonify({"ok": True, "analytics": services.analytics()})


@app.get("/api/insights")
def api_insights():
    return jsonify({"ok": True, "insights": services.global_insights()})


@app.get("/api/jobs/<int:job_id>")
def api_job(job_id: int):
    job = db.get_job(job_id)
    if not job:
        return json_error("Job not found", 404)
    return jsonify({"ok": True, "job": job})


@app.get("/api/jobs")
def api_jobs():
    with db.connect() as conn:
        jobs = db.rows(conn, "SELECT * FROM sync_jobs ORDER BY id DESC LIMIT 30")
    return jsonify({"ok": True, "jobs": jobs})


@app.get("/api/settings")
def api_get_settings():
    key = services.get_youtube_api_key() or ""
    return jsonify({
        "ok": True,
        "settings": {
            "youtube_api_key_configured": bool(key),
            "youtube_api_key_masked": ("…" + key[-4:]) if len(key) >= 4 else "",
            "max_videos_per_channel": int(db.get_setting("max_videos_per_channel", "100") or 100),
            "auto_refresh_minutes": int(db.get_setting("auto_refresh_minutes", "30") or 30),
            "clip_calendar_path": db.get_setting("clip_calendar_path", ""),
            "format_rules": db.get_setting("format_rules", ""),
        },
    })


@app.post("/api/settings")
def api_save_settings():
    payload = request.get_json(silent=True) or {}
    if "youtube_api_key" in payload:
        value = (payload.get("youtube_api_key") or "").strip()
        db.set_setting("youtube_api_key", protect_secret(value) if value else None)
    if "max_videos_per_channel" in payload:
        try:
            value = max(10, min(500, int(payload.get("max_videos_per_channel") or 100)))
            db.set_setting("max_videos_per_channel", str(value))
        except Exception:
            return json_error("max_videos_per_channel must be a number")
    if "auto_refresh_minutes" in payload:
        try:
            value = max(0, min(1440, int(payload.get("auto_refresh_minutes") or 30)))
            db.set_setting("auto_refresh_minutes", str(value))
        except Exception:
            return json_error("auto_refresh_minutes must be a number")
    if "clip_calendar_path" in payload:
        value = (payload.get("clip_calendar_path") or "").strip()
        db.set_setting("clip_calendar_path", value or None)
    if "format_rules" in payload:
        value = (payload.get("format_rules") or "").strip()
        db.set_setting("format_rules", value or None)
    return api_get_settings()


@app.get("/api/connections")
def api_connections():
    return jsonify({
        "ok": True,
        "connections": {
            "youtube": owner_youtube.public_connection_status(),
            "tiktok": {
                "platform": "tiktok",
                "status": "not_available",
                "connected": False,
                "message": "TikTok owner analytics require the official Login Kit or explicit Studio exports; browser cookies are never copied.",
            },
        },
    })


@app.post("/api/connections/youtube/config")
def api_youtube_connection_config():
    payload = request.get_json(silent=True) or {}
    try:
        return jsonify({"ok": True, "connection": owner_youtube.save_client_config(payload.get("client_id"), payload.get("client_secret"))})
    except Exception as exc:
        return json_error(str(exc))


@app.post("/api/connections/youtube/start")
def api_youtube_connection_start():
    try:
        result = owner_youtube.begin_auth(open_browser=True)
        return jsonify({"ok": True, "auth_url": result["url"]})
    except Exception as exc:
        return json_error(str(exc))


def run_owner_youtube_sync(job_id: int) -> None:
    try:
        result = owner_youtube.sync_owner_analytics()
        warning_text = f"; warnings: {'; '.join(result.get('warnings') or [])}" if result.get("warnings") else ""
        db.finish_job(job_id, "success", f"Synced owner analytics for {result.get('video_rows', 0)} videos across {result.get('daily_rows', 0)} days{warning_text}")
    except Exception as exc:
        db.finish_job(job_id, "failed", str(exc)[:500])
        db.upsert_connection("youtube", {"last_error": str(exc)[:500]})


def start_owner_youtube_sync() -> int:
    connection = db.get_connection("youtube")
    if not connection or connection.get("status") != "connected":
        raise ValueError("YouTube is not connected")
    with db.connect() as conn:
        existing = db.row(
            conn,
            "SELECT id FROM sync_jobs WHERE platform='youtube' AND job_type='owner_sync' AND status='running' ORDER BY id DESC LIMIT 1",
        )
        if existing:
            return int(existing["id"])
    job_id = db.create_job(None, "youtube", "owner_sync")
    threading.Thread(target=run_owner_youtube_sync, args=(job_id,), daemon=True).start()
    return job_id


@app.post("/api/connections/youtube/sync")
def api_youtube_connection_sync():
    try:
        job_id = start_owner_youtube_sync()
        return jsonify({"ok": True, "job_id": job_id, "started": True})
    except Exception as exc:
        return json_error(str(exc))


@app.post("/api/connections/youtube/disconnect")
def api_youtube_connection_disconnect():
    owner_youtube.disconnect()
    return jsonify({"ok": True, "connection": owner_youtube.public_connection_status()})


@app.get("/oauth/youtube/callback")
def youtube_oauth_callback():
    error = request.args.get("error")
    if error:
        message = "Google sign-in was cancelled or failed: " + error
        return oauth_callback_page("YouTube connection failed", message, False), 400
    try:
        status = owner_youtube.complete_auth(request.args.get("state"), request.args.get("code"))
        start_owner_youtube_sync()
        name = status.get("display_name") or "your YouTube channel"
        return oauth_callback_page("YouTube connected", f"{name} is now connected and the first analytics sync has started. You can close this tab and return to Chaos Tracker.", True)
    except Exception as exc:
        return oauth_callback_page("YouTube connection failed", str(exc), False), 400


def oauth_callback_page(title: str, message: str, ok: bool) -> str:
    color = "#78d68b" if ok else "#ff6878"
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>
    <style>body{{background:#080a0a;color:#f1f3ee;font-family:Segoe UI,sans-serif;display:grid;place-items:center;height:100vh;margin:0}}.box{{max-width:520px;border:1px solid #292e2e;background:#111414;padding:28px;border-radius:8px}}h1{{color:{color};font-size:24px;margin:0 0 10px}}p{{color:#9aa197;line-height:1.5}}</style></head>
    <body><div class='box'><h1>{html.escape(title)}</h1><p>{html.escape(message)}</p></div></body></html>"""


def auto_refresh_loop():
    while True:
        time.sleep(60)
        try:
            minutes = int(db.get_setting("auto_refresh_minutes", "30") or 30)
            if minutes <= 0:
                continue
            cutoff = time.time() - minutes * 60
            for channel in db.list_channels():
                last = channel.get("last_sync_at")
                stale = True
                if last:
                    try:
                        stale = datetime.fromisoformat(last.replace("Z", "+00:00")).timestamp() < cutoff
                    except Exception:
                        stale = True
                if stale:
                    services.start_refresh(int(channel["id"]))
            connection = db.get_connection("youtube")
            if connection and connection.get("status") == "connected":
                owner_stale = True
                last_owner_sync = connection.get("last_sync_at")
                if last_owner_sync:
                    try:
                        owner_stale = datetime.fromisoformat(last_owner_sync.replace("Z", "+00:00")).timestamp() < time.time() - 6 * 3600
                    except Exception:
                        owner_stale = True
                if owner_stale:
                    start_owner_youtube_sync()
        except Exception:
            pass


def start_background_services():
    global AUTO_LOOP_STARTED
    if AUTO_LOOP_STARTED:
        return
    AUTO_LOOP_STARTED = True
    threading.Thread(target=auto_refresh_loop, daemon=True, name="auto-refresh").start()


def create_app():
    db.init_db()
    raw_api_key = db.get_setting("youtube_api_key")
    if raw_api_key and not is_protected(raw_api_key):
        db.set_setting("youtube_api_key", protect_secret(raw_api_key))
    db.mark_stale_jobs()
    start_background_services()
    return app


created_app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("TRACKER_PORT", "8795"))
    created_app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
