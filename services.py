from __future__ import annotations

import json
import math
import os
import re
import statistics
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import database as db
from collectors import tiktok, youtube
from collectors.utils import host_platform, infer_format, normalize_space, parse_iso
from security import is_protected, unprotect_secret

ACTIVE_REFRESHES: set[int] = set()
ACTIVE_LOCK = threading.Lock()


def configured_clip_calendar_path() -> Path | None:
    raw = db.get_setting("clip_calendar_path") or os.environ.get("TRACKER_CLIP_CALENDAR")
    if not raw:
        return None
    return Path(raw).expanduser()


def parse_format_rules(raw: str | None = None) -> list[tuple[str, str]]:
    text = db.get_setting("format_rules") if raw is None else raw
    rules = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        pattern, label = line.split("=", 1)
        pattern = pattern.strip().lower()
        label = label.strip()
        if pattern and label:
            rules.append((pattern, label))
    return rules


def format_label_for(clip_id: str | None, source_key: str | None = None) -> str | None:
    combined = f"{clip_id or ''} {source_key or ''}".lower()
    for pattern, label in parse_format_rules():
        if pattern in combined:
            return label
    return infer_format(clip_id, source_key)


def get_youtube_api_key() -> str | None:
    raw = db.get_setting("youtube_api_key")
    if not raw:
        return None
    if is_protected(raw):
        return unprotect_secret(raw)
    return raw


def detect_platform(value: str, explicit: str | None = None) -> str:
    if explicit in {"youtube", "tiktok"}:
        return explicit
    found = host_platform(value or "")
    if found:
        return found
    raw = (value or "").strip()
    # A bare @name is ambiguous; probe both platforms and use the one that resolves.
    if re.fullmatch(r"@?[A-Za-z0-9._-]{2,}", raw):
        handle = raw.lstrip("@")

        def tiktok_exists():
            try:
                profile = tiktok.scrape_profile({"handle": handle})
                return bool(profile.get("external_id") or profile.get("video_count") is not None or profile.get("followers") is not None)
            except Exception:
                return False

        def youtube_exists():
            try:
                about = youtube.scrape_about({"kind": "handle", "handle": handle, "input": raw})
                return bool(about.get("external_id"))
            except Exception:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            tt_future = pool.submit(tiktok_exists)
            yt_future = pool.submit(youtube_exists)
            tt = tt_future.result()
            yt = yt_future.result()
        if tt and not yt:
            return "tiktok"
        if yt and not tt:
            return "youtube"
        if tt and yt:
            return "youtube"
    return "youtube"


def provisional_handle(platform: str, value: str) -> str:
    if platform == "tiktok":
        return tiktok.parse_input(value)["handle"].lower()
    parsed = youtube.parse_input(value)
    return youtube.provisional_handle(parsed).lower()


def collector_input_for_channel(channel: dict) -> str:
    return channel.get("channel_url") or channel.get("input") or channel.get("handle")


def validate_new_channel(platform: str, value: str) -> None:
    """Reject dead profiles before they become blank watchlist rows."""
    if platform == "tiktok":
        parsed = tiktok.parse_input(value)
        profile = tiktok.scrape_profile(parsed)
        if not (profile.get("external_id") or profile.get("followers") is not None or profile.get("video_count") is not None):
            raise ValueError("TikTok profile was not found or is unavailable")
        return
    parsed = youtube.parse_input(value)
    if parsed["kind"] == "query" and not db.get_setting("youtube_api_key"):
        raise ValueError("Enter an exact YouTube @handle/URL, or add a YouTube API key to search by channel name")
    try:
        about = youtube.scrape_about(parsed)
    except Exception as exc:
        message = str(exc)
        if "404" in message or "Not Found" in message:
            raise ValueError("YouTube channel was not found") from exc
        raise ValueError("Could not verify that YouTube channel right now") from exc
    if not about.get("external_id"):
        raise ValueError("YouTube channel was not found")


def add_channel(value: str, platform: str | None = None, start: bool = True) -> dict:
    platform = detect_platform(value, platform)
    handle = provisional_handle(platform, value)
    existing = db.find_channel(platform, handle)
    if not existing:
        validate_new_channel(platform, value)
    created = False
    if existing:
        channel_id = int(existing["id"])
    else:
        channel_id = db.create_channel(platform, value, handle)
        created = True
    job_id = start_refresh(channel_id) if start else None
    return {"channel_id": channel_id, "created": created, "job_id": job_id, "platform": platform, "handle": handle}


def start_refresh(channel_id: int, max_videos: int | None = None) -> int | None:
    channel = db.get_channel(channel_id)
    if not channel:
        raise ValueError("Channel not found")
    with ACTIVE_LOCK:
        if channel_id in ACTIVE_REFRESHES:
            running = db.running_job_for_channel(channel_id)
            return int(running["id"]) if running else None
        ACTIVE_REFRESHES.add(channel_id)
    job_id = db.create_job(channel_id, channel.get("platform"), "refresh")

    def run():
        try:
            refresh_channel(channel_id, job_id=job_id, max_videos=max_videos)
        finally:
            with ACTIVE_LOCK:
                ACTIVE_REFRESHES.discard(channel_id)

    threading.Thread(target=run, daemon=True, name=f"refresh-{channel_id}").start()
    return job_id


