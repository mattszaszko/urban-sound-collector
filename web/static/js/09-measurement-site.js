/* noiserisk web UI — "Where is the device?": the site record for recordings.
 * Classic script; files load in numeric order and share globals.
 * Used in the start form (Record) and the site dialog (Data). Self-initialising:
 * other files don't call into this one.
 */
// ── Site record (address, side, floor, mounting) ────────────────────────
const SITE_LAST_KEY = 'usc-last-site';
const PDOK_LOCATIESERVER = 'https://api.pdok.nl/bzk/locatieserver/search/v3_1';
const SITE_SIDE_SHORT = {
  north: 'N', 'north-east': 'NE', east: 'E', 'south-east': 'SE',
  south: 'S', 'south-west': 'SW', west: 'W', 'north-west': 'NW',
};

function siteFloorLabel(floor) {
  if (floor === null || floor === undefined) return '';
  if (floor === 0) return 'ground floor';
  const n = floor % 100;
  const suffix = n >= 11 && n <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' }[floor % 10] || 'th');
  return `${floor}${suffix} floor`;
}

/** "Lijnmarkt 20 · SW · 2nd floor" (same as core/site.py short_label). */
function siteShortLabel(site) {
  if (!site) return '';
  const street = String(site.address_label || '').split(',')[0].trim();
  return [street, SITE_SIDE_SHORT[site.side] || '', siteFloorLabel(site.floor)].filter(Boolean).join(' · ');
}

