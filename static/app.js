'use strict';
/* mute: the page. Everything shown comes from one snapshot the server pushes over
   /ws/events whenever something changes; the page re-renders from it and patches
   the DOM in place, so focus and typed text survive updates. */

// ---------------------------------------------------------------- basics

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const safeUrl = u => /^https?:\/\//i.test(String(u || '')) ? String(u) : '';
const view = $('#view');
const wide = matchMedia('(min-width: 761px)');

let S = { sessions: [], projects: [], notes: [], unread: 0, agents: [], host: '', now: 0 };
let skew = 0;
let loaded = false;
let route = parseRoute();
const logs = new Map();  // project id -> { at, entries, busy }

// Nothing goes in the browser's storage (localStorage, sessionStorage, IndexedDB, cookies): what
// the page remembers is the server's, the same in every browser (asked for on 2026-12-19, after
// clearing the browser's data lost the Explorer's folds). The side panel's view, width and hidden
// state, and plugins' own, are the snapshot's `prefs` (PATCH /api/prefs {key: value, null to
// forget}); folds, Full screen and the rest have routes of their own. `setPref` holds what it sets
// in `prefWant` until a snapshot agrees (15 s at most), so one sent before can't undo it.
const prefWant = new Map();  // key -> { value, until }
function pref(k, dflt) {
  const v = prefWant.has(k) ? prefWant.get(k).value : S.prefs?.[k];
  return v ?? dflt;
}
function setPref(k, value) {
  prefWant.set(k, { value, until: Date.now() + 15000 });
  return act(api('PATCH', '/api/prefs', { [k]: value ?? null }));
}
function adoptPrefs() {
  const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  for (const [k, w] of prefWant) if (Date.now() > w.until || same(S.prefs?.[k], w.value)) prefWant.delete(k);
  side = pref('side', 'explorer');
  sideHidden = !!pref('sideHidden', false);
  if (!document.body.classList.contains('resizing')) sideWidth = Number(pref('sideWidth', SIDE_W)) || SIDE_W;
}

// A session put in full screen by its button (#/t/<id>) opens full screen from every link, until
// its Exit full screen (asked for on 2026-12-16); other sessions keep opening in their project.
// The server keeps it, as the session's `full` (asked for the same day: kept in the browser, it
// was gone with the browser's data, and another browser did not know it). The buttons say so in
// the click itself, before the hash changes: render() sends #/project/<p>/<id> on to #/t/<id>
// while it is full. What was asked is held in `fullWant` until a snapshot agrees, so one sent
// before the server had it can't take the page back.
const fullWant = new Map();  // session id -> { on, until }
function isFull(sid) {
  const w = fullWant.get(sid);
  return w ? w.on : !!sess(sid)?.full;
}
function setFull(sid, on) {
  if (!sid || isFull(sid) === on) return;
  fullWant.set(sid, { on, until: Date.now() + 15000 });
  act(api('PATCH', `/api/sessions/${sid}`, { full: on }));
}
// On each snapshot: what was asked and is now so (or long ago) is the server's again.
function adoptFull() {
  for (const [sid, w] of fullWant) if (Date.now() > w.until || !!sess(sid)?.full === w.on) fullWant.delete(sid);
}
document.addEventListener('click', e => {
  const a = e.target.closest?.('a[data-full]');
  if (a) setFull(a.dataset.sid, a.dataset.full === '1');
}, true);
// The Explorer and Files (asked for on 2026-12-22) are the built-in ones (the user used neither of
// the others, 2026-12-15).
// #/sessions goes to the projects, which list every session: the phone's Sessions page (sessions
// by state) went too, on 2026-12-16. The Inbox is a page of its own, its list beside the item.
const SIDES = ['explorer', 'files'];
// The side panel (wide screens): which view it shows, whether it is hidden, its width; set from
// the snapshot's `prefs` by `adoptPrefs`. A plugin's side view is kept too: its script registers
// it once the page has started.
let side = 'explorer';
let sideHidden = false;
const SIDE_W = 300;
let sideWidth = SIDE_W;
// The projects folded away in the Explorer, and each computer's group (once there are others),
// folded by its heading (asked for on 2026-12-16); '' is this computer. The server keeps them
// (asked for on 2026-12-19: kept in the browser, they went with its site data): the snapshot's
// `folds`, changed through PATCH /api/folds by `setFolds`, which names only what it changes.
// `foldWant` holds what was clicked until a snapshot agrees (15 s at most), so one sent before
// the click can't undo it.
const folded = new Set();
const foldedHosts = new Set();
const foldWant = new Map();  // 'p:<project id>' or 'h:<computer>' -> { fold, until }
function setFolds(projects = {}, hosts = {}) {  // id -> true (fold) or false (unfold)
  const until = Date.now() + 15000;
  for (const [id, fold] of Object.entries(projects)) {
    if (fold) folded.add(id); else folded.delete(id);
    foldWant.set(`p:${id}`, { fold, until });
  }
  for (const [name, fold] of Object.entries(hosts)) {
    if (fold) foldedHosts.add(name); else foldedHosts.delete(name);
    foldWant.set(`h:${name}`, { fold, until });
  }
  act(api('PATCH', '/api/folds', { projects, hosts }));
}
function adoptFolds() {
  const f = S.folds || {};
  folded.clear();
  (f.projects || []).forEach(id => folded.add(id));
  foldedHosts.clear();
  (f.hosts || []).forEach(name => foldedHosts.add(name));
  for (const [k, w] of foldWant) {
    const set = k[0] === 'p' ? folded : foldedHosts, id = k.slice(2);
    if (set.has(id) === w.fold || Date.now() > w.until) foldWant.delete(k);
    else if (w.fold) set.add(id); else set.delete(id);
  }
}
const toMap = (ids, v) => Object.fromEntries([...ids].map(id => [id, v]));

const BUCKET_CLS = { needs: 'needs', working: 'work', waiting: 'wait', done: 'done', snoozed: 'wait', parked: 'park', shell: 'park' };
const STAGES = [['plan', 'Plan'], ['build', 'Build'], ['pr', 'PR open'], ['ci', 'CI'], ['review', 'Review'], ['merged', 'Merged']];
const HOLDERS = {
  you: ['Waiting on you', 'needs'], agent: ['Agent working', 'work'], external: ['Waiting on others', 'wait'],
  idle: ['Idle', 'park'], done: ['Done', 'done'],
};
const HOLDER_ORDER = ['you', 'agent', 'external', 'idle', 'done'];

// A pull request's status in GitHub's words, and its chip's colour.
function prStatus(gh) {
  if (gh.state === 'MERGED') return ['Merged', 'merged'];
  if (gh.state === 'CLOSED') return ['Closed', 'bad'];
  if (gh.draft) return ['Draft', 'park'];
  if (gh.review === 'APPROVED') return ['Approved', 'done'];
  if (gh.review === 'CHANGES_REQUESTED') return ['Changes requested', 'needs'];
  return ['Ready for review', 'work'];
}

// "PR #12 · Draft": a link to it, or a plain chip inside something that is already a link.
function prChip(gh, link = true, number = true) {
  if (!gh?.number) return '';
  const [label, cls] = prStatus(gh);
  const text = `${number ? `PR #${gh.number} · ` : ''}${label}`;
  const tip = `PR #${gh.number}: ${gh.title || ''} (${label.toLowerCase()})`;
  return link && safeUrl(gh.url)
    ? `<a class="chip pr ${cls}" href="${esc(safeUrl(gh.url))}" target="_blank" rel="noopener" title="${esc(tip)}">${esc(text)}</a>`
    : `<span class="chip pr ${cls}" title="${esc(tip)}">${esc(text)}</span>`;
}
const KIND = {
  permission: 'Permission', question: 'Question', plan: 'Plan to approve', error: 'Error',
  elicitation: 'Input needed', attention: 'Bell',
};

