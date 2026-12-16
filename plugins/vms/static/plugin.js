'use strict';
/* mute's VMs plugin, the page's part: what lc_sensor's vmtop.py watches (the test VMs in
   Google Cloud and on the UTM Macs), from the server's feed (plugin.py). The page asks for
   it every few seconds while it shows the VMs, and that asking is what keeps the feed
   running on the server. */
(() => {
  const { api, esc, btn, clock, nowS, go, render } = mute;
  const NAME = 'vms';
  const POLL = 5000;

  let V = { state: '', error: '', data: null, retry: 0, failed: '' };
  let timer = null;

  async function poll() {
    clearTimeout(timer);
    timer = null;
    if (!mute.showing(NAME)) return;
    const before = `${V.state}|${V.error}|${V.failed}|${V.data?.t}`;
    try {
      V = { ...await api('GET', `/api/plugins/${NAME}`), failed: '' };
    } catch (e) {
      V = { ...V, failed: e.message };
    }
    if (`${V.state}|${V.error}|${V.failed}|${V.data?.t}` !== before) render();
    if (mute.showing(NAME)) timer = setTimeout(poll, V.state === 'starting' ? 2000 : POLL);
  }

  // After every render: start asking once the VMs are on screen (poll() stops by itself).
  function want() {
    if (mute.showing(NAME) && !timer) timer = setTimeout(poll, 0);
  }
  document.addEventListener('visibilitychange', want);

  // vmtop's colours, near each OS family's brand (256-colour indexes there, hex here).
  const OS_COLORS = {
    macOS: '#d0d0d0', Windows: '#5fafff', Debian: '#e0457b', Ubuntu: '#ff8700', RHEL: '#ff5f5f',
    CentOS: '#af87ff', Rocky: '#00d787', AlmaLinux: '#00d7ff', SLES: '#87d75f', openSUSE: '#87d75f',
    Fedora: '#3b9bff', 'Container-Optimized': '#5f87ff', FreeBSD: '#ff4d4d', Linux: '#ffaf00',
  };
  const ARCH_COLORS = { x86_64: '#00afaf', arm64: '#d75fd7' };
  // vmtop's PLATFORM colours, but macOS in its OS grey rather than red, which here means trouble.
  const PLATFORM_COLORS = { Linux: '#ffaf00', Windows: '#00afff', FreeBSD: '#d70000', macOS: '#d0d0d0' };
  const FALLBACK_COLORS = ['#87afd7', '#d7af87', '#afd7af', '#d7afd7', '#ffaf87', '#afd7d7', '#ffd7af', '#87d7ff'];

  function hashColor(text) {
    let h = 0;
    for (const c of String(text)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    return FALLBACK_COLORS[h % FALLBACK_COLORS.length];
  }
  // "Windows Server 2022" by its first word; a custom image ("lc-windows-11-x64-v3") by its platform.
  const osColor = vm => OS_COLORS[String(vm.os).split(' ')[0]] || OS_COLORS[vm.platform] || hashColor(vm.os);
  // The OS without its platform: "Windows Server 2025" on Windows is "Server 2025", "macOS 15" is
  // "15"; "Debian 12" on Linux, or a custom image's name, stays whole. Nothing when the OS is
  // only the platform (a UTM VM's bundle says "Windows").
  function version(vm) {
    const os = String(vm.os || ''), plat = String(vm.platform || '');
    if (plat && os.startsWith(`${plat} `)) return os.slice(plat.length + 1);
    return os === plat ? '' : os;
  }
  const known = v => v && v !== '?' ? v : null;
  const last = pts => pts?.length ? pts[pts.length - 1][1] : null;

  const pct = v => `${Math.round(v * 100)}%`;
  const usd = (x, complete = true) => x == null ? ''
    : `$${x.toLocaleString([], { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${complete ? '' : '+'}`;
  const mib = b => b == null ? '' : b >= 2 ** 30 ? `${(b / 2 ** 30).toFixed(1)} GiB` : `${Math.round(b / 2 ** 20)} MiB`;
  const gib = g => g == null ? '' : `${Math.round(g * 100) / 100} GiB`;
  const upSecs = vm => vm.running && vm.started ? Math.max(0, nowS() - vm.started) : null;
  // What a VM has cost since it last started, at its list price.
  const spentBy = vm => vm.hourly != null && upSecs(vm) != null ? vm.hourly * upSecs(vm) / 3600 : null;
  const whereText = vm => vm.utm ? vm.where.replace(/^utm:/, '') : vm.where;

  // Who a VM is for: its owner label (lc_sensor's Terraform sets it; "maxime" for maxime-b183,
  // a session's), the owner a UTM VM's name ends with, or else the account that created it,
  // from the audit log.
  const OWNER_FROM = { label: 'its owner label', name: 'from its name', audit: 'created it, says the audit log' };
  const ownerTip = vm => vm.owner ? `${vm.owner.full}: ${OWNER_FROM[vm.owner.from] || ''}` : vm.owner_note || '';
  const ownerCell = vm => vm.owner ? `<span class="vowner" title="${esc(ownerTip(vm))}">${esc(vm.owner.user)}</span>`
    : vm.owner_note ? `<span class="muted" title="${esc(vm.owner_note)}">?</span>` : '';

  function upFor(sec) {
    if (sec == null) return '';
    const m = Math.floor(sec / 60), d = Math.floor(m / 1440), h = Math.floor(m % 1440 / 60);
    if (d) return `${d}d ${String(h).padStart(2, '0')}h`;
    if (h) return `${h}h ${String(m % 60).padStart(2, '0')}m`;
    return `${m}m`;
  }

  // Green, yellow, orange, red, as vmtop colours its bars.
  const level = v => v < 0.4 ? 'ok' : v < 0.65 ? 'mid' : v < 0.8 ? 'high' : 'max';

  // Every graph of a kind ends on the newest point of any VM, as in vmtop: Cloud Monitoring
  // lags a minute or more behind, the Macs do not, and the sensors are sampled apart from both.
  function ends(d) {
    const e = { gce: 0, utm: 0, sensor: 0 };
    for (const vm of d.vms) {
      const k = vm.utm ? 'utm' : 'gce';
      for (const [t] of [...vm.cpu, ...vm.mem]) e[k] = Math.max(e[k], t);
      for (const [t] of vm.sensor_cpu) e.sensor = Math.max(e.sensor, t);
    }
    for (const k in e) e[k] ||= d.t;
    return e;
  }
  const endOf = (vm, e) => vm.utm ? e.utm : e.gce;

  // The last hour, a point a minute, broken where points are missing. `big` draws it larger,
  // with its time axis.
  function spark(points, end, what, { w = 54, h = 22, big = false, cores = false } = {}) {
    const start = end - 3600;
    const pts = (points || []).filter(([t]) => t > start && t <= end + 60);
    if (!pts.length) return `<span class="spark none" title="${esc(what)}: no data">–</span>`;
    const x = t => ((t - start) / 3600 * w).toFixed(1);
    const y = v => (h - 1 - Math.min(1, Math.max(0, v)) * (h - 3)).toFixed(1);
    let line = '', area = '', run = [], prev = null;
    const flush = () => {
      if (!run.length) return;
      if (run.length === 1) run.push([run[0][0] + 50, run[0][1]]);
      const path = run.map(([t, v]) => `${x(t)},${y(v)}`).join('L');
      line += `M${path}`;
      area += `M${x(run[0][0])},${h}L${path}L${x(run[run.length - 1][0])},${h}Z`;
      run = [];
    };
    for (const p of pts) {
      if (prev && p[0] - prev[0] > 150) flush();
      run.push(p);
      prev = p;
    }
    flush();
    const last = pts[pts.length - 1][1];
    const peak = pts.reduce((a, p) => (p[1] > a[1] ? p : a));
    const say = v => cores ? `${v.toFixed(2)} cores` : pct(v);
    const tip = `${what}: ${say(last)} now, peak ${say(peak[1])} at ${clock(peak[0])}, over the last hour`;
    const axis = big ? `<span class="axis"><span>${clock(start)}</span><span>${clock(end)}</span></span>` : '';
    return `<span class="spark ${level(last)}${big ? ' big' : ''}" title="${esc(tip)}"><svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><path class="a" d="${area}"/><path class="l" d="${line}"/></svg><span class="v">${pct(last)}</span>${axis}</span>`;
  }

  // The VM just opened, brought into view once: the page keeps its scroll when a VM opens
  // (keepScroll), but one closing above it can move it off screen, and a link from elsewhere
  // (a reload) starts at the top.
  let revealed = '';
  function reveal() {
    const r = mute.route;
    const sel = r.name === NAME ? r.id : '';
    if (sel === revealed) return;
    const el = sel ? document.querySelector(mute.wide() ? '.vtable tr.vm.sel' : '.vcard.sel .vsum') : null;
    if (sel && !el) return;  // not drawn yet: the first poll is still coming
    revealed = sel;
    el?.scrollIntoView({ block: 'nearest' });
  }

  // ----- Row height: drag the bottom edge of any VM row and every row follows, the graphs
  // growing with it. Kept in this browser; a double-click on the edge goes back to the default.
  const ROW = { min: 30, dflt: 36, max: 160, edge: 6 };
  const ROW_KEY = 'mute.vms.rowHeight';
  const clampRow = h => Math.round(Math.min(ROW.max, Math.max(ROW.min, h)));
  let rowH = (() => { try { return clampRow(Number(localStorage.getItem(ROW_KEY)) || ROW.dflt); } catch { return ROW.dflt; } })();
  let resizing = null;  // { y, h } while the edge is dragged
  let resizedAt = 0;
  let frame = 0;

  // The table's graphs for the row height: 22 px high in a 36 px row, wider as they get
  // taller, and with their time axis once there is room for it.
  function rowGraph() {
    const big = rowH >= 72;
    return { h: Math.max(14, rowH - (big ? 30 : 14)), w: Math.round(Math.min(200, Math.max(40, 54 + (rowH - ROW.dflt) * 1.6))), big };
  }

  function saveRow() {
    try { localStorage.setItem(ROW_KEY, String(rowH)); } catch { /* private mode */ }
  }

  // The VM row whose bottom edge the pointer is on.
  function edgeRow(e) {
    const tr = e.target.closest?.('.vtable tr.vm');
    return tr && tr.getBoundingClientRect().bottom - e.clientY <= ROW.edge ? tr : null;
  }

  document.addEventListener('pointermove', e => {
    if (colDrag) {
      const w = Math.round(Math.min(COL.max, Math.max(COL.min, colDrag.w + e.clientX - colDrag.x)));
      if (w !== colW[colDrag.col]) {
        colW[colDrag.col] = w;
        frame ||= requestAnimationFrame(() => { frame = 0; render(); });
      }
      return;
    }
    if (resizing) {
      const h = clampRow(resizing.h + e.clientY - resizing.y);
      if (h !== rowH) {
        rowH = h;
        frame ||= requestAnimationFrame(() => { frame = 0; render(); });
      }
      return;
    }
    const table = e.target.closest?.('.vtable');
    if (table) table.classList.toggle('edge', !!edgeRow(e));
  });
  document.addEventListener('pointerdown', e => {
    const grip = e.button === 0 && e.target.closest?.('.vtable .vgrip');
    if (grip) {
      e.preventDefault();
      const th = grip.closest('th'), cs = getComputedStyle(th);
      const col = grip.dataset.col;
      colDrag = { col, x: e.clientX, w: colW[col] ?? th.getBoundingClientRect().width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight), was: colW[col] };
      document.body.classList.add('vcolresizing');
      return;
    }
    if (e.button !== 0 || !edgeRow(e)) return;
    e.preventDefault();
    resizing = { y: e.clientY, h: rowH };
    document.body.classList.add('vresizing');
  });
  const endResize = () => {
    if (colDrag) {
      if (colW[colDrag.col] !== colDrag.was) { resizedAt = Date.now(); saveJson(WIDTH_KEY, colW); }
      colDrag = null;
      document.body.classList.remove('vcolresizing');
      return;
    }
    if (!resizing) return;
    if (rowH !== resizing.h) { resizedAt = Date.now(); saveRow(); }
    resizing = null;
    document.body.classList.remove('vresizing');
  };
  document.addEventListener('pointerup', endResize);
  document.addEventListener('pointercancel', endResize);
  // A click on an edge, or the one that ends a drag, is not a click on the row or the heading.
  document.addEventListener('click', e => {
    if (e.target.closest?.('.vtable') && (edgeRow(e) || e.target.closest('.vgrip') || Date.now() - resizedAt < 400)) {
      e.stopPropagation();
      e.preventDefault();
    }
  }, true);
  document.addEventListener('dblclick', e => {
    const grip = e.target.closest?.('.vtable .vgrip');
    if (grip) {
      e.preventDefault();
      delete colW[grip.dataset.col];
      saveJson(WIDTH_KEY, colW);
      render();
      return;
    }
    if (!edgeRow(e)) return;
    e.preventDefault();
    rowH = ROW.dflt;
    saveRow();
    render();
  });

  // ----- Columns: a click on a heading sorts the VMs of each group by it (numbers biggest
  // first), a second click reverses, a third goes back to vmtop's order. Dragging a heading's
  // right edge sets the column's width; a double-click on the edge lets it fit its contents
  // again. Both are kept in this browser.
  const SORT_KEY = 'mute.vms.sort', WIDTH_KEY = 'mute.vms.columns';
  const COL = { min: 28, max: 900 };
  const loadJson = (key, ok) => { try { const v = JSON.parse(localStorage.getItem(key)); return ok(v) ? v : null; } catch { return null; } };
  const saveJson = (key, v) => { try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* private mode */ } };
  // What each column sorts by; null goes last whichever way.
  const SORTS = {
    name: vm => vm.name,
    owner: vm => vm.owner?.user || null,
    platform: vm => known(vm.platform),
    arch: vm => known(vm.arch),
    version: vm => version(vm) || null,
    status: vm => vm.status,
    up: vm => upSecs(vm),
    size: vm => vm.cpus == null ? null : [vm.cpus, vm.memory_gib ?? 0],
    cpu: vm => vm.running ? last(vm.cpu) : null,
    mem: vm => vm.running ? last(vm.mem) : null,
    sensor: vm => vm.sensor_cpu.length || vm.sensor_rss != null ? [last(vm.sensor_cpu) ?? -1, vm.sensor_rss ?? -1] : null,
    cost: vm => vm.hourly == null ? null : [spentBy(vm) ?? 0, vm.hourly],
  };
  const NUMERIC = new Set(['up', 'size', 'cpu', 'mem', 'sensor', 'cost']);
  let sort = loadJson(SORT_KEY, v => v && SORTS[v.col] && (v.dir === 1 || v.dir === -1));  // { col, dir }
  let colW = loadJson(WIDTH_KEY, v => v && typeof v === 'object' && !Array.isArray(v)) || {};  // col → px
  let colDrag = null;  // { col, x, w } while a heading's edge is dragged

  function compare(a, b) {
    if (Array.isArray(a)) {
      for (let i = 0; i < a.length; i++) {
        const c = compare(a[i], b[i]);
        if (c) return c;
      }
      return 0;
    }
    if (typeof a === 'number') return a - b;
    return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' });
  }
  // vmtop's order when nothing is sorted; ties keep it too.
  function sorted(vms) {
    const by = sort && SORTS[sort.col];
    if (!by) return vms;
    return vms.map(vm => [by(vm), vm])
      .sort(([a], [b]) => a == null ? (b == null ? 0 : 1) : b == null ? -1 : sort.dir * compare(a, b))
      .map(([, vm]) => vm);
  }

  function sortBy(col) {
    const first = NUMERIC.has(col) ? -1 : 1;
    sort = sort?.col !== col ? { col, dir: first } : sort.dir === first ? { col, dir: -first } : null;
    saveJson(SORT_KEY, sort);
    render();
  }

  // Google Cloud, then each UTM Mac (a Mac that does not answer shows too).
  function groups(d) {
    const out = [];
    if (d.project) out.push({ key: 'gce', name: 'Google Cloud', sub: d.project, vms: d.vms.filter(vm => !vm.utm), note: '' });
    for (const m of d.macs) {
      out.push({ key: `utm:${m.label}`, name: 'UTM', sub: m.label, vms: d.vms.filter(vm => vm.where === `utm:${m.label}`), note: m.note, mac: m });
    }
    const known = new Set(out.map(g => g.key));
    const others = d.vms.filter(vm => vm.utm && !known.has(vm.where));
    if (others.length) out.push({ key: 'other', name: 'UTM', sub: 'other Macs', vms: others, note: '' });
    return out;
  }

  function totals(d) {
    const running = d.vms.filter(vm => vm.running);
    const priced = running.filter(vm => vm.hourly != null);
    return {
      running: running.length,
      hourly: priced.reduce((a, vm) => a + vm.hourly, 0),
      spent: priced.reduce((a, vm) => a + (spentBy(vm) || 0), 0),
      complete: priced.every(vm => vm.complete) && priced.length === running.filter(vm => !vm.utm).length,
    };
  }

  // What is wrong or still coming: the feed's own state, then vmtop's notes.
  function banners() {
    const d = V.data, out = [];
    if (V.failed) out.push(['bad', V.failed]);
    if (V.error) out.push(['bad', V.error + (V.retry ? ` (trying again in ${V.retry}s)` : '')]);
    if (!d && !V.error && !V.failed) out.push(['info', 'Starting vmtop: the first poll takes a few seconds.']);
    else if (d && V.state !== 'running' && !V.error && !V.failed) out.push(['info', `Showing the VMs as of ${clock(d.t)}: starting vmtop again.`]);
    for (const n of d?.notes || []) out.push(['bad', n]);
    for (const m of d?.macs || []) if (m.note) out.push(['warn', m.note]);
    return out.map(([cls, text]) => `<div class="vbanner ${cls}">${esc(text)}</div>`).join('');
  }

  const ICON = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="7" rx="1.5"/><rect x="3" y="14" width="18" height="7" rx="1.5"/><path d="M7 6.5h.01M7 17.5h.01M11 6.5h6M11 17.5h6"/></svg>';
  const TABLE_ICON = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 10v10"/></svg>';

  // One VM's facts and larger graphs, under its row (in its card on a phone).
  function detail(vm, e) {
    const fact = (k, v) => v ? `<div><dt>${esc(k)}</dt><dd>${v}</dd></div>` : '';
    const ssh = vm.ip ? `${vm.ssh_user ? `${vm.ssh_user}@` : ''}${vm.ip}` : '';
    const disks = vm.disks.map(dk => `${esc(dk.type)} ${dk.size_gib} GiB${dk.image ? ` <span class="muted">${esc(dk.image)}</span>` : ''}`).join('<br>');
    const big = { w: 260, h: 56, big: true };
    const graphs = vm.running ? `<div class="vgraphs">
        <div><h3>CPU</h3>${spark(vm.cpu, endOf(vm, e), 'CPU', big)}</div>
        <div><h3>Memory${vm.pressure ? ` <span class="vtag warn">${esc(vm.pressure)} pressure</span>` : ''}</h3>${vm.mem.length ? spark(vm.mem, endOf(vm, e), 'Memory', big) : '<p class="muted small">Not measured: memory needs a Linux E2 VM or the Ops Agent.</p>'}</div>
        ${vm.sensor_cpu.length || vm.sensor_rss != null ? `<div><h3>Sensor${vm.sensor_rss != null ? ` <span class="muted">${mib(vm.sensor_rss)}</span>` : ''}</h3>${spark(vm.sensor_cpu, e.sensor, 'Sensor CPU', { ...big, cores: true })}</div>` : ''}
      </div>` : '';
    const spent = spentBy(vm);
    return `<div class="vdetail">
      ${vm.notes ? `<div class="vbanner warn">${esc(vm.notes)}</div>` : ''}
      ${graphs}
      <dl class="vfacts">
        ${fact('Machine', vm.machine_type ? `${esc(vm.machine_type)}${vm.spot ? ' <span class="vtag">spot</span>' : ''}${vm.shared_cpu ? ' <span class="vtag">shared core</span>' : ''}` : '')}
        ${fact('Where', esc(vm.where))}
        ${fact('Owner', vm.owner ? `${esc(vm.owner.from === 'audit' ? vm.owner.full : vm.owner.user)} <span class="muted">${esc(vm.owner.from === 'label' ? `owner label ${vm.owner.full}` : vm.owner.from === 'name' ? `from its name${vm.owner.full !== vm.owner.user ? ` (${vm.owner.full})` : ''}` : OWNER_FROM.audit)}</span>`
          : vm.owner_note ? `<span class="muted">${esc(vm.owner_note)}</span>` : '')}
        ${fact('Size', vm.cpus != null ? `${vm.cpus} vCPU · ${gib(vm.memory_gib)}` : '')}
        ${fact('OS', `${esc(vm.os)} <span class="muted">${esc(vm.platform)} · ${esc(vm.arch)}</span>`)}
        ${fact('Started', vm.running && vm.started ? `${clock(vm.started)} <span class="muted">${upFor(upSecs(vm))} ago</span>` : esc(vm.status))}
        ${fact('Cost', vm.hourly != null ? `${usd(vm.hourly, vm.complete)}/h${spent != null ? ` · ${usd(spent, vm.complete)} since it started` : ''} <span class="muted">· ≈ ${usd(vm.hourly * 24, vm.complete)} a day</span>` : '')}
        ${fact('Address', ssh ? `<code>${esc(ssh)}</code> ${btn('copy', 'Copy ssh', { text: `ssh ${ssh}` }, 'small ghost')}` : '')}
        ${fact('Disks', disks)}
        ${fact('GPUs', vm.gpus.map(([k, n]) => `${n}× ${esc(k)}`).join(', '))}
        ${fact('Sensor test', vm.sensor_test ? 'yes <span class="muted">(purpose=sensor-test)</span>' : '')}
      </dl></div>`;
  }

  const osCell = vm => `<span class="vos" title="${esc(vm.platform)}"><i style="background:${osColor(vm)}"></i>${esc(vm.os)}</span>`;
  const platformCell = vm => known(vm.platform)
    ? `<span class="vos"><i style="background:${PLATFORM_COLORS[vm.platform] || hashColor(vm.platform)}"></i>${esc(vm.platform)}</span>` : '<span class="muted">?</span>';
  const archCell = vm => `<span class="varch" style="color:${ARCH_COLORS[vm.arch] || hashColor(vm.arch)}">${esc(vm.arch)}</span>`;
  const time = t => new Date(t * 1000).toLocaleTimeString([], { hourCycle: 'h23' });

  function view(id) {
    const d = V.data;
    const head = `<div class="pagehead"><h1>VMs</h1>
      ${d ? `<span class="muted">${esc([d.project, `every ${d.interval}s`].filter(Boolean).join(' · '))}</span>
        <span class="spacer"></span><span class="muted small" title="When vmtop last polled">${V.state === 'running' ? 'Updated' : 'As of'} ${time(d.t)}</span>` : ''}</div>`;
    if (!d) return `<div class="page vms">${head}${banners()}</div>`;
    const e = ends(d), t = totals(d);
    const macs = d.macs.map(m => `<span class="vmac" title="${esc(m.note || `Answered at ${clock(m.asked)}`)}"><span class="dot ${m.note ? 'needs' : 'done'}"></span>${esc(m.label)}</span>`).join('');
    const tiles = `<div class="vtiles">
      <div class="vtile"><span>Running</span><b>${t.running}</b><small>${d.vms.filter(v => v.running && !v.utm).length} in Google Cloud · ${d.vms.filter(v => v.running && v.utm).length} on the Macs</small></div>
      ${d.priced ? `<div class="vtile"><span>Cost now</span><b>${usd(t.hourly, t.complete)}<small> /h</small></b><small>≈ ${usd(t.hourly * 24, t.complete)} a day at this rate</small></div>
      <div class="vtile"><span>Since each started</span><b>${usd(t.spent, t.complete)}</b><small>list prices, no discounts</small></div>` : ''}
      ${d.macs.length ? `<div class="vtile"><span>UTM Macs</span><b class="vmacs">${macs}</b><small>${d.macs.every(m => !m.note) ? 'all answering' : 'not all answering'}</small></div>` : ''}
    </div>`;

    const sensors = d.vms.some(vm => vm.sensor_rss != null || vm.sensor_cpu.length);
    const g = rowGraph();
    // [key (SORTS), heading, cell, right-aligned]
    const cols = [
      // No Where column: vmtop drops it second when room is short. The group says which Mac;
      // a GCE VM's zone is in its tooltip and its details.
      ['name', 'Name', vm => `<span class="vname" title="${esc(vm.where)}">${esc(vm.name)}</span>${vm.notes ? ' <span class="vflag" title="See Notes">!</span>' : ''}${vm.spot ? ' <span class="vtag">spot</span>' : ''}`],
      ['owner', 'Owner', ownerCell],
      ['platform', 'Platform', platformCell],
      ['arch', 'Arch', vm => known(vm.arch) ? archCell(vm) : '<span class="muted">?</span>'],
      ['version', 'Version', vm => `<span title="${esc(vm.os)}">${esc(version(vm))}</span>`],
      ...(d.all ? [['status', 'Status', vm => `<span class="vstatus${vm.running ? ' on' : ''}">${esc(vm.status.toLowerCase())}</span>`]] : []),
      ['up', 'Up', vm => upFor(upSecs(vm)), 'r'],
      ['size', 'Size', vm => vm.cpus == null ? '' : `<span title="${vm.cpus} vCPU, ${gib(vm.memory_gib)}">${vm.cpus} · ${gib(vm.memory_gib)}</span>`, 'r'],
      ['cpu', 'CPU', vm => vm.running ? spark(vm.cpu, endOf(vm, e), 'CPU', g) : ''],
      ['mem', 'Memory', vm => vm.running ? spark(vm.mem, endOf(vm, e), 'Memory', g) + (vm.pressure ? ` <span class="vtag warn">${esc(vm.pressure)}</span>` : '') : ''],
      ...(sensors ? [['sensor', 'Sensor', vm => vm.sensor_cpu.length || vm.sensor_rss != null
        ? `${spark(vm.sensor_cpu, e.sensor, 'Sensor CPU', { ...g, cores: true })} <span class="vrss" title="The sensor's resident memory">${mib(vm.sensor_rss)}</span>` : '']] : []),
      // Since it started (vmtop's SINCE START), then what it costs an hour.
      ...(d.priced ? [['cost', 'Cost', vm => vm.hourly == null ? '' : `<span title="Since it started, at list price">${usd(spentBy(vm), vm.complete)}</span> <span class="vrate" title="An hour">${usd(vm.hourly, vm.complete)}/h</span>`, 'r']] : []),
    ];
    // A column given a width clips what does not fit in it.
    const cell = (key, html, r) => `<td${r ? ' class="r"' : ''}>${colW[key] ? `<div class="vclip" style="width:${colW[key]}px">${html}</div>` : html}</td>`;
    const heading = ([key, name, , r]) => {
      const on = sort?.col === key;
      const first = NUMERIC.has(key) ? -1 : 1;
      const tip = !on ? `Sort by ${name}` : sort.dir === first ? `${name}: click to reverse` : `${name}: click for vmtop's order`;
      return `<th${r ? ' class="r"' : ''}${on ? ` aria-sort="${sort.dir > 0 ? 'ascending' : 'descending'}"` : ''}${colW[key] ? ` style="width:${colW[key]}px"` : ''}>`
        + (colW[key] ? `<div class="vclip" style="width:${colW[key]}px">` : '')
        + `<button type="button" class="vsort${on ? ' on' : ''}" data-act="vm-sort" data-col="${key}" title="${esc(tip)}">${esc(name)}<i aria-hidden="true">${on ? (sort.dir > 0 ? '▲' : '▼') : ''}</i></button>`
        + (colW[key] ? '</div>' : '')
        + `<span class="vgrip" data-col="${key}" title="Drag to resize; double-click to fit"></span></th>`;
    };
    let body;
    if (mute.wide()) {
      const rows = groups(d).map(g => `
        <tr class="vgroup"><th colspan="${cols.length}"><span>${esc(g.name)}</span> <span class="sub">${esc(g.sub)}</span> <span class="muted">${g.vms.length}</span>${g.note ? ` <span class="vgnote">${esc(g.note)}</span>` : ''}</th></tr>
        ${sorted(g.vms).map(vm => `<tr class="vm${vm.id === id ? ' sel' : ''}${vm.running ? '' : ' off'}" data-act="vm-open" data-id="${esc(vm.id)}" data-key="vm-${esc(vm.id)}">
            ${cols.map(([key, , f, r]) => cell(key, f(vm), r)).join('')}</tr>
          ${vm.notes && vm.id !== id ? `<tr class="vnoterow" data-act="vm-open" data-id="${esc(vm.id)}" data-key="note-${esc(vm.id)}"><td colspan="${cols.length}"><span class="vnotes">${esc(vm.notes)}</span></td></tr>` : ''}
          ${vm.id === id ? `<tr class="vmore" data-key="more-${esc(vm.id)}"><td colspan="${cols.length}">${detail(vm, e)}</td></tr>` : ''}`).join('')
          || `<tr class="vempty"><td colspan="${cols.length}" class="muted">${g.mac && !g.mac.answered ? 'Not answering yet' : 'No running VMs'}</td></tr>`}`).join('');
      const foot = d.priced ? `<tfoot><tr>${cols.map(([key]) => cell(key, key === 'name' ? '<b class="l">Total</b>' : key === 'cost' ? `<b>${usd(t.spent, t.complete)}</b> <span class="vrate">${usd(t.hourly, t.complete)}/h</span>` : '', true)).join('')}</tr></tfoot>` : '';
      body = `<div class="vwrap"><table class="vtable" style="--vrow:${rowH}px">
        <thead><tr>${cols.map(heading).join('')}</tr></thead>
        <tbody>${rows}</tbody>${foot}</table></div>`;
    } else {
      body = groups(d).map(g => `
        <h2 class="vgh">${esc(g.name)} <span class="sub">${esc(g.sub)}</span> <span class="muted">${g.vms.length}</span></h2>
        ${g.note ? `<div class="vbanner warn small">${esc(g.note)}</div>` : ''}
        ${sorted(g.vms).map(vm => `<div class="vcard${vm.id === id ? ' sel' : ''}" data-key="vc-${esc(vm.id)}"><div class="vsum" data-act="vm-open" data-id="${esc(vm.id)}">
            <div class="r1"><span class="dot ${vm.running ? 'done' : 'park'}"></span><b>${esc(vm.name)}</b><span class="spacer"></span>${d.priced && vm.hourly != null ? `<span class="muted small">${usd(vm.hourly, vm.complete)}/h</span>` : ''}</div>
            <div class="r2">${osCell(vm)} ${archCell(vm)} <span class="muted">${esc(whereText(vm))}${vm.owner ? ` · <span title="${esc(ownerTip(vm))}">${esc(vm.owner.user)}</span>` : ''}${vm.running ? ` · up ${upFor(upSecs(vm))}` : ` · ${esc(vm.status.toLowerCase())}`}</span></div>
            ${vm.running ? `<div class="r3"><span class="lab">CPU</span>${spark(vm.cpu, endOf(vm, e), 'CPU', { w: 70 })}<span class="lab">Mem</span>${spark(vm.mem, endOf(vm, e), 'Memory', { w: 70 })}</div>` : ''}
            ${vm.notes && vm.id !== id ? `<div class="vnotes">${esc(vm.notes)}</div>` : ''}</div>
            ${vm.id === id ? detail(vm, e) : ''}</div>`).join('') || '<p class="empty small">No running VMs</p>'}`).join('');
    }
    return `<div class="page vms">${head}${banners()}${tiles}${body}
      <details class="vabout"><summary>How these are measured</summary><ul>${d.footnotes.map(f => `<li>${esc(f)}</li>`).join('')}</ul>
        <p class="muted small">From vmtop.py, which mute runs while a page shows the VMs, and stops a few minutes after.</p>
        <p class="muted small">Owner: a VM's owner label (lc_sensor's Terraform sets it, without a session's four hex digits here), the owner a UTM VM's name ends with, or else the account that created it, from the project's audit log, which Google keeps 400 days.</p>
        <p class="muted small">Click a heading to sort by it (again to reverse, a third time for vmtop's order). Drag a heading's right edge to resize its column; double-click the edge to let it fit again.</p>
        <p class="muted small">Drag the bottom edge of a row to make every row, and its graphs, taller; double-click the edge to go back.</p></details></div>`;
  }

  function status() {
    const d = V.data;
    if (!d) return `<span class="sb">vmtop ${esc(V.state || 'starting')}</span>`;
    const t = totals(d);
    return `<span class="sb">${t.running} running</span>${d.priced ? `<span class="sb">${usd(t.hourly, t.complete)}/h</span>` : ''}<span class="sb">${time(d.t)}</span>`;
  }

  mute.register(NAME, {
    title: 'VMs',
    // No side panel of its own: the table takes the whole width.
    side: { icon: ICON, title: 'VMs: the test VMs in Google Cloud and on the UTM Macs (g v)' },
    view,
    status,
    nav: 'VMs',
    key: 'v',
    actions: {
      'vm-sort': d => sortBy(d.col),
      'vm-open': d => go(mute.route.name === NAME && mute.route.id === d.id ? `#/${NAME}` : `#/${NAME}/${encodeURIComponent(d.id)}`),
    },
    keepScroll: true,
    afterRender: () => { want(); reveal(); },
  });
})();
