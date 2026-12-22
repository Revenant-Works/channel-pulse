from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timezone, datetime

import yt_dlp

from .utils import (
    best_thumbnail,
    compact_number,
    duration_from_iso8601,
    infer_format,
    iso_from_timestamp,
    iso_from_yyyymmdd,
    strip_at,
)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
API_BASE = "https://youtube.googleapis.com/youtube/v3"


def parse_input(value: str) -> dict:
    raw = (value or "").strip()
    if not raw:
        raise ValueError("Enter a YouTube channel handle, URL, channel ID, or exact channel name")
    text = raw
    if "://" not in text and ("youtube.com" in text or "youtu.be" in text):
        text = "https://" + text
    if "://" in text:
        parsed = urllib.parse.urlparse(text)
        path = parsed.path.strip("/")
        parts = [p for p in path.split("/") if p]
        if parts:
            if parts[0].startswith("@"):
                return {"kind": "handle", "handle": strip_at(parts[0]), "input": raw}
            if parts[0] == "channel" and len(parts) > 1:
                return {"kind": "channel_id", "external_id": parts[1], "input": raw}
            if parts[0] in {"c", "user"} and len(parts) > 1:
                return {"kind": "query", "query": parts[1], "input": raw}
    if re.fullmatch(r"UC[A-Za-z0-9_-]{20,}", raw):
        return {"kind": "channel_id", "external_id": raw, "input": raw}
    if raw.startswith("@") or re.fullmatch(r"[A-Za-z0-9._-]{2,}", raw):
        return {"kind": "handle", "handle": strip_at(raw), "input": raw}
    return {"kind": "query", "query": raw, "input": raw}


def provisional_handle(parsed: dict) -> str:
    if parsed.get("handle"):
        return parsed["handle"].lower()
    if parsed.get("external_id"):
        return parsed["external_id"]
    return re.sub(r"[^a-z0-9._-]+", "-", (parsed.get("query") or "channel").lower()).strip("-") or "channel"


def base_url(parsed: dict) -> str:
    if parsed.get("handle"):
        return f"https://www.youtube.com/@{parsed['handle']}"
    if parsed.get("external_id"):
        return f"https://www.youtube.com/channel/{parsed['external_id']}"
    raise ValueError("A YouTube handle or channel ID is required before videos can be collected")


def http_text(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")


def json_string(value: str) -> str:
    try:
        return json.loads('"' + value.replace('"', '\\"') + '"')
    except Exception:
        return value


def extract_quoted(html: str, key: str) -> str | None:
    m = re.search(rf'"{re.escape(key)}":"((?:\\.|[^"\\])*)"', html)
    if not m:
        return None
    raw = m.group(1)
    try:
        return json.loads(f'"{raw}"')
    except Exception:
        return raw


def scrape_about(parsed: dict) -> dict:
    url = base_url(parsed).rstrip("/") + "/about"
    html = http_text(url)
    result = {"about_url": url}
    for key, target in [
        ("subscriberCountText", "subscriber_text"),
        ("viewCountText", "view_text"),
        ("videoCountText", "video_count_text"),
        ("canonicalChannelUrl", "canonical_url"),
        ("channelId", "external_id"),
    ]:
        value = extract_quoted(html, key)
        if value:
            result[target] = value
    m = re.search(r'"joinedDateText":\{"content":"((?:\\.|[^"\\])*)"', html)
    if m:
        try:
            result["joined_text"] = json.loads(f'"{m.group(1)}"')
        except Exception:
            result["joined_text"] = m.group(1)
    if result.get("canonical_url") and "/@" in result["canonical_url"]:
        result["handle"] = result["canonical_url"].split("/@", 1)[1].split("/", 1)[0]
    result["followers"] = compact_number(result.get("subscriber_text"))
    result["total_views"] = compact_number(result.get("view_text"))
    result["video_count"] = compact_number(result.get("video_count_text"))
    return result


def ydl_extract(url: str, options: dict):
    opts = {
        "quiet": True,
        "skip_download": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "noplaylist": False,
    }
    opts.update(options)
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)


