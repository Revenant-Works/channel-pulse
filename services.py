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
    return {"channel": summary, "videos": videos, "snapshots": snapshots, "owner_snapshots": owner_snapshots, "owner_daily": owner_daily, "insights": channel_insights(channel_id, videos)}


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
    return {"video": enriched, "snapshots": snapshots, "calendar_link": link, "owner_snapshot": owner_snapshot}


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
