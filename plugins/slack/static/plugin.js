'use strict';
/* mute's Slack plugin, the page's part: what `slackntfy --monitor` shows, from the server's
   feed (plugin.py). Each snapshot says how many messages the server holds (its `seq`); the
   page fetches the ones it does not have yet, whether or not the Slack view is on screen,
   so the activity bar can count what is new. What counts as new (not seen yet, in any browser)
   is kept by mute's server (mute.pref). The one thing it changes in Slack is how far you have read,
   when a conversation is opened (readInSlack) or Mark read is pressed (markRead): it never posts. */
(() => {
  const { api, esc, go, render, age, nowS } = mute;
  const NAME = 'slack';
  const PAGE = 300;            // messages a feed shows, and how many more "Earlier messages" adds
  const GROUP = 300;           // seconds within which one author's messages share a heading
  const STATES = { starting: 'Starting', loading: 'Loading', live: 'Live', reconnecting: 'Reconnecting', error: 'Not connected' };

  let F = { epoch: '', seq: 0, state: '', detail: '', since: 0, since_hours: 0, me: {}, msgs: [], failed: '', loaded: false };
  let busy = false, failedAt = 0, limit = PAGE;
  const threads = new Map();   // thread key (cid:ts) -> { state: 'loading' | 'ok' | 'error', msgs, error, at }
  const opened = new Map();    // the message a thread was opened under (cid:ts) -> its thread key
  const marking = new Set();   // what is being marked read in Slack: a cid, or 'all'
  const told = new Map();      // epoch/cid -> the newest message (its seq) Slack was told is read, by opening it here
  let toldError = '';          // what Slack said when it refused that, so it is shown once

  // What has been seen: everything up to `floor`, and each conversation up to conv[cid]. mute's
  // server keeps it, the same in every browser (asked for on 2026-12-19: it was this browser's,
  // in its storage, and went with its data). Set as a new object each time, never changed in place.
  const getSeen = () => mute.pref('slack.seen', null);
  const setSeen = v => mute.setPref('slack.seen', v);
  const pingsOnly = () => !!mute.pref('slack.pingsOnly', false);

  // ----- the feed

  async function fetchFeed() {
    busy = true;
    try {
      const r = await api('GET', `/api/plugins/${NAME}?after=${F.seq}&epoch=${encodeURIComponent(F.epoch)}`);
      const { messages, reset, ...rest } = r;
      const msgs = reset ? messages : F.msgs.concat(messages);
      msgs.sort((a, b) => a.t - b.t);
      F = { ...F, ...rest, msgs, failed: '', loaded: true };
      if (!getSeen()) setSeen({ floor: msgs.length ? msgs[msgs.length - 1].t : nowS(), conv: {} });  // the first time: what is already there is not new
    } catch (e) {
      F = { ...F, failed: e.message };
      failedAt = Date.now();
    }
    busy = false;
    render();
  }

  function want() {
    const c = mute.config(NAME);
    const behind = !F.loaded || (c.epoch && c.epoch !== F.epoch) || (c.seq || 0) > F.seq;
    if (behind && !busy && Date.now() - failedAt > 5000) fetchFeed();
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) render(); });

  // ----- what is new

  const lastT = cid => {
    for (let i = F.msgs.length - 1; i >= 0; i--) if (!cid || F.msgs[i].cid === cid) return F.msgs[i].t;
    return 0;
  };
  const isNew = (m, by = getSeen()) => !!by && !m.me && m.t > Math.max(by.floor, by.conv[m.cid] || 0);
  // A page marks as new what was new when it opened (and what arrives while it is open),
  // though opening it is what makes them seen.
  let opening = { key: '', seen: null };
  function seenAtOpening() {
    const key = `${mute.route.name}/${mute.route.id}`;
    const seen = getSeen();
    if (opening.key !== key) opening = { key, seen: seen && { floor: seen.floor, conv: { ...seen.conv } } };
    return opening.seen;
  }

  // A conversation on screen is seen; the whole feed on screen is everything seen.
  function markSeen() {
    const r = mute.route, seen = getSeen();
    if (!seen || !F.loaded || document.hidden || r.name !== NAME) return;
    const all = r.id === 'all' || (!r.id && mute.wide());
    let next = null;
    if (all) {
      const t = lastT();
      if (t > seen.floor) next = { floor: t, conv: {} };
    } else if (r.id) {
      const t = lastT(r.id);
      if (t > Math.max(seen.floor, seen.conv[r.id] || 0)) next = { ...seen, conv: { ...seen.conv, [r.id]: t } };
    }
    if (next) {
      setSeen(next);
      setTimeout(render, 0);
    }
  }

  // A conversation open here is read in Slack too, its thread replies included, as opening it in
  // the Slack app does (asked for on 2026-12-31; not the whole feed: a glance at it would clear
  // everything, so it has Mark all read). Only while somebody is there: the window has the focus
  // and the newest message is in view. Otherwise a page left open on a second screen would mark
  // read a message nobody saw, and its push to the phone would be dropped.
  async function readInSlack() {
    const cid = mute.route.name === NAME && mute.route.id !== 'all' ? mute.route.id : '';
    if (!cid || !F.loaded || mute.config(NAME).state !== 'live') return;
    if (document.hidden || !document.hasFocus() || !lastView || !atBottom) return;
    const key = `${F.epoch}/${cid}`;
    const seq = F.msgs.reduce((n, m) => (m.cid === cid ? Math.max(n, m.seq) : n), 0);
    if (seq <= (told.get(key) || 0)) return;
    told.set(key, seq);  // a refusal is not asked again until there is something newer: Mark read does
    let error = '';
    try {
      error = (await api('POST', `/api/plugins/${NAME}/mark`, { cid, seq })).failed?.[0] || '';
    } catch (e) {
      error = e.message;
    }
    if (error && error !== toldError) mute.toast(`Not marked read in Slack: ${error}`, true);
    toldError = error;
  }
  window.addEventListener('focus', () => readInSlack());

  // Mark read: Slack's own read marker moves up to the newest message this page shows (the
  // server only moves it forward, and leaves alone a conversation whose marker Slack does not
  // give), and this browser's new marks go too.
  async function markRead(d) {
    const key = d.cid || 'all';
    if (marking.has(key)) return;
    const shown = d.cid ? F.msgs.filter(m => m.cid === d.cid) : F.msgs;
    const seq = shown.reduce((n, m) => Math.max(n, m.seq), 0);
    if (!seq) return;
    marking.add(key);
    render();
    try {
      const r = await api('POST', `/api/plugins/${NAME}/mark`, d.cid ? { cid: d.cid, seq } : { all: true, seq });
      const t = shown.reduce((n, m) => Math.max(n, m.t), 0);
      const seen = getSeen();
      if (seen && t) {
        if (!d.cid) { if (t > seen.floor) setSeen({ floor: t, conv: {} }); }
        else setSeen({ ...seen, conv: { ...seen.conv, [d.cid]: Math.max(seen.conv[d.cid] || 0, t) } });
        opening = { key: '', seen: null };  // the page on screen loses its new marks too
      }
      mute.toast(markedText(r, !d.cid), !!r.failed?.length);
    } catch (e) {
      mute.toast(`Not marked read in Slack: ${e.message}`, true);
    } finally {
      marking.delete(key);
      render();
    }
  }

  function markedText(r, all) {
    const them = k => (k === 1 ? 'it was' : 'they were');
    const parts = [];
    if (!all) {
      parts.push(r.marked || r.threads ? 'Marked read in Slack' : r.already ? 'Already read in Slack'
        : r.unknown ? 'Left as it was: Slack did not say how far it was read' : r.failed?.length ? '' : 'Nothing to mark');
    } else {
      const moved = [[r.marked, 'conversation'], [r.threads, 'thread']].filter(([n]) => n).map(([n, what]) => `${n} ${what}${n === 1 ? '' : 's'}`);
      if (moved.length) parts.push(`Marked ${moved.join(' and ')} read in Slack`);
      if (r.already) parts.push(`${r.already} already read`);
      if (r.unknown) parts.push(`${r.unknown} left as ${them(r.unknown)}: Slack did not say how far ${them(r.unknown)} read`);
    }
    if (r.failed?.length) parts.push(`Slack refused ${r.failed.length === 1 ? 'one' : r.failed.length}: ${r.failed[0]}`);
    return parts.filter(Boolean).join('; ') || 'Nothing to mark';
  }

  const markButton = (cid, label, title) => `<button type="button" class="btn small ghost" data-act="slack-mark" ${cid ? `data-cid="${esc(cid)}"` : ''}
    ${marking.has(cid || 'all') ? 'disabled' : ''} title="${esc(title)}">${marking.has(cid || 'all') ? 'Marking…' : label}</button>`;

  function convs() {
    const by = new Map();
    for (const m of F.msgs) {
      let c = by.get(m.cid);
      if (!c) by.set(m.cid, c = { cid: m.cid, where: m.where, kind: m.kind, last: m, n: 0, fresh: 0, pings: 0 });
      c.last = m;
      c.n++;
      if (isNew(m)) { c.fresh++; if (m.ping) c.pings++; }
    }
    return [...by.values()].sort((a, b) => b.last.t - a.last.t);
  }
  const newPings = () => F.msgs.filter(m => m.ping && isNew(m)).length;

  // ----- Slack's text as HTML

  const ENT = { '&amp;': '&', '&lt;': '<', '&gt;': '>' };
  const dec = s => s.replace(/&(amp|lt|gt);/g, e => ENT[e]);
  const LINK = /<((?:https?:\/\/|mailto:)[^>|\s]+)(?:\|([^>]*))?>/g;
  const label = (url, text) => text || url.replace(/^mailto:/, '');
  const EMPH = [[/(?<![\w*])\*(\S(?:[^*\n]*\S)?)\*(?![\w*])/g, 'b'], [/(?<![\w_])_(\S(?:[^_\n]*\S)?)_(?![\w_])/g, 'i'], [/(?<![\w~])~(\S(?:[^~\n]*\S)?)~(?![\w~])/g, 's']];
  const emph = html => EMPH.reduce((h, [re, tag]) => h.replace(re, `<${tag}>$1</${tag}>`), html);
  const quotes = html => html.replace(/(^|\n)&gt; ?([^\n]*)/g, '$1<span class="slquote">$2</span>');

  // Links stand aside while the rest is escaped and styled, so *<url|bold link>* is bold too.
  function inline(text) {
    const links = [];
    const held = text.replace(LINK, (_, u, l) => { links.push([u, l]); return `\u0000${links.length - 1}\u0000`; });
    return quotes(emph(esc(dec(held)))).replace(/\u0000(\d+)\u0000/g, (_, i) => {
      const [u, l] = links[i];
      return `<a href="${esc(dec(u))}" target="_blank" rel="noopener noreferrer">${esc(dec(label(u, l)))}</a>`;
    });
  }

  // ``` blocks, `code`, links, *bold* _italic_ ~strike~ and > quotes.
  function fmt(text) {
    return String(text || '').split('```').map((part, i) => i % 2
      ? `<pre class="slcode">${esc(dec(part.replace(LINK, (_, u, l) => label(u, l)).replace(/^\n+|\n+$/g, '')))}</pre>`
      : part.replace(/^\n+|\n+$/g, '').split(/(`[^`\n]+`)/).map((seg, j) => j % 2
        ? `<code>${esc(dec(seg.slice(1, -1).replace(LINK, (_, u, l) => label(u, l))))}</code>` : inline(seg)).join('')).join('');
  }
  const plain = text => dec(EMPH.reduce((t, [re]) => t.replace(re, '$1'), String(text || '').replace(/```/g, ' ').replace(LINK, (_, u, l) => label(u, l)))).replace(/\s+/g, ' ').trim();

  // ----- pieces

  const COLORS = ['#87afd7', '#d7af87', '#afd7af', '#d7afd7', '#ffaf87', '#afd7d7', '#ffd7af', '#87d7ff', '#d7d787', '#c4a5ff'];
  function color(m) {
    if (m.me) return 'var(--done)';
    let h = 0;
    for (const c of String(m.uid || m.who)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    return COLORS[h % COLORS.length];
  }
  const hhmm = t => new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  const dayKey = t => new Date(t * 1000).toDateString();
  function dayLabel(t) {
    const d = new Date(t * 1000), today = new Date();
    const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
    if (d.toDateString() === today.toDateString()) return 'Today';
    if (d.toDateString() === yesterday.toDateString()) return 'Yesterday';
    return d.toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' });
  }
  function convName(c) {
    if (c.kind === 'im') return c.where.replace(/^@/, '');
    if (c.kind === 'mpim') return c.where.replace(/^mpdm-/, '').replace(/-\d+$/, '').split('--').join(', ');
    return c.where.replace(/^#/, '');  // its icon is the #
  }
  const KIND_ICON = {
    channel: '<span class="slk" aria-hidden="true">#</span>',
    im: '<span class="slk" aria-hidden="true"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg></span>',
    mpim: '<span class="slk" aria-hidden="true"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18 13.5a6.5 6.5 0 0 1 3.5 6.5"/></svg></span>',
  };
  const convUrl = cid => F.me.domain ? `https://${F.me.domain}.slack.com/archives/${cid}` : '';
  const pingTitle = { dm: 'A direct message', mention: 'You are mentioned', broadcast: '@here or @channel', keyword: 'A keyword you watch', watch: 'A channel you watch' };

  function stateChip() {
    const s = F.failed ? 'error' : F.state || mute.config(NAME).state || 'starting';
    const cls = { live: 'done', loading: 'work', starting: 'work', reconnecting: 'needs', error: 'bad' }[s] || 'park';
    return `<span class="chip ${cls}" title="${esc(F.failed || F.detail || `Since ${hhmm(F.since || nowS())}`)}">${esc(STATES[s] || s)}</span>`;
  }

  function banner(small = false) {
    const cls = small ? ' small' : '';
    if (F.failed) return `<div class="slbanner bad${cls}">Could not get the messages from mute: ${esc(F.failed)}</div>`;
    if (F.state === 'error') return `<div class="slbanner bad${cls}">${esc(F.detail || 'slackntfy is not connected')}</div>`;
    if (F.state === 'reconnecting') return `<div class="slbanner warn${cls}">Reconnecting to Slack: ${esc(F.detail)}</div>`;
    if (!F.loaded || F.state === 'starting') return `<div class="slbanner${cls}">Connecting to Slack…</div>`;
    if (F.state === 'loading') return `<div class="slbanner${cls}">Reading the last ${esc(String(F.since_hours))} h from Slack…</div>`;
    return '';
  }

  function convRow(c, sel) {
    const gist = `${c.last.me ? 'You' : c.last.who}: ${plain(c.last.text) || (c.last.files.length ? c.last.files.join(', ') : '')}`;
    const badge = c.fresh ? `<b class="badge${c.pings ? '' : ' quiet'}" title="${c.fresh} new${c.pings ? `, ${c.pings} for you` : ''}">${c.fresh}</b>` : '';
    return `<div class="slitem" data-key="c-${esc(c.cid)}"><a class="slrow${sel ? ' sel' : ''}${c.fresh ? ' fresh' : ''}" href="#/${NAME}/${encodeURIComponent(c.cid)}" title="${esc(`${convName(c)} · ${c.n} message${c.n === 1 ? '' : 's'}`)}">
      ${KIND_ICON[c.kind] || KIND_ICON.channel}
      <span class="slrt"><span class="l1"><span class="nm">${esc(convName(c))}</span><span class="age">${esc(age(c.last.t))}</span></span>
        <span class="l2"><span class="gist">${esc(gist)}</span>${badge}</span></span></a>${rowMark(c.cid, `Mark ${convName(c)} read in Slack`)}</div>`;
  }

  // On hover, over the row's age and badge (a computer only: a phone has the button on the page).
  const rowMark = (cid, title) => `<button type="button" class="slmark" data-act="slack-mark" ${cid ? `data-cid="${esc(cid)}"` : ''}
    ${marking.has(cid || 'all') ? 'disabled' : ''} title="${esc(title)}" aria-label="${esc(title)}">${CHECK_ICON}</button>`;

  function convList(selId) {
    const cs = convs();
    const total = cs.reduce((n, c) => n + c.fresh, 0);
    return `<div class="slitem" data-key="c-all"><a class="slrow all${selId === 'all' ? ' sel' : ''}" href="#/${NAME}${mute.wide() ? '' : '/all'}">
        <span class="slk" aria-hidden="true">${FEED_ICON}</span>
        <span class="slrt"><span class="l1"><span class="nm">All conversations</span></span>
          <span class="l2"><span class="gist">${F.msgs.length} messages, the newest last</span>${total ? `<b class="badge${newPings() ? '' : ' quiet'}">${total}</b>` : ''}</span></span></a>${F.msgs.length ? rowMark('', 'Mark every conversation read in Slack') : ''}</div>
      ${cs.map(c => convRow(c, c.cid === selId)).join('') || (F.loaded ? `<p class="empty small">No messages in the last ${esc(String(F.since_hours))} h</p>` : '')}`;
  }

  // cont: under the same heading as the message before it; sameThread: in the thread that one was in
  function message(m, cont, inThread = false, sameThread = false) {
    const key = `${m.cid}:${m.ts}`;
    const showHead = !cont || m.ping;
    const tkey = inThread ? '' : opened.get(key);  // a thread's own parent does not open it again
    const ctx = m.thread && !inThread && !sameThread
      ? `<button type="button" class="slctx" data-act="slack-thread" data-at="${esc(key)}" data-cid="${esc(m.cid)}" data-ts="${esc(m.thread)}" title="Read the whole thread">↳ ${esc(plain(m.parent) || 'a thread')}</button>` : '';
    const replies = m.replies && !inThread
      ? `<button type="button" class="slreplies" data-act="slack-thread" data-at="${esc(key)}" data-cid="${esc(m.cid)}" data-ts="${esc(m.ts)}">${m.replies} ${m.replies === 1 ? 'reply' : 'replies'}${tkey ? ' ▾' : ''}</button>` : '';
    const files = m.files.length ? `<div class="slfiles">${m.files.map(f => `<span class="slfile" title="A file: open the message in Slack to see it">${FILE_ICON}${esc(f)}</span>`).join('')}</div>` : '';
    return `<div class="slmsg${showHead ? '' : ' cont'}${m.thread && !inThread ? ' reply' : ''}${sameThread ? ' inthread' : ''}${m.ping ? ' ping' : ''}${isNew(m, seenAtOpening()) ? ' new' : ''}" data-key="m-${esc(m.cid)}-${esc(m.ts)}${inThread ? '-t' : ''}">
      <span class="slt" title="${esc(new Date(m.t * 1000).toLocaleString([], { hourCycle: 'h23' }))}">${hhmm(m.t)}</span>
      <div class="slb">
        ${showHead ? `<div class="slh"><b class="who" style="color:${color(m)}">${esc(m.who)}</b>${m.bot ? '<span class="sltag">bot</span>' : ''}${m.ping ? `<span class="sltag ping" title="${esc(pingTitle[m.ping] || 'slackntfy would push this')}">${esc(m.ping)}</span>` : ''}</div>` : ''}
        ${ctx}
        <div class="sltext">${fmt(m.text) || (m.files.length ? '' : '<span class="muted">(no text)</span>')}</div>
        ${files}${replies}
        ${tkey ? threadBlock(m, tkey) : ''}
      </div>
      ${m.url ? `<span class="slacts">
        <button type="button" class="slcopy" data-act="copy" data-text="${esc(m.url)}" data-done="Link copied" title="Copy the link to this message" aria-label="Copy the link to this message">${COPY_ICON}</button>
        <a class="slopen" href="${esc(m.url)}" target="_blank" rel="noopener noreferrer" title="Open in Slack" aria-label="Open in Slack">${OUT_ICON}</a></span>` : ''}
    </div>`;
  }

  function threadBlock(m, tkey) {
    const th = threads.get(tkey) || { state: 'loading' };
    const [cid, ts] = tkey.split(':');
    const url = F.me.domain ? `https://${F.me.domain}.slack.com/archives/${cid}/p${ts.replace('.', '')}` : '';
    const body = th.state === 'loading' ? '<p class="muted small">Reading the thread from Slack…</p>'
      : th.state === 'error' ? `<p class="slbad small">${esc(th.error)}</p>`
      : th.msgs.map((t, i) => message(t, i > 0 && th.msgs[i - 1].uid === t.uid && t.t - th.msgs[i - 1].t < GROUP, true)).join('');
    return `<div class="slthread" data-key="th-${esc(tkey)}">
      <div class="slthead"><span>Thread${th.msgs ? ` · ${th.msgs.length} message${th.msgs.length === 1 ? '' : 's'}` : ''}</span><span class="spacer"></span>
        ${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">Open in Slack</a>` : ''}
        <button type="button" class="ib" data-act="slack-thread" data-at="${esc(`${m.cid}:${m.ts}`)}" data-cid="${esc(cid)}" data-ts="${esc(ts)}" title="Close the thread" aria-label="Close the thread">×</button></div>
      ${body}</div>`;
  }

  function feed(list, withConv) {
    let out = '', day = '', cid = '', prev = null;
    for (const m of list) {
      if (dayKey(m.t) !== day) {
        day = dayKey(m.t);
        out += `<div class="slday" data-key="d-${esc(day)}"><span>${esc(dayLabel(m.t))}</span></div>`;
        cid = '';
        prev = null;
      }
      if (withConv && m.cid !== cid) {
        out += `<a class="slconv" href="#/${NAME}/${encodeURIComponent(m.cid)}" data-key="h-${esc(m.cid)}-${esc(m.ts)}">${KIND_ICON[m.kind] || ''}${esc(convName(m))}</a>`;
        prev = null;
      }
      cid = m.cid;
      const cont = prev && prev.uid === m.uid && prev.cid === m.cid && prev.thread === m.thread && m.t - prev.t < GROUP;
      const sameThread = !!(prev && m.thread && prev.cid === m.cid && (prev.thread === m.thread || prev.ts === m.thread));
      out += message(m, cont, false, sameThread);
      prev = m;
    }
    return out;
  }

  // ----- the side panel, the page, the status bar

  const ICON = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M8 9h8M8 13h5"/></svg>';
  const FEED_ICON = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h10"/></svg>';
  const FILE_ICON = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m21.4 11-8.5 8.5a5.5 5.5 0 0 1-7.8-7.8l8.5-8.5a3.7 3.7 0 0 1 5.2 5.2l-8.5 8.5a1.8 1.8 0 0 1-2.6-2.6l7.8-7.8"/></svg>';
  const COPY_ICON = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/></svg>';
  const CHECK_ICON = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 7 17l-5-5"/><path d="m22 10-7.5 7.5L13 16"/></svg>';
  const OUT_ICON = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>';

  function side() {
    const r = mute.route;
    const sel = r.name === NAME ? (r.id || 'all') : '';
    return `<nav class="rail slack-side" aria-label="Slack">
      <div class="sidehead"><span>Slack</span><span class="spacer"></span>${stateChip()}</div>
      ${banner(true)}${convList(sel)}
      ${F.me.user ? `<div class="hint">${esc(F.me.user)} on ${esc(F.me.team)} · from slackntfy. It never posts; opening a conversation, or Mark read, moves how far you have read in Slack.</div>` : ''}</nav>`;
  }

  function view(id) {
    const wide = mute.wide();
    const cid = id && id !== 'all' ? id : '';
    if (!wide && !id) {  // a phone's Slack tab: the conversations
      return `<div class="page slack">
        <div class="pagehead"><h1>Slack</h1><span class="spacer"></span>${stateChip()}</div>
        ${banner()}<div class="slack-side">${convList('')}</div></div>`;
    }
    const c = cid ? convs().find(x => x.cid === cid) : null;
    let list = cid ? F.msgs.filter(m => m.cid === cid) : F.msgs;
    if (!cid && pingsOnly()) list = list.filter(m => m.ping);
    const more = list.length > limit;
    list = list.slice(-limit);
    const title = c ? convName(c) : cid || 'Slack';
    const head = `<div class="pagehead">
      ${wide ? '' : `<a class="slback" href="#/${NAME}">‹ Slack</a>`}
      <h1>${c ? KIND_ICON[c.kind] || '' : ''}${esc(title)}</h1>
      <span class="muted small">${c ? `${c.n} message${c.n === 1 ? '' : 's'} in the last ${esc(String(F.since_hours))} h` : esc(F.me.team ? `${F.me.team} · every conversation, the newest last` : '')}</span>
      <span class="spacer"></span>
      ${cid ? '' : `<button type="button" class="btn small ghost${pingsOnly() ? ' on' : ''}" data-act="slack-pings" aria-pressed="${pingsOnly()}" title="Only what slackntfy would push: DMs, mentions, watched keywords">For me only</button>`}
      ${list.length ? markButton(cid, cid ? 'Mark read' : 'Mark all read', cid ? 'Mark this conversation read in Slack, up to its newest message here'
        : 'Mark every conversation read in Slack, up to its newest message here') : ''}
      ${cid && convUrl(cid) ? `<a class="btn small ghost" href="${esc(convUrl(cid))}" target="_blank" rel="noopener noreferrer">Open in Slack</a>` : ''}
      ${stateChip()}</div>`;
    const body = list.length ? feed(list, !cid)
      : F.loaded ? `<p class="empty">${cid ? 'Nothing here in the last hours the feed holds.' : pingsOnly() ? 'Nothing for you in what the feed holds.' : `No messages in the last ${esc(String(F.since_hours))} h.`}</p>` : '';
    return `<div class="page slack feed">${head}${banner()}
      ${more ? `<button type="button" class="btn small ghost slmore" data-act="slack-more">Earlier messages</button>` : ''}
      <div class="slfeed">${body}</div></div>`;
  }

  function status(id) {
    const n = newPings();
    return `<span class="sb">Slack: ${esc((STATES[F.state] || F.state || 'starting').toLowerCase())}</span>${n ? `<span class="sb">${n} new for you</span>` : ''}${id && id !== 'all' ? '' : `<span class="sb">${F.msgs.length} messages</span>`}`;
  }

  // ----- keeping the newest in view

  let atBottom = true, lastView = '', lastCount = 0;
  document.addEventListener('scroll', e => {
    const el = e.target;
    if (!el?.classList?.contains('slack') || !el.classList.contains('feed')) return;
    atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    if (atBottom) readInSlack();
  }, true);
  // After the route change's own scroll to the top (app.js), so this comes last.
  function stick() {
    const el = document.querySelector('#view .page.slack.feed');
    if (!el) { lastView = ''; return; }
    const v = `${mute.route.id || 'all'}|${pingsOnly()}`, n = F.msgs.length;
    if (v !== lastView) { el.scrollTop = el.scrollHeight; atBottom = true; } else if (n !== lastCount && atBottom) el.scrollTop = el.scrollHeight;
    lastView = v;
    lastCount = n;
  }

  // ----- threads

  async function toggleThread(d) {
    const at = d.at, tkey = `${d.cid}:${d.ts}`;
    if (opened.get(at) === tkey) { opened.delete(at); render(); return; }
    opened.set(at, tkey);
    const th = threads.get(tkey);
    if (!th || th.state === 'error' || nowS() - th.at > 60) {
      threads.set(tkey, { state: 'loading', msgs: th?.msgs, at: nowS() });
      render();
      try {
        const r = await api('GET', `/api/plugins/${NAME}/thread?cid=${encodeURIComponent(d.cid)}&ts=${encodeURIComponent(d.ts)}`);
        threads.set(tkey, { state: 'ok', msgs: r.messages, at: nowS() });
      } catch (e) {
        threads.set(tkey, { state: 'error', error: e.message, at: nowS() });
      }
    }
    render();
  }

  mute.register(NAME, {
    title: 'Slack',
    side: { icon: ICON, title: 'Slack: the messages slackntfy sees (g m)', view: side },
    view,
    status,
    nav: 'Slack',
    key: 'm',
    keepScroll: true,
    badge: () => { const n = newPings(); return n > 99 ? '99+' : n; },
    actions: {
      'slack-thread': d => toggleThread(d),
      'slack-mark': d => markRead(d),
      'slack-pings': () => { mute.setPref('slack.pingsOnly', !pingsOnly()); render(); },
      'slack-more': () => {
        const el = document.querySelector('#view .page.slack.feed');
        const fromBottom = el ? el.scrollHeight - el.scrollTop : 0;
        limit += PAGE;
        render();
        if (el) el.scrollTop = el.scrollHeight - fromBottom;
      },
    },
    afterRender: () => { want(); markSeen(); setTimeout(() => { stick(); readInSlack(); }, 0); },
  });
})();