def scrape_tab_view_counts(parsed: dict) -> dict[str, int]:
    """Read visible Shorts/video shelf counts from channel tab HTML.

    yt-dlp's player extraction can lag behind the public channel shelf for very new
    Shorts, so the shelf count is preferred when available.
    """
    root = base_url(parsed).rstrip("/")
    counts: dict[str, int] = {}
    for tab in ("/shorts", "/videos"):
        try:
            html = http_text(root + tab, timeout=12)
        except Exception:
            continue
        for vid, text in re.findall(r'"entityId":"shorts-shelf-item-([^"]+)","accessibilityText":"(.*?)"', html):
            if re.search(r"\bNo views\b", text, re.I):
                counts[vid] = 0
                continue
            m = re.search(r"(?i)([\d,.]+\s*[KMB]?)\s+views?\s+\S+\s+play", text)
            if m:
                value = compact_number(m.group(1))
                if value is not None:
                    counts[vid] = value
        # Long-form shelves use a different renderer but still expose the same accessibility text.
        for m in re.finditer(r'"videoId":"([A-Za-z0-9_-]{6,})"[^{}]{0,1200}?([\d,.]+\s*[KMB]?)\s+views?', html):
            value = compact_number(m.group(2))
            if value is not None:
                counts.setdefault(m.group(1), value)
    return counts


def scrape_watch_page_stats(video_id: str) -> dict:
    """Read exact public counters embedded in a normal YouTube watch page."""
    if not video_id:
        return {}
    try:
        html = http_text(f"https://www.youtube.com/watch?v={video_id}", timeout=12)
    except Exception:
        return {}
    result = {}
    m = re.search(r'"viewCount":"(\d+)"', html)
    if m:
        result["views"] = int(m.group(1))
    m = re.search(r'"likeCount":"(\d+)"', html)
    if m:
        result["likes"] = int(m.group(1))
    return result


def collect_flat_entries(parsed: dict, max_videos: int) -> tuple[list[dict], dict | None, list[str]]:
    root = base_url(parsed).rstrip("/")
    warnings = []
    playlist_info = None
    entries_by_id = {}
    tabs = ["/shorts", "/videos", ""]
    for tab in tabs:
        url = root + tab
        try:
            info = ydl_extract(
                url,
                {
                    "extract_flat": "in_playlist",
                    "playlistend": max_videos,
                },
            )
            if playlist_info is None:
                playlist_info = info
            for entry in info.get("entries") or []:
                vid = entry.get("id")
                if vid and vid not in entries_by_id:
                    entries_by_id[vid] = entry
        except Exception as exc:
            message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            if "does not have a videos tab" not in message and "does not have a shorts tab" not in message:
                warnings.append(f"{tab or '/'}: {message[:160]}")
    return list(entries_by_id.values())[:max_videos], playlist_info, warnings


def fetch_video_detail(entry: dict) -> dict:
    vid = entry.get("id")
    url = entry.get("url") or entry.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
    if vid and "youtube.com" not in url and "youtu.be" not in url:
        url = f"https://www.youtube.com/watch?v={vid}"
    detail = {}
    error = None
    try:
        detail = ydl_extract(url, {"extract_flat": False, "noplaylist": True}) or {}
    except Exception as exc:
        error = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    merged = {**entry, **{k: v for k, v in detail.items() if v is not None}}
    watch_stats = scrape_watch_page_stats(vid)
    published = iso_from_timestamp(merged.get("timestamp")) or iso_from_yyyymmdd(merged.get("upload_date"))
    caption = merged.get("description") or merged.get("title")
    views = merged.get("view_count")
    if watch_stats.get("views") is not None and (views is None or watch_stats["views"] > views):
        views = watch_stats["views"]
    likes = merged.get("like_count")
    if watch_stats.get("likes") is not None and (likes is None or watch_stats["likes"] > likes):
        likes = watch_stats["likes"]
    stats = {
        "views": views,
        "likes": likes,
        "comments": merged.get("comment_count"),
        "shares": None,
        "saves": None,
        "extra": {"availability": merged.get("availability"), "detail_error": error, "watch_page_stats": watch_stats},
    }
    return {
        "platform_video_id": vid,
        "url": f"https://www.youtube.com/watch?v={vid}" if vid else url,
        "title": merged.get("fulltitle") or merged.get("title") or vid,
        "caption": caption,
        "published_at": published,
        "duration": merged.get("duration"),
        "thumbnail_url": best_thumbnail(merged.get("thumbnails")),
        "format_label": infer_format(""),
        "stats": stats,
        "metadata": {
            "collector": "yt-dlp-public",
            "tags": merged.get("tags") or [],
            "categories": merged.get("categories") or [],
            "detail_error": error,
        },
    }