function readLastSite() {
  try {
    const raw = localStorage.getItem(SITE_LAST_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function saveLastSite(site) {
  try {
    if (site) localStorage.setItem(SITE_LAST_KEY, JSON.stringify(site));
  } catch { /* storage full or blocked */ }
}

/** PDOK "POINT(lon lat)" → { lat, lon }. */
function parsePdokPoint(text) {
  const m = /POINT\(([-\d.]+) ([-\d.]+)\)/.exec(String(text || ''));
  return m ? { lon: Number(m[1]), lat: Number(m[2]) } : null;
}

/**
 * One set of site fields (see the site_fields macro in index.html).
 * getSite() returns the record, or null while no address is picked.
 */
function createSiteFields(root, { onChange } = {}) {
  const q = (sel) => root.querySelector(sel);
  const address = q('[data-site-address]');
  const list = q('[data-site-suggest]');
  const note = q('[data-site-address-note]');
  const side = q('[data-site-side]');
  const floor = q('[data-site-floor]');
  const mounting = q('[data-site-mounting]');
  const mountingNote = q('[data-site-mounting-note]');
  const text = q('[data-site-note]');
  const publish = q('[data-site-publish]');
  const defaultNote = note ? note.textContent : '';
  let picked = null; // { address_id, address_label, lat, lon }
  let items = [];
  let active = -1;
  let timer = null;
  let abort = null;

  const changed = () => { if (onChange) onChange(); };
  const setNote = (msg, isError) => {
    if (!note) return;
    note.textContent = msg || defaultNote;
    note.style.color = isError ? 'var(--red)' : '';
  };
  const closeList = () => {
    items = [];
    active = -1;
    list.hidden = true;
    list.replaceChildren();
    address.setAttribute('aria-expanded', 'false');
  };
  const markPicked = () => address.classList.toggle('is-picked', !!picked);

  const choose = async (item) => {
    closeList();
    address.value = item.weergavenaam;
    setNote('Looking up the address…');
    try {
      const r = await fetch(`${PDOK_LOCATIESERVER}/lookup?id=${encodeURIComponent(item.id)}&fl=id,weergavenaam,centroide_ll`);
      const doc = (await r.json()).response.docs[0];
      const point = doc && parsePdokPoint(doc.centroide_ll);
      if (!point) throw new Error('no point');
      picked = { address_id: doc.id, address_label: doc.weergavenaam, lat: point.lat, lon: point.lon };
      address.value = doc.weergavenaam;
      setNote('');
    } catch {
      picked = null;
      setNote('Could not look up this address. Check the connection and pick it again.', true);
    }
    markPicked();
    changed();
  };

  const render = () => {
    list.replaceChildren(...items.map((item, i) => {
      const li = document.createElement('li');
      li.textContent = item.weergavenaam;
      li.setAttribute('role', 'option');
      li.setAttribute('aria-selected', String(i === active));
      li.addEventListener('mousedown', (e) => {
        e.preventDefault(); // keep focus in the input
        choose(item);
      });
      return li;
    }));
    list.hidden = items.length === 0;
    address.setAttribute('aria-expanded', String(items.length > 0));
  };

  address.addEventListener('input', () => {
    if (picked) {
      picked = null;
      markPicked();
      changed();
    }
    clearTimeout(timer);
    const term = address.value.trim();
    if (term.length < 3) {
      closeList();
      setNote('');
      return;
    }
    timer = setTimeout(async () => {
      if (abort) abort.abort();
      abort = new AbortController();
      try {
        const url = `${PDOK_LOCATIESERVER}/suggest?q=${encodeURIComponent(term)}&fq=type:adres&rows=6`;
        const r = await fetch(url, { signal: abort.signal });
        items = (await r.json()).response.docs || [];
        active = -1;
        render();
        setNote(items.length ? '' : 'No addresses found. Try street and number, or postcode and number.', !items.length);
      } catch (err) {
        if (err.name !== 'AbortError') setNote('Address search is not reachable right now.', true);
      }
    }, 250);
  });
  address.addEventListener('keydown', (e) => {
    if (list.hidden || !items.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      active = (active + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      render();
    } else if (e.key === 'Enter') {
      e.preventDefault(); // don't submit the start form
      choose(items[active >= 0 ? active : 0]);
    } else if (e.key === 'Escape') {
      closeList();
    }
  });
  address.addEventListener('blur', () => setTimeout(closeList, 150));
  mounting.addEventListener('change', () => { if (mountingNote) mountingNote.hidden = true; });
  [side, floor, mounting, text, publish].forEach((el) => {
    el.addEventListener('input', changed);
    el.addEventListener('change', changed);
  });

  return {
    getSite() {
      if (!picked) return null;
      const f = floor.value.trim();
      return {
        ...picked,
        side: side.value || null,
        floor: f === '' ? null : Math.max(0, parseInt(f, 10) || 0),
        mounting: mounting.value || null,
        note: text.value.trim(),
        publish: !!publish.checked,
      };
    },
    /** Typed something but didn't pick from the list. */
    isUnfinished() {
      return !picked && address.value.trim() !== '';
    },
    setSite(site) {
      picked = site && site.address_id
        ? { address_id: site.address_id, address_label: site.address_label, lat: site.lat, lon: site.lon }
        : null;
      address.value = picked ? picked.address_label : '';
      side.value = (site && site.side) || '';
      floor.value = site && site.floor !== null && site.floor !== undefined ? String(site.floor) : '';
      mounting.value = (site && site.mounting) || '';
      if (mountingNote) {
        // Old records said "behind an open window" or "indoors": those options are gone.
        const removed = site && site.mounting_removed;
        mountingNote.textContent = removed
          ? `This site said "${removed}", which is no longer an option. Pick on the façade or free-standing.`
          : '';
        mountingNote.hidden = !removed;
      }
      text.value = (site && site.note) || '';
      publish.checked = !!(site && site.publish);
      setNote('');
      markPicked();
      closeList();
    },
    focus() { address.focus(); },
  };
}

// ── Start form ──────────────────────────────────────────────────────────
(function initStartSite() {
  const root = document.querySelector('[data-site-fields="start-site"]');
  const hidden = document.getElementById('start-site');
  const summary = document.getElementById('start-site-summary');
  const clear = document.getElementById('start-site-clear');
  const form = document.getElementById('start-recording-form');
  if (!root || !hidden || !form) return;

  const sync = () => {
    const site = fields.getSite();
    hidden.value = site ? JSON.stringify(site) : '';
    if (summary) {
      summary.textContent = site ? siteShortLabel(site) : (fields.isUnfinished() ? 'Pick an address from the list' : 'Optional');
      summary.classList.toggle('is-set', !!site);
    }
    if (site) saveLastSite(site);
  };
  const fields = createSiteFields(root, { onChange: sync });
  // A week of measuring is often several recordings: start with the last site used.
  fields.setSite(readLastSite());
  sync();
  if (clear) {
    clear.addEventListener('click', () => {
      fields.setSite(null);
      try { localStorage.removeItem(SITE_LAST_KEY); } catch { /* ignore */ }
      sync();
    });
  }
  // Runs before the start handler (capture): don't start with a half-typed address.
  form.addEventListener('submit', (e) => {
    sync();
    if (fields.isUnfinished()) {
      e.preventDefault();
      e.stopImmediatePropagation();
      const details = document.getElementById('start-site-details');
      if (details) details.open = true;
      fields.focus();
    }
  }, true);
}());

// ── Data page: site column, "Set site" and the dialog ───────────────────
(function initSiteDialog() {
  const overlay = document.getElementById('site-overlay');
  const root = document.querySelector('[data-site-fields="dialog-site"]');
  if (!overlay || !root) return;
  const summary = document.getElementById('site-dialog-summary');
  const error = document.getElementById('site-dialog-error');
  const saveBtn = document.getElementById('site-dialog-save');
  const removeBtn = document.getElementById('site-dialog-remove');
  const cancelBtn = document.getElementById('site-dialog-cancel');
  const bulkBtn = document.getElementById('site-bulk-btn');
  const fields = createSiteFields(root, { onChange: () => setInlineStatus(error, '') });
  let files = [];

  const siteOf = (name) => {
    const btn = document.querySelector(`[data-site-edit="${CSS.escape(name)}"]`);
    try {
      return btn ? JSON.parse(btn.getAttribute('data-site') || 'null') : null;
    } catch {
      return null;
    }
  };
  const open = (names) => {
    if (guardViewerAction() || !names.length) return;
    files = names;
    const sites = names.map(siteOf);
    const first = sites.find(Boolean) || null;
    const same = sites.every((s) => s && first && s.address_id === first.address_id);
    // One recording, or all with the same site: edit it. Otherwise start from the last site used.
    fields.setSite(same ? first : readLastSite());
    if (summary) {
      summary.textContent = names.length === 1
        ? `For ${names[0]}.`
        : `For ${names.length} recordings. Their current sites are replaced.`;
    }
    removeBtn.hidden = !sites.some(Boolean);
    setInlineStatus(error, '');
    saveBtn.disabled = false;
    overlay.hidden = false;
    overlay.classList.add('active');
    setTimeout(() => fields.focus(), 30);
  };
  const close = () => {
    overlay.classList.remove('active');
    overlay.hidden = true;
  };
  const submit = async (site) => {
    saveBtn.disabled = true;
    const { ok, data } = await apiFetch('/api/recordings/site', {
      method: 'POST',
      body: JSON.stringify({ files, site }),
    });
    if (ok && data && data.ok) {
      if (site) saveLastSite(site);
      window.location.reload();
      return;
    }
    saveBtn.disabled = false;
    setInlineStatus(error, (data && (data.message || data.error)) || 'Could not save the site.', 'err');
  };

  saveBtn.addEventListener('click', () => {
    const site = fields.getSite();
    if (!site) {
      setInlineStatus(error, 'Pick an address from the suggestions first.', 'err');
      fields.focus();
      return;
    }
    submit(site);
  });
  removeBtn.addEventListener('click', () => submit(null));
  cancelBtn.addEventListener('click', close);
  overlay.addEventListener('click', (e) => { if (e.target === overlay) close(); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && overlay.classList.contains('active')) close();
  });

  document.querySelectorAll('[data-site-edit]').forEach((btn) => {
    btn.addEventListener('click', () => open([btn.getAttribute('data-site-edit')]));
  });
  if (bulkBtn) {
    const syncBulk = () => { bulkBtn.disabled = selectedRecordingNames().length === 0; };
    bulkBtn.addEventListener('click', () => open(selectedRecordingNames()));
    document.addEventListener('change', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('recording-check')) syncBulk();
    });
    syncBulk();
  }
}());

// ── Data page: "Export for map" (one .measurement.json per measured address) ──
(function initMeasurementExport() {
  const btn = document.getElementById('measurement-export-btn');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    if (guardViewerAction()) return;
    const folder = window.prompt(
      'Folder on this device for the export files (relative to the app folder, or a full path):',
      'exports/measurements',
    );
    if (folder === null) return;
    btn.disabled = true;
    const label = btn.textContent;
    btn.textContent = 'Exporting…';
    try {
      const { ok, data } = await apiFetch('/api/measurements/export', {
        method: 'POST',
        body: JSON.stringify({ out_dir: folder }),
      });
      if (ok && data && data.ok) {
        window.alert(`${data.summary}

Folder: ${data.out_dir}`);
      } else {
        window.alert((data && (data.message || data.error)) || 'The export failed.');
      }
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  });
}());
