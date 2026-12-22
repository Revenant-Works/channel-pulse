from __future__ import annotations

import csv
import gzip
import io
import json
import os
import secrets
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

import database as db
from security import protect_secret, unprotect_secret

PLATFORM = "youtube"
AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
API_BASE = "https://youtube.googleapis.com/youtube/v3"
ANALYTICS_BASE = "https://youtubeanalytics.googleapis.com/v2/reports"
REPORTING_BASE = "https://youtubereporting.googleapis.com/v1"
REACH_REPORT_TYPE = "channel_reach_basic_a1"


def redirect_uri() -> str:
    base = (os.environ.get("TRACKER_PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if base:
        return base + "/oauth/youtube/callback"
    port = os.environ.get("TRACKER_PORT", "8795")
    return f"http://127.0.0.1:{port}/oauth/youtube/callback"


SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_seconds(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def post_form(url: str, data: dict) -> dict:
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as res:
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
            message = payload.get("error_description") or payload.get("error") or raw
        except Exception:
            message = raw or str(exc)
        raise RuntimeError(message[:500]) from exc


def get_json(url: str, token: str, params: dict | None = None) -> dict:
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as res:
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
            error = payload.get("error", {})
            message = error.get("message") or raw
        except Exception:
            message = raw or str(exc)
        raise RuntimeError(message[:500]) from exc


def post_json(url: str, token: str, payload: dict, params: dict | None = None) -> dict:
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as res:
            raw = res.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
            error = payload.get("error", {})
            message = error.get("message") or raw
        except Exception:
            message = raw or str(exc)
        raise RuntimeError(message[:500]) from exc


def download_text(url: str, token: str) -> str:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=60) as res:
        raw = res.read()
    if raw.startswith(bytes([0x1F, 0x8B])):
        raw = gzip.decompress(raw)
    return raw.decode("utf-8-sig", "replace")


def connection() -> dict | None:
    return db.get_connection(PLATFORM)


def public_connection_status() -> dict:
    conn = connection()
    if not conn:
        return {
            "platform": PLATFORM,
            "status": "not_configured",
            "client_configured": False,
            "connected": False,
            "display_name": None,
            "handle": None,
            "last_sync_at": None,
            "last_error": None,
            "redirect_uri": redirect_uri(),
            "scopes": SCOPES,
        }
    metadata = json.loads(conn.get("metadata_json") or "{}") if conn.get("metadata_json") else {}
    return {
        "platform": PLATFORM,
        "status": conn.get("status") or "not_configured",
        "client_configured": bool(conn.get("client_id") and conn.get("client_secret_enc")),
        "connected": bool(conn.get("refresh_token_enc") or conn.get("access_token_enc")),
        "display_name": conn.get("display_name"),
        "handle": conn.get("handle"),
        "external_account_id": conn.get("external_account_id"),
        "connected_at": conn.get("connected_at"),
        "last_sync_at": conn.get("last_sync_at"),
        "last_error": conn.get("last_error"),
        "redirect_uri": redirect_uri(),
        "scopes": SCOPES,
        "metadata": metadata,
    }


def save_client_config(client_id: str, client_secret: str) -> dict:
    client_id = (client_id or "").strip()
    client_secret = (client_secret or "").strip()
    if ".apps.googleusercontent.com" not in client_id:
        raise ValueError("Enter the full Google OAuth client ID ending in .apps.googleusercontent.com")
    if len(client_secret) < 12:
        raise ValueError("Enter the full Google OAuth client secret")
    db.upsert_connection(PLATFORM, {
        "status": "configured",
        "client_id": client_id,
        "client_secret_enc": protect_secret(client_secret),
        "access_token_enc": None,
        "refresh_token_enc": None,
        "token_expires_at": None,
        "connected_at": None,
        "last_error": None,
    })
    return public_connection_status()


def begin_auth(open_browser: bool = True) -> dict:
    conn = connection()
    if not conn or not conn.get("client_id") or not conn.get("client_secret_enc"):
        raise ValueError("Save the Google OAuth client ID and secret first")
    state = secrets.token_urlsafe(24)
    db.set_setting("youtube_oauth_state", state)
    db.set_setting("youtube_oauth_state_created", iso_seconds(utc_now()))
    params = {
        "client_id": conn["client_id"],
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    url = AUTH_ENDPOINT + "?" + urllib.parse.urlencode(params)
    if open_browser:
        webbrowser.open(url)
    return {"url": url, "state": state}


def exchange_code(code: str, conn: dict) -> dict:
    secret = unprotect_secret(conn.get("client_secret_enc"))
    if not secret:
        raise ValueError("The saved OAuth client secret could not be decrypted on this Windows user account")
    return post_form(TOKEN_ENDPOINT, {
        "code": code,
        "client_id": conn["client_id"],
        "client_secret": secret,
        "redirect_uri": redirect_uri(),
        "grant_type": "authorization_code",
    })


def fetch_channel_identity(access_token: str) -> dict:
    data = get_json(API_BASE + "/channels", access_token, {"part": "snippet,statistics", "mine": "true", "maxResults": 1})
    items = data.get("items") or []
    if not items:
        raise RuntimeError("Google authorized successfully, but no YouTube channel was found on that account")
    item = items[0]
    snippet = item.get("snippet", {})
    custom = (snippet.get("customUrl") or "").lstrip("@")
    return {
        "external_account_id": item.get("id"),
        "display_name": snippet.get("title"),
        "handle": custom or item.get("id"),
        "metadata": {
            "channel_statistics": item.get("statistics") or {},
            "custom_url": snippet.get("customUrl"),
        },
    }


def complete_auth(state: str | None, code: str | None) -> dict:
    expected = db.get_setting("youtube_oauth_state")
    if not state or not expected or state != expected:
        raise ValueError("Invalid or expired OAuth state. Start the YouTube connection again.")
    if not code:
        raise ValueError("Google did not return an authorization code")
    created = parse_time(db.get_setting("youtube_oauth_state_created"))
    if created and (utc_now() - created).total_seconds() > 900:
        raise ValueError("The OAuth sign-in session expired. Start the YouTube connection again.")
    conn = connection()
    if not conn:
        raise ValueError("YouTube OAuth is not configured")
    token = exchange_code(code, conn)
    access_token = token.get("access_token")
    if not access_token:
        raise RuntimeError("Google did not return an access token")
    identity = fetch_channel_identity(access_token)
    expires = int(token.get("expires_in") or 3600)
    refresh_token = token.get("refresh_token") or unprotect_secret(conn.get("refresh_token_enc"))
    metadata = identity.pop("metadata", {})
    db.upsert_connection(PLATFORM, {
        **identity,
        "status": "connected",
        "scopes": token.get("scope") or " ".join(SCOPES),
        "access_token_enc": protect_secret(access_token),
        "refresh_token_enc": protect_secret(refresh_token) if refresh_token else None,
        "token_expires_at": iso_seconds(utc_now() + timedelta(seconds=max(60, expires - 60))),
        "connected_at": db.utc_now(),
        "last_error": None,
        "metadata_json": metadata,
    })
    db.set_setting("youtube_oauth_state", None)
    db.set_setting("youtube_oauth_state_created", None)
    return public_connection_status()


def valid_access_token() -> str:
    conn = connection()
    if not conn:
        raise ValueError("YouTube is not connected")
    access = unprotect_secret(conn.get("access_token_enc"))
    expires = parse_time(conn.get("token_expires_at"))
    if access and expires and expires > utc_now() + timedelta(seconds=20):
        return access
    refresh = unprotect_secret(conn.get("refresh_token_enc"))
    secret = unprotect_secret(conn.get("client_secret_enc"))
    if not refresh or not secret or not conn.get("client_id"):
        raise ValueError("YouTube needs to be connected again")
    token = post_form(TOKEN_ENDPOINT, {
        "client_id": conn["client_id"],
        "client_secret": secret,
        "refresh_token": refresh,
        "grant_type": "refresh_token",
    })
    access = token.get("access_token")
    if not access:
        raise RuntimeError("Google did not return a refreshed access token")
    expires_in = int(token.get("expires_in") or 3600)
    db.upsert_connection(PLATFORM, {
        "access_token_enc": protect_secret(access),
        "token_expires_at": iso_seconds(utc_now() + timedelta(seconds=max(60, expires_in - 60))),
        "last_error": None,
    })
    return access


def rows_to_dicts(report: dict) -> list[dict]:
    headers = [h.get("name") for h in report.get("columnHeaders") or []]
    return [dict(zip(headers, row)) for row in report.get("rows") or []]


def analytics_report(token: str, params: dict) -> list[dict]:
    return rows_to_dicts(get_json(ANALYTICS_BASE, token, params))


def merge_rows_by_key(rowsets: list[list[dict]], key: str) -> list[dict]:
    merged = {}
    for rows in rowsets:
        for row in rows:
            value = row.get(key)
            if value:
                merged.setdefault(value, {}).update(row)
    return list(merged.values())


def number(value) -> float:
    try:
        return float(value or 0)
    except Exception:
        return 0.0


def integer(value) -> int:
    try:
        return int(float(value or 0))
    except Exception:
        return 0


def report_date(value: str | None) -> str | None:
    value = (value or "").strip()
    if len(value) == 8 and value.isdigit():
        return f"{value[:4]}-{value[4:6]}-{value[6:]}"
    return value[:10] or None


# Impressions and CTR come from bulk Reporting API jobs, not the normal Analytics API.
def ensure_reach_report_job(token: str, conn: dict) -> tuple[str, bool]:
    metadata = json.loads(conn.get("metadata_json") or "{}") if conn.get("metadata_json") else {}
    cached = metadata.get("reach_job_id")
    jobs = get_json(REPORTING_BASE + "/jobs", token, {"pageSize": 100}).get("jobs") or []
    job = next((item for item in jobs if item.get("reportTypeId") == REACH_REPORT_TYPE), None)
    created = False
    if job:
        job_id = job.get("id")
    else:
        job = post_json(REPORTING_BASE + "/jobs", token, {
            "reportTypeId": REACH_REPORT_TYPE,
            "name": "Chaos Tracker reach basic",
        })
        job_id = job.get("id")
        created = True
    if not job_id:
        raise RuntimeError("YouTube did not return a reach reporting job ID")
    if cached != job_id:
        metadata["reach_job_id"] = job_id
        db.upsert_connection(PLATFORM, {"metadata_json": metadata})
    return job_id, created


def finish_reach_aggregate(raw: dict) -> dict:
    output = {}
    for key, item in raw.items():
        impressions = item["impressions"]
        clicks = item["clicks"]
        output[key] = {
            "impressions": impressions,
            "impressionClickThroughRate": round((clicks / impressions) * 100, 3) if impressions else None,
        }
    return output


def fetch_reach_metrics(token: str, conn: dict, start, end) -> tuple[dict, dict, bool, int]:
    job_id, job_created = ensure_reach_report_job(token, conn)
    start_param = (start - timedelta(days=2)).isoformat() + "T00:00:00Z"
    reports = []
    page_token = None
    while True:
        params = {"startTimeAtOrAfter": start_param, "pageSize": 100}
        if page_token:
            params["pageToken"] = page_token
        data = get_json(REPORTING_BASE + f"/jobs/{job_id}/reports", token, params)
        reports.extend(data.get("reports") or [])
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    start_s = start.isoformat()
    end_s = end.isoformat()
    daily_raw = {}
    video_raw = {}
    for report in reports:
        text = download_text(report.get("downloadUrl"), token)
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            day = report_date(row.get("date"))
            if not day or day < start_s or day > end_s:
                continue
            vid = row.get("video_id")
            impressions = integer(row.get("video_thumbnail_impressions"))
            ctr_value = number(row.get("video_thumbnail_impressions_ctr"))
            ctr_fraction = ctr_value if ctr_value <= 1 else ctr_value / 100
            clicks = impressions * ctr_fraction
            for target, key in ((daily_raw, day), (video_raw, vid)):
                if not key:
                    continue
                item = target.setdefault(key, {"impressions": 0, "clicks": 0.0})
                item["impressions"] += impressions
                item["clicks"] += clicks
    return finish_reach_aggregate(daily_raw), finish_reach_aggregate(video_raw), job_created, len(reports)


def sync_owner_analytics(days: int = 28) -> dict:
    conn = connection()
    if not conn or conn.get("status") != "connected":
        raise ValueError("YouTube is not connected")
    connection_id = int(conn["id"])
    token = valid_access_token()
    end = utc_now().date() - timedelta(days=1)
    start = end - timedelta(days=max(2, days) - 1)
    start_s = start.isoformat()
    end_s = end.isoformat()
    base = {"ids": "channel==MINE", "startDate": start_s, "endDate": end_s}
    warnings = []

    core_metrics = "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,comments,shares,subscribersGained,subscribersLost"
    daily_rows = analytics_report(token, {**base, "dimensions": "day", "metrics": core_metrics, "sort": "day"})
    video_rows = analytics_report(token, {
        **base,
        "dimensions": "video",
        "metrics": core_metrics,
        "maxResults": 200,
        "sort": "-views",
    })

    reach_daily = {}
    reach_video = {}
    reach_report_count = 0
    try:
        reach_daily, reach_video, job_created, reach_report_count = fetch_reach_metrics(token, conn, start, end)
        if job_created:
            warnings.append("thumbnail reach reporting job created; first bulk reports usually take 24-48 hours")
        elif reach_report_count == 0:
            warnings.append("no thumbnail reach reports are available yet")
    except Exception as exc:
        warnings.append("thumbnail impressions unavailable: " + str(exc)[:140])

    daily_by_date = {}
    for row in daily_rows:
        date = row.pop("day", None)
        if not date:
            continue
        row.update(reach_daily.get(date, {}))
        daily_by_date[date] = row
    for date, metrics in reach_daily.items():
        if date not in daily_by_date:
            daily_by_date[date] = dict(metrics)
    for date, row in sorted(daily_by_date.items()):
        db.upsert_owner_channel_daily(connection_id, date, row)

    traffic_by_video = {}
    traffic_errors = 0
    for video_row in video_rows[:15]:
        vid = video_row.get("video")
        if not vid:
            continue
        try:
            traffic_rows = analytics_report(token, {
                **base,
                "dimensions": "insightTrafficSourceType",
                "metrics": "views,estimatedMinutesWatched",
                "filters": f"video=={vid}",
                "maxResults": 4,
                "sort": "-views",
            })
            traffic_by_video[vid] = [
                {
                    "traffic_source_type": row.get("insightTrafficSourceType"),
                    "views": row.get("views"),
                    "estimated_minutes_watched": row.get("estimatedMinutesWatched"),
                }
                for row in traffic_rows
                if row.get("insightTrafficSourceType")
            ]
        except Exception:
            traffic_errors += 1
    if traffic_errors:
        warnings.append(f"traffic sources unavailable for {traffic_errors} videos")

    for row in video_rows:
        metrics = dict(row)
        vid = metrics.pop("video", None)
        if not vid:
            continue
        metrics.update(reach_video.get(vid, {}))
        extra = {
            "top_traffic_sources": traffic_by_video.get(vid, []),
            "raw_metrics": metrics,
        }
        db.upsert_owner_video_metrics(connection_id, vid, start_s, end_s, metrics, extra)

    db.upsert_connection(PLATFORM, {
        "status": "connected",
        "last_sync_at": db.utc_now(),
        "last_error": "; ".join(warnings)[:500] if warnings else None,
    })
    return {
        "ok": True,
        "daily_rows": len(daily_by_date),
        "video_rows": len(video_rows),
        "imported": len(video_rows),
        "reach_reports": reach_report_count,
        "start_date": start_s,
        "end_date": end_s,
        "warnings": warnings,
    }

def revoke_token(token: str | None) -> None:
    if not token:
        return
    try:
        body = urllib.parse.urlencode({"token": token}).encode("utf-8")
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/revoke",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=10).read()
    except Exception:
        pass


def disconnect() -> None:
    conn = connection()
    if conn:
        revoke_token(unprotect_secret(conn.get("refresh_token_enc")) or unprotect_secret(conn.get("access_token_enc")))
    db.delete_connection(PLATFORM)
