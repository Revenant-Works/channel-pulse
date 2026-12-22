async function loadHomeStatus() {
  const statusText = document.getElementById('homeStatusText');
  const statusBox = document.getElementById('homeStatus');
  try {
    const [status, overview] = await Promise.all([
      fetch('/api/status').then(r => r.json()),
      fetch('/api/overview').then(r => r.json()),
    ]);
    if (statusText) statusText.textContent = `Local service online · ${overview.total_channels || 0} channels`;
    statusBox?.classList.add('online');
    const setText = (id, value) => {
      const el = document.getElementById(id);
      if (el) el.textContent = new Intl.NumberFormat().format(value || 0);
    };
    setText('previewViews', overview.total_views);
    setText('previewChannels', overview.total_channels);
    setText('previewVideos', overview.total_videos);
  } catch (err) {
    if (statusText) statusText.textContent = 'Local service unavailable';
    statusBox?.classList.add('offline');
  }
}

loadHomeStatus();