const sess = id => S.sessions.find(s => s.id === id);
const proj = id => S.projects.find(p => p.id === id);
// Other computers (Add a computer): their sessions and projects come with `host` (their name),
// and ids ending in @<name>. Here: '' is this computer.
const hostOf = x => (x && typeof x === 'object' ? x.host : String(x || '').split('@')[1]) || '';
// What this computer is called: the name given on the page (double-click it in the top bar), else
// its hostname. S.host stays the hostname.
const myName = () => S.name || S.host || '';
const remoteHost = name => (S.hosts || []).find(h => h.name === name);
const hostQuery = host => (host ? `?host=${encodeURIComponent(host)}` : '');
const hostFolder = host => (host ? remoteHost(host)?.default_folder || '~' : S.default_folder || '');
const hostAgents = host => (host ? remoteHost(host)?.agents || [] : S.agents || []);
const nowS = () => Date.now() / 1000 + skew;
const firstLine = t => (String(t || '').split('\n').find(l => l.trim()) || '').replace(/^[#>*\-\s]+/, '');
// A computer's home folder: this one's from the snapshot, another's from its view. Unknown
// (a mute from before it was sent, a computer not reached yet), any /Users/<name> or
// /home/<name> stands for it.
const homeOf = host => String((host ? remoteHost(host)?.home : S.home) || '').replace(/\/+$/, '');
// A folder with its home as ~: what a Folder box shows and saves.
function shortPath(path, host = '') {
  const p = String(path || ''), home = homeOf(host);
  if (!home) return p.replace(/^\/(home|Users)\/[^/]+/, '~');
  return p === home || p.startsWith(`${home}/`) ? `~${p.slice(home.length)}` : p;
}
// A folder as the page shows it (asked for on 2026-12-16): one in the home folder without its
// "~/" (ledger, src/mute), the home folder itself as ~, any other its full path.
const showPath = (path, host = '') => { const s = shortPath(path, host); return s.startsWith('~/') ? s.slice(2) : s; };
const short = (text, n) => { const t = String(text || '').replace(/\s+/g, ' ').trim(); return t.length <= n ? t : `${t.slice(0, n - 1)}…`; };

function age(t) { return dur(nowS() - t); }

function dur(d) {
  d = Math.max(0, d);
  if (d < 60) return `${Math.floor(d)}s`;
  if (d < 3600) return `${Math.floor(d / 60)}m`;
  if (d < 86400) {
    const h = Math.floor(d / 3600), m = Math.floor(d % 3600 / 60);
    return m ? `${h}h ${m}m` : `${h}h`;
  }
  return `${Math.floor(d / 86400)}d`;
}

// 24-hour local time; the date too when it isn't today.
function clock(t) {
  const d = new Date(t * 1000);
  const hm = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  return d.toDateString() === new Date().toDateString() ? hm
    : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${hm}`;
}

// Just enough markdown for agents' messages: code blocks, `code`, **bold**, headings,
// bullets. The text stays pre-wrapped, so list items only need their marker swapped.
function md(text) {
  return String(text ?? '').split(/```[^\n]*\n?/).map((part, i) => i % 2
    ? `<pre class="code">${esc(part.replace(/\n$/, ''))}</pre>`
    : esc(part).replace(/^(\s*)[-*] (?=\S)/gm, '$1• ')
      .replace(/`([^`\n]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
      .replace(/^#{1,4} (.+)$/gm, '<strong>$1</strong>')).join('');
}

function attrs(data) {
  return Object.entries(data).map(([k, v]) => `data-${k}="${esc(v)}"`).join(' ');
}

function btn(act, label, data = {}, cls = '', key = '') {
  return `<button type="button" class="btn ${cls}" data-act="${act}" ${attrs(data)}>${esc(label)}${key ? `<kbd>${esc(key)}</kbd>` : ''}</button>`;
}

function toast(msg, err = false) {
  const el = $('#toast');
  el.textContent = msg;
  el.className = `on${err ? ' err' : ''}`;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.className = ''; }, Math.min(12000, Math.max(err ? 5000 : 2200, msg.length * 50)));  // a long one stays to be read
}

// Behind a sign-in proxy (public_url), a page left open outlives its sign-in: the live
// socket stays up, so the page looks fine, but every request is sent to the sign-in page.
// Say that, instead of "Failed to fetch" or nothing.
const SIGNED_OUT = 'The sign-in in front of mute has expired: reload the page, then try again';

async function api(method, path, body, keepalive = false) {
  let r;
  try {
    r = await fetch(path, {
      method,
      keepalive,  // it goes through even when the page is left (64 KB of them at most)
      redirect: 'manual',  // mute never redirects its API: a redirect is the proxy's sign-in
      headers: body === undefined ? {} : { 'Content-Type': body instanceof Blob ? 'application/octet-stream' : 'application/json' },
      body: body === undefined || body instanceof Blob ? body : JSON.stringify(body),
    });
  } catch {
    throw new Error('Could not reach mute: check the connection, or reload the page');
  }
  if (r.type === 'opaqueredirect' || (r.status >= 300 && r.status < 400)) throw new Error(SIGNED_OUT);
  const text = await r.text();
  const type = r.headers.get('content-type') || '';
  if (!r.ok) {
    if ((r.status === 401 || r.status === 403) && type.includes('html')) throw new Error(SIGNED_OUT);  // the proxy's page, not mute's
    throw Object.assign(new Error(text.replace(/^\d+: /, '') || r.statusText), { status: r.status });
  }
  return type.includes('json') ? JSON.parse(text) : text;
}

// A project's or a session's folder that isn't there: the form offers to make it, which asks again
// with `mkdir` (another computer, or a container, starts with none). Any other error as act() has it.
async function actMaking(form, path, body, ok) {
  form.querySelector('[data-nofolder]')?.remove();
  try {
    const r = await api('POST', path, { ...body, ...(form.dataset.mkdir ? { mkdir: true } : {}) });
    if (ok) toast(ok);
    return r;
  } catch (e) {
    const missing = /^No such folder: (.+)/.exec(e.message)?.[1];
    if (!missing || body.resume) toast(e.message, true);
    else {
      form.querySelector('.buttons').insertAdjacentHTML('beforebegin', `<p class="lerr" data-nofolder>There is no ${esc(missing)}${body.host ? ` on ${esc(body.host)}` : ''} yet. <button type="button" class="btn small">Make the folder</button></p>`);
      const line = form.querySelector('[data-nofolder]');
      line.querySelector('button').addEventListener('click', () => { form.dataset.mkdir = '1'; form.requestSubmit(); });
      form.addEventListener('input', () => { line.remove(); delete form.dataset.mkdir; }, { once: true });
      line.scrollIntoView({ block: 'nearest' });
    }
    return null;
  } finally {
    delete form.dataset.mkdir;
  }
}

async function act(promise, ok) {
  try {
    const r = await promise;
    if (ok) toast(typeof ok === 'function' ? ok(r) : ok);
    return r;
  } catch (e) {
    toast(e.message, true);
    return null;
  }
}

// ---------------------------------------------------------------- DOM patching

// Make `from` look like `to`, reusing nodes so inputs keep focus and text. Children
// of an element marked data-keep are left alone (the terminal lives there); an
// element whose data-key changes is replaced rather than reused.
function morph(from, to) {
  if (from.nodeType !== to.nodeType || from.nodeName !== to.nodeName ||
      (from.nodeType === 1 && from.getAttribute('data-key') !== to.getAttribute('data-key'))) {
    from.replaceWith(to);
    return;
  }
  if (from.nodeType !== 1) {
    if (from.nodeValue !== to.nodeValue) from.nodeValue = to.nodeValue;
    return;
  }
  for (const a of [...from.attributes]) {
    // A <details> the user opened stays open across re-renders.
    if (a.name === 'open' && from.nodeName === 'DETAILS') continue;
    if (!to.hasAttribute(a.name)) from.removeAttribute(a.name);
  }
  for (const a of to.attributes) if (from.getAttribute(a.name) !== a.value) from.setAttribute(a.name, a.value);
  if (from.hasAttribute('data-keep')) return;
  morphChildren(from, to);
}

function morphChildren(from, to) {
  const a = [...from.childNodes], b = [...to.childNodes];
  b.forEach((node, i) => (i < a.length ? morph(a[i], node) : from.appendChild(node)));
  for (let i = b.length; i < a.length; i++) a[i].remove();
}

function patch(el, html) {
  const tpl = document.createElement('template');
  tpl.innerHTML = html;
  const next = document.createElement(el.tagName);
  next.append(tpl.content);
  morphChildren(el, next);
}

// ---------------------------------------------------------------- routing

// #/<name>/<id>, #/project/<project>/<session> for a session open inside its project, and
// #/file/<project or session>/<path>/<line> for a file.
function parseRoute() {
  const [name = 'inbox', id = '', sub = '', line = ''] = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  return { name, id, sub, line };
}

// Where a session opens: on a wide screen, a session of a project opens inside the project's
// page, beside what the project shows; otherwise (and on a phone) in a terminal of its own.
function openHref(s) {
  return wide.matches && proj(s.project) && !isFull(s.id) ? `#/project/${s.project}/${s.id}` : `#/t/${s.id}`;
}

function go(hash) {
  if (location.hash !== hash) location.hash = hash;
  else render();
}

// The last page of mute's own that was on screen (a project, a terminal, the Inbox): where the
// Explorer's button goes back to from a plugin's page.
const WORK_PAGES = ['projects', 'project', 'sessions', 't', 'inbox', 'files', 'file'];
let workHash = '';
function noteWork() {
  if (WORK_PAGES.includes(route.name) && location.hash.replace(/^#\/?/, '')) workHash = location.hash;
}

// Going to the project overview (or a plugin's page) shows the matching side view; a project
// page or a terminal leaves the side panel as it was.
function routeSide() {
  const to = { projects: 'explorer' }[route.name]
    || (plug(route.name)?.side?.view ? route.name : '');
  if (to && to !== side && wide.matches) { side = to; setPref('side', side); }  // a phone has no side panel: it leaves the server's alone
}

function setSideHidden(hidden) {
  sideHidden = hidden;
  sidePeek = false;
  setPref('sideHidden', hidden);
  render();
}

// A plugin page whose button has no side panel of its own (`side` without `view`) has the whole
// width: the side panel steps aside while it is on screen, until one is asked for (sidePeek).
let sidePeek = false;
const fullPage = () => wide.matches && !!plug(route.name)?.side && !plug(route.name).side.view;
const panelHidden = () => sideHidden || (fullPage() && !sidePeek);

function toggleSide() {
  if (fullPage() && !sideHidden) { sidePeek = !sidePeek; render(); } else setSideHidden(!sideHidden);
}

addEventListener('hashchange', e => {
  const was = route;
  route = parseRoute();
  if (route.name === 'file' && was.name !== 'file') fileFrom = new URL(e.oldURL).hash;
  if (was.name !== route.name) sidePeek = false;
  noteWork();
  markSeen(hrefSid(location.hash));  // opened from a link, a key or the jump list
  routeSide();
  closeNotes();
  render();
  // A new page starts at its top; a plugin page whose items open in place (keepScroll) stays
  // where it was when only the item changes.
  if (was.name !== route.name || !plug(route.name)?.keepScroll) view.querySelector('.detail, .page')?.scrollTo?.(0, 0);
});

// ---------------------------------------------------------------- derived lists

// A turn finished that nobody has looked at yet: opening the session, a click in its terminal,
// typing into it, answering it or Mark seen ends that.
const toReview = s => s.bucket === 'done' && !s.seen;

// A finished turn is seen once its session is opened or its terminal clicked, as an email is read
// once opened (asked for on 2026-12-18; before, only typing, an answer or Mark seen did). Not when
// the page loads on it, nor from the Inbox's list (its items are #/inbox/<id>, and would leave the
// list under the pointer). The dot goes at once; `seenWant` holds that turn (its `since`) seen until
// a snapshot agrees, so one sent before the server had it can't bring the dot back. Another turn
// (another `since`) is not held: the server sends changes 150 ms apart, and one that finished
// meanwhile came in the same snapshot, unseen, and stayed hidden.
const seenWant = new Map();  // session id -> { since, until }
function markSeen(sid) {
  const s = sid && sess(sid);
  if (!s || !toReview(s)) return;
  s.seen = true;
  seenWant.set(sid, { since: s.since, until: Date.now() + 10000 });
  setTimeout(render);  // not in the click itself: its link may be redrawn before it is followed
  act(api('PATCH', `/api/sessions/${sid}`, { seen: true }));
}
function adoptSeen() {
  for (const [sid, w] of seenWant) {
    const s = sess(sid);
    if (!s || s.seen || s.since !== w.since || Date.now() > w.until) seenWant.delete(sid); else s.seen = true;
  }
}
// The session whose terminal a link shows: #/t/<id>, #/project/<p>/<id>.
function hrefSid(href) {
  const [name, id = '', sub = ''] = href.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  return name === 't' ? id : name === 'project' ? sub : '';
}
// A link to the session already on screen changes no hash: the click says it.
document.addEventListener('click', e => {
  const href = e.target.closest?.('a[href^="#/"]')?.getAttribute('href');
  if (href && e.button === 0) markSeen(hrefSid(href));
}, true);

function inbox() {
  const decisions = S.sessions.filter(s => s.bucket === 'needs').sort((a, b) => a.since - b.since);
  const review = S.sessions.filter(toReview).sort((a, b) => b.since - a.since);
  return { decisions, review };
}

function chip(s) {
  const label = { needs: 'Needs you', working: 'Working', waiting: 'Waiting', snoozed: 'Snoozed', parked: 'Parked', shell: 'Shell' }[s.bucket]
    || (s.seen ? 'Your turn' : 'Finished');
  return `<span class="chip ${BUCKET_CLS[s.bucket]}">${label}</span>`;
}

function lineFor(s) {
  switch (s.bucket) {
    case 'needs': return s.need?.title || 'It needs you';
    case 'working': return s.activity || 'Working';
    case 'waiting': return s.pin?.reason || 'Waiting';
    case 'snoozed': return `Snoozed until ${clock(s.snooze)} · ${s.need?.title || ''}`;
    case 'done': return firstLine(s.last_message) || (s.state === 'idle' ? 'Waiting for your first prompt' : 'Turn finished');
    case 'parked': return s.pin?.reason || 'Parked';
    default: if (s.pending) return 'Waiting for its shell to be ready';
      return s.fg ? `Running ${s.fg}` : (/^(~|\/)/.test(s.title) ? showPath(s.title, hostOf(s)) : s.title || showPath(s.cwd, hostOf(s)));  // a shell's title is often its folder
  }
}

// Claude's question dialog: the question on screen (need.step, which the server reads off the
// terminal), or the review that ends several of them. The page answers that one, and says which
// one it answered (step), so a second click can't answer the next.
function qNow(n) {
  const qs = n.questions || [];
  const i = Math.min(Math.max(Number(n.step) || 0, 0), qs.length);
  return { qs, i, q: qs[i] || null, review: qs.length > 1 && i === qs.length };
}

function qStepLabel(n) {
  const { qs, i, q, review } = qNow(n);
  if (qs.length < 2) return '';
  return review ? `All ${qs.length} answered` : `Question ${i + 1} of ${qs.length}${q?.header ? ` · ${q.header}` : ''}`;
}

function needTitle(n) {
  if (n.kind !== 'question') return n.title || 'It needs you';
  const { q, review } = qNow(n);
  return review ? 'Send these answers?' : q?.question || n.title || 'It has a question';
}

// A multiple-choice question: boxes to tick, then Next (Submit when it is the only question).
// `cls` is 'options' in a decision, 'qpicks' in the bar under a terminal.
function multiForm(s, n, cls) {
  const { qs, i, q } = qNow(n);
  return `<form class="${cls} multi" data-form="answer-multi" data-sid="${s.id}" data-step="${i}" data-key="multi-${s.id}-${i}">
    ${(q?.options || []).map((o, j) => `<label class="option"><input type="checkbox" name="pick" value="${j}"><span><b>${esc(o.label)}</b>${o.description && cls === 'options' ? `<small>${esc(o.description)}</small>` : ''}</span></label>`).join('')}
    <button class="btn primary">${qs.length > 1 ? 'Next' : 'Submit'}</button></form>`;
}

// Whether "always" can be answered. opencode says what it would cover (n.always, "git *"), nothing
// for some requests; Claude's prompt has it or not, which the server reads off the terminal.
const hasAlways = n => !n.request || !!n.always?.length;

function needSummary(s) {
  const n = s.need || {};
  if (n.kind === 'permission') {
    const i = n.input || {};
    return i.command || i.file_path || i.url || n.title;
  }
  if (n.kind === 'question') {
    const { q, review } = qNow(n);
    return review ? (n.review || []).map(([h, a]) => `${h}: ${a}`).join(' · ') : (q?.options || []).map(o => o.label).join(' · ');
  }
  if (n.kind === 'plan') return firstLine(n.plan);
  return n.detail || n.title || '';
}

// ---------------------------------------------------------------- views

function render() {
  if (!loaded) return;
  if (drag || renaming?.hold) { renderHeld = true; return; }
  if (route.name === 'sessions' && !route.id) { location.replace('#/projects'); return; }  // hashchange renders
  if (wide.matches && !location.hash.replace(/^#\/?/, '')) { location.replace('#/projects'); return; }  // a computer's home: the projects
  if (wide.matches && route.name === 'files') {  // a phone's page: here, the side panel's view
    if (side !== 'files') { side = 'files'; setPref('side', side); }
    if (sideHidden) { sideHidden = false; setPref('sideHidden', false); }
    location.replace(proj(route.id) ? `#/project/${route.id}` : sess(route.id) ? openHref(sess(route.id)) : '#/projects');
    return;
  }
  if (wide.matches && route.name === 'project' && route.sub && isFull(route.sub) && sess(route.sub)) { location.replace(`#/t/${route.sub}`); return; }  // put in full screen: it stays so
  const { decisions, review } = inbox();
  const host = $('#host');
  if (renaming?.kind === 'host') {
    if (!host.querySelector('input')) host.innerHTML = renameInput(myName(), 'This computer\'s name in mute; empty gives back its hostname', 'maxlength="40"');
  } else {
    host.textContent = myName();
    host.title = `${myName()}: this computer${S.name && S.name !== S.host ? `, ${S.host} by its hostname` : ''} (double-click to rename)`;
  }
  const badge = $('#n-needs');
  badge.textContent = decisions.length;
  badge.hidden = !decisions.length;
  $('#n-review').textContent = review.length ? `+${review.length}` : '';
  $('#n-review').title = review.length ? `${review.length} finished turn(s) to review` : '';
  $('#n-projects').textContent = S.projects.length || '';
  const nb = $('#n-notes');
  nb.textContent = S.unread > 99 ? '99+' : S.unread;
  nb.hidden = !S.unread;
  $('#bell').classList.toggle('off', pushOff());
  $('#bell').title = pushOff() ? 'Notifications (not pushed to your phone)' : 'Notifications';
  for (const a of $$('#nav a')) {
    const on = a.dataset.nav === route.name || (a.dataset.nav === 'projects' && ['project', 't', 'sessions', 'files', 'file'].includes(route.name));
    a.classList.toggle('on', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  const desk = wide.matches;
  applyLook();
  document.body.classList.toggle('side-hidden', desk && panelHidden());
  document.body.style.setProperty('--side-w', `${sideWidth}px`);
  const shown = SIDES.includes(side) || plug(side)?.side?.view ? side : 'explorer';
  for (const el of $$('[data-plugin]')) {
    el.hidden = !plug(el.dataset.plugin);
    const b = el.querySelector('[data-badge]');
    if (!b) continue;
    let n = '';
    try { n = el.hidden ? '' : PLUGINS.get(el.dataset.plugin).badge() || ''; } catch (e) { console.error(`mute: plugin ${el.dataset.plugin}, badge:`, e); }
    b.textContent = n;
    b.hidden = !n;
  }
  for (const b of $$('#activity [data-side]')) {
    const own = b.dataset.plugin && !plug(b.dataset.plugin)?.side?.view;  // a full-width page's button
    const on = own ? route.name === b.dataset.side : b.dataset.side === shown && !panelHidden();
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', String(on));
  }
  let html;
  area = 'view';
  const page = plug(route.name);
  if (page?.view) html = pluginHtml(page, 'view', route.id);
  else switch (route.name) {
    case 'projects': html = desk ? projectsView() : `<div class="page tree-page">${explorerView()}</div>`; break;
    case 'project': html = projectView(route.id, route.sub); break;
    case 'files': html = `<div class="page tree-page">${filesView()}</div>`; break;
    case 'file': html = fileView(route.id, route.sub); break;
    case 'sessions': html = termView(route.id); break;
    case 't': html = termView(route.id); break;
    default: html = inboxView(route.id);
  }
  area = 'side';
  if (desk) {
    patch($('#side'), shown === 'explorer' ? explorerView() : shown === 'files' ? filesView() : pluginHtml(plug(shown), 'side'));
  }
  else if ($('#side').firstChild) $('#side').replaceChildren();
  patch(view, html);
  if (desk) patch($('#status'), statusBar());
  const held = heldBar();
  $('#held').hidden = !held;
  patch($('#held'), held);
  $('#new-shell').title = `New shell ${hereText()} (Alt+Shift+T)`;
  if (notesOpen) renderNotes();
  if (settingsOpen) renderSettings();
  afterRender(decisions.length);
}

function afterRender(needs) {
  document.title = `${needs ? `(${needs}) ` : ''}mute · ${myName()}`;
  setFavicon(needs, S.sessions.some(s => s.bucket === 'working'));
  for (const sel of $$('select[data-value]')) sel.value = sel.dataset.value;
  const slot = $('#tslot');
  if (slot) mountTerm(slot, slot.dataset.sid);
  else activeTerm = null;
  if (route.name === 'project' && proj(route.id)) loadLog(route.id);
  fillLines();
  fillDiffs();
  fillFile();
  revealFile();
  for (const [name, spec] of PLUGINS) {
    if (!plug(name)) continue;
    try { spec.afterRender?.(); } catch (e) { console.error(`mute: plugin ${name}:`, e); }
  }
  // Drop terminals of sessions that are gone.
  for (const id of terms.keys()) if (!sess(id)) disposeTerm(id);
}

// After a restart of the computer, its sessions are held until ubw is unlocked (asked for on
// 2026-12-27: each shell stopped at its password, and Claude didn't start): a line per computer
// under the top bar, on every page. Unlock opens one of them, whose shell asks the password; the
// rest come back by themselves once it is given, there or in any other terminal.
function heldBar() {
  const row = (name, h) => {
    const n = h.count, open = h.unlock && [route.id, route.sub].includes(h.unlock);
    const what = `${n}${h.unlock ? ' more' : ''} session${n === 1 ? '' : 's'}${name ? ` on ${name}` : ''}`;
    return `<div class="heldrow" data-key="held-${esc(name)}"><span class="what" title="${esc(h.names.join(', '))}"><b>${esc(what)}</b> ${n === 1 ? 'waits' : 'wait'} for ubw${open ? ': type its password in this terminal' : ''}</span>
      ${open ? '' : btn('held-unlock', 'Unlock', { host: name }, 'small primary')}${btn('held-now', 'Bring back anyway', { host: name }, 'small ghost')}</div>`;
  };
  return [['', S.held], ...(S.hosts || []).map(h => [h.name, h.held])].filter(([, h]) => h).map(([name, h]) => row(name, h)).join('');
}

// The bar along the bottom: counts by state on the left, what is open on the right.
function statusBar() {
  const n = k => S.sessions.filter(s => s.bucket === k).length;
  const { review } = inbox();
  const part = (href, cls, count, label) => count
    ? `<a class="sb" href="${href}"><span class="dot ${cls}"></span>${count} ${label}</a>` : '';
  let here = plug(route.name)?.status ? pluginHtml(plug(route.name), 'status', route.id) : '';
  const s = ['t', 'sessions', 'inbox', 'file'].includes(route.name) ? sess(route.id) : null;
  const p = ['project', 'file'].includes(route.name) ? proj(route.id) : null;
  if (s) {
    here = `${s.host ? `<span class="sb">@ ${esc(s.host)}</span>` : ''}<span class="sb">${esc(s.agent || s.fg || 'shell')}</span><span class="sb">${esc(showPath(s.cwd, hostOf(s)))}</span>`
      + (proj(s.project) ? `<a class="sb" href="#/project/${s.project}">${esc(projPath(proj(s.project)))}</a>` : '');
  } else if (p) {
    here = (p.branch ? `<span class="sb">⎇ ${esc(p.branch)}</span>` : '')
      + (p.gh ? `<a class="sb" href="${esc(safeUrl(p.gh.url))}" target="_blank" rel="noopener">PR #${esc(p.gh.number)} · ${esc(prStatus(p.gh)[0])}</a>` : '')
      + `<span class="sb">${esc(STAGES.find(([k]) => k === p.stage)?.[1] || p.stage)}</span>`;
  }
  const away = (S.hosts || []).filter(h => !['online', 'stopped'].includes(h.state));  // a container stopped is meant to be
  return `<span class="sb host">${esc(myName())}</span>
    ${away.map(h => `<span class="sb" title="${esc(`${h.name}: ${h.state}${h.detail ? ` (${h.detail})` : ''}`)}"><span class="dot ${h.state === 'offline' ? 'needs' : 'work'}"></span>${esc(h.name)} ${esc(h.state)}</span>`).join('')}
    ${part('#/inbox', 'needs', n('needs'), 'need you')}
    ${part('#/inbox', 'done', review.length, 'to review')}
    ${part('#/projects', 'work', n('working'), 'working')}
    ${part('#/projects', 'wait', n('waiting') + n('snoozed'), 'waiting')}
    ${!n('needs') && !review.length && !n('working') ? '<span class="sb muted">all quiet</span>' : ''}
    <span class="spacer"></span>${here}
    ${S.unread ? `<button type="button" class="sb" data-act="bell">${S.unread} unread</button>` : ''}`;
}

// The tab's icon (asked for on 2026-12-18, picked from four drawn): mute's > and sparkle, the
// shell and agent icons of the page, the sparkle green when all is quiet and blue while a session
// works; an amber square with the count when sessions need you (a pinned tab hides the title's).
// static/favicon.svg is the quiet one, for before this runs and for bookmarks.
function setFavicon(n, working) {
  const body = n
    ? `<rect width="64" height="64" rx="14" fill="#F5B83D"/><text x="32" y="${n > 9 ? 44 : 46}" font-size="${n > 9 ? 32 : 40}" font-family="sans-serif" font-weight="800" text-anchor="middle" fill="#1A1300">${n > 9 ? '9+' : n}</text>`
    : `<rect width="64" height="64" rx="14" fill="#16191E"/><path d="M11 19l13 12-13 12" fill="none" stroke="#E6E8EB" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/><path transform="translate(29 25) scale(2.25)" d="${SPARKLE_D}" fill="${working ? '#8FBCFF' : '#7CD992'}"/>`;
  const href = 'data:image/svg+xml,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">${body}</svg>`);
  const link = $('#favicon');
  if (link.getAttribute('href') !== href) link.setAttribute('href', href);
}

// ----- inbox

// The inbox item shown: the one in the address, else (on a wide screen) the first.
function inboxCurrent(sel) {
  const { decisions, review } = inbox();
  const items = [...decisions, ...review];
  return items.find(s => s.id === sel) || (wide.matches && route.name === 'inbox' ? items[0] : null) || null;
}

// The list beside the item; on a phone, the list or one item over the whole screen.
function inboxView(sel) {
  const cur = inboxCurrent(sel);
  const { working, waiting } = quietSessions();
  const detail = cur ? detailView(cur) : inboxZero(working, waiting);
  return `<div class="inbox${cur && sel ? ' has-detail' : ''}">${inboxList(cur)}<section class="detail" aria-label="Selected item">${detail}</section></div>`;
}

function quietSessions() {
  return {
    working: S.sessions.filter(s => s.bucket === 'working'),
    waiting: S.sessions.filter(s => s.bucket === 'waiting' || s.bucket === 'snoozed'),
  };
}

function inboxList(cur) {
  const { decisions, review } = inbox();
  const row = (s, isReview) => {
    const kind = isReview ? 'Finished' : (KIND[s.need?.kind] || 'Needs you');
    const title = isReview ? (firstLine(s.last_message) || 'Turn finished') : (s.need?.title || 'It needs you');
    const sub = isReview ? (s.last_prompt ? `You asked: ${s.last_prompt}` : s.label) : needSummary(s);
    const p = proj(s.project);
    return `<a class="item${cur?.id === s.id ? ' sel' : ''}${isReview ? ' review' : ''}" href="#/inbox/${s.id}" data-key="i-${s.id}">
      <div class="meta"><span class="kind ${isReview ? 'c-done' : 'c-needs'}">${esc(kind)}</span><span class="where">${esc(p ? `${p.name} · ${s.label}` : s.label)}</span><span>${age(s.since)}</span></div>
      <div class="title">${esc(title)}</div>
      <div class="sub">${esc(sub)}</div></a>`;
  };
  const { working, waiting } = quietSessions();
  const quiet = `<div class="quiet">
    ${working.length ? `<div><span class="c-work">Working quietly:</span> ${working.map(s => `<a href="#/t/${s.id}">${esc(s.label)}</a>`).join(', ')}</div>` : ''}
    ${waiting.length ? `<div><span class="c-wait">Waiting on others:</span> ${waiting.map(s => `<a href="#/t/${s.id}">${esc(s.label)}</a> <span class="muted">(${esc(s.pin?.reason || 'snoozed')})</span>`).join(', ')}</div>` : ''}
    <div>They show up here only when they need you or finish.</div></div>`;
  return `<section class="list" aria-label="Inbox">
    <div class="sidehead"><span>Inbox</span></div>
    <h2 class="sec needs">Decisions <span>${decisions.length}</span></h2>
    ${decisions.map(s => row(s, false)).join('') || '<p class="empty">Nothing is blocked on you.</p>'}
    <h2 class="sec done">To review <span>${review.length}</span></h2>
    ${review.map(s => row(s, true)).join('') || '<p class="empty">No finished turns to look at.</p>'}
    ${quiet}</section>`;
}

function inboxZero(working, waiting) {
  return `<div class="zero"><h1>Inbox zero</h1>
    <p>Nothing needs you right now.${working.length ? ` ${working.length} session(s) working,` : ''}${waiting.length ? ` ${waiting.length} waiting on others.` : ''}</p>
    <p><a href="#/projects">Projects</a> · <button class="btn small" data-act="new-shell">New shell</button></p></div>`;
}

function detailView(s) {
  const p = proj(s.project);
  const head = `<a class="btn ghost back" href="#/inbox">← Inbox</a>
    <div class="crumb">${p ? `<a href="#/project/${p.id}">${esc(p.name)}</a> · ` : ''}${esc(s.label)} · ${esc(s.agent || 'shell')} · ${s.bucket === 'needs' ? 'asked' : 'finished'} ${age(s.since)} ago</div>`;
  return head + (s.bucket === 'needs' ? decisionView(s) : reviewView(s));
}

function decisionView(s, compact = false) {
  const n = s.need || {};
  const H = compact ? 'h2' : 'h1';
  let body = '', actions = '', tell = '';
  const why = n.why ? `<div class="card"><h3>What it said before asking</h3><div class="md">${md(n.why)}</div></div>`
    : n.context ? `<div class="card"><h3>Your last instruction</h3><div class="md">${esc(n.context)}</div></div>` : '';
  switch (n.kind) {
    case 'permission': {
      const i = n.input || {};
      const what = i.command ?? i.file_path ?? i.url ?? (Object.keys(i).length ? JSON.stringify(i, null, 1) : '');
      body = `${i.description ? `<p>${esc(i.description)}</p>` : ''}${what ? `<pre class="code">${esc(what)}</pre>` : ''}${
        n.always?.length ? `<p class="note">Always allow covers ${n.always.map(x => `<code>${esc(x)}</code>`).join(', ')}, from now on.</p>` : ''}`;
      actions = btn('answer', 'Allow', { sid: s.id, action: 'allow' }, 'primary', 'A')
        + (hasAlways(n) ? btn('answer', 'Always allow', { sid: s.id, action: 'always' }, '', '⇧A') : '')
        + btn('answer', 'Deny', { sid: s.id, action: 'deny' }, '', 'D');
      tell = wordsForm(s, 'deny-with', 'Or deny and tell it what to do instead', 'e.g. use make clean instead');
      break;
    }
    case 'question': {
      const { i, q, review } = qNow(n);
      const where = qStepLabel(n) ? `<p class="qstep">${esc(qStepLabel(n))}</p>` : '';
      if (review) {
        body = `${where}<div class="card qreview">${(n.review || []).map(([h, a]) => `<div><span class="muted">${esc(h)}</span> ${esc(a)}</div>`).join('')
          || '<p class="note">The answers are in the terminal.</p>'}</div>`;
        actions = btn('answer', 'Submit answers', { sid: s.id, action: 'submit', step: i }, 'primary', 'A')
          + btn('answer', 'Cancel', { sid: s.id, action: 'deny', step: i }, '', 'D');
      } else if (q?.multiSelect) {
        body = where + multiForm(s, n, 'options');
        actions = btn('answer', 'Dismiss', { sid: s.id, action: 'deny' }, '', 'D');
      } else {
        body = `${where}<div class="options">${(q?.options || []).map((o, j) => `<button type="button" class="option" data-act="answer" ${attrs({ sid: s.id, action: 'option', index: j, step: i })}>
          <kbd>${j + 1}</kbd><span><b>${esc(o.label)}</b>${o.description ? `<small>${esc(o.description)}</small>` : ''}</span></button>`).join('')}</div>`;
        actions = btn('answer', 'Dismiss', { sid: s.id, action: 'deny' }, '', 'D');
        if (q?.custom !== false) tell = wordsForm(s, 'other', q?.options?.length ? 'Or answer in your own words' : 'Answer in your own words', 'Type an answer', i);
      }
      break;
    }
    case 'plan':
      body = `<div class="card"><div class="md">${md(n.plan || '(empty plan)')}</div></div>`;
      actions = btn('answer', 'Approve plan', { sid: s.id, action: 'allow' }, 'primary', 'A')
        + btn('answer', 'Keep planning', { sid: s.id, action: 'deny' }, '', 'D');
      tell = wordsForm(s, 'deny-with', 'Or send it back with a note', 'e.g. split step 3 in two');
      break;
    case 'error':
      body = n.detail ? `<pre class="code">${esc(n.detail)}</pre>` : '';
      actions = btn('retry', 'Retry', { sid: s.id }, 'primary');
      break;
    default:
      body = s.preview?.length ? `<pre class="code">${esc(s.preview.join('\n'))}</pre>` : '';
      actions = btn('answer', 'Dismiss', { sid: s.id, action: 'deny' }, '', 'D');
  }
  const sent = n.answered ? `<p class="sent">Sent “${esc(n.answered.action)}” ${age(n.answered.at)} ago · waiting for it to go on…</p>` : '';
  const more = btn('snooze', 'Snooze 10m', { sid: s.id, minutes: 10 }, 'ghost', compact ? '' : 'S')
    + `<a class="btn ghost" href="#/t/${s.id}">Open terminal${compact ? '' : '<kbd>O</kbd>'}</a>`;
  return `<${H}>${esc(needTitle(n))}</${H}><div class="stack">${compact ? '' : why}${body}</div>${sent}
    <div class="actions">${actions}<span class="spacer"></span>${more}</div>${compact ? '' : tell}`;
}

// An answer in your own words, under a permission, a question or a plan.
function wordsForm(s, form, label, placeholder, step = null) {
  return `<form class="tell" data-form="${form}" data-sid="${s.id}" data-key="tell-${form}-${s.id}${step === null ? '' : `-${step}`}"${step === null ? '' : ` data-step="${step}"`}>
    <label>${esc(label)}<div class="row"><input name="text" autocomplete="off" placeholder="${esc(placeholder)}"><button class="btn">Send</button></div></label></form>`;
}

function reviewView(s) {
  return `<h1>${esc(firstLine(s.last_message) || 'Turn finished')}</h1>
    ${s.last_prompt ? `<p class="asked">You asked: ${esc(s.last_prompt)}</p>` : ''}
    <div class="card"><div class="md">${md(s.last_message || '(It ended its turn without a message.)')}</div></div>
    ${s.cwd ? changesCard(`sessions/${s.id}`, workStamp(`sessions/${s.id}`)) : ''}
    <div class="actions">${btn('seen', 'Mark seen', { sid: s.id }, 'primary', 'E')}${btn('pin', 'Park', { sid: s.id, bucket: 'parked' })}
      <span class="spacer"></span><a class="btn ghost" href="#/t/${s.id}">Open terminal<kbd>O</kbd></a></div>
    <form class="tell" data-form="send" data-sid="${s.id}" data-key="tell-send-${s.id}">
      <label>Reply<textarea name="text" rows="3" placeholder="Tell it what to do next"></textarea></label>
      <div class="row"><span class="note">Ctrl+Enter sends.</span><span class="spacer"></span><button class="btn">Send</button></div></form>`;
}

// ----- the project tree

// A project whose parent is gone counts as top level.
const parentOf = p => (p?.parent && proj(p.parent) ? p.parent : '');
const orderOf = p => p.order ?? p.created;  // a project's among its siblings, a session's among its project's
const byOrder = (a, b) => orderOf(a) - orderOf(b);
// A project's sessions, in the order they were dragged into.
const sessionsOf = p => p.sessions.map(sess).filter(Boolean).sort(byOrder);
// The sub-projects of `pid`; with pid '' the top-level ones, of one computer when `host` is given.
const kids = (pid, host = null) => S.projects.filter(p => parentOf(p) === pid && (pid || host === null || hostOf(p) === host))
  .sort(byOrder);
const ancestors = p => { const up = []; for (let x = proj(parentOf(p)); x && up.length < 50; x = proj(parentOf(x))) up.unshift(x); return up; };
const projPath = p => [...ancestors(p), p].map(x => x.name).join(' › ');
// A project and everything inside it: its sub-projects, theirs, and so on.
function subtree(pid) {
  const out = [];
  for (const todo = [pid]; todo.length && out.length < 1000;) {
    const id = todo.pop();
    out.push(id);
    todo.push(...kids(id).map(c => c.id));
  }
  return out;
}
// Where a project's sessions start: its own folder, or else the nearest ancestor's (a sub-project
// left without one works in its parent's, as the server's project_folder). `from` is whose it is.
function folderOf(p) {
  for (const x of p ? [p, ...ancestors(p).reverse()] : []) if (x.repo) return { path: x.repo, from: x };
  return { path: '', from: null };
}
// What a sub-project's empty Folder means, for its placeholder.
function inheritedHint(parentId) {
  const f = folderOf(proj(parentId));
  return f.path ? `empty: ${f.from.name}'s, ${shortPath(f.path, hostOf(f.from))}` : `${S.default_folder || '~'} if empty`;
}
const within = (pid, anc) => { for (let x = proj(pid); x; x = proj(parentOf(x))) if (x.id === anc) return true; return false; };
const descendants = pid => kids(pid).flatMap(c => [c, ...descendants(c.id)]);
// Depth first, the order the explorer shows them in.
const treeOrder = (pid = '', depth = 0, host = null) => kids(pid, host).flatMap(p => [{ p, depth }, ...treeOrder(p.id, depth + 1)]);
const subtreeNeeds = pid => [proj(pid), ...descendants(pid)].reduce((n, p) => n + (p?.sessions || []).filter(id => sess(id)?.bucket === 'needs').length, 0);

// <option>s for picking a project, as a tree. `skip`: a project left out with its sub-projects.
function projOptions(selected = '', skip = '', host = null) {
  return treeOrder('', 0, host).filter(({ p }) => !skip || !within(p.id, skip))
    .map(({ p, depth }) => `<option value="${p.id}" ${p.id === selected ? 'selected' : ''}>${'   '.repeat(depth)}${depth ? '↳ ' : ''}${esc(p.name)}</option>`).join('');
}

const CHEVRON = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';
const FOLDER_ICON = '<svg class="ico" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/></svg>';

// ----- project colours. A sub-project without its own shows its parent's, as an
// outline instead of a filled folder, so the one that heads the group stands out.

const PALETTE = ['#f87171', '#fb923c', '#fbbf24', '#a3e635', '#4ade80', '#2dd4bf',
  '#38bdf8', '#60a5fa', '#a78bfa', '#c084fc', '#f472b6', '#94a3b8'];
const isColor = c => /^#[0-9a-f]{6}$/i.test(String(c || ''));
const ownColor = p => (isColor(p?.color) ? p.color : '');
function shownColor(p) {
  if (ownColor(p)) return { color: p.color, own: true };
  for (const up of [...ancestors(p)].reverse()) if (ownColor(up)) return { color: up.color, own: false };
  return null;
}

// The folder icon: in the project's colour (with its status as a dot in the corner),
// or, with no colour, in its status colour.
// A project's folder: blue (--folder), or the project's colour; filled while closed, an
// outline once opened in the Explorer. A sub-project showing its parent's colour is filled
// lighter. The dot in its corner says when someone is holding it up, only on a folded project in
// the Explorer (asked for on 2026-12-18: on the session itself, not the folder): its sessions
// say it otherwise, a finished turn not seen yet by a dot on its own icon (kindIcon). Folded, it
// stands for everything inside (foldedHolder).
// A project whose folder is a git worktree (asked for on 2026-12-17): the folder with a branch in
// it. Outlined, the branch is drawn; filled, it is cut out of the fill (#mute-wt-cut, in index.html).
const WORKTREE_ICON = '<svg class="ico wt" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path class="fo" mask="url(#mute-wt-cut)" d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/><path class="br" d="M9 8.4v6M16.5 9.9a1.5 1.5 0 1 1-3 0a1.5 1.5 0 1 1 3 0M10.5 15.9a1.5 1.5 0 1 1-3 0a1.5 1.5 0 1 1 3 0M15 11.4a4.5 4.5 0 0 1-4.5 4.5"/></svg>';

// `dot`: the holder its corner shows (foldedHolder), or none.
function folderIcon(p, open = false, dot = '') {
  const c = shownColor(p);
  const kind = open ? 'open' : c && !c.own ? 'closed inherited' : 'closed';
  return `<span class="pico ${kind}${p.worktree_of ? ' wt' : ''}"${c ? ` style="--pc:${c.color}"` : ''}>${p.worktree_of ? WORKTREE_ICON : FOLDER_ICON}${dot ? `<span class="sdot dot ${HOLDERS[dot][1]}"></span>` : ''}</span>`;
}

// A folded project's dot says what its hidden sessions would, at any depth (asked for on
// 2026-12-18: "propagate to the upper directory, all the way up, when the directory is
// collapsed"), so the topmost folded folder shows it. Amber first, for a session in there that
// needs you or finished unseen (the dot on its own icon), even beside one working; then working;
// then waiting on others (a session pinned waiting, or a project's PR: its CI, its review).
function foldedHolder(pid) {
  const ps = [proj(pid), ...descendants(pid)].filter(Boolean);
  const ss = ps.flatMap(p => p.sessions.map(sess).filter(Boolean));
  if (ss.some(s => s.bucket === 'needs' || toReview(s))) return 'you';
  if (ss.some(s => s.bucket === 'working')) return 'agent';
  if (ss.some(s => s.bucket === 'waiting') || ps.some(p => p.holder === 'external')) return 'external';
  return '';
}

// Colour choices: radio swatches for a form, or buttons that set it at once (the menus: a
// project's, with pid, or a session's, with sid).
function swatches(current, { form = false, pid = '', sid = '' } = {}) {
  const cur = isColor(current) ? current.toLowerCase() : '';
  const custom = cur && !PALETTE.includes(cur) ? cur : '';
  const whose = sid ? `data-sid="${sid}"` : `data-pid="${pid}"`;
  const one = (c, title) => form
    ? `<label class="sw${c ? '' : ' none'}" style="--c:${c || 'transparent'}" title="${title}"><input type="radio" name="color" value="${c}" ${c === cur ? 'checked' : ''} aria-label="${title}"></label>`
    : `<button type="button" class="sw${c ? '' : ' none'}${c === cur ? ' on' : ''}" style="--c:${c || 'transparent'}" data-act="set-color" ${whose} data-color="${c}" title="${title}" aria-label="${title}"></button>`;
  const pick = form
    ? `<label class="sw custom${custom ? ' set' : ''}" style="--c:${custom || 'transparent'}" title="Any colour"><input type="radio" name="color" value="${custom}" data-custom ${custom ? 'checked' : ''} aria-label="Custom colour"><input type="color" value="${custom || '#7f8c9b'}" data-pick-color></label>`
    : `<label class="sw custom${custom ? ' set on' : ''}" style="--c:${custom || 'transparent'}" title="Any colour"><input type="color" value="${custom || '#7f8c9b'}" data-change="color" ${whose} aria-label="Custom colour"></label>`;
  return `<div class="swatches">${one('', 'No colour')}${PALETTE.map(c => one(c, c)).join('')}${pick}</div>`;
}

// A session's colour (asked for on 2026-12-16, as projects have): its rows and its terminal's
// bar are tinted with it. Its status dot keeps the status colour.
const tint = s => (isColor(s?.color) ? { cls: ' colored', style: `;--pc:${s.color}` } : { cls: '', style: '' });

function projectRow(p, depth) {
  const children = kids(p.id);
  const ss = sessionsOf(p);
  const has = children.length + ss.length > 0;
  const open = has && !folded.has(p.id);
  const [holder] = HOLDERS[p.holder] || HOLDERS.idle;
  const needs = subtreeNeeds(p.id);
  const sel = route.name === 'project' && route.id === p.id && !(route.sub && sess(route.sub));
  const icon = folderIcon(p, open, has && !open ? foldedHolder(p.id) : '');
  const own = ownColor(p);
  const edit = editing('project', p.id);
  const row = `<div class="trow proj${sel ? ' sel' : ''}${own ? ' colored' : ''}" style="--d:${depth}${own ? `;--pc:${own}` : ''}" draggable="${!edit}" data-drag="project" data-pid="${p.id}" data-key="tp-${p.id}${edit ? '-edit' : ''}">
    <button type="button" class="tw" data-act="fold" data-pid="${p.id}" ${has ? `aria-label="${open ? 'Fold' : 'Unfold'} ${esc(p.name)}" aria-expanded="${open}"${children.length ? ` title="${open ? 'Fold' : 'Unfold'} · Alt+click: everything inside too"` : ''}` : 'disabled aria-hidden="true" tabindex="-1"'}>${has ? CHEVRON : ''}</button>
    ${edit ? `<span class="tl">${icon}${renameInput(p.name, 'Project name')}</span>`
      : `<a class="tl" href="#/project/${p.id}" draggable="false" title="${esc(`${p.name}${p.worktree_of ? ` · a worktree of ${showPath(p.worktree_of, hostOf(p))}` : ''} · ${holder}: ${p.blocker}${p.gh?.number ? ` · PR #${p.gh.number}: ${prStatus(p.gh)[0]}` : ''} (${has ? 'click to open and fold or unfold, ' : ''}double-click to rename, right-click for colour and more)`)}">${icon}<span class="nm">${esc(p.name)}</span></a>`}
    ${needs ? `<b class="badge" title="${needs} waiting on you">${needs}</b>` : ''}</div>`;
  return row + (open ? children.map(c => projectRow(c, depth + 1)).join('') + ss.map(s => sessionLeaf(s, depth + 1)).join('') : '');
}

// What a session runs, as the symbol before its name, where a dot was (asked for on 2026-12-17:
// shells and agents looked alike): a terminal (>_ in a box, New shell's icon) for a shell, a
// sparkle for an agent (Claude, opencode, …), in its state's colour. It follows what runs now: a
// shell where Claude starts shows the sparkle until Claude exits.
const PROMPT = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="20" height="18" rx="3"/><path d="m6 9 3 3-3 3"/><path d="M12 15h5"/></svg>';
const SPARKLE_D = 'M6 0C6.6 3.6 8.4 5.4 12 6C8.4 6.6 6.6 8.4 6 12C5.4 8.4 3.6 6.6 0 6C3.6 5.4 5.4 3.6 6 0Z';  // the favicon's too
const SPARKLE = `<svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true"><path d="${SPARKLE_D}" fill="currentColor"/></svg>`;
function kindIcon(s) {
  const unseen = toReview(s);
  return `<span class="kico ${s.agent ? 'agent' : 'shell'} ${BUCKET_CLS[s.bucket]}" role="img" aria-label="${esc(s.agent || 'shell')}${unseen ? ', finished, not seen yet' : ''}">${s.agent ? SPARKLE : PROMPT}${unseen ? '<span class="sdot dot needs"></span>' : ''}</span>`;
}

function sessionLeaf(s, depth) {
  const sel = (['t', 'sessions', 'inbox'].includes(route.name) && route.id === s.id) || (route.name === 'project' && route.sub === s.id);
  const dot = kindIcon(s);
  const edit = editing('session', s.id);
  const c = tint(s);
  return `<div class="trow sess${sel ? ' sel' : ''}${c.cls}" style="--d:${depth}${c.style}" draggable="${!edit}" data-drag="session" data-sid="${s.id}" data-key="ts-${s.id}${edit ? '-edit' : ''}">
    <span class="tw"></span>
    ${edit ? `<span class="tl">${dot}${renameInput(s.name || s.label, 'Session name; empty goes back to the terminal title')}</span>`
      : `<a class="tl" href="${openHref(s)}" draggable="false" title="${esc(`${s.label} · ${s.agent || s.fg || 'shell'} · ${lineFor(s)} (double-click to rename, right-click for colour and more)`)}">${dot}<span class="nm">${esc(s.label)}</span></a>`}
    <span class="age">${age(s.since)}</span></div>`;
}

// ----- renaming in the tree: double-click a name, or F2 on a row. Enter or leaving the
// box saves, Escape cancels. Updates wait meanwhile, so the box stays where it is.
// A project page's folder (its breadcrumb's last part) is changed the same way.

let renaming = null;  // { kind: 'project' | 'session' | 'folder', id, where: 'side' | 'view', hold }
let area = '';         // the area render() is building: 'side' or 'view'

function renameInput(value, label, extra = 'maxlength="80"') {
  return `<input class="rename" value="${esc(value)}" ${extra} aria-label="${esc(label)}" autocomplete="off" spellcheck="false">`;
}

// The breadcrumb's folder on a project page: where the project lives. Double-click (or a tap on
// a phone, or F2) gives a box that completes folders as they are typed; empty takes the folder
// away. The folder is shown, not its GitHub repo, which comes after it (repoCrumb): two
// checkouts of one repo looked the same (2026-12-16).
function folderCrumb(p) {
  const up = parentOf(p) ? folderOf(proj(parentOf(p))) : { path: '' };  // what it works in without its own
  if (editing('folder', p.id)) {
    const hint = up.path ? `empty: ${up.from.name}'s, ${shortPath(up.path, hostOf(p))}` : 'e.g. ~/src/agent-core';
    return renameInput(shortPath(p.repo, hostOf(p)), up.path ? `Folder; empty for ${up.from.name}'s` : 'Folder; empty for none', `placeholder="${esc(hint)}" data-folders="${esc(hostOf(p))}" aria-autocomplete="list"`);
  }
  if (!p.repo && up.path) {
    const tip = `No folder of its own: its sessions start in ${up.from.name}'s, ${up.path}, and follow it when that changes · double-click to give it its own`;
    return `<span class="cfolder inherited" data-folder="${p.id}" tabindex="0" title="${esc(tip)}">${esc(showPath(up.path, hostOf(p)))}<small> · ${esc(up.from.name)}'s</small></span>`;
  }
  const tip = `${p.repo ? `Folder: ${p.repo}${p.worktree_of ? `, a worktree of ${p.worktree_of}` : ''}` : 'No folder yet'} · double-click to ${p.repo ? 'change' : 'choose'} it`;
  return `<span class="cfolder${p.repo ? '' : ' none'}" data-folder="${p.id}" tabindex="0" title="${esc(tip)}">${esc(showPath(p.repo, hostOf(p)) || 'no folder')}</span>`;
}

// A worktree's project says whose it is, after its folder (asked for on 2026-12-16): the clone,
// linked to the project in that clone (its parent first, when it is one).
function worktreeCrumb(p) {
  if (!p.worktree_of) return '';
  const host = hostOf(p);
  const owners = S.projects.filter(q => q.id !== p.id && hostOf(q) === host && q.repo && (q.repo_real || q.repo) === p.worktree_of);
  const owner = owners.find(q => q.id === parentOf(p)) || owners[0];
  const name = esc(showPath(p.worktree_of, host));
  return ` · <span class="cwt">worktree of ${owner
    ? `<a href="#/project/${owner.id}" title="${esc(`${projPath(owner)}, in ${p.worktree_of}`)}">${name}</a>`
    : `<span title="${esc(p.worktree_of)}">${name}</span>`}</span>`;
}

// The project's GitHub repo, after its folder: a link to it.
function repoCrumb(p) {
  if (!p.github) return '';
  return /^[\w.-]+\/[\w.-]+$/.test(p.github)
    ? ` · <a class="crepo" href="https://github.com/${esc(p.github)}" target="_blank" rel="noopener" title="Its repository on GitHub">${esc(p.github)}</a>`
    : ` · ${esc(p.github)}`;
}

// Other projects in the same folder, or on the same pull request, as `p`: several projects on
// one PR once looked like duplicate notes (2026-12-16). A folder counts on the same computer,
// and only a folder of its own: a sub-project in its parent's says so on its own page.
function sharing(p) {
  const url = p.gh?.url;
  return S.projects.filter(q => q.id !== p.id).map(q => {
    const folder = !!p.repo && q.repo === p.repo && hostOf(q) === hostOf(p);
    const pr = !!url && q.gh?.url === url;
    if (!folder && !pr) return null;
    const why = [folder ? 'same folder' : '', pr ? `same PR #${p.gh.number}` : ''].filter(Boolean).join(' and ');
    return { q, why: folder ? why : `${why}, in ${showPath(q.repo, hostOf(q)) || 'no folder'}${q.host ? ` @ ${q.host}` : ''}` };
  }).filter(Boolean);
}

function alsoCrumb(p) {
  const also = sharing(p);
  return also.length ? ` · <span class="calso">also: ${also.map(({ q, why }) =>
    `<a href="#/project/${q.id}" title="${esc(`${projPath(q)}: ${why}`)}">${esc(q.name)}</a>`).join(', ')}</span>` : '';
}

// Whether this row is the one being renamed. A session can show in the side panel and
// the main area at once: only the copy that was double-clicked becomes a box.
function editing(kind, id) {
  return renaming?.kind === kind && renaming.id === id && renaming.where === area;
}

function startRename(kind, id, where = wide.matches ? 'side' : 'view') {
  if (kind !== 'host' && !(kind === 'session' ? sess(id) : proj(id))) return;
  renaming = { kind, id, where, hold: false };
  render();
  renaming.hold = true;
  const input = $(`#${where} input.rename`);
  if (!input) { renaming = null; return; }
  input.focus();
  input.select();
}

// A row that can be renamed in place: in the Explorer (.trow), or a session row (.srow)
// in Sessions by state, a project's page or the project overview.
function renameTarget(el) {
  if (el.closest?.('#host')) return { kind: 'host', id: '', where: 'host' };
  const folder = el.closest?.('[data-folder]');
  if (folder) return { kind: 'folder', id: folder.dataset.folder, where: 'view' };
  const row = el.closest?.('.trow, .srow[data-sid]');
  if (!row) return null;
  return { kind: row.dataset.drag || 'session', id: row.dataset.pid || row.dataset.sid, where: row.closest('#side') ? 'side' : 'view' };
}

// This computer's name; empty gives back its hostname.
async function renameHere(name) {
  const r = await act(api('PATCH', '/api/here', { name }), name && name !== S.host ? 'Renamed' : 'Back to its hostname');
  if (r) { S.name = r.name; render(); }
}

async function finishRename(input, save) {
  if (!renaming || input.dataset.done) return;
  input.dataset.done = '1';
  const { kind, id } = renaming;
  renaming = null;
  const name = input.value.trim();
  if (kind === 'host') {
    if (save && name !== input.defaultValue.trim()) await renameHere(name);
    renderHeld = false;
    render();
    return;
  }
  if (kind === 'folder') {
    // The server expands ~ and refuses a folder that doesn't exist; the toast says so.
    if (save && name !== input.defaultValue.trim()) {
      learn('projects', await act(api('PATCH', `/api/projects/${id}`, { repo: name }), name ? 'Folder set' : parentOf(proj(id)) && folderOf(proj(parentOf(proj(id)))).path ? 'Its sessions start in its parent\'s folder now' : 'Folder removed'));
    }
    renderHeld = false;
    render();
    return;
  }
  // A project needs a name; an empty session name gives it back its terminal title.
  if (save && name !== input.defaultValue.trim() && (name || kind === 'session')) {
    await act(api('PATCH', `/api/${kind === 'project' ? 'projects' : 'sessions'}/${id}`, { name }), 'Renamed');
  }
  renderHeld = false;
  render();
}

// A click on a project's name in the Explorer folds or unfolds it, so two clicks there came within
// the system's double-click time (400–500 ms) and renamed it too often (asked for on 2026-12-18).
// There a rename takes a quicker double-click: both presses within RENAME_QUICK_MS.
const RENAME_QUICK_MS = 250;
const presses = [];  // the last two presses: [project id or '', time]
document.addEventListener('pointerdown', e => {
  if (e.button !== 0) return;
  presses.push([e.target.closest?.('#side .trow.proj')?.dataset.pid || '', e.timeStamp]);
  if (presses.length > 2) presses.shift();
}, true);
const quickPair = pid => presses.length === 2 && presses[0][0] === pid && presses[1][0] === pid
  && presses[1][1] - presses[0][1] <= RENAME_QUICK_MS;

document.addEventListener('dblclick', e => {
  const t = renameTarget(e.target);
  if (!t || e.target.closest('.tw, input')) return;
  if (t.kind === 'project' && t.where === 'side' && !quickPair(t.id)) return;  // two clicks: two folds
  e.preventDefault();
  startRename(t.kind, t.id, t.where);
});

document.addEventListener('keydown', e => {
  if (folderKey(e)) return;  // the folder list's keys first
  if (e.target.matches?.('input.rename')) {
    if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); finishRename(e.target, true); }  // not an input method's Enter
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finishRename(e.target, false); }
    return;
  }
  const t = e.key === 'F2' && renameTarget(e.target);
  if (t) { e.preventDefault(); startRename(t.kind, t.id, t.where); }
}, true);

// Focus moving elsewhere in the page ends a rename. The whole window losing it does not: an
// emoji picker opens a window of its own, and types into the box once it closes (the box is
// still the page's active element then). Two minutes away end it anyway, since the page waits
// while a rename is open.
let renameAway = 0;
document.addEventListener('focusout', e => {
  const input = e.target;
  if (!input.matches?.('input.rename')) return;
  setTimeout(() => {
    if (document.activeElement !== input || !input.isConnected) { finishRename(input, true); return; }
    clearTimeout(renameAway);
    renameAway = setTimeout(() => { if (document.activeElement === input && !document.hasFocus()) finishRename(input, true); }, 120000);
  }, 0);
});

// On a phone, where a double tap is the browser's, one tap on the folder is enough.
document.addEventListener('click', e => {
  const t = !wide.matches && e.target.closest?.('[data-folder]') && renameTarget(e.target);
  if (t) startRename(t.kind, t.id, t.where);
});

const COMPUTER_ICON = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="15" height="11" rx="2"/><path d="M6 18h7M9.5 14v4"/><path d="M20 15v6M17 18h6"/></svg>';

// A container of this computer's docker (New container…), shown as another computer is.
const CONTAINER_ICON = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5M12 22V12"/></svg>';
const NEW_CONTAINER_ICON = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13.5 17.8 10.5 19.5 2.5 15V6l8-4.5 8 4.5v5"/><path d="m2.8 6.2 7.7 4.3 7.7-4.3M10.5 19.5v-9"/><path d="M20 15v6M17 18h6"/></svg>';
// What a computer is reached through: "ssh box", or "container of debian:13".
const hostHow = h => h.container ? `container ${h.container.made ? `of ${h.container.dockerfile || h.container.image}` : h.container.id}` : `ssh ${h.ssh}`;

// One computer's part of the Explorer, once there are others: "Projects @ name", how it is
// (connecting, offline and why), its projects, and its sessions in no project.
function hostGroup(name) {
  const h = name ? remoteHost(name) : null;
  const state = h ? h.state : 'online';
  const loose = S.sessions.filter(s => !proj(s.project) && hostOf(s) === name).sort(byOrder);
  const tops = kids('', name);
  const count = S.projects.filter(p => hostOf(p) === name).length;
  const claude = h?.claude || {};
  const line = h && state !== 'online' ? (h.need === 'make' ? h.detail : `${state}${h.detail ? `: ${h.detail}` : ''}`)
    : claude.state === 'installing' || claude.state === 'error' ? claude.detail : '';
  const shut = foldedHosts.has(name);
  const needs = shut ? S.sessions.filter(s => hostOf(s) === name && s.bucket === 'needs').length : 0;
  const how = `click to ${shut ? 'unfold' : 'fold'}, Alt+click for its projects too, right-click for more`;
  const box = h?.container;
  const tip = h ? `${name} · ${hostHow(h)}${h.system ? ` · ${h.system}` : ''} · ${state}${h.detail ? `: ${h.detail}` : ''} (${how})`
    : `${myName()}: this computer (${how})`;
  return `<div class="tsec host${shut ? ' shut' : ''}" data-act="fold-host" data-dropzone="top" data-host="${esc(name)}" data-key="th-${esc(name)}" title="${esc(tip)}">
      <button type="button" class="tw" data-act="fold-host" data-host="${esc(name)}" aria-label="${shut ? 'Unfold' : 'Fold'} ${esc(name || myName() || 'this computer')}" aria-expanded="${!shut}">${CHEVRON}</button>
      ${h ? `<span class="hdot ${esc(state)}"></span>` : ''}${box ? `<span class="hbox">${CONTAINER_ICON}</span>` : ''}Projects @ <b class="hn">${esc(name || myName() || 'here')}</b><span>${count}</span>${needs ? `<b class="badge" title="${needs} waiting on you">${needs}</b>` : ''}<span class="spacer"></span>
      <button type="button" class="ib small" data-act="host-menu" data-host="${esc(name)}" title="${esc(`More for ${name || myName()}`)}" aria-label="${esc(`More for ${name || myName()}`)}">⋯</button></div>
    ${line ? `<p class="hstate ${esc(state)}" title="${esc(line)}">${esc(line)}</p>` : ''}
    ${h?.need && !box ? `<div class="hlogin"><button type="button" class="btn small primary" data-act="host-login" data-host="${esc(name)}">Log in…</button></div>` : ''}
    ${box && h.need === 'make' ? `<div class="hlogin">${btn('reconnect-host', 'Try again', { host: name }, 'small primary')} ${btn('remove-host', 'Delete', { host: name }, 'small ghost')}</div>` : ''}
    ${box?.made && state === 'stopped' ? `<div class="hlogin">${btn('host-power', 'Start', { host: name, on: '1' }, 'small primary')}</div>` : ''}
    ${box?.reach ? `<p class="hstate offline" title="${esc(`mute answers at ${box.reach} from inside this container, so a program there can use it, and open a shell on this computer. Start mute with --token-file to close that.`)}">can open shells on ${esc(myName() || 'this computer')}: needs --token-file</p>` : ''}
    ${state === 'online' && !shut ? `${tops.map(p => projectRow(p, 0)).join('') || '<p class="empty small">No projects yet.</p>'}
    <div class="tsub${loose.length ? '' : ' empty-zone'}" data-dropzone="loose" data-host="${esc(name)}" title="Drop a session here to take it out of its project">Not in a project <span>${loose.length}</span></div>
    ${loose.map(s => sessionLeaf(s, 0)).join('')}` : ''}`;
}

function explorerView() {
  const loose = S.sessions.filter(s => !proj(s.project)).sort(byOrder);
  const anyOpen = S.projects.some(p => !folded.has(p.id) && (kids(p.id).length || p.sessions.length));
  const ib = (act, title, icon, data = {}) => `<button type="button" class="ib" data-act="${act}" ${attrs(data)} title="${esc(title)}" aria-label="${esc(title)}">${icon}</button>`;
  const hosts = S.hosts || [];
  return `<div class="tree" role="tree" aria-label="Projects and sessions">
    <div class="sidehead"><span>Explorer</span><span class="spacer"></span>
      ${ib('add-computer', 'Add a computer: its projects and sessions here too, over SSH', COMPUTER_ICON)}
      ${S.docker ? ib('new-container', 'New container: a Linux of its own on this computer, shown as another computer', NEW_CONTAINER_ICON) : ''}
      ${ib('new-project', 'New project', '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/><path d="M12 10v6M9 13h6"/></svg>')}
      ${ib('new-shell', `New shell ${hereText()} (Alt+Shift+T)`, '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="2" y="3" width="20" height="18" rx="2"/><path d="m6 9 3 3-3 3"/><path d="M12 15h5"/></svg>')}
      ${ib(anyOpen ? 'fold-all' : 'unfold-all', anyOpen ? 'Fold all projects' : 'Unfold all projects', anyOpen
        ? '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m7 20 5-5 5 5M7 4l5 5 5-5"/></svg>'
        : '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m7 15 5 5 5-5M7 9l5-5 5 5"/></svg>')}</div>
    ${hosts.length ? ['', ...hosts.map(h => h.name)].map(hostGroup).join('') : `
    <div class="tsec" data-dropzone="top" title="Drop a project here to take it out of its parent">Projects <span>${S.projects.length}</span></div>
    ${kids('').map(p => projectRow(p, 0)).join('') || '<p class="empty small">No projects yet.</p>'}
    <div class="tsec" data-dropzone="loose" title="Drop a session here to take it out of its project">Not in a project <span>${loose.length}</span></div>
    ${loose.map(s => sessionLeaf(s, 0)).join('') || '<p class="empty small">None.</p>'}`}
  </div>`;
}

// ----- projects

function track(stage, labels = false) {
  const at = STAGES.findIndex(([k]) => k === stage);
  return `<div class="track${labels ? ' labels' : ''}">${STAGES.map(([k, name], i) =>
    `<span class="${i < at || stage === 'merged' ? 'past' : i === at ? 'now' : ''}">${labels ? esc(name) : ''}</span>`).join('')}</div>`;
}

function projectCard(p) {
  const [holder, cls] = HOLDERS[p.holder] || HOLDERS.idle;
  const stageName = STAGES.find(([k]) => k === p.stage)?.[1] || p.stage;
  const at = STAGES.findIndex(([k]) => k === p.stage) + 1;
  const ss = sessionsOf(p);
  const since = p.new_events ? `${p.new_events} update${p.new_events > 1 ? 's' : ''} · ${p.last_event?.text || ''}` : 'nothing new';
  const up = ancestors(p);
  const nsub = descendants(p.id).length;
  const own = ownColor(p);
  return `<a class="card pcard ${esc(p.holder)}${own ? ' colored' : ''}" ${own ? `style="--pc:${own}"` : ''} href="#/project/${p.id}" data-key="p-${p.id}">
    ${up.length || p.host ? `<div class="small muted inpath">${p.host ? `@ ${esc(p.host)}` : ''}${up.length && p.host ? ' · ' : ''}${up.length ? `in ${esc(up.map(x => x.name).join(' › '))}` : ''}</div>` : ''}
    <div class="row"><b class="pname">${esc(p.name)}</b><span class="muted small">${esc(p.github || showPath(folderOf(p).path, hostOf(p)))}</span></div>
    ${nsub ? `<div class="small muted">${nsub} sub-project${nsub > 1 ? 's' : ''}</div>` : ''}
    ${p.goal ? `<p class="goal">${esc(p.goal)}</p>` : ''}
    <div>${track(p.stage)}<div class="row small muted" style="justify-content:space-between;margin-top:5px"><span>Stage ${at} of 6 · ${esc(stageName)}</span><span>${p.gh ? prChip(p.gh, false) : p.branch ? esc(p.branch) : 'no PR yet'}</span></div></div>
    <div class="row"><span class="chip ${cls}">${holder}</span><span class="blocker">${esc(p.blocker)}</span></div>
    ${ss.length ? `<div class="dots" aria-label="Sessions">${ss.map(s => `<span class="dot ${BUCKET_CLS[s.bucket]}" title="${esc(`${s.label}: ${lineFor(s)}`)}"></span>`).join('')}<span class="muted small">${ss.length} session${ss.length > 1 ? 's' : ''}</span></div>` : ''}
    <div class="since">Since you looked: ${esc(since)}</div></a>`;
}

function projectsView() {
  const ps = [...S.projects].sort((a, b) => HOLDER_ORDER.indexOf(a.holder) - HOLDER_ORDER.indexOf(b.holder) || b.created - a.created);
  const n = h => ps.filter(p => p.holder === h).length;
  const loose = S.sessions.filter(s => !s.project).sort(byOrder);
  return `<div class="page">
    <div class="pagehead"><h1>Projects</h1>
      ${n('you') ? `<span class="c-needs"><b>${n('you')}</b> blocked on you</span>` : ''}
      ${n('agent') ? `<span class="c-work">${n('agent')} moving</span>` : ''}
      ${n('external') ? `<span class="c-wait">${n('external')} waiting on others</span>` : ''}
      <span class="spacer"></span><span class="muted small">Sorted by who is holding it up, you first</span>
      <button class="btn" data-act="new-project">New project</button></div>
    <div class="grid">${ps.map(projectCard).join('')}
      <button type="button" class="card newcard" data-act="new-project"><b>Start a project</b>
        <span>Name it, point it at a folder, and optionally start Claude there. Its sessions, PR and CI show up here.</span></button></div>
    ${loose.length ? `<h2 class="sec">Not in a project <span>${loose.length}</span></h2>
      <div class="card"><div class="rows" data-reorder>${loose.map(s => sessionRow(s, '#/t/')).join('')}</div></div>` : ''}
  </div>`;
}

function sessionRow(s, base = '#/t/', sel = '') {
  const href = typeof base === 'function' ? base(s) : base + s.id;
  const dot = kindIcon(s);
  const tail = `<span class="a">${esc(s.agent || s.fg || 'shell')}</span><span class="a">${age(s.since)}</span></span>
    <span class="r2">${esc(lineFor(s))}</span>`;
  const c = tint(s), style = c.style ? ` style="${c.style.slice(1)}"` : '';
  if (editing('session', s.id)) {
    return `<div class="srow${sel === s.id ? ' sel' : ''}${c.cls}"${style} data-sid="${s.id}" data-key="r-${s.id}-edit">
      <span class="r1">${dot}${renameInput(s.name || s.label, 'Session name; empty goes back to the terminal title')}${tail}</div>`;
  }
  return `<a class="srow${sel === s.id ? ' sel' : ''}${c.cls}"${style} href="${href}" draggable="true" data-sid="${s.id}" data-key="r-${s.id}" title="${esc(s.label)} (double-click to rename, right-click for colour and more)">
    <span class="r1">${dot}<span class="lbl">${esc(s.label)}</span>${tail}</a>`;
}

// ----- worktrees and the disk (asked for on 2026-12-17: some laptops run low). Removing a
// worktree says first what it does: the space it frees, the sessions in it it closes, its
// uncommitted changes, thrown away only when Discard them is ticked. In Delete project (a
// worktree's) and the Remove of the repo's Worktrees card.

const fmtBytes = n => n >= 1e9 ? `${(n / 1e9).toFixed(n >= 1e10 ? 0 : 1)} GB` : n >= 1e6 ? `${Math.round(n / 1e6)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;
const WT_INFO = '<div class="wtinfo" data-wtinfo><p class="note">Looking at the worktree…</p></div>';

function removedText(r) {
  if (r.gone) return 'its folder was gone already, and git has forgotten it';
  return `worktree removed${r.freed != null ? `, ${fmtBytes(r.freed)} freed` : ''}${r.discarded ? `, ${r.discarded} uncommitted change${r.discarded > 1 ? 's' : ''} discarded` : ''}${r.closed.length ? `; closed ${r.closed.join(', ')}` : ''}`;
}

async function fillWorktreeInfo(form, pid, path) {
  const box = form.querySelector('[data-wtinfo]'), go = form.querySelector('button[value=yes]');
  const q = `?path=${encodeURIComponent(path)}`;
  let info;
  try {
    info = await api('GET', `/api/projects/${pid}/worktrees/info${q}`);
  } catch (e) {
    if (box.isConnected) box.innerHTML = `<p class="note bad">${esc(e.message)}</p>`;
    return;
  }
  if (!box.isConnected) return;
  if (!info.exists) {
    box.innerHTML = '<p class="note">Its folder is gone already: only git\'s record of it is left, and goes too.</p>';
    return;
  }
  const n = info.changes;
  box.innerHTML = `<p class="note" data-size>${info.size != null ? `Frees ${fmtBytes(info.size)}.` : 'Measuring the space it frees…'}</p>
    ${info.inside.length ? `<p class="note warn">Closes what runs in it: ${esc(info.inside.join(', '))}.</p>` : ''}
    ${n ? `<p class="note warn">It has ${n} uncommitted change${n > 1 ? 's' : ''}:</p>
      <pre class="code wtchanges">${esc(info.sample.join('\n'))}${n > info.sample.length ? '\n…' : ''}</pre>
      <label class="switch"><input type="checkbox" name="discard"><span>Discard them: they can't be recovered</span></label>` : ''}`;
  const sync = () => {
    const keep = form.querySelector('[name=worktree]') && !form.querySelector('[name=worktree]').checked;
    box.classList.toggle('off', keep);
    const blocked = !keep && n && !form.querySelector('[name=discard]')?.checked;
    go.disabled = !!blocked;
    go.title = blocked ? 'Tick Discard them, or keep the worktree' : '';
  };
  form.addEventListener('change', sync);
  sync();
  if (info.size == null) {
    const r = await api('GET', `/api/projects/${pid}/worktrees/size${q}`).catch(() => null);
    const el = box.querySelector('[data-size]');
    if (el?.isConnected) el.textContent = r?.size != null ? `Frees ${fmtBytes(r.size)}.` : 'Its size could not be measured.';
  }
}

// A worktree no project works in, from the repo's Worktrees card.
async function removeWorktreeDialog(pid, path) {
  const ok = await new Promise(resolve => {
    openDialog(`<form method="dialog"><h2>Remove this worktree?</h2>
      <p class="note">${esc(showPath(path, hostOf(pid)))} is deleted, build output and all. Its branch stays.</p>${WT_INFO}
      <div class="buttons"><button class="btn" value="no">Cancel</button><button class="btn danger" value="yes">Remove worktree</button></div></form>`);
    fillWorktreeInfo(dlg.querySelector('form'), pid, path);
    whenClosed(v => resolve(v === 'yes' ? { discard: !!dlg.querySelector('[name=discard]')?.checked } : null));
  });
  if (!ok) return;
  await act(api('POST', `/api/projects/${pid}/worktrees/remove`, { path, close: true, discard: ok.discard }), r => removedText(r).replace(/^./, c => c.toUpperCase()));
  loadWorktrees(pid, true);
}

// The repo's worktrees, on its main clone's page: every one git knows, its branch, its project,
// what runs in it and its size once measured (du is slow on a build tree, so on request). Remove
// for one without a project; a project's goes with Delete project. Prune for folders already gone.
const wtLists = new Map();  // project id → { at, count, items, error, loading, measuring }

function loadWorktrees(pid, force = false) {
  const w = wtLists.get(pid) || {};
  wtLists.set(pid, w);
  if (w.loading || (!force && w.at && Date.now() - w.at < 30000 && w.count === proj(pid)?.worktrees)) return;
  w.loading = true;
  api('GET', `/api/projects/${pid}/worktrees`).then(items => { w.items = items; w.error = ''; }, e => { w.error = e.message; })
    .finally(() => { w.loading = false; w.at = Date.now(); w.count = proj(pid)?.worktrees; render(); });
}

async function measureWorktrees(pid) {
  const w = wtLists.get(pid);
  if (!w?.items || w.measuring) return;
  for (const e of w.items.filter(x => x.exists)) {
    w.measuring = e.path;
    render();
    const r = await api('GET', `/api/projects/${pid}/worktrees/size?path=${encodeURIComponent(e.path)}`).catch(err => { toast(err.message, true); return null; });
    for (const x of wtLists.get(pid)?.items || []) if (x.path === e.path && r) x.size = r.size;
  }
  w.measuring = '';
  render();
}

function worktreesCard(p) {
  if (!p.repo || p.worktree_of || !p.worktrees) return '';
  loadWorktrees(p.id);
  const w = wtLists.get(p.id) || {}, items = w.items || [], host = hostOf(p);
  const sized = items.filter(e => e.exists && e.size != null);
  const total = sized.reduce((a, e) => a + e.size, 0);
  const gone = items.filter(e => !e.exists || e.prunable).length;
  const rows = items.map(e => {
    const q = proj(e.project);
    const size = !e.exists ? '<span class="muted">folder gone</span>' : w.measuring === e.path ? '<span class="muted">measuring…</span>'
      : e.size != null ? esc(fmtBytes(e.size)) : '<span class="muted">not measured</span>';
    const remove = !e.exists ? ''
      : q ? `<button type="button" class="btn small ghost" data-act="delete-project" data-pid="${esc(q.id)}" title="${esc(`Deletes ${q.name}, its project, with the worktree`)}">Remove…</button>`
      : btn('remove-worktree', 'Remove…', { pid: p.id, path: e.path }, 'small ghost');
    return `<div class="wtrow" data-key="wt-${esc(e.path)}">${q ? folderIcon(q) : `<span class="pico open wt">${WORKTREE_ICON}</span>`}
      <span class="wtb"><b>${esc(e.branch || (e.detached ? `detached at ${e.head.slice(0, 7)}` : '?'))}</b><span class="muted small" title="${esc(e.path)}">${esc(showPath(e.path, host))}</span></span>
      <span class="small wtp">${q ? `<a href="#/project/${q.id}">${esc(q.name)}</a>` : '<span class="muted">no project</span>'}${e.running ? `<span class="muted"> · ${esc(e.running)} session${e.running > 1 ? 's' : ''} in it</span>` : ''}</span>
      <span class="wtsize small">${size}</span>${remove}</div>`;
  }).join('');
  return `<div class="card" data-key="wts-${p.id}"><div class="cardhead"><b>Worktrees</b><span class="muted small">${items.length || esc(p.worktrees)}${sized.length ? ` · ${fmtBytes(total)}${sized.length < items.filter(e => e.exists).length ? ' measured so far' : ''}` : ''}</span><span class="spacer"></span>
      ${gone ? `<button type="button" class="btn small ghost" data-act="prune-worktrees" data-pid="${p.id}" title="git worktree prune: forget the worktrees whose folder is gone">Prune ${gone}</button>` : ''}
      ${items.some(e => e.exists) ? `<button type="button" class="btn small" data-act="measure-worktrees" data-pid="${p.id}" ${w.measuring ? 'disabled' : ''} title="How much space each one takes (du); a big build tree takes a while">${w.measuring ? 'Measuring…' : sized.length ? 'Measure again' : 'Measure sizes'}</button>` : ''}</div>
    ${w.error ? `<p class="note bad">${esc(w.error)}</p>` : items.length ? `<div class="wtrows">${rows}</div>` : '<p class="note">Looking…</p>'}</div>`;
}

function projectView(pid, sid = '') {
  const p = proj(pid);
  if (!p) return `<div class="page"><p class="empty">No such project. <a href="#/projects">All projects</a></p></div>`;
  const ss = sessionsOf(p);
  // The session open inside the page (wide screens): its terminal heads the main column.
  const open = wide.matches && sid ? ss.find(s => s.id === sid) : null;
  const needs = ss.filter(s => s.bucket === 'needs');
  const agents = ss.filter(s => s.agent);
  const todos = ss.flatMap(s => (s.todos || []).map(t => ({ ...t, s })));
  const gh = p.gh;
  const log = logs.get(pid)?.entries || [];
  const whoCls = { you: 'c-needs', agent: 'c-work', github: 'c-wait', mute: 'c-done' };
  const checkItems = gh?.items || [];
  const checkRow = c => `<div class="check"><span class="dot ${c.verdict === 'pass' ? 'done' : c.verdict === 'fail' ? 'needs' : 'wait'}"></span>
        <span class="n" title="${esc(c.workflow)}">${esc(c.name)}</span>
        ${c.verdict === 'fail' && /\/actions\/runs\//.test(c.url) ? btn('checklog', 'Log', { pid: p.id, url: c.url }, 'small') : ''}
        ${safeUrl(c.url) ? `<a class="small" href="${esc(safeUrl(c.url))}" target="_blank" rel="noopener">open</a>` : ''}</div>`;
  // Failing and running checks are what you look for; passing ones fold away when there are many.
  const passing = checkItems.filter(c => c.verdict === 'pass');
  const other = checkItems.filter(c => c.verdict !== 'pass');
  const fold = passing.length > 4;
  // With a session open, the head and the strip are a line each (asked for on 2026-12-21: they took
  // a third of a laptop's screen from the terminal): the PR is the head's chip, and only what
  // failed, what still runs (a count) and a build made by hand get a line of their own.
  const failing = checkItems.filter(c => c.verdict === 'fail'), pending = other.length - failing.length;
  const tally = [failing.length ? `<span class="c-bad">${failing.length} failing</span>` : '', pending ? `<span class="c-work">${pending} running</span>` : '',
    passing.length ? `<span class="c-done">${passing.length} passing</span>` : ''].filter(Boolean).join(' · ');
  const checksHtml = !checkItems.length ? '<span class="muted small">No checks reported.</span>'
    : other.map(checkRow).join('') + (fold
      ? `<details class="passing" data-key="pass-${p.id}"><summary><span class="dot done"></span> ${passing.length} passing</summary><div class="checks">${passing.map(checkRow).join('')}</div></details>`
      : passing.map(checkRow).join(''));
  // What the page watches for you is one strip at the top of the main column (asked for on
  // 2026-12-16: the right-hand column it had took the terminal's width): the PR and its
  // checks, Wake and Check now, the branch's latest build, then a line to tell the agent what to do next.
  const prRow = gh ? `<a class="wpr" href="${esc(safeUrl(gh.url))}" target="_blank" rel="noopener">PR #${esc(gh.number)}</a>
      <span class="wtitle" title="${esc(gh.title)}">${esc(gh.title)}</span>${prChip(gh, false, false)}
      <span class="muted small">checked ${clock(gh.checked)}${checkItems.length ? '' : ' · no checks reported'}</span>`
    : `<p class="note">${p.gh_error ? `GitHub: ${esc(p.gh_error)}` : p.github ? `No pull request found for ${p.pr ? `#${p.pr}` : `branch ${esc(p.branch || '?')}`} on ${esc(p.github)}.` : p.repo ? 'The folder has no GitHub remote.' : folderOf(p).path ? `It works in ${esc(folderOf(p).from.name)}'s folder, whose PR shows there. Give it a folder of its own (${wide.matches ? 'double-click' : 'tap'} the folder at the top) to follow a PR here.` : `Set its folder (${wide.matches ? 'double-click' : 'tap'} “no folder” at the top) to follow its PR and CI here.`}</p>`;
  // The branch's newest run started by hand (Run workflow, gh workflow run): only shown, with
  // no note or Wake (asked for on 2026-12-16), whether or not there is a PR.
  const b = p.build;
  const buildRow = b ? (() => {
    const [label, cls, dot] = b.verdict === 'pass' ? ['Passed', 'done', 'done']
      : b.verdict === 'cancelled' ? ['Cancelled', 'park', 'park']
      : b.verdict === 'fail' ? [{ timed_out: 'Timed out', startup_failure: 'Failed to start', action_required: 'Action required' }[b.conclusion] || 'Failed', 'bad', 'needs']
      : [{ queued: 'Queued', in_progress: 'Running' }[b.status] || 'Waiting', 'work', 'work'];
    const when = b.verdict === 'pending'
      ? `started ${clock(b.started)} · ${age(b.started)} so far`
      : `finished ${clock(b.updated)}${b.started && b.updated > b.started ? ` · took ${dur(b.updated - b.started)}` : ''}`;
    const sha = String(b.sha || '').slice(0, 7);
    const shaHtml = !sha ? '' : b.old
      ? `<span class="small c-wait" title="Built from ${esc(b.sha)}; the folder is at ${esc(b.head)}">${esc(sha)} · the folder is at ${esc(String(b.head).slice(0, 7))}</span>`
      : `<span class="muted small" title="Built from ${esc(b.sha)}${b.head ? ', the folder\'s HEAD' : ''}">${esc(sha)}</span>`;
    return `<div class="wrow wbuild" data-key="build-${p.id}"><span class="dot ${dot}"></span>
      <span class="muted small">Latest build</span>
      <a class="wpr" href="${esc(safeUrl(b.url))}" target="_blank" rel="noopener" title="${esc(b.title || b.workflow)}, run by hand on ${esc(b.branch)}">${esc(b.workflow)} #${esc(b.number)}${b.attempt > 1 ? ` (attempt ${esc(b.attempt)})` : ''}</a>
      <span class="chip ${cls}">${label}</span><span class="muted small">${when}</span>${shaHtml}
      ${b.verdict === 'fail' && /\/actions\/runs\//.test(b.url) ? btn('checklog', 'Log', { pid: p.id, url: b.url }, 'small') : ''}</div>`;
  })() : '';
  const target = agents.find(s => s.id === (tellTo.get(p.id) || draftOf(p.id)?.sid)) || agents.find(s => s.bucket !== 'needs') || agents[0];
  // On a phone the line is a bar at the bottom of the page instead (tellForm).
  const bar = target && !wide.matches ? tellForm(target, agents, true, p.id) : '';
  const tell = !target ? `<div class="tell1"><p class="note">No agent is running in this project.</p>${btn('new-session', 'Start Claude here', { project: p.id, agent: 'claude' }, 'small primary')}</div>`
    : bar ? '' : tellForm(target, agents, false, p.id);
  const wake = `<label class="switch" title="When on, an idle Claude session here gets the result typed in and carries on. You hear about it only if it then needs you."><input type="checkbox" data-change="wake" data-pid="${p.id}" ${p.wake ? 'checked' : ''}>${open ? 'Wake on CI' : 'Wake the agent when CI or review changes'}</label>`;
  const waiting = agents.filter(s => s.id !== open?.id && s.queued?.length).map(s => queuedRows(s, ss.length > 1)).join('');  // the open one's are under its terminal
  const watch = open ? `<div class="card watch" data-key="watch-${p.id}">
      <div class="wrow wline">${tell}${tally ? `<span class="small wtally" title="The pull request's checks">${tally}</span>` : ''}
        ${p.github ? wake + btn('refresh', 'Check now', { pid: p.id }, 'small ghost') : ''}</div>
      ${p.gh_error ? `<p class="note">GitHub: ${esc(p.gh_error)}</p>` : ''}
      ${failing.length ? `<div class="checks wchecks">${failing.map(checkRow).join('')}</div>` : ''}
      ${buildRow}${waiting}</div>`
    : `<div class="card watch" data-key="watch-${p.id}">
      <div class="wrow">${prRow}
        ${wake}
        ${btn('refresh', 'Check now', { pid: p.id }, 'small ghost')}</div>
      ${gh && checkItems.length ? `<div class="checks wchecks">${checksHtml}</div>` : ''}
      ${buildRow}${tell}${waiting}</div>`;
  const children = kids(p.id);
  const subs = children.length ? `<div class="card"><div class="cardhead"><b>Sub-projects</b><span class="muted small">${children.length}</span><span class="spacer"></span>${btn('new-project', 'New sub-project', { parent: p.id }, 'small')}</div>
      <div class="rows">${children.map(c => {
        const [holder, cls] = HOLDERS[c.holder] || HOLDERS.idle;
        const n = subtreeNeeds(c.id);
        return `<a class="srow" href="#/project/${c.id}" data-key="sub-${c.id}"><span class="r1">${folderIcon(c)}<span class="lbl">${esc(c.name)}</span>
          ${n ? `<b class="badge">${n}</b>` : ''}<span class="chip ${cls}">${holder}</span></span><span class="r2">${esc(c.blocker)}</span></a>`;
      }).join('')}</div></div>` : '';
  const crumbEnd = `${folderCrumb(p)}${worktreeCrumb(p)}${repoCrumb(p)}${p.branch ? ` · ${esc(p.branch)}` : ''}${alsoCrumb(p)}`;
  const [holder, holderCls] = HOLDERS[p.holder] || HOLDERS.idle;
  const stage = STAGES.findIndex(([k]) => k === p.stage);
  const head = open ? `<div class="phead slim">
      <h1>${folderIcon(p)}<a href="#/project/${p.id}" title="${esc(`${projPath(p)}: its page, with the terminal hidden`)}">${esc(p.name)}</a></h1>
      <span class="chip ${holderCls}">${holder}</span>${prChip(gh)}
      <div class="crumb">${p.host ? `@ ${esc(p.host)} · ` : ''}${crumbEnd}</div>
      <span class="pstage small muted" title="Stage ${stage + 1} of ${STAGES.length}">${track(p.stage)}${esc(STAGES[stage]?.[1] || p.stage)}</span>
      ${bringBtn(p, 'ghost small')}${btn('project-settings', 'Settings', { pid: p.id }, 'ghost small')}
    </div>` : `<div class="phead">
      <div class="crumb"><a href="#/projects">Projects</a>${p.host ? ` @ ${esc(p.host)}` : ''} / ${ancestors(p).map(x => `<a href="#/project/${x.id}">${esc(x.name)}</a> / `).join('')}${crumbEnd}</div>
      <h1>${folderIcon(p)}${esc(p.name)} <span class="chip ${holderCls}">${holder}</span>${prChip(gh)}
        <span class="spacer"></span>${!wide.matches && folderOf(p).path ? `<a class="btn ghost small" href="#/files/${p.id}">Files</a>` : ''}${bringBtn(p, 'small')}${p.repo && p.branch ? btn('new-worktree', 'New worktree', { pid: p.id }, 'ghost small') : ''}${S.docker && !p.host && folderOf(p).path ? btn('new-container', 'New container', { pid: p.id }, 'ghost small') : ''}${children.length ? '' : btn('new-project', 'New sub-project', { parent: p.id }, 'ghost small')}${btn('project-settings', 'Settings', { pid: p.id }, 'ghost small')}</h1>
      ${p.goal ? `<div class="goal">${esc(p.goal)}</div>` : ''}
      ${track(p.stage, true)}
    </div>`;
  return `<div class="page${open ? ' withterm' : ''}">
    ${head}
    <div class="cols"><div class="main">
      ${watch}
      ${open ? `<div class="card tcard" data-key="tc-${open.id}">${termPane(open, true)}</div>` : `
      ${needs.filter(s => s.id !== open?.id).map(s => `<div class="decision" data-key="d-${s.id}"><div class="label">Waiting on you · ${age(s.since)} · ${esc(s.label)}</div>${decisionView(s, true)}</div>`).join('')}
      <div class="card"><div class="cardhead"><b>Sessions</b><span class="muted small">${ss.length}</span><span class="spacer"></span>${btn('new-shell', 'New shell', { project: p.id }, 'small')}${btn('new-session', 'New session…', { project: p.id }, 'small ghost')}</div>
        ${ss.length ? `<div class="rows" data-reorder>${ss.map(s => sessionRow(s, openHref)).join('')}</div>` : '<p class="note">No sessions yet.</p>'}</div>
      ${folderOf(p).path ? changesCard(`projects/${p.id}`, workStamp(`projects/${p.id}`)) : ''}
      ${subs}
      ${worktreesCard(p)}
      ${todos.length ? `<div class="card"><div class="cardhead"><b>Plan</b><span class="muted small">kept by the agent · ${todos.filter(t => t.status === 'completed').length} of ${todos.length} done</span></div>
        <div class="log">${todos.map(t => `<div class="todo"><span class="st ${t.status === 'completed' ? 'c-done' : t.status === 'in_progress' ? 'c-needs' : 'muted'}">${t.status === 'completed' ? 'Done' : t.status === 'in_progress' ? 'Now' : 'Next'}</span><span>${esc(t.content || t.subject || '')}</span></div>`).join('')}</div></div>` : ''}
      <div class="card"><div class="cardhead"><b>What happened</b><span class="muted small">the readable version, not the scrollback</span></div>
        <div class="log">${log.length ? log.slice(0, 80).map(e => `<div class="e"><span class="t">${clock(e.t)}</span><span class="who ${whoCls[e.who] || 'muted'}">${esc(e.who === 'agent' ? 'Agent' : e.who === 'you' ? 'You' : e.who === 'github' ? 'GitHub' : 'mute')}</span>
          <span class="what">${esc(e.text)}${e.label && ss.length > 1 ? ` <small>· ${esc(e.label)}</small>` : ''}</span></div>`).join('') : '<p class="note">Nothing yet.</p>'}</div></div>`}
    </div></div></div>${bar}`;
}

// The line that tells an agent what to do next (POST …/send: typed in, or queued until its turn
// ends). On a wide screen it ends the project's strip. On a phone (asked for on 2026-12-21:
// typing into Claude Code there was very hard) it is a bar at the bottom, of the project's page
// and under an agent's terminal: outside what scrolls, so it stays above the tabs, and it is
// what the keyboard opens for. Its field is 16 px there, as iOS zooms into a smaller one.
//
// While the agent asks a question, a permission or a plan, the server refuses text: Send, which
// only got a refusal (2026-12-23, from a phone), gives way to Answer, which goes to the question.
// What is typed stays. On a phone the paperclip is at the other end from Send: beside it, taps
// meant for Send opened the photo picker (the user's iPhone, the same day).
const tellTo = new Map();  // project id -> the session picked in its line's menu
const telling = new Set();  // sessions with a message on its way: a second tap doesn't send it twice
const stopping = new Set();  // and those with a Stop on its way
const asking = s => s.state === 'needs' && !!s.need && !['attention', 'error'].includes(s.need.kind);
function tellForm(target, agents, bar, pid = '') {
  const asks = asking(target), works = target.state === 'working';
  const hint = asks ? (bar ? 'It is asking you first' : 'It is asking you something first')
    : works && bar ? 'Queued until it is done' : `Tell it what to do next${works ? ' (queued until its current step ends)' : ''}`;
  const clip = `<label class="btn small ghost attach" title="Attach a picture (or paste or drop one here)">${CLIP}<input type="file" accept="image/*" multiple data-attach="${esc(target.id)}" aria-label="Attach a picture"></label>`;
  const field = `name="text" autocomplete="off" enterkeyhint="${asks ? 'go' : 'send'}" aria-label="Tell it what to do next" placeholder="${hint}"`;
  const pick = agents.length > 1 ? `<select data-change="send-target" data-value="${esc(target.id)}" aria-label="Which session">${agents.map(s => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join('')}</select>` : '';
  const form = `<form class="tell1${bar ? ' tellbar' : ''}" data-form="send" data-sid="${esc(target.id)}" data-pid="${esc(pid)}" data-key="${bar ? 'nextbar' : 'next'}-${esc(pid || target.id)}">`;
  const send = `${asks ? btn('answer-now', 'Answer', { sid: target.id }, 'small primary') : '<button class="btn small">Send</button>'}${attachedRow(target.id)}</form>`;
  if (!bar) return `${form}
      ${pick}
      <input ${field}>
      ${clip}
      ${send}`;
  // Every part is always there, hidden or empty: one that came or went would shift the others,
  // and an update would replace the field, its text and the keyboard with it.
  return `${form}
      <div class="tdoing"${pick || (works && pid) ? '' : ' hidden'}><span class="tpick">${pick}</span><span class="tnow"${works && pid ? '' : ' hidden'}>${stopBtn(target.id, 'btn small stop')}<span>${esc(target.activity || 'Working')}</span></span></div>
      ${clip}
      <textarea rows="1" ${field}></textarea>
      ${send}`;
}

// Under a terminal on a phone, the keys its keyboard lacks (asked for on 2026-12-23). They go in as
// typed, and leave the keyboard as it is, up or down. While an agent works, Esc is Stop: the same
// key, which mute also follows up (api_session_stop).
const stopBtn = (sid, cls) => `<button type="button" class="${cls}" data-act="stop" ${attrs({ sid })} title="Stop its turn"${stopping.has(sid) ? ' disabled' : ''}>${stopping.has(sid) ? 'Stopping…' : '■ Stop'}</button>`;
const TERM_KEYS = { // name -> [label, what it is, what it types (in application cursor mode)]
  esc: ['esc', 'Escape', '\x1b'], tab: ['tab', 'Tab', '\t'], left: ['←', 'Left', '\x1b[D', '\x1bOD'], up: ['↑', 'Up', '\x1b[A', '\x1bOA'],
  down: ['↓', 'Down', '\x1b[B', '\x1bOB'], right: ['→', 'Right', '\x1b[C', '\x1bOC'], enter: ['⏎', 'Enter', '\r'], ctrlc: ['^C', 'Ctrl+C', '\x03'],
};
function keysRow(s) {
  const stop = s.agent && s.state === 'working';
  return `<div class="tkeys" role="toolbar" aria-label="Keys">${Object.entries(TERM_KEYS).map(([k, [label, name]]) => k === 'esc' && stop
    ? stopBtn(s.id, 'stop')
    : `<button type="button" data-act="term-key" ${attrs({ sid: s.id, k })} aria-label="${name}" title="${name}">${label}</button>`).join('')}</div>`;
}
// Buttons only: the agents' menu is in that row too, and opens on its mousedown.
document.addEventListener('mousedown', e => { if (e.target.closest?.('.tkeys button, .tdoing button')) e.preventDefault(); });

// What is on the line and not sent (its text, the pictures attached, the agent it is for) is kept,
// by the page it is on (a project or a session): in `drafts` as it is typed, and by the server a
// moment later, since a phone drops a page it left. A pref each (`draft.<id>`), so two browsers don't
// undo each other's. It comes back in an empty line, in any browser, for two weeks: only its age or
// its being sent ends it, since a session not there now may be on its way back (a restart).
const drafts = new Map();  // id -> { text, sid, files }, until the server has it
const tooLong = new Set();  // the ids said to be
const unheard = new Set();  // those whose Stop had no reply: what it gave back comes as their draft
const draftId = form => form.dataset.pid || form.dataset.sid;
const draftPref = id => `draft.${id.replace('@', '.')}`;  // a pref's name has no @
const DRAFT_DAYS = 14, DRAFT_MAX = 20000;  // characters: every snapshot has the drafts
const isDraft = d => !!(d?.text?.trim() || d?.files?.length);
const draftOf = id => { const d = drafts.get(id) ?? pref(draftPref(id)); return isDraft(d) ? d : null; };
function keepDraft(form, soon = true) {
  const { sid } = form.dataset;
  drafts.set(draftId(form), { text: form.elements.text.value, sid, files: attached.get(sid) || [] });
  clearTimeout(saveDrafts.timer);
  if (soon) saveDrafts.timer = setTimeout(saveDrafts, 800); else saveDrafts();
}
async function saveDrafts() {
  clearTimeout(saveDrafts.timer);
  const set = {}, going = [], oldest = nowS() - DRAFT_DAYS * 86400;
  for (const [id, d] of drafts) {
    if (d.stays) continue;  // refused, and not changed since: here until it is sent
    const k = draftPref(id);
    if (d.text.length <= DRAFT_MAX) tooLong.delete(id);
    if (d.text.length > DRAFT_MAX) {
      d.stays = true;
      if (!tooLong.has(id)) toast('Too long to keep as a draft: send it before you leave the page', true);
      tooLong.add(id);
      if (pref(k)) set[k] = null;  // not the start of it, which would come back as if it were all
    } else if (isDraft(d)) { set[k] = { ...d, t: Math.round(nowS()) }; going.push([id, d]); }
    else if (pref(k)) { set[k] = null; going.push([id, d]); }
    else drafts.delete(id);
  }
  if (!Object.keys(set).length) return;
  for (const [k, d] of Object.entries(S.prefs || {})) if (k.startsWith('draft.') && !(d?.t > oldest) && !(k in set)) set[k] = null;
  for (const [k, value] of Object.entries(set)) prefWant.set(k, { value, until: Date.now() + 15000 });
  try {
    await api('PATCH', '/api/prefs', set, JSON.stringify(set).length < 20000);
    for (const [id, d] of going) if (drafts.get(id) === d) drafts.delete(id);  // else it was typed on meanwhile
  } catch (e) {
    // Kept here, and tried again until it gets there: no word of it, the text is still on the line.
    if (e.status === 400) { for (const [, d] of going) d.stays = true; toast(`Not kept as a draft: ${e.message}`, true); }
    else { clearTimeout(saveDrafts.timer); saveDrafts.timer = setTimeout(saveDrafts, 5000); }
  }
}
// Once sent, wherever the line is by now: an update may have made it anew, from the draft. What was
// typed meanwhile stays.
function lineSent(id, text) {
  const line = $$('form.tell1 [name=text]').find(el => draftId(el.form) === id);
  if (text && line?.value.startsWith(text)) { line.value = line.value.slice(text.length).trimStart(); growLine(line); }
  if (line) keepDraft(line.form, false);
  else if ((draftOf(id)?.text ?? '') === text) { drafts.set(id, { text: '', files: [] }); saveDrafts(); }
}
// A message a Stop took out of the agent's box, back on its line, before what was typed since; when
// that isn't on screen any more, in its draft (which the server may have made of it already).
function giveBack(id, sid, { prompt = '', files = [] }) {
  const line = $$('form.tell1 [name=text]').find(el => draftId(el.form) === id);
  const add = was => was.startsWith(prompt) ? was : [prompt, was].filter(Boolean).join('\n');
  const have = attached.get(sid) || [];
  attached.set(sid, [...files.filter(f => !have.some(x => x.path === f.path)), ...have]);
  if (!line) {
    drafts.set(id, { text: add(draftOf(id)?.text || ''), sid, files: attached.get(sid) });
    saveDrafts();
    return 'Stopped: your message is kept, on the line it came from';
  }
  const was = line.value;
  if (line.form.dataset.sid !== sid) {  // another agent was picked meanwhile: it was for this one
    tellTo.set(id, sid);
    line.form.dataset.sid = sid;
  }
  setLine(line, add(was));
  keepDraft(line.form, false);
  render();  // its pictures
  return `Stopped: your message is back below${was && was !== line.value ? ', before what you were writing' : ''}`;
}
function setLine(el, text) {
  el.value = el.matches('textarea') ? text : text.replace(/\s*\n\s*/g, ' ');
  growLine(el);
}
// As tall as its text, up to what the style allows; it scrolls then.
function growLine(el) {
  if (!el.matches('textarea')) return;
  const top = el.scrollTop;
  el.style.height = 'auto';
  if (el.value) el.style.height = `${el.scrollHeight + el.offsetHeight - el.clientHeight}px`; else el.style.height = '';
  el.scrollTop = top;
}
function fillLines() {  // after a render, which takes the height off
  for (const el of $$('form.tell1 [name=text]')) {
    const id = draftId(el.form);
    if (unheard.has(id) && !drafts.has(id) && draftOf(id)?.text?.endsWith(el.value) && draftOf(id).text !== el.value) {
      unheard.delete(id);
      el.value = '';
      el._draft = false;
    }
    if (!el._draft) {
      el._draft = true;
      const { sid } = el.form.dataset, d = draftOf(id);
      if (d?.text && !el.value) setLine(el, d.text);
      if (d?.files?.length && (d.sid || sid) === sid && !attached.get(sid)?.length) {
        attached.set(sid, d.files);
        queueMicrotask(render);
      }
    }
    growLine(el);
  }
}
document.addEventListener('input', e => {
  if (!e.target.matches?.('form.tell1 [name=text]')) return;
  growLine(e.target);
  keepDraft(e.target.form);
});
document.addEventListener('visibilitychange', () => { if (document.hidden) saveDrafts(); });
addEventListener('pagehide', saveDrafts);

// ----- files given to a session (asked for on 2026-12-21): a screenshot pasted or dropped on its
// terminal has its path typed there, which Claude Code takes as an image; on the line above, it is
// attached, and its path goes with the message. The browser's clipboard is not the one of the
// computer Claude runs on, so Claude's own Ctrl+V finds nothing.
const CLIP = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m21 11-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.6-8.6a3.7 3.7 0 0 1 5.2 5.2l-8.6 8.6a1.8 1.8 0 0 1-2.6-2.6l7.9-7.9"/></svg>';
const attached = new Map();  // session id -> [{ name, path }], for its next message

function attachedRow(sid) {
  const files = attached.get(sid);
  return files?.length ? `<div class="attached">${files.map((f, i) => `<span class="chip park">${esc(f.name)}<button type="button" data-act="detach" ${attrs({ sid, i })} aria-label="${esc(`Remove ${f.name}`)}" title="Remove">×</button></span>`).join('')}</div>` : '';
}

const keepFile = (sid, file, typed) => api('POST', `/api/sessions/${sid}/files?name=${encodeURIComponent(file.name || 'file')}${typed ? '&type=1' : ''}`, file);

// Onto a terminal: kept, and its path typed there.
async function giveFiles(sid, files) {
  for (const file of files) {
    toast(`Sending ${file.name || 'the file'}…`);
    if (!await act(keepFile(sid, file, true), () => `${file.name || 'The file'} is in the terminal, not sent yet`)) return;
  }
  terms.get(sid)?.term?.focus();
}

function setAttached(sid, files) {
  attached.set(sid, files);
  render();
  const form = $$('form.tell1').find(f => f.dataset.sid === sid && f.elements.text);
  if (form) keepDraft(form);
}

// Onto the line that tells an agent what to do next: part of the message once it is sent.
async function attachFiles(sid, files) {
  for (const file of files) {
    toast(`Attaching ${file.name || 'the file'}…`);
    const r = await act(keepFile(sid, file, false), () => 'Attached: it goes with your message');
    if (!r) return;
    setAttached(sid, [...(attached.get(sid) || []), { name: file.name || r.name, path: r.path }]);
  }
}

const giveTo = (el, files) => {
  const form = el?.closest?.('form.tell1'), slot = el?.closest?.('.tslot');
  if (form) attachFiles(form.dataset.sid, files); else if (slot) giveFiles(slot.dataset.sid, files);
  return !!(form || slot);
};

// Before xterm's own paste, which only knows text. Text wins when the clipboard has both (cells
// copied from a spreadsheet come with their picture).
document.addEventListener('paste', e => {
  const files = [...(e.clipboardData?.files || [])];
  if (!files.length || e.clipboardData.getData('text/plain') || !giveTo(e.target, files)) return;
  e.preventDefault();
  e.stopPropagation();
}, true);

// A file dragged in from the computer. Dropped anywhere else on the page, it does nothing: the
// browser would leave mute to show it.
let fileOver = null;
const fileDrag = e => !drag && [...(e.dataTransfer?.types || [])].includes('Files');
function markFileOver(el) {
  if (el === fileOver) return;
  fileOver?.classList.remove('fileover');
  fileOver = el;
  el?.classList.add('fileover');
}
document.addEventListener('dragover', e => {
  if (!fileDrag(e)) return;
  e.preventDefault();
  const spot = e.target.closest?.('form.tell1, .tslot') || null;
  e.dataTransfer.dropEffect = spot ? 'copy' : 'none';
  markFileOver(spot);
});
document.addEventListener('dragleave', e => { if (!e.relatedTarget) markFileOver(null); });
document.addEventListener('drop', e => {
  if (!fileDrag(e)) return;
  e.preventDefault();
  markFileOver(null);
  giveTo(e.target, [...e.dataTransfer.files]);
});

// Messages waiting for an agent's turn to end, each with a way to take it back.
function queuedRows(s, named = false) {
  return (s.queued || []).map((text, i) => `<div class="qrow small" data-key="q-${s.id}-${i}"><span class="muted">Queued${named ? ` for ${esc(s.label)}` : ''}</span>
    <span class="qt" title="${esc(text)}">${esc(short(text, 300))}</span><button type="button" class="btn ghost small" data-act="unqueue" ${attrs({ sid: s.id, text })} title="Take it back: it is not sent">Take back</button></div>`).join('');
}

// ----- what changed (asked for on 2026-12-21: reviewing a turn meant a terminal): the files of a
// project's folder, or of a session's, as git sees them: not committed yet, or since the branch
// left origin's default branch; a file's diff opens under it. Read when shown, when a session
// there changes state, and at most every 20 s otherwise.
const changes = new Map();  // 'projects/<id>' or 'sessions/<id>' -> { at, stamp, data, error, busy, scope, diffs }
const DIFF_LINES = 1500;

async function loadChanges(key, stamp, force = false) {
  const c = changes.get(key) || { at: 0, diffs: new Map(), ver: 0 };
  changes.set(key, c);
  if (c.busy || (!force && c.stamp === stamp && (document.hidden || Date.now() - c.at < 20000))) return;
  c.busy = true;
  c.stamp = stamp;
  try {
    c.data = await api('GET', `/api/${key}/changes`);
    c.error = '';
    await Promise.all([...c.diffs.keys()].map(id => loadDiff(key, id)));  // the open ones follow
  } catch (e) {
    c.error = e.message;
  }
  c.at = Date.now();
  c.busy = false;
  render();
}

// `id`: the scope, the path and the old path, as the row's button has them.
async function loadDiff(key, id) {
  const c = changes.get(key), [scope, path, old] = JSON.parse(id);
  const was = c.diffs.get(id);
  let now;
  try {
    now = await api('GET', `/api/${key}/changes/diff?${new URLSearchParams({ scope, path, old })}`);
  } catch (e) {
    now = { diff: '', error: e.message };
  }
  if (!c.diffs.has(id)) return;  // closed meanwhile
  if (!was || was.diff !== now.diff || was.error !== now.error) c.diffs.set(id, { ...now, ver: ++c.ver });
}

const CHANGE_NAMES = { M: 'Changed', A: 'Added', D: 'Deleted', R: 'Renamed', C: 'Copied', T: 'Type changed', U: 'In conflict', '?': 'New, not in git yet' };
const plusMinus = f => f.binary ? '<span class="muted">binary</span>' : `<span class="c-done">+${esc(f.adds)}</span> <span class="c-bad">−${esc(f.dels)}</span>`;

function changesCard(key, stamp) {
  loadChanges(key, stamp);
  const c = changes.get(key), d = c.data;
  if (!d) return c.error ? `<div class="card" data-key="chg-${key}"><div class="cardhead"><b>Changes</b></div><p class="note bad">${esc(c.error)}</p></div>` : '';
  if (!d.repo) return '';
  const scope = d.branch && (c.scope || (d.work.count ? 'work' : 'branch')) === 'branch' ? 'branch' : 'work';
  const part = d[scope];
  const tab = (to, label) => `<button type="button" class="btn small${scope === to ? ' on' : ' ghost'}" aria-pressed="${scope === to}" data-act="changes-scope" ${attrs({ key, to })}>${esc(label)}</button>`;
  const rows = part.files.map(f => {
    const id = JSON.stringify([scope, f.path, f.old]), open = c.diffs.get(id);
    const cut = f.path.lastIndexOf('/') + 1;
    return `<div class="chf" data-key="chf-${esc(id)}"><button type="button" class="chrow" data-act="diff" ${attrs({ key, id })} aria-expanded="${!!open}" title="${esc(`${CHANGE_NAMES[f.status] || f.status}: ${f.old ? `${f.old} → ` : ''}${f.path}`)}">
        <span class="chs s-${f.status === '?' ? 'A' : esc(f.status)}">${f.status === '?' ? 'A' : esc(f.status)}</span><span class="chn"><span class="muted">${esc(f.path.slice(0, cut))}</span>${esc(f.path.slice(cut))}</span><span class="small chc">${plusMinus(f)}</span></button>
      ${open && f.status !== 'D' ? `<a class="chopen small" href="${esc(changedHref(key, d.folder, f.path, open.diff))}">Open the file</a>` : ''}
      ${open ? `<div class="diff" data-keep data-diff data-key="diff-${open.ver}" ${attrs({ chg: key, id })}></div>` : ''}</div>`;
  }).join('');
  return `<div class="card changes" data-key="chg-${key}"><div class="cardhead"><b>Changes</b><span class="small">${part.count ? `${esc(part.count)} file${part.count > 1 ? 's' : ''} ${plusMinus(part)}` : ''}</span><span class="spacer"></span>
      ${d.branch ? `<span class="btnrow">${tab('work', `Uncommitted ${d.work.count}`)}${tab('branch', `Since ${d.branch.base} ${d.branch.count}`)}</span>` : ''}
      <button type="button" class="btn small ghost" data-act="changes-refresh" ${attrs({ key })} title="Look again now">Refresh</button></div>
    ${c.error ? `<p class="note bad">${esc(c.error)}</p>` : ''}
    ${scope === 'branch' ? `<details class="chlog"><summary class="small">${esc(part.commit_count)} commit${part.commit_count > 1 ? 's' : ''}</summary>${part.commits.map(x => `<div class="small"><code>${esc(x.sha)}</code> ${esc(x.subject)} <span class="muted">${clock(x.t)}</span></div>`).join('')}${part.commit_count > part.commits.length ? `<div class="small muted">and ${part.commit_count - part.commits.length} older</div>` : ''}</details>` : ''}
    ${rows || `<p class="note">Nothing ${scope === 'work' ? 'uncommitted' : 'changed'} in its folder.</p>`}
    ${part.count > part.files.length ? `<p class="note">${part.count - part.files.length} more files are not listed.</p>` : ''}</div>`;
}

// A changed file's own page, at its first change.
function changedHref(key, top, path, diff) {
  const m = String(diff || '').match(/^@@ -\S+ \+(\d+)(?:,\d+)? @@.*\n((?: .*\n)*)/m);
  const root = rootOf(key.split('/')[1]);
  return root ? fileHref(root, `${top}/${path}`, m ? Number(m[1]) + m[2].split('\n').length - 1 : 0) : '#';
}

// The diffs just opened (or changed) are filled in after a render: it leaves them alone from then
// on (data-keep), scroll and all, however long they are.
function fillDiffs() {
  for (const el of $$('[data-diff]')) {
    if (!el.firstChild) el.innerHTML = diffHtml(changes.get(el.dataset.chg)?.diffs.get(el.dataset.id));
  }
}

function diffHtml(d) {
  if (!d) return '';
  if (d.error) return `<p class="note bad">${esc(d.error)}</p>`;
  const all = d.diff.replace(/\n$/, '').split('\n');
  const from = all.findIndex(x => x.startsWith('@@'));
  if (from < 0) {
    return `<p class="note">${/^Binary files /m.test(d.diff) ? 'A binary file: nothing to show.' : /^rename from /m.test(d.diff) ? 'Renamed; its content did not change.'
      : /^(old|new) mode /m.test(d.diff) ? 'Only its permissions changed.' : /^(new|deleted) file /m.test(d.diff) ? 'An empty file.' : 'No difference any more.'}</p>`;
  }
  let a = 0, b = 0;
  const lines = all.slice(from), shown = lines.slice(0, DIFF_LINES);
  const html = shown.map(x => {
    const hunk = x.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$/);
    if (hunk) { a = +hunk[1]; b = +hunk[2]; return `<div class="dl hunk"><i></i>${esc(hunk[3].trim()) || '⋯'}</div>`; }
    const k = x[0];
    if (k === '\\') return `<div class="dl hunk"><i></i>${esc(x.slice(2))}</div>`;
    const n = k === '-' ? a++ : k === '+' ? b++ : (a++, b++);
    return `<div class="dl${k === '+' ? ' add' : k === '-' ? ' del' : ''}"><i>${n}</i>${esc(x) || ' '}</div>`;
  }).join('');
  const more = lines.length - shown.length;
  return `<div class="dls">${html}</div>${more || d.cut ? `<p class="note">The rest is not shown${more && !d.cut ? ` (${more} lines)` : ''}: run git diff in a terminal for all of it.</p>` : ''}`;
}

// ---------------------------------------------------------------- files
// The Files view (asked for on 2026-12-22): the folder of the project on screen as a tree in the
// side panel (a page on a phone, #/files/<id>), and a file to read in the main area, at
// #/file/<project or session>/<path>/<line>. Nothing is edited here. A path a terminal shows opens
// the same way (pathLinks), and the jump list finds files by name.

const FILE_ICON = '<svg class="ico" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>';

// The folder a project's or a session's files are shown from: the project's, the one it inherits
// included (`id` is whose it is, so its sub-projects share the tree), or, with none, the
// session's own.
function rootOf(id) {
  const s = sess(id), p = proj(id) || proj(s?.project), f = folderOf(p);
  if (f.path) return { key: `projects/${f.from.id}`, id: f.from.id, path: f.path, host: hostOf(f.from), name: f.from.name };
  return s?.cwd ? { key: `sessions/${s.id}`, id: s.id, path: s.cwd, host: hostOf(s), name: s.label } : null;
}

// What the Files view shows: what is on screen; on a page of no project (the Inbox, a plugin's),
// the last one.
let lastRoot = '';
function filesRoot() {
  const onScreen = ['project', 't', 'sessions', 'files', 'file'].includes(route.name) && (proj(route.id) || sess(route.id));
  const root = onScreen ? rootOf(route.id) || (route.name === 'project' ? rootOf(route.sub) : null) : rootOf(lastRoot);
  if (onScreen) lastRoot = root?.id || '';
  return root;
}

// A file's address: named from the folder shown when it is in it, by its full path elsewhere.
function fileHref(root, path, line = 0) {
  const at = path.startsWith(`${root.path}/`) ? path.slice(root.path.length + 1) : path;
  return `#/file/${root.id}/${encodeURIComponent(at)}${Number(line) ? `/${Number(line)}` : ''}`;
}

const fileUrl = (key, what, query) => `/api/${key}/${what}?${new URLSearchParams(query)}`;
// What a turn starting or ending there changes: the time to read a folder, a file or a diff again.
const workStamp = key => {
  const [kind, id] = key.split('/');
  return (kind === 'projects' ? sessionsOf(proj(id) || { id }) : [sess(id)].filter(Boolean)).map(s => s.state + s.since).join();
};

// The folders open in each tree, kept by the server with the page's other prefs (`files.open`),
// without those of projects and sessions that are gone.
const openFolders = key => new Set(pref('files.open', {})[key] || []);
function setOpenFolders(key, open) {
  const gone = k => {
    const id = k.split('/')[1], host = hostOf(id);
    return !(k[0] === 'p' ? proj(id) : sess(id)) && (!host || !remoteHost(host) || remoteHost(host).state === 'online');
  };
  const all = Object.fromEntries(Object.entries(pref('files.open', {})).filter(([k]) => k !== key && !gone(k)));
  if (open.size) all[key] = [...open].slice(-300);
  setPref('files.open', all);
}
const above = path => path.split('/').slice(0, -1).map((_, i, parts) => parts.slice(0, i + 1).join('/'));  // the folders a path is in

const trees = new Map();  // root key -> { at, stamp, busy, error, dirs: { folder: { entries, count, error } }, prefix }

async function loadTree(root, force = false) {
  const t = trees.get(root.key) || { at: 0, dirs: {}, prefix: null, folder: root.path };
  trees.set(root.key, t);
  if (t.busy) return;
  const open = openFolders(root.key), stamp = workStamp(root.key), old = Date.now() - t.at;
  const want = ['', ...[...open].filter(d => above(d).every(x => open.has(x)))];
  const fresh = t.stamp === stamp && t.folder === root.path && (document.hidden || old < 20000);
  if (!force && ((t.error && old < 5000) || (fresh && want.every(d => t.dirs[d])))) return;
  t.busy = true;
  t.stamp = stamp;
  t.folder = root.path;
  // As many at a time as an address holds.
  const parts = [[]];
  let size = 0;
  for (const d of want) {
    const n = encodeURIComponent(JSON.stringify(d)).length + 3;
    if (size + n > 5000 || parts.at(-1).length === 200) { parts.push([]); size = 0; }
    parts.at(-1).push(d);
    size += n;
  }
  try {
    const got = await Promise.all(parts.map(p => api('GET', fileUrl(root.key, 'tree', { folders: JSON.stringify(p) }))));
    t.dirs = Object.assign({}, ...got.map(r => r.dirs));
    t.prefix = got[0].prefix;
    t.error = '';
  } catch (e) {
    t.error = e.message;
  }
  t.at = Date.now();
  t.busy = false;
  render();
}

// What git says changed, by path in this tree, and the folders that hold some of it.
function treeChanges(root, prefix) {
  const files = new Map(), dirs = new Set(), d = changes.get(root.key)?.data;
  if (d?.repo && prefix != null) {
    for (const f of d.work.files) {
      if (!f.path.startsWith(prefix)) continue;
      const path = f.path.slice(prefix.length);
      files.set(path, f.status);
      above(path).forEach(x => dirs.add(x));
    }
  }
  return { files, dirs };
}

function filesView() {
  const root = filesRoot();
  const ib = (act, title, icon) => `<button type="button" class="ib" data-act="${act}" title="${esc(title)}" aria-label="${esc(title)}"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icon}</svg></button>`;
  const back = !wide.matches && root ? `<a class="btn ghost small" href="${proj(route.id) ? `#/project/${route.id}` : `#/t/${route.id}`}">← ${esc(short((proj(route.id) || {}).name || sess(route.id)?.label || 'Back', 24))}</a>` : '';
  const head = `<div class="sidehead">${back || '<span>Files</span>'}<span class="spacer"></span>${root ? ib('jump', `Find a file by name (${isMac ? '⌘' : 'Ctrl'} K)`, '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>')
    + ib('files-refresh', 'Look again now', '<path d="M20 12a8 8 0 1 1-2.3-5.7L20 8.6"/><path d="M20 4v4.6h-4.6"/>')
    + ib('files-fold-all', 'Fold all folders', '<path d="m7 20 5-5 5 5M7 4l5 5 5-5"/>') : ''}</div>`;
  if (!root) {
    const p = route.name === 'project' && proj(route.id);
    return `<div class="tree files" data-key="files">${head}<p class="empty">${p ? `${esc(p.name)} has no folder yet: give it one at the top of its page.` : 'Open a project to see its files here.'}</p></div>`;
  }
  loadTree(root);
  loadChanges(root.key, workStamp(root.key));
  const t = trees.get(root.key), open = openFolders(root.key), changed = treeChanges(root, t.prefix);
  const here = route.name === 'file' && rootOf(route.id)?.key === root.key ? route.sub : '';
  const rows = (folder, depth) => {
    const d = t.dirs[folder];
    const note = text => `<p class="empty small" style="--d:${depth}" data-key="fn-${esc(folder)}">${esc(text)}</p>`;
    if (!d) return t.error ? '' : note('Reading…');
    if (d.error) return note(d.error);
    return d.entries.map(e => {
      const path = folder ? `${folder}/${e.name}` : e.name;
      const cls = `${e.ignored ? ' ignored' : ''}${e.link ? ' link' : ''}`;
      if (e.dir) {
        const on = open.has(path);
        return `<div class="trow dir${cls}${changed.dirs.has(path) ? ' changed' : ''}" style="--d:${depth}" data-act="files-fold" data-path="${esc(path)}" data-key="fd-${esc(path)}" title="${esc(path)}">
          <button type="button" class="tw" data-act="files-fold" data-path="${esc(path)}" aria-expanded="${on}" aria-label="${on ? 'Fold' : 'Unfold'} ${esc(e.name)}">${CHEVRON}</button>
          <span class="tl"><span class="pico ${on ? 'open' : 'closed'}">${FOLDER_ICON}</span><span class="nm">${esc(e.name)}</span></span></div>${on ? rows(path, depth + 1) : ''}`;
      }
      const st = changed.files.get(path), name = CHANGE_NAMES[st] || '';
      return `<div class="trow file${cls}${here === path ? ' sel' : ''}${st ? ` s-${st === '?' ? 'A' : esc(st)}` : ''}" style="--d:${depth}" data-key="ff-${esc(path)}">
        <span class="tw"></span><a class="tl" href="${esc(fileHref(root, path))}" draggable="false" title="${esc(`${path}${name ? ` · ${name}` : ''}${e.ignored ? ' · ignored by git' : ''}`)}">${FILE_ICON}<span class="nm">${esc(e.name)}</span></a>
        ${st ? `<span class="fst" aria-label="${esc(name)}">${st === '?' ? 'A' : esc(st)}</span>` : ''}</div>`;
    }).join('') + (d.count > d.entries.length ? note(`${d.count - d.entries.length} more are not listed`) : d.entries.length ? '' : note('Empty'));
  };
  return `<div class="tree files" data-key="files" aria-label="Files">${head}
    <div class="tsec" title="${esc(root.path)}"><b class="hn">${esc(showPath(root.path, root.host))}</b>${root.host ? `<span>@ ${esc(root.host)}</span>` : ''}</div>
    ${t.error ? `<p class="empty note bad">${esc(t.error)}</p>` : ''}${rows('', 0)}</div>`;
}

// A file opened from elsewhere (a terminal, the jump list) shows in the tree: its folders unfold,
// once, and its row scrolls into view.
let revealed = '';
function revealFile() {
  if (route.name !== 'file') { revealed = ''; return; }
  const root = rootOf(route.id), at = `${route.id}/${route.sub}`;
  if (!root || revealed === at || !wide.matches || side !== 'files' || panelHidden() || route.sub.startsWith('/') || route.sub.startsWith('~')) return;
  const open = openFolders(root.key), missing = above(route.sub).filter(d => !open.has(d));
  if (missing.length) {
    missing.forEach(d => open.add(d));
    setOpenFolders(root.key, open);
    loadTree(root);
    render();
  }
  const row = $('#side .trow.file.sel');
  row?.scrollIntoView({ block: 'nearest' });
  if (row || trees.get(root.key)?.dirs[above(route.sub).at(-1) || '']) revealed = at;  // listed, with it or not: its folders can be folded again
}

// ----- one file

const fileViews = new Map();  // '<key>|<path>' -> { at, stamp, data, error, busy, ver, html }

async function loadFile(key, path) {
  const id = `${key}|${path}`, f = fileViews.get(id) || { at: 0, ver: 0 }, stamp = workStamp(key);
  fileViews.delete(id);
  fileViews.set(id, f);  // the last one looked at is the last one dropped
  while (fileViews.size > 12) fileViews.delete(fileViews.keys().next().value);
  if (f.busy || (f.at && f.stamp === stamp && (document.hidden || Date.now() - f.at < 4000))) return;
  f.busy = true;
  f.stamp = stamp;
  const was = f.error;
  let news = true;
  try {
    const r = await api('GET', fileUrl(key, 'file', { path, known: f.data?.stamp || '' }));
    f.error = '';
    if (r.same) news = !!was;
    else Object.assign(f, { data: r, html: '', ver: f.ver + 1 });
  } catch (e) {
    f.error = e.message;
    news = f.error !== was;
  }
  f.at = Date.now();
  f.busy = false;
  if (news) render();
}

// Where ← and Escape go back to: the page the file was opened from.
let fileFrom = '';
function fileBack(id) {
  const [name, , sub] = fileFrom.replace(/^#\/?/, '').split('/');
  if (fileFrom) return { href: fileFrom, label: name === 't' || sub ? 'Terminal' : { files: 'Files', project: 'Project', inbox: 'Inbox' }[name] || 'Back' };
  if (!wide.matches) return { href: `#/files/${id}`, label: 'Files' };
  return proj(id) ? { href: `#/project/${id}`, label: 'Project' } : { href: `#/t/${id}`, label: 'Terminal' };
}

function fileView(id, path) {
  if (!proj(id) && !sess(id)) return '<div class="page"><p class="empty">Its project or session is gone. <a href="#/projects">All projects</a></p></div>';
  const key = `${proj(id) ? 'projects' : 'sessions'}/${id}`, host = hostOf(id);
  loadFile(key, path);
  const f = fileViews.get(`${key}|${path}`), d = f.data, back = fileBack(id);
  const shown = /^[/~]/.test(path) ? showPath(path, host) : path, cut = shown.lastIndexOf('/') + 1;
  const lines = d?.text != null ? d.text.split('\n').length - (d.text.endsWith('\n') ? 1 : 0) : 0;
  const facts = d ? [d.text != null && !d.cut ? `${lines} line${lines === 1 ? '' : 's'}` : '', fmtSize(d.size), `changed ${clock(d.mtime)}`].filter(Boolean).join(' · ') : '';
  return `<div class="fview"><div class="fhead">
      <a class="btn ghost small" href="${esc(back.href)}" title="Escape">← ${back.label}</a>
      <span class="fname" title="${esc(d?.path || path)}"><span class="muted">${esc(shown.slice(0, cut))}</span><b>${esc(shown.slice(cut))}</b></span>
      <span class="muted small ffacts">${host ? `@ ${esc(host)} · ` : ''}${esc(facts)}</span><span class="spacer"></span>
      ${d ? `${btn('copy', 'Copy path', { text: d.path, done: 'Path copied' }, 'small ghost')}<a class="btn small ghost" href="${esc(fileUrl(key, 'file/raw', { path, download: 1 }))}" download>Download</a>` : ''}</div>
    ${f.error ? `<p class="note bad fnote">${esc(f.error)}</p>` : d ? '' : '<p class="note fnote">Reading…</p>'}
    ${d && !f.error ? `<div class="fbody" tabindex="0" data-keep data-file="${esc(`${key}|${path}`)}" data-key="fb-${esc(`${key}|${path}`)}"></div>` : ''}</div>`;
}

const fmtSize = n => (n < 1000 ? `${n} B` : fmtBytes(n));

// Its lines are filled in after a render, which leaves them alone from then on (data-keep): the
// scroll and a selection last until the file itself changes.
function fillFile() {
  const el = view.querySelector('[data-file]'), f = el && fileViews.get(el.dataset.file);
  if (!f?.data) return;
  if (el._ver !== f.ver) {
    const first = el._ver === undefined;
    el.innerHTML = f.html ||= fileHtml(f.data, el.dataset.file);
    el._ver = f.ver;
    el._line = first ? undefined : 0;  // marked again, without moving
    if (first && !dlg.open && !document.activeElement?.closest('input, textarea, select')) el.focus({ preventScroll: true });
  }
  if (el._line === route.line) return;
  const move = el._line !== 0;
  el._line = route.line;
  el.querySelector('.fl.on')?.classList.remove('on');
  if (!Number(route.line)) return;
  const all = el.querySelectorAll('.fl'), row = all[Math.min(Number(route.line), all.length) - 1];
  row?.classList.add('on');
  if (move) row?.scrollIntoView({ block: 'center', inline: 'nearest' });
}

const FILE_COLOR_MAX = 512 * 1024;  // characters; past this, a file shows without colours

function fileHtml(d, id) {
  const [key, path] = [id.slice(0, id.indexOf('|')), id.slice(id.indexOf('|') + 1)];
  const picture = d.image ? `<div class="fpic"><img src="${esc(fileUrl(key, 'file/raw', { path, v: d.stamp }))}" alt="${esc(path)}"></div>` : '';
  if (d.text == null) return picture || '<p class="note fnote">A binary file: nothing to show. Download gives it to you.</p>';
  if (!d.text) return `${picture}<p class="note fnote">An empty file.</p>`;
  const text = d.text.replace(/\r\n?/g, '\n').replace(/\n$/, ''), lang = fileLang(d.path, text);
  let html = '';
  if (lang && text.length <= FILE_COLOR_MAX) {
    if (window.hljs) {
      try { html = hljs.highlight(text, { language: lang, ignoreIllegals: true }).value; } catch (e) { console.error('mute: colours:', e); }
    } else loadHighlighter();
  }
  const rows = (html ? colouredLines(html) : esc(text).split('\n')).map((x, i) => `<div class="fl" data-n="${i + 1}">${x}</div>`).join('');
  const more = d.cut ? `<p class="note fnote">The rest is not shown (${fmtSize(d.size)} in all): Download gives you the whole file.</p>` : '';
  return `${picture}<div class="fls">${rows}</div>${more}`;
}

// highlight.js's spans can cover several lines: each line closes and opens again those it is in.
function colouredLines(html) {
  const open = [];
  return html.split('\n').map(line => {
    const before = open.join('');
    for (const [tag] of line.matchAll(/<span [^>]*>|<\/span>/g)) if (tag[1] === '/') open.pop(); else open.push(tag);
    return before + line + '</span>'.repeat(open.length);
  });
}

// Loaded the first time a file is opened.
let highlighter = null;
function loadHighlighter() {
  highlighter ||= new Promise((resolve, reject) => {
    document.head.append(Object.assign(document.createElement('script'), { src: '/static/vendor/highlight.js', onload: resolve, onerror: reject }));
  }).then(() => {
    for (const f of fileViews.values()) if (f.html) Object.assign(f, { html: '', ver: f.ver + 1 });
    fillFile();
  }, () => { highlighter = null; });
}

// highlight.js's name for a file's language, from its name or its #! line; '' for plain text.
const LANGS = { cfg: 'ini', conf: 'ini', service: 'ini', timer: 'ini', socket: 'ini', desktop: 'ini', editorconfig: 'ini', gitconfig: 'ini', plist: 'xml', jsonl: 'json', webmanifest: 'json',
  env: 'bash', bashrc: 'bash', bash_profile: 'bash', profile: 'bash', zshrc: 'bash', mjs: 'javascript', cjs: 'javascript', mts: 'typescript', cts: 'typescript', pyi: 'python', txt: '', log: '', lock: '' };
const LANG_NAMES = { makefile: 'makefile', gnumakefile: 'makefile', dockerfile: 'dockerfile', containerfile: 'dockerfile', 'cmakelists.txt': 'cmake', 'cargo.lock': 'ini', 'uv.lock': 'ini', 'poetry.lock': 'ini', 'nginx.conf': 'nginx' };
function fileLang(path, text) {
  const name = path.split('/').pop().toLowerCase(), ext = name.includes('.') ? name.split('.').pop() : '';
  const lang = LANG_NAMES[name] ?? LANGS[ext] ?? (ext && /^[\w+-]+$/.test(ext) ? ext : name.startsWith('dockerfile') ? 'dockerfile' : '');
  if (lang) return window.hljs && !hljs.getLanguage(lang) ? '' : lang;
  const bang = text.startsWith('#!') ? text.slice(0, 200).split('\n')[0] : '';
  return /python|\buv\b/.test(bang) ? 'python' : /\b(ba|z|da|k)?sh\b/.test(bang) ? 'bash' : /\b(node|deno|bun)\b/.test(bang) ? 'javascript' : /\bruby\b/.test(bang) ? 'ruby' : /\bperl\b/.test(bang) ? 'perl' : '';
}

// A click on a line's number puts it in the address, to come back to or to send.
document.addEventListener('click', e => {
  const row = e.target.closest?.('.fl'), body = row?.closest('.fbody');
  if (!body || String(getSelection())) return;
  const n = getComputedStyle(row, '::before');  // its number: as wide as the text size makes it
  if (e.clientX - body.getBoundingClientRect().left > parseFloat(n.width) + parseFloat(n.paddingRight)) return;
  body._line = row.dataset.n === route.line ? '' : row.dataset.n;  // it is on screen: marked, not moved
  body.querySelector('.fl.on')?.classList.remove('on');
  if (body._line) row.classList.add('on');
  history.replaceState(null, '', `#/file/${route.id}/${encodeURIComponent(route.sub)}${body._line ? `/${body._line}` : ''}`);
  route = parseRoute();
});

// ----- the paths a terminal shows: a link on those that are files there, which the server is
// asked about once the pointer is on their line. A click opens the file, at the line named after
// it (app.py:12, app.py#L12, Python's `File "app.py", line 12`); with Ctrl or ⌘, in a new tab.

const PATH_WORD = /[^\s"'`()[\]{}<>|:;,*?!#\\│┃╎…“”‘’«»]+/gu;
const PATH_LINE = /^(?::(\d+)(?::\d+)?|#L(\d+)|\((\d+)(?:,\s?\d+)?\)|["'], line (\d+))/;
const PLAIN_NAMES = /^(makefile|dockerfile|containerfile|license|readme|justfile|gemfile|procfile|vagrantfile|jenkinsfile)$/i;

// The words of the line at buffer row `y` that could be paths, and the cells they take. A line the
// terminal wrapped is read whole.
function pathWords(term, y) {
  const b = term.buffer.active, at = [];
  let from = y, to = y, text = '';
  while (from > 0 && y - from < 20 && b.getLine(from)?.isWrapped) from--;
  while (to - y < 20 && b.getLine(to + 1)?.isWrapped) to++;
  for (let r = from; r <= to; r++) {
    const line = b.getLine(r);
    for (let x = 0; line && x < Math.min(line.length, term.cols); x++) {
      const cell = line.getCell(x);
      if (!cell.getWidth()) continue;  // the second half of a wide character
      const c = cell.getChars() || ' ';
      for (let k = 0; k < c.length; k++) at.push({ x: x + 1, y: r + 1 });
      text += c;
    }
  }
  const words = [];
  for (const m of text.matchAll(PATH_WORD)) {
    const name = m[0].replace(/[.=]+$/, ''), skip = Math.max(name.lastIndexOf('=') + 1, name[0] === '@' ? 1 : 0);  // --config=app.toml, Claude's @app.js
    const word = name.slice(skip), start = m.index + skip;
    if (!/[\p{L}\p{N}]/u.test(word) || /^[\d./-]+$/.test(word) || word.length > 1000) continue;
    if (!word.includes('/') && !/\.[\p{L}\p{N}_-]+$/u.test(word) && !PLAIN_NAMES.test(word)) continue;
    if (/^\w+:\/\//.test(text.slice(Math.max(0, text.lastIndexOf(' ', start) + 1), start + 1))) continue;  // part of an address
    const line = text.slice(start + word.length).match(PATH_LINE);
    const end = start + word.length + (line && !/^["']/.test(line[0]) ? line[0].length : 0);
    words.push({ name: word, line: Number(line?.slice(1).find(Boolean) || 0), range: { start: at[start], end: at[end - 1] } });
  }
  return words.slice(0, 60);
}

// Kept for a moment only: after a cd, the same word is another file.
const pathsSeen = new Map();  // '<session>|<word>' -> { full, until }
async function knownPaths(sid, names) {
  const now = Date.now(), ask = [...new Set(names)].filter(n => !(pathsSeen.get(`${sid}|${n}`)?.until > now));
  if (ask.length) {
    if (pathsSeen.size > 3000) pathsSeen.clear();
    const { files } = await api('GET', fileUrl(`sessions/${sid}`, 'paths', { names: JSON.stringify(ask) }));
    for (const n of ask) pathsSeen.set(`${sid}|${n}`, { full: files[n] || '', until: now + 1500 });
  }
  return n => pathsSeen.get(`${sid}|${n}`)?.full || '';
}

function pathLinks(t) {
  const open = (e, full, line) => {
    const root = rootOf(t.sid);
    if (!root || t.term.hasSelection()) return;
    const href = fileHref(root, full, line);
    if (e.ctrlKey || e.metaKey) window.open(href, '_blank', 'noopener'); else go(href);
  };
  t.term.registerLinkProvider({
    provideLinks(row, done) {
      const words = pathWords(t.term, row - 1);
      if (!words.length) { done(undefined); return; }
      knownPaths(t.sid, words.map(w => w.name)).then(full => done(words.filter(w => full(w.name)).map(w => ({
        range: w.range, text: w.name, activate: e => open(e, full(w.name), w.line),
        hover: () => { t.pane.title = `Open ${showPath(full(w.name), hostOf(t.sid))}${w.line ? `, line ${w.line}` : ''}`; }, leave: () => { t.pane.title = ''; },
      }))), () => done(undefined));
    },
  });
}

async function loadLog(pid, force = false) {
  const cur = logs.get(pid) || { at: 0, entries: [], busy: false };
  logs.set(pid, cur);
  if (cur.busy || (!force && Date.now() - cur.at < 3000)) return;
  cur.busy = true;
  try {
    cur.entries = await api('GET', `/api/projects/${pid}/log`);
    cur.at = Date.now();
    if (route.name === 'project' && route.id === pid) {
      // The whole page, the session open in it included, or its terminal would go.
      area = 'view';  // render() leaves it on the side panel
      patch(view, projectView(pid, route.sub));
      fillDiffs();
      for (const sel of $$('select[data-value]')) sel.value = sel.dataset.value;
      fillLines();
    }
  } catch { /* the next update retries */ } finally {
    cur.busy = false;
  }
}

// ----- sessions (the terminal-first mode)

function termView(sid) {
  const s = sess(sid);
  if (!s) return `<div class="page"><p class="empty">This session has ended. <a href="#/projects">All projects</a></p></div>`;
  // On a phone, an agent's terminal ends with the bar that tells it what to do next (tellForm),
  // except while it asks a question, a permission or a plan: the terminal's own bar answers that.
  // Snoozed, it has none, and tellForm's Answer brings it back.
  const bar = !wide.matches && s.agent && !(asking(s) && s.bucket === 'needs') ? tellForm(s, [s], true) : '';
  return `<div class="tview">${termPane(s)}${wide.matches ? '' : keysRow(s)}${bar}</div>`;
}

function termPane(s, embedded = false) {
  const pinBtns = s.pin
    ? btn('unpin', `Back from ${s.pin.bucket}`, { sid: s.id }, 'small')
    : btn('pin-waiting', 'Waiting on…', { sid: s.id }, 'small') + btn('pin', 'Park', { sid: s.id, bucket: 'parked' }, 'small');
  const p = proj(s.project);
  const c = tint(s);
  const head = `<div class="thead${c.cls}"${c.style ? ` style="${c.style.slice(1)}"` : ''}>
    <a class="btn ghost small phone-only" href="${p ? `#/project/${esc(p.id)}` : '#/projects'}" title="${esc(p ? `Back to ${p.name}` : 'Back to the projects')}">←</a>
    ${p && !embedded ? `<a class="small muted wide-only" href="#/project/${p.id}/${s.id}" data-full="0" data-sid="${s.id}" title="Back to the project, with this terminal in it">${esc(projPath(p))}</a><span class="muted wide-only">›</span>` : ''}
    ${kindIcon(s)}<b>${esc(s.label)}</b>${chip(s)}<span class="muted small wide-only">${esc(s.agent || s.fg || 'shell')} · ${esc(showPath(s.cwd, hostOf(s)))}</span>
    <span class="spacer"></span>
    ${embedded ? '' : `<label class="small muted wide-only">Project <select data-change="move" data-sid="${s.id}" data-value="${s.project}"><option value="">None</option>${projOptions('', '', hostOf(s))}</select></label>`}
    <span class="wide-only btnrow">${pinBtns}</span>
    ${btn('rename', 'Rename', { sid: s.id }, 'small ghost wide-only')}
    ${embedded ? `<a class="btn ghost small" href="#/t/${s.id}" data-full="1" data-sid="${s.id}" title="The terminal on its own, the whole width; it opens so from everywhere until Exit full screen">Full screen</a>
      <a class="btn ghost small" href="#/project/${p.id}" title="Hide the terminal; the session keeps running">Hide</a>`
      : p ? `<a class="btn ghost small wide-only" href="#/project/${p.id}/${s.id}" data-full="0" data-sid="${s.id}" title="Back to ${esc(p.name)}'s page, with this terminal in it">Exit full screen</a>` : ''}
    ${btn('kill', 'Close', { sid: s.id }, 'small danger')}</div>`;
  let bar = '';
  if (s.bucket === 'needs') {
    const n = s.need || {};
    let buttons = '';
    if (n.kind === 'permission') {
      buttons = btn('answer', 'Allow', { sid: s.id, action: 'allow' }, 'primary') + (hasAlways(n) ? btn('answer', 'Always', { sid: s.id, action: 'always' }) : '')
        + btn('answer', 'Deny', { sid: s.id, action: 'deny' });
    } else if (n.kind === 'question') {
      const { i, q, review } = qNow(n);
      buttons = review ? btn('answer', 'Submit answers', { sid: s.id, action: 'submit', step: i }, 'primary') + btn('answer', 'Cancel', { sid: s.id, action: 'deny', step: i })
        : q?.multiSelect ? multiForm(s, n, 'qpicks')
        : (q?.options || []).map((o, j) => btn('answer', o.label, { sid: s.id, action: 'option', index: j, step: i }, j ? '' : 'primary')).join('');
    } else if (n.kind === 'plan') {
      buttons = btn('answer', 'Approve', { sid: s.id, action: 'allow' }, 'primary') + btn('answer', 'Keep planning', { sid: s.id, action: 'deny' });
    }
    const sub = n.kind === 'question' ? [qStepLabel(n), needSummary(s)].filter(Boolean).join(' · ') : needSummary(s);
    const always = n.always?.length ? `<div>Always: ${esc(n.always.join(', '))}</div>` : '';
    bar = `<div class="abar"><div class="q"><b>${esc(needTitle(n))}</b><div>${esc(sub)}</div>${always}</div>${buttons}
      ${btn('snooze', 'Snooze', { sid: s.id, minutes: 10 }, 'ghost')}${btn('next', 'Next', {}, 'ghost')}</div>`;
  }  // a finished turn shows no bar: the terminal shows it (the user asked, 2026-12-15)
  const queued = s.queued?.length ? `<div class="qbar">${queuedRows(s)}</div>` : '';
  return `${head}<div class="tslot" id="tslot" data-keep data-sid="${s.id}" data-key="slot-${s.id}"></div>${queued}${bar}`;
}

// ---------------------------------------------------------------- terminals

const terms = new Map();  // session id -> { term, fit, pane, ws, retry }
let activeTerm = null;
const isMac = /Mac/.test(navigator.platform);
const HAS_PRIMARY = /Linux|BSD/.test(navigator.platform) && !/Android/.test(navigator.userAgent);

function mountTerm(slot, sid) {
  let t = terms.get(sid);
  if (!t) {
    t = { sid, retry: 0, pane: document.createElement('div') };
    t.pane.className = 'tpane';
    terms.set(sid, t);
  }
  const fresh = t.pane.parentNode !== slot;
  if (fresh) slot.replaceChildren(t.pane);
  if (!t.term) openTerm(t);
  // On its own, the terminal takes the focus back after every update; inside a project's page
  // only when it opens, so reading the rest of the page is left alone.
  const inPage = !!slot.closest('.page');
  activeTerm = sid;
  if (!slot._ro) {
    // Once it stops changing: at each size on the way, Claude would print its screen again.
    let wait;
    const fit = () => { const x = terms.get(slot.dataset.sid); if (x?.term && x.pane.isConnected) fitTerm(x); };
    slot._ro = new ResizeObserver(() => { clearTimeout(wait); wait = setTimeout(fit, 100); });
    slot._ro.observe(slot);
  }
  requestAnimationFrame(() => {
    fitTerm(t, fresh && !document.hidden);
    if ((fresh || !inPage) && !document.activeElement?.closest('input, textarea, select, dialog, .tellbar, #settings')) {
      if (inPage) t.term.textarea?.focus({ preventScroll: true }); else t.term.focus();
    }
  });
}

// A session has one terminal, so one size, for every page that shows it: the page someone is at sets
// it (`take`: it opens, or is clicked, typed in, scrolled, come back to). Every page's xterm has the
// size the server says, which comes in its place in the output, so what a program draws is read at
// the width it was drawn for. Until 2026-12-27 each page sent its own at every update: with a laptop
// and a phone on the same session, Claude drew it all again, at one width and then the other.
function fitTerm(t, take = false) {
  let d;
  try { d = t.fit.proposeDimensions(); } catch { return; }
  if (!d || isNaN(d.cols) || isNaN(d.rows)) return;
  const cols = Math.max(20, Math.min(d.cols, 500)), rows = Math.max(5, Math.min(d.rows, 200));  // the server's bounds
  const same = cols === t.cols && rows === t.rows;
  Object.assign(t, { cols, rows });
  if (t.sized === false) t.term.resize(cols, rows);  // a mute from before: it doesn't say
  if (take) t.mine = true;
  if (take || (t.mine && !same)) sendResize(t, cols, rows);
}

for (const type of ['pointerdown', 'pointermove', 'wheel', 'keydown', 'focus', 'visibilitychange']) {
  addEventListener(type, e => {
    if (type === 'focus' && e.target !== window || type === 'pointermove' && !e.movementX && !e.movementY) return;  // the page's own doing
    const t = terms.get(activeTerm);
    if (t?.term && !t.mine && t.pane.isConnected && !document.hidden) fitTerm(t, true);
  }, { capture: true, passive: true });
}

function openTerm(t) {
  t.term = new Terminal({
    ...termLook(), macOptionIsMeta: true, scrollback: 10000,
    theme: { background: '#000000', foreground: '#D5D9DF' },
    allowProposedApi: true,  // term.unicode, for the Unicode 11 addon
  });
  t.fit = new FitAddon.FitAddon();
  t.term.loadAddon(t.fit);
  // Links, in a new tab: addresses as they are written, and the ones a program names (OSC 8, whose
  // text can say anything, so the address shows on hover). Not when the click ends a selection.
  const follow = (e, url) => { if (safeUrl(url) && !t.term.hasSelection()) window.open(url, '_blank', 'noopener'); };
  t.term.options.linkHandler = { activate: follow, hover: (e, url) => { t.pane.title = url; }, leave: () => { t.pane.title = ''; } };
  t.term.loadAddon(new WebLinksAddon.WebLinksAddon(follow));
  pathLinks(t);
  t.term.loadAddon(new Unicode11Addon.Unicode11Addon());
  t.term.unicode.activeVersion = '11';
  t.term.open(t.pane);
  t.term.attachCustomKeyEventHandler(e => termKeys(t, e) && optionSymbol(t, e));
  // xterm takes text typed without keys (an emoji picker's) only while it thinks no key is down,
  // and a key is down for it from its keydown to its keyup. A picker opened by a shortcut takes
  // the focus between the two, so the keyup never comes and the emoji was dropped. The focus
  // leaving lets go of every key. (_keyDownSeen and _keyPressHandled are xterm's own, 6.0.0.)
  t.term.textarea?.addEventListener('blur', () => {
    const core = t.term?._core;
    if (core) { core._keyDownSeen = false; core._keyPressHandled = false; }
  });
  t.term.onData(d => { if (!(t.replaying && TERM_REPLY.test(d))) sendBytes(t, new TextEncoder().encode(d)); });
  t.term.onBinary(d => sendBytes(t, Uint8Array.from(d, c => c.charCodeAt(0))));
  // Copy on select, as in webterm (the settings can turn it off): on mouseup, while the browser still counts the click.
  t.pane.addEventListener('mousedown', e => {
    if (e.button !== 0 || !pref('copySelect', true) || e.target.closest('.tfind')) return;
    document.addEventListener('mouseup', () => { if (t.term?.hasSelection()) copyText(t, t.term.getSelection()); }, { once: true });
  }, true);
  t.pane.addEventListener('pointerdown', () => markSeen(t.sid), true);  // a click in it: its turn is seen
  touchScroll(t);
  connectTerm(t);
}

// What xterm.js types by itself, answering a program's question (device attributes, a colour, a
// mode, the cursor, focus, the window): the server's TERM_REPLIES.
const TERM_REPLY = /^(?:\x1b\[[?>=]?[\d;]*[cRnt]|\x1b\[\?[\d;]*\$y|\x1b\[\?[\d;]*u|\x1b\[[IO]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1bP[\s\S]*?\x1b\\)+$/;

function connectTerm(t) {
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/term/${t.sid}?sizes=1`);
  ws.binaryType = 'arraybuffer';
  t.ws = ws;
  // The recent output is replayed first (ws_term's join): in parts, each after its size, then
  // "live". xterm.js answers the questions in it (Claude Code asks several as it starts) as if they
  // were new, typing the answers into whatever runs now: `^[[?1;2c^[]11;rgb:0000/…` showed in
  // terminals at every open, reload and restart of mute (2026-12-18). Those are dropped until
  // it has read the replay; what comes after is answered.
  const live = () => { if (t.replaying === ws) t.replaying = null; };
  ws.onopen = () => {
    t.retry = 0;
    t.term.reset();
    t.sized = null;
    t.replaying = ws;
    if (t.pane.isConnected) fitTerm(t, t.mine !== false && !document.hidden);
  };
  ws.onmessage = e => {
    if (typeof e.data !== 'string') {
      const first = t.sized === null;  // no size before it: a mute from before, all of it in one message
      if (first) { t.sized = false; if (t.pane.isConnected) fitTerm(t); }
      t.term.write(new Uint8Array(e.data), first ? live : undefined);
      return;
    }
    const m = JSON.parse(e.data);
    t.sized = true;
    if (m.type === 'live') t.term.write('', live);
    else if (m.type === 'size') {
      if ('mine' in m) t.mine = m.mine;
      t.term.write('', () => t.term?.resize(m.cols, m.rows));  // once it has read what came before
    }
  };
  ws.onclose = e => {
    if (t.ws !== ws || !terms.has(t.sid)) return;
    if (e.code === 4000) { t.term.write('\r\n\x1b[2m[session ended]\x1b[0m\r\n'); return; }
    t.term.write('\r\n\x1b[2m[disconnected, reconnecting…]\x1b[0m\r\n');
    t.retry = Math.min(t.retry + 1, 5);
    setTimeout(() => terms.has(t.sid) && connectTerm(t), 500 * t.retry);
  };
}

function disposeTerm(sid) {
  const t = terms.get(sid);
  terms.delete(sid);
  if (!t) return;
  if (t.ws) { const ws = t.ws; t.ws = null; ws.close(); }
  t.term?.dispose();
  t.pane.remove();
}

function sendBytes(t, bytes) {
  if (t.ws?.readyState === WebSocket.OPEN) t.ws.send(bytes);
}

function sendResize(t, cols, rows) {
  if (t.ws?.readyState === WebSocket.OPEN) t.ws.send(JSON.stringify({ type: 'resize', cols, rows }));
}

function copyText(t, text) {
  if (!text) return;
  const secure = navigator.clipboard && window.isSecureContext;
  if (secure) navigator.clipboard.writeText(text).catch(() => {});
  if (secure && !HAS_PRIMARY) return;
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.readOnly = !HAS_PRIMARY;
  ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none';
  document.body.appendChild(ta);
  ta.focus();
  try {
    document.execCommand('selectAll');
    if (!secure) document.execCommand('copy');
  } catch { /* nothing more to try */ }
  ta.remove();
  t.term.focus();
}

// macOptionIsMeta swallows the symbols some layouts type with Option (@ on Canadian French).
function optionSymbol(t, e) {
  if (!isMac || e.type !== 'keydown' || !e.altKey || e.ctrlKey || e.metaKey) return true;
  if (!/^[!-\/:-@[-`{-~]$/.test(e.key)) return true;
  t.term.input(e.key);
  e.preventDefault();
  return false;
}

// Keys the terminal doesn't get: copy, clear, and Alt+Shift navigation.
function termKeys(t, e) {
  if (e.type !== 'keydown') return true;
  if (e.ctrlKey && e.shiftKey && !e.altKey && e.code === 'KeyC') {
    if (t.term.hasSelection()) copyText(t, t.term.getSelection());
    e.preventDefault();
    return false;
  }
  if (e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey && e.code === 'KeyK') {
    t.term.clear();  // as in webterm; Alt+Shift+K is the jump palette here
    e.preventDefault();
    return false;
  }
  if (e.code === 'KeyF' && !e.altKey && (e.ctrlKey ? e.shiftKey && !e.metaKey : isMac && e.metaKey && !e.shiftKey)) {
    openFind(t);
    e.preventDefault();
    return false;
  }
  // In an agent, Ctrl+V pastes from this browser, a screenshot included: the program would look at
  // the clipboard of the computer it runs on. A shell keeps it (quoted insert, vim's blocks). On a
  // Mac the browser pastes with ⌘V.
  if (e.code === 'KeyV' && e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey && !isMac && sess(t.sid)?.agent) return false;
  if (!(e.altKey && e.shiftKey) || e.ctrlKey || e.metaKey) return true;
  const keys = {
    KeyI: () => go('#/inbox'), KeyP: () => sideOrGo('explorer', '#/projects'),
    KeyJ: nextNeeding, KeyK: openJump, KeyB: toggleNotes,
    KeyF: () => toggleSide(), KeyT: () => newShell(),
  };
  if (!keys[e.code]) return true;
  keys[e.code]();
  e.preventDefault();
  return false;
}

// Find in a terminal, scrollback included: from the bottom up, as what you look for just went by.
function openFind(t) {
  if (!t.search) {
    t.search = new SearchAddon.SearchAddon();
    t.term.loadAddon(t.search);
    const el = t.find = document.createElement('div');
    el.className = 'tfind';
    el.innerHTML = `<input aria-label="Find in this terminal" placeholder="Find" autocomplete="off" spellcheck="false"><span class="small muted" aria-live="polite"></span>
      <button type="button" class="btn ghost small" data-find="up" title="The one before (Enter)" aria-label="The one before">↑</button><button type="button" class="btn ghost small" data-find="down" title="The one after (Shift+Enter)" aria-label="The one after">↓</button><button type="button" class="btn ghost small" data-find="close" title="Close (Escape)" aria-label="Close">×</button>`;
    t.pane.append(el);
    const input = el.querySelector('input'), count = el.querySelector('span');
    const opts = { decorations: { matchBackground: '#4A3A10', matchOverviewRuler: '#F5B83D', activeMatchBackground: '#A06A00', activeMatchColorOverviewRuler: '#FFFFFF' } };
    const find = t.findNow = up => { if (input.value) t.search[up ? 'findPrevious' : 'findNext'](input.value, opts); };
    const close = () => { el.hidden = true; t.search.clearDecorations(); t.term.clearSelection(); t.term.focus(); };
    t.search.onDidChangeResults(({ resultIndex: i, resultCount: n }) => { count.textContent = !input.value ? '' : !n ? 'None' : i < 0 ? `${n}+` : `${i + 1} of ${n}`; });
    input.addEventListener('input', () => {
      t.term.clearSelection();  // from the bottom again, not from the match of what was typed so far
      if (input.value) find(true); else { t.search.clearDecorations(); count.textContent = ''; }
    });
    el.addEventListener('keydown', e => {
      if (e.key === 'Enter' && e.target === input) { e.preventDefault(); find(!e.shiftKey); }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
    });
    el.addEventListener('click', e => {
      const b = e.target.closest('[data-find]')?.dataset.find;
      if (b === 'close') close(); else if (b) { find(b === 'up'); input.focus(); }
    });
  }
  t.find.hidden = false;
  const input = t.find.querySelector('input'), picked = t.term.getSelection();
  if (picked && !picked.includes('\n')) input.value = picked;
  input.focus();
  input.select();
  t.term.clearSelection();
  t.findNow(true);
}

// From a terminal on a wide screen, show that side view and keep the terminal; elsewhere, go.
function sideOrGo(which, hash) {
  if (!wide.matches) { go(hash); return; }
  side = which;
  setPref('side', side);
  if (fullPage() && !sideHidden) { sidePeek = true; render(); } else setSideHidden(false);
}

// xterm.js 6 doesn't scroll on touch: turn a one-finger swipe into scrolling.
function touchScroll(t) {
  let lastY = null, acc = 0;
  t.pane.addEventListener('touchstart', e => { lastY = e.touches.length === 1 ? e.touches[0].clientY : null; acc = 0; }, { passive: true });
  t.pane.addEventListener('touchmove', e => {
    if (lastY === null || e.touches.length !== 1) return;
    const { clientX, clientY } = e.touches[0];
    acc += lastY - clientY;
    lastY = clientY;
    const screen = t.pane.querySelector('.xterm-screen');
    const rowH = screen.clientHeight / t.term.rows;
    const n = Math.trunc(acc / rowH);
    if (!n) return;
    acc -= n * rowH;
    e.preventDefault();
    if (t.term.buffer.active.type === 'normal') { t.term.scrollLines(n); return; }
    for (let i = 0; i < Math.abs(n); i++) {
      screen.dispatchEvent(new WheelEvent('wheel', { deltaY: Math.sign(n) * rowH, deltaMode: 0, clientX, clientY, bubbles: true, cancelable: true }));
    }
  }, { passive: false });
  t.pane.addEventListener('touchend', () => { lastY = null; });
}

// The next session that needs you, or else whose finished turn you haven't seen: its terminal,
// where the Explorer opens it (it went to the Inbox from a project's page until 2026-12-21). In
// the Inbox, its next item.
function nextNeeding() {
  const { decisions, review } = inbox(), items = [...decisions, ...review];
  if (!items.length) { toast('Nothing needs you.'); return; }
  const next = items[(items.findIndex(s => s.id === (route.name === 'project' ? route.sub : route.id)) + 1) % items.length];
  go(route.name === 'inbox' ? `#/inbox/${next.id}` : openHref(next));
}

// ---------------------------------------------------------------- notifications (the bell)

let notesOpen = false;

function toggleNotes() {
  if (notesOpen) closeNotes(); else openNotes();
}

function openNotes() {
  closeSettings();
  notesOpen = true;
  $('#notes').hidden = false;
  $('#bell').setAttribute('aria-expanded', 'true');
  renderNotes();
}

function closeNotes() {
  if (!notesOpen) return;
  notesOpen = false;
  $('#notes').hidden = true;
  $('#bell').setAttribute('aria-expanded', 'false');
}

function noteHref(n) {
  if (n.session && sess(n.session)) return `#/inbox/${n.session}`;
  if (n.project && proj(n.project)) return `#/project/${n.project}`;
  return '';
}

// Pushing unread notes to the phone turns off here (asked for on 2026-12-19): the server keeps it
// (`S.push.on`; PATCH /api/notifications {push}), and the bell is crossed out while it is off.
// `why` is the config ruling pushes out (push_after_minutes = 0, no push_url): then the switch
// can't be turned on, and the bell stays as it is.
const pushOff = () => !!S.push && !S.push.on && !S.push.why;

function pushSwitch() {
  const p = S.push;
  if (!p) return '';
  const after = p.after < 1 ? `${Math.round(p.after * 60)} s` : `${+p.after.toFixed(1)} min`;
  const note = p.why ? `off: ${p.why}` : p.on ? `after ${after} unread${p.quiet ? `, not ${p.quiet}` : ''}` : 'off: notes stay here';
  const tip = p.why ? `Nothing is pushed to your phone: ${p.why}`
    : p.on ? `Notes still unread after ${after} go to your phone through ntfy${p.quiet ? `, except from ${p.quiet.replace('–', ' to ')}` : ''}. Turn it off to keep them here.`
    : 'Nothing goes to your phone. Turned back on, only notes that arrive after that are pushed, not the ones here now.';
  return `<div class="npush" title="${esc(tip)}"><label class="switch"><input type="checkbox" data-change="push" ${p.on && !p.why ? 'checked' : ''} ${p.why ? 'disabled' : ''}>Push to my phone</label>
    <span class="muted small">${esc(note)}</span></div>`;
}

function renderNotes() {
  const src ={ agent: ['Agent', 'c-work'], mute: ['mute', 'c-done'], ntfy: ['ntfy', 'c-wait'], api: ['Script', 'c-park'] };
  const items = S.notes.map(n => {
    const [label, cls] = src[n.source] || [n.source, 'c-park'];
    const ext = safeUrl(n.url);
    const inner = noteHref(n);
    const s = sess(n.session);
    return `<li class="nitem${n.read ? '' : ' unread'}" data-key="n-${n.id}">
      <div class="nmeta"><span class="${cls}">${esc(label)}</span>${n.host ? `<span>@ ${esc(n.host)}</span>` : ''}${s ? `<span>${esc(s.label)}</span>` : ''}<span class="spacer"></span><span>${clock(n.t)}</span></div>
      <div class="ntitle">${esc(n.title)}</div>${n.body ? `<div class="nbody">${esc(n.body)}</div>` : ''}
      <div class="nacts">${ext ? `<a class="btn small" href="${esc(ext)}" target="_blank" rel="noopener" data-act="note-read" data-id="${n.id}">Open link</a>` : ''}
        ${inner ? `<a class="btn small" href="${inner}" data-act="note-read" data-id="${n.id}">${n.session ? 'Go to session' : 'Go to project'}</a>` : ''}
        ${n.read ? '' : btn('note-read', 'Mark read', { id: n.id }, 'small ghost')}
        ${n.pushed && !n.push_error ? '<span class="muted small">sent to ntfy</span>' : ''}</div></li>`;
  }).join('');
  patch($('#notes'), `<div class="nhead"><b>Notifications</b><span class="muted small">${S.unread} unread</span><span class="spacer"></span>
      ${btn('notes-all-read', 'Mark all read', {}, 'small ghost')}${btn('notes-clear', 'Clear read', {}, 'small ghost')}</div>
    ${pushSwitch()}
    <ul>${items || '<li class="empty">Nothing yet. Agents post here with <code>mute-notify</code>; CI and review changes and your ntfy topic land here too.</li>'}</ul>`);
}

// ---------------------------------------------------------------- settings (the gear)

// How the page looks and behaves, in a pop-up beside the gear at the bottom of the activity bar
// (asked for on 2026-12-22); on a phone, the gear is in the top bar. Kept by the server like the
// rest (`prefs`), so the same in every browser, except that wide screens and phones each have
// their own text sizes: the pop-up sets those of the screen it is on. A key is only kept while it
// isn't the default. Everything applies at once, to open terminals too (`applyLook`).
const SIZES = {  // default on a wide screen, on a phone, smallest, largest
  fontSize: [13, 11, 6, 40], codeSize: [12.5, 12, 6, 40], treeSize: [14.5, 14, 10, 24],
};
const LOOK_KEYS = ['font', 'cursor', 'cursorBlink', 'copySelect', 'wrapCode'];
const MONO = 'Menlo, "SF Mono", Monaco, "DejaVu Sans Mono", "Liberation Mono", monospace';  // --mono in app.css
const CURSORS = [['block', 'Block'], ['bar', 'Bar'], ['underline', 'Underline']];
const sizeKey = k => wide.matches ? k : `${k}.phone`;
const sizeDflt = k => SIZES[k][wide.matches ? 0 : 1];
const clampSize = (k, n) => Math.min(SIZES[k][3], Math.max(SIZES[k][2], Math.round(n * 2) / 2));
function sizeOf(k) {
  const n = Number(pref(sizeKey(k), 0));
  return n ? clampSize(k, n) : sizeDflt(k);
}
const fontName = () => String(pref('font', '')).replace(/["\\\x00-\x1f]/g, '').trim().slice(0, 60);
const monoFont = () => `${fontName() ? `"${fontName()}", ` : ''}${MONO}`;
const termLook = () => ({
  fontSize: sizeOf('fontSize'), fontFamily: monoFont(), cursorBlink: !!pref('cursorBlink', true),
  cursorStyle: CURSORS.some(([k]) => k === pref('cursor')) ? pref('cursor') : 'block',
});

let lookNow = '';
function applyLook() {
  const look = termLook(), wrap = !!pref('wrapCode', false), code = sizeOf('codeSize'), tree = sizeOf('treeSize');
  const now = JSON.stringify([look, wrap, code, tree]);
  if (now === lookNow) return;
  lookNow = now;
  // The file on screen keeps the line at its top.
  const body = view.querySelector('.fbody'), at = body?.getBoundingClientRect();
  const top = body?.scrollTop > 0 ? document.elementFromPoint(at.left + 90, at.top + 4)?.closest('.fl') : null;
  const root = document.documentElement.style;
  root.setProperty('--mono', look.fontFamily);
  root.setProperty('--code', `${code}px`);
  root.setProperty('--tree', `${tree}px`);
  document.body.classList.toggle('wrap-code', wrap);
  if (top) body.scrollTop += top.getBoundingClientRect().top - at.top;
  for (const t of terms.values()) {
    if (!t.term) continue;
    Object.assign(t.term.options, look);
    if (t.pane.isConnected) fitTerm(t);
  }
}

function setLook(k, value, dflt) {
  setPref(k, value === dflt ? null : value);
  render();
}

// The fonts to offer: those of a list that this computer has. A page can't ask which are
// installed, but text in one that isn't takes the next font's width.
const FONTS = ['Andale Mono', 'Anonymous Pro', 'Berkeley Mono', 'Cascadia Code', 'Cascadia Mono', 'Comic Mono', 'Commit Mono', 'Consolas', 'Courier New',
  'DejaVu Sans Mono', 'Fira Code', 'Fira Mono', 'FiraCode Nerd Font', 'Geist Mono', 'Hack', 'Hack Nerd Font', 'IBM Plex Mono', 'Inconsolata', 'Iosevka',
  'JetBrains Mono', 'JetBrainsMono Nerd Font', 'Liberation Mono', 'Menlo', 'MesloLGS NF', 'Monaco', 'MonoLisa', 'Noto Sans Mono', 'PT Mono', 'Roboto Mono',
  'SF Mono', 'Source Code Pro', 'Ubuntu Mono', 'Ubuntu Sans Mono', 'Victor Mono'];
function hasFont(name) {
  const c = hasFont.canvas ||= document.createElement('canvas').getContext('2d');
  const width = font => { c.font = `72px ${font}`; return c.measureText('mmmmMMWWiill10').width; };
  return ['serif', 'sans-serif'].every(other => width(`"${name}", ${other}`) !== width(other));
}
let fontsHere = null, otherFont = false;

let settingsOpen = false;

function openSettings() {
  closeNotes();
  settingsOpen = true;
  otherFont = false;
  fontsHere = FONTS.filter(hasFont);
  for (const b of $$('[data-act="settings"]')) b.setAttribute('aria-expanded', 'true');
  $('#settings').hidden = false;
  renderSettings();
  $('#settings').focus({ preventScroll: true });
}

// The focus goes back to the terminal on screen, unless a click has just put it elsewhere.
function closeSettings(refocus = false) {
  if (!settingsOpen) return;
  settingsOpen = false;
  $('#settings').hidden = true;
  $('#settings').replaceChildren();
  for (const b of $$('[data-act="settings"]')) b.setAttribute('aria-expanded', 'false');
  if (refocus && activeTerm) terms.get(activeTerm)?.term?.focus();
}

function renderSettings() {
  const row = (label, control, note = '', key = '') => `<div class="srow1"${key ? ` data-key="set-${key}"` : ''}><span>${label}${note ? `<small>${note}</small>` : ''}</span>${control}</div>`;
  const size = (k, label, note) => {
    const n = sizeOf(k), d = sizeDflt(k), what = esc(label);
    return row(what, `<span class="step">${n === d ? '' : `<button type="button" class="ib" data-act="size" data-k="${k}" data-to="${d}" title="Back to ${d}" aria-label="${what}: back to ${d}">↺</button>`}
      <button type="button" class="btn small" data-act="size" data-k="${k}" data-by="-1" aria-label="${what}: smaller" ${n <= SIZES[k][2] ? 'disabled' : ''}>−</button><input
        type="number" data-change="size" data-k="${k}" value="${n}" min="${SIZES[k][2]}" max="${SIZES[k][3]}" step="0.5" aria-label="${what}: size"><button type="button" class="btn small" data-act="size" data-k="${k}" data-by="1" aria-label="${what}: larger" ${n >= SIZES[k][3] ? 'disabled' : ''}>+</button></span>`, note, k);
  };
  const tick = (k, label, dflt, note) => row(`<label for="set-${k}">${esc(label)}</label>`, `<input type="checkbox" id="set-${k}" data-change="look" data-k="${k}" data-dflt="${dflt}" ${pref(k, dflt) ? 'checked' : ''}>`, note);
  const font = fontName(), names = [...new Set([...(font ? [font] : []), ...fontsHere])].sort((a, b) => a.localeCompare(b));
  const cursor = termLook().cursorStyle;
  const changed = LOOK_KEYS.some(k => pref(k) != null) || Object.keys(SIZES).some(k => sizeOf(k) !== sizeDflt(k));
  const el = $('#settings');
  patch(el, `<div class="nhead"><b>Settings</b><span class="muted small">the same in every browser</span><span class="spacer"></span><button type="button" class="ib" data-act="settings" title="Close (Escape)" aria-label="Close">×</button></div>
    <h3>Text size <small>${wide.matches ? 'on wide screens; a phone has its own' : 'on phones; wide screens have their own'}</small></h3>
    ${size('fontSize', 'Terminals')}
    ${size('codeSize', 'Files and diffs')}
    ${size('treeSize', wide.matches ? 'Explorer and Files' : 'Projects and Files')}
    <h3>Terminals and files</h3>
    ${row('Font', otherFont ? `<input data-key="font-other" data-change="font" value="${esc(font)}" placeholder="Its name, as installed" maxlength="60" spellcheck="false" autocomplete="off" aria-label="Font">`
      : `<select data-key="font-pick" data-change="font" data-value="${esc(font)}" aria-label="Font"><option value="">Default</option>${names.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join('')}<option value="+">Another…</option></select>`,
      font && !hasFont(font) ? 'not on this computer: the default shows' : '')}
    ${row('Cursor', `<span class="seg" role="group" aria-label="Cursor">${CURSORS.map(([k, label]) => `<button type="button" data-act="cursor" data-to="${k}" aria-pressed="${k === cursor}">${label}</button>`).join('')}</span>`)}
    ${tick('cursorBlink', 'Blinking cursor', true)}
    ${tick('copySelect', 'Copy what you select in a terminal', true)}
    ${wide.matches ? tick('wrapCode', 'Wrap long lines in files and diffs', false) : ''}
    <h3>mute</h3>
    ${pushSwitch()}
    ${row(`This computer: ${esc(myName())}`, btn('rename-here', 'Rename…', {}, 'small'))}
    <div class="sfoot">${wide.matches ? btn('help', 'Keyboard shortcuts', {}, 'small ghost') : ''}<span class="spacer"></span>${changed ? btn('look-reset', 'Back to defaults', {}, 'small') : ''}</div>`);
  // What was typed or ticked wins over the attributes just written: say it again.
  for (const i of $$('input, select', el)) {
    if (i.type === 'checkbox') i.checked = i.hasAttribute('checked');
    else if (i.dataset.value !== undefined) i.value = i.dataset.value;
    else if (i !== document.activeElement) i.value = i.getAttribute('value');
  }
}

// ---------------------------------------------------------------- dialogs

const dlg = $('#dlg');

function openDialog(html, cls = '') {
  dlg.className = cls;
  dlg.innerHTML = html;
  dlg.returnValue = '';  // Escape keeps the last value: an earlier "yes" must not answer this one
  dlg.showModal();
  dlg.querySelector('[autofocus]')?.focus();
  return dlg;
}

dlg.addEventListener('click', e => { if (e.target === dlg) dlg.close(); });  // click on the backdrop
dlg.addEventListener('close', () => { if (activeTerm && route.name !== 'inbox' && !document.activeElement?.closest('.tfind')) terms.get(activeTerm)?.term?.focus(); });

// Calls fn once this dialog closes. The close event of a dialog it replaced (dlg.close()
// then openDialog() in one go) arrives later, while this one is open: that is not its answer.
function whenClosed(fn) {
  const h = () => {
    if (dlg.open) return;
    dlg.removeEventListener('close', h);
    fn(dlg.returnValue);
  };
  dlg.addEventListener('close', h);
}

function confirmBox(title, text, ok = 'OK', danger = false) {
  return new Promise(resolve => {
    openDialog(`<form method="dialog"><h2>${esc(title)}</h2><p class="note">${esc(text)}</p>
      <div class="buttons"><button class="btn" value="no">Cancel</button><button class="btn ${danger ? 'danger' : 'primary'}" value="yes" autofocus>${esc(ok)}</button></div></form>`);
    whenClosed(v => resolve(v === 'yes'));
  });
}

function askText(title, label, value = '', placeholder = '') {
  return new Promise(resolve => {
    openDialog(`<form method="dialog"><h2>${esc(title)}</h2>
      <label class="field">${esc(label)}<input name="v" value="${esc(value)}" placeholder="${esc(placeholder)}" autocomplete="off" autofocus></label>
      <div class="buttons"><button class="btn" value="no" formnovalidate>Cancel</button><button class="btn primary" value="ok">OK</button></div></form>`);
    const input = dlg.querySelector('input');
    whenClosed(v => resolve(v === 'ok' ? input.value.trim() : null));
  });
}

// ----- one-click shells, as webterm's + button: a shell next to what is on screen. From a
// project, or a session's terminal, it starts in that folder and project; elsewhere in ~.

function here() {
  const p = ['project', 'files', 'file'].includes(route.name) && proj(route.id);
  if (p) return { project: p.id, cwd: folderOf(p).path, host: hostOf(p) };
  const s = ['t', 'sessions', 'files', 'file'].includes(route.name) && sess(route.id);
  if (s) return { project: proj(s.project) ? s.project : '', cwd: s.cwd || '', host: hostOf(s) };
  return { project: '', cwd: '', host: '' };
}

function hereText(at = here()) {
  const p = proj(at.project);
  return `in ${showPath(at.cwd || folderOf(p).path || hostFolder(at.host), at.host) || '~'}${p ? `, in ${p.name}` : ''}${at.host ? ` on ${at.host}` : ''}`;
}

let starting = false;  // one shell per click, however fast the clicks
async function newShell(at = here()) {
  if (starting) return;
  starting = true;
  try {
    const s = await act(api('POST', '/api/sessions', { project: at.project || '', cwd: at.cwd || '', ...(at.host ? { host: at.host } : {}) }));
    if (!s) return;
    learn('sessions', s);
    probeEvents();
    if (dlg.open) dlg.close();
    go(openHref(s));
  } finally {
    starting = false;
  }
}

// A Folder field (data-folders="<computer>", empty for this one) offers that computer's folders
// as it is typed, the way the shell's Tab does: those whose path starts with the text, each
// ending in / to go on into it (GET /api/folders?prefix=). Empty, it offers the home
// folder's (on a click, or ↓). ↓ ↑ pick, Enter or a click takes one, Tab takes the only one or what they
// all start with, Escape closes the list and nothing else. One list for the page, in the dialog
// when the field is in one (a modal dialog is above everything else), else in the body.
const fsug = { input: null, items: [], sel: -1, seq: 0, timer: 0, el: null };

function folderSuggest(input, wait = 90) {
  clearTimeout(fsug.timer);
  fsug.timer = setTimeout(async () => {
    const seq = ++fsug.seq, text = input.value, host = input.dataset.folders || '';
    const q = new URLSearchParams(host ? { host } : {});
    if (text.trim()) q.set('prefix', text);
    const items = await api('GET', `/api/folders${q.toString() ? `?${q}` : ''}`).catch(() => []);
    if (seq !== fsug.seq) return;
    fsug.input = input;
    fsug.items = Array.isArray(items) ? items : [];
    fsug.sel = -1;
    drawFolders();
  }, wait);
}

function drawFolders() {
  const input = fsug.input;
  if (!input?.isConnected || input.readOnly || document.activeElement !== input || !fsug.items.length) { closeFolders(); return; }
  const home = input.closest('dialog') || document.body;
  if (fsug.el?.parentNode !== home) {
    fsug.el?.remove();
    fsug.el = Object.assign(document.createElement('ul'), { className: 'fsug', id: 'fsug' });
    fsug.el.setAttribute('role', 'listbox');
    home.append(fsug.el);
  }
  fsug.el.innerHTML = fsug.items.map((f, i) => {
    const cut = f.replace(/\/$/, '').lastIndexOf('/') + 1;  // the parent part is dimmed, and cut from the left when long
    return `<li role="option" data-i="${i}" class="${i === fsug.sel ? 'on' : ''}" aria-selected="${i === fsug.sel}" title="${esc(f)}"><span class="up"><span>${esc(f.slice(0, cut))}</span></span><span class="nm">${esc(f.slice(cut))}</span></li>`;
  }).join('');
  const r = input.getBoundingClientRect(), below = innerHeight - r.bottom - 8, down = below >= 160 || below >= r.top;
  Object.assign(fsug.el.style, {
    left: `${r.left}px`, width: `${r.width}px`,
    top: down ? `${r.bottom + 2}px` : '', bottom: down ? '' : `${innerHeight - r.top + 2}px`,
    maxHeight: `${Math.min(280, (down ? below : r.top - 8))}px`,
  });
  fsug.el.querySelector('.on')?.scrollIntoView({ block: 'nearest' });
  input.setAttribute('aria-expanded', 'true');
  input.setAttribute('aria-controls', 'fsug');
}

function closeFolders() {
  clearTimeout(fsug.timer);
  fsug.seq++;
  fsug.el?.remove();
  fsug.input?.setAttribute('aria-expanded', 'false');
  Object.assign(fsug, { input: null, items: [], sel: -1, el: null });
}

function takeFolder(value) {
  const input = fsug.input;
  if (!input || value == null) return;
  input.value = value;
  input.setSelectionRange(value.length, value.length);
  input.scrollLeft = input.scrollWidth;
  folderSuggest(input, 0);  // and what is in it
}

// Keys in a Folder field; true when the list took the key. Called first by the page's
// keydown handler (in the capture phase), so Enter and Escape reach a rename box or a
// dialog only when the list leaves them.
function folderKey(e) {
  const input = e.target;
  if (!input.matches?.('input[data-folders]') || input.readOnly) return false;
  const open = fsug.input === input && fsug.el;
  const took = () => { e.preventDefault(); e.stopPropagation(); return true; };
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    if (!open) { folderSuggest(input, 0); return took(); }
    const n = fsug.items.length;
    fsug.sel = e.key === 'ArrowDown' ? (fsug.sel + 1) % n : fsug.sel <= 0 ? n - 1 : fsug.sel - 1;
    drawFolders();
    return took();
  }
  if (!open) return false;
  if (e.key === 'Escape') { closeFolders(); return took(); }
  if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229 && fsug.sel >= 0) { takeFolder(fsug.items[fsug.sel]); return took(); }
  if (e.key === 'Tab' && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey) {
    const typed = input.value, low = typed.toLowerCase();
    const fits = fsug.items.filter(f => f.toLowerCase().startsWith(low));
    let pick = fsug.sel >= 0 ? fsug.items[fsug.sel] : fits.length === 1 ? fits[0] : '';
    if (!pick && fits.length > 1) {  // what they all start with, as the shell does
      pick = fits.reduce((a, b) => { let i = 0; while (i < a.length && a[i].toLowerCase() === b[i]?.toLowerCase()) i++; return a.slice(0, i); });
      if (pick.length <= typed.length) pick = '';
    }
    if (pick) { takeFolder(pick); return took(); }
  }
  if (e.key === 'Enter') closeFolders();
  return false;
}

document.addEventListener('input', e => { if (e.target.matches?.('input[data-folders]')) folderSuggest(e.target); });
document.addEventListener('click', e => { if (e.target.matches?.('input[data-folders]') && !e.target.value.trim() && !fsug.el) folderSuggest(e.target, 0); });  // as a datalist: not on Tab
document.addEventListener('focusout', e => {
  if (e.target === fsug.input) setTimeout(() => { if (fsug.input && document.activeElement !== fsug.input) closeFolders(); }, 0);
});
document.addEventListener('mousedown', e => { if (e.target.closest?.('.fsug')) e.preventDefault(); }, true);  // the field keeps the focus
document.addEventListener('click', e => {
  const li = e.target.closest?.('.fsug li');
  if (li) { e.preventDefault(); e.stopPropagation(); takeFolder(fsug.items[+li.dataset.i]); }
}, true);
document.addEventListener('scroll', e => { if (fsug.el && !fsug.el.contains(e.target)) drawFolders(); }, true);
addEventListener('resize', () => { if (fsug.el) drawFolders(); });
dlg.addEventListener('close', closeFolders);

// The Computer field of the New session and New project dialogs, once there are others: picking
// one opens the dialog again for it, with what was typed kept.
function hostField(host) {
  const hosts = S.hosts || [];
  if (!hosts.length) return '';
  return `<label class="field">Computer<select name="host" data-rehost><option value="">${esc(myName() || 'this computer')}</option>
    ${hosts.map(h => `<option value="${esc(h.name)}" ${h.name === host ? 'selected' : ''} ${h.state === 'online' ? '' : 'disabled'}>${esc(h.name)}${h.state === 'online' ? '' : ` (${esc(h.state)})`}</option>`).join('')}</select></label>`;
}

function wireHost(reopen, keep) {
  dlg.querySelector('[data-rehost]')?.addEventListener('change', e => {
    const kept = Object.fromEntries(keep.map(k => [k, dlg.querySelector(`[name=${k}]`)?.value || '']));
    reopen({ host: e.target.value, ...kept });
  });
}

function newSessionDialog(opts = {}) {
  const p = proj(opts.project);
  const host = opts.host ?? hostOf(p);
  const agents = ['claude', 'opencode', 'codex'].filter(a => hostAgents(host).includes(a));
  const pick = opts.agent || (agents.includes('claude') ? 'claude' : '');
  openDialog(`<form data-form="new-session"><h2>New session${host ? ` on ${esc(host)}` : ''}</h2>
    ${hostField(host)}
    <label class="field">Name<input name="name" value="${esc(opts.name || '')}" placeholder="optional; it otherwise takes the terminal's title" autocomplete="off"></label>
    <label class="field">Project<select name="project">
      <option value="">None</option>${projOptions(opts.project, '', host)}
      <option value="+">New project…</option></select></label>
    <label class="field" data-show="newproj" hidden>New project's name<input name="pname" autocomplete="off"></label>
    <label class="field">Folder<input name="cwd" value="${esc(opts.cwd || folderOf(p).path)}" placeholder="${esc(hostFolder(host) || '~ (home)')} if empty" data-folders="${esc(host)}" aria-autocomplete="list" autocomplete="off" spellcheck="false"></label>
    <label class="switch" data-show="wt" hidden><input type="checkbox" name="wt"><span>In a new worktree: a branch in a folder of its own, beside the repo, with a sub-project for it</span></label>
    <label class="field" data-show="wtbranch" hidden>Branch<input name="branch" autocomplete="off" spellcheck="false" list="ns-branches" placeholder="an existing branch, or a new one"><datalist id="ns-branches"></datalist>
      <small data-wt-hint>Fetching origin’s branches…</small></label>
    <fieldset class="field" style="border:0;padding:0;margin:0"><legend style="margin-bottom:6px">Run</legend><div class="radios">
      ${agents.map(a => `<label><input type="radio" name="agent" value="${a}" ${a === pick ? 'checked' : ''}>${a[0].toUpperCase() + a.slice(1)}</label>`).join('')}
      <label><input type="radio" name="agent" value="" ${pick ? '' : 'checked'}>Just a shell</label></div></fieldset>
    <label class="field" data-show="convo" ${pick === 'claude' ? '' : 'hidden'}>Conversation<select name="resume">
      <option value="">New conversation</option><option disabled>Looking for earlier ones…</option></select>
      <small data-convo-info>Or carry on an earlier Claude conversation, in the folder it started in.</small></label>
    <label class="field"><span data-prompt-label>First prompt</span><textarea name="prompt" rows="4" placeholder="optional: what the agent should do">${esc(opts.prompt || '')}</textarea>
      <small>Claude tells mute what it does through hooks (claude --settings …), opencode through a plugin mute lends it. Neither changes your own settings.</small></label>
    <p class="lerr" data-error hidden></p>
    <div class="buttons"><button class="btn" type="button" data-act="close-dialog">Cancel</button><button class="btn primary">Start</button></div></form>`);
  const $f = name => dlg.querySelector(`[name=${name}]`);
  // In a new worktree (asked for on 2026-12-17): for a project in a git repo, as its New
  // worktree does; the branch's list and hints are the same. The folder is the worktree's then,
  // and an earlier conversation can't be carried on there (it runs in the folder it started in).
  const form = dlg.querySelector('form'), wtInfo = new Map();  // project id → its repo's branches
  const syncWt = () => {
    const wp = proj($f('project').value), can = !!(wp?.repo && wp.branch), on = can && $f('wt').checked;
    dlg.querySelector('[data-show=wt]').hidden = !can;
    dlg.querySelector('[data-show=wtbranch]').hidden = !on;
    $f('branch').required = on;
    $f('cwd').disabled = on;
    if (on && $f('resume').value) { $f('resume').value = ''; pickConversation(); }
    $f('resume').disabled = on;
    if (!on) return;
    const hint = dlg.querySelector('[data-wt-hint]');
    const say = () => { const info = wtInfo.get(wp.id); hint.textContent = worktreeHint(info, $f('branch').value, hostOf(wp));
      form.dataset.copies = info?.include?.length || 0;  // for Start's "then copying…"
      hint.classList.toggle('bad', !!info?.branches.find(b => b.name === $f('branch').value.trim())?.at); };
    $f('branch').oninput = say;
    say();
    if (!wtInfo.has(wp.id)) {
      wtInfo.set(wp.id, null);
      api('GET', `/api/projects/${wp.id}/branches`).then(r => {
        wtInfo.set(wp.id, r);
        if (!form.isConnected || $f('project').value !== wp.id) return;
        form.querySelector('#ns-branches').innerHTML = r.branches.map(b => `<option value="${esc(b.name)}">`).join('');
        say();
      }, e => { wtInfo.delete(wp.id); if (form.isConnected) hint.textContent = e.message; });
    } else if (wtInfo.get(wp.id)) {
      form.querySelector('#ns-branches').innerHTML = wtInfo.get(wp.id).branches.map(b => `<option value="${esc(b.name)}">`).join('');
    }
  };
  $f('wt').addEventListener('change', () => { syncWt(); if ($f('wt').checked) $f('branch').focus(); });
  $f('project').addEventListener('change', e => {
    dlg.querySelector('[data-show=newproj]').hidden = e.target.value !== '+';
    const folder = folderOf(proj(e.target.value)).path;
    if (folder && !$f('resume').value) $f('cwd').value = folder;
    syncWt();
  });
  syncWt();
  dlg.querySelectorAll('[name=agent]').forEach(r => r.addEventListener('change', () => {
    const claude = dlg.querySelector('[name=agent]:checked')?.value === 'claude';
    dlg.querySelector('[data-show=convo]').hidden = !claude;
    if (!claude && $f('resume').value) { $f('resume').value = ''; pickConversation(); }
  }));
  $f('resume').addEventListener('change', () => pickConversation());
  $f('prompt').focus();
  wireHost(newSessionDialog, ['name', 'prompt']);
  if (agents.includes('claude')) fillConversations(host);
}

// The New session dialog's Conversation list: Claude's recent conversations, those in the
// dialog's folder first. One still open in a terminal can't be picked.
let convos = [];
async function fillConversations(host = '') {
  const sel = dlg.querySelector('[name=resume]');
  convos = await api('GET', `/api/claude/conversations${hostQuery(host)}`).catch(() => null);
  if (!sel?.isConnected || dlg.querySelector('[name=resume]') !== sel) return;  // the dialog moved on
  if (!convos) { sel.innerHTML = '<option value="">New conversation</option><option disabled>Could not read earlier conversations</option>'; return; }
  const here = dlg.querySelector('[name=cwd]').value.trim();
  const opt = c => {
    const why = c.open === 'mute' ? ` (open in ${c.open_label})` : c.open ? ' (open in another terminal)' : c.missing ? ' (folder gone)' : '';
    return `<option value="${esc(c.id)}" ${c.open || c.missing ? 'disabled' : ''}>${esc(short(c.title || c.prompt, 60))} · ${esc(c.folder)} · ${age(c.time)}${esc(why)}</option>`;
  };
  const mine = here ? convos.filter(c => c.folder === here || c.cwd === here) : [];
  const rest = convos.filter(c => !mine.includes(c));
  sel.innerHTML = '<option value="">New conversation</option>' + (!convos.length ? '<option disabled>No earlier conversations</option>'
    : mine.length ? `<optgroup label="In ${esc(here)}">${mine.map(opt).join('')}</optgroup><optgroup label="Elsewhere">${rest.map(opt).join('')}</optgroup>`
    : rest.map(opt).join(''));
}

function pickConversation() {
  const c = convos?.find(x => x.id === dlg.querySelector('[name=resume]').value);
  const cwd = dlg.querySelector('[name=cwd]');
  const info = dlg.querySelector('[data-convo-info]');
  dlg.querySelector('[name=name]').placeholder = c ? c.title || 'optional' : "optional; it otherwise takes the terminal's title";
  dlg.querySelector('[data-prompt-label]').textContent = c ? 'Prompt to send' : 'First prompt';
  dlg.querySelector('[name=prompt]').placeholder = c ? 'optional: what it should do next' : 'optional: what the agent should do';
  if (!c) {
    if (cwd.readOnly) { cwd.readOnly = false; cwd.value = cwd.dataset.typed || ''; }
    info.textContent = 'Or carry on an earlier Claude conversation, in the folder it started in.';
    return;
  }
  if (!cwd.readOnly) cwd.dataset.typed = cwd.value;
  cwd.readOnly = true;
  cwd.value = c.folder;
  const project = dlg.querySelector('[name=project]');
  const match = S.projects.find(p => p.repo && p.repo === c.cwd && hostOf(p) === (dlg.querySelector('[name=host]')?.value || ''));
  if (!project.value && match) project.value = match.id;
  info.textContent = [c.prompt && `Last: “${short(c.prompt, 140)}”`, c.branch, c.pr?.number && `PR #${c.pr.number}`].filter(Boolean).join(' · ');
}

// The Colour field of the project dialogs; picking a custom colour selects it.
function colorField(current) {
  return `<div class="field"><span>Colour <small>on its folder in the Explorer; sub-projects without their own show it too</small></span>${swatches(current, { form: true })}</div>`;
}

function wireColorPick() {
  const pick = dlg.querySelector('[data-pick-color]');
  pick?.addEventListener('input', () => {
    const radio = dlg.querySelector('input[data-custom]');
    radio.value = pick.value;
    radio.checked = true;
    pick.closest('.sw').style.setProperty('--c', pick.value);
    pick.closest('.sw').classList.add('set');
  });
}

function newProjectDialog(opts = {}) {
  const parent = proj(opts.parent);
  const host = opts.host ?? hostOf(parent);
  openDialog(`<form data-form="new-project"><h2>${parent ? `New sub-project of ${esc(parent.name)}` : `New project${host ? ` on ${esc(host)}` : ''}`}</h2>
    ${parent ? '' : hostField(host)}
    <label class="field">Name<input name="name" value="${esc(opts.name || '')}" required autocomplete="off" autofocus></label>
    <label class="field">Inside<select name="parent"><option value="">Nothing (a top-level project)</option>${projOptions(parent?.id, '', host)}</select></label>
    ${colorField('')}
    <label class="field">Folder<input name="repo" value="${esc(parent ? '' : hostFolder(host))}" placeholder="${esc(parent ? inheritedHint(parent.id) : 'e.g. ~/src/agent-core')}" data-folders="${esc(host)}" aria-autocomplete="list" autocomplete="off" spellcheck="false">
      <small>Its branch and GitHub remote are read from here; the PR for the branch is found by itself. A sub-project can leave it empty: its sessions then start in its parent's folder, and follow it.</small></label>
    <label class="switch"><input type="checkbox" name="start" ${hostAgents(host).includes('claude') ? '' : 'disabled'}>Start Claude in the folder</label>
    <div class="buttons"><button class="btn" type="button" data-act="close-dialog">Cancel</button><button class="btn primary">Create</button></div></form>`);
  wireColorPick();
  wireInside(true, host);
  wireHost(newProjectDialog, ['name']);
}

// The Folder field follows the Inside select: a sub-project's placeholder says whose folder an
// empty one means. In a new project, a Folder still as the dialog filled it in follows too.
function wireInside(fresh, host = '') {
  const inside = dlg.querySelector('[name=parent]'), repo = dlg.querySelector('[name=repo]');
  let filled = repo.value;
  inside.addEventListener('change', () => {
    repo.placeholder = inside.value ? inheritedHint(inside.value) : fresh ? 'e.g. ~/src/agent-core' : `${hostFolder(host) || '~'} if empty`;
    if (fresh && repo.value === filled) repo.value = filled = inside.value ? '' : hostFolder(host);
  });
}

function projectSettingsDialog(pid) {
  const p = proj(pid);
  if (!p) return;
  openDialog(`<form data-form="project-settings" data-pid="${p.id}"><h2>Project settings</h2>
    <label class="field">Name<input name="name" value="${esc(p.name)}" required autocomplete="off"></label>
    ${p.goal ? `<label class="field">Goal<textarea name="goal" rows="3">${esc(p.goal)}</textarea></label>` : ''}
    <label class="field">Inside<select name="parent"><option value="">Nothing (a top-level project)</option>${projOptions(parentOf(p), p.id, hostOf(p))}</select></label>
    ${colorField(p.color)}
    <label class="field">Folder<input name="repo" value="${esc(p.repo)}" placeholder="${esc(parentOf(p) ? inheritedHint(parentOf(p)) : `${hostFolder(hostOf(p)) || '~'} if empty`)}" data-folders="${esc(hostOf(p))}" aria-autocomplete="list" autocomplete="off" spellcheck="false"></label>
    <label class="field">GitHub repo<input name="github" value="${esc(p.github_set || '')}" placeholder="${esc(p.github || 'owner/name, read from the folder when empty')}" autocomplete="off"></label>
    <label class="field">Pull request<input name="pr" value="${esc(p.pr || '')}" inputmode="numeric" placeholder="${p.gh ? `#${esc(p.gh.number)}, found from the branch` : 'found from the branch when empty'}" autocomplete="off"></label>
    <div class="buttons"><button class="btn danger" type="button" data-act="delete-project" data-pid="${p.id}">Delete project</button><span class="spacer"></span>
      <button class="btn" type="button" data-act="close-dialog">Cancel</button><button class="btn primary">Save</button></div></form>`);
  wireColorPick();
  wireInside(false, hostOf(p));
}

// ----- New worktree: a branch of the project's repo in a folder of its own, beside the main
// clone (<repo>-worktrees/<branch>), and a sub-project there (asked for on 2026-12-16, instead
// of a_, b_ and c_ copies of one repo kept by hand).

function worktreeDialog(pid) {
  const p = proj(pid);
  if (!p) return;
  const host = hostOf(p), main = p.worktree_of || p.repo;
  openDialog(`<form data-form="worktree" data-pid="${p.id}"><h2>New worktree of ${esc(showPath(main, host))}</h2>
    <p class="note">One branch in a folder of its own, beside the repo, with a project for it${p.worktree_of ? ` beside ${esc(p.name)}` : ` inside ${esc(p.name)}`}. Deleting that project can remove the folder again; the branch stays.</p>
    <label class="field">Branch<input name="branch" required autocomplete="off" spellcheck="false" list="wt-branches" placeholder="an existing branch, or a new one" autofocus><datalist id="wt-branches"></datalist>
      <small data-wt-hint>Fetching origin’s branches…</small></label>
    <label class="field">Project name<input name="name" autocomplete="off" maxlength="80" placeholder="the branch’s"></label>
    <label class="switch"><input type="checkbox" name="start" ${hostAgents(host).includes('claude') ? '' : 'disabled'}>Start Claude in it</label>
    <p class="lerr" data-error hidden></p>
    <div class="buttons"><button class="btn" type="button" data-act="close-dialog">Cancel</button><button class="btn primary">Create</button></div></form>`);
  const form = dlg.querySelector('form'), branch = form.querySelector('[name=branch]'), name = form.querySelector('[name=name]');
  const hint = form.querySelector('[data-wt-hint]');
  let info = null;
  const say = () => {
    hint.textContent = worktreeHint(info, branch.value, host);
    hint.classList.toggle('bad', !!info?.branches.find(b => b.name === branch.value.trim())?.at);
    name.placeholder = branch.value.trim() || 'the branch’s';
  };
  branch.addEventListener('input', say);
  api('GET', `/api/projects/${p.id}/branches`).then(r => {
    if (!form.isConnected) return;
    info = r;
    form.dataset.copies = r.include?.length || 0;
    form.querySelector('#wt-branches').innerHTML = r.branches.map(b => `<option value="${esc(b.name)}">`).join('');
    say();
  }, e => { if (form.isConnected) hint.textContent = e.message; });
}

// What a branch typed in New worktree will give, from the repo's branches.
function worktreeHint(info, typed, host) {
  if (!info) return 'Fetching origin’s branches…';
  const b = typed.trim();
  if (!b) return info.fetch_error ? `Not fetched from origin (its branches may be old): ${info.fetch_error}`
    : `${info.branches.length} branches to pick from; a new name makes a new branch from ${info.base}`;
  const where = showPath(`${info.root}/${b.replace(/[^\w.-]+/g, '-').replace(/^[-.]+|[-.]+$/g, '') || 'branch'}`, host);
  const x = info.branches.find(y => y.name === b);
  if (x?.at) return `Already checked out in ${showPath(x.at, host)}: git takes a branch in one folder at a time`;
  const what = x?.local ? `Your branch ${b}, in ${where}` : x?.remote ? `origin’s ${b}, tracked, in ${where}` : `A new branch from ${info.base}, in ${where}`;
  return what + copiesHint(info.include);
}

// What .worktreeinclude has a new worktree copy from the main clone (issue #1, 2026-12-18): said in
// the dialogs before, by their button while it copies (a big folder takes tens of seconds), and after.
function copiesHint(paths = []) {
  if (!paths.length) return '';
  const names = paths.slice(0, 3).join(', ') + (paths.length > 3 ? ` and ${paths.length - 3} more` : '');
  return `; then copies ${names} from the main clone (its .worktreeinclude)`;
}
// What to say once a worktree is made, in one toast (each replaces the last): origin not fetched,
// what was copied, what wasn't.
function worktreeNote(p) {
  const copied = p.copied || [], skipped = p.skipped || [];
  const done = copied.map(c => c.how === 'cloned' ? `${c.path} (cloned)` : c.path).join(', ');
  const left = skipped.map(c => `${c.path} (${c.why})`).join(', ');
  const text = [p.warning, done && `Copied from the main clone: ${done}`, left && `Not copied: ${left}`].filter(Boolean).join('. ');
  return text ? { text, bad: !!p.warning || skipped.some(c => c.why !== 'already there') } : null;
}

// ----- other computers

function addComputerDialog() {
  const dir = S.remote_dir || '.mute-remote';
  openDialog(`<form data-form="add-computer"><h2>Add a computer</h2>
    <p class="note">mute reaches it over SSH, copies itself into a folder of its own there (<code>~/${esc(dir)}</code>: mute, uv, and Claude at the version this computer runs, with your Claude settings), starts it there and shows its projects here, as “Projects @ its name”. Nothing else on it changes; removing it deletes that folder.</p>
    <label class="field">SSH host<input name="ssh" required autocomplete="off" list="ssh-hosts" placeholder="a Host from ~/.ssh/config, or user@host" autofocus><datalist id="ssh-hosts"></datalist>
      <small>A key (the agent's) is best. One that wants a password, or that ssh has no host key for yet, shows a Log in… button once added.</small></label>
    <label class="field">Name<input name="name" autocomplete="off" pattern="[a-z0-9][a-z0-9\\-]{0,30}" placeholder="its SSH host's"><small>How the Explorer calls it: a–z, 0–9 and -.</small></label>
    ${S.docker ? `<p class="note">Or a container of this computer's docker: <button type="button" class="textlink" data-act="new-container">a new container</button>, or <button type="button" class="textlink" data-act="attach-container">one that runs already</button>.</p>` : ''}
    <div class="buttons"><button class="btn" type="button" data-act="close-dialog">Cancel</button><button class="btn primary">Add</button></div></form>`);
  const ssh = dlg.querySelector('[name=ssh]'), name = dlg.querySelector('[name=name]');
  ssh.addEventListener('input', () => {
    const n = ssh.value.trim().split('@').pop().split('.')[0].toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 31);
    name.placeholder = n || "its SSH host's";
  });
  api('GET', '/api/hosts/ssh').then(hosts => {
    const list = dlg.querySelector('#ssh-hosts');
    if (list) list.innerHTML = hosts.filter(h => !(S.hosts || []).some(x => x.ssh === h)).map(h => `<option value="${esc(h)}">`).join('');
  }).catch(() => {});
}

// ----- containers: another computer, in this one's docker (asked for on 2026-12-31: "act like a
// ssh session … a remote host but within a container"). It starts empty, or with a clone of its own
// of a project's repo, whose commits come here when the person asks (bring-commits).

const boxProjects = () => S.projects.filter(p => !p.host && folderOf(p).path);
// The container a project there was made for: its name, or "" for any other project.
function boxOf(p) {
  const c = remoteHost(hostOf(p))?.container;
  return c?.made && c.folder && p.repo === c.folder ? hostOf(p) : '';
}
const bringBtn = (p, cls) => boxOf(p) ? btn('bring-commits', 'Bring commits over', { host: boxOf(p) }, cls) : '';
// The name a container gets when none is given, as the server makes it.
function boxName(text) {
  const base = text.toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 27).replace(/-+$/, '') || 'box';
  const taken = x => x === (S.host || '').toLowerCase() || x === myName().toLowerCase() || !!remoteHost(x);
  let name = base;
  for (let i = 2; taken(name); i++) name = `${base}-${i}`;
  return name;
}
const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

// The container just asked for here, whose first session opens by itself, as a new shell does,
// unless you have gone somewhere else meanwhile.
let boxWanted = null;  // { host, hash, t }
function openWanted() {
  if (!boxWanted) return;
  if (location.hash !== boxWanted.hash || !remoteHost(boxWanted.host) || dlg.open || Date.now() - boxWanted.t > 15 * 60e3) {
    if (!dlg.open) boxWanted = null;
    return;
  }
  const s = S.sessions.find(x => hostOf(x) === boxWanted.host);
  if (!s) return;
  boxWanted = null;
  go(openHref(s));
}

function containerDialog(opts = {}) {
  const all = boxProjects(), p = all.find(x => x.id === opts.pid);
  openDialog(`<form data-form="container"><h2>New container</h2>
    <p class="note">A Linux of its own on this computer, that you use as another computer: open shells, make folders and projects, start agents. It gets your Claude settings, Claude's login token and your name for git, and nothing else of yours: not your files, your SSH keys or docker.</p>
    <div class="pair"><label class="field">Name<input name="name" autocomplete="off" spellcheck="false" pattern="[a-z0-9][a-z0-9\\-]{0,30}"><small>a–z, 0–9 and -</small></label>
      <label class="field">Start with<select name="start"><option value="shell">A shell</option><option value="claude">Claude</option><option value="opencode">opencode</option><option value="">Nothing</option></select></label></div>
    <label class="field" data-box-image>Image<input name="image" autocomplete="off" spellcheck="false" list="box-images"><datalist id="box-images"></datalist>
      <small data-box-hint>Asking docker…</small></label>
    <label class="field">Ports<input name="ports" autocomplete="off" placeholder="none; e.g. 3000, or 8080:80"><small>Opened on this computer only (8080 here, 80 there)</small></label>
    <label class="field">A copy of a project's repo in it<select name="project"><option value="">None: it starts empty</option>${all.map(x => `<option value="${esc(x.id)}" ${x.id === p?.id ? 'selected' : ''}>${esc(projPath(x))}</option>`).join('')}</select>
      <small data-box-folder></small></label>
    <label class="field" data-box-branch hidden>Branch<input name="branch" autocomplete="off" spellcheck="false" list="wt-branches"><datalist id="wt-branches"></datalist>
      <small data-wt-hint></small></label>
    <label class="field" data-box-from hidden>Made from<select name="dockerfile"><option value="">An image</option></select></label>
    <label class="switch"><input type="checkbox" name="bypass"><span>Let Claude work there without asking (bypassPermissions)</span></label>
    <label class="switch" data-box-keys hidden><input type="checkbox" name="logins"><span></span></label>
    <p class="note" data-box-login hidden>Claude there will ask you to log in. To skip that in every container: run <code>claude setup-token</code> and save what it prints in <code>~/.config/mute/claude-token</code>.</p>
    <p class="lerr" data-error hidden></p>
    <div class="buttons"><button class="btn" type="button" data-act="close-dialog">Cancel</button><button class="btn primary">Create</button></div></form>`);
  const form = dlg.querySelector('form'), q = s => form.querySelector(s);
  const project = q('[name=project]'), image = q('[name=image]'), from = q('[name=dockerfile]'), branch = q('[name=branch]'), name = q('[name=name]');
  let info = null, git = null;
  const say = () => {
    const x = image.value.trim() || info?.image || '', full = /:[^/]*$/.test(x) ? x : `${x}:latest`;
    q('[data-box-image]').hidden = !!from.value;
    q('[data-box-hint]').textContent = !info ? 'Asking docker…' : info.images.includes(full) ? 'It is on this computer already.' : 'Docker downloads it first, which can take minutes.';
    name.placeholder = boxName(proj(project.value)?.name || 'box');
    q('[data-wt-hint]').textContent = info && project.value ? boxBranchHint(info, git, branch.value.trim(), name.value.trim() || name.placeholder) : '';
  };
  const load = async () => {
    const pid = project.value, mine = proj(pid), err = q('[data-error]'), here = () => form.isConnected && project.value === pid;
    info = git = null;
    err.hidden = true;
    branch.value = branch.placeholder = '';
    q('#wt-branches').innerHTML = '';
    q('[data-box-branch]').hidden = !pid;
    q('[data-box-from]').hidden = true;
    from.innerHTML = '<option value="">An image</option>';
    q('[data-box-folder]').textContent = mine ? `A clone of its own of ${showPath(folderOf(mine).path)}, at the same path. Your files stay as they are; its commits come here when you bring them over.` : '';
    say();
    try {
      const r = await api('GET', `/api/containers/info?project=${encodeURIComponent(pid)}`);
      if (!here()) return;
      info = r;
      image.placeholder = r.image;
      q('#box-images').innerHTML = r.images.map(x => `<option value="${esc(x)}">`).join('');
      q('[data-box-login]').hidden = r.login;
      q('[name=start] [value=opencode]').disabled = !r.opencode.here;
      q('[data-box-keys]').hidden = !r.opencode.here || !r.opencode.logins.length;
      q('[data-box-keys] span').textContent = `Give it opencode's API keys (${r.opencode.logins.join(', ')})`;
      if (pid) {
        branch.placeholder = r.branch;
        from.innerHTML += r.dockerfiles.map(f => `<option value="${esc(f)}">The project's ${esc(f)}</option>`).join('');
        q('[data-box-from]').hidden = !r.dockerfiles.length;
      }
      say();
      if (!pid) return;
      const b = await api('GET', `/api/projects/${folderOf(mine).from.id}/branches`);  // fetches origin: seconds
      if (!here()) return;
      git = b;
      q('#wt-branches').innerHTML = b.branches.map(x => `<option value="${esc(x.name)}">`).join('');
      say();
    } catch (x) {
      if (!here()) return;
      err.textContent = x.message;
      err.hidden = false;
      if (!info) q('[data-box-hint]').textContent = '';
    }
  };
  for (const f of [image, branch, name]) f.addEventListener('input', say);
  from.addEventListener('change', say);
  project.addEventListener('change', load);
  load();
  if (wide.matches) (p ? branch : name).focus();
}

// What the clone starts from, what of the folder stays behind, and where its commits will go.
function boxBranchHint(info, git, typed, name) {
  const b = typed || info.branch, x = git?.branches.find(y => y.name === b);
  const what = !typed ? (b ? `${b}, as last committed here` : 'The commit this folder is on')
    : !git ? 'Fetching origin’s branches…' : x?.local ? `Your branch ${b}, as last committed` : x?.remote ? `origin’s ${b}` : `A new branch from ${git.base}`;
  const include = info.include.slice(0, 3).join(', ') + (info.include.length > 3 ? ` and ${info.include.length - 3} more` : '');
  const stays = info.changes ? `. ${count(info.changes, 'uncommitted change')} here ${info.changes === 1 ? 'stays' : 'stay'} here` : '';
  const goes = include ? `. It also gets ${include} (your .worktreeinclude)` : '';
  const back = b && (typed ? x?.at : true) ? `. Its commits will come back as ${b}-${name}, as ${b} is checked out here` : '';
  return `${what}${stays}${goes}${back}.`;
}

// Deleting one: what only it has, looked for as the box opens, so nothing goes without being said.
async function deleteBoxDialog(h, n) {
  const c = h.container, made = h.need !== 'make', clone = !!c.folder;
  // What was made in it beside the clone: mute can't look into that as it does into a repo.
  const mine = f => f === c.top || f.startsWith(`${c.top}/`) || f.startsWith(`${c.top}-worktrees/`);
  const besides = !clone ? [] : [...new Set([...S.projects.filter(p => hostOf(p) === h.name && p.repo).map(p => p.repo), ...S.sessions.filter(s => hostOf(s) === h.name && s.cwd !== h.home).map(s => s.cwd)])].map(f => String(f || '')).filter(f => f && !mine(f)).map(f => showPath(f, h.name));
  const ok = await new Promise(resolve => {
    openDialog(`<form method="dialog"><h2>Delete ${esc(h.name)}?</h2>
      <p class="note">This closes its ${esc(count(n, 'session'))} and deletes the container with all that is only in it: ${clone ? 'its clone of the repo' : 'its files'}, packages installed, and its agents' conversations.${clone ? ` ${esc(showPath(c.folder))} here stays as it is.` : ''}</p>
      <div data-left="${esc(h.name)}" data-besides="${esc(besides.slice(0, 5).join(', '))}">${!made ? '' : clone ? '<p class="note">Looking for commits that aren’t here yet…</p>' : tickBox('Delete it and every file in it: they can’t be recovered')}</div>
      <div class="buttons"><button class="btn" value="no">Cancel</button><button class="btn danger" value="yes" ${made ? 'disabled' : ''}>Delete</button></div></form>`);
    if (made && clone) fillLeft();
    else if (made) wireTick();
    whenClosed(v => resolve(v === 'yes'));
  });
  return ok;
}

// A tick that Delete waits for.
const tickBox = text => `<label class="switch"><input type="checkbox" name="discard"><span>${esc(text)}</span></label>`;
function wireTick() {
  const tick = dlg.querySelector('[data-left] [name=discard]'), yes = dlg.querySelector('button[value=yes]'), sync = () => { yes.disabled = !!tick && !tick.checked; };
  tick?.addEventListener('change', sync);
  sync();
}

async function fillLeft() {
  const box = dlg.querySelector('[data-left]');
  if (!box) return;
  let r, why = '';
  try { r = await api('GET', `/api/hosts/${encodeURIComponent(box.dataset.left)}/commits`); } catch (e) { why = e.message; }
  if (!box.isConnected) return;
  const { besides } = box.dataset;
  const only = r && [r.commits ? `${count(r.commits, 'commit')} (${r.branches.join(', ')})` : '', r.changes ? `${count(r.changes, 'file')} changed and not committed` : '', ...r.other,
    besides ? `what is in ${besides}` : ''].filter(Boolean).join('; ');
  box.innerHTML = !why && !only ? '<p class="note">All its commits are here, and nothing in its clone is uncommitted.</p>'
    : `<p class="note warn">${why ? `mute can’t tell what it has that isn’t here. ${esc(why)}` : `Only it has: ${esc(only)}.`}</p>
      ${r?.commits ? `<p>${btn('bring-commits', 'Bring commits over', { host: box.dataset.left }, 'small')}</p>` : ''}
      ${tickBox(why ? 'Delete it all the same' : 'Delete it with them: they can’t be recovered')}`;
  wireTick();
}

async function attachDialog() {
  openDialog(`<form data-form="attach"><h2>Attach to a container</h2>
    <p class="note">One that runs already on this computer, however it was made. mute copies itself into a folder of its own there (<code>~/${esc(S.remote_dir || '.mute-remote')}</code>), with Claude, your Claude settings and its login token, and shows its shells and agents here. Nothing else in it changes, and removing it deletes that folder.</p>
    <label class="field">Container<select name="attach" required disabled><option value="">Asking docker…</option></select></label>
    <label class="field">Name<input name="name" autocomplete="off" pattern="[a-z0-9][a-z0-9\\-]{0,30}" placeholder="the container's"><small>How the Explorer calls it: a–z, 0–9 and -.</small></label>
    <p class="lerr" data-error hidden></p>
    <div class="buttons"><button class="btn" type="button" data-act="close-dialog">Cancel</button><button class="btn primary" disabled>Attach</button></div></form>`);
  const form = dlg.querySelector('form'), pick = form.querySelector('select');
  try {
    const list = await api('GET', '/api/containers');
    if (!form.isConnected) return;
    pick.innerHTML = list.map(c => `<option value="${esc(c.id)}">${esc(c.id)} (${esc(c.image)})</option>`).join('') || '<option value="">None is running</option>';
    pick.disabled = form.querySelector('button.primary').disabled = !list.length;
  } catch (x) {
    const err = form.querySelector('[data-error]');
    pick.innerHTML = '<option value="">None</option>';
    err.textContent = x.message;
    err.hidden = false;
  }
}

// Right-click (or ⋯) on a computer's heading in the Explorer.
let lastPoint = { x: 0, y: 0 };
document.addEventListener('click', e => { lastPoint = { x: e.clientX, y: e.clientY }; }, true);

function hostMenu(name, x, y) {
  const h = name ? remoteHost(name) : null;
  if (name && !h) return;
  const label = name || myName() || 'this computer';
  const online = !h || h.state === 'online', box = h?.container;
  // In a container with a clone of a project's repo, its project there: its home folder is empty.
  const own = box?.folder && S.projects.find(p => hostOf(p) === name && p.repo === box.folder);
  const at = own ? { project: own.id } : { host: name };
  const running = online || (box && !['stopped', 'creating'].includes(h.state) && h.need !== 'make');
  openMenu(x, y, `<div class="mhead">${esc(label)}${h ? `<small> · ${esc(hostHow(h))} · ${esc(h.state)}</small>` : ''}</div>
    ${online ? menuItem('new-shell', `New shell on ${label}`, at, '', '', 'shell') + menuItem('new-session', `New session on ${label}…`, at, '', '', 'agent')
      + menuItem('new-project', `New project on ${label}…`, { host: name }, '', '', 'folder') : ''}
    ${box ? `${online ? '<hr>' : ''}${online && box.folder ? menuItem('bring-commits', 'Bring its commits over', { host: name }) : ''}${online ? menuItem('host-root', 'Shell as root (to install packages)', { host: name }) : ''}
      ${h.state === 'stopped' ? '' : menuItem('reconnect-host', online ? 'Reconnect' : 'Try again now', { host: name })}
      ${box.made && running ? menuItem('host-power', 'Stop', { host: name, on: '' }) : ''}${box.made && h.state === 'stopped' ? menuItem('host-power', 'Start', { host: name, on: '1' }) : ''}
      <hr>${menuItem('remove-host', box.made ? 'Delete container…' : 'Remove from mute…', { host: name }, '', 'danger')}`
      : h ? `${online ? '<hr>' : ''}${online ? '' : menuItem('host-login', 'Log in…', { host: name })}${menuItem('reconnect-host', h.state === 'online' ? 'Reconnect' : 'Try again now', { host: name })}
      ${h.by_password ? menuItem('host-logout', 'Log out (end the password login)', { host: name }) : ''}
      ${h.fixed ? '<div class="mlabel">Set in the config: remove it there</div>' : menuItem('remove-host', 'Remove computer…', { host: name }, '', 'danger')}`
      : `<hr>${menuItem('rename-here', 'Rename this computer…', {})}${menuItem('add-computer', 'Add a computer…', {})}${S.docker ? menuItem('new-container', 'New container…', {}) + menuItem('attach-container', 'Attach to a container…', {}) : ''}`}`);
}

// Log in to another computer that refuses your key, or that ssh has no host key for yet: its
// password, once (mute keeps the connection open, not the password), and its host key's
// fingerprint to check the first time.
async function loginDialog(name) {
  const h = remoteHost(name);
  if (!h) return;
  const pw = h.need === 'password';
  openDialog(`<form data-form="host-login" data-host="${esc(name)}"><h2>Log in to ${esc(name)}</h2>
    <p class="note">ssh <code>${esc(h.ssh)}</code>. mute logs in once and forgets the password: it keeps that one connection open and goes through it, until the network drops or either computer sleeps. Then the Explorer asks again.</p>
    <div class="hostkey" data-hostkey>${pw ? '' : '<p class="note">Asking for its host key…</p>'}</div>
    <label class="field">Password<input name="password" type="password" autocomplete="off" ${pw ? 'required autofocus' : ''}>
      <small>${pw ? `The password of ${esc(h.ssh)}` : 'Only if it asks for one: leave it empty if it takes your key'}</small></label>
    <p class="lerr" data-error hidden></p>
    <div class="buttons"><button class="btn" type="button" data-act="close-dialog">Cancel</button><button class="btn primary">Log in</button></div></form>`);
  if (pw) return;
  const box = dlg.querySelector('[data-hostkey]');
  try {
    const k = await api('GET', `/api/hosts/${encodeURIComponent(name)}/hostkey`);
    if (!box.isConnected) return;
    box.innerHTML = k.fingerprint ? `<p class="note">mute has not connected to it before. Its ${esc(k.type)} host key:</p>
      <p><code class="fp">${esc(k.fingerprint)}</code></p>
      <p class="note">Check it on that computer before trusting it: <code>ssh-keygen -lf /etc/ssh/ssh_host_${esc(k.type.toLowerCase())}_key.pub</code></p>
      <label class="switch"><input type="checkbox" name="fingerprint" value="${esc(k.fingerprint)}" required>It is that computer's: trust this key</label>` : '';
  } catch (e) {
    if (box.isConnected) box.innerHTML = `<p class="lerr">${esc(e.message)}</p>`;
  }
}

async function checkLogDialog(pid, url) {
  openDialog(`<form method="dialog"><h2>Failed job log</h2><pre class="code">Loading…</pre>
    <div class="buttons"><a class="btn" href="${esc(safeUrl(url))}" target="_blank" rel="noopener">Open on GitHub</a><button class="btn primary" value="ok">Close</button></div></form>`, 'wide');
  try {
    const text = await api('GET', `/api/projects/${pid}/checklog?url=${encodeURIComponent(url)}`);
    const pre = dlg.querySelector('pre');
    if (pre) { pre.textContent = text; pre.scrollTop = pre.scrollHeight; }
  } catch (e) {
    const pre = dlg.querySelector('pre');
    if (pre) pre.textContent = e.message;
  }
}

// How well typed text fits an entry; 0 when it doesn't. Every word typed must be found: at the
// start of a word, inside one, in what the entry says besides its name, or, from four letters on,
// one letter away from the start of a word of its name ("relase"; two from eight on).
function jumpScore(q, e) {
  const name = e.text.toLowerCase(), words = name.split(/[^\p{L}\p{N}]+/u).filter(Boolean), rest = `${e.kind} ${e.sub || ''}`.toLowerCase();
  let score = 0;
  for (const w of q.split(/\s+/).filter(Boolean)) {
    const fit = words.some(x => x.startsWith(w)) ? 100 : name.includes(w) ? 80 : rest.includes(w) ? 40
      : w.length >= 4 && words.some(x => slipped(w, x) <= (w.length >= 8 ? 2 : 1)) ? 20 : 0;
    if (!fit) return 0;
    score += fit;
  }
  return score + (name === q ? 50 : 0);
}

// Letters wrong, missing, added or swapped between `w` and the nearest start of `word`.
function slipped(w, word) {
  let before = [], last = Array.from({ length: word.length + 1 }, (_, j) => j);
  for (let i = 1; i <= w.length; i++) {
    const row = [i];
    for (let j = 1; j <= word.length; j++) {
      row[j] = Math.min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (w[i - 1] === word[j - 1] ? 0 : 1));
      if (i > 1 && j > 1 && w[i - 1] === word[j - 2] && w[i - 2] === word[j - 1]) row[j] = Math.min(row[j], before[j - 2] + 1);
    }
    before = last;
    last = row;
  }
  return Math.min(...last);
}

// What the jump list does besides jumping: the page's buttons and menus, by name. They show once
// something is typed; > alone lists them all.
function jumpCommands() {
  const cmd = (text, act, data = {}, icon = '', sub = '') => ({ text, act, data, icon: icon ? `<span class="mico ${icon}">${MENU_ICONS[icon]}</span>` : '<span class="mico"></span>', kind: 'command', sub });
  const s = sess(route.name === 'project' ? route.sub : route.id), t = activeTerm;
  return [
    ...(t ? [cmd('Find in this terminal', 'find')] : []),
    ...(s ? [cmd(`Rename ${s.label}…`, 'rename', { sid: s.id }), s.pin ? cmd(`Back from ${s.pin.bucket}`, 'unpin', { sid: s.id }) : cmd(`${s.label}: waiting on…`, 'pin-waiting', { sid: s.id }),
      cmd(`Close ${s.label}…`, 'kill', { sid: s.id })] : []),
    cmd('New shell', 'new-shell', {}, 'shell', hereText()), cmd('New session…', 'new-session', {}, 'agent', hereText()), cmd('New project…', 'new-project', {}, 'folder'),
    ...S.projects.flatMap(p => [
      cmd(`New shell in ${p.name}`, 'new-shell', { project: p.id }, 'shell'), cmd(`New session in ${p.name}…`, 'new-session', { project: p.id }, 'agent'),
      ...(p.repo && p.branch ? [cmd(`New worktree in ${p.name}…`, 'new-worktree', { pid: p.id }, 'worktree')] : []),
      ...(S.docker && !p.host && folderOf(p).path ? [cmd(`New container for ${p.name}…`, 'new-container', { pid: p.id }, 'container')] : []),
      cmd(`New sub-project in ${p.name}…`, 'new-project', { parent: p.id }, 'folder'), cmd(`Settings of ${p.name}…`, 'project-settings', { pid: p.id }),
    ]),
    ...(S.hosts || []).filter(h => h.container?.folder && h.state === 'online').map(h => cmd(`Bring commits over from ${h.name}`, 'bring-commits', { host: h.name }, 'container')),
    cmd('Files', 'files', {}, 'folder', 'the project\'s, in the side panel'), cmd('Next session that needs you', 'next'), cmd('Notifications', 'bell'), cmd('Side panel on or off', 'toggle-side'),
    cmd('Fold every project', 'fold-all'), cmd('Unfold every project', 'unfold-all'), cmd('Add a computer…', 'add-computer'), ...(S.docker ? [cmd('New container…', 'new-container', {}, 'container'), cmd('Attach to a container…', 'attach-container', {}, 'container')] : []),
    cmd('Settings', 'settings', {}, '', 'text sizes, font, cursor…'), cmd('Keyboard shortcuts', 'help'),
  ];
}

let takeJump = () => {};  // Enter in the jump list

function openJump() {
  // What needs you first, then finished turns not seen, then the most recent.
  const first = s => s.bucket === 'needs' ? 0 : toReview(s) ? 1 : 2;
  const entries = [
    ...[...S.sessions].sort((a, b) => first(a) - first(b) || b.since - a.since).map(s => ({ href: openHref(s), text: s.label, sub: lineFor(s), icon: kindIcon(s), kind: (proj(s.project)?.name || 'session') + (s.host ? ` @ ${s.host}` : '') })),
    ...S.projects.map(p => ({ href: `#/project/${p.id}`, text: p.name, sub: p.blocker, icon: `<span class="dot ${(HOLDERS[p.holder] || HOLDERS.idle)[1]}"></span>`, kind: `project${p.host ? ` @ ${p.host}` : ''}` })),
    { href: '#/inbox', text: 'Inbox', icon: '<span class="mico"></span>', kind: 'page' }, { href: '#/projects', text: 'Projects', icon: '<span class="mico"></span>', kind: 'page' },
    ...[...PLUGINS].filter(([name, spec]) => plug(name) && spec.view).map(([name, spec]) => ({ href: `#/${name}`, text: spec.title || name, icon: '<span class="mico"></span>', kind: 'page' })),
  ];
  const commands = jumpCommands();
  openDialog(`<form class="palette" data-form="jump"><input name="q" placeholder="Jump to a session, a project or a file, or type a command (> for all)" autocomplete="off" autofocus aria-label="Search"><ul></ul></form>`);
  const input = dlg.querySelector('input'), ul = dlg.querySelector('ul');
  let sel = 0, shown = [], files = [], asked = 0, timer = 0;
  // The files of the project on screen, by name (`app.js:120` opens at a line): the server looks,
  // a moment after the last letter.
  const root = filesRoot();
  const findFiles = () => {
    clearTimeout(timer);
    const n = ++asked, [, name, line] = input.value.trim().match(/^(.*?)(?::(\d+))?$/);
    if (!root || name.startsWith('>') || name.length < 2) { files = []; return; }
    timer = setTimeout(async () => {
      const r = await api('GET', fileUrl(root.key, 'find', { q: name })).catch(() => ({ files: [] }));
      if (n !== asked || !ul.isConnected) return;
      const cur = shown[sel];
      files = r.files.map(f => ({ href: fileHref(root, f, line), text: f.split('/').pop(), sub: f.split('/').slice(0, -1).join('/'), file: true,
        icon: `<span class="mico file">${FILE_ICON}</span>`, kind: `file in ${root.name}` }));
      draw();
      if (sel && shown.includes(cur)) { sel = shown.indexOf(cur); draw(); }  // the one picked stays picked
    }, 120);
  };
  const draw = () => {
    let q = input.value.trim().toLowerCase();
    const only = q.startsWith('>');
    if (only) q = q.slice(1).trim();
    const from = only ? commands : q ? [...entries, ...commands] : entries.filter(e => e.kind !== 'page');
    // A file the server found fits: just below a session or project that fits as well.
    const fits = e => (e.file ? Math.max(jumpScore(q.replace(/:\d+$/, ''), e) - 5, 1) : jumpScore(q, e));
    shown = !q ? from : [...from, ...(only ? [] : files)].map(e => ({ e, score: fits(e) })).filter(x => x.score).sort((a, b) => b.score - a.score).map(x => x.e);
    shown = shown.slice(0, 30);
    sel = Math.min(sel, Math.max(0, shown.length - 1));
    ul.innerHTML = shown.map((e, i) => `<li><a href="${e.href || '#'}" data-i="${i}" class="${i === sel ? 'on' : ''}">${e.icon}<span>${esc(e.text)} <span class="muted small">${esc(e.sub)}</span></span><span class="k">${esc(e.kind)}</span></a></li>`).join('')
      || '<li class="empty">Nothing matches.</li>';
    ul.querySelector('.on')?.scrollIntoView({ block: 'nearest' });
  };
  const run = e => {
    dlg.close();
    if (e?.act) ACTIONS[e.act]({ ...e.data }); else if (e) go(e.href);
  };
  takeJump = () => run(shown[sel]);
  input.addEventListener('input', () => { sel = 0; draw(); findFiles(); });
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      sel = (sel + (e.key === 'ArrowDown' ? 1 : -1) + shown.length) % Math.max(shown.length, 1);
      draw();
      e.preventDefault();
    }
  });
  ul.addEventListener('click', e => {
    const a = e.target.closest('a');
    if (!a) return;
    const entry = shown[a.dataset.i];
    if (entry?.act) { e.preventDefault(); run(entry); } else dlg.close();
  });
  draw();
}

function helpDialog() {
  const rows = [
    ['g i / g p / g f', 'Inbox / Projects / Files'],
    ...[...PLUGINS].filter(([name, spec]) => plug(name) && spec.key).map(([name, spec]) => [`g ${spec.key}`, spec.title || name]), ['Ctrl K or /', 'Jump to a session, a project or a file, or run a command'], ['Escape', 'From a file, back to where it was opened'], ['n', 'New session… (Claude, a prompt, an earlier conversation)'], ['Alt ⇧ T', 'New shell, next to what is on screen'], ['Alt ⇧ F', 'Side panel on / off'], ['b', 'Notifications'], [',', 'Settings: text sizes, font, cursor…'],
    ['j / k', 'Next / previous item in the inbox'], ['a / ⇧A / d', 'Allow / always allow / deny'], ['1 – 9', 'Pick an answer'],
    ['s', 'Snooze 10 minutes'], ['e', 'Mark a finished turn seen'], ['o', 'Open its terminal'], ['r', 'Write a reply'], ['F2 or double-click', 'Rename a project or session in the side panel'],
    ['Alt ⇧ J', 'Next session that needs you, or has finished'], ['Alt ⇧ K', 'Jump, from a terminal too'],
    ['In a terminal:', ''], ['Alt ⇧ I / P', 'Inbox / Explorer'], [isMac ? '⌘ F' : 'Ctrl ⇧ F', 'Find'],
    [isMac ? '⌘ V' : 'Ctrl V', 'Paste, a screenshot too (in an agent)'], ['Alt ⇧ B', 'Notifications'], ['Ctrl K', 'Clear the screen'], ['Ctrl ⇧ C', 'Copy'],
  ];
  openDialog(`<form method="dialog"><h2>Keys</h2><table class="help">${rows.map(([k, v]) => `<tr><td>${v ? `<kbd>${esc(k)}</kbd>` : `<b>${esc(k)}</b>`}</td><td>${esc(v)}</td></tr>`).join('')}</table>
    <div class="buttons"><button class="btn primary" value="ok" autofocus>Close</button></div></form>`);
}

// ---------------------------------------------------------------- actions

// opencode can have several requests waiting: the next one shows the moment one is answered, under
// the finger that answered it. So an answer names the request it is for, and a second tap within
// the time of a double one doesn't answer the next.
const DOUBLE_MS = 700;
let answeredLast = null;  // { sid, request, t }

async function answer(sid, action, index, text, step, extra = {}) {
  const body = { action, ...extra };
  const request = sess(sid)?.need?.request;
  if (request) {
    if (answeredLast?.sid === sid && answeredLast.request !== request && Date.now() - answeredLast.t < DOUBLE_MS) return;
    answeredLast = { sid, request, t: Date.now() };
    body.request = request;
  }
  if (index !== undefined && index !== '') body.index = Number(index);
  if (text) body.text = text;
  if (step !== undefined && step !== null && step !== '') body.step = Number(step);
  const r = await act(api('POST', `/api/sessions/${sid}/answer`, body), x => x.said);
  // The next item opens, once this one is over (not between Claude's questions).
  if (r && r.done !== false && route.name === 'inbox') go('#/inbox');
}

const ACTIONS = {
  'answer': d => answer(d.sid, d.action, d.index, undefined, d.step),
  'snooze': d => act(api('PATCH', `/api/sessions/${d.sid}`, { snooze: Number(d.minutes) }), `Snoozed for ${d.minutes} minutes`),
  'seen': d => act(api('PATCH', `/api/sessions/${d.sid}`, { seen: true })),
  'pin': d => act(api('PATCH', `/api/sessions/${d.sid}`, { pin: { bucket: d.bucket, reason: '' } }), `Moved to ${d.bucket}`),
  'unpin': d => act(api('PATCH', `/api/sessions/${d.sid}`, { pin: null })),
  'pin-waiting': async d => {
    const reason = await askText('Waiting on something', 'What is it waiting on?', '', 'e.g. CI on #482, a review from Sam');
    if (reason !== null) act(api('PATCH', `/api/sessions/${d.sid}`, { pin: { bucket: 'waiting', reason } }), 'Moved to waiting');
  },
  'rename': async d => {
    const name = await askText('Rename session', 'Name', sess(d.sid)?.name || '');
    if (name !== null) act(api('PATCH', `/api/sessions/${d.sid}`, { name }));
  },
  'kill': async d => {
    const s = sess(d.sid);
    if (s && await confirmBox(`Close ${s.label}?`, 'This ends the shell and everything running in it, the agent included.', 'Close session', true)) {
      await act(api('DELETE', `/api/sessions/${d.sid}`), 'Session closed');  // its full screen goes with it
      if (route.id === d.sid) go(route.name === 't' || route.name === 'sessions' ? (proj(s.project) ? `#/project/${s.project}` : '#/projects') : `#/${route.name}`);
      else if (route.name === 'project' && route.sub === d.sid) go(`#/project/${route.id}`);
    }
  },
  'retry': d => act(api('POST', `/api/sessions/${d.sid}/send`, { text: 'continue' }), 'Sent “continue”'),
  'next': () => nextNeeding(),
  'jump': () => openJump(),
  'bell': () => toggleNotes(),
  // A button that names its project starts there; one that doesn't starts "here".
  'new-session': d => newSessionDialog('project' in d || 'agent' in d || 'host' in d ? d : here()),
  'new-shell': d => newShell('project' in d ? { project: d.project, cwd: '', host: hostOf(d.project) } : 'host' in d ? { project: '', cwd: '', host: d.host } : here()),
  'add-computer': () => addComputerDialog(),
  'new-container': d => containerDialog(d),
  'attach-container': () => attachDialog(),
  'host-power': async d => {
    const h = remoteHost(d.host), on = !!d.on;
    if (!h) return;
    const n = S.sessions.filter(s => hostOf(s) === d.host).length;
    if (!on && n && !await confirmBox(`Stop ${d.host}?`, `Its ${n} session${n === 1 ? '' : 's'} end${n === 1 ? 's' : ''}, and come${n === 1 ? 's' : ''} back when you start it: shells in their folders, Claude in its conversations. A turn at work is cut off.`, 'Stop')) return;
    await act(api('POST', `/api/hosts/${encodeURIComponent(d.host)}/power`, { on }), on ? `Starting ${d.host}…` : `${d.host} stopped`);
  },
  // Its commits, onto branches here; nothing is checked out.
  'bring-commits': async d => {
    toast(`Looking for new commits in ${d.host}…`);
    const r = await act(api('POST', `/api/hosts/${encodeURIComponent(d.host)}/commits`));
    if (!r) return;
    const more = (r.changes ? `. ${count(r.changes, 'file')} there ${r.changes === 1 ? 'is' : 'are'} changed and not committed` : '')
      + (r.other.length ? `. Only there: ${r.other.join('; ')}` : '') + r.failed.map(f => `. ${f.from || 'Its HEAD'} did not come: ${f.why}`).join('');
    toast(r.brought.length ? `Brought from ${d.host}: ${r.brought.map(b => `${count(b.commits, 'commit')} on ${b.to}`).join(', ')}${more}` : `${d.host} has no ${r.failed.length ? 'other ' : ''}new commits${more}`, r.failed.length > 0);
    fillLeft();
  },
  // Root there, to install what the image lacks: a terminal here that runs docker exec, beside
  // the project the container was made for.
  'host-root': async d => {
    const h = remoteHost(d.host);
    if (!h?.container) return;
    const s = await act(api('POST', '/api/sessions', { name: `root @ ${d.host}`, project: proj(h.container.project) ? h.container.project : '', command: h.container.root }));
    if (!s) return;
    learn('sessions', s);
    probeEvents();
    go(openHref(s));
  },
  'rename-here': async () => {
    const name = await askText('Rename this computer', `Its name in mute; empty gives back its hostname, ${S.host}`, myName());
    if (name !== null && name.trim() !== myName()) renameHere(name.trim());
  },
  'host-menu': d => hostMenu(d.host, lastPoint.x, lastPoint.y),
  'host-login': d => loginDialog(d.host),
  'host-logout': d => act(api('POST', `/api/hosts/${encodeURIComponent(d.host)}/logout`), `Logged out of ${d.host}`),
  'held-unlock': async d => {
    const s = await act(api('POST', '/api/held', { action: 'unlock', ...(d.host ? { host: d.host } : {}) }));
    if (!s) return;
    learn('sessions', s);
    probeEvents();
    go(openHref(s));
  },
  'held-now': async d => {
    if (await confirmBox('Bring the sessions back now?', 'Each of their shells will ask for ubw\'s password by itself, and Claude starts in each once you have answered there.', 'Bring them back'))
      await act(api('POST', '/api/held', { action: 'now', ...(d.host ? { host: d.host } : {}) }));
  },
  'reconnect-host': d => act(api('POST', `/api/hosts/${encodeURIComponent(d.host)}/reconnect`), `Connecting to ${d.host}…`),
  'remove-host': async d => {
    const h = remoteHost(d.host);
    if (!h) return;
    const n = S.sessions.filter(s => hostOf(s) === d.host).length;
    const dir = `${h.home || '~'}/${S.remote_dir || '.mute-remote'}`, c = h.container;
    if (c?.made ? !await deleteBoxDialog(h, n)
      : c ? !await confirmBox(`Remove ${d.host}?`, `This closes its ${count(n, 'session')} there and deletes ${dir}, which is everything mute put in it, its Claude conversations included. The container goes on running.`, 'Remove', true)
      : !await confirmBox(`Remove ${d.host}?`, `This closes its ${n} session${n === 1 ? '' : 's'} there, stops mute there and deletes ${dir}, which is everything mute put on it; its projects go with it. If it can't be reached, it is only removed from here.`, 'Remove', true)) return;
    const r = await act(api('DELETE', `/api/hosts/${encodeURIComponent(d.host)}`));
    if (!r) return;
    if (r.problem) toast(`${d.host} is removed from here, but not cleaned up there: ${r.problem}`, true);
    else toast(`${d.host} ${c?.made ? 'deleted' : 'removed'}`);
    S.hosts = (S.hosts || []).filter(x => x.name !== d.host);
    render();
  },
  'new-project': d => newProjectDialog(d),
  // The activity bar: show that side view, or hide the panel when it is already showing.
  'activity': d => {
    const p = plug(d.side);
    if (p) {
      // A plugin's button opens its page; its side panel, when it has one, is the short version of it.
      if (route.name !== d.side) {
        if (p.side?.view) {
          side = d.side;
          setPref('side', side);
          if (sideHidden) { sideHidden = false; setPref('sideHidden', false); }
        }
        go(`#/${d.side}`);
        return;
      }
      // Its page with the whole width: the button takes away a side panel brought next to it.
      if (!p.side?.view) {
        if (sidePeek) { sidePeek = false; render(); }
        return;
      }
    } else if (plug(route.name)?.side) {
      // The Explorer's button, on a plugin's page: back to the work that was on screen before it.
      side = d.side;
      setPref('side', side);
      if (sideHidden) { sideHidden = false; setPref('sideHidden', false); }
      go(workHash || '#/projects');
      return;
    }
    if (d.side === side && !sideHidden) { setSideHidden(true); return; }
    side = d.side;
    setPref('side', side);
    if (sideHidden) setSideHidden(false); else render();
  },
  'toggle-side': () => toggleSide(),
  'files': () => {
    const root = filesRoot();
    sideOrGo('files', root ? `#/files/${root.id}` : '#/projects');
  },
  'files-fold': d => {
    const root = filesRoot(), open = root && openFolders(root.key);
    if (!open) return;
    if (!open.delete(d.path)) open.add(d.path);
    setOpenFolders(root.key, open);
    render();
  },
  'files-fold-all': () => { const root = filesRoot(); if (root) { setOpenFolders(root.key, new Set()); render(); } },
  'files-refresh': () => { const root = filesRoot(); if (root) { loadTree(root, true); loadChanges(root.key, workStamp(root.key), true); } },
  'copy': async d => {
    try {
      await navigator.clipboard.writeText(d.text);
    } catch {  // not over plain http, except on localhost
      const ta = Object.assign(document.createElement('textarea'), { value: d.text });
      ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      if (!ok) { toast('Could not copy: select the text instead', true); return; }
    }
    toast(d.done || 'Copied');  // data-done: what to say instead
  },
  'set-color': d => act(api('PATCH', d.sid ? `/api/sessions/${d.sid}` : `/api/projects/${d.pid}`, { color: d.color }), d.color ? 'Colour set' : 'Colour removed'),
  'rename-project': d => startRename('project', d.pid),
  'rename-session': d => startRename('session', d.sid),
  'move-session': d => {
    const s = sess(d.sid);
    if (!s) return;
    const sibs = sessionList(s).filter(x => x.id !== s.id), at = sibs.filter(x => byOrder(x, s) < 0).length;
    const past = sibs[d.to === 'up' ? at - 1 : at];
    if (past) act(api('PATCH', `/api/sessions/${s.id}`, { order: orderBeside(sibs, past, d.to === 'up' ? 'before' : 'after') }));
  },
  // Alt+click on the chevron folds or unfolds the project and everything inside it, as VS Code's
  // Explorer does (asked for on 2026-12-16); the project's menu does it too (`to`).
  'fold': (d, e) => {
    const fold = d.to ? d.to === 'fold' : !folded.has(d.pid);
    setFolds(toMap(d.to || e?.altKey ? subtree(d.pid) : [d.pid], fold));
    render();
  },
  // A computer's group: a click on its heading folds or unfolds it; Alt+click its projects too.
  'fold-host': (d, e) => {
    const name = d.host || '', shut = !foldedHosts.has(name);
    setFolds(e?.altKey ? toMap(kids('', name).flatMap(p => subtree(p.id)), shut) : {}, { [name]: shut });
    render();
  },
  'fold-all': () => { setFolds(toMap(S.projects.map(p => p.id), true)); render(); },
  'unfold-all': () => { setFolds(toMap(folded, false)); render(); },
  'project-settings': d => projectSettingsDialog(d.pid),
  'new-worktree': d => worktreeDialog(d.pid),
  'delete-project': async d => {
    dlg.close();
    const p = proj(d.pid);
    const up = proj(parentOf(p));
    const text = !p ? '' : `Its sessions keep running and ${up ? `move up into ${up.name}` : 'move to "Not in a project"'}.`
      + (kids(p.id).length ? ` Its sub-projects ${up ? `move up into ${up.name}` : 'become top-level projects'}.` : '');
    if (!p) return;
    const ok = await new Promise(resolve => {
      openDialog(`<form method="dialog"><h2>Delete ${esc(p.name)}?</h2><p class="note">${esc(text)}</p>
        ${p.worktree_of ? `<label class="switch"><input type="checkbox" name="worktree" checked><span>Also remove its worktree, ${esc(showPath(p.repo, hostOf(p)))}. The branch ${esc(p.branch)} stays.</span></label>${WT_INFO}` : ''}
        <div class="buttons"><button class="btn" value="no">Cancel</button><button class="btn danger" value="yes" autofocus>Delete project</button></div></form>`);
      if (p.worktree_of) fillWorktreeInfo(dlg.querySelector('form'), p.id, p.repo);
      whenClosed(v => resolve(v === 'yes' ? { worktree: !!dlg.querySelector('[name=worktree]')?.checked, discard: !!dlg.querySelector('[name=discard]')?.checked } : null));
    });
    if (!ok) return;
    // Its sessions in the worktree close with it: the dialog said which.
    const q = ok.worktree ? `?worktree=1&close=1${ok.discard ? '&discard=1' : ''}` : '';
    const r = await act(api('DELETE', `/api/projects/${d.pid}${q}`), r => r.worktree ? `Project deleted; ${removedText(r.worktree)}` : 'Project deleted');
    if (r && route.name === 'project' && route.id === d.pid) go('#/projects');
  },
  'refresh': d => act(api('POST', `/api/projects/${d.pid}/refresh`), 'Checked GitHub'),
  'remove-worktree': d => removeWorktreeDialog(d.pid, d.path),
  'measure-worktrees': d => measureWorktrees(d.pid),
  'prune-worktrees': async d => {
    await act(api('POST', `/api/projects/${d.pid}/worktrees/prune`), r => r.pruned.length
      ? `Forgot ${r.pruned.length} worktree${r.pruned.length > 1 ? 's' : ''} whose folder was gone` : 'Nothing to prune');
    loadWorktrees(d.pid, true);
  },
  'checklog': d => checkLogDialog(d.pid, d.url),
  'close-dialog': () => dlg.close(),
  'note-read': d => act(api('PATCH', '/api/notifications', { read: true, ids: [d.id] })),  // a failure says so
  'notes-all-read': () => act(api('PATCH', '/api/notifications', { read: true, ids: 'all' })),
  'notes-clear': () => act(api('PATCH', '/api/notifications', { clear: true })),
  'help': () => { closeSettings(); helpDialog(); },
  'settings': () => { if (settingsOpen) closeSettings(true); else openSettings(); },
  'size': d => {
    const n = d.to ? Number(d.to) : clampSize(d.k, sizeOf(d.k) + Number(d.by));
    const field = $(`#settings input[data-k="${d.k}"]`);
    if (field) field.value = n;  // it may still have the focus, and so what was typed
    setLook(sizeKey(d.k), n, sizeDflt(d.k));
  },
  'cursor': d => setLook('cursor', d.to, 'block'),
  // This kind of screen's sizes only: the other's are not on show here.
  'look-reset': () => {
    for (const k of [...LOOK_KEYS, ...Object.keys(SIZES).map(sizeKey)]) if (pref(k) != null) setPref(k, null);
    otherFont = false;
    render();
  },
  'find': () => { const t = terms.get(activeTerm); if (t?.term) openFind(t); },
  'stop': async d => {
    // One at a time, and a moment more: a second tap would stop the queued message that follows.
    if (stopping.has(d.sid)) return;
    stopping.add(d.sid);
    render();
    const form = $$('form.tell1').find(f => f.dataset.sid === d.sid), id = form ? draftId(form) : d.sid;
    const r = await act(api('POST', `/api/sessions/${d.sid}/stop`, { draft: draftPref(id) }).catch(e => {
      if (!e.status) unheard.add(id);
      throw e;
    }));
    setTimeout(() => { stopping.delete(d.sid); render(); }, r ? 1000 : 0);
    if (!r) return;
    // Stopped before it said anything: the message comes back, to change and send again.
    toast(r.prompt || r.files?.length ? giveBack(id, d.sid, r) : r.left ? 'Stopped: your message is back in its box, in the terminal'
      : r.stopped ? 'Stopped' : 'Asked it to stop');
  },
  'term-key': d => {
    const t = terms.get(d.sid);
    if (!t?.term) return;
    const [, , seq, app] = TERM_KEYS[d.k];
    t.term.input(app && t.term.modes.applicationCursorKeysMode ? app : seq);
  },
  // The phone's + in the top bar: what New shell and its ▾ are on a wide screen.
  'add-menu': () => openMenu(innerWidth, $('#top').offsetHeight + 2, menuItem('new-shell', `New shell ${hereText()}`, {}, '', '', 'shell')
    + menuItem('new-session', 'New session…', {}, '', '', 'agent') + menuItem('new-project', 'New project…', {}, '', '', 'folder')),
  // To the question itself: its Inbox item on a phone, its terminal on a wide screen.
  'answer-now': async d => {
    const s = sess(d.sid);
    if (!s || (s.bucket === 'snoozed' && !await act(api('PATCH', `/api/sessions/${s.id}`, { snooze: 0 })))) return;
    go(wide.matches ? openHref(s) : `#/inbox/${s.id}`);
  },
  'unqueue': d => act(api('PATCH', `/api/sessions/${d.sid}`, { unqueue: d.text }), 'Taken back'),
  'detach': d => setAttached(d.sid, (attached.get(d.sid) || []).filter((_, i) => i !== Number(d.i))),
  'changes-scope': d => { changes.get(d.key).scope = d.to; render(); },
  'changes-refresh': d => loadChanges(d.key, changes.get(d.key)?.stamp, true),
  'diff': async d => {
    const c = changes.get(d.key);
    if (!c.diffs.delete(d.id)) {
      c.diffs.set(d.id, null);
      await loadDiff(d.key, d.id);
    }
    render();
  },
};

document.addEventListener('click', e => {
  const el = e.target.closest('[data-act]');
  // A menu closes on a click outside it, and after one of its items is chosen.
  if (menu && (!e.target.closest('.menu') || el)) closeMenu();
  if (settingsOpen && !e.target.closest('#settings, [data-act="settings"]')) closeSettings();
  if (!el) {
    if (notesOpen && !e.target.closest('#notes, #bell')) closeNotes();
    return;
  }
  const fn = ACTIONS[el.dataset.act];
  if (!fn) return;
  if (el.tagName !== 'A') e.preventDefault();
  if (el.dataset.act === 'note-read' && el.tagName === 'A' && el.getAttribute('href')?.startsWith('#')) closeNotes();
  fn({ ...el.dataset }, e);  // the click too: its modifier keys
});

// A click on a project's row in the Explorer folds or unfolds it, and shows its page too, as in
// VS Code (asked for on 2026-12-18; picked over a click that only folds, and over one that folds
// only the project already shown). Alt+click folds everything inside, as on the chevron, without
// following the link (a browser would download it). A double-click (rename) folds and unfolds:
// nothing changes. Not on a phone: its Projects page gives way to the project's, and the fold
// would only show on coming back.
document.addEventListener('click', e => {
  const a = e.target.closest?.('#side .trow.proj a.tl');
  if (!a || !wide.matches || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
  const row = a.closest('.trow.proj');
  if (row.querySelector('.tw')?.disabled) return;  // nothing inside to fold
  if (e.altKey) e.preventDefault();
  ACTIONS.fold({ pid: row.dataset.pid }, e);
});

document.addEventListener('change', e => {
  const el = e.target;
  if (el.dataset.attach) {
    attachFiles(el.dataset.attach, [...el.files]);
    el.value = '';  // the same one can be picked again
  }
  if (el.dataset.change === 'color') {
    act(api('PATCH', el.dataset.sid ? `/api/sessions/${el.dataset.sid}` : `/api/projects/${el.dataset.pid}`, { color: el.value }), 'Colour set');
    closeMenu();
  }
  if (el.dataset.change === 'move') act(api('PATCH', `/api/sessions/${el.dataset.sid}`, { project: el.value }), 'Moved');
  if (el.dataset.change === 'push') {
    const on = el.checked;
    S.push = { ...S.push, on };  // until the snapshot: a render meanwhile would flip it back
    render();
    act(api('PATCH', '/api/notifications', { push: on }), on ? 'Pushing unread notes to your phone' : 'Not pushing to your phone')
      .then(r => { S.push = r?.push || { ...S.push, on: !on }; render(); });  // refused: as it was
  }
  if (el.dataset.change === 'size') {
    const n = clampSize(el.dataset.k, Number(el.value) || sizeDflt(el.dataset.k));
    el.value = n;
    setLook(sizeKey(el.dataset.k), n, sizeDflt(el.dataset.k));
  }
  if (el.dataset.change === 'look') setLook(el.dataset.k, el.checked, el.dataset.dflt === 'true');
  if (el.dataset.change === 'font' && settingsOpen) {
    otherFont = el.value === '+';
    if (otherFont) { renderSettings(); $('#settings [data-key="font-other"]').select(); } else setLook('font', el.value.trim(), '');
  }
  if (el.dataset.change === 'wake') act(api('PATCH', `/api/projects/${el.dataset.pid}`, { wake: el.checked }), el.checked ? 'Will wake the agent' : 'Will not wake the agent');
  if (el.dataset.change === 'send-target') {
    const form = el.closest('form');
    form.dataset.sid = el.value;
    el.dataset.value = el.value;
    if (form.dataset.pid) tellTo.set(form.dataset.pid, el.value);  // the next render keeps it
    if (draftOf(draftId(form))) keepDraft(form);  // for this one now
    render();  // Stop, Answer and the paperclip are this one's now
  }
});

document.addEventListener('submit', async e => {
  const form = e.target;
  const kind = form.dataset.form;
  if (!kind) return;
  e.preventDefault();
  const f = Object.fromEntries(new FormData(form));
  const sid = form.dataset.sid;
  switch (kind) {
    case 'send': {
      if (sess(sid) && asking(sess(sid))) { ACTIONS['answer-now']({ sid }); return; }
      const files = attached.get(sid) || [];
      const text = [f.text?.trim(), ...files.map(x => x.path)].filter(Boolean).join(' ');
      if (!text || telling.has(sid)) return;
      telling.add(sid);
      const r = await act(api('POST', `/api/sessions/${sid}/send`, { text }), x => x.queued ? 'Queued until its turn ends' : 'Sent');
      telling.delete(sid);
      if (!r) break;
      if (files.length) {  // one attached meanwhile stays, for the next message
        attached.set(sid, (attached.get(sid) || []).filter(x => !files.includes(x)));
        render();
      }
      if (form.matches('.tell1')) lineSent(draftId(form), f.text); else form.reset();
      break;
    }
    case 'deny-with':
      if (f.text?.trim()) { await answer(sid, 'deny', undefined, f.text); form.reset(); }
      break;
    case 'other':
      if (f.text?.trim()) { await answer(sid, 'other', undefined, f.text, form.dataset.step); form.reset(); }
      break;
    case 'answer-multi': {
      const indices = [...form.querySelectorAll('[name=pick]:checked')].map(x => Number(x.value));
      await answer(sid, 'options', undefined, undefined, form.dataset.step, { indices });
      break;
    }
    case 'jump': {
      takeJump();
      break;
    }
    case 'new-session': {
      let project = f.project, note = null;
      if (f.wt && project && project !== '+') {
        // A worktree first, and its sub-project; the session starts in it.
        const err = form.querySelector('[data-error]'), submit = form.querySelector('button.primary');
        err.hidden = true;
        submit.disabled = true;
        submit.textContent = Number(form.dataset.copies) ? 'Making the worktree, then copying…' : 'Making the worktree…';  // a fetch and a checkout: seconds on a big repo
        let p;
        try {
          p = await api('POST', `/api/projects/${project}/worktree`, { branch: f.branch, name: '' });
        } catch (x) {
          err.textContent = x.message;
          err.hidden = false;
          submit.disabled = false;
          submit.textContent = 'Start';
          return;
        }
        learn('projects', p);
        note = worktreeNote(p);
        project = p.id;
        f.cwd = p.repo;
        f.resume = '';
      }
      if (project === '+') {
        const p = await actMaking(form, '/api/projects', { name: f.pname || 'New project', repo: f.cwd, ...(f.host ? { host: f.host } : {}) });
        if (!p) return;
        learn('projects', p);
        project = p.id;
      }
      const resume = f.agent === 'claude' ? f.resume || '' : '';
      const s = await actMaking(form, '/api/sessions', { name: f.name, project, cwd: f.cwd, agent: f.agent, prompt: f.prompt, resume, ...(f.host ? { host: f.host } : {}) }, note ? '' : resume ? 'Resumed' : 'Started');
      if (!s) return;  // its error said, not hidden by the note
      if (note) toast(note.text, note.bad);
      learn('sessions', s);
      probeEvents();
      dlg.close();
      go(f.prompt?.trim() && project ? `#/project/${project}` : openHref(s));
      break;
    }
    case 'new-project': {
      const p = await actMaking(form, '/api/projects', { name: f.name, repo: f.repo, parent: f.parent || '', color: f.color || '', ...(f.host ? { host: f.host } : {}) });
      if (!p) return;
      learn('projects', p);
      if (f.start && hostAgents(hostOf(p)).includes('claude')) {
        learn('sessions', await act(api('POST', '/api/sessions', { name: f.name, project: p.id, cwd: f.repo, agent: 'claude' })));
      }
      probeEvents();
      dlg.close();
      go(`#/project/${p.id}`);
      break;
    }
    case 'worktree': {
      const err = form.querySelector('[data-error]'), submit = form.querySelector('button.primary');
      err.hidden = true;
      submit.disabled = true;
      submit.textContent = Number(form.dataset.copies) ? 'Creating, then copying…' : 'Creating…';  // a fetch and a checkout: seconds on a big repo
      let p;
      try {
        p = await api('POST', `/api/projects/${form.dataset.pid}/worktree`, { branch: f.branch, name: f.name || '' });
      } catch (x) {
        err.textContent = x.message;
        err.hidden = false;
        submit.disabled = false;
        submit.textContent = 'Create';
        return;
      }
      learn('projects', p);
      const note = worktreeNote(p);
      if (note) toast(note.text, note.bad);
      if (f.start && hostAgents(hostOf(p)).includes('claude')) {
        learn('sessions', await act(api('POST', '/api/sessions', { name: p.name, project: p.id, cwd: p.repo, agent: 'claude' })));
      }
      probeEvents();
      dlg.close();
      go(`#/project/${p.id}`);
      break;
    }
    case 'attach':
    case 'container': {
      const err = form.querySelector('[data-error]'), submit = form.querySelector('button.primary'), was = submit.textContent;
      const busy = text => { submit.disabled = !!text; submit.textContent = text || was; };
      err.hidden = true;
      let h;
      try {
        if (form.dataset.form === 'attach') {
          busy('Attaching…');
          h = await api('POST', '/api/containers', { attach: f.attach, name: f.name.trim() });
        } else {
          busy('Creating…');
          h = await api('POST', '/api/containers', { project: f.project, branch: f.branch.trim(), name: f.name.trim(), image: f.dockerfile ? '' : f.image.trim(), dockerfile: f.dockerfile || '', ports: f.ports, start: f.start, bypass: !!f.bypass, logins: !!f.logins });
        }
      } catch (x) {
        err.textContent = x.message;
        err.hidden = false;
        busy('');
        return;
      }
      if (!remoteHost(h.name)) S.hosts = [...(S.hosts || []), h];
      dlg.close();
      if (wide.matches && sideHidden) setSideHidden(false);
      go(wide.matches ? (workHash || '#/projects') : '#/projects');
      if (form.dataset.form === 'container' && f.start) boxWanted = { host: h.name, hash: location.hash, t: Date.now() };
      render();
      break;
    }
    case 'host-login': {
      const name = form.dataset.host, err = form.querySelector('[data-error]'), submit = form.querySelector('button.primary');
      const body = { password: f.password || '', fingerprint: f.fingerprint || '' };
      form.querySelector('[name=password]').value = '';  // not kept in the page either
      err.hidden = true;
      submit.disabled = true;
      submit.textContent = 'Logging in…';
      try {
        await api('POST', `/api/hosts/${encodeURIComponent(name)}/login`, body);
      } catch (x) {
        err.textContent = x.message;
        err.hidden = false;
        submit.disabled = false;
        submit.textContent = 'Log in';
        form.querySelector('[name=password]').focus();
        return;
      }
      dlg.close();
      toast(`Logged in to ${name}: connecting…`);
      break;
    }
    case 'add-computer': {
      const h = await act(api('POST', '/api/hosts', { ssh: f.ssh.trim(), name: f.name.trim() }), x => `Connecting to ${x.name}…`);
      if (!h) return;
      if (!(S.hosts || []).some(x => x.name === h.name)) S.hosts = [...(S.hosts || []), h];
      dlg.close();
      if (wide.matches && sideHidden) setSideHidden(false);
      go(wide.matches ? (workHash || '#/projects') : '#/projects');
      render();
      break;
    }
    case 'project-settings': {
      const r = await act(api('PATCH', `/api/projects/${form.dataset.pid}`, { name: f.name, ...('goal' in f ? { goal: f.goal } : {}), repo: f.repo, github: f.github, pr: f.pr || 0, parent: f.parent || '', color: f.color || '' }), 'Saved');
      if (r) dlg.close();
      break;
    }
  }
});

// Ctrl+Enter sends a reply from a textarea.
document.addEventListener('keydown', e => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && e.target.matches('form[data-form] textarea')) {
    e.preventDefault();
    e.target.form.requestSubmit();
  }
  // A phone's line: Enter, its keyboard's Send, sends. A new line is pasted or dictated (or Shift+Enter).
  if (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.isComposing && e.keyCode !== 229 && e.target.matches('.tellbar textarea')) {
    e.preventDefault();
    e.target.form.requestSubmit();
  }
});

// ---------------------------------------------------------------- context menu
// Right-click (or a long press on a phone) on a project in the explorer: its colour,
// rename, a sub-project or a session in it, its settings.

let menu = null;

function closeMenu() {
  menu?.remove();
  menu = null;
}

function openMenu(x, y, html) {
  closeMenu();
  menu = document.createElement('div');
  menu.className = 'menu';
  menu.setAttribute('role', 'menu');
  menu.innerHTML = html;
  document.body.append(menu);
  const r = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(4, Math.min(x, innerWidth - r.width - 4))}px`;
  menu.style.top = `${Math.max(4, Math.min(y, innerHeight - r.height - 4))}px`;
  menu.querySelector('button')?.focus({ preventScroll: true });
}

// `icon`: what the item makes, drawn as the Explorer draws it (asked for on 2026-12-18: New shell
// and New session looked alike in a menu): a shell's terminal, an agent's sparkle, a project's
// folder, a worktree's. A menu with one lines the other items up after it.
const MENU_ICONS = { shell: PROMPT, agent: SPARKLE, folder: FOLDER_ICON, worktree: WORKTREE_ICON, container: CONTAINER_ICON };
const menuItem = (act, label, data, key = '', cls = '', icon = '') => `<button type="button" role="menuitem"${cls ? ` class="${cls}"` : ''} data-act="${act}" ${attrs(data)}>${icon ? `<span class="mico ${icon}" aria-hidden="true">${MENU_ICONS[icon]}</span>` : ''}${esc(label)}${key ? `<kbd>${key}</kbd>` : ''}</button>`;

// A project with sub-projects: fold or unfold everything inside it, whichever is left to do.
function foldItems(p) {
  if (!kids(p.id).length) return '';
  const inside = subtree(p.id).filter(id => kids(id).length || proj(id)?.sessions.length);
  const open = inside.some(id => !folded.has(id)), shut = inside.some(id => folded.has(id));
  return `<hr>${open ? menuItem('fold', 'Fold everything inside', { pid: p.id, to: 'fold' }, 'Alt+click') : ''}`
    + (shut ? menuItem('fold', 'Unfold everything inside', { pid: p.id, to: 'unfold' }, open ? '' : 'Alt+click') : '');
}

function projectMenu(pid, x, y) {
  const p = proj(pid);
  if (!p) return;
  const item = menuItem;
  openMenu(x, y, `<div class="mhead">${esc(p.name)}</div>
    <div class="mlabel">Colour</div>${swatches(p.color, { pid: p.id })}
    <hr>${item('rename-project', 'Rename', { pid: p.id }, 'F2')}
    ${item('new-project', 'New sub-project', { parent: p.id }, '', '', 'folder')}
    ${item('new-shell', 'New shell here', { project: p.id }, '', '', 'shell')}
    ${item('new-session', 'New session here…', { project: p.id }, '', '', 'agent')}
    ${p.repo && p.branch ? item('new-worktree', 'New worktree…', { pid: p.id }, '', '', 'worktree') : ''}
    ${S.docker && !p.host && folderOf(p).path ? item('new-container', 'New container…', { pid: p.id }, '', '', 'container') : ''}
    ${foldItems(p)}
    <hr>${item('project-settings', 'Settings…', { pid: p.id })}
    ${item('delete-project', 'Delete project…', { pid: p.id }, '', 'danger')}`);
}

// A session's menu (asked for on 2026-12-16: a project's had Delete, a session's nothing to close
// it with): what its terminal's top bar does, from the Explorer and a project's Sessions card.
function sessionMenu(sid, x, y, inTree = false) {
  const s = sess(sid);
  if (!s) return;
  const item = menuItem;
  // Up or down past its neighbour, among its project's sessions: dragging without a mouse.
  const sibs = sessionList(s).filter(x => x.id !== s.id), at = sibs.filter(x => byOrder(x, s) < 0).length;
  const moves = (at > 0 ? item('move-session', 'Move up', { sid: s.id, to: 'up' }) : '')
    + (at < sibs.length ? item('move-session', 'Move down', { sid: s.id, to: 'down' }) : '');
  openMenu(x, y, `<div class="mhead">${esc(s.label)}</div>
    <div class="mlabel">Colour</div>${swatches(s.color, { sid: s.id })}
    <hr>${inTree ? item('rename-session', 'Rename', { sid: s.id }, 'F2') : item('rename', 'Rename…', { sid: s.id })}
    ${s.pin ? item('unpin', `Back from ${s.pin.bucket}`, { sid: s.id })
      : item('pin-waiting', 'Waiting on…', { sid: s.id }) + item('pin', 'Park', { sid: s.id, bucket: 'parked' })}
    ${moves ? `<hr>${moves}` : ''}
    <hr>${item('kill', 'Close…', { sid: s.id }, '', 'danger')}`);
}

document.addEventListener('contextmenu', e => {
  const leaf = e.target.closest?.('#side .trow.sess, #view .srow[data-sid], #view .tree .trow.sess');
  if (leaf && !e.target.closest('input') && sess(leaf.dataset.sid)) {
    e.preventDefault();
    sessionMenu(leaf.dataset.sid, e.clientX, e.clientY, leaf.classList.contains('trow'));  // in the tree, renamed in place
    return;
  }
  const head = e.target.closest?.('.tsec.host');
  if (head) {
    e.preventDefault();
    hostMenu(head.dataset.host, e.clientX, e.clientY);
    return;
  }
  const row = e.target.closest?.('.trow.proj');
  if (!row || e.target.closest('input')) return;
  e.preventDefault();
  projectMenu(row.dataset.pid, e.clientX, e.clientY);
});
addEventListener('resize', closeMenu);
addEventListener('blur', () => { if (!document.activeElement?.matches?.('.menu input[type=color]')) closeMenu(); });
document.addEventListener('scroll', e => { if (menu && !menu.contains(e.target)) closeMenu(); }, true);

// ---------------------------------------------------------------- drag and drop
// In the explorer, a project onto another to nest it, or above or below one to move it
// there; a session onto a project to move it, or above or below another session (in the
// explorer, or a list of a project's sessions) to put it there, in that session's project.
// Updates wait until the drop, so nothing moves under the pointer.

let drag = null;     // { kind: 'project' | 'session', id }
let dropAt = null;   // { el, how: 'into' | 'before' | 'after' | 'top' | 'loose', pid, sid }
let renderHeld = false;

function clearDrop() {
  for (const el of $$('.drop-into, .drop-before, .drop-after')) el.classList.remove('drop-into', 'drop-before', 'drop-after');
  dropAt = null;
}

function endDrag() {
  drag = null;
  clearDrop();
  document.body.classList.remove('dragging');
  if (renderHeld) { renderHeld = false; render(); }
}

document.addEventListener('dragstart', e => {
  const row = e.target.closest?.('[data-drag], .srow[data-sid]');
  if (!row) return;
  const kind = row.dataset.drag || 'session';
  drag = { kind, id: kind === 'project' ? row.dataset.pid : row.dataset.sid };
  e.dataTransfer.effectAllowed = 'move';
  e.dataTransfer.setData(`text/x-mute-${kind}`, drag.id);
  document.body.classList.add('dragging');
});

// What dropping the dragged item here would do, or null when it can't go here.
function dropTarget(e) {
  if (!drag) return null;
  const sec = e.target.closest?.('[data-dropzone]');
  if (sec) {
    const how = sec.dataset.dropzone;
    if (sec.dataset.host !== undefined && sec.dataset.host !== hostOf(drag.id)) return null;  // nothing moves between computers
    if (how === 'top' && drag.kind === 'project' && parentOf(proj(drag.id))) return { el: sec, how };
    if (how === 'loose' && drag.kind === 'session' && proj(sess(drag.id)?.project)) return { el: sec, how };
    return null;
  }
  // A session: the dragged one goes above it (top half) or below it, in its project.
  const leaf = e.target.closest?.('.trow.sess, [data-reorder] > .srow[data-sid]');
  if (leaf) {
    const s = sess(leaf.dataset.sid);
    if (drag.kind !== 'session' || !s || s.id === drag.id || hostOf(s) !== hostOf(drag.id)) return null;
    const r = leaf.getBoundingClientRect();
    return { el: leaf, how: e.clientY - r.top < r.height / 2 ? 'before' : 'after', pid: projOf(s), sid: s.id };
  }
  const row = e.target.closest?.('.trow.proj');
  if (row) {
    const pid = row.dataset.pid;
    if (hostOf(pid) !== hostOf(drag.id)) return null;
    if (drag.kind === 'session') return sess(drag.id)?.project === pid ? null : { el: row, how: 'into', pid };
    if (within(pid, drag.id)) return null;  // itself, or one of its own sub-projects
    // Top edge: before it. Bottom edge: after it, unless its children show below it.
    const r = row.getBoundingClientRect(), y = (e.clientY - r.top) / r.height;
    const open = row.querySelector('.tw[aria-expanded="true"]');
    return { el: row, how: y < 0.3 ? 'before' : y > 0.7 && !open ? 'after' : 'into', pid };
  }
  return null;
}

document.addEventListener('dragover', e => {
  const t = dropTarget(e);
  if (dropAt && (!t || t.el !== dropAt.el || t.how !== dropAt.how)) clearDrop();
  if (!t) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = 'move';
  dropAt = t;
  t.el.classList.add({ before: 'drop-before', after: 'drop-after' }[t.how] || 'drop-into');
});

document.addEventListener('drop', e => {
  const t = dropTarget(e), d = drag;
  endDrag();
  if (!t || !d) return;
  e.preventDefault();
  dropItem(d, t);
});
document.addEventListener('dragend', endDrag);

// The project a session shows under: '' for one in none (or in one that is gone).
const projOf = s => proj(s.project) ? s.project : '';
// The list `s` is in (its project's sessions, or those in none on its computer), in order, `s` included.
const sessionList = s => S.sessions.filter(x => projOf(x) === projOf(s) && hostOf(x) === hostOf(s)).sort(byOrder);

// The order that puts an item right before or after `target`, among `sibs` (in order, without the item).
function orderBeside(sibs, target, how) {
  const i = sibs.findIndex(x => x.id === target.id);
  const next = sibs[how === 'before' ? i - 1 : i + 1];
  return next ? (orderOf(target) + orderOf(next)) / 2 : orderOf(target) + (how === 'before' ? -1 : 1);
}

function dropItem(d, t) {
  if (d.kind === 'session' && t.sid) {
    const s = sess(d.id), target = sess(t.sid);
    if (!s || !target) return;
    const order = orderBeside(sessionList(target).filter(x => x.id !== s.id), target, t.how);
    const moved = projOf(s) !== t.pid;
    act(api('PATCH', `/api/sessions/${d.id}`, moved ? { project: t.pid, order } : { order }),
      !moved ? `Moved ${s.label}` : t.pid ? `Moved to ${proj(t.pid)?.name}` : 'Taken out of its project');
    return;
  }
  if (d.kind === 'session') {
    const to = t.how === 'loose' ? '' : t.pid;
    act(api('PATCH', `/api/sessions/${d.id}`, { project: to }), to ? `Moved to ${proj(to)?.name}` : 'Taken out of its project');
    return;
  }
  // A project goes inside another (last), next to one, or back to the top level (last).
  const target = proj(t.pid);
  const parent = t.how === 'into' ? t.pid : t.how === 'top' ? '' : parentOf(target);
  const sibs = kids(parent, hostOf(d.id)).filter(p => p.id !== d.id);
  let order;
  if (t.how === 'before' || t.how === 'after') {
    order = orderBeside(sibs, target, t.how);
  } else {
    order = sibs.length ? orderOf(sibs[sibs.length - 1]) + 1 : nowS();
  }
  if (t.how === 'into' && folded.has(t.pid)) setFolds({ [t.pid]: false });
  if (t.how === 'top' && foldedHosts.has(hostOf(d.id))) setFolds({}, { [hostOf(d.id)]: false });  // onto a folded computer's heading
  const name = proj(d.id)?.name;
  act(api('PATCH', `/api/projects/${d.id}`, { parent, order }),
    t.how === 'into' ? `${name} is now inside ${target.name}` : t.how === 'top' ? `${name} is a top-level project` : `Moved ${name}`);
}

// Drag the side panel's edge to resize it; a double-click puts it back.
{
  const grip = $('#grip');
  grip.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    e.preventDefault();
    grip.setPointerCapture(e.pointerId);
    const x0 = e.clientX, w0 = $('#side').offsetWidth;
    document.body.classList.add('resizing');
    const move = ev => {
      sideWidth = Math.round(Math.max(180, Math.min(innerWidth * 0.6, w0 + ev.clientX - x0)));
      document.body.style.setProperty('--side-w', `${sideWidth}px`);
    };
    const up = () => {
      grip.removeEventListener('pointermove', move);
      grip.removeEventListener('pointerup', up);
      grip.removeEventListener('pointercancel', up);
      document.body.classList.remove('resizing');
      setPref('sideWidth', sideWidth);
    };
    grip.addEventListener('pointermove', move);
    grip.addEventListener('pointerup', up);
    grip.addEventListener('pointercancel', up);
  });
  grip.addEventListener('dblclick', () => { sideWidth = SIDE_W; setPref('sideWidth', SIDE_W); render(); });
}

// ---------------------------------------------------------------- keyboard

let gPending = 0;
document.addEventListener('keydown', e => {
  if (e.defaultPrevented) return;
  const inTerm = e.target.closest?.('.xterm');
  if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k' && !inTerm) {
    e.preventDefault();
    openJump();
    return;
  }
  if (e.key === 'Escape' && menu) { closeMenu(); return; }
  // Alt+Shift+T and Alt+Shift+F work everywhere, as in webterm (in a terminal, termKeys has them), but not while typing.
  // Alt+Shift+J and K too, so going through what needs you doesn't depend on where the focus is.
  const anywhere = { KeyT: () => newShell(), KeyF: toggleSide, KeyJ: nextNeeding, KeyK: openJump }[e.code];
  if (e.altKey && e.shiftKey && !e.ctrlKey && !e.metaKey && anywhere && !inTerm && !dlg.open
      && !e.target.closest?.('input, textarea, select, [contenteditable]')) {
    e.preventDefault();
    anywhere();
    return;
  }
  if (e.key === 'Escape' && notesOpen) { closeNotes(); return; }
  if (e.key === 'Escape' && settingsOpen && !dlg.open) { closeSettings(true); return; }
  if (e.key === 'Escape' && route.name === 'file' && !inTerm && !dlg.open && !e.target.closest?.('input, textarea, select')) { go(fileBack(route.id).href); return; }
  if (inTerm || dlg.open || e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.('input, textarea, select, [contenteditable]')) return;
  const k = e.key;
  if (gPending && Date.now() - gPending < 1200) {
    gPending = 0;
    if (k === 'f') { ACTIONS.files(); e.preventDefault(); return; }
    const to = { i: '#/inbox', p: '#/projects' }[k]
      || [...PLUGINS].filter(([name, spec]) => plug(name) && spec.key === k && spec.view).map(([name]) => `#/${name}`)[0];
    if (to) { go(to); e.preventDefault(); }
    return;
  }
  const done = () => e.preventDefault();
  if (k === 'g') { gPending = Date.now(); return done(); }
  if (k === '?') { helpDialog(); return done(); }
  if (k === '/') { openJump(); return done(); }
  if (k === 'n') { newSessionDialog(here()); return done(); }
  if (k === 'b') { toggleNotes(); return done(); }
  if (k === ',') { ACTIONS.settings(); return done(); }
  if (route.name !== 'inbox') return;
  const { decisions, review } = inbox();
  const items = [...decisions, ...review];
  const curId = route.id && items.some(s => s.id === route.id) ? route.id : (wide.matches ? items[0]?.id : null);
  const cur = sess(curId);
  const i = items.findIndex(s => s.id === curId);
  if (k === 'j' || k === 'k') {
    const next = items[Math.max(0, Math.min(items.length - 1, i + (k === 'j' ? 1 : -1)))];
    if (next) go(`#/inbox/${next.id}`);
    return done();
  }
  if (!cur) return;
  if (cur.bucket === 'needs') {
    const n = cur.need || {};
    if (k === 'a' && (n.kind === 'permission' || n.kind === 'plan')) { answer(cur.id, 'allow'); return done(); }
    if (k === 'A' && n.kind === 'permission' && hasAlways(n)) { answer(cur.id, 'always'); return done(); }
    if (k === 'd') { answer(cur.id, 'deny'); return done(); }
    if (k === 'a' && n.kind === 'question' && qNow(n).review) { answer(cur.id, 'submit', undefined, undefined, qNow(n).i); return done(); }
    if (/^[1-9]$/.test(k) && n.kind === 'question') {
      const idx = Number(k) - 1;
      const { q, i, review } = qNow(n);
      if (review) return done();
      if (q?.multiSelect) {  // a number ticks its box, as in the terminal
        const box = $$('#view form[data-form="answer-multi"] [name=pick]')[idx];
        if (box) box.checked = !box.checked;
      } else if (idx < (q?.options || []).length) answer(cur.id, 'option', idx, undefined, i);
      return done();
    }
    if (k === 's') { ACTIONS.snooze({ sid: cur.id, minutes: 10 }); return done(); }
  } else if (k === 'e') {
    ACTIONS.seen({ sid: cur.id });
    return done();
  }
  if (k === 'o') { go(`#/t/${cur.id}`); return done(); }
  if (k === 'r') { view.querySelector('.detail form.tell textarea, .detail form.tell input')?.focus(); return done(); }
});

// ---------------------------------------------------------------- live state

function setConn(on) {
  const el = $('#conn');
  el.classList.toggle('off', !on);
  el.title = on ? 'Live: connected to the server' : 'Not connected to the server; retrying';
  el.setAttribute('aria-label', on ? 'Connected' : 'Not connected');
}

// The live state comes over one socket. A proxy, a sleep or a network change can leave
// it dead without closing it, and the page would wait for updates that never come: so it
// pings, and a socket that doesn't answer is dropped for a new one (the first message
// of a new one is the whole state).
let evRetry = 0, evWs = null, evProbe = null, evDeadline = 0;
function unprobe() { clearTimeout(evProbe); evProbe = null; }

// Another computer's sessions and projects can have any shape: what an agent runs there can put
// itself in its mute's place. Those the page can't draw are left out, and that is said, rather than
// stop the page for every computer.
let undrawn = '';
function takeState(msg, show) {
  S = msg;
  try { show(); undrawn = ''; return; } catch (e) {
    const far = (msg.hosts || []).map(h => h.name);
    for (const out of [...far.map(n => [n]), ...(far.length > 1 ? [far] : [])]) {
      S = { ...msg, sessions: msg.sessions.filter(s => !out.includes(s.host)), projects: msg.projects.filter(p => !out.includes(p.host)) };
      try { show(); } catch { continue; }
      const names = out.join(', ');
      if (undrawn !== names) { console.error(e); toast(`What ${names} says of its sessions makes no sense: they are left out`, true); }
      undrawn = names;
      return;
    }
    S = msg;
    throw e;
  }
}

function connectEvents() {
  const ws = evWs = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/events`);
  ws.onopen = () => { evRetry = 0; setConn(true); };
  ws.onmessage = e => {
    unprobe();
    const msg = JSON.parse(e.data);
    if (msg.type !== 'state') return;
    skew = msg.now - Date.now() / 1000;
    const first = !loaded;
    loaded = true;
    takeState(msg, () => {
      adoptPrefs();
      if (first) routeSide();  // the side panel's view, now that the server says which it was
      adoptFull();
      adoptSeen();
      adoptFolds();
      loadPlugins();
      render();
    });
    openWanted();
  };
  ws.onclose = () => {
    if (evWs !== ws) return;
    unprobe();
    setConn(false);
    evRetry = Math.min(evRetry + 1, 6);
    setTimeout(connectEvents, 400 * evRetry);
  };
}

function reconnectEvents() {
  unprobe();
  const old = evWs;
  evWs = null;
  if (old) { old.onclose = old.onmessage = null; try { old.close(); } catch {} }
  setConn(false);
  connectEvents();
}

// Asks the server for a word: with no answer within `ms`, the socket is taken for dead.
// A ping already out keeps its deadline when it is the sooner one.
function probeEvents(ms = 4000) {
  if (evWs?.readyState !== WebSocket.OPEN) return;
  try { evWs.send('ping'); } catch { return reconnectEvents(); }
  const at = Date.now() + ms;
  if (evProbe && evDeadline <= at) return;
  unprobe();
  evDeadline = at;
  evProbe = setTimeout(reconnectEvents, ms);
}

setInterval(() => probeEvents(10000), 15000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) probeEvents(); });
addEventListener('online', () => probeEvents());
addEventListener('pageshow', e => { if (e.persisted) probeEvents(); });

// What an action created, shown before the socket brings it (and if the socket is slow).
function learn(list, item) {
  if (!item?.id || !S[list]) return;
  const i = S[list].findIndex(x => x.id === item.id);
  if (i < 0) S[list].push(item); else S[list][i] = item;
}

// ---------------------------------------------------------------- plugins

// A plugin enabled in the server's config ([plugins.<name>]) comes in the snapshot, with its
// files: static/plugin.css and static/plugin.js of its folder. The script calls
// mute.register(name, spec), where everything in spec is optional:
//   title          what it is called ("VMs")
//   side           { icon (svg markup), title, view: () => html }: a button in the activity bar,
//                  and what the side panel shows while it is on. Without view, the button only
//                  opens its page, which then has the whole width (the side panel steps aside)
//   view(id)       its page, at #/<name> or #/<name>/<id>
//   status(id)     the status bar's right end on its page
//   nav            its label in the phone's bottom bar (to its page)
//   key            a letter: g <key> opens its page
//   actions        { act: data => … }, for elements with data-act="act" (and their data-* as data)
//   keepScroll     its items open in place: going from #/<name>/<a> to #/<name>/<b> keeps the scroll
//   badge()        a count for its activity bar button and its phone tab (0 or '' for none)
//   afterRender()  called after each render, to start or stop what the plugin does on screen
const PLUGINS = new Map();  // name -> spec
const RESERVED = new Set(['inbox', 'projects', 'project', 'sessions', 't', 'explorer', 'states', 'files', 'file']);
const loadedFiles = new Set();

// A registered plugin that the server still has.
const plug = name => (S.plugins || []).some(p => p.name === name) ? PLUGINS.get(name) : undefined;

function pluginHtml(spec, part, id) {
  try {
    return (part === 'side' ? spec.side.view() : spec[part](id)) || '';
  } catch (e) {
    console.error(`mute: plugin ${spec._name}, ${part}:`, e);
    return `<div class="page"><p class="empty">The ${esc(spec._name)} plugin failed: ${esc(e.message)}</p></div>`;
  }
}

function loadPlugins() {
  for (const p of S.plugins || []) {
    for (const [url, tag] of [[p.style, 'link'], [p.script, 'script']]) {
      if (!url || loadedFiles.has(url)) continue;
      loadedFiles.add(url);
      const el = document.createElement(tag);
      if (tag === 'link') Object.assign(el, { rel: 'stylesheet', href: url });
      else Object.assign(el, { src: url, onerror: () => toast(`Could not load the ${p.name} plugin's script`, true) });
      document.head.appendChild(el);
    }
  }
}

// Plugins' buttons and tabs go in the config's order, whichever script loads first.
function pluginAfter(selector, name) {
  const order = n => (S.plugins || []).findIndex(p => p.name === n);
  return $$(selector).find(el => order(el.dataset.plugin) > order(name));
}

function register(name, spec) {
  if (!/^[a-z][a-z0-9_-]*$/.test(name) || RESERVED.has(name) || PLUGINS.has(name)) {
    console.error(`mute: no plugin may be called ${name}`);
    return;
  }
  spec._name = name;
  PLUGINS.set(name, spec);
  for (const [act, fn] of Object.entries(spec.actions || {})) {
    if (act in ACTIONS) console.error(`mute: plugin ${name}: the action ${act} is mute's`);
    else ACTIONS[act] = fn;
  }
  if (spec.side) {
    const b = document.createElement('button');
    Object.assign(b, { type: 'button', title: spec.side.title || spec.title || name, innerHTML: spec.side.icon || name });
    if (spec.badge) b.insertAdjacentHTML('beforeend', '<b class="badge" data-badge hidden></b>');
    Object.assign(b.dataset, { act: 'activity', side: name, plugin: name });
    b.setAttribute('aria-label', spec.title || name);
    (pluginAfter('#activity [data-plugin]', name) || $('#activity .spacer')).before(b);
  }
  if (spec.nav && spec.view) {
    const a = Object.assign(document.createElement('a'), { href: `#/${name}`, textContent: spec.nav });
    Object.assign(a.dataset, { nav: name, plugin: name });
    if (spec.badge) a.insertAdjacentHTML('beforeend', ' <b class="badge" data-badge hidden></b>');
    const next = pluginAfter('#nav [data-plugin]', name);
    if (next) next.before(a); else $('#nav').append(a);
  }
  routeSide();
  render();
}

// What a plugin's script may use of the page.
window.mute = {
  register, api, act, toast, esc, btn, attrs, clock, age, short, shortPath, go, render, nowS,
  // What a plugin remembers, the same in every browser (nothing goes in the browser's storage):
  // pref('<name>.<key>', default), setPref('<name>.<key>', value; null forgets it).
  pref, setPref,
  get state() { return S; },
  get route() { return route; },
  wide: () => wide.matches,
  // Whether `name`'s page or its side panel is on screen, in a tab that is visible.
  showing: name => !document.hidden && (route.name === name || (wide.matches && side === name && !panelHidden())),
  // What the plugin's plugin.py put in `plugin.page`.
  config: name => (S.plugins || []).find(p => p.name === name)?.page || {},
};


// Ages ("2m ago") move on between updates.
setInterval(() => { if (!dlg.open) render(); }, 15000);
wide.addEventListener('change', render);
noteWork();
connectEvents();
