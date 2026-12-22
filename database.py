from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from paths import data_dir

ROOT = Path(__file__).resolve().parent
DATA_DIR = data_dir()
DB_PATH = DATA_DIR / "tracker.db"


class TrackerConnection(sqlite3.Connection):
    """Connection subclass that really closes itself on context exit."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, factory=TrackerConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Sync writes and UI reads overlap in the desktop app, so keep SQLite in WAL mode.
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT NOT NULL,
                input TEXT NOT NULL,
                handle TEXT NOT NULL,
                display_name TEXT,
                external_id TEXT,
                channel_url TEXT,
                avatar_url TEXT,
                bio TEXT,
                joined_at TEXT,
                added_at TEXT NOT NULL,
                last_sync_at TEXT,
                last_error TEXT,
                metadata_json TEXT,
                UNIQUE(platform, handle)
            );

            CREATE TABLE IF NOT EXISTS channel_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
                captured_at TEXT NOT NULL,
                followers INTEGER,
                total_views INTEGER,
                total_likes INTEGER,
                video_count INTEGER,
                extra_json TEXT
            );

            CREATE TABLE IF NOT EXISTS videos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
                platform_video_id TEXT NOT NULL,
                url TEXT,
                title TEXT,
                caption TEXT,
                published_at TEXT,
                duration REAL,
                thumbnail_url TEXT,
                local_clip_id TEXT,
                format_label TEXT,
                metadata_json TEXT,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                UNIQUE(channel_id, platform_video_id)
            );

            CREATE TABLE IF NOT EXISTS video_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                captured_at TEXT NOT NULL,
                views INTEGER,
                likes INTEGER,
                comments INTEGER,
                shares INTEGER,
                saves INTEGER,
                extra_json TEXT
            );

            CREATE TABLE IF NOT EXISTS calendar_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                local_clip_id TEXT UNIQUE NOT NULL,
                title TEXT,
                hook_text TEXT,
                caption_text TEXT,
                source_key TEXT,
                format_label TEXT,
                video_path TEXT,
                scheduled_tiktok TEXT,
                scheduled_youtube TEXT,
                tiktok_status TEXT,
                youtube_status TEXT,
                tiktok_url TEXT,
                youtube_url TEXT,
                tiktok_video_id TEXT,
                youtube_video_id TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sync_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id INTEGER REFERENCES channels(id) ON DELETE CASCADE,
                platform TEXT,
                job_type TEXT NOT NULL DEFAULT 'refresh',
                started_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL,
                message TEXT
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );

            CREATE TABLE IF NOT EXISTS connections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT UNIQUE NOT NULL,
                status TEXT NOT NULL DEFAULT 'not_configured',
                external_account_id TEXT,
                display_name TEXT,
                handle TEXT,
                scopes TEXT,
                client_id TEXT,
                client_secret_enc TEXT,
                access_token_enc TEXT,
                refresh_token_enc TEXT,
                token_expires_at TEXT,
                connected_at TEXT,
                last_sync_at TEXT,
                last_error TEXT,
                metadata_json TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS owner_channel_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id INTEGER NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
                report_date TEXT NOT NULL,
                views INTEGER,
                estimated_minutes_watched REAL,
                average_view_duration REAL,
                average_view_percentage REAL,
                impressions INTEGER,
                impression_click_through_rate REAL,
                likes INTEGER,
                comments INTEGER,
                shares INTEGER,
                subscribers_gained INTEGER,
                subscribers_lost INTEGER,
                extra_json TEXT,
                UNIQUE(connection_id, report_date)
            );

            CREATE TABLE IF NOT EXISTS owner_video_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id INTEGER NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
                platform_video_id TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                captured_at TEXT NOT NULL,
                views INTEGER,
                estimated_minutes_watched REAL,
                average_view_duration REAL,
                average_view_percentage REAL,
                impressions INTEGER,
                impression_click_through_rate REAL,
                likes INTEGER,
                comments INTEGER,
                shares INTEGER,
                subscribers_gained INTEGER,
                subscribers_lost INTEGER,
                extra_json TEXT,
                UNIQUE(connection_id, platform_video_id, start_date, end_date)
            );

            CREATE INDEX IF NOT EXISTS idx_channel_snapshots_channel_time
                ON channel_snapshots(channel_id, captured_at);
            CREATE INDEX IF NOT EXISTS idx_video_snapshots_video_time
                ON video_snapshots(video_id, captured_at);
            CREATE INDEX IF NOT EXISTS idx_videos_channel_published
                ON videos(channel_id, published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_videos_local_clip
                ON videos(local_clip_id);
            CREATE INDEX IF NOT EXISTS idx_sync_jobs_id
                ON sync_jobs(id, status);
            CREATE INDEX IF NOT EXISTS idx_owner_channel_daily
                ON owner_channel_daily(connection_id, report_date);
            CREATE INDEX IF NOT EXISTS idx_owner_video_metrics
                ON owner_video_metrics(connection_id, platform_video_id);
            """
        )
        migrations = [
            ("owner_channel_daily", "average_view_percentage", "REAL"),
            ("owner_video_metrics", "average_view_percentage", "REAL"),
            ("owner_video_metrics", "subscribers_lost", "INTEGER"),
        ]
        for table, column, definition in migrations:
            existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def row(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> dict | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def get_setting(key: str, default: str | None = None) -> str | None:
    with connect() as conn:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default


def set_setting(key: str, value: str | None) -> None:
    with connect() as conn:
        if value is None:
            conn.execute("DELETE FROM settings WHERE key=?", (key,))
        else:
            conn.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )


