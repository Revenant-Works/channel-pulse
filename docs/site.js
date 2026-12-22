(function () {
  var toggle = document.querySelector('.nav-toggle');
  var links = document.getElementById('navLinks');
  if (toggle && links) {
    toggle.addEventListener('click', function () {
      var open = links.classList.toggle('open');
      toggle.setAttribute('aria-expanded', String(open));
    });
    links.addEventListener('click', function (event) {
      if (event.target && event.target.tagName === 'A') {
        links.classList.remove('open');
        toggle.setAttribute('aria-expanded', 'false');
      }
    });
  }

  var year = document.getElementById('year');
  if (year) year.textContent = String(new Date().getFullYear());

  var revealItems = Array.prototype.slice.call(document.querySelectorAll('.reveal'));
  if (!('IntersectionObserver' in window)) {
    revealItems.forEach(function (item) { item.classList.add('visible'); });
  } else {
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add('visible');
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12 });
    revealItems.forEach(function (item) { observer.observe(item); });
  }

  var releaseVersion = document.getElementById('releaseVersion');
  var assetNote = document.getElementById('assetNote');
  fetch('https://api.github.com/repos/Revenant-Works/channel-pulse/releases/latest', {
    headers: { Accept: 'application/vnd.github+json' }
  }).then(function (response) {
    if (!response.ok) throw new Error('release request failed');
    return response.json();
  }).then(function (release) {
    if (releaseVersion && release.name) releaseVersion.textContent = release.name + ' · free and open source';
    var installer = (release.assets || []).find(function (asset) { return asset.name === 'ChaosTrackerSetup.exe'; });
    if (assetNote && installer && installer.size) {
      var mb = (installer.size / 1024 / 1024).toFixed(1);
      assetNote.textContent = 'Windows 10/11 x64 · ' + mb + ' MB · unsigned build';
    }
  }).catch(function () {
    if (releaseVersion) releaseVersion.textContent = 'Free and open source';
  });
})();
