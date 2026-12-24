const state = {
  view: 'overview',
  overview: null,
  analytics: null,
  videos: [],
  comparisons: [],
  calendar: [],
  insights: [],
  jobs: [],
  settings: {},
  status: {},
  connections: {},
  update: null,
  updatePoll: null,
  watchedJobs: new Set(),
  loading: false,
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

const PREF_KEY = 'chaosTrackerPrefs';

function cssVar(name, fallback = '') {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

function getPrefs() {
  try {
    const prefs = JSON.parse(localStorage.getItem(PREF_KEY) || '{}');
    if (!['midnight', 'crimson', 'chaos', 'paper'].includes(prefs.theme)) delete prefs.theme;
    return prefs;
  } catch {
    return {};
  }
}

function savePrefs(prefs) {
  localStorage.setItem(PREF_KEY, JSON.stringify(prefs));
}

function accentForeground(hex) {
  const match = /^#?([0-9a-f]{6})$/i.exec(String(hex || '').trim());
  if (!match) return '#ffffff';
  const value = parseInt(match[1], 16);
  const r = (value >> 16) & 255;
  const g = (value >> 8) & 255;
  const b = value & 255;
  const luminance = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
  return luminance > 0.58 ? '#10131f' : '#ffffff';
}

function applyPrefs(prefs) {
  const root = document.documentElement;
  root.dataset.theme = prefs.theme || 'midnight';
  root.dataset.density = prefs.density || 'comfortable';
  if (prefs.accent) root.style.setProperty('--accent', prefs.accent);
  else root.style.removeProperty('--accent');
  root.style.setProperty('--on-accent', accentForeground(cssVar('--accent', '#6d7cff')));
  updatePrefUI();
}

function updatePrefUI() {
  const prefs = getPrefs();
  const theme = prefs.theme || 'midnight';
  const density = prefs.density || 'comfortable';
  const accent = (prefs.accent || cssVar('--accent', '#6d7cff')).toLowerCase();
  $$('#themePicker [data-theme-choice]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.themeChoice === theme);
  });
  $$('#densityPicker [data-density-choice]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.densityChoice === density);
  });
  $$('#accentPicker [data-accent]').forEach(btn => {
    const choice = btn.dataset.accent.toLowerCase();
    btn.classList.toggle('active', choice ? choice === accent : !prefs.accent);
  });
  const custom = $('#customAccent');
  if (custom && /^#[0-9a-f]{6}$/i.test(accent)) custom.value = accent;
}

function setPref(key, value) {
  const prefs = getPrefs();
  if (value === null || value === undefined) delete prefs[key];
  else prefs[key] = value;
  savePrefs(prefs);
  applyPrefs(prefs);
}

function bindAppearance() {
  applyPrefs(getPrefs());
  const button = $('#customizeBtn');
  const panel = $('#customizePanel');
  if (!button || !panel) return;

  const setOpen = (open) => {
    panel.classList.toggle('hidden', !open);
    button.setAttribute('aria-expanded', open ? 'true' : 'false');
  };
  button.addEventListener('click', event => {
    event.stopPropagation();
    setOpen(panel.classList.contains('hidden'));
  });
  panel.addEventListener('click', event => event.stopPropagation());
  document.addEventListener('click', () => setOpen(false));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') setOpen(false);
  });

  $$('#themePicker [data-theme-choice]').forEach(btn => {
    btn.addEventListener('click', () => setPref('theme', btn.dataset.themeChoice));
  });
  $$('#densityPicker [data-density-choice]').forEach(btn => {
    btn.addEventListener('click', () => setPref('density', btn.dataset.densityChoice));
  });
  $$('#accentPicker [data-accent]').forEach(btn => {
    btn.addEventListener('click', () => setPref('accent', btn.dataset.accent || null));
  });
  $('#customAccent')?.addEventListener('input', event => setPref('accent', event.target.value));
  $('#resetPrefs')?.addEventListener('click', () => {
    localStorage.removeItem(PREF_KEY);
    applyPrefs({});
    toast('Appearance reset');
  });
  updatePrefUI();
}

function esc(value) {
  return String(value ?? '').replace(/[&<>'"]/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'
  }[ch]));
}

async function api(path, options = {}) {
  const opts = { ...options };
  if (opts.body && typeof opts.body !== 'string') {
    opts.body = JSON.stringify(opts.body);
    opts.headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
  }
  const response = await fetch(path, opts);
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.ok === false) {
    throw new Error(data.error || `Request failed (${response.status})`);
  }
  return data;
}

function fmtNum(value, fallback = '-') {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return fallback;
  const n = Number(value);
  const abs = Math.abs(n);
  if (abs >= 1_000_000_000) return (n / 1_000_000_000).toFixed(abs >= 10_000_000_000 ? 0 : 1) + 'B';
  if (abs >= 1_000_000) return (n / 1_000_000).toFixed(abs >= 10_000_000 ? 0 : 1) + 'M';
  if (abs >= 10_000) return (n / 1_000).toFixed(0) + 'K';
  if (abs >= 1_000) return (n / 1_000).toFixed(1) + 'K';
  if (abs < 10 && n % 1 !== 0) return n.toFixed(1);
  return Math.round(n).toLocaleString();
}

function fmtInt(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-';
  return Number(value).toLocaleString();
}

function fmtPct(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-';
  return `${Number(value).toFixed(1)}%`;
}

function fmtBytes(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-';
  const n = Number(value);
  if (n >= 1024 * 1024 * 1024) return `${(n / 1024 / 1024 / 1024).toFixed(1)} GB`;
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${Math.round(n)} B`;
}

function fmtDuration(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return '-';
  const total = Math.max(0, Math.round(Number(seconds)));
  const minutes = Math.floor(total / 60);
  const secs = total % 60;
  if (minutes < 60) return `${minutes}:${String(secs).padStart(2, '0')}`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m`;
}

function parseOwnerRaw(owner) {
  if (!owner || !owner.extra_json) return {};
  try { return JSON.parse(owner.extra_json); } catch { return {}; }
}

function fmtDelta(value, suffix = '') {
  if (value === null || value === undefined) return '<span class="neutral">new</span>';
  const cls = value > 0 ? 'good' : value < 0 ? 'bad' : 'neutral';
  const sign = value > 0 ? '+' : '';
  return `<span class="${cls}">${sign}${fmtNum(value)}${suffix}</span>`;
}