CONNECTION_FIELDS = {
    "status", "external_account_id", "display_name", "handle", "scopes", "client_id",
    "client_secret_enc", "access_token_enc", "refresh_token_enc", "token_expires_at",
    "connected_at", "last_sync_at", "last_error", "metadata_json",
}


def get_connection(platform: str) -> dict | None:
    with connect() as conn:
        return row(conn, "SELECT * FROM connections WHERE platform=?", (platform,))


def upsert_connection(platform: str, fields: dict) -> int:
    now = utc_now()
    clean = {k: v for k, v in fields.items() if k in CONNECTION_FIELDS}
    if "metadata_json" in clean and not isinstance(clean["metadata_json"], str):
        clean["metadata_json"] = json.dumps(clean["metadata_json"], ensure_ascii=False)
    with connect() as conn:
        existing = row(conn, "SELECT id FROM connections WHERE platform=?", (platform,))
        if existing:
            if clean:
                assignments = ", ".join(f"{key}=?" for key in clean)
                conn.execute(
                    f"UPDATE connections SET {assignments}, updated_at=? WHERE id=?",
                    tuple(clean.values()) + (now, existing["id"]),
                )
            return int(existing["id"])
        columns = ["platform", *clean.keys(), "updated_at"]
        values = [platform, *clean.values(), now]
        cur = conn.execute(
            f"INSERT INTO connections({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
            values,
        )
        return int(cur.lastrowid)