def collect_public(parsed: dict, max_videos: int) -> dict:
    entries, playlist_info, warnings = collect_flat_entries(parsed, max_videos)
    shelf_view_counts = scrape_tab_view_counts(parsed)
    about = {}
    try:
        about = scrape_about(parsed)
    except Exception as exc:
        warnings.append("about-page scrape failed: " + (str(exc).splitlines()[0] if str(exc) else type(exc).__name__)[:160])
    videos = []
    errors = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(fetch_video_detail, entry): entry for entry in entries}
        for fut in as_completed(futures):
            try:
                videos.append(fut.result())
            except Exception as exc:
                errors += 1
                warnings.append("video detail failed: " + str(exc)[:120])
    videos.sort(key=lambda v: v.get("published_at") or "", reverse=True)
    for video in videos:
        vid = video.get("platform_video_id")
        if vid in shelf_view_counts:
            current = video["stats"].get("views")
            shelf_count = shelf_view_counts[vid]
            if current is None or shelf_count >= current:
                video["stats"]["views"] = shelf_count
                video["stats"].setdefault("extra", {})["views_source"] = "channel-shelf"
            else:
                video["stats"].setdefault("extra", {})["views_source"] = "watch-page"
                video["stats"]["extra"]["shelf_view_count"] = shelf_count

    if about.get("handle"):
        parsed["handle"] = about["handle"]
    display = None
    if playlist_info:
        display = playlist_info.get("channel") or playlist_info.get("uploader") or playlist_info.get("title")
        if display:
            display = re.sub(r"\s+-\s+(Shorts|Videos)$", "", display, flags=re.I)
    avatar = best_thumbnail((playlist_info or {}).get("thumbnails"))
    external_id = about.get("external_id") or (playlist_info or {}).get("channel_id") or parsed.get("external_id")
    handle = parsed.get("handle") or about.get("handle") or (playlist_info or {}).get("uploader_id", "").lstrip("@")
    channel_url = about.get("canonical_url") or (f"https://www.youtube.com/@{handle}" if handle else base_url(parsed))
    total_likes = sum(v["stats"].get("likes") or 0 for v in videos) or None
    collected_views = sum(v["stats"].get("views") or 0 for v in videos)
    about_total_views = about.get("total_views")
    public_video_count = about.get("video_count")
    collected_all_public_videos = bool(public_video_count and len(videos) >= public_video_count)
    # YouTube's About total can lag or exclude some Shorts surfaces. When every public
    # video was collected, the sum of visible per-video counts is the more useful
    # dashboard total. For large/truncated channels, keep the channel-level total.
    if collected_all_public_videos or about_total_views is None:
        total_views = collected_views
    else:
        total_views = about_total_views
    return {
        "channel": {
            "handle": (handle or provisional_handle(parsed)).lower(),
            "display_name": display or handle or parsed.get("query") or "YouTube channel",
            "external_id": external_id,
            "channel_url": channel_url,
            "avatar_url": avatar,
            "bio": (playlist_info or {}).get("description"),
            "joined_at": about.get("joined_text"),
            "stats": {
                "followers": about.get("followers"),
                "total_views": total_views,
                "total_likes": total_likes,
                "video_count": about.get("video_count") or len(videos),
                "extra": {
                    "collector": "yt-dlp-public",
                    "likes_limited_to_collected_videos": True,
                    "views_exact": collected_all_public_videos or about.get("total_views") is not None,
                    "views_source": "sum_of_collected_videos" if collected_all_public_videos else "channel_about_page",
                    "about_total_views": about_total_views,
                    "collected_video_views": collected_views,
                    "errors": errors,
                },
            },
            "metadata": {"collector": "yt-dlp-public", "warnings": warnings, "about": about},
        },
        "videos": videos,
        "warnings": warnings,
    }


def api_get(path: str, params: dict, api_key: str) -> dict:
    params = {**params, "key": api_key}
    url = API_BASE + path + "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as res:
        return json.loads(res.read().decode("utf-8"))


def resolve_with_api(parsed: dict, api_key: str) -> dict:
    if parsed["kind"] == "query":
        data = api_get("/search", {"part": "snippet", "type": "channel", "q": parsed["query"], "maxResults": 1}, api_key)
        items = data.get("items") or []
        if not items:
            raise ValueError(f"No YouTube channel found for {parsed['query']!r}")
        return {"kind": "channel_id", "external_id": items[0]["snippet"]["channelId"], "input": parsed["input"]}
    return parsed


