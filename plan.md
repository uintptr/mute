# Agent session manager: plan

Goal: a browser UI for running many Claude Code / Codex / opencode sessions at once, where it is obvious which ones need me, which are working, and which are waiting on something external, and where I can track more projects than I can with tabs.

Sketches: https://claude.ai/artifact/QfbyPDUC5VGoQ5citvpheH (page 1: terminal-first A–D, page 2: project-first E–G)

Status: round one built and tested; round two is using it for a day. The sketch canvas is deleted. The app is `mute` in this folder (see README.md); webterm is untouched.

## 0. Decisions to make

Taken as defaults so the build could start; each is easy to revisit in round two.

- [x] Direction: project-first (E–G) as the main screens, with the terminal views kept as a secondary "Sessions" mode (round 1's rail + terminal)
- [x] Base: a new app in this folder that reuses webterm's session layer (dtach + replay buffer) and xterm.js setup; webterm itself is not modified
- [x] Home screen: Inbox (E), since the point is "what needs me"
- [x] Summaries: no model in round one. Everything comes from hook data and the transcript: the question or command as asked, and the agent's own words just before it as "why it is asking". Free and never wrong; a model can be added later
- [x] Project: a named piece of work with sessions attached, optionally linked to a repo folder; the branch and GitHub repo are read from that folder, and the PR is found from the branch or set by hand

## 1. Sketches (before any code)

- [x] Round 1: state rail (A), board (B), attention queue (C), phone (D)
- [x] Round 2: decision inbox (E), projects (F), one project (G)
- [x] Replace real project, repo, branch, PR and host names with placeholders
- [x] Third-party review of the canvas: skipped, the running app replaces the sketches
- [x] Add a "Terminals" area for plain shells with no agent: built in the app (Sessions → Shells) rather than sketched
- [x] Add the build view: built in the app (project page → Watching for you → Log on a failing check, "open" on every check)
- [x] Empty states: built in the app (inbox zero, no projects, no sessions, no checks)
- [x] "Start a project": built in the app (New project → goal, folder, "Start Claude with the goal")
- [x] Phone version of the project-first screens: built in the app (bottom nav, one column, list → detail)
- [x] Pick the final direction: iterate on the running app instead of the sketches
- [x] Delete the canvas (done)

## 2. State model

- [x] Define the session states: needs me, working, waiting on external, done, parked (plus "snoozed", and "shell" for terminals with no agent)
- [x] Define what moves a session between states, automatically and by hand (`Session.on_hook` in `server.py`; a scripted test of 20 transitions passes)
- [x] Define an inbox item: permission, question, plan to approve, finished (also: API error, MCP input request, terminal bell)
- [x] Define the project record: goal, repo, branch, PR, stage, sessions attached
- [x] Decide where state is stored and how it survives a server restart: `state/sessions.json`, `state/projects.json`, `state/notifications.json`; shells live in dtach, so a restart re-attaches (tested)

## 3. Detection

- [x] Claude Code hooks report state per session (prompt submitted, permission asked, question asked, turn finished, session ended). Tested with a real Claude Code 2.1.347 session
- [x] Hooks load only inside mute: `claude --settings state/claude-hooks.json`, added by mute when it starts Claude, and by a `claude` shell function exported into mute's bash sessions when you type `claude` yourself (your alias included; tested). Nothing global is installed
- [x] Pass the session id into each shell so a hook knows which session it is in (`MUTE_SESSION`, `MUTE_URL`, `MUTE_BIN`)
- [x] Fallback from the terminal itself: bell and OSC 9/777 notifications → needs you; output after you typed → working; quiet 8 s → your turn. Tested with a real opencode 1.18.35: its start-up screen and xterm.js answering its queries do not count as work, a typed prompt does
- [x] "Waiting on external": a small command the agent calls to declare it (`mute-state waiting "CI on #482"`), plus drag-and-drop by hand. Also automatic when a turn ends with a scheduled wakeup pending (background tasks did too until 2026-12-17: the user asked for those to end as finished, without "1 background task(s) running" after the name). Agents learn about it from `~/.claude/CLAUDE.md` (mute-only paragraph)
- [ ] Codex: **blocked**, Codex is not installed here. Until then it gets the terminal fallback (it is launched as `codex '<prompt>'`)
- [x] opencode 2.x reports through a plugin of mute's in its terminal, `bin/opencode-mute`, loaded in mute's sessions only (`OPENCODE_CLI_CONFIG_CONTENT`): states, last words, permissions and questions answered from the page, Stop, messages, its conversation resumed after a restart, on other computers too (asked for on 2026-12-29, before publishing). Tested with a real opencode 2.6.4 and a stand-in model.

## 4. Acting without the terminal

- [x] Answer a permission prompt from the page (Allow / Always / Deny typed into the session). Tested live: the option numbers are read off the screen, and nothing is sent unless the prompt is on screen
- [x] Answer a multiple-choice question from the page (tested live)
- [x] Send a free-text reply, or queue one while the agent works: it is typed in when the turn ends (tested with scripted hooks)
- [x] Always show the raw command under a summarised question
- [ ] Not tested live yet: approving a plan (ExitPlanMode) from the page. It is built ("answer in your own words" is tested live since 2026-12-16, in `tests/questions_live.py`)
- [x] A question in several parts, and multiple-choice questions: answered on the page one at a time, with the review's Submit at the end (2026-12-16; before, only the first part was)

## 5. GitHub watching

- [x] Poll PR, checks and review state per project with `gh` (every 60 s, `--gh-poll`; "Check now" on the page). Tested read-only on a public PR (cli/cli#15349, 31 checks)
- [x] Derive the stage track (Plan → Build → PR open → CI → Review → Merged)
- [x] Wake the agent when a watched check or review changes (per-project switch, off by default: types "[mute] CI failed… Carry on from there." into an idle Claude session)
- [x] The branch's latest build in the project's strip (asked for on 2026-12-16): the newest run started by hand, its status, times, commit (flagged when the folder has moved on) and a Log when it failed; only shown, no note or Wake. Tested on canned runs through `tests/fake/bin/gh` (Chromium and Firefox, desktop and phone) and read-only on a real branch
- [x] Show a failing job's log (`gh run view --log-failed`, last 400 lines), or link to it. Passing checks fold into one line

## 6. UI build

- [x] Server pushes state changes to the browser live (one WebSocket, no polling)
- [x] Home screen from the chosen direction (Inbox: decisions, then things to review)
- [x] Full terminal view (xterm.js), one click from anywhere
- [x] Plain shells area
- [x] Count of sessions needing me in the window title and favicon
- [x] Keyboard shortcuts: jump to session (Ctrl+K), next that needs me (j/k), allow (a), deny (d), options 1–9, `?` lists them
- [x] Phone layout (checked at 390 px)

## 7. Notifications

- [x] Bell in the top bar: notes from agents (`mute-notify "msg" -t title -u url`), from mute ("X is waiting on you" after 10 min, CI/review changes), and from ntfy topics you subscribe to (one of them can carry Slack mentions), each with its link
- [x] Unread for 5 minutes → pushed to the phone with `ntfy_send` (tagged `mute`, so mute does not read its own pushes back). Tested with a fake `ntfy_send`; the real one is configured in `~/.config/mute/config.toml`
- [x] mute pushes to ntfy itself (asked for on 2026-12-28, "so we don't have to shell out"): `push_url`, a topic's address, instead of `push_cmd` and `push_topic`; a push that fails for want of a network is tried again. `tests/push_test.py`, on a stand-in ntfy server
- [x] `~/.claude/CLAUDE.md`: inside mute, agents notify through `mute-notify` and declare waits with `mute-state`; outside mute nothing changed
- [x] Snooze per session (10 min, from the inbox or the terminal's answer bar)
- [x] Pushes link back to mute: `public_url` in the config

## 8. Open questions

- [x] Does a public canvas link expose its version history? Moot: the canvas is deleted
- [ ] Cost and accuracy of summaries if a model writes them
- [x] How to handle sessions on more than one machine (mac and this host): one mute controls the others over SSH (round two, "Other computers")
- [x] Access control once this is reachable from anywhere: host-name allowlist, no cross-origin actions, optional `--token`, `--allow` IP list (as webterm's ALLOW). Binds to 127.0.0.1 unless told otherwise

## 9. Round two (to decide)

- [ ] **Now**: try it for real, moving from webterm to mute for a day, with webterm as the fallback; note what gets in the way
- [x] Server settings are command-line arguments (`--address`, `--port`, `--allow`, `--hosts`, `--token`/`--token-file`, `--config`, `--state`, `--gh-poll`) instead of `MUTE_*` variables
- [x] Reach it from anywhere (`public_url` in the config, so pushes link back)
- [x] opencode plugin (section 3), 2026-12-29
- [ ] Codex once installed
- [x] Default port 1984 (was 7700)
- [x] Folder suggestions in the Folder fields, from `[projects] folders` in the config (globs allowed); replaced on 2026-12-16 by:
- [x] The Folder fields complete as they are typed, like the shell's Tab, on whichever computer the field is for, and the config's list is gone (asked for on 2026-12-16)
- [x] IDE layout: activity bar, resizable side panel (Inbox, Explorer tree, Sessions by state), status bar
- [x] Sub-projects: drag a project onto another in the Explorer, or pick "Inside" in the project dialogs
- [x] Rename in the Explorer: double-click a name or press F2; sessions also in Sessions by state (only the copy clicked becomes a box)
- [x] Project colours: right-click menu in the Explorer, or the project dialogs; sub-projects show their parent's
- [x] Notes leave the bell (marked read, not pushed) when their session closes, its question is answered, or their project is deleted; on startup, notes of sessions that ended meanwhile too
- [x] A pull request followed by several projects gives one note per change, not one per project (2026-12-16: PR #1226 was followed by three projects, two in one folder); each project's log still has it (`pr_notes_test.py`)
- [x] A project page's breadcrumb shows its folder, then its repo (a link) and branch, then "also:" the projects in the same folder or on the same PR (2026-12-16; `crumb_ui.py`)
- [x] Folders in the home folder are shown without `~/`, the home itself as `~`, others in full, everywhere a folder is shown; Folder boxes keep `~/` (2026-12-16)
- [x] Alt+click on a project's chevron folds or unfolds everything inside it; its menu has Fold / Unfold everything inside (2026-12-16; `fold_ui.py`)
- [x] A computer's group in the Explorer ("Projects @ name") folds with a click on its heading; Alt+click its projects too; folded, it counts what waits on you (2026-12-16; `remote_ui.py`)
- [x] A session's right-click menu, in the Explorer and a project's Sessions: Rename, Waiting on…, Park (or Back), Close… (2026-12-16: only projects had one; `fold_ui.py`)
- [x] New worktree: a branch of a project's repo in `<repo>-worktrees/<branch>`, with a sub-project there; deleting it can remove the worktree, never with changes or a session in it; on other computers too (2026-12-16; `worktree_test.py`, `worktree_ui.py`, `remote_test.py`)
- [x] The to-review dot on the session, not its project's folder (asked for on 2026-12-18: an amber dot stayed on folders without saying which session): a dot on the icon of a session whose turn finished and that wasn't seen; folders show their dot only when folded. `tests/kinds_ui.py` (Chromium and Firefox)
- [x] A finished turn is seen once its session is opened or its terminal clicked, as an email is read (asked for on 2026-12-18): from the Explorer, the Sessions card, the jump list, Open terminal; not a reload, not the Inbox's list. `tests/kinds_ui.py` (Chromium and Firefox)
- [x] A folded folder's dot stands for everything inside it, all the way down (asked for on 2026-12-18): the outermost folded folder shows a sub-project's unseen turn; amber before working, working before waiting. `tests/kinds_ui.py` (Chromium and Firefox)
- [x] A click on a project's name folds or unfolds it, and opens its page, as in VS Code (asked for on 2026-12-18; the user picked this over a click that only folds): Alt+click for everything inside, a double-click still renames, a phone's tap only opens. `tests/fold_ui.py` (Chromium and Firefox)
- [x] Telling an agent what to do next from a phone (asked for on 2026-12-21: typing into Claude Code there was very hard): the line is a bar at the bottom, of a project's page and under an agent's terminal (the user chose both), above the tabs, outside what scrolls, in a 16 px field (iOS zooms into a smaller one); not while the agent asks for a permission, a question or a plan. The session picked in the line's menu no longer goes back to the first at the next update (wide screens too). The phone's space for the tabs now counts an iPhone's home-indicator area. `tests/tellbar_ui.py` (Chromium and Firefox). Not yet tried on a real phone's keyboard
- [x] The Inbox and project pages came up blank with a permission, a question or a plan waiting (2026-12-21, from the phone's bar: a second `tellForm` replaced the Inbox's; now `wordsForm`). `tests/inbox_ui.py` (Chromium and Firefox), and `tests/js_test.py` refuses a function declared twice
- [x] Changes (asked for on 2026-12-21): a card on a project's page and on a finished turn's in the Inbox: the files changed in the folder, not committed or since origin's default branch, each with its diff; on other computers too. `tests/changes_test.py`, `tests/changes_ui.py` (Chromium and Firefox), `tests/remote_test.py`
- [x] Screenshots and files given to a session (asked for on 2026-12-21): pasted or dropped on its terminal, or attached to the line that tells an agent what to do next (a phone's bar too). `tests/files_test.py`, `tests/files_ui.py` (Chromium and Firefox), `tests/image_live.py` with a real Claude. Not yet: a real iPhone, and ⌘V on the Mac
- [x] Settings behind a gear at the bottom left (asked for on 2026-12-22): text sizes (wide screens and phones apart), font, cursor, copy on select, wrapped lines, the push switch, this computer's name. `tests/settings_ui.py` (Chromium and Firefox)
- [x] A project's files, to read (asked for on 2026-12-22; read-only was the recommendation): Files in the activity bar, a tree with what git says of each file, a file in the main area with colours, the files named in a terminal as links, files by name in the jump list, a link on a phone's project page, other computers too. `tests/browse_test.py`, `tests/browse_ui.py` (Chromium and Firefox), `tests/remote_test.py`. Not yet: a Mac (the folder a program is in comes from `lsof` there). Left out: editing, and searching inside files
- [x] More height for a terminal in its project's page (asked for on 2026-12-21): the head and the strip are a line each, about 100 px instead of 285. `tests/terminal_ui.py`
- [x] Small annoyances (asked for on 2026-12-21): links in terminals open, find (Ctrl+Shift+F, ⌘F), Alt+Shift+J goes to the terminal rather than the Inbox, and to finished turns after decisions, the top bar names the key that works in a terminal, the jump list forgives typos and runs commands, queued messages show and can be taken back. `tests/terminal_ui.py`, `tests/files_ui.py` (Chromium and Firefox)
- [x] Nothing kept in the browser (asked for on 2026-12-19): the side panel's view, width and hidden state, Slack's seen marker and "For me only", the VMs' row height, sort and column widths go to the server's settings (`/api/prefs`), the same in every browser; the old Full screen hand-over from the browser is gone. `tests/storage_ui.py` (Chromium and Firefox) fails on any use of the browser's storage
- [x] The Explorer's folds kept by the server, not the browser (asked for on 2026-12-19: clearing the browser's data lost them): projects and computers' headings, the same in every browser, a fold in one shown in the others at once. `tests/fold_ui.py`, `tests/remote_ui.py` (Chromium and Firefox)
- [x] Renaming a project in the Explorer takes a quick double-click, within 250 ms (asked for on 2026-12-18: clicking twice to fold and unfold renamed it too often). `tests/fold_ui.py` (Chromium and Firefox)
- [x] Issue #1 (2026-12-18), worktrees beside Claude Code's: a new worktree gets what `.worktreeinclude` lists and git ignores, cloned where the disk can (APFS, btrfs, XFS), else plainly up to 100 MB a path, said in the dialogs and after; on a Mac, Frees counts only what isn't shared with a clone (`getattrlist`'s private size), du elsewhere; CLAUDE.md: the old no-worktrees reason dropped, the hook's shared naming rule written down. `tests/worktree_test.py`, `tests/worktree_ui.py` (Chromium and Firefox), `tests/remote_test.py`
- [ ] Issue #1 on the Mac: run `tests/worktree_test.py` there (the clone and the private-size Frees run only on macOS), and New worktree on a repo with the real toolchain
- [x] Stray `^[[?1;2c^[]11;rgb:0000/0000/0000^[\…` in terminals (seen on 2026-12-18): a page opening a terminal (or reloading, or reconnecting after mute restarts) answered again every question in the replayed output, Claude Code's start-up ones included, typing the answers into what ran by then. Answers made while reading the replay are dropped now. `tests/replies_ui.py` (Chromium and Firefox)
- [x] A new session showed up only after a long wait: the page now shows what it creates from the server's reply, pings its events socket (every 15 s, on returning to the tab, after starting something) and replaces it when it goes silent; static files are sent with `Cache-Control: no-cache`
- [x] Delete project did nothing when confirmed from Settings (and after an earlier "yes", deleted without waiting for the answer): a dialog that replaces another now ignores the old one's late close event, and every dialog starts with no answer. Delete project is also in the Explorer's right-click menu
- [x] Logging: `state/mute.log` (rotated) and the terminal; requests that change something and every refusal with its reason and client, pages and terminals connecting, session states, notes, ntfy and GitHub trouble; `--debug`, `--log`
- [x] Marking a note read: a failure now says so (it was silent), and a sign-in proxy turning requests away says to reload
- [x] One-click shells, as webterm's +: `+ New shell` in the top bar (▾ for the dialog), `Alt+Shift+T` everywhere, the side panels' icons, the project page, "New shell here" in the Explorer menu; it starts next to what is on screen
- [x] Resume earlier Claude conversations: a Conversation list in New session (`claude --resume <id>` with mute's hooks, in the folder it started in); one still open in another Claude can't be picked
- [x] Sessions come back after the computer restarts (asked for on 2026-12-16): same id, name, project and log, a shell in its folder, Claude resumed in its conversation, a cut-off turn to review. Also when the sessions die a moment before mute, as at a shutdown. Tested with a real Claude (`restore_live.py`, its own mute) and on another computer through the fake ssh (`remote_test.py`). Not yet: a real reboot of the Mac or the Chromebook
- [x] Plugins: optional parts in `plugins/<name>/`, loaded only when the config has `[plugins.<name>]` (their settings in that table); a broken one is left out and the bell says why
- [x] VMs plugin: a script of the user's, vmtop.py, as a page (activity bar under Sessions, `g v`, phone tab): table by Google Cloud and Mac, one-hour graphs, cost, notes, a VM's details; polls only while shown. Tested on a fake vmtop and on the real one (read-only, no SSH). Rows resize together by their bottom edge (graphs grow with them; kept per browser); columns sort (click a heading) and resize (drag its edge); the OS is three columns, Platform / Arch / Version
- [x] New project asks for no goal (the user does not use it); "Start Claude in the folder" starts it with no prompt. A goal set earlier still shows, and can be edited in Project settings
- [x] A project's folder is set or changed from its page: double-click "no folder" (or the path) at the top, one tap on a phone
- [x] `[projects] default_folder` (asked for on 2026-12-15): where a session with no folder starts, and New project's Folder to begin with
- [x] A project's PR status as GitHub says it (Draft, Ready for review, Approved, Changes requested, Merged, Closed) by its name, on its card, in Watching for you and the status bar; a draft is not counted as waiting on review
- [x] A project's session opens inside the project's page on wide screens (`#/project/<p>/<s>`), with Full screen and Hide; phones keep the terminal alone; while it is open, the main column is the terminal alone (the project's sessions, log and plan come back with Hide)
- [x] Project folders blue (#42A5F5) or the project's colour: filled when closed, an outline when open; status as the corner dot
- [x] Slack plugin (`plugins/slack/`): slackntfy's `--monitor` feed as a page (activity bar under the VMs, `g m`, phone tab): conversations latest first, one feed or one conversation, Slack's formatting, ping reasons and "For me only", threads read on demand, links to Slack (open, or copy the link); new messages counted per browser, the ping count on its button. Read only. Tested on a fake slackntfy (desktop and phone, Chromium and Firefox) and on the real Slack (read only)
- [x] Plugins can put a count on their activity bar button and phone tab (`badge()`); their buttons follow the config's order
- [x] No drag-and-rename hint under the Explorer (the user didn't want it; the README and the `?` help keep it)
- [x] The Explorer's button, on the Slack or VMs page, goes back to the project or terminal that was open before (it used to leave the Slack page in the main area)
- [x] No Inbox button in the activity bar (the user didn't use it): on a wide screen the Inbox is a page with its list beside the item (status bar counts, `g i`), and mute opens on the projects; the phone keeps the Inbox as its home
- [x] Emoji from a picker window (ChromeOS, GNOME, macOS): a rename box no longer closes when the picker takes the focus, and the terminal no longer drops an emoji picked after the picker's shortcut
- [x] Slack: Mark read (a conversation's page, ✓✓ on its row) and Mark all read, in Slack itself: the read marker only moves forward, a conversation whose marker Slack does not give is left alone, and what came after the page's `seq` stays unread. Thread markers are not touched. Tested on the fake (each case, logged marks), not against the real Slack
- [x] No Sessions by state in the side panel (the user didn't use it): wide screens send `#/sessions` and the status bar's working/waiting to the Explorer; the phone keeps its Sessions page. The phone's five tabs fit 390 px (plain totals hidden there)
- [x] No Sessions tab on the phone either (2026-12-16): Projects lists every session; `#/sessions` goes there; the bottom bar is Inbox, Projects and the plugins'. A phone terminal's ← goes to its project
- [x] A sub-project without a folder of its own starts its shells and sessions in its parent's (the nearest up the tree), and follows it when it changes; New sub-project leaves the folder empty for that; its page shows the folder it works in. Branch and PR stay its own folder's
- [x] VMs: an Owner column (2026-12-16): the `owner` label (a session's hex left out), a UTM VM's from its name, else who created it from the audit log (once per VM, through gcloud). Sorts; on the phone cards and in a VM's details. Tested on the fake vmtop and a fake gcloud (Chromium and Firefox) and read-only on the real project (nine labels, one VM made by hand found in the audit log)
- [x] VMs: mute's own, instead of vmtop.py (asked for on 2026-12-28, after a change there broke the page): `gce.py` asks Google Cloud for the VMs, their graphs and prices, for any project; `extra` names a program of the user's for the rest (the Macs, what the test VMs measure of themselves), which stays out of this repo. A VM's details have its labels; Windows images made by hand are named (Windows 10), a Hyperdisk's IOPS and throughput are priced; the graphs of VMs measured now and those Cloud Monitoring gives late each reach their right edge. Tested on a fake Google (`tests/vms_test.py`; `tests/vms_ui.py` in Chromium and Firefox) and, read-only, beside vmtop's own numbers on the real VMs (the same) and on 2,147 machine types' prices
- [x] The VMs table takes the whole width: no VMs side panel (the user didn't use it); on the VMs page the side panel steps aside until another activity button or Alt+Shift+F asks for it. Alt+Shift+F works outside terminals too
- [x] A LaunchAgent for the Mac (`services/launchd/ca.uintptr.mute.plist`, through `services/launchd/run`): Homebrew's Python from a venv rather than uv, so sessions can drive UTM; PATH, LANG and 1048576 open files set; tested as a throwaway agent on 7712 (sessions survive kickstart and bootout, `utmctl list` works from a session, LAN reachable)
- [x] A systemd user service for Linux (`services/systemd/mute.service`, beside the LaunchAgent in `services/`): uv's shebang, `KillMode=process`, PATH with `~/.local/bin`, ubw's agent, 524288 open files; tested as a throwaway unit on 7712 (the session survives restart and stop, comes back after dying behind a stopped mute)
- [x] `services/install.py`: installs the LaunchAgent or the systemd unit from templates (`@MUTE_DIR@`, `@NAME@`, `@ARGS@`; no `~/.Misc` in the files), with `--name`, `--dry-run`, `--uninstall`; tested on Linux as `mute-sdtest` on 7712. Not yet on a Mac: only the plist's rendering was tested
- [x] Reorder sessions within a project (asked for on 2026-12-16): drag onto the top or bottom half of another session (Explorer, Sessions card, "Not in a project"), or Move up / Move down in its menu; `order` on the server, kept through restarts, also on other computers. `tests/reorder_ui.py`; Chromium only here (no Playwright Firefox on the laptop)
- [x] Session colours (asked for on 2026-12-16): the project swatches in a session's menu; its rows and terminal bar tinted; kept through restarts, also on other computers. `tests/colors_ui.py` (Chromium), a check in `remote_test.py` and `nohooks_test.py`
- [x] `[claude] hooks = false` turns mute's hooks off (asked for on 2026-12-16): Claude read from the terminal; its conversation id from `~/.claude/sessions/<pid>.json`, so a restart still resumes it. `tests/nohooks_test.py`. Set in the real config; takes effect when mute restarts
- [x] Other computers follow their own `~/.claude/CLAUDE.md` too, after ours (asked for on 2026-12-16): the copy mute sends ends with `@~/.claude/CLAUDE.md`. Reaches the other computers once the real mute restarts (then a new Claude there)
- [x] Claude's hooks back on in the real config (2026-12-21, the user's choice: with them off, a question looked like a finished turn and no last words showed; `~/mute` is now a link to `~/dev/mute`, so the old paths work). The real mute was restarted; Claudes started before keep running without them until started again
- [ ] On the Mac, after pulling: `services/install.py -- <the arguments it had>` (replaces the old symlink to `launchd/`, which is gone, and reloads the real mute)
- [x] Other computers (asked for on 2026-12-15): Add a computer (the Explorer's header) copies mute, uv and the Claude settings into `~/.mute-remote` there over SSH, starts it with `uv run` (uv's own Python), downloads the same Claude Code, and reaches it through an SSH tunnel to a unix socket. Its projects and sessions show under "Projects @ name"; requests, terminals and notes go through this mute. `bin/mute-dtach` stands in for dtach there. Tested on the Mac against itself through `tests/fake/ssh` (`remote_test.py`, `remote_ui.py` in Chromium and Firefox)
- [x] Other computers on a real Linux: `tests/linux-box` (amd64 Debian 13 in Docker, no curl, python3 or procps) and `tests/remote_linux.py`, through a real ssh. It found two bugs, fixed: Debian's /etc/profile dropped mute's `bin` and Claude from PATH (bash now starts there with mute's rcfile), and uv's Python had no CA certificates for the Claude download (certifi)
- [x] Exit full screen (2026-12-16): a button in a full-screen terminal's top bar, back to its project's page with the terminal in it (the project name in front of the session's was the only way, and was not found)
- [x] Full screen is remembered per session (2026-12-16): one put in full screen opens so from the Explorer and every link, after a reload too, until its Exit full screen; other sessions open in their project
- [x] Full screen kept by the server, not the browser (asked for on 2026-12-16: lost when the browser's data was cleared, unknown to another browser): `full` in sessions.json, kept through restarts and on other computers; a browser's old `mute.full` list was handed over (until 2026-12-19). `tests/project_terminal.py` (a second browser), `nohooks_test.py`, `remote_test.py`
- [x] Pushing to the phone turned off from the page (asked for on 2026-12-19): "Push to my phone" at the top of the bell's panel, kept by the server (`state/settings.json`), so every browser and a restart agree; the bell is crossed out while it is off, and notes still collect there. Turned back on, only notes that arrive after that are pushed. `tests/push_test.py`, `tests/push_ui.py` (Chromium and Firefox)
- [x] Quiet hours for pushes (asked for on 2026-12-17): 17:00 to 08:00 unless `[ntfy] quiet_start` / `quiet_end` say otherwise (both "" for none); nothing pushed between them, notes held and pushed when they end if still unread. The test server has none. `tests/quiet_test.py`
- [x] A terminal open while mute restarts comes back with its screen (asked for on 2026-12-17: it stayed blank until Ctrl+L and Enter): its recent output is kept through the restart, and the program in it is made to draw again (a real size change, which Claude Code needs). `tests/restart_screen_test.py`, with a real Claude too
- [x] Worktrees removed to free the disk (asked for on 2026-12-17: some laptops run low): Delete project on a worktree's project says the space it frees, closes the sessions in it, and lists its uncommitted changes, thrown away only when Discard them is ticked; the repo's page has a Worktrees card (every worktree, made by mute or by hand: branch, project, sessions in it, Measure sizes, Remove…, Prune for folders already gone). On other computers too. `worktree_test.py`, `worktree_ui.py` (Chromium and Firefox), `remote_test.py`
- [x] New session in a new worktree (asked for on 2026-12-17): for a project in a git repo, a switch and a branch field make the worktree and its sub-project, then start the session there. `worktree_ui.py`
- [x] A worktree's project has its own folder icon (asked for on 2026-12-17): a branch in the folder, cut out of it when filled, in the project's colour; its row's tooltip says whose worktree it is. `tests/worktree_ui.py`
- [x] This computer renamed from the page (asked for on 2026-12-17): double-click its name in the top bar (or F2), or "Rename this computer…" in its heading's menu; kept by mute in `state/settings.json`, empty gives back the hostname, which stays what mute checks addresses against. `tests/name_ui.py` (Chromium and Firefox)
- [x] A favicon of its own (asked for on 2026-12-18; picked from four drawn): the `>` and sparkle, the sparkle green when all is quiet and blue while a session works, an amber square with the count when sessions need you; a fixed copy for before the script and bookmarks, and a 180 px PNG for a phone's home screen. `tests/favicon_ui.py` (Chromium and Firefox)
- [x] New shell and New session told apart in menus (asked for on 2026-12-18): the terminal icon and the sparkle before them, a folder before New sub-project and New project, the worktree icon before New worktree, in a project's menu and a computer's; the other items line up. `tests/kinds_ui.py`, `tests/worktree_ui.py` (Chromium and Firefox)
- [x] Shells and LLM sessions told apart at a glance (asked for on 2026-12-17): a terminal icon (`>_`, New shell's) for a shell, a sparkle for an agent, in the state's colour where the dot was; it follows Claude starting and exiting in a shell. `tests/kinds_ui.py` (Chromium and Firefox)
- [x] Other computers follow this one's Claude and uv as they update (asked for on 2026-12-16), with nothing restarted there: Claude within a ping (15 s), installed beside the old one, `claude-bin/bin/claude` repointed, so the next `claude` there is the new one; uv replaced at the next connection. `tests/remote_update_test.py`. Not yet seen on `release` with a real Claude update
- [x] Other computers by password (2026-12-16): a computer that refuses the key, or that ssh has no host key for yet, shows Log in… (and stops retrying by itself); the password logs in once, through mute-askpass, and is kept nowhere: one ssh master stays, which mute's ssh and the tunnel go through, outliving a restart of mute, until it drops (then the page asks again) or Log out. The first time, the host key's fingerprint is shown to check, and only that key is accepted. Tested with the real ssh against a password-only test server (`tests/password_live.py`, Chromium and Firefox): host key, wrong fingerprint, wrong password, a shell, the password in no file, a restart, Log out, removal
- [x] Sessions on another computer keep working when mute updates (2026-12-21: "mute-hook: not found" at every tool call there): the older version's folder there becomes a link to the new one instead of being deleted. `tests/remote_update_test.py`
- [x] Send on a phone (2026-12-23: "doesn't work very well and spawns a pop-up"): while the project's only agent asked something, Send got a refusal, and is Answer now, which goes to the question; the paperclip, which took taps meant for Send and opened the photo picker, moved to the bar's left end; a double tap sends once. And answering from a phone works again: 32 of 33 were refused, since Claude draws a bar before a question's lines, or when a short screen scrolled the question away. `tests/narrow_test.py`, `tests/tellbar_ui.py` (Chromium, Firefox and WebKit), `tests/questions_live.py` at 47 columns. Not tried on the real iPhone yet
- [x] The phone, first batch (2026-12-23, "is there a way we could improve the mobile experience"): Stop while an agent works; Esc, Tab, arrows, Enter and Ctrl+C under a terminal; a message box that grows and keeps its draft on the server; no field an iPhone zooms into; one + in the top bar. `tests/phone_ui.py` (Chromium, Firefox and WebKit), `tests/stop_test.py`, `tests/stop_live.py`. Not tried on the real iPhone yet
- [x] A review of that batch (2026-12-27): 17 findings, all fixed. Messages lost, merged or sent to another agent around Stop, Esc, a denial's note and drafts; the agents' menu; the WebKit runs of `phone_ui.py`, which were Chromium's until then. `tests/line_ui.py` (new), `tests/stop_test.py`, `tests/stop_live.py`
- [x] An older session's scrollback on a phone came out in scraps, replayed at the phone's width rather than the one it was written at; and two pages open on a session fought over its size (2026-12-27). `tests/widths_ui.py`, `tests/restart_screen_test.py`. Older text still breaks inside words there: the chat view, below, is the way to read it
- [x] Sessions wait for ubw after the computer restarts (asked for on 2026-12-27, after a reboot where `claude --resume …` was typed at ubw's password prompt in 11 sessions, no Claude started and their conversations were forgotten): the page is up at once, one password brings everything back, and a command is typed only once its shell is at its prompt. `tests/unlock_test.py`, `tests/unlock_ui.py` (Chromium, Firefox and WebKit), on a made-up ubw. Not yet: a real reboot with the real vault; on a Mac
- [x] Answers from a phone refused again, "The question is not on screen" (2026-12-29): a long question's own bar left its terminal 5 rows, with nothing on them to know the question by. mute reads such a prompt off a taller terminal for a moment, unseen. Also Always allow, refused for most commands since Claude writes "don’t" with a curly apostrophe. `tests/short_test.py` (real Claudes too), `tests/short_ui.py` (Chromium, Firefox, WebKit)
- [ ] The phone, next: a session as a readable conversation (your messages, Claude's replies, what it is doing) with the line under it, the terminal one tap away. It means following Claude's transcript files
- [x] Containers (asked for on 2026-12-30: "create a new docker container and code from within a container"; and on 2026-12-31: "I want it to feel like a remote host but within a container", with an icon beside Add a computer): New container…, shown as another computer, reached with `docker exec`: empty, with a shell, Claude or opencode, or with a clone of a project's repo (an image or its Dockerfile); Bring commits over, Shell as root, Stop, Start, Delete; Attach to one that runs. `tests/container_test.py`, `tests/container_ui.py`, `tests/container_live.py`
- [x] Two bugs of sessions on other computers found on the way (2026-12-31): a new session's command typed before its terminal was ready was lost, and a session ended if a client left as its shell wrote. `tests/dtach_test.py`
- [x] What another computer or a container says of itself goes into the page as text only (found by a review, 2026-12-30). `tests/hostile_ui.py`
- [x] Names gone after a restart of mute (2027-01-02): a session with no name of its own has its terminal's title, which mute kept in memory only, so each was called by its folder until Claude's title changed. Kept now, and those already lost are read off the terminal's history. `tests/restart_screen_test.py`
- [ ] Containers, next: `devcontainer.json`; newer commits of yours into one that runs; containers on another computer; a Mac (Docker Desktop), podman and docker without root not tried
- [ ] Other computers not tried yet: an arm64 Linux, a real VM
- [ ] Model-written summaries, or keep the agent's own words