def delete_connection(platform: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM connections WHERE platform=?", (platform,))


def upsert_owner_channel_daily(connection_id: int, report_date: str, metrics: dict, extra: dict | None = None) -> None:
    fields = {
        "views": metrics.get("views"),
        "estimated_minutes_watched": metrics.get("estimatedMinutesWatched"),
        "average_view_duration": metrics.get("averageViewDuration"),
        "average_view_percentage": metrics.get("averageViewPercentage"),
        "impressions": metrics.get("impressions"),
        "impression_click_through_rate": metrics.get("impressionClickThroughRate"),
        "likes": metrics.get("likes"),
        "comments": metrics.get("comments"),
        "shares": metrics.get("shares"),
        "subscribers_gained": metrics.get("subscribersGained"),
        "subscribers_lost": metrics.get("subscribersLost"),
    }
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO owner_channel_daily(connection_id,report_date,views,estimated_minutes_watched,average_view_duration,
                average_view_percentage,impressions,impression_click_through_rate,likes,comments,shares,subscribers_gained,subscribers_lost,extra_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(connection_id,report_date) DO UPDATE SET
                views=excluded.views,
                estimated_minutes_watched=excluded.estimated_minutes_watched,
                average_view_duration=excluded.average_view_duration,
                average_view_percentage=excluded.average_view_percentage,
                impressions=excluded.impressions,
                impression_click_through_rate=excluded.impression_click_through_rate,
                likes=excluded.likes,
                comments=excluded.comments,
                shares=excluded.shares,
                subscribers_gained=excluded.subscribers_gained,
                subscribers_lost=excluded.subscribers_lost,
                extra_json=excluded.extra_json
            """,
            (
                connection_id, report_date, fields["views"], fields["estimated_minutes_watched"],
                fields["average_view_duration"], fields["average_view_percentage"], fields["impressions"], fields["impression_click_through_rate"],
                fields["likes"], fields["comments"], fields["shares"], fields["subscribers_gained"],
                fields["subscribers_lost"], json.dumps(extra or {}, ensure_ascii=False),
            ),
        )


def upsert_owner_video_metrics(connection_id: int, platform_video_id: str, start_date: str, end_date: str, metrics: dict, extra: dict | None = None) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO owner_video_metrics(connection_id,platform_video_id,start_date,end_date,captured_at,views,
                estimated_minutes_watched,average_view_duration,average_view_percentage,impressions,impression_click_through_rate,likes,comments,shares,
                subscribers_gained,subscribers_lost,extra_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(connection_id,platform_video_id,start_date,end_date) DO UPDATE SET
                captured_at=excluded.captured_at,
                views=excluded.views,
                estimated_minutes_watched=excluded.estimated_minutes_watched,
                average_view_duration=excluded.average_view_duration,
                average_view_percentage=excluded.average_view_percentage,
                impressions=excluded.impressions,
                impression_click_through_rate=excluded.impression_click_through_rate,
                likes=excluded.likes,
                comments=excluded.comments,
                shares=excluded.shares,
                subscribers_gained=excluded.subscribers_gained,
                subscribers_lost=excluded.subscribers_lost,
                extra_json=excluded.extra_json
            """,
            (
                connection_id, platform_video_id, start_date, end_date, utc_now(), metrics.get("views"),
                metrics.get("estimatedMinutesWatched"), metrics.get("averageViewDuration"), metrics.get("averageViewPercentage"), metrics.get("impressions"),
                metrics.get("impressionClickThroughRate"), metrics.get("likes"), metrics.get("comments"), metrics.get("shares"),
                metrics.get("subscribersGained"), metrics.get("subscribersLost"), json.dumps(extra or {}, ensure_ascii=False),
            ),
        )


def latest_owner_video_metrics(conn: sqlite3.Connection, platform_video_ids: list[str]) -> dict[str, dict]:
    if not platform_video_ids:
        return {}
    placeholders = ",".join("?" for _ in platform_video_ids)
    rows_ = rows(
        conn,
        f"""
        SELECT o.* FROM owner_video_metrics o
        JOIN (
            SELECT platform_video_id, MAX(captured_at) AS max_captured
            FROM owner_video_metrics WHERE platform_video_id IN ({placeholders})
            GROUP BY platform_video_id
        ) latest ON latest.platform_video_id=o.platform_video_id AND latest.max_captured=o.captured_at
        """,
        tuple(platform_video_ids),
    )
    return {r["platform_video_id"]: r for r in rows_}


def create_channel(platform: str, input_value: str, handle: str) -> int:
    now = utc_now()
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO channels(platform,input,handle,display_name,added_at)
            VALUES(?,?,?,?,?)
            ON CONFLICT(platform,handle) DO UPDATE SET input=excluded.input
            """,
            (platform, input_value, handle, handle, now),
        )
        existing = row(conn, "SELECT id FROM channels WHERE platform=? AND handle=?", (platform, handle))
        return int(existing["id"])


def update_channel(channel_id: int, fields: dict) -> None:
    if not fields:
        return
    allowed = {
        "input", "handle", "display_name", "external_id", "channel_url", "avatar_url",
        "bio", "joined_at", "last_sync_at", "last_error", "metadata_json"
    }
    assignments = []
    values = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "metadata_json" and not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False)
        assignments.append(f"{key}=?")
        values.append(value)
    if not assignments:
        return
    values.append(channel_id)
    with connect() as conn:
        conn.execute(f"UPDATE channels SET {', '.join(assignments)} WHERE id=?", values)


def get_channel(channel_id: int) -> dict | None:
    with connect() as conn:
        return row(conn, "SELECT * FROM channels WHERE id=?", (channel_id,))


def find_channel(platform: str, handle: str) -> dict | None:
    with connect() as conn:
        return row(conn, "SELECT * FROM channels WHERE platform=? AND handle=?", (platform, handle))


def list_channels() -> list[dict]:
    with connect() as conn:
        return rows(conn, "SELECT * FROM channels ORDER BY platform, display_name, handle")


def delete_channel(channel_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM channels WHERE id=?", (channel_id,))


def insert_channel_snapshot(channel_id: int, stats: dict) -> int:
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO channel_snapshots(channel_id,captured_at,followers,total_views,total_likes,video_count,extra_json)
            VALUES(?,?,?,?,?,?,?)
            """,
            (
                channel_id,
                utc_now(),
                stats.get("followers"),
                stats.get("total_views"),
                stats.get("total_likes"),
                stats.get("video_count"),
                json.dumps(stats.get("extra", {}), ensure_ascii=False),
            ),
        )
        return int(cur.lastrowid)