def collect_api(parsed: dict, max_videos: int, api_key: str) -> dict:
    parsed = resolve_with_api(parsed, api_key)
    params = {"part": "snippet,statistics,contentDetails,brandingSettings", "maxResults": 1}
    if parsed.get("external_id"):
        params["id"] = parsed["external_id"]
    else:
        params["forHandle"] = "@" + strip_at(parsed["handle"])
    data = api_get("/channels", params, api_key)
    items = data.get("items") or []
    if not items:
        raise ValueError("YouTube channel was not found")
    ch = items[0]
    snippet = ch.get("snippet", {})
    stats = ch.get("statistics", {})
    uploads = ch.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
    video_ids = []
    page = None
    while uploads and len(video_ids) < max_videos:
        p = {
            "part": "contentDetails,snippet",
            "playlistId": uploads,
            "maxResults": min(50, max_videos - len(video_ids)),
        }
        if page:
            p["pageToken"] = page
        pdata = api_get("/playlistItems", p, api_key)
        for item in pdata.get("items") or []:
            vid = item.get("contentDetails", {}).get("videoId")
            if vid:
                video_ids.append(vid)
        page = pdata.get("nextPageToken")
        if not page:
            break
    videos = []
    for start in range(0, len(video_ids), 50):
        batch = video_ids[start:start + 50]
        if not batch:
            continue
        vdata = api_get(
            "/videos",
            {"part": "snippet,statistics,contentDetails,status", "id": ",".join(batch), "maxResults": 50},
            api_key,
        )
        for item in vdata.get("items") or []:
            sn = item.get("snippet", {})
            st = item.get("statistics", {})
            cd = item.get("contentDetails", {})
            vid = item.get("id")
            videos.append({
                "platform_video_id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "title": sn.get("title") or vid,
                "caption": sn.get("description"),
                "published_at": sn.get("publishedAt"),
                "duration": duration_from_iso8601(cd.get("duration")),
                "thumbnail_url": (sn.get("thumbnails", {}).get("high") or sn.get("thumbnails", {}).get("medium") or {}).get("url"),
                "format_label": infer_format(""),
                "stats": {
                    "views": compact_number(st.get("viewCount")),
                    "likes": compact_number(st.get("likeCount")),
                    "comments": compact_number(st.get("commentCount")),
                    "shares": None,
                    "saves": None,
                    "extra": {"privacyStatus": item.get("status", {}).get("privacyStatus")},
                },
                "metadata": {"collector": "youtube-data-api", "tags": sn.get("tags") or [], "categoryId": sn.get("categoryId")},
            })
    videos.sort(key=lambda v: v.get("published_at") or "", reverse=True)
    custom = (snippet.get("customUrl") or "").lstrip("@") or parsed.get("handle") or ch.get("id")
    return {
        "channel": {
            "handle": custom.lower(),
            "display_name": snippet.get("title") or custom,
            "external_id": ch.get("id"),
            "channel_url": f"https://www.youtube.com/@{custom}" if not custom.startswith("UC") else f"https://www.youtube.com/channel/{ch.get('id')}",
            "avatar_url": (snippet.get("thumbnails", {}).get("high") or snippet.get("thumbnails", {}).get("medium") or {}).get("url"),
            "bio": snippet.get("description"),
            "joined_at": snippet.get("publishedAt"),
            "stats": {
                "followers": compact_number(stats.get("subscriberCount")),
                "total_views": compact_number(stats.get("viewCount")),
                "total_likes": sum(v["stats"].get("likes") or 0 for v in videos) or None,
                "video_count": compact_number(stats.get("videoCount")) or len(videos),
                "extra": {"collector": "youtube-data-api", "likes_limited_to_collected_videos": True},
            },
            "metadata": {"collector": "youtube-data-api", "country": snippet.get("country")},
        },
        "videos": videos,
        "warnings": [],
    }


def collect(value: str, max_videos: int = 100, api_key: str | None = None) -> dict:
    parsed = parse_input(value)
    if api_key:
        resolved = parsed
        try:
            if parsed["kind"] == "query":
                resolved = resolve_with_api(parsed, api_key)
            return collect_api(resolved, max_videos, api_key)
        except Exception as exc:
            # Fall back to public scraping when possible rather than losing the whole sync because of a bad/quota-limited key.
            if resolved["kind"] == "query":
                raise
            result = collect_public(resolved, max_videos)
            result["warnings"].append("YouTube API failed; public collector used instead: " + str(exc)[:160])
            result["channel"]["metadata"]["api_fallback_error"] = str(exc)[:300]
            return result
    if parsed["kind"] == "query":
        raise ValueError("Public collection needs an exact YouTube handle/URL. Add a YouTube API key to search by plain channel name.")
    return collect_public(parsed, max_videos)