def refresh_channel(channel_id: int, job_id: int | None = None, max_videos: int | None = None) -> dict:
    channel = db.get_channel(channel_id)
    if not channel:
        raise ValueError("Channel not found")
    owns_job = False
    if job_id is None:
        job_id = db.create_job(channel_id, channel.get("platform"), "refresh")
        owns_job = True
    platform = channel["platform"]
    max_videos = int(max_videos or db.get_setting("max_videos_per_channel", "100") or 100)
    api_key = get_youtube_api_key() if platform == "youtube" else None
    try:
        module = youtube if platform == "youtube" else tiktok
        result = module.collect(collector_input_for_channel(channel), max_videos=max_videos, api_key=api_key)
        ch = result["channel"]
        fields = {
            "handle": ch.get("handle") or channel.get("handle"),
            "display_name": ch.get("display_name"),
            "external_id": ch.get("external_id"),
            "channel_url": ch.get("channel_url"),
            "avatar_url": ch.get("avatar_url"),
            "bio": ch.get("bio"),
            "joined_at": ch.get("joined_at"),
            "last_sync_at": db.utc_now(),
            "last_error": None,
            "metadata_json": ch.get("metadata") or {},
        }
        db.update_channel(channel_id, fields)
        db.insert_channel_snapshot(channel_id, ch.get("stats") or {})
        count = 0
        for video in result.get("videos", []):
            if not video.get("platform_video_id"):
                continue
            vid = db.upsert_video(channel_id, video)
            db.insert_video_snapshot(vid, video.get("stats") or {})
            count += 1
        imported = import_posting_calendar(silent=True)
        match_videos_to_calendar()
        message = f"Collected {count} public videos"
        warnings = result.get("warnings") or []
        if imported:
            message += f"; synced {imported} calendar items"
        if warnings:
            message += "; warnings: " + " | ".join(warnings[:3])
        db.finish_job(job_id, "success", message)
        return {"ok": True, "videos": count, "warnings": warnings, "message": message}
    except Exception as exc:
        message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        db.update_channel(channel_id, {"last_error": message[:500], "last_sync_at": db.utc_now()})
        db.finish_job(job_id, "failed", message[:500])
        if owns_job:
            raise
        return {"ok": False, "error": message}


def refresh_all(max_videos: int | None = None) -> list[int]:
    job_ids = []
    for channel in db.list_channels():
        job_id = start_refresh(int(channel["id"]), max_videos=max_videos)
        if job_id:
            job_ids.append(job_id)
    return job_ids