def upsert_video(channel_id: int, video: dict) -> int:
    now = utc_now()
    metadata = video.get("metadata", {})
    if not isinstance(metadata, str):
        metadata = json.dumps(metadata, ensure_ascii=False)
    with connect() as conn:
        existing = row(
            conn,
            "SELECT id,local_clip_id FROM videos WHERE channel_id=? AND platform_video_id=?",
            (channel_id, video.get("platform_video_id")),
        )
        values = (
            video.get("url"),
            video.get("title"),
            video.get("caption"),
            video.get("published_at"),
            video.get("duration"),
            video.get("thumbnail_url"),
            video.get("format_label"),
            metadata,
            now,
        )
        if existing:
            conn.execute(
                """
                UPDATE videos SET url=?,title=?,caption=?,published_at=?,duration=?,thumbnail_url=?,
                    format_label=COALESCE(?,format_label),metadata_json=?,last_seen_at=?
                WHERE id=?
                """,
                values + (existing["id"],),
            )
            return int(existing["id"])
        cur = conn.execute(
            """
            INSERT INTO videos(channel_id,platform_video_id,url,title,caption,published_at,duration,thumbnail_url,
                format_label,metadata_json,first_seen_at,last_seen_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                channel_id,
                video.get("platform_video_id"),
                video.get("url"),
                video.get("title"),
                video.get("caption"),
                video.get("published_at"),
                video.get("duration"),
                video.get("thumbnail_url"),
                video.get("format_label"),
                metadata,
                now,
                now,
            ),
        )
        return int(cur.lastrowid)


def insert_video_snapshot(video_id: int, stats: dict) -> int:
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO video_snapshots(video_id,captured_at,views,likes,comments,shares,saves,extra_json)
            VALUES(?,?,?,?,?,?,?,?)
            """,
            (
                video_id,
                utc_now(),
                stats.get("views"),
                stats.get("likes"),
                stats.get("comments"),
                stats.get("shares"),
                stats.get("saves"),
                json.dumps(stats.get("extra", {}), ensure_ascii=False),
            ),
        )
        return int(cur.lastrowid)


