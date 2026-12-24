# Chaos Tracker

Chaos Tracker is a local, self-hosted analytics dashboard for YouTube and TikTok channels. Track public channel growth, compare video performance across platforms, import an optional posting calendar, and connect your own YouTube account for owner-only analytics.

The app runs on your own machine. Your database, API keys, OAuth tokens, and browsing sessions stay local.

Public website and downloads: **https://revenant-works.github.io/channel-pulse/**

## Features

- Track multiple YouTube and TikTok channels by URL or handle
- Channel followers/subscribers, total views, video count, and growth snapshots
- Video views, likes, comments, saves/reposts where publicly exposed, velocity, engagement, and outlier detection
- Deep analytics for platform splits, content formats, posting hours, weekdays, video length, age cohorts, momentum, stalled posts, and engagement leaders
- Sortable video leaderboard and detailed per-video analytics with channel rank, tracking gains, per-sync growth, and interaction rates
- Channel-level cadence, percentile, best-hour, best-format, and posting-consistency metrics
- Cross-platform comparison when the same posting appears on YouTube and TikTok
- Optional posting-calendar import from a JSON file you configure
- Optional YouTube owner analytics through explicit Google OAuth:
  - watch time
  - average view duration and percentage watched
  - subscribers gained/lost
  - shares and traffic sources
  - impressions and click-through rate after YouTube Reporting API bulk reports become available
- Customizable local interface themes, accent colors, and density
- Built-in release update checker with checksum-verified downloads, automatic Windows update/restart in packaged builds, and one-time release notes after updating
- Local SQLite history so growth charts build over time

## Privacy and account model

Public tracking does not require a social-media login.

Owner-only analytics require explicit authorization. Chaos Tracker does not scan browser cookies, copy browser sessions, read password stores, or infer account ownership from Chrome/Firefox.

Secrets saved by the app are encrypted before storage. Windows uses DPAPI tied to the current user; other platforms use a local Fernet key in the private application-data directory. Source checkouts store data in `data/`; packaged desktop builds store data in the operating system's per-user application-data location.

## Quick start

### Option 1: Windows desktop app

Download the Windows installer or portable zip from the [latest GitHub release](https://github.com/Revenant-Works/channel-pulse/releases/latest), install or extract it, then launch **Chaos Tracker** from the Desktop, Start Menu, or portable folder. You can also build these artifacts yourself with the commands below.

The desktop app opens a native window. Its home page is the local landing page at `/`; the working dashboard is available from the **Open dashboard** button or directly at `/dashboard`.

Portable and installer builds are unsigned unless you sign them yourself, so Windows SmartScreen may show a standard unknown-publisher warning.

Packaged Windows builds include an **App updates** panel under **Settings**. It checks the public GitHub releases, shows the new version and release notes, verifies the download checksum, then closes, updates, and reopens the app. Portable builds are updated by replacing the portable program folder; installer builds are updated through the silent per-user installer. After the restart, Chaos Tracker shows the release notes once. Source checkouts can check for updates but use manual download or `git pull` instead of replacing themselves.

### Option 2: Run from source

1. Install Python 3.11 or newer.
2. Clone or download this repository.
3. Create a virtual environment and install dependencies.

   Windows PowerShell:

   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements-desktop.txt
   ```

   macOS/Linux:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements-desktop.txt
   ```

   If you only want the browser version, `requirements.txt` is enough. `requirements-desktop.txt` adds the native-window dependency.

4. Start the native desktop window:

   ```bash
   python desktop.py
   ```

   Or start the browser-only server:

   ```bash
   python app.py
   ```

   On Windows you can also use `start_desktop.bat` for the app window or `start_tracker.bat` for the browser version.

5. Open the local home page:

   ```text
   http://127.0.0.1:8795/
   ```

   Open the dashboard directly at:

   ```text
   http://127.0.0.1:8795/dashboard
   ```

For troubleshooting, run `start_tracker_debug.bat` or `python desktop.py` in a visible console so errors remain visible.

## Optional Windows desktop shortcut

On Windows, run once:

```powershell
powershell -ExecutionPolicy Bypass -File install_desktop_shortcut.ps1
```

This creates a **Chaos Tracker** shortcut on the Desktop that launches the native app window.

## Building the Windows app yourself

Install the build dependencies:

```powershell
pip install -r requirements-build.txt
```

Build the portable app folder and zip:

```powershell
python build_desktop.py
```

Outputs:

```text
dist\ChaosTracker\ChaosTracker.exe
dist\ChaosTracker-portable.zip
```

Build the Windows installer:

```powershell
python build_installer.py
```

The installer build requires NSIS. Set `MAKENSIS` to `makensis.exe` or place a portable NSIS copy under `build_tools/`. Output:

```text
dist\ChaosTrackerSetup.exe
```

The generated installer performs a per-user install under `%LOCALAPPDATA%\Programs\Chaos Tracker`, creates Start Menu/Desktop shortcuts, and registers a normal Windows uninstaller without requiring administrator rights. Application data is stored separately per user.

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
| `TRACKER_DATA_DIR` | Override the application-data directory | platform-specific default |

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

All application state is local. Source checkouts use:

```text
data/tracker.db
```

Packaged desktop builds use per-user application data instead:

- Windows: `%APPDATA%\ChaosTracker\tracker.db`
- macOS: `~/Library/Application Support/ChaosTracker/tracker.db`
- Linux: `~/.local/share/chaos-tracker/tracker.db`

Set `TRACKER_DATA_DIR` to override the location. The database contains tracked channels, collected public videos, snapshots over time, settings, encrypted tokens/keys, sync jobs, and optional posting-calendar links.

Do not commit or share the source checkout's `data/` directory if you fork or redistribute the project.

## Development verification

Useful local checks:

```powershell
python -m py_compile app.py database.py services.py owner_youtube.py security.py desktop.py paths.py build_desktop.py build_installer.py
python -m compileall collectors
python -m unittest discover -s tests -v
node --check static/app.js
node --check static/home.js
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
