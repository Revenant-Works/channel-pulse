from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

import yt_dlp

from .utils import best_thumbnail, compact_number, infer_format, iso_from_timestamp, strip_at

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"


def parse_input(value: str) -> dict:
    raw = (value or "").strip()
    if not raw:
        raise ValueError("Enter a TikTok username or profile URL")
    text = raw if "://" in raw else ("https://" + raw if "tiktok.com" in raw else raw)
    if "://" in text:
        parsed = urllib.parse.urlparse(text)
        parts = [p for p in parsed.path.split("/") if p]
        for part in parts:
            if part.startswith("@"):
                return {"handle": strip_at(part), "input": raw}
        raise ValueError("Could not find an @username in that TikTok URL")
    if raw.startswith("@"):
        return {"handle": strip_at(raw), "input": raw}
    if re.fullmatch(r"[A-Za-z0-9._-]{2,}", raw):
        return {"handle": raw, "input": raw}
    raise ValueError("TikTok collection needs an exact @username or profile URL")


def profile_url(parsed: dict) -> str:
    return f"https://www.tiktok.com/@{parsed['handle']}"


def http_text(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")


def scrape_profile(parsed: dict) -> dict:
    url = profile_url(parsed)
    html = http_text(url)
    result = {"profile_url": url}
    m = re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">(.*?)</script>', html, re.S)
    if m:
        try:
            data = json.loads(m.group(1))
            detail = data.get("__DEFAULT_SCOPE__", {}).get("webapp.user-detail", {})
            info = detail.get("userInfo") or {}
            if not info and detail.get("statusCode") not in (None, 0):
                raise ValueError("TikTok profile was not found or is unavailable")
            user = info.get("user") or {}
            stats = info.get("statsV2") or info.get("stats") or {}
            result.update({
                "external_id": user.get("secUid") or user.get("id"),
                "user_id": user.get("id"),
                "handle": user.get("uniqueId") or parsed["handle"],
                "display_name": user.get("nickname") or user.get("uniqueId") or parsed["handle"],
                "avatar_url": user.get("avatarLarger") or user.get("avatarMedium") or user.get("avatarThumb"),
                "bio": user.get("signature"),
                "verified": bool(user.get("verified")),
                "followers": compact_number(stats.get("followerCount")),
                "following": compact_number(stats.get("followingCount")),
                "total_likes": compact_number(stats.get("heartCount") or stats.get("heart")),
                "video_count": compact_number(stats.get("videoCount")),
            })
            return result
        except ValueError:
            raise
        except Exception:
            pass
    # Regex fallback if TikTok changes the surrounding page structure but keeps the stats fields.
    def grab(key):
        m2 = re.search(rf'"{key}":("?)(\d+)\1', html)
        return int(m2.group(2)) if m2 else None
    result.update({
        "followers": grab("followerCount"),
        "following": grab("followingCount"),
        "total_likes": grab("heartCount"),
        "video_count": grab("videoCount"),
    })
    return result


def collect_entries(parsed: dict, max_videos: int) -> tuple[list[dict], list[str]]:
    warnings = []
    url = profile_url(parsed)
    try:
        with yt_dlp.YoutubeDL({
            "quiet": True,
            "skip_download": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "playlistend": max_videos,
            "socket_timeout": 20,
        }) as ydl:
            data = ydl.extract_info(url, download=False)
        entries = list(data.get("entries") or [])
        return entries, warnings
    except Exception as exc:
        message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        warnings.append("video list extraction failed: " + message[:200])
        return [], warnings


def collect(value: str, max_videos: int = 100, api_key: str | None = None) -> dict:
    parsed = parse_input(value)
    warnings = []
    profile = {}
    try:
        profile = scrape_profile(parsed)
    except Exception as exc:
        warnings.append("profile scrape failed: " + (str(exc).splitlines()[0] if str(exc) else type(exc).__name__)[:180])
    entries, entry_warnings = collect_entries(parsed, max_videos)
    warnings.extend(entry_warnings)
    videos = []
    for entry in entries[:max_videos]:
        vid = entry.get("id")
        if not vid:
            continue
        url = entry.get("webpage_url") or entry.get("url") or f"https://www.tiktok.com/@{parsed['handle']}/video/{vid}"
        if url and "tiktok.com/@" not in url:
            url = f"https://www.tiktok.com/@{parsed['handle']}/video/{vid}"
        title = entry.get("title") or entry.get("description") or vid
        caption = entry.get("description") or title
        published = iso_from_timestamp(entry.get("timestamp")) or iso_from_timestamp(entry.get("release_timestamp"))
        stats = {
            "views": entry.get("view_count"),
            "likes": entry.get("like_count"),
            "comments": entry.get("comment_count"),
            "shares": entry.get("repost_count"),
            "saves": entry.get("save_count") if entry.get("save_count") is not None else entry.get("collect_count"),
            "extra": {},
        }
        videos.append({
            "platform_video_id": str(vid),
            "url": url,
            "title": title,
            "caption": caption,
            "published_at": published,
            "duration": entry.get("duration"),
            "thumbnail_url": best_thumbnail(entry.get("thumbnails")),
            "format_label": infer_format(""),
            "stats": stats,
            "metadata": {
                "collector": "tiktok-public-yt-dlp",
                "track": entry.get("track"),
                "artists": entry.get("artists") or [],
            },
        })
    videos.sort(key=lambda v: v.get("published_at") or "", reverse=True)
    handle = (profile.get("handle") or parsed["handle"]).lower()
    display = profile.get("display_name") or handle
    if videos:
        display = videos[0].get("metadata", {}).get("artists", [display])[0] or display
    collected_views = sum(v["stats"].get("views") or 0 for v in videos)
    collected_likes = sum(v["stats"].get("likes") or 0 for v in videos)
    profile_identified = (
        profile.get("external_id")
        or profile.get("followers") is not None
        or profile.get("video_count") is not None
        or profile.get("total_likes") is not None
    )
    if not profile_identified and not videos:
        raise ValueError("TikTok profile was not found or is unavailable")
    return {
        "channel": {
            "handle": handle,
            "display_name": display,
            "external_id": profile.get("external_id"),
            "channel_url": profile_url({"handle": handle}),
            "avatar_url": profile.get("avatar_url"),
            "bio": profile.get("bio"),
            "joined_at": None,
            "stats": {
                "followers": profile.get("followers"),
                "total_views": collected_views or None,
                "total_likes": profile.get("total_likes") if profile.get("total_likes") is not None else (collected_likes or None),
                "video_count": profile.get("video_count") or len(videos),
                "extra": {
                    "collector": "tiktok-public",
                    "views_are_sum_of_collected_videos": True,
                    "following": profile.get("following"),
                    "verified": profile.get("verified", False),
                },
            },
            "metadata": {"collector": "tiktok-public", "warnings": warnings, "profile": profile},
        },
        "videos": videos,
        "warnings": warnings,
    }
