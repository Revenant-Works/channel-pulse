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

function escHome(value) {
  return String(value ?? '').replace(/[&<>'"]/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'
  }[ch]));
}

function releaseNotesList(pending) {
  const notes = (pending.notes_summary || []).slice(0, 10);
  if (!notes.length) return '<div class="muted">Release notes are available on GitHub.</div>';
  return `<ul class="update-notes">${notes.map(line => `<li>${escHome(line)}</li>`).join('')}</ul>`;
}

function showHomeWhatsNew(pending) {
  if (document.querySelector('.modal-backdrop.home-whats-new')) return;
  const backdrop = document.createElement('div');
  backdrop.className = 'modal-backdrop home-whats-new';
  backdrop.innerHTML = `
    <div class="modal home-update-modal" role="dialog" aria-modal="true" aria-label="Chaos Tracker updated">
      <button class="modal-close" type="button" aria-label="Close">×</button>
      <div class="modal-head">
        <div class="update-badge">v${escHome(pending.version || '')}</div>
        <div style="flex:1">
          <h2 class="modal-title">Chaos Tracker updated</h2>
          <div class="modal-sub">${pending.previous_version ? `Version ${escHome(pending.previous_version)} to ` : ''}version ${escHome(pending.version || '')} is now installed.</div>
        </div>
      </div>
      <div class="update-whats-new">
        <h3>What was added</h3>
        ${releaseNotesList(pending)}
      </div>
      <div class="detail-actions">
        <button class="btn primary" type="button" data-home-update-close>Start using it</button>
        ${pending.html_url ? `<a class="btn ghost" href="${escHome(pending.html_url)}" target="_blank" rel="noopener">Full release notes</a>` : ''}
      </div>
    </div>`;
  document.body.appendChild(backdrop);
  const close = () => backdrop.remove();
  backdrop.querySelector('.modal-close')?.addEventListener('click', close);
  backdrop.querySelector('[data-home-update-close]')?.addEventListener('click', close);
  backdrop.addEventListener('click', event => {
    if (event.target === backdrop) close();
  });
  fetch('/api/updates/whats-new/dismiss', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  }).catch(() => {});
}

async function checkHomeWhatsNew() {
  try {
    const response = await fetch('/api/updates/whats-new');
    const data = await response.json();
    if (data.pending) showHomeWhatsNew(data.pending);
  } catch (err) {
    // Startup should never depend on update metadata.
  }
}

loadHomeStatus();
checkHomeWhatsNew();
