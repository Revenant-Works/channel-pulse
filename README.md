# Chaos Tracker

Chaos Tracker is a local, self-hosted analytics dashboard for YouTube and TikTok channels. Track public channel growth, compare video performance across platforms, import an optional posting calendar, and connect your own YouTube account for owner-only analytics.

The app runs on your own machine. Your database, API keys, OAuth tokens, and browsing sessions stay local.

## Features

- Track multiple YouTube and TikTok channels by URL or handle
- Channel followers/subscribers, total views, video count, and growth snapshots
- Video views, likes, comments, saves/reposts where publicly exposed, velocity, engagement, and outlier detection
- Sortable video leaderboard and detailed per-video analytics
- Cross-platform comparison when the same posting appears on YouTube and TikTok
- Optional posting-calendar import from a JSON file you configure
- Optional YouTube owner analytics through explicit Google OAuth:
  - watch time
  - average view duration and percentage watched
  - subscribers gained/lost
  - shares and traffic sources
  - impressions and click-through rate after YouTube Reporting API bulk reports become available
- Customizable local interface themes, accent colors, and density
- Local SQLite history so growth charts build over time

## Privacy and account model

Public tracking does not require a social-media login.

Owner-only analytics require explicit authorization. Chaos Tracker does not scan browser cookies, copy browser sessions, read password stores, or infer account ownership from Chrome/Firefox.

Secrets saved by the app are encrypted before storage. Windows uses DPAPI tied to the current user; other platforms use a local Fernet key in the private `data/` directory. The local database is stored in `data/tracker.db`, and the whole `data/` directory is excluded from git.

## Quick start

1. Install Python 3.11 or newer.
2. Clone or download this repository.
3. Create a virtual environment and install dependencies.

   Windows PowerShell:

   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```

   macOS/Linux:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

4. Start the app:

   ```bash
   python app.py
   ```

   On Windows you can also double-click `start_tracker.bat`.

5. Open:

   ```text
   http://127.0.0.1:8795/
   ```

For troubleshooting, run `start_tracker_debug.bat` so console errors remain visible.

## Optional Windows desktop shortcut

On Windows, run once:

```powershell
powershell -ExecutionPolicy Bypass -File install_desktop_shortcut.ps1
```

This creates a **Chaos Tracker** shortcut on the Desktop.

## Adding channels

Use the tracker input near the top of the dashboard.

Recommended inputs:

- `https://www.youtube.com/@example`
- `https://www.tiktok.com/@example`
- `@example` with the platform selected manually

If a bare username is ambiguous, choose the platform manually. URL-based auto-detection is more reliable.

## Configuration

Most settings are configured in the **Settings** tab:

- optional YouTube Data API key
- maximum videos collected per channel
- automatic refresh interval
- optional posting-calendar JSON path
- optional format rules for grouping clips

Format rules use one `pattern = label` pair per line. Examples:

```text
story_my_series=My Series
clip_podcast=Podcast
clip_streamer=Streamer Moments
```

A video or posting item whose ID/source contains the pattern receives that label. Rules are user configuration, not baked-in creator names.

### Environment variables

| Variable | Purpose | Default |
| --- | --- | --- |
| `TRACKER_PORT` | Local server port | `8795` |
| `TRACKER_PUBLIC_BASE_URL` | External base URL if exposing the app through a reverse proxy | unset |
| `TRACKER_CLIP_CALENDAR` | Optional posting-calendar JSON path; the Settings value takes precedence | unset |

The YouTube OAuth redirect is derived from these values. For a local install it is normally:

```text
http://127.0.0.1:8795/oauth/youtube/callback
```

If you change `TRACKER_PORT`, use the redirect URI displayed in Settings instead of copying this example.

## YouTube Data API key, optional but recommended

Without an API key, YouTube public collection falls back to public page extraction. This works, but an API key is more reliable and enables channel-name lookup.

Create a key in Google Cloud, enable **YouTube Data API v3**, then paste it into Settings. The key is stored locally and encrypted where supported.

## YouTube owner analytics

Owner analytics are optional and require your own Google Cloud OAuth client. Chaos Tracker cannot ship a shared client secret because it is a local self-hosted app.

1. Open [Google Cloud Credentials](https://console.cloud.google.com/apis/credentials) and create or select a project.
2. Enable:
   - YouTube Data API v3
   - YouTube Analytics API
   - YouTube Reporting API
3. Configure the OAuth consent screen. If it remains in testing mode, add your Google email as a test user.
4. Create an OAuth client for a **web application**.
5. Add the exact redirect URI shown in the app's Settings tab.
6. Paste the client ID and secret into Settings and save.
7. Click **Connect YouTube** and approve the read-only scopes.
8. Click **Sync owner data**.

Watch-time, retention, and traffic data should appear after syncing. Impressions and CTR use YouTube bulk reach reports, which can take 24-48 hours for YouTube to generate after the first job is created.

Disconnecting removes locally stored tokens and attempts to revoke the Google authorization.

## TikTok analytics

Public TikTok channel/video stats are collected without a login where publicly exposed.

TikTok owner analytics are not automatic yet. The safe future paths are:

- official TikTok Login Kit/API for approved developer apps
- explicit TikTok Studio exports for deeper Studio-only metrics

Browser-cookie copying and hidden session scraping are intentionally not supported.

## Posting-calendar integration

The app can import a posting queue/calendar JSON file if you already use one. Set its path in **Settings - Collection settings**, then click **Import posting calendar**.

The importer expects an `items` array where each item may include fields such as:

```json
{
  "id": "clip_example",
  "caption_text": "Caption text",
  "hook_text": "Hook text",
  "video_path": "C:/clips/example.mp4",
  "native_scheduled_for": "2026-01-01T12:00:00",
  "youtube_native_scheduled_for": "2026-01-01T12:30:00",
  "platform_status": {
    "tiktok": "scheduled",
    "youtube": "scheduled"
  },
  "tiktok_video_url": "https://www.tiktok.com/@example/video/123",
  "youtube_video_url": "https://youtube.com/shorts/abc123"
}
```

Unknown or missing fields are ignored. This file is optional; the core channel/video tracker works without it.

## Data storage

All application state is local:

```text
data/tracker.db
```

The database contains tracked channels, collected public videos, snapshots over time, settings, encrypted tokens/keys, sync jobs, and optional posting-calendar links.

Do not commit or share the `data/` directory if you fork or redistribute the project.

## Development verification

Useful local checks:

```powershell
python -m py_compile app.py database.py services.py owner_youtube.py security.py
python -m compileall collectors
python -m unittest discover -s tests -v
node --check static/app.js
```

Then start the server and confirm the main endpoints return successfully:

```text
/api/overview
/api/videos
/api/comparisons
/api/calendar
/api/settings
/api/jobs
/api/connections
/api/status
```

## Limitations

- Public stats are not identical to owner-only Studio analytics.
- TikTok public extraction is inherently less stable than an official authorized API.
- Historical growth starts when tracking begins; the app cannot reconstruct exact day-by-day public history before installation.
- YouTube impressions/CTR depend on delayed bulk reports rather than instant Analytics API rows.
- The app is designed primarily for local use. Do not expose it publicly without adding authentication and reviewing network security.

## License

MIT. See [LICENSE](LICENSE).
