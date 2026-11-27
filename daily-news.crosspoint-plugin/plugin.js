// Daily News - browser-side card for the CrossPoint web file manager.
// Lets you set the newsroom address, preview editions, and pull one to /News
// without touching the SD card by hand. The on-reader screen (device.json)
// works on its own; this card is just a convenience.

CrossPoint.registerPlugin((container, api) => {
  const esc = (s) =>
    String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const b64 = (str) => btoa(unescape(encodeURIComponent(str)));
  const clean = (u) => String(u || '').trim().replace(/\/+$/, '');

  container.innerHTML = `
    <div style="font-family:system-ui,sans-serif;max-width:560px">
      <h3 style="margin:0 0 6px">Daily News</h3>
      <p style="margin:0 0 10px;color:#555">Newsroom address (where editions.json lives):</p>
      <input id="dn-url" type="url" style="width:100%;padding:6px;box-sizing:border-box"
             placeholder="https://you.github.io/daily-news">
      <div style="margin:10px 0;display:flex;gap:8px;flex-wrap:wrap">
        <button id="dn-save">Save</button>
        <button id="dn-check">Check editions</button>
      </div>
      <div id="dn-status" style="color:#555;font-size:14px"></div>
      <ul id="dn-list" style="padding-left:18px"></ul>
    </div>`;

  const $ = (id) => container.querySelector('#' + id);
  const status = (msg) => { $('dn-status').textContent = msg; };

  // Load current config.
  fetch(api.pluginFile('config.json'))
    .then((r) => (r.ok ? r.json() : {}))
    .then((cfg) => { $('dn-url').value = cfg.feed_url || ''; })
    .catch(() => {});

  $('dn-save').onclick = async () => {
    const url = clean($('dn-url').value);
    if (!/^https?:\/\//.test(url)) return status('Enter a full http(s) address.');
    try {
      await api.writeFile(`${api.dir}/config.json`, b64(JSON.stringify({ feed_url: url }, null, 2)));
      status('Saved. The reader will use this address next time you open Daily News.');
    } catch (e) {
      status('Could not save: ' + e);
    }
  };

  $('dn-check').onclick = async () => {
    const url = clean($('dn-url').value);
    if (!url) return status('Enter the newsroom address first.');
    status('Checking…');
    $('dn-list').innerHTML = '';
    try {
      // Fetched by the reader itself (the browser would hit CORS).
      const res = await api.relay('GET', `${url}/editions.json`, {}, '');
      if (res.status !== 200) return status(`Newsroom answered HTTP ${res.status}.`);
      const data = JSON.parse(res.body);
      const eds = data.editions || [];
      status(eds.length ? `${eds.length} edition(s) available.` : 'No editions published yet.');
      for (const ed of eds) {
        const li = document.createElement('li');
        li.innerHTML = `${esc(ed.title)} <small style="color:#777">${esc(ed.blurb)}</small> `;
        const btn = document.createElement('button');
        btn.textContent = 'Send to reader';
        btn.onclick = async () => {
          btn.disabled = true;
          btn.textContent = 'Downloading…';
          try {
            await api.fetchToSd(ed.url, `/News/${ed.id}.epub`, {});
            btn.textContent = 'Saved to /News';
          } catch (e) {
            btn.textContent = 'Failed';
            btn.disabled = false;
            status('Download failed: ' + e);
          }
        };
        li.appendChild(btn);
        $('dn-list').appendChild(li);
      }
    } catch (e) {
      status('Could not reach the newsroom: ' + e);
    }
  };
});