function parseDate(value) {
  if (!value) return null;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

function fmtDate(value) {
  const d = parseDate(value);
  if (!d) return '-';
  return d.toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function fmtDay(value) {
  const d = parseDate(value);
  if (!d) return '-';
  return d.toLocaleDateString([], { month: 'short', day: 'numeric' });
}

function fmtAge(value) {
  const d = parseDate(value);
  if (!d) return '-';
  const hours = Math.max(0, (Date.now() - d.getTime()) / 36e5);
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))}m`;
  if (hours < 48) return `${Math.round(hours)}h`;
  return `${Math.round(hours / 24)}d`;
}

function fmtVelocity(video) {
  if (video.views_24h_delta !== null && video.views_24h_delta !== undefined) {
    return `${fmtNum(video.views_24h_delta)}/24h`;
  }
  if (video.views_per_hour !== null && video.views_per_hour !== undefined) {
    return `${Number(video.views_per_hour).toFixed(video.views_per_hour >= 10 ? 0 : 1)}/h`;
  }
  return '-';
}

function platformBadge(platform) {
  return `<span class="platform-badge ${esc(platform)}">${platform === 'youtube' ? 'YOUTUBE' : 'TIKTOK'}</span>`;
}

function pill(text, cls = '') {
  return `<span class="pill ${cls}">${esc(text)}</span>`;
}

function thumb(video, cls = 'thumb') {
  const src = video.thumbnail_url || video.avatar_url || '';
  const label = esc((video.title || video.display_name || '?').slice(0, 1).toUpperCase());
  if (!src) return `<div class="${cls} avatar-fallback">${label}</div>`;
  return `<img class="${cls}" src="${esc(src)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.outerHTML='<div class=&quot;${cls} avatar-fallback&quot;>${label}</div>'">`;
}

function toast(message, type = 'good', timeout = 5200) {
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  $('#toastStack').appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transform = 'translateY(6px)';
    setTimeout(() => el.remove(), 220);
  }, timeout);
}

function setLoading(isLoading, text = 'Loading') {
  $('#syncStatus').textContent = text;
  $('#statusDot').className = `status-dot ${isLoading ? '' : 'ok'}`;
}

function updateUpdated() {
  $('#lastUpdated').textContent = `Updated ${new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`;
}

async function loadAll(showSpinner = false) {
  if (showSpinner) setLoading(true, 'Loading data');
  try {
    const [overview, analytics, videos, comparisons, calendar, insights, settings, jobs, status, connections, update] = await Promise.all([
      api('/api/overview'),
      api('/api/analytics'),
      api('/api/videos'),
      api('/api/comparisons'),
      api('/api/calendar'),
      api('/api/insights'),
      api('/api/settings'),
      api('/api/jobs'),
      api('/api/status'),
      api('/api/connections'),
      api('/api/updates/status'),
    ]);
    state.overview = overview;
    state.analytics = analytics.analytics || null;
    state.videos = videos.videos || [];
    state.comparisons = comparisons.comparisons || [];
    state.calendar = calendar.items || [];
    state.insights = insights.insights || [];
    state.settings = settings.settings || {};
    state.jobs = jobs.jobs || [];
    state.status = status;
    state.connections = connections.connections || {};
    state.update = update.update || null;
    renderAll();
    updateUpdated();
    setLoading(false, 'Ready');
  } catch (err) {
    $('#statusDot').className = 'status-dot err';
    $('#syncStatus').textContent = 'Load error';
    toast(err.message, 'bad');
  } finally {
    state.loading = false;
  }
}

function renderAll() {
  renderOverview();
  renderAnalytics();
  renderLeaderboard();
  renderComparisons();
  renderCalendar();
  renderSettings();
  renderJobs();
}

function metricCard(label, value, sub = '', cls = '') {
  return `<div class="metric-card">
    <div class="metric-label">${esc(label)}</div>
    <div class="metric-value">${value}</div>
    <div class="metric-sub ${cls}">${sub}</div>
  </div>`;
}

function renderOverview() {
  const overview = state.overview || {};
  const channels = overview.channels || [];
  const follower24 = channels.reduce((sum, c) => sum + (c.followers_24h_delta || 0), 0);
  const views24 = channels.reduce((sum, c) => sum + (c.views_24h_delta || 0), 0);
  $('#globalMetrics').innerHTML = [
    metricCard('Audience', fmtNum(overview.total_followers || 0), `${fmtDelta(follower24)} in 24h`),
    metricCard('Total views', fmtNum(overview.total_views || 0), `${fmtDelta(views24)} in 24h`),
    metricCard('Public videos', fmtNum(overview.total_videos || 0), `${fmtNum(channels.reduce((s, c) => s + (c.videos_collected || 0), 0))} collected`),
    metricCard('Tracked channels', fmtNum(overview.total_channels || 0), 'YouTube + TikTok'),
  ].join('');

  const insights = state.insights || [];
  $('#insightsGrid').innerHTML = insights.length ? insights.slice(0, 6).map(insight => `
    <div class="insight-card ${esc(insight.severity || '')}">
      <div class="insight-title">${esc(insight.title)}</div>
      <div class="insight-body">${esc(insight.body)}</div>
    </div>`).join('') :
    `<div class="empty-state">No insights yet. Insights appear after channels finish syncing.</div>`;

  $('#channelGrid').innerHTML = channels.length ? channels.map(channel => {
    const top = channel.top_video;
    const latest = channel.latest_video;
    const growth = channel.followers_7d_delta !== null && channel.followers_7d_delta !== undefined
      ? `${fmtDelta(channel.followers_7d_delta)} audience / 7d`
      : 'building growth history';
    const videoRow = (label, video) => video ? `
      <div class="mini-video-row">
        ${thumb(video)}
        <div style="min-width:0;flex:1">
          <div class="mini-video-label">${esc(label)}</div>
          <div class="mini-video-title">${esc(video.title || video.platform_video_id)}</div>
          <div class="mini-video-stats">${fmtNum(video.views)} views · ${fmtAge(video.published_at)} old</div>
        </div>
      </div>` : `
      <div class="mini-video-row empty-mini">
        <div style="min-width:0;flex:1">
          <div class="mini-video-label">${esc(label)}</div>
          <div class="mini-video-title muted">No public video yet</div>
        </div>
      </div>`;
    return `<article class="channel-card" data-channel-id="${channel.id}">
      <div class="channel-top">
        ${thumb({ thumbnail_url: channel.avatar_url, title: channel.display_name }, 'avatar')}
        <div>
          <div class="channel-name">${esc(channel.display_name || channel.handle)}</div>
          <div class="channel-handle">@${esc(channel.handle)}</div>
        </div>
        ${platformBadge(channel.platform)}
      </div>
      <div class="channel-stats">
        <div class="stat-box"><div class="stat-value">${fmtNum(channel.followers)}</div><div class="stat-label">${channel.platform === 'youtube' ? 'subscribers' : 'followers'}</div></div>
        <div class="stat-box"><div class="stat-value">${fmtNum(channel.total_views)}</div><div class="stat-label">views</div></div>
        <div class="stat-box"><div class="stat-value">${fmtNum(channel.video_count)}</div><div class="stat-label">videos</div></div>
      </div>
      <div class="channel-videos">
        ${videoRow('Latest', latest)}
        ${videoRow('Top', top)}
      </div>
      <div class="channel-foot">
        <span>${growth}</span>
        <span>${fmtPct(channel.average_engagement)} avg engagement</span>
      </div>
      ${channel.last_error ? `<div class="channel-foot error-text">${esc(channel.last_error)}</div>` : ''}
    </article>`;
  }).join('') : `<div class="empty-state loading-shimmer">Channels are being added and synced…</div>`;

  $$('.channel-card').forEach(card => {
    card.addEventListener('click', () => openChannel(Number(card.dataset.channelId)));
  });
}

function analyticsTable(headers, rows) {
  if (!rows.length) return '<div class="analytics-empty">No data yet.</div>';
  return `<table class="analytics-table"><thead><tr>${headers.map(h => `<th class="${h.num ? 'num' : ''}">${esc(h.label)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table>`;
}

function renderBarList(target, rows, valueKey = 'average_views') {
  const el = $('#' + target);
  if (!el) return;
  const visible = (rows || []).filter(row => row.count > 0);
  if (!visible.length) {
    el.innerHTML = '<div class="analytics-empty">Publish and sync videos to build this view.</div>';
    return;
  }
  const max = Math.max(...visible.map(row => Number(row[valueKey]) || 0), 1);
  el.innerHTML = `<div class="stat-bar-list">${visible.map(row => {
    const value = Number(row[valueKey]) || 0;
    const width = Math.max(2, Math.min(100, (value / max) * 100));
    return `<div class="stat-bar-row" title="${esc(row.count)} posts · ${fmtInt(row.total_views)} total views">
      <span class="stat-bar-label">${esc(row.label)}</span>
      <span class="stat-bar-track"><span class="stat-bar-fill" style="width:${width}%"></span></span>
      <span class="stat-bar-value">${fmtNum(value)}</span>
      <span class="stat-bar-sub">${esc(row.count)} post${row.count === 1 ? '' : 's'} · ${fmtNum(row.total_views)} total · ${fmtPct(row.weighted_engagement)} engagement</span>
    </div>`;
  }).join('')}</div>`;
}

function analyticsVideoButton(video, metric) {
  return `<button type="button" class="analytics-video" data-video-id="${Number(video.id)}">
    <span class="analytics-video-title">${esc(video.title || video.platform_video_id)}</span>
    <span class="analytics-video-meta"><span>${esc(video.platform || '')}</span><strong>${esc(metric)}</strong></span>
  </button>`;
}

function renderAnalytics() {
  const analytics = state.analytics;
  const metricsEl = $('#analyticsMetrics');
  if (!metricsEl) return;
  if (!analytics || !analytics.summary) {
    metricsEl.innerHTML = '';
    return;
  }
  const summary = analytics.summary;
  const cadence = analytics.cadence || {};
  if (!summary.count) {
    metricsEl.innerHTML = '';
    $('#platformBreakdown').innerHTML = '<div class="analytics-empty">Add and sync channels to unlock deeper analytics.</div>';
    $('#formatBreakdown').innerHTML = '';
    $('#hourHeatmap').innerHTML = '';
    $('#weekdayPerformance').innerHTML = '';
    $('#durationPerformance').innerHTML = '';
    $('#agePerformance').innerHTML = '';
    $('#momentumLists').innerHTML = '';
    return;
  }
  metricsEl.innerHTML = [
    metricCard('Collected views', fmtNum(summary.total_views), `${fmtDelta(summary.views_24h_delta)} measured in 24h`),
    metricCard('Median video', fmtNum(summary.median_views), `P90 ${fmtNum(summary.p90_views)}`),
    metricCard('Weighted engagement', fmtPct(summary.weighted_engagement), `${fmtNum(summary.total_interactions)} interactions`),
    metricCard('Posts / week', Number(cadence.posts_per_week_28d || 0).toFixed(1), `${fmtNum(cadence.posts_last_7d || 0)} in last 7d`),
    metricCard('Mature low-view', `${fmtNum(summary.low_view_count)}/${fmtNum(summary.mature_count)}`, 'under 10 views after 24h'),
    metricCard('Top-video share', fmtPct(summary.top_video_share), `${fmtNum(summary.zero_view_count)} zero-view videos`),
  ].join('');

  const platformRows = (analytics.platforms || []).map(row => `<tr>
    <td>${platformBadge(row.label)}</td>
    <td class="num">${fmtInt(row.count)}</td>
    <td class="num">${fmtNum(row.total_views)}</td>
    <td class="num">${fmtNum(row.average_views)}</td>
    <td class="num">${fmtNum(row.median_views)}</td>
    <td class="num">${fmtPct(row.weighted_engagement)}</td>
    <td class="num">${fmtDelta(row.views_24h_delta)}</td>
  </tr>`);
  $('#platformBreakdown').innerHTML = analyticsTable([
    { label: 'Platform' }, { label: 'Posts', num: true }, { label: 'Views', num: true }, { label: 'Avg', num: true },
    { label: 'Median', num: true }, { label: 'Engagement', num: true }, { label: '24h', num: true },
  ], platformRows);

  const formatRows = (analytics.formats || []).filter(row => row.count > 0).slice(0, 10).map(row => `<tr>
    <td><strong>${esc(row.label)}</strong>${row.best_video ? `<div class="muted small">best: ${esc((row.best_video.title || '').slice(0, 42))}</div>` : ''}</td>
    <td class="num">${fmtInt(row.count)}</td>
    <td class="num">${fmtNum(row.total_views)}</td>
    <td class="num">${fmtNum(row.average_views)}</td>
    <td class="num">${fmtPct(row.weighted_engagement)}</td>
    <td class="num">${fmtPct(row.view_share)}</td>
  </tr>`);
  $('#formatBreakdown').innerHTML = analyticsTable([
    { label: 'Format' }, { label: 'Posts', num: true }, { label: 'Views', num: true }, { label: 'Avg', num: true },
    { label: 'Engagement', num: true }, { label: 'Share', num: true },
  ], formatRows);

  const hours = analytics.hours || [];
  const activeHours = hours.filter(row => row.count > 0);
  const maxHourAvg = Math.max(...activeHours.map(row => row.average_views || 0), 1);
  $('#hourHeatmap').innerHTML = hours.map(row => {
    const strength = row.count ? Math.pow((row.average_views || 0) / maxHourAvg, 0.62) : 0;
    const heat = Math.max(0.08, Math.min(0.92, strength)).toFixed(2);
    return `<div class="heat-cell ${row.count ? '' : 'empty'}" style="--heat:${row.count ? heat : 0}" title="${esc(row.count)} posts · avg ${fmtNum(row.average_views)} · total ${fmtNum(row.total_views)}">
      <div class="heat-inner">
        <span class="heat-hour">${esc(row.label)}</span>
        <span class="heat-value">${row.count ? fmtNum(row.average_views) : '-'}</span>
        <span class="heat-count">${row.count ? `${row.count} post${row.count === 1 ? '' : 's'}` : 'no posts'}</span>
      </div>
    </div>`;
  }).join('');

  renderBarList('weekdayPerformance', analytics.weekdays || [], 'average_views');
  renderBarList('durationPerformance', analytics.durations || [], 'average_views');
  renderBarList('agePerformance', analytics.ages || [], 'total_views');

  const momentum = analytics.momentum || {};
  const columns = [
    ['fastest_rising', 'Rising now', v => `+${fmtNum(v.views_24h_delta)}/24h`],
    ['stalled', 'Stalled', v => `${fmtNum(v.views)} views`],
    ['underperforming', 'Below baseline', v => `${Number(v.outlier_score || 0).toFixed(1)}× median`],
    ['engagement_leaders', 'Engagement leaders', v => fmtPct(v.engagement_rate)],
  ];
  $('#momentumLists').innerHTML = columns.map(([key, title, metric]) => {
    const rows = momentum[key] || [];
    return `<div class="momentum-column"><h3>${esc(title)}</h3>${rows.length ? rows.map(v => analyticsVideoButton(v, metric(v))).join('') : '<div class="analytics-empty">No videos in this group yet.</div>'}</div>`;
  }).join('');
  $('#momentumLists').querySelectorAll('[data-video-id]').forEach(el => {
    el.addEventListener('click', () => openVideo(Number(el.dataset.videoId)));
  });
}

function sortedFilteredVideos() {
  const q = ($('#videoSearch')?.value || '').trim().toLowerCase();
  const platform = $('#platformFilter')?.value || '';
  const format = $('#formatFilter')?.value || '';
  const metric = $('#metricSort')?.value || 'views';
  let rows = [...state.videos];
  if (platform) rows = rows.filter(v => v.platform === platform);
  if (format) rows = rows.filter(v => (v.format_label || 'Unlabeled') === format);
  if (q) {
    rows = rows.filter(v => [v.title, v.caption, v.channel_name, v.channel_handle, v.local_clip_id]
      .some(x => String(x || '').toLowerCase().includes(q)));
  }
  rows.sort((a, b) => {
    const av = a[metric] ?? -1;
    const bv = b[metric] ?? -1;
    return Number(bv) - Number(av);
  });
  return rows;
}

function renderFormatFilter() {
  const select = $('#formatFilter');
  if (!select) return;
  const current = select.value;
  const labels = [...new Set(state.videos.map(v => v.format_label || 'Unlabeled'))].sort();
  select.innerHTML = `<option value="">All formats</option>` + labels.map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join('');
  select.value = labels.includes(current) ? current : '';
}

function renderLeaderboard() {
  renderFormatFilter();
  const rows = sortedFilteredVideos();
  const tbody = $('#videoTable tbody');
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="11"><div class="empty-state">No videos match the current filters.</div></td></tr>`;
    return;
  }
  tbody.innerHTML = rows.slice(0, 250).map((v, index) => {
    const outlier = !v.outlier_confident
      ? pill('early', 'yellow')
      : v.outlier_score >= 2 && v.views >= 10
        ? pill(`${Number(v.outlier_score).toFixed(1)}×`, 'green')
        : pill(Number(v.outlier_score || 0).toFixed(1) + '×', '');
    return `<tr>
      <td class="rank">${index + 1}</td>
      <td><div class="video-cell">${thumb(v)}<div>
        <div class="video-title" data-video-id="${v.id}">${esc(v.title || v.platform_video_id)}</div>
        <div class="video-caption">${esc((v.caption || '').split('\n')[0])}</div>
      </div></div></td>
      <td><div class="channel-mini"><span class="channel-dot ${v.platform}"></span>${esc(v.channel_name || v.channel_handle)}</div></td>
      <td>${fmtAge(v.published_at)}</td>
      <td class="num">${fmtInt(v.views)}</td>
      <td class="num">${fmtInt(v.likes)}</td>
      <td class="num">${fmtInt(v.comments)}</td>
      <td class="num">${fmtNum((v.shares || 0) + (v.saves || 0))}</td>
      <td class="num">${fmtPct(v.engagement_rate)}</td>
      <td class="num">${esc(fmtVelocity(v))}</td>
      <td>${outlier}</td>
    </tr>`;
  }).join('');
  tbody.querySelectorAll('[data-video-id]').forEach(el => {
    el.addEventListener('click', () => openVideo(Number(el.dataset.videoId)));
  });
}

function renderComparisons() {
  const rows = state.comparisons || [];
  const ytWins = rows.filter(x => x.winner === 'youtube').length;
  const ttWins = rows.filter(x => x.winner === 'tiktok').length;
  const combined = rows.reduce((s, x) => s + (x.combined_views || 0), 0);
  const avgTt = rows.length ? rows.reduce((s, x) => s + (x.tiktok.views || 0), 0) / rows.length : 0;
  const avgYt = rows.length ? rows.reduce((s, x) => s + (x.youtube.views || 0), 0) / rows.length : 0;
  $('#compareMetrics').innerHTML = [
    metricCard('Paired posts', fmtNum(rows.length), 'matched across both platforms'),
    metricCard('TikTok wins', fmtNum(ttWins), `avg ${fmtNum(avgTt)} views`),
    metricCard('YouTube wins', fmtNum(ytWins), `avg ${fmtNum(avgYt)} views`),
    metricCard('Combined views', fmtNum(combined), 'across paired posts'),
  ].join('');

  const tbody = $('#compareTable tbody');
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="6"><div class="empty-state">No cross-platform pairs yet. Pairs appear after the same clip is public on both platforms.</div></td></tr>`;
    return;
  }
  const maxViews = Math.max(...rows.flatMap(x => [x.tiktok.views || 0, x.youtube.views || 0]), 1);
  tbody.innerHTML = rows.map(row => {
    const tt = row.tiktok;
    const yt = row.youtube;
    const winnerCls = row.winner === 'youtube' ? 'red' : row.winner === 'tiktok' ? 'blue' : 'yellow';
    const cell = (v, platform) => `<div class="compare-cell ${platform}">
      <div class="compare-title video-title" data-video-id="${v.id}">${esc(v.title || v.platform_video_id)}</div>
      <div class="compare-stats">${fmtInt(v.views)} views · ${fmtInt(v.likes)} likes · ${fmtPct(v.engagement_rate)}</div>
      <div class="mini-bar"><span style="width:${Math.max(2, ((v.views || 0) / maxViews) * 100)}%"></span></div>
    </div>`;
    return `<tr>
      <td><strong>${esc(row.title || row.local_clip_id)}</strong><div class="muted small">${esc(row.local_clip_id)}</div></td>
      <td>${pill(row.format_label || 'Unlabeled', 'purple')}</td>
      <td>${cell(tt, 'tiktok')}</td>
      <td>${cell(yt, 'youtube')}</td>
      <td>${pill(row.winner.toUpperCase(), winnerCls)}${row.view_ratio ? `<div class="muted small" style="margin-top:5px">${row.view_ratio.toFixed(1)}× apart</div>` : ''}</td>
      <td class="num">${fmtInt(row.combined_views)}</td>
    </tr>`;
  }).join('');
  tbody.querySelectorAll('[data-video-id]').forEach(el => {
    el.addEventListener('click', () => openVideo(Number(el.dataset.videoId)));
  });
}

function calendarStatus(item) {
  const yt = item.youtube_status || '-';
  const tt = item.tiktok_status || '-';
  if (yt === 'failed' || tt === 'failed') return pill('failed', 'red');
  if (yt === 'posting' || tt === 'posting') return pill('uploading', 'yellow');
  if (yt === 'scheduled' || tt === 'scheduled') return pill('scheduled', 'blue');
  if (yt === 'posted' || tt === 'posted') return pill('posted', 'green');
  return pill('planned', '');
}

function renderCalendar() {
  const filter = $('#calendarFilter')?.value || 'all';
  const now = Date.now();
  let rows = [...(state.calendar || [])];
  if (filter === 'upcoming') {
    rows = rows.filter(x => {
      const ttDate = parseDate(x.scheduled_tiktok);
      const ytDate = parseDate(x.scheduled_youtube);
      const tiktokUpcoming = ttDate && ttDate.getTime() > now && x.tiktok_status !== 'posted';
      const youtubeUpcoming = ytDate && ytDate.getTime() > now && x.youtube_status !== 'posted';
      return Boolean(tiktokUpcoming || youtubeUpcoming);
    });
  } else if (filter === 'posted') {
    rows = rows.filter(x => x.tiktok_status === 'posted' || x.youtube_status === 'posted');
  } else if (filter === 'linked') {
    rows = rows.filter(x => x.tiktok_video || x.youtube_video);
  }
  rows.sort((a, b) => {
    const ad = parseDate(a.scheduled_tiktok) || parseDate(a.scheduled_youtube) || new Date(0);
    const bd = parseDate(b.scheduled_tiktok) || parseDate(b.scheduled_youtube) || new Date(0);
    return bd - ad;
  });
  const tbody = $('#calendarTable tbody');
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="6"><div class="empty-state">No calendar items match this filter.</div></td></tr>`;
    return;
  }
  tbody.innerHTML = rows.slice(0, 300).map(item => {
    const tt = item.tiktok_video;
    const yt = item.youtube_video;
    const ttPerf = tt ? `${fmtNum(tt.views)} views` : '-';
    const ytPerf = yt ? `${fmtNum(yt.views)} views` : '-';
    const ytLink = item.youtube_url && item.youtube_status === 'posted' ? `<a href="${esc(item.youtube_url)}" target="_blank">open</a>` : '';
    return `<tr>
      <td><strong>${esc(item.title || item.local_clip_id)}</strong><div class="muted small">${esc(item.local_clip_id)}</div></td>
      <td>${pill(item.format_label || 'Unlabeled', 'purple')}</td>
      <td>${fmtDate(item.scheduled_tiktok)}<div class="muted small">${esc(item.tiktok_status || '-')} · ${ttPerf}</div></td>
      <td>${fmtDate(item.scheduled_youtube)}<div class="muted small">${esc(item.youtube_status || '-')} · ${ytPerf} ${ytLink}</div></td>
      <td>${calendarStatus(item)}</td>
      <td class="num">${fmtNum(((tt && tt.views) || 0) + ((yt && yt.views) || 0))}<div class="muted small">combined</div></td>
    </tr>`;
  }).join('');
}

function updateNotesHtml(release, limit = 10) {
  const notes = (release?.notes_summary || []).slice(0, limit);
  if (!notes.length) return '<div class="muted small">Release notes will appear here after an update check.</div>';
  return `<ul class="update-notes">${notes.map(line => `<li>${esc(line)}</li>`).join('')}</ul>`;
}

function renderUpdatePanel() {
  const el = $('#updateContent');
  if (!el) return;
  const u = state.update || {};
  const release = u.release || {};
  const runtime = u.runtime || {};
  const asset = u.asset || {};
  const versionLabel = $('#currentVersionLabel');
  if (versionLabel) versionLabel.textContent = `Version ${u.current_version || '-'}`;

  const modeCopy = runtime.mode === 'installed'
    ? 'Installed desktop app'
    : runtime.mode === 'portable'
      ? 'Portable desktop app'
      : 'Source checkout';
  const canAuto = Boolean(runtime.can_auto_update && u.update_available);
  const checkButton = u.status === 'downloading' || u.status === 'applying'
    ? ''
    : '<button type="button" class="btn ghost" data-update-action="check">Check for updates</button>';
  let title = 'No update check yet';
  let copy = 'Check GitHub for a newer Chaos Tracker release. Automatic installation is available in the packaged Windows app.';
  let actions = checkButton;
  let progress = '';
  let tone = '';

  if (u.status === 'downloading') {
    const total = Number(u.total_bytes || asset.size || 0);
    const done = Number(u.downloaded_bytes || 0);
    const percent = total ? Math.min(100, done / total * 100) : 0;
    title = `Downloading version ${u.latest_version || ''}`;
    copy = `${fmtBytes(done)} of ${fmtBytes(total)} downloaded. Keep Chaos Tracker open while the update is verified.`;
    progress = `<div class="update-progress"><span style="width:${percent.toFixed(1)}%"></span></div><div class="muted small">${percent.toFixed(0)}% complete</div>`;
    actions = '';
    tone = 'working';
  } else if (u.status === 'ready') {
    title = `Version ${u.latest_version} is ready to install`;
    copy = 'The download passed SHA256 verification. Chaos Tracker will close, update itself, and reopen automatically.';
    actions = `<button type="button" class="btn primary" data-update-action="apply">Install and restart</button>${checkButton}`;
    tone = 'good';
  } else if (u.status === 'applying') {
    title = 'Installing update';
    copy = 'The update helper is taking over. Chaos Tracker will close and reopen when the new version is ready.';
    tone = 'working';
    actions = '';
  } else if (u.status === 'error') {
    title = 'Update download failed';
    copy = u.error || 'The update could not be downloaded.';
    actions = `${checkButton}${u.update_available && runtime.can_auto_update ? '<button type="button" class="btn primary" data-update-action="download">Try download again</button>' : ''}`;
    tone = 'bad';
  } else if (u.update_available) {
    title = `Version ${u.latest_version} is available`;
    copy = `You are running ${u.current_version}. ${asset.name ? `Update package: ${asset.name} · ${fmtBytes(asset.size)}.` : ''}`;
    actions = `${checkButton}${canAuto
      ? '<button type="button" class="btn primary" data-update-action="download">Download update</button>'
      : `<a class="btn primary" href="${esc(release.html_url || u.release_page_url)}" target="_blank" rel="noopener">Download manually</a>`}`;
    tone = 'good';
  } else if (u.latest_version) {
    title = 'Chaos Tracker is up to date';
    copy = `Version ${u.current_version} is the latest public release. Last checked ${fmtDate(u.checked_at)}.`;
    tone = 'good';
  }

  if (!runtime.frozen && u.update_available) {
    copy += ' This source checkout cannot replace itself, so use the manual download or pull the updated source.';
  } else if (runtime.frozen && !runtime.updater_present) {
    copy += ' This copy does not include the update helper, so install the newest release manually once to enable future automatic updates.';
  }

  const failure = u.last_update_error?.error
    ? `<div class="update-failure"><strong>Last updater error:</strong> ${esc(u.last_update_error.error)}</div>`
    : '';
  const releasePanel = release.version ? `
    <div class="update-release-panel">
      <div class="update-release-head">
        <div>
          <span class="section-kicker">Release</span>
          <h3>${esc(release.name || `Version ${release.version}`)}</h3>
        </div>
        ${pill(release.version, tone === 'bad' ? 'red' : tone === 'good' ? 'green' : 'blue')}
      </div>
      <div class="muted small">Published ${fmtDate(release.published_at)} · <a href="${esc(release.html_url || u.release_page_url)}" target="_blank" rel="noopener">view on GitHub</a></div>
      ${updateNotesHtml(release)}
    </div>` : '';

  el.innerHTML = `
    <div class="update-layout ${releasePanel ? '' : 'single'}">
      <div class="update-status-card ${tone}">
        <div class="update-mode">${esc(modeCopy)}</div>
        <h3>${esc(title)}</h3>
        <p>${esc(copy)}</p>
        ${progress}
        <div class="detail-actions update-actions">${actions}</div>
        ${failure}
      </div>
      ${releasePanel}
    </div>`;
}

async function refreshUpdateStatus() {
  const data = await api('/api/updates/status');
  state.update = data.update || null;
  renderUpdatePanel();
}

function startUpdatePolling() {
  if (state.updatePoll) return;
  state.updatePoll = setInterval(async () => {
    try {
      await refreshUpdateStatus();
      if (!['downloading', 'applying'].includes(state.update?.status)) {
        clearInterval(state.updatePoll);
        state.updatePoll = null;
      }
    } catch {
      clearInterval(state.updatePoll);
      state.updatePoll = null;
    }
  }, 1000);
}

async function checkForUpdates() {
  try {
    const data = await api('/api/updates/check', { method: 'POST', body: {} });
    state.update = data.update || null;
    renderUpdatePanel();
    toast(state.update?.update_available ? `Version ${state.update.latest_version} is available` : 'Chaos Tracker is up to date');
  } catch (err) {
    toast(err.message, 'bad');
  }
}

async function downloadUpdate() {
  try {
    const data = await api('/api/updates/download', {
      method: 'POST',
      body: { token: state.update?.action_token },
    });
    state.update = data.update || null;
    renderUpdatePanel();
    startUpdatePolling();
  } catch (err) {
    toast(err.message, 'bad');
  }
}

async function applyDownloadedUpdate() {
  if (!confirm('Install the downloaded update now? Chaos Tracker will close and reopen automatically.')) return;
  try {
    const data = await api('/api/updates/apply', {
      method: 'POST',
      body: { token: state.update?.action_token },
    });
    state.update = data.update || null;
    renderUpdatePanel();
    toast('Updater started. Chaos Tracker will restart shortly.');
  } catch (err) {
    toast(err.message, 'bad');
  }
}

async function showPendingWhatsNew() {
  try {
    const data = await api('/api/updates/whats-new');
    const pending = data.pending;
    if (!pending) return;
    const notes = (pending.notes_summary || []).slice(0, 10).map(line => `<li>${esc(line)}</li>`).join('');
    openModal(`
      <div class="modal-head">
        <div class="update-badge">v${esc(pending.version || '')}</div>
        <div style="flex:1">
          <h2 class="modal-title">Chaos Tracker updated</h2>
          <div class="modal-sub">${pending.previous_version ? `Version ${esc(pending.previous_version)} to ` : ''}version ${esc(pending.version || '')} is now installed.</div>
        </div>
      </div>
      <div class="update-whats-new">
        <h3>What was added</h3>
        ${notes ? `<ul class="update-notes">${notes}</ul>` : `<div class="muted">Release notes are available on GitHub.</div>`}
      </div>
      <div class="detail-actions">
        <button type="button" class="btn primary" id="whatsNewDone">Start using it</button>
        ${pending.html_url ? `<a class="btn ghost" href="${esc(pending.html_url)}" target="_blank" rel="noopener">Full release notes</a>` : ''}
      </div>
    `);
    $('#whatsNewDone')?.addEventListener('click', closeModal);
    api('/api/updates/whats-new/dismiss', { method: 'POST', body: {} }).catch(() => {});
  } catch {
    // Update notes are optional; never block startup for them.
  }
}

function renderSettings() {
  const s = state.settings || {};
  if ($('#maxVideos') && document.activeElement !== $('#maxVideos')) $('#maxVideos').value = s.max_videos_per_channel ?? 100;
  if ($('#autoRefresh') && document.activeElement !== $('#autoRefresh')) $('#autoRefresh').value = s.auto_refresh_minutes ?? 30;
  if ($('#calendarPath') && document.activeElement !== $('#calendarPath')) $('#calendarPath').value = s.clip_calendar_path ?? '';
  if ($('#formatRules') && document.activeElement !== $('#formatRules')) $('#formatRules').value = s.format_rules ?? '';
  renderUpdatePanel();
  const source = $('#sourceStatus');
  if (!source) return;
  source.innerHTML = `
    <div class="source-row"><span>YouTube collector</span>${pill(s.youtube_api_key_configured ? 'official API enabled' : 'public fallback', s.youtube_api_key_configured ? 'green' : 'yellow')}</div>
    <div class="source-row"><span>TikTok collector</span>${pill('public extraction', 'blue')}</div>
    <div class="source-row"><span>Posting calendar</span>${pill(state.status.clip_calendar_exists ? 'connected' : 'not found', state.status.clip_calendar_exists ? 'green' : 'red')}</div>
    <div class="source-row"><span>Max videos/channel</span><strong>${esc(s.max_videos_per_channel ?? 100)}</strong></div>
    <div class="source-row"><span>Auto refresh</span><strong>${esc(s.auto_refresh_minutes ?? 30)} min</strong></div>
  `;
  const access = $('#accessStatus');
  const ytOwner = state.connections.youtube || {};
  if (access) {
    const channels = state.overview?.channels || [];
    const yt = channels.find(c => c.platform === 'youtube');
    const tt = channels.find(c => c.platform === 'tiktok');
    const row = (label, value, cls = '') => `<div class="access-row"><span>${esc(label)}</span><strong class="${cls}">${esc(value)}</strong></div>`;
    access.innerHTML = [
      row('Tracked channels', channels.length ? `${channels.length} added` : 'None added yet', channels.length ? 'good' : ''),
      row('YouTube public stats', yt ? (yt.last_error ? 'Error' : 'Active') : 'Not tracked', yt && !yt.last_error ? 'good' : ''),
      row('TikTok public stats', tt ? (tt.last_error ? 'Error' : 'Active') : 'Not tracked', tt && !tt.last_error ? 'good' : ''),
      row('YouTube owner analytics', ytOwner.connected ? (ytOwner.display_name || ytOwner.handle || 'Connected') : (ytOwner.client_configured ? 'Client configured' : 'Not connected'), ytOwner.connected ? 'good' : ''),
      row('TikTok owner analytics', 'Not connected'),
    ].join('');
  }
  const redirect = $('#youtubeRedirectUri');
  if (redirect && ytOwner.redirect_uri) redirect.textContent = ytOwner.redirect_uri;
  const detail = $('#youtubeConnectionDetail');
  if (detail) {
    const parts = [];
    if (ytOwner.connected) {
      parts.push(`<div><strong>Connected account:</strong> ${esc(ytOwner.display_name || ytOwner.handle || 'YouTube channel')}</div>`);
      if (ytOwner.handle) parts.push(`<div><strong>Handle:</strong> @${esc(ytOwner.handle)}</div>`);
      parts.push(`<div><strong>Last owner sync:</strong> ${ytOwner.last_sync_at ? esc(fmtDate(ytOwner.last_sync_at)) : 'Never'}</div>`);
    } else if (ytOwner.client_configured) {
      parts.push('<div><strong>OAuth client saved.</strong> Click Connect YouTube and approve access in the browser window that opens.</div>');
    } else {
      parts.push('<div><strong>Setup required.</strong> Save a Google OAuth client before connecting owner analytics.</div>');
    }
    if (ytOwner.last_error) parts.push(`<div class="error"><strong>Last error:</strong> ${esc(ytOwner.last_error)}</div>`);
    if (ytOwner.scopes?.length) parts.push(`<div><strong>Access:</strong> read-only YouTube and analytics data</div>`);
    detail.innerHTML = parts.join('');
  }
  const connectBtn = $('#connectYouTube');
  const syncBtn = $('#syncYouTube');
  const disconnectBtn = $('#disconnectYouTube');
  if (connectBtn) connectBtn.disabled = !ytOwner.client_configured;
  if (syncBtn) syncBtn.disabled = !ytOwner.connected;
  if (disconnectBtn) disconnectBtn.disabled = !ytOwner.connected;
}

function renderJobs() {
  const tbody = $('#jobsTable tbody');
  if (!tbody) return;
  const jobs = state.jobs || [];
  if (!jobs.length) {
    tbody.innerHTML = `<tr><td colspan="5"><div class="empty-state">No sync jobs yet.</div></td></tr>`;
    return;
  }
  tbody.innerHTML = jobs.slice(0, 20).map(job => `<tr>
    <td class="rank">${job.id}</td>
    <td>${esc(job.platform || '-')}</td>
    <td>${fmtDate(job.started_at)}</td>
    <td>${pill(job.status, job.status === 'success' ? 'green' : job.status === 'failed' ? 'red' : job.status === 'running' ? 'yellow' : '')}</td>
    <td class="muted">${esc(job.message || '')}</td>
  </tr>`).join('');
}

function chartSvg(points, color = cssVar('--accent', '#6d7cff')) {
  const valid = (points || []).filter(p => p.y !== null && p.y !== undefined && Number.isFinite(Number(p.y)));
  if (valid.length < 2) return `<div class="chart-empty">Need at least two snapshots for a chart</div>`;
  const w = 520, h = 150, pad = 18;
  const ys = valid.map(p => Number(p.y));
  const min = Math.min(...ys), max = Math.max(...ys);
  const span = Math.max(1, max - min);
  const step = valid.length > 1 ? (w - pad * 2) / (valid.length - 1) : 0;
  const coords = valid.map((p, i) => {
    const x = pad + i * step;
    const y = h - pad - ((Number(p.y) - min) / span) * (h - pad * 2);
    return [x, y, p];
  });
  const line = coords.map(c => `${c[0].toFixed(1)},${c[1].toFixed(1)}`).join(' ');
  const area = `${pad},${h - pad} ${line} ${w - pad},${h - pad}`;
  const circles = coords.map((c, i) => `<circle cx="${c[0]}" cy="${c[1]}" r="${i === coords.length - 1 ? 4 : 2.2}" fill="${color}" opacity="${i === coords.length - 1 ? 1 : .58}"><title>${esc(fmtDate(c[2].x))}: ${fmtInt(c[2].y)}</title></circle>`).join('');
  const mutedColor = cssVar('--muted', '#9aa4b8');
  const textColor = cssVar('--text', '#f3f6ff');
  const grid = [0.25, 0.5, 0.75].map(f => {
    const y = pad + (h - pad * 2) * f;
    return `<line x1="${pad}" x2="${w - pad}" y1="${y}" y2="${y}" stroke="rgba(148,163,205,.22)" stroke-width="1"/>`;
  }).join('');
  return `<svg class="chart-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    ${grid}
    <polygon points="${area}" fill="${color}" opacity=".045"/>
    <polyline points="${line}" fill="none" stroke="${color}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
    ${circles}
    <text x="${pad}" y="${pad - 1}" fill="${mutedColor}" font-size="10" font-family="Consolas, monospace">${esc(fmtDay(valid[0].x))}</text>
    <text x="${w - pad}" y="${pad - 1}" fill="${mutedColor}" font-size="10" text-anchor="end" font-family="Consolas, monospace">${esc(fmtDay(valid[valid.length - 1].x))}</text>
    <text x="${w - pad}" y="${h - 5}" fill="${textColor}" font-size="12" text-anchor="end" font-weight="800" font-family="Consolas, monospace">${fmtNum(valid[valid.length - 1].y)}</text>
  </svg>`;
}

function openModal(html) {
  $('#modalContent').innerHTML = html;
  $('#modalBackdrop').classList.remove('hidden');
  document.body.style.overflow = 'hidden';
}

function closeModal() {
  $('#modalBackdrop').classList.add('hidden');
  document.body.style.overflow = '';
}

async function openChannel(channelId) {
  openModal(`<div class="empty-state loading-shimmer">Loading channel detail…</div>`);
  try {
    const data = await api(`/api/channels/${channelId}`);
    const c = data.channel;
    const videos = data.videos || [];
    const snaps = data.snapshots || [];
    const latestOwnerRows = new Map();
    (data.owner_snapshots || []).forEach(row => {
      if (!latestOwnerRows.has(row.video_id)) latestOwnerRows.set(row.video_id, row);
    });
    const ownerRows = [...latestOwnerRows.values()];
    const ownerTotals = ownerRows.reduce((sum, row) => ({
      impressions: sum.impressions + (row.impressions || 0),
      minutes: sum.minutes + (row.estimated_minutes_watched || 0),
      gained: sum.gained + (row.subscribers_gained || 0),
      lost: sum.lost + (row.subscribers_lost || 0),
      shares: sum.shares + (row.shares || 0),
    }), { impressions: 0, minutes: 0, gained: 0, lost: 0, shares: 0 });
    const avgCtr = ownerRows.length ? ownerRows.reduce((sum, row) => sum + (row.impression_click_through_rate || 0), 0) / ownerRows.length : 0;
    const avgWatched = ownerRows.length ? ownerRows.reduce((sum, row) => sum + (row.average_view_percentage || 0), 0) / ownerRows.length : 0;
    const ownerSummaryHtml = ownerRows.length ? `
      <div class="section-head"><h2>Owner analytics</h2><span class="muted">${ownerRows.length} videos synced</span></div>
      <div class="metric-grid">
        ${metricCard('Impressions', fmtInt(ownerTotals.impressions), 'lifetime synced total')}
        ${metricCard('Avg click-through', fmtPct(avgCtr), 'across synced videos')}
        ${metricCard('Watch time', fmtInt(ownerTotals.minutes), 'estimated minutes')}
        ${metricCard('Avg watched', fmtPct(avgWatched), 'across synced videos')}
        ${metricCard('Subscribers gained', fmtInt(ownerTotals.gained), `${fmtInt(ownerTotals.lost)} lost`)}
        ${metricCard('Shares', fmtInt(ownerTotals.shares), 'owner analytics')}
      </div>
    ` : '';
    const ownerDaily = data.owner_daily || [];
    const ownerImpressionPoints = ownerDaily.map(row => ({ x: row.report_date, y: row.impressions }));
    const ownerWatchPoints = ownerDaily.map(row => ({ x: row.report_date, y: row.estimated_minutes_watched }));
    const ownerChartsHtml = ownerDaily.length ? `
        <div class="chart-panel"><h3>Thumbnail impressions</h3>${chartSvg(ownerImpressionPoints, '#83b8ff')}</div>
        <div class="chart-panel"><h3>Watch minutes</h3>${chartSvg(ownerWatchPoints, '#c4a5ff')}</div>
    ` : '';
    const followerPoints = snaps.map(s => ({ x: s.captured_at, y: s.followers }));
    const viewPoints = snaps.map(s => ({ x: s.captured_at, y: s.total_views }));
    const insightHtml = (data.insights || []).map(i => `<div class="insight-card ${esc(i.severity || '')}"><div class="insight-title">${esc(i.title)}</div><div class="insight-body">${esc(i.body)}</div></div>`).join('');
    const topVideos = [...videos].sort((a, b) => (b.views || 0) - (a.views || 0)).slice(0, 20);
    const depth = data.analytics || {};
    const depthSummary = depth.summary || {};
    const cadence = depth.cadence || {};
    const topFormat = [...(depth.formats || [])].filter(row => row.count > 0).sort((a, b) => (b.average_views || 0) - (a.average_views || 0))[0];
    const bestHour = [...(depth.hours || [])].filter(row => row.count > 0).sort((a, b) => (b.average_views || 0) - (a.average_views || 0))[0];
    openModal(`
      <div class="modal-head">
        ${thumb({ thumbnail_url: c.avatar_url, title: c.display_name }, 'avatar')}
        <div style="flex:1">
          <h2 class="modal-title">${esc(c.display_name || c.handle)}</h2>
          <div class="modal-sub">@${esc(c.handle)} · ${esc(c.platform)} ${c.joined_at ? `· ${esc(c.joined_at)}` : ''}</div>
        </div>
        ${platformBadge(c.platform)}
      </div>
      <div class="detail-actions">
        ${c.channel_url ? `<a class="btn ghost" href="${esc(c.channel_url)}" target="_blank">Open channel</a>` : ''}
        <button class="btn primary" id="modalRefresh">Refresh now</button>
        <button class="btn danger" id="modalDelete">Stop tracking</button>
      </div>
      ${c.last_error ? `<div class="caption-box error-text">${esc(c.last_error)}</div>` : ''}
      <div class="metric-grid">
        ${metricCard(c.platform === 'youtube' ? 'Subscribers' : 'Followers', fmtNum(c.followers), `${fmtDelta(c.followers_7d_delta)} / 7d`)}
        ${metricCard('Total views', fmtNum(c.total_views), `${fmtDelta(c.views_7d_delta)} / 7d`)}
        ${metricCard('Videos', fmtNum(c.video_count), `${fmtNum(c.videos_collected)} collected`)}
        ${metricCard('Avg engagement', fmtPct(c.average_engagement), `median ${fmtNum(c.median_views)} views`)}
        ${metricCard('Posts / week', Number(cadence.posts_per_week_28d || 0).toFixed(1), `${fmtNum(cadence.active_days_last_28d || 0)} active days / 28d`)}
        ${metricCard('P90 video', fmtNum(depthSummary.p90_views || 0), `P75 ${fmtNum(depthSummary.p75_views || 0)}`)}
        ${metricCard('Best hour', bestHour ? esc(bestHour.label) : '-', bestHour ? `avg ${fmtNum(bestHour.average_views)} across ${fmtNum(bestHour.count)}` : 'needs more posts')}
        ${metricCard('Top format', topFormat ? esc(topFormat.label) : '-', topFormat ? `avg ${fmtNum(topFormat.average_views)} views` : 'unlabeled or no posts')}
      </div>
      ${ownerSummaryHtml}
      <div class="modal-grid">
        <div class="chart-panel"><h3>Audience growth</h3>${chartSvg(followerPoints, cssVar('--good', '#57f287'))}</div>
        <div class="chart-panel"><h3>Total views growth</h3>${chartSvg(viewPoints, cssVar('--accent', '#6d7cff'))}</div>
        ${ownerChartsHtml}
      </div>
      <div class="section-head"><h2>What changed</h2></div>
      <div class="insight-grid">${insightHtml || '<div class="empty-state">No changes measured yet.</div>'}</div>
      <div class="section-head"><h2>Top videos</h2><span class="muted">${videos.length} public videos collected</span></div>
      <div class="table-card"><table class="data-table"><thead><tr><th>Video</th><th>Age</th><th>Views</th><th>Likes</th><th>Engagement</th><th>Velocity</th></tr></thead><tbody>
        ${topVideos.map(v => `<tr><td><div class="video-cell">${thumb(v)}<div><div class="video-title" data-video-id="${v.id}">${esc(v.title)}</div><div class="video-caption">${esc(v.local_clip_id || '')}</div></div></div></td><td>${fmtAge(v.published_at)}</td><td class="num">${fmtInt(v.views)}</td><td class="num">${fmtInt(v.likes)}</td><td>${fmtPct(v.engagement_rate)}</td><td>${esc(fmtVelocity(v))}</td></tr>`).join('')}
      </tbody></table></div>
    `);
    $('#modalRefresh')?.addEventListener('click', async () => {
      try {
        const result = await api(`/api/channels/${channelId}/refresh`, { method: 'POST', body: {} });
        toast('Refresh started');
        if (result.job_id) state.watchedJobs.add(result.job_id);
        closeModal();
      } catch (err) { toast(err.message, 'bad'); }
    });
    $('#modalDelete')?.addEventListener('click', async () => {
      if (!confirm(`Stop tracking ${c.display_name || c.handle}? Local history for this channel will be deleted.`)) return;
      try {
        await api(`/api/channels/${channelId}`, { method: 'DELETE' });
        toast('Channel removed');
        closeModal();
        loadAll();
      } catch (err) { toast(err.message, 'bad'); }
    });
    $('#modalContent').querySelectorAll('[data-video-id]').forEach(el => {
      el.addEventListener('click', () => openVideo(Number(el.dataset.videoId)));
    });
  } catch (err) {
    openModal(`<div class="empty-state error-text">${esc(err.message)}</div>`);
  }
}

async function openVideo(videoId) {
  openModal(`<div class="empty-state loading-shimmer">Loading video detail…</div>`);
  try {
    const data = await api(`/api/videos/${videoId}`);
    const v = data.video;
    const snapshots = data.snapshots || [];
    const points = snapshots.map(s => ({ x: s.captured_at, y: s.views }));
    const likePoints = snapshots.map(s => ({ x: s.captured_at, y: s.likes }));
    const deltaPoints = snapshots.map((s, index) => {
      if (!index) return null;
      return { x: s.captured_at, y: (s.views || 0) - (snapshots[index - 1].views || 0) };
    }).filter(Boolean);
    const link = data.calendar_link;
    const owner = data.owner_snapshot;
    const ownerRaw = parseOwnerRaw(owner);
    const trafficRows = (ownerRaw.top_traffic_sources || []).slice(0, 4).map(row =>
      `<div class="source-row"><span>${esc(String(row.traffic_source_type || 'unknown').replaceAll('_', ' ').toLowerCase())}</span><strong>${fmtInt(row.views)} views</strong></div>`
    ).join('');
    const ownerHtml = owner ? `
      <div class="section-head"><h2>Owner analytics</h2><span class="muted">synced ${fmtDate(owner.captured_at)}</span></div>
      <div class="metric-grid">
        ${metricCard('Impressions', fmtInt(owner.impressions), 'thumbnail shown')}
        ${metricCard('Click-through', fmtPct(owner.impression_click_through_rate), 'from impressions')}
        ${metricCard('Avg view duration', fmtDuration(owner.average_view_duration), `${fmtPct(owner.average_view_percentage)} watched`)}
        ${metricCard('Watch time', fmtInt(owner.estimated_minutes_watched), 'estimated minutes')}
        ${metricCard('Subscribers gained', fmtInt(owner.subscribers_gained), `${fmtInt(owner.subscribers_lost)} lost`)}
        ${metricCard('Shares', fmtInt(owner.shares), `${fmtInt(owner.comments)} comments`)}
      </div>
      ${trafficRows ? `<div class="chart-panel owner-traffic"><h3>Top traffic sources</h3>${trafficRows}</div>` : ''}
    ` : '';
    openModal(`
      <div class="modal-head">
        ${thumb(v, 'thumb')}
        <div style="flex:1">
          <h2 class="modal-title">${esc(v.title || v.platform_video_id)}</h2>
          <div class="modal-sub">${esc(v.channel_name || v.channel_handle)} · ${fmtDate(v.published_at)} · ${esc(v.platform)}</div>
        </div>
        ${platformBadge(v.platform)}
      </div>
      <div class="detail-actions">
        ${v.url ? `<a class="btn ghost" href="${esc(v.url)}" target="_blank">Open video</a>` : ''}
        ${v.local_clip_id ? pill(v.local_clip_id, 'purple') : pill('not linked to a posting item', '')}
        ${v.format_label ? pill(v.format_label, 'blue') : ''}
      </div>
      <div class="metric-grid">
        ${metricCard('Views', fmtInt(v.views), `${fmtDelta(v.views_24h_delta)} / 24h`)}
        ${metricCard('Likes', fmtInt(v.likes), `${fmtNum(v.comments)} comments`)}
        ${metricCard('Engagement', fmtPct(v.engagement_rate), `${fmtNum(v.interactions)} interactions`)}
        ${metricCard('Velocity', esc(fmtVelocity(v)), v.outlier_confident ? `${Number(v.outlier_score || 0).toFixed(1)}× channel median` : 'early channel baseline')}
        ${metricCard('7d growth', fmtDelta(v.views_7d_delta), v.views_7d_delta === null || v.views_7d_delta === undefined ? 'needs older snapshot' : 'measured views')}
        ${metricCard('Since tracking', fmtDelta(v.views_since_tracking), `${fmtNum(v.snapshot_count || 0)} snapshots`)}
        ${metricCard('Likes / 1K views', Number(v.likes_per_1000_views || 0).toFixed(1), `${Number(v.comments_per_1000_views || 0).toFixed(1)} comments / 1K`)}
        ${metricCard('Channel rank', v.channel_view_rank ? `#${fmtNum(v.channel_view_rank)}` : '-', v.channel_video_count ? `of ${fmtNum(v.channel_video_count)} · beats ${Math.round(v.channel_view_percentile || 0)}%` : 'no channel baseline')}
      </div>
      ${ownerHtml}
      <div class="modal-grid">
        <div class="chart-panel"><h3>Views since tracking</h3>${chartSvg(points, cssVar('--accent', '#6d7cff'))}</div>
        <div class="chart-panel"><h3>Views gained per sync</h3>${chartSvg(deltaPoints, cssVar('--good', '#57f287'))}</div>
        <div class="chart-panel"><h3>Likes since tracking</h3>${chartSvg(likePoints, cssVar('--purple', '#c4a5ff'))}</div>
        <div>
          <h3>Caption / description</h3>
          <div class="caption-box">${esc(v.caption || v.title || 'No caption available')}</div>
          <div class="caption-box" style="margin-top:9px">
            First tracked: ${fmtDate(v.first_tracked_at)}<br>
            Tracking span: ${v.tracking_hours ? `${Number(v.tracking_hours).toFixed(1)}h` : '-'}<br>
            Likes gained since tracking: ${fmtNum(v.likes_since_tracking || 0)}<br>
            Comments gained since tracking: ${fmtNum(v.comments_since_tracking || 0)}
          </div>
        </div>
      </div>
      ${link ? `<div class="section-head"><h2>Posting context</h2></div>
      <div class="caption-box">
        <strong>${esc(link.title || link.local_clip_id)}</strong><br>
        TikTok: ${esc(link.tiktok_status || '-')} at ${fmtDate(link.scheduled_tiktok)}<br>
        YouTube: ${esc(link.youtube_status || '-')} at ${fmtDate(link.scheduled_youtube)}<br>
        ${link.video_path ? `Local file: ${esc(link.video_path)}` : ''}
      </div>` : ''}
    `);
  } catch (err) {
    openModal(`<div class="empty-state error-text">${esc(err.message)}</div>`);
  }
}

async function pollJobs() {
  try {
    const data = await api('/api/jobs');
    const previous = new Map((state.jobs || []).map(j => [j.id, j.status]));
    state.jobs = data.jobs || [];
    renderJobs();
    const running = state.jobs.filter(j => j.status === 'running');
    if (running.length) {
      $('#syncStatus').textContent = `Syncing ${running.length} job${running.length === 1 ? '' : 's'}`;
      $('#statusDot').className = 'status-dot';
    } else if ($('#syncStatus').textContent.startsWith('Syncing')) {
      $('#syncStatus').textContent = 'Ready';
      $('#statusDot').className = 'status-dot ok';
    }
    let completedWatched = false;
    for (const id of [...state.watchedJobs]) {
      const job = state.jobs.find(j => Number(j.id) === Number(id));
      if (job && job.status !== 'running') {
        state.watchedJobs.delete(id);
        completedWatched = true;
        toast(job.status === 'success' ? (job.message || 'Sync completed') : `Sync failed: ${job.message || 'unknown error'}`, job.status === 'success' ? 'good' : 'bad');
      }
    }
    const anyFinished = state.jobs.some(j => j.status !== 'running' && previous.get(j.id) === 'running');
    if (completedWatched || anyFinished) loadAll();
  } catch (err) {
    // Local server restarts are normal here; keep polling without noisy errors.
  }
}

function switchView(view) {
  state.view = view;
  if (window.location.hash !== `#${view}`) window.history.replaceState(null, '', `#${view}`);
  $$('.nav-btn').forEach(btn => btn.classList.toggle('active', btn.dataset.view === view));
  $$('.view').forEach(el => el.classList.toggle('active', el.id === view));
  const titles = {
    overview: ['Overview', 'Audience, views, posting performance, and cross-platform results.'],
    leaderboard: ['Videos', 'Every tracked public video, ranked by performance.'],
    analytics: ['Analytics', 'Deeper format, timing, momentum, distribution, and audience-quality signals.'],
    compare: ['Compare', 'TikTok versus YouTube results for the same clips.'],
    calendar: ['Calendar', 'Scheduled posts connected to measured performance.'],
    settings: ['Settings', 'App updates, collectors, account access, sync jobs, and local data sources.'],
  };
  $('#pageTitle').textContent = titles[view][0];
  $('#pageSubtitle').textContent = titles[view][1];
}

function bindEvents() {
  $$('.nav-btn').forEach(btn => btn.addEventListener('click', () => switchView(btn.dataset.view)));
  ['videoSearch', 'platformFilter', 'formatFilter', 'metricSort'].forEach(id => {
    $('#' + id)?.addEventListener('input', renderLeaderboard);
    $('#' + id)?.addEventListener('change', renderLeaderboard);
  });
  $('#calendarFilter')?.addEventListener('change', renderCalendar);
  $('#updateContent')?.addEventListener('click', event => {
    const button = event.target.closest('[data-update-action]');
    if (!button) return;
    const action = button.dataset.updateAction;
    if (action === 'check') checkForUpdates();
    if (action === 'download') downloadUpdate();
    if (action === 'apply') applyDownloadedUpdate();
  });
  $('#modalClose').addEventListener('click', closeModal);
  $('#modalBackdrop').addEventListener('click', event => {
    if (event.target === $('#modalBackdrop')) closeModal();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !$('#modalBackdrop').classList.contains('hidden')) closeModal();
  });

  $('#addChannelForm').addEventListener('submit', async event => {
    event.preventDefault();
    const input = $('#channelInput').value.trim();
    if (!input) return toast('Enter a channel handle or URL first', 'bad');
    const platform = $('#platformInput').value;
    try {
      const result = await api('/api/channels', {
        method: 'POST',
        body: { input, platform: platform === 'auto' ? null : platform },
      });
      toast(result.created ? 'Channel added; first sync started' : 'Channel already tracked; refresh started');
      if (result.job_id) state.watchedJobs.add(result.job_id);
      $('#channelInput').value = '';
      loadAll();
    } catch (err) {
      toast(err.message, 'bad');
    }
  });

  $('#refreshAllBtn').addEventListener('click', async () => {
    try {
      const result = await api('/api/refresh-all', { method: 'POST', body: {} });
      result.job_ids.forEach(id => state.watchedJobs.add(id));
      toast(result.job_ids.length ? `Started ${result.job_ids.length} refresh jobs` : 'Everything is already refreshing');
    } catch (err) { toast(err.message, 'bad'); }
  });

  $('#importCalendarBtn').addEventListener('click', async () => {
    try {
      const result = await api('/api/import-calendar', { method: 'POST' });
      toast(`Imported ${result.imported} calendar items; matched ${result.matched} videos`);
      loadAll();
    } catch (err) { toast(err.message, 'bad'); }
  });

  $('#settingsForm').addEventListener('submit', async event => {
    event.preventDefault();
    try {
      const body = {
        max_videos_per_channel: Number($('#maxVideos').value || 100),
        auto_refresh_minutes: Number($('#autoRefresh').value || 0),
        clip_calendar_path: $('#calendarPath').value.trim(),
        format_rules: $('#formatRules').value,
      };
      const key = $('#youtubeApiKey').value.trim();
      if (key) body.youtube_api_key = key;
      await api('/api/settings', { method: 'POST', body });
      $('#youtubeApiKey').value = '';
      toast('Settings saved');
      loadAll();
    } catch (err) { toast(err.message, 'bad'); }
  });

  $('#copyRedirect')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText($('#youtubeRedirectUri').textContent.trim());
      toast('Redirect URI copied');
    } catch {
      toast('Copy failed; select the redirect URI manually', 'bad');
    }
  });

  $('#youtubeOAuthForm')?.addEventListener('submit', async event => {
    event.preventDefault();
    try {
      const clientId = $('#youtubeClientId').value.trim();
      const clientSecret = $('#youtubeClientSecret').value.trim();
      await api('/api/connections/youtube/config', {
        method: 'POST',
        body: { client_id: clientId, client_secret: clientSecret },
      });
      $('#youtubeClientId').value = '';
      $('#youtubeClientSecret').value = '';
      toast('YouTube OAuth client saved');
      loadAll();
    } catch (err) { toast(err.message, 'bad'); }
  });

  $('#connectYouTube')?.addEventListener('click', async () => {
    try {
      await api('/api/connections/youtube/start', { method: 'POST', body: {} });
      toast('Google sign-in opened in your browser. Finish approval there.');
    } catch (err) { toast(err.message, 'bad'); }
  });

  $('#syncYouTube')?.addEventListener('click', async () => {
    try {
      const result = await api('/api/connections/youtube/sync', { method: 'POST', body: {} });
      if (result.job_id) state.watchedJobs.add(result.job_id);
      toast('Owner analytics sync started');
      pollJobs();
    } catch (err) {
      toast(err.message, 'bad');
    }
  });

  $('#disconnectYouTube')?.addEventListener('click', async () => {
    if (!confirm('Disconnect YouTube owner analytics? Stored encrypted tokens will be deleted.')) return;
    try {
      await api('/api/connections/youtube/disconnect', { method: 'POST', body: {} });
      toast('YouTube owner analytics disconnected');
      loadAll();
    } catch (err) { toast(err.message, 'bad'); }
  });
}

bindAppearance();
bindEvents();
const initialView = window.location.hash.slice(1);
if (['overview', 'leaderboard', 'analytics', 'compare', 'calendar', 'settings'].includes(initialView)) switchView(initialView);
loadAll(true);
showPendingWhatsNew();
setInterval(pollJobs, 5000);
setTimeout(pollJobs, 1000);