def norm_caption(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def normalize_format_labels() -> None:
    with db.connect() as conn:
        rows = db.rows(conn, "SELECT local_clip_id,source_key FROM calendar_links")
        for row in rows:
            label = format_label_for(row.get("local_clip_id"), row.get("source_key"))
            if not label:
                continue
            conn.execute("UPDATE calendar_links SET format_label=? WHERE local_clip_id=?", (label, row["local_clip_id"]))
            conn.execute("UPDATE videos SET format_label=? WHERE local_clip_id=?", (label, row["local_clip_id"]))


def import_posting_calendar(path: Path | None = None, silent: bool = False) -> int:
    path = path or configured_clip_calendar_path()
    if not path or not path.exists():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return 0
    count = 0
    for item in data.get("items", []):
        clip_id = item.get("id")
        if not clip_id:
            continue
        platform_status = item.get("platform_status") or {}
        if not platform_status:
            continue
        caption = item.get("caption_text") or ""
        title = item.get("hook_text") or caption.split(".")[0] or clip_id.replace("_", " ")
        yt_id = item.get("youtube_video_id")
        yt_url = item.get("youtube_video_url") or item.get("youtube_url")
        if yt_id and not yt_url:
            yt_url = f"https://youtube.com/shorts/{yt_id}"
        db.upsert_calendar_link({
            "local_clip_id": clip_id,
            "title": title,
            "hook_text": item.get("hook_text"),
            "caption_text": caption,
            "source_key": item.get("source_url") or item.get("source_path"),
            "format_label": format_label_for(clip_id, item.get("source_url") or item.get("source_path")),
            "video_path": item.get("video_path"),
            "scheduled_tiktok": item.get("native_scheduled_for") or item.get("scheduled_at"),
            "scheduled_youtube": item.get("youtube_native_scheduled_for") or item.get("youtube_scheduled_at"),
            "tiktok_status": platform_status.get("tiktok"),
            "youtube_status": platform_status.get("youtube"),
            "tiktok_url": item.get("tiktok_video_url") or item.get("tiktok_url"),
            "youtube_url": yt_url,
            "tiktok_video_id": item.get("tiktok_video_id"),
            "youtube_video_id": yt_id,
        })
        count += 1
    normalize_format_labels()
    return count


def link_video_to_clip(video_row: dict, link: dict) -> None:
    db.set_video_local_clip(int(video_row["id"]), link["local_clip_id"], link.get("format_label"))
    column = "tiktok_video_id" if video_row.get("platform") == "tiktok" else "youtube_video_id"
    url_column = "tiktok_url" if video_row.get("platform") == "tiktok" else "youtube_url"
    # Backfill external ids once the public video is matched.
    with db.connect() as conn:
        conn.execute(
            f"UPDATE calendar_links SET {column}=?, {url_column}=COALESCE({url_column},?), updated_at=? WHERE local_clip_id=?",
            (video_row.get("platform_video_id"), video_row.get("url"), db.utc_now(), link["local_clip_id"]),
        )


def match_videos_to_calendar() -> int:
    matched = 0
    with db.connect() as conn:
        links = db.rows(conn, "SELECT * FROM calendar_links")
        videos = db.rows(
            conn,
            """
            SELECT v.*, c.platform, c.handle AS channel_handle
            FROM videos v JOIN channels c ON c.id=v.channel_id
            """,
        )
    links_by_youtube = {l.get("youtube_video_id"): l for l in links if l.get("youtube_video_id")}
    links_by_tiktok = {l.get("tiktok_video_id"): l for l in links if l.get("tiktok_video_id")}
    used_tiktok_clips = {v.get("local_clip_id") for v in videos if v.get("platform") == "tiktok" and v.get("local_clip_id")}
    for video in videos:
        if video.get("local_clip_id"):
            continue
        link = None
        if video.get("platform") == "youtube":
            link = links_by_youtube.get(video.get("platform_video_id"))
        elif video.get("platform") == "tiktok":
            link = links_by_tiktok.get(video.get("platform_video_id"))
            if not link:
                # Older queue rows did not always keep the TikTok id. Fall back to
                # close schedule/caption matches rather than leaving the clip unlinked.
                published = parse_iso(video.get("published_at"))
                if published:
                    best = None
                    best_delta = 999999
                    for candidate in links:
                        if candidate.get("local_clip_id") in used_tiktok_clips:
                            continue
                        sched = parse_iso(candidate.get("scheduled_tiktok"))
                        if not sched:
                            continue
                        delta = abs((published - sched).total_seconds())
                        if delta < best_delta:
                            best = candidate
                            best_delta = delta
                    if best and best_delta <= 360:
                        link = best
            if not link:
                vc = norm_caption(video.get("caption") or video.get("title"))
                if vc:
                    best_score = 0
                    best = None
                    for candidate in links:
                        if candidate.get("local_clip_id") in used_tiktok_clips:
                            continue
                        cc = norm_caption(candidate.get("caption_text") or candidate.get("title"))
                        if not cc:
                            continue
                        score = 100 if vc.startswith(cc[:60]) or cc.startswith(vc[:60]) else 0
                        if not score:
                            shared = len(set(re.findall(r"[a-z0-9]+", (video.get("caption") or "").lower())) & set(re.findall(r"[a-z0-9]+", (candidate.get("caption_text") or "").lower())))
                            score = shared
                        if score > best_score:
                            best_score = score
                            best = candidate
                    if best and best_score >= 5:
                        link = best
        if link:
            link_video_to_clip(video, link)
            if video.get("platform") == "tiktok":
                used_tiktok_clips.add(link["local_clip_id"])
            matched += 1
    return matched


def snapshot_before(conn, table: str, owner_column: str, owner_id: int, cutoff: datetime) -> dict | None:
    return db.row(
        conn,
        f"SELECT * FROM {table} WHERE {owner_column}=? AND captured_at<=? ORDER BY captured_at DESC,id DESC LIMIT 1",
        (owner_id, cutoff.isoformat(timespec="seconds")),
    )


def first_snapshot(conn, table: str, owner_column: str, owner_id: int) -> dict | None:
    return db.row(conn, f"SELECT * FROM {table} WHERE {owner_column}=? ORDER BY captured_at ASC,id ASC LIMIT 1", (owner_id,))


def metric_value(snapshot: dict | None, key: str) -> int:
    return int((snapshot or {}).get(key) or 0)


def enrich_video(conn, video: dict) -> dict:
    latest = db.latest_video_snapshot(conn, int(video["id"])) or {}
    now = datetime.now(timezone.utc)
    day_ago = now - timedelta(hours=24)
    week_ago = now - timedelta(days=7)
    before_day = snapshot_before(conn, "video_snapshots", "video_id", int(video["id"]), day_ago)
    before_week = snapshot_before(conn, "video_snapshots", "video_id", int(video["id"]), week_ago)
    first = first_snapshot(conn, "video_snapshots", "video_id", int(video["id"]))
    published = parse_iso(video.get("published_at"))
    age_hours = max((now - published).total_seconds() / 3600, 0.1) if published else None
    enriched = dict(video)
    enriched.update({
        "views": metric_value(latest, "views"),
        "likes": metric_value(latest, "likes"),
        "comments": metric_value(latest, "comments"),
        "shares": metric_value(latest, "shares"),
        "saves": metric_value(latest, "saves"),
        "captured_at": latest.get("captured_at"),
        "views_24h_delta": metric_value(latest, "views") - metric_value(before_day, "views") if before_day else None,
        "views_7d_delta": metric_value(latest, "views") - metric_value(before_week, "views") if before_week else None,
        "views_since_tracking": metric_value(latest, "views") - metric_value(first, "views") if first else 0,
        "age_hours": age_hours,
    })
    interactions = enriched["likes"] + enriched["comments"] + enriched["shares"] + enriched["saves"]
    enriched["interactions"] = interactions
    enriched["engagement_rate"] = (interactions / enriched["views"] * 100) if enriched["views"] else 0
    enriched["views_per_hour"] = (enriched["views"] / age_hours) if age_hours else None
    enriched["views_per_day"] = (enriched["views"] / max(age_hours / 24, 0.1)) if age_hours else None
    return enriched


def list_videos(channel_id: int | None = None) -> list[dict]:
    with db.connect() as conn:
        sql = """
            SELECT v.*, c.platform, c.handle AS channel_handle, c.display_name AS channel_name, c.avatar_url AS channel_avatar
            FROM videos v JOIN channels c ON c.id=v.channel_id
        """
        params = []
        if channel_id:
            sql += " WHERE v.channel_id=?"
            params.append(channel_id)
        sql += " ORDER BY COALESCE(v.published_at,'') DESC"
        videos = db.rows(conn, sql, tuple(params))
        enriched = [enrich_video(conn, v) for v in videos]
    # Outliers only mean something against the channel's own baseline.
    by_channel = {}
    for video in enriched:
        by_channel.setdefault(video["channel_id"], []).append(video["views"])
    medians = {cid: statistics.median(vals) for cid, vals in by_channel.items() if vals}
    counts = {cid: len(vals) for cid, vals in by_channel.items()}
    for video in enriched:
        med = medians.get(video["channel_id"]) or 0
        video["channel_median_views"] = med
        video["outlier_score"] = (video["views"] / med) if med else (1 if video["views"] else 0)
        video["outlier_confident"] = counts.get(video["channel_id"], 0) >= 5 and med >= 10
    return enriched


def channel_summary(channel: dict) -> dict:
    with db.connect() as conn:
        latest = db.latest_channel_snapshot(conn, int(channel["id"])) or {}
        now = datetime.now(timezone.utc)
        day_ago = now - timedelta(hours=24)
        week_ago = now - timedelta(days=7)
        before_day = snapshot_before(conn, "channel_snapshots", "channel_id", int(channel["id"]), day_ago)
        before_week = snapshot_before(conn, "channel_snapshots", "channel_id", int(channel["id"]), week_ago)
        snaps = db.rows(conn, "SELECT * FROM channel_snapshots WHERE channel_id=? ORDER BY captured_at ASC,id ASC", (channel["id"],))
    videos = list_videos(int(channel["id"]))
    result = dict(channel)
    result.update({
        "followers": metric_value(latest, "followers"),
        "total_views": metric_value(latest, "total_views"),
        "total_likes": metric_value(latest, "total_likes"),
        "video_count": metric_value(latest, "video_count"),
        "followers_24h_delta": metric_value(latest, "followers") - metric_value(before_day, "followers") if before_day else None,
        "followers_7d_delta": metric_value(latest, "followers") - metric_value(before_week, "followers") if before_week else None,
        "views_24h_delta": metric_value(latest, "total_views") - metric_value(before_day, "total_views") if before_day else None,
        "views_7d_delta": metric_value(latest, "total_views") - metric_value(before_week, "total_views") if before_week else None,
        "snapshot_count": len(snaps),
        "videos_collected": len(videos),
        "average_views": round(statistics.mean([v["views"] for v in videos]), 1) if videos else 0,
        "median_views": statistics.median([v["views"] for v in videos]) if videos else 0,
        "average_engagement": round(statistics.mean([v["engagement_rate"] for v in videos]), 2) if videos else 0,
        "top_video": max(videos, key=lambda v: v["views"], default=None),
        "latest_video": max((v for v in videos if v.get("published_at")), key=lambda v: v["published_at"], default=None),
    })
    return result


def overview() -> dict:
    channels = [channel_summary(ch) for ch in db.list_channels()]
    return {
        "channels": channels,
        "total_channels": len(channels),
        "total_views": sum(c.get("total_views") or 0 for c in channels),
        "total_followers": sum(c.get("followers") or 0 for c in channels),
        "total_videos": sum(c.get("video_count") or 0 for c in channels),
    }


def channel_detail(channel_id: int) -> dict:
    channel = db.get_channel(channel_id)
    if not channel:
        raise ValueError("Channel not found")
    summary = channel_summary(channel)
    videos = list_videos(channel_id)
    with db.connect() as conn:
        snapshots = db.rows(
            conn,
            "SELECT * FROM channel_snapshots WHERE channel_id=? ORDER BY captured_at ASC,id ASC",
            (channel_id,),
        )
        owner_snapshots = db.rows(
            conn,
            """
            SELECT ovm.*, v.title, v.id AS video_id
            FROM owner_video_metrics ovm
            JOIN videos v ON v.platform_video_id=ovm.platform_video_id
            WHERE v.channel_id=?
            ORDER BY ovm.captured_at DESC,ovm.id DESC
            """,
            (channel_id,),
        )
        owner_daily = db.rows(
            conn,
            """
            SELECT ocd.* FROM owner_channel_daily ocd
            JOIN connections c ON c.id=ocd.connection_id
            WHERE c.platform='youtube'
            ORDER BY ocd.report_date ASC
            """,
        )
    return {"channel": summary, "videos": videos, "snapshots": snapshots, "owner_snapshots": owner_snapshots, "owner_daily": owner_daily, "insights": channel_insights(channel_id, videos), "analytics": video_collection_analytics(videos)}


def channel_insights(channel_id: int, videos: list[dict] | None = None) -> list[dict]:
    videos = videos if videos is not None else list_videos(channel_id)
    insights = []
    if not videos:
        return insights
    top = max(videos, key=lambda v: v.get("views") or 0)
    if top.get("views"):
        insights.append({
            "type": "top-video",
            "severity": "good",
            "title": "Best video",
            "body": f"{top.get('title') or top.get('platform_video_id')} - {top['views']:,} views and {top['engagement_rate']:.1f}% engagement.",
            "video_id": top["id"],
        })
    outliers = [v for v in videos if v.get("outlier_confident") and (v.get("outlier_score") or 0) >= 2 and v.get("views", 0) >= 10]
    if outliers:
        v = max(outliers, key=lambda x: x.get("outlier_score") or 0)
        insights.append({
            "type": "outlier",
            "severity": "good",
            "title": "Outperforming video",
            "body": f"{v.get('title') or 'A video'} is at {v.get('outlier_score', 0):.1f}× the channel median.",
            "video_id": v["id"],
        })
    hour_stats = {}
    for v in videos:
        dt = parse_iso(v.get("published_at"))
        if dt and v.get("views") is not None:
            hour_stats.setdefault(dt.hour, []).append(v["views"])
    repeated_hours = {hour: vals for hour, vals in hour_stats.items() if len(vals) >= 2}
    if repeated_hours:
        hour, vals = max(repeated_hours.items(), key=lambda kv: statistics.mean(kv[1]))
        insights.append({
            "type": "best-hour",
            "severity": "neutral",
            "title": "Best posting hour",
            "body": f"{hour:02d}:00 posts currently average {statistics.mean(vals):,.0f} views across {len(vals)} videos.",
        })
    movers = [v for v in videos if v.get("views_24h_delta") is not None]
    if movers:
        v = max(movers, key=lambda x: x.get("views_24h_delta") or 0)
        if (v.get("views_24h_delta") or 0) > 0:
            insights.append({
                "type": "mover",
                "severity": "good",
                "title": "Fastest current mover",
                "body": f"{v.get('title') or 'A video'} gained {v['views_24h_delta']:,} views in the last 24h.",
                "video_id": v["id"],
            })
    return insights


def video_detail(video_id: int) -> dict:
    with db.connect() as conn:
        video = db.row(
            conn,
            """
            SELECT v.*, c.platform, c.handle AS channel_handle, c.display_name AS channel_name
            FROM videos v JOIN channels c ON c.id=v.channel_id WHERE v.id=?
            """,
            (video_id,),
        )
        if not video:
            raise ValueError("Video not found")
        enriched = enrich_video(conn, video)
        snapshots = db.rows(
            conn,
            "SELECT * FROM video_snapshots WHERE video_id=? ORDER BY captured_at ASC,id ASC",
            (video_id,),
        )
        link = db.row(conn, "SELECT * FROM calendar_links WHERE local_clip_id=?", (video.get("local_clip_id") or "",)) if video.get("local_clip_id") else None
        owner_snapshot = db.row(
            conn,
            "SELECT * FROM owner_video_metrics WHERE platform_video_id=? ORDER BY captured_at DESC,id DESC LIMIT 1",
            (video.get("platform_video_id"),),
        )
    if snapshots:
        first = snapshots[0]
        latest = snapshots[-1]
        first_time = parse_iso(first.get("captured_at"))
        now = datetime.now(timezone.utc)
        tracking_hours = max((now - first_time).total_seconds() / 3600, 0) if first_time else 0
        enriched.update({
            "snapshot_count": len(snapshots),
            "first_tracked_at": first.get("captured_at"),
            "tracking_hours": tracking_hours,
            "first_tracked_views": metric_value(first, "views"),
            "likes_since_tracking": metric_value(latest, "likes") - metric_value(first, "likes"),
            "comments_since_tracking": metric_value(latest, "comments") - metric_value(first, "comments"),
            "views_per_tracking_day": (enriched["views_since_tracking"] / max(tracking_hours / 24, 0.1)) if tracking_hours else None,
        })
    if enriched.get("views"):
        enriched.update({
            "likes_per_1000_views": enriched["likes"] / enriched["views"] * 1000,
            "comments_per_1000_views": enriched["comments"] / enriched["views"] * 1000,
            "shares_saves_per_1000_views": (enriched["shares"] + enriched["saves"]) / enriched["views"] * 1000,
        })
    else:
        enriched.update({
            "likes_per_1000_views": 0,
            "comments_per_1000_views": 0,
            "shares_saves_per_1000_views": 0,
        })
    siblings = list_videos(int(video["channel_id"]))
    ranked = sorted(siblings, key=lambda item: item.get("views") or 0, reverse=True)
    total = len(ranked)
    for index, sibling in enumerate(ranked, start=1):
        if int(sibling["id"]) == int(video_id):
            enriched["channel_view_rank"] = index
            enriched["channel_video_count"] = total
            break
    if total:
        beaten = sum(
            1 for sibling in ranked
            if int(sibling["id"]) != int(video_id) and (sibling.get("views") or 0) < (enriched.get("views") or 0)
        )
        enriched["channel_view_percentile"] = beaten / max(total - 1, 1) * 100
    return {"video": enriched, "snapshots": snapshots, "calendar_link": link, "owner_snapshot": owner_snapshot}


def percentile(values: list[float], percent: float) -> float | None:
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return vals[0]
    position = (len(vals) - 1) * percent / 100
    lower = int(position)
    upper = min(lower + 1, len(vals) - 1)
    fraction = position - lower
    return vals[lower] + (vals[upper] - vals[lower]) * fraction


def compact_video(video: dict) -> dict:
    keys = (
        "id", "platform", "platform_video_id", "url", "title", "caption", "published_at", "duration",
        "thumbnail_url", "local_clip_id", "format_label", "channel_id", "channel_handle", "channel_name",
        "views", "likes", "comments", "shares", "saves", "interactions", "engagement_rate",
        "views_24h_delta", "views_7d_delta", "views_since_tracking", "views_per_hour", "views_per_day",
        "outlier_score", "outlier_confident", "age_hours",
    )
    return {key: video.get(key) for key in keys}


def aggregate_videos(videos: list[dict]) -> dict:
    count = len(videos)
    views = [v.get("views") or 0 for v in videos]
    engagement = [v.get("engagement_rate") or 0 for v in videos]
    velocities = [v.get("views_per_hour") for v in videos if v.get("views_per_hour") is not None]
    interactions = sum(v.get("interactions") or 0 for v in videos)
    total_views = sum(views)
    likes = sum(v.get("likes") or 0 for v in videos)
    comments = sum(v.get("comments") or 0 for v in videos)
    shares_saves = sum((v.get("shares") or 0) + (v.get("saves") or 0) for v in videos)
    measured_24h = [v for v in videos if v.get("views_24h_delta") is not None]
    measured_7d = [v for v in videos if v.get("views_7d_delta") is not None]
    mature = [v for v in videos if (v.get("age_hours") or 0) >= 24]
    top_views = max(views, default=0)
    return {
        "count": count,
        "total_views": total_views,
        "total_likes": likes,
        "total_comments": comments,
        "total_shares_saves": shares_saves,
        "total_interactions": interactions,
        "average_views": statistics.mean(views) if views else 0,
        "median_views": statistics.median(views) if views else 0,
        "p75_views": percentile(views, 75) or 0,
        "p90_views": percentile(views, 90) or 0,
        "top_views": top_views,
        "top_video_share": (top_views / total_views * 100) if total_views else 0,
        "average_engagement": statistics.mean(engagement) if engagement else 0,
        "weighted_engagement": (interactions / total_views * 100) if total_views else 0,
        "average_views_per_hour": statistics.mean(velocities) if velocities else 0,
        "median_views_per_hour": statistics.median(velocities) if velocities else 0,
        "views_24h_delta": sum(v.get("views_24h_delta") or 0 for v in measured_24h),
        "views_7d_delta": sum(v.get("views_7d_delta") or 0 for v in measured_7d),
        "measured_24h_count": len(measured_24h),
        "measured_7d_count": len(measured_7d),
        "zero_view_count": sum(1 for v in videos if not (v.get("views") or 0)),
        "low_view_count": sum(1 for v in mature if (v.get("views") or 0) < 10),
        "mature_count": len(mature),
        "calendar_linked_count": sum(1 for v in videos if v.get("local_clip_id")),
    }


def stat_group(label, videos: list[dict], total_views: int) -> dict:
    result = aggregate_videos(videos)
    result["label"] = label
    result["view_share"] = (result["total_views"] / total_views * 100) if total_views else 0
    best = max(videos, key=lambda v: v.get("views") or 0, default=None)
    result["best_video"] = compact_video(best) if best else None
    return result


def grouped_video_stats(videos: list[dict], keyfunc) -> list[dict]:
    total_views = sum(v.get("views") or 0 for v in videos)
    groups = {}
    for video in videos:
        key = keyfunc(video) or "Unknown"
        groups.setdefault(key, []).append(video)
    rows = [stat_group(label, vals, total_views) for label, vals in groups.items()]
    rows.sort(key=lambda row: (row["total_views"], row["count"]), reverse=True)
    return rows


def local_publish_time(video: dict) -> datetime | None:
    published = parse_iso(video.get("published_at"))
    return published.astimezone() if published else None


def duration_bucket(video: dict) -> str:
    duration = video.get("duration")
    if duration is None:
        return "Unknown length"
    duration = float(duration)
    if duration < 20:
        return "Under 20s"
    if duration < 30:
        return "20-30s"
    if duration < 45:
        return "30-45s"
    if duration < 60:
        return "45-60s"
    return "60s+"


def age_bucket(video: dict) -> str:
    hours = video.get("age_hours")
    if hours is None:
        return "Unknown age"
    if hours < 24:
        return "First 24h"
    if hours < 72:
        return "1-3 days"
    if hours < 168:
        return "3-7 days"
    if hours < 336:
        return "1-2 weeks"
    return "2+ weeks"


def ordered_group_rows(videos: list[dict], keyfunc, labels: list[str]) -> list[dict]:
    total_views = sum(v.get("views") or 0 for v in videos)
    groups = {label: [] for label in labels}
    for video in videos:
        label = keyfunc(video)
        if label in groups:
            groups[label].append(video)
    return [stat_group(label, groups[label], total_views) for label in labels]


def posting_cadence(videos: list[dict]) -> dict:
    now = datetime.now().astimezone()
    published = sorted((dt for dt in (local_publish_time(v) for v in videos) if dt), reverse=True)
    dates = {dt.date() for dt in published}
    last7 = [dt for dt in published if (now - dt).days < 7]
    last28 = [dt for dt in published if (now - dt).days < 28]
    gaps = []
    for newer, older in zip(published, published[1:]):
        gaps.append((newer.date() - older.date()).days)
    latest = published[0] if published else None
    return {
        "posts_last_7d": len(last7),
        "posts_last_28d": len(last28),
        "active_days_last_7d": len({dt.date() for dt in last7}),
        "active_days_last_28d": len({dt.date() for dt in last28}),
        "posts_per_week_28d": len(last28) / 4,
        "active_posting_days": len(dates),
        "longest_gap_days": max(gaps, default=0),
        "days_since_latest_post": (now.date() - latest.date()).days if latest else None,
    }


def video_collection_analytics(videos: list[dict]) -> dict:
    summary = aggregate_videos(videos)
    total_views = summary["total_views"]
    hours = []
    for hour in range(24):
        vals = [v for v in videos if (dt := local_publish_time(v)) and dt.hour == hour]
        row = stat_group(f"{hour:02d}:00", vals, total_views)
        row["hour"] = hour
        hours.append(row)
    weekday_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    weekdays = []
    for index, name in enumerate(weekday_names):
        vals = [v for v in videos if (dt := local_publish_time(v)) and dt.weekday() == index]
        row = stat_group(name, vals, total_views)
        row["weekday"] = index
        weekdays.append(row)
    duration_order = ["Under 20s", "20-30s", "30-45s", "45-60s", "60s+", "Unknown length"]
    duration_rows = ordered_group_rows(videos, duration_bucket, duration_order)
    age_order = ["First 24h", "1-3 days", "3-7 days", "1-2 weeks", "2+ weeks", "Unknown age"]
    age_rows = ordered_group_rows(videos, age_bucket, age_order)
    fastest = sorted(
        [v for v in videos if (v.get("views_24h_delta") or 0) > 0],
        key=lambda v: v.get("views_24h_delta") or 0,
        reverse=True,
    )[:8]
    stalled = sorted(
        [v for v in videos if (v.get("age_hours") or 0) >= 24 and v.get("views_24h_delta") == 0],
        key=lambda v: v.get("views") or 0,
        reverse=True,
    )[:8]
    underperforming = sorted(
        [v for v in videos if v.get("outlier_confident") and (v.get("outlier_score") or 0) < 0.5],
        key=lambda v: v.get("outlier_score") or 0,
    )[:8]
    engagement_leaders = sorted(
        [v for v in videos if (v.get("views") or 0) >= 10],
        key=lambda v: v.get("engagement_rate") or 0,
        reverse=True,
    )[:8]
    return {
        "summary": summary,
        "cadence": posting_cadence(videos),
        "platforms": grouped_video_stats(videos, lambda v: v.get("platform")),
        "formats": grouped_video_stats(videos, lambda v: v.get("format_label") or "Unlabeled"),
        "hours": hours,
        "weekdays": weekdays,
        "durations": duration_rows,
        "ages": age_rows,
        "momentum": {
            "fastest_rising": [compact_video(v) for v in fastest],
            "stalled": [compact_video(v) for v in stalled],
            "underperforming": [compact_video(v) for v in underperforming],
            "engagement_leaders": [compact_video(v) for v in engagement_leaders],
        },
    }


def analytics() -> dict:
    videos = list_videos()
    result = video_collection_analytics(videos)
    pairs = comparisons()
    yt_views = [pair["youtube"].get("views") or 0 for pair in pairs]
    tt_views = [pair["tiktok"].get("views") or 0 for pair in pairs]
    result["cross_platform"] = {
        "paired_posts": len(pairs),
        "youtube_wins": sum(1 for pair in pairs if pair.get("winner") == "youtube"),
        "tiktok_wins": sum(1 for pair in pairs if pair.get("winner") == "tiktok"),
        "ties": sum(1 for pair in pairs if pair.get("winner") == "tie"),
        "average_youtube_views": statistics.mean(yt_views) if yt_views else 0,
        "average_tiktok_views": statistics.mean(tt_views) if tt_views else 0,
        "combined_views": sum(pair.get("combined_views") or 0 for pair in pairs),
    }
    return result


def comparisons() -> list[dict]:
    videos = [v for v in list_videos() if v.get("local_clip_id")]
    groups = {}
    for video in videos:
        groups.setdefault(video["local_clip_id"], {})[video["platform"]] = video
    output = []
    with db.connect() as conn:
        for clip_id, pair in groups.items():
            if "youtube" not in pair or "tiktok" not in pair:
                continue
            link = db.row(conn, "SELECT * FROM calendar_links WHERE local_clip_id=?", (clip_id,)) or {}
            yt = pair["youtube"]
            tt = pair["tiktok"]
            yt_views = yt.get("views") or 0
            tt_views = tt.get("views") or 0
            winner = "youtube" if yt_views > tt_views else "tiktok" if tt_views > yt_views else "tie"
            output.append({
                "local_clip_id": clip_id,
                "title": link.get("title") or yt.get("title") or tt.get("title") or clip_id,
                "format_label": link.get("format_label") or yt.get("format_label") or tt.get("format_label"),
                "youtube": yt,
                "tiktok": tt,
                "winner": winner,
                "view_ratio": (max(yt_views, tt_views) / min(yt_views, tt_views)) if min(yt_views, tt_views) else None,
                "combined_views": yt_views + tt_views,
                "calendar": link,
            })
    output.sort(key=lambda x: x.get("combined_views") or 0, reverse=True)
    return output


def calendar_entries() -> list[dict]:
    videos = list_videos()
    by_clip_platform = {}
    for video in videos:
        if video.get("local_clip_id"):
            by_clip_platform[(video["local_clip_id"], video["platform"])] = video
    with db.connect() as conn:
        links = db.rows(conn, "SELECT * FROM calendar_links ORDER BY COALESCE(scheduled_tiktok,scheduled_youtube,'') DESC")
    for link in links:
        link["youtube_video"] = by_clip_platform.get((link["local_clip_id"], "youtube"))
        link["tiktok_video"] = by_clip_platform.get((link["local_clip_id"], "tiktok"))
    return links


def global_insights() -> list[dict]:
    videos = list_videos()
    insights = []
    if not videos:
        return insights
    comparisons_list = comparisons()
    if comparisons_list:
        yt_wins = sum(1 for c in comparisons_list if c["winner"] == "youtube")
        tt_wins = sum(1 for c in comparisons_list if c["winner"] == "tiktok")
        insights.append({
            "type": "platform-comparison",
            "severity": "neutral",
            "title": "Cross-platform winner",
            "body": f"TikTok is ahead on {tt_wins} paired posts; YouTube is ahead on {yt_wins}.",
        })
    by_format = {}
    for v in videos:
        label = v.get("format_label") or "Unlabeled"
        by_format.setdefault(label, []).append(v)
    repeatable_formats = {label: vals for label, vals in by_format.items() if len(vals) >= 2}
    if len(repeatable_formats) >= 2:
        label, vals = max(repeatable_formats.items(), key=lambda kv: statistics.mean([(x.get("views") or 0) for x in kv[1]]))
        insights.append({
            "type": "format",
            "severity": "good",
            "title": "Best average format",
            "body": f"{label} currently averages {statistics.mean([(x.get('views') or 0) for x in vals]):,.0f} views across {len(vals)} tracked videos.",
        })
    all_channel_insights = []
    for channel in db.list_channels():
        all_channel_insights.extend(channel_insights(int(channel["id"])))
    # Broad insights first, then the strongest per-channel ones.
    return insights + all_channel_insights[:6]


def status() -> dict:
    return {
        "youtube_api_key_configured": bool(get_youtube_api_key()),
        "max_videos_per_channel": int(db.get_setting("max_videos_per_channel", "100") or 100),
        "auto_refresh_minutes": int(db.get_setting("auto_refresh_minutes", "30") or 30),
        "clip_calendar_path": str(configured_clip_calendar_path() or ""),
        "clip_calendar_exists": bool(configured_clip_calendar_path() and configured_clip_calendar_path().exists()),
        "channels": len(db.list_channels()),
    }