def latest_channel_snapshot(conn: sqlite3.Connection, channel_id: int) -> dict | None:
    return row(
        conn,
        "SELECT * FROM channel_snapshots WHERE channel_id=? ORDER BY captured_at DESC,id DESC LIMIT 1",
        (channel_id,),
    )


def latest_video_snapshot(conn: sqlite3.Connection, video_id: int) -> dict | None:
    return row(
        conn,
        "SELECT * FROM video_snapshots WHERE video_id=? ORDER BY captured_at DESC,id DESC LIMIT 1",
        (video_id,),
    )


def create_job(channel_id: int | None, platform: str | None, job_type: str = "refresh") -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO sync_jobs(channel_id,platform,job_type,started_at,status) VALUES(?,?,?,?,?)",
            (channel_id, platform, job_type, utc_now(), "running"),
        )
        return int(cur.lastrowid)


def finish_job(job_id: int, status: str, message: str | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE sync_jobs SET finished_at=?,status=?,message=? WHERE id=?",
            (utc_now(), status, message, job_id),
        )


def get_job(job_id: int) -> dict | None:
    with connect() as conn:
        return row(conn, "SELECT * FROM sync_jobs WHERE id=?", (job_id,))


def running_job_for_channel(channel_id: int) -> dict | None:
    with connect() as conn:
        return row(
            conn,
            "SELECT * FROM sync_jobs WHERE channel_id=? AND status='running' ORDER BY id DESC LIMIT 1",
            (channel_id,),
        )


def upsert_calendar_link(item: dict) -> None:
    now = utc_now()
    fields = (
        item.get("title"), item.get("hook_text"), item.get("caption_text"), item.get("source_key"), item.get("format_label"),
        item.get("video_path"), item.get("scheduled_tiktok"), item.get("scheduled_youtube"),
        item.get("tiktok_status"), item.get("youtube_status"), item.get("tiktok_url"), item.get("youtube_url"),
        item.get("tiktok_video_id"), item.get("youtube_video_id"), now, item.get("local_clip_id")
    )
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO calendar_links(local_clip_id,title,hook_text,caption_text,source_key,format_label,video_path,
                scheduled_tiktok,scheduled_youtube,tiktok_status,youtube_status,tiktok_url,youtube_url,
                tiktok_video_id,youtube_video_id,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(local_clip_id) DO UPDATE SET
                title=excluded.title,hook_text=excluded.hook_text,caption_text=excluded.caption_text,source_key=excluded.source_key,
                format_label=excluded.format_label,video_path=excluded.video_path,
                scheduled_tiktok=excluded.scheduled_tiktok,scheduled_youtube=excluded.scheduled_youtube,
                tiktok_status=excluded.tiktok_status,youtube_status=excluded.youtube_status,
                tiktok_url=excluded.tiktok_url,youtube_url=excluded.youtube_url,
                tiktok_video_id=excluded.tiktok_video_id,youtube_video_id=excluded.youtube_video_id,
                updated_at=excluded.updated_at
            """,
            fields[-1:] + fields[:-1],
        )


def set_video_local_clip(video_id: int, local_clip_id: str, format_label: str | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE videos SET local_clip_id=?, format_label=COALESCE(?,format_label) WHERE id=?",
            (local_clip_id, format_label, video_id),
        )


def mark_stale_jobs() -> None:
    # A killed app should not leave jobs looking like they are still running.
    with connect() as conn:
        conn.execute(
            "UPDATE sync_jobs SET status='interrupted', finished_at=COALESCE(finished_at,?), "
            "message=COALESCE(message,'App stopped before the job completed') WHERE status='running'",
            (utc_now(),),
        )
