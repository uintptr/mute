# mute

A browser page for running many Claude Code / opencode / Codex sessions at once. It replaces the user's workflow of one webterm tab per session (https://github.com/uintptr/webterm, checked out at `~/.Misc/webterm`, used as reference only: never modify it). What the user wants out of it:
- see at a glance which sessions need them, which are working, and which are waiting on something external;
- track more projects than tabs allow;
- work from anywhere in a browser.

User guide: `docs/guide.md`; `README.md` is the short version, around the pictures in `docs/`. A new feature goes in the guide, and in the README only if it changes what mute is about. The to-do list is `plan.md`: tick items there as they get done, and write blockers there instead of stopping.

## Where things stand

- **Round one** (2026-12-14) is built and tested.
- **Round two** is the user using mute for real for a day, with webterm as the fallback. Expect fixes from what they hit.
- The sketch canvas has been deleted. The running app is the design now: iterate on it, not on sketches.

## Decisions the user made (don't re-ask)

- Claude Code first; opencode and Codex second.
- Project-first screens, plus a Sessions view (rail and xterm.js terminal) for the raw terminals. The Inbox is the home screen on a phone; on a wide screen the home is the projects (`#/` goes to `#/projects`), since the user did not use the Inbox's side list (2026-12-15).
- A session of a project opens inside the project's page on wide screens (asked for on 2026-12-15): `#/project/<project>/<session>`: the main column is the terminal alone, filling the height (the Sessions card, log and plan hidden until Hide, asked for the same day); the side panel stays in view, and the project's strip (below) above the terminal. `#/t/<session>` (Full screen) stays for the terminal alone, and phones always use it; there, Exit full screen goes back to the project's page (asked for on 2026-12-16: the project link alone was not found). Full screen is remembered per session (asked for the same day), by the server (asked for the same day too: in the browser's `mute.full`, it was lost with the browser's data and unknown to another browser): `Session.full`, saved, kept by `restore_sessions`, set through `PATCH {full: true|false}` by the Full screen button and cleared by Exit full screen and the project link (`data-full` on the links, read in a capture-phase click before the hash changes; `setFull`). `fullWant` holds what was clicked until a snapshot agrees (15 s at most), so an older snapshot can't send the page back. `adoptFull` hands an old `mute.full` list to the server and empties it, keeping only ids of computers not connected yet; `isFull` still reads it for a session whose mute has no `full`. `openHref` gives `#/t/<session>` for them, and `render()` sends `#/project/<p>/<session>` on to it.
- A project's page has no right-hand column (asked for on 2026-12-16: it took the terminal's width). What was "Watching for you" (the PR, its checks, Wake, Check now) and "Tell it what to do next" (one line now) are a strip at the top of the main column, above the terminal or the Sessions card, on phones too.
- The strip shows the branch's latest build (asked for on 2026-12-16): the newest run started by hand (workflow_dispatch: Run workflow, `gh workflow run`), not push or PR runs. Only shown: no note, no log line, no Wake.
- An IDE layout on wide screens (asked for on 2026-12-15): an activity bar, a resizable side panel, the page or terminal in the main area, and a status bar.
  - The side panel shows the Explorer (and plugins' views). Neither the Inbox nor Sessions by state is a side view any more (the user used neither, 2026-12-15). The Inbox is a page (`inboxView`: its list beside the item, as on a phone), reached by the status bar's need-you/to-review counts, `g i` and Alt+Shift+I; the activity bar's needs badge went with its button (the status bar, title and favicon count). `#/sessions` goes to the Explorer, as do the status bar's working/waiting counts; no `g s` or Alt+Shift+S.
  - The phone has no Sessions tab either (asked for on 2026-12-16): its Projects page lists every session. Its bottom bar is Inbox, Projects and the plugins' tabs; the Inbox stays its home, since a phone has no status bar to reach it from. A phone terminal's ← goes to its project (or Projects).
  - The Explorer is a tree of projects, sub-projects and their sessions, the way webterm nested its tabs.
  - A project folds with its chevron (`folded`, `mute.folded`). Alt+click folds or unfolds it with everything inside (`subtree`), and its menu offers the same (`foldItems`, `data-to`), asked for on 2026-12-16. Actions get the click as a second argument for that (`fn(dataset, e)`).
  - A session's right-click menu (asked for on 2026-12-16; `sessionMenu`), in the Explorer and on a project page's Sessions card: Rename (in place in the tree, a dialog elsewhere), Waiting on…/Park or Back, Close….
  - With other computers, each "Projects @ name" heading folds its group (asked for the same day): a click on it or its chevron (`fold-host`), `foldedHosts` in `mute.foldedHosts` (`''` is this computer); Alt+click folds its projects too; folded, it counts the sessions there that need you. A project dropped on a folded heading unfolds it.
- Projects nest. Dragging a project onto another in the Explorer makes it a sub-project; on a phone, the "Inside" field in the project dialogs does the same.
- Sessions are reordered within their project by dragging (asked for on 2026-12-16): onto the top or bottom half of another session, in the Explorer, a project page's Sessions card or "Not in a project". Dropped beside a session of another project, a session moves there. Move up / Move down in the session's menu does the same without a mouse.
- Sessions have a colour, as projects do (asked for on 2026-12-16): the same swatches at the top of the session's menu. It tints the session's rows (Explorer, Sessions card, Inbox, phone lists) and its terminal's bar; the status dot keeps the state's colour.
- No "Turn finished" bar under a terminal (asked for on 2026-12-15): a finished turn shows in the terminal itself. The session stays "to review" until typed into, or Mark seen in the Inbox. The bar for a question, permission or plan stays.
- A shell starts in one click, as in webterm (asked for on 2026-12-15): `+ New shell` and `Alt+Shift+T`, next to what is on screen (`here()`). The New session dialog stays behind the ▾ and `n`.
- Existing Claude conversations come in by resuming them (asked for on 2026-12-15), not by adopting webterm's running tabs.
- Sessions come back by themselves after the computer restarts (asked for on 2026-12-16, rather than a Bring back button): same id, name and project, a shell in its folder, Claude resumed in its conversation.
  - The Conversation list in New session runs `claude --resume <id>` with mute's hooks.
  - A conversation still open in another Claude is shown but can't be picked: the user quits it there first.
- Optional parts are plugins (asked for on 2026-12-15): `plugins/<name>/`, loaded only when the config has a `[plugins.<name>]` table, with all of the plugin's settings in that table. mute without the table runs exactly as before.
  - `slack` (asked for on 2026-12-15): what `slackntfy --monitor` shows (the user ran it in a terminal), as a page. slackntfy.py (`~/.Misc/desktop/slackntfy`, the user's own) is imported as it is, never changed. The page never posts to Slack. Its one write is Mark read (asked for on 2026-12-15, in Slack itself, per conversation and for all): Slack's read marker, only ever moved forward.
  - The first is `vms` (asked for on 2026-12-15): a web view of lc_sensor's `test/infrastructure/vms/vmtop.py`, a server icon in the activity bar under the Explorer. vmtop.py is imported as it is, never changed: lc_sensor is another repo. It has no side panel of its own (the user didn't use it, 2026-12-15): its table takes the whole width, and the side panel steps aside there until Alt+Shift+F asks for it.
    - Its Owner column (asked for on 2026-12-16, who started each VM): the `owner` label lc_sensor's Terraform sets, shown without a session's four hex digits (`maxime-b183` is maxime); a UTM VM's from its name; for a GCE VM without the label, the account that created it, from the audit log (`Creators` in `vmtop_feed.py`, through `gcloud logging read`, once per VM). Not the audit log for labelled VMs: Terraform creates them as the `sensor-test-runner` service account.
- Other computers (designed with the user and asked for on 2026-12-15, "Add a computer" button included): one mute (mute.uintptr.ca) is the controller, and the others are reached over SSH, the way VS Code's Remote-SSH works.
  - Nothing is installed there by hand: mute copies itself, uv and the user's Claude settings into a private folder (`~/.mute-remote`), runs `uv run` with uv's own Python (never the computer's), and downloads the same Claude Code version.
  - Claude and uv follow this computer's as they update, without restarting anything there (asked for on 2026-12-16: "whenever it restarts the session, they'll use the newer binaries"): a new Claude goes beside the old and `claude` is repointed; uv is replaced, for mute's next start there.
  - Claude there uses the Mac's `~/.claude` setup through `CLAUDE_CONFIG_DIR`, not that computer's, with an optional `claude setup-token` token.
  - Plus that computer's own `~/.claude/CLAUDE.md` (asked for on 2026-12-16: `release` keeps one of its own, and Claude warned "~/.claude/CLAUDE.md and ~/.claude/rules no longer load here because CLAUDE_CONFIG_DIR is set"): `claude_settings_files` ends the `CLAUDE.md` it sends with `OWN_CLAUDE_MD` (`@~/.claude/CLAUDE.md`; a missing import is skipped), and sends one with that line alone when there is none here. Not `~/.claude/rules` there. Claude records that warning as `seenNotifications.home-instructions-not-loaded` in `.claude.json` and shows it once.
  - The controller connects (an SSH tunnel to a unix socket there); the other computer never connects back.
  - A computer that refuses the key logs in with a password from the page (asked for on 2026-12-16): asked at each login, kept neither on disk nor in memory. Log in… opens one ssh master, which mute's ssh goes through until it drops; then the page asks again. The first time, the host key's fingerprint is shown to check (asked for the same day).
  - Branch work happens in a second clone, `~/.Misc/mute-dev` (branch `remote-hosts`), so the live mute keeps running main from `~/.Misc/mute`.
- A branch of a repo gets a git worktree, not a copy of the repo (asked for on 2026-12-16: the user kept `a_`, `b_`, `c_lc_sensor` by hand; offered a pool of copies, fresh clones or worktrees, they chose worktrees). New worktree makes `<repo>-worktrees/<branch>` beside the main clone and a sub-project there; deleting that project can remove it (the branch stays). The global no-worktrees rule is about agents' own work, not this feature: test it on throwaway repos only, never on `~/lc_sensor`.
- Folder fields complete from the disk, on the field's computer, as they are typed (2026-12-16). The config's `[projects] folders` list is gone: the user asked to drop it once completion worked. `default_folder` stays.
- New project's "Start Claude in the folder" starts unchecked (asked for on 2026-12-16): a new project starts no session unless asked.
- No model writes summaries for now. The agent's own words, from hooks and the transcript, are shown as they are.
- Notifications:
  - a bell in the top bar collects notes from agents (`mute-notify`), from mute itself, and from ntfy topics;
  - notes still unread after a few minutes are pushed to the phone through `ntfy_send`;
  - not through Discord.
- `~/.claude/CLAUDE.md` (a symlink to `~/.Misc/desktop/claude/CLAUDE.md`) has one paragraph that applies **only inside mute** (`$MUTE_SESSION` set): agents notify with `$MUTE_BIN/mute-notify` and declare waits with `$MUTE_BIN/mute-state`. Outside mute, nothing about the user's setup changes.
- Server settings are command-line arguments (`--address`, `--port`, `--allow`, …), never `MUTE_*`-style environment variables. Reason: the user's shell already exports `BIND`, `PORT` and `ALLOW` for webterm. Environment variables are only for what mute passes *into* sessions: `MUTE_SESSION`, `MUTE_URL`, `MUTE_BIN`, `MUTE_TOKEN`, `MUTE_HOOKS`, and on another computer `MUTE_SOCKET`, `MUTE_PYTHON`, `MUTE_CLAUDE_ARGS`.
- Nothing global gets installed:
  - Claude hooks load through `claude --settings state/claude-hooks.json`, unless `[claude] hooks = false` (asked for on 2026-12-16, after a Claude started from the old checkout, `~/mute`, kept running its hooks from there once it moved to `~/dev/mute`: "mute-hook: not found" at every tool call; offered a symlink or a restart of that Claude, the user chose turning the hooks off). The user's real config has `hooks = false`;
  - a `claude` bash function, exported only into mute's shells, adds that flag when the user types `claude` (their alias is `claude --permission-mode bypassPermissions`).
- Real config: `~/.config/mute/config.toml`. It subscribes to `https://ntfy.uintptr.ca/lc_notifications` (where slackntfy posts the user's Slack DMs and mentions) and pushes with `ntfy_send`. `public_url` is `https://mute.uintptr.ca`. `[projects] default_folder` is `~/lc_sensor` (asked for on 2026-12-15).
- Repo: https://github.com/pllesperance-lc/mute (private). `webterm.png`, a screenshot of the user's tabs, is git-ignored on purpose.

## Open items

These are also in `plan.md`:
- Codex isn't installed.
- opencode is read from the terminal. The planned improvement is a plugin loaded through `OPENCODE_CONFIG_DIR` that posts its events to `/api/hook`.
- Not yet tested live with a real Claude: approving a plan (ExitPlanMode) from the page.
- Other computers are tested on the Mac against itself (`tests/fake/ssh`) and on an amd64 Debian 13 container (`tests/linux-box`, under emulation). Not yet: an arm64 Linux, a musl one (Alpine), a real VM such as deb or u24.

## How it works

`server.py` is the whole server: a uv script running aiohttp and pyte, with no build step. The page is `static/app.js` and `static/app.css`, plain JS, with xterm.js 6.0.0 vendored.

**Sessions**
- Each session is a shell held by `dtach -n`, like webterm's Hub, so it outlives server restarts.
- After the computer restarts, `on_startup` finds the sessions in `sessions.json` whose dtach is gone and `restore_sessions` brings them back: `Session.spawn` with the old id and part of the old meta (created, log, last words, todos, size), a shell in its folder, and `claude --resume <claude_id>` typed in when Claude was running there (`agent == "claude"`), in the folder the conversation started in (`find_conversation`). Not when that conversation is open elsewhere or gone, or its folder is gone: a shell then, and its log says why. A turn cut off (state working or needs) is left unseen, so it shows as to review.
  - At a shutdown the sessions can die a moment before mute. A session that ends on its own (`Term._ended`, not `kill`, which sets `closing`) stays in `sessions.json` for `ENDED_GRACE` (5 s) through `GONE`; once `on_shutdown` sets `STOPPING`, nothing that ends is forgotten. So a shell left with `exit` comes back only if mute stops within those seconds.
- The server keeps a `dtach -a` client in a pty, a replay buffer, and a pyte screen.
- A session's state is idle/working/needs/done, plus a pin (waiting or parked by hand or by the agent), plus snooze. `Session.bucket()` derives what the UI groups by.

**State machine**
- `Session.on_hook` handles Claude's hooks.
- `[claude] hooks = false` (`hooks_on()`): no `MUTE_HOOKS`, `with_hooks` adds only `claude_args`, and the `claude` function is exported only when there are `claude_args` (another computer), without `--settings`. Whether the shell is bash no longer rides on `MUTE_HOOKS` (`bash` in `Session.spawn`). Claude is then read from the terminal like opencode. The scan reads its conversation id from `CLAUDE_HOME/sessions/<foreground pid>.json` (as `running_claudes` does), and the meta keeps `fg_agent`, so `restore_session` resumes a Claude the terminal showed. `remote_config` passes the setting on; a mute there reads it when it starts. `write_hook_settings` still writes the file, for Claudes started before.
- `Session.scan`, every 2 s, finds the foreground program through the shell's pid file and `ps` tpgid. For agents without hooks it guesses:
  - output after input means working;
  - 8 s of quiet means done;
  - the bell or OSC 9/777 means needs.
- Input only "arms" that guess when someone actually typed. `TERM_REPLIES` filters out xterm.js's automatic replies to terminal queries.

**Claude conversations** (`/api/claude/conversations`, `resume` in `POST /api/sessions`)
- Transcripts are `~/.claude/projects/<folder>/<id>.jsonl`, up to 173 MB each. `read_conversation` reads only:
  - the first 64 KB, for the folder the conversation started in. `claude --resume` must run there; the last `cwd` can be a subfolder Claude moved to;
  - the last 256 KB, for the rest. Claude rewrites `custom-title`, `ai-title`, `last-prompt` and `pr-link` records there as it goes, and its own `/resume` picker reads them the same way.
- `CONVOS` caches what was read, by mtime and size. 242 files read in 0.3 s; cached, 0.06 s.
- `running_claudes` reads `~/.claude/sessions/<pid>.json` (one per running Claude: pid, conversation id, folder, status), keeping only pids that are live `claude` processes. Mute sessions' `claude_id`, from the hooks, tells which of them run in mute.
- These are Claude Code's internal files, not an API: if their format changes, the list or the "open" marks are what break.

**Logging** (`setup_logging`, `request_log`)
- `state/mute.log` (`--log`, rotated at 5 MB) and stderr, through the `mute` logger; `--debug` for hook events, page loads, ntfy messages.
- `request_log` is the outermost middleware, so it sees what `allow_only` and `guard` refuse, with the reason (the exception's text). It logs the path only, never the query (`?token=`).
- `client()` is the forwarded address via the proxy's; `browser()` boils the User-Agent down to "Chrome on macOS", to tell computers apart.
- To troubleshoot the user's real mute, read `~/.Misc/mute/state/mute.log` (read-only; it is their live server).

**Answering from the page** (`Session.answer`)
- Answers are sent as keystrokes, and only after checking that the dialog is on screen.
- Option numbers are parsed from the screen, because Claude's permission dialog has 3 or 4 options depending on the tool.
- Free text is typed with bracketed paste only when the program enabled mode 2004.
- Claude's several questions at once (AskUserQuestion) are answered one at a time (2026-12-16; before, only the first was). `question_dialog` reads the dialog under Claude's last `────` rule, and `question_step` tells which question it shows by its text, or the review (`1. Submit answers`). `follow_question_step` (on every scan, and just after an answer) keeps it in `need.step`, with the review's answers in `need.review`; the page shows that step and sends it back, so a second click after the dialog moved on is refused (409). Keys go one at a time. The dialog's keys (Claude Code 2.1.348): a number answers a single-choice question; "Type something else" takes text and Enter; in a multiple-choice one a number toggles its box and leaves the cursor, and ↓ to the last, unnumbered entry (Next, or Submit when it is the only question) and Enter goes on. Only the review's Submit ends several questions, and Claude's own summary (PostToolUse) is what the log gets (`need.log_answers`). The API's reply has `done`: false between questions, so the Inbox stays on the item. If a Claude update changes the dialog, `tests/questions_live.py` is what says so.

**Projects**
- A project has a name and optionally a folder. The branch and GitHub repo come from the folder; the PR from `gh pr view`.
  - No dialog asks for a goal any more (the user does not use it, 2026-12-15). `goal` stays in the record: one set earlier is shown, and Project settings offers it only then.
- `parent` nests a project inside another. `order` sorts it among its siblings: it is a float, and a drop between two projects takes the midpoint (`orderBeside` in app.js).
- A session's `color` (`Session.color`, saved, kept by `restore_sessions`) is checked like a project's (`body_color`: `#rrggbb` or empty, since it goes into a style attribute). The page's `tint(s)` gives the `colored` class and `--pc` for `sessionLeaf`, `sessionRow` and `termPane`'s `.thead`; `swatches(…, { sid })` and the `set-color` action and `data-change="color"` handler serve both kinds.
- A session has an `order` too (`Session.order`, saved, kept by `restore_sessions`; its creation time until dragged): `project_sessions` lists a project's sessions by it, and the page sorts each list by it (`sessionsOf`, `sessionList`; `orderOf`/`byOrder` serve both). A drop beside a session (`.trow.sess`, or `.srow` in a `[data-reorder]` list) sends the midpoint, with `project` when it changes lists. A `PATCH` that moves a session to another project without an `order` puts it last there. `order` must be a finite number (400 otherwise).
  - `update_project` refuses a parent that would make a loop.
  - Deleting a project moves its sessions and sub-projects up into its own parent. A sub-project without a folder gets the deleted one's, so it keeps working where it did.
  - A sub-project's folder can be empty (asked for on 2026-12-15, after a sub-project kept an old copy of its parent's folder): its sessions start in the nearest ancestor's (`project_folder` on the server, `folderOf` on the page), live. New sub-project leaves it empty; the placeholders say whose it means (`inheritedHint`, `wireInside`). Branch and PR come only from a folder of its own, so the parent's PR and its notes are not repeated.
- `color` is `#rrggbb` or empty; the server refuses anything else, because it goes into a style attribute. A sub-project without its own shows its parent's, filled lighter (`shownColor`, the way webterm tinted nested tabs).
- Folder icons (`folderIcon`, asked for on 2026-12-15, after the user's file listing): `--folder` blue (#42A5F5) or the project's colour; filled while closed, an outline when open in the Explorer; the status is the corner dot.
- The stage track and the "who is holding it up" value are computed in `project_view`.
- `poll_project` reads the folder's branch, then `poll_pr` (the PR, its checks, notes and Wake; `pr_news` compares with `PR_SEEN`, the PR's last state any project read, so a PR watched by several projects gives one note per change, asked for on 2026-12-16, while each project logs and wakes on its own) and `poll_build`: `gh run list --branch <b> --event workflow_dispatch --limit 1` into `p["build"]` (verdict pass/fail/cancelled/pending, times as epoch seconds, `old` when its `headSha` is not the folder's HEAD). A pinned PR's own branch is used if set. Not for main/master/HEAD. A `gh` failure keeps what was shown; an empty list clears it. The page's `buildRow` in `projectView`.
- A project page's breadcrumb (asked for on 2026-12-16, after two checkouts of one repo both read "refractionPOINT/lc_sensor"): the folder (`folderCrumb`, editable), then the repo as a link (`repoCrumb`), the branch, and `alsoCrumb`: the other projects with the same folder of their own on the same computer, or the same PR URL (`sharing`), each a link whose title says which.
- Folders are shown relative to the home folder (asked for on 2026-12-16): `showPath(path, host)` drops `~/` (`lc_sensor`), keeps `~` for the home itself and the full path elsewhere; `shortPath` (with `~/`) stays for what a Folder box shows and saves. The home is `homeOf(host)`: the snapshot's `home` here, a computer's view's `home` there; unknown, any `/Users/<name>` or `/home/<name>`. A terminal title that starts with `~` or `/` (a shell's folder) is shown the same way in the Explorer.
- Worktrees (the "worktrees" section of `server.py`; `worktreeDialog`, `worktreeHint` and `delete-project` in `app.js`): `poll_project` sets `worktree_of` (`main_worktree`: `--git-common-dir` against `--git-dir`, real path) and `repo_real`; the breadcrumb's `worktreeCrumb` shows "worktree of <clone>" in `--worktree` yellow (asked for on 2026-12-16; not the needs-you amber), linked to the project whose `repo_real` is that clone, its parent first. `GET /api/projects/<id>/branches` fetches origin and lists local and origin's branches with where each is checked out (`worktree list --porcelain`), the folder root and the base (`default_base`: origin/HEAD, else origin/main or origin/master). `POST /api/projects/<id>/worktree` checks the name (`check-ref-format --branch`, no leading `-`), fetches (a failure is only a warning), then `worktree add`: a local branch as is, origin's with `--track -b`, a new one with `--no-track -b` from the base; git's refusal is the 409's text. The project goes inside the repo's project, or beside a worktree project it was asked from. `DELETE /api/projects/<id>?worktree=1` (`remove_worktree`) refuses while a session's cwd is inside or `git status --porcelain` shows changes, then `worktree remove` (never `--force`) and removes an empty `-worktrees` folder. git runs with `GIT_TERMINAL_PROMPT=0` and ssh `BatchMode` (`git_env`): ssh would otherwise ask on the terminal mute runs in. On another computer, `to_remote` forwards all of it.
- Folder fields complete as they are typed (asked for on 2026-12-16, for other computers): `data-folders="<computer>"` on the input, one list for the page (`fsug` in app.js) in the open dialog, a modal being above everything, or else in the body. `GET /api/folders?prefix=` (`complete_folder`) lists the folders starting with the text, each ending in `/`; `to_remote` passes the query on. `update_project` and a new session `normpath` the folder, so a picked one is saved without its `/`. The list opens on typing, ↓, or a click in an empty field (the home folder's then), not on Tab-focus. Its keys come first in the page's capture-phase keydown handler (`folderKey`): Enter and Escape go to a rename box or dialog only when the list leaves them.

**Plugins** (`load_plugins`, `Plugin` in `server.py`; the plugins section of `app.js`; the user guide's "Plugins")
- `[plugins.<name>]` in the config: `enabled` and `path` are mute's, the rest is `plugin.config`. Loaded in `main()` before the routes, so a plugin's `setup(plugin)` adds routes (`/api/plugins/<name>…`), tasks and start/stop hooks.
- A plugin that fails (import, `setup` raising, no files) is left out with a log line and one bell note (`PLUGIN_ERRORS`); mute starts anyway.
- The snapshot lists the plugins with their files (`/plugins/<name>/plugin.js|css`, from `static/`); the page loads each once (`loadPlugins`), and the script calls `mute.register(name, spec)`: activity button and side view, page `#/<name>/<id>`, status, phone nav, `g` key, actions, `afterRender`. `plug(name)` is a registered plugin the server still has; `pluginHtml` catches a plugin's exceptions.
- A plugin side view is kept in `localStorage` before its script registers; until then the side panel shows the Explorer.
- A `side` without `view` is a full-width page (`fullPage()`): there the panel steps aside (`panelHidden()`), without touching the stored `sideHidden`; `toggleSide()` (Alt+Shift+F) sets `sidePeek` to show it, and leaving the page resets it.
- The activity bar (`'activity'`): a plugin's button opens its page. The Explorer's button on a plugin's page goes back to `workHash`, the last page of mute's own (project, terminal, Inbox; `#/projects` if none), because the user expected their shells back, not the Explorer beside the Slack page (2026-12-15); elsewhere it shows or hides the panel.
- The Slack plugin (`plugins/slack/`, README there): `slack_feed.py` (a uv script: slackntfy needs `requests` and `websocket-client`) imports slackntfy.py by path, subclasses its `Bridge` so `render_plain` returns a JSON line, and swaps the module's `print`. It runs as long as mute does (unlike vms), restarts with backoff, and stops when its stdin closes (mute gone). Threads are read on demand: `GET /api/plugins/slack/thread` writes a command to the feed's stdin. `plugin.page.seq` tells pages there is more to fetch (`?after=<seq>&epoch=`); what is new is per browser (`mute.slack.seen` in localStorage). Mark read is `POST /api/plugins/slack/mark` → an `op: mark` command → `mark_read` in slack_feed.py: it reads each marker first (`client.counts`, then `conversations.info`) and calls `conversations.mark` only when Slack's marker is known and behind, because that call also marks unread; the page's `seq` bounds what is marked.
- A plugin's `badge()` counts on its activity button and phone tab; plugin buttons and tabs follow the config's order (`pluginAfter`).
- The VMs plugin (`plugins/vms/`, README there): `vmtop_feed.py` imports vmtop.py by path and runs its pollers, a JSON line per poll; `plugin.py` runs it only while `GET /api/plugins/vms` keeps being asked (every 5 s while the page shows the VMs) and SIGTERMs it `idle_minutes` after, which deletes its UTM subscriptions. Settings become vmtop's options and gcloud's/vmtop's environment (`CLOUDSDK_CORE_ACCOUNT`, `CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE`, `GCPVMS_QUOTA_PROJECT`).

**Services** (`services/`; the user guide's "As a service")
- `install.py` (asked for on 2026-12-16, with `~/.Misc` taken out of the files) installs from the templates `launchd/ca.uintptr.mute.plist` on macOS and `systemd/mute.service` on Linux. It uses only the standard library (the Mac's own `python3` is 3.9).
  - Placeholders: `@MUTE_DIR@` is the checkout, from install.py's own location; it starts a program's path, and the whole path is quoted as one word (`shell_word`: shlex, then XML-escaped; `systemd_word`: `%%`, `$$`, double quotes). `@NAME@` is `--name` (default `mute`): the unit, the label `ca.uintptr.<name>`, the log. It is limited to `[a-z0-9]` and single dashes because it goes into XML comments, where `--` is illegal (so no command with `--` in the plist's comments either). `@ARGS@` is what follows `--`; with none, mute listens on 127.0.0.1:1984.
  - The file is written through a rename, so a symlink left by the old instructions (the Mac's `~/Library/LaunchAgents/ca.uintptr.mute.plist` was one) is replaced, not written through into the repo.
  - Then it runs `bootout` (if loaded), `enable`, and `bootstrap` (retried: the old job can take a moment to go), or `daemon-reload`, `enable`, `restart`. It checks the service is running 3 s later. `--dry-run` prints the file and commands; `--uninstall` stops the service and removes the file.
- The Mac's real mute runs with `--address 0.0.0.0 --allow 10.0.0.2 --hosts mute.uintptr.ca` (they were in the plist until 2026-12-16). Never run install.py without `--dry-run` or a throwaway `--name`: it restarts the user's real mute.

**LaunchAgent** (`services/launchd/`)
- `ca.uintptr.mute.plist` follows webterm's `~/Library/LaunchAgents/ca.uintptr.xterm-web.plist`: `bash -c` for `$HOME`, the log in `~/Library/Logs/<name>.log`, `AbandonProcessGroup` so sessions outlive a restart or bootout.
- `services/launchd/run` runs `server.py` with Homebrew's `python@3.15` from `~/.local/share/mute/venv`, never `uv run`: TCC asks the program launchd started for Apple Events (utmctl → UTM), refuses uv without a prompt, and lets Python be granted. The packages come from `server.py`'s inline metadata (`uv pip install --requirements server.py`). It finds the checkout two folders up.
- launchd gives a soft limit of 256 open files, no LANG, and Apple's ssh-agent rather than ubw's. The plist sets all three: the server's own children (vmtop's SSH) get no login profile. The sessions' profile rebuilds PATH and SSH_AUTH_SOCK.
- install.py's plist side has only been tested by rendering it on Linux (it parses, and bash gets back the path and arguments, spaces, quotes and `&` included), not on a Mac. Test it there with `services/install.py --name mute-la -- --port 7712 --state <tmp>/state --config <tmp>/config.toml`, with `<tmp>` a `/tmp/mute-la.XXXXXX` folder, then `--uninstall --name mute-la`. Never bootstrap, kickstart or boot out `ca.uintptr.mute` itself without asking: it is the user's real mute.

**systemd user service** (`services/systemd/mute.service`, asked for on 2026-12-16)
- It follows webterm's `~/.config/systemd/user/xterm-web.service` on the user's Linux laptop: `ExecStart=<checkout>/server.py` through its uv shebang (no TCC on Linux), `Restart=always`, `KillMode=process` so the dtach sessions, which sit in the unit's cgroup, outlive a stop or restart. The main process is `uv`, which passes SIGTERM on to server.py: a stop logs "stopping: N sessions keep running" and ends `inactive`, not `failed`.
- The user manager's PATH has no `~/.local/bin` (uv, `ntfy_send`, claude), its `SSH_AUTH_SOCK` is gcr's rather than ubw's, and a service's soft open-files limit is 1024. The unit sets `PATH`, `SSH_AUTH_SOCK=%h/.local/share/ubw/ubw.sock` and `LimitNOFILE=524288` (the manager's hard limit). LANG comes from the manager.
- At a shutdown the user manager stops mute before the rest of the cgroup is killed, so `STOPPING` is set before the sessions end and they come back (simulated, not tested with a real shutdown).
- Tested on 2026-12-16 with `services/install.py --name mute-sdtest -- --port 7712 --state <tmp>/state --config <tmp>/config.toml` (`<tmp>` a `/tmp/mute-sd.XXXXXX` folder, `[ntfy] push_cmd = ""`), then `--uninstall --name mute-sdtest`:
  - a session's shell had 524288 files and ubw's agent;
  - it survived restart, stop and a reinstall with other arguments;
  - killed after a stop, it came back on the next start;
  - a token with spaces, quotes, `%` and `$` reached server.py intact;
  - a symlink left where the unit goes was replaced, its target untouched;
  - a mute that cannot start makes install.py exit 1.
- Never touch `xterm-web.service`: it is the user's webterm.

**Other computers** (the "other computers" section of `server.py`; `hostGroup`, `addComputerDialog`, `hostMenu` in `app.js`; the user guide's "Other computers")
- `HOSTS` holds a `Remote` per computer: the page's in `state/hosts.json`, the config's `[remote.computers]` as `fixed` (the page can't remove them). `[remote]` settings: `REMOTE_DEFAULTS`.
- Following updates: `version_here(name)` runs `<name> --version` once per binary (real path and mtime), so it costs a stat. Claude: `claude_wanted()` (the config's `claude_version`, else this one's); `Remote.push_claude` posts it to `/api/remote/claude` (remote-only, `CLAUDE_VERSION_RE`) after each connection and at each 15 s ping; a refusal is retried after 10 minutes (`claude_failed`). There, `api_remote_claude` sets `CLAUDE_VERSION` and `start_install_claude` (cancelling one still at another version). `install_claude` downloads into `claude-bin/<version>/` from `CLAUDE_DOWNLOADS` (`[remote] claude_downloads`, passed as `--claude-downloads`), then swaps the link `claude-bin/bin/claude` → `../<version>/claude` through a rename, and removes every version but that one and the one the link held before (a Claude running may still be on it; running binaries survive their removal anyway). `claude_bin_dir()` is `claude-bin/bin`, in front of the sessions' PATH and the rcfile's; `claude_wanted_here()` says whether Claude is installed there. A shell from before 2026-12-16 has the versioned folder in its PATH instead, and keeps that version until restarted. uv: the probe reads `tools/uv --version` there; a different version from this one's is copied to `tools/new/` and moved over `tools/uv`.
- `Remote.connect`, over `ssh` with `BatchMode=yes` (`SSH_OPTS`), each time it connects:
  - a probe (home, `uname`, whether this bundle and uv are there);
  - the bundle if missing: `bundle()` tars `server.py`, `bin/`, `static/` (not plugins) into `bin/<sha256[:12]>/`, deleting older versions;
  - uv if missing or at another version (`uv_binary`): this one when the system matches, else uv's GitHub release for that triple (musl on Linux), checked against its `.sha256` and cached in `state/cache`;
  - the config (`remote_config`: no ntfy, the same wait before a waiting note) and the Claude settings (`claude_settings_files`; `settings.json` parsed, its strings' `~/.claude/` paths spelled out as the folder there, and `drop_hooks` left out; never rewritten as text, which once broke a hook command quoted as `\"$HOME/.claude/…\"`);
  - a start script (the token on stdin, never in an argument), which leaves mute running if it is this version, and otherwise starts `uv run --script server.py --remote …` with `UV_PYTHON_INSTALL_DIR`, `UV_CACHE_DIR` and `UV_PYTHON_PREFERENCE` in the folder;
  - `ssh -N -L <state>/hosts/<name>.sock:<home>/<dir>/state/mute.sock`, then `/ws/events` through it (a ping every 15 s; 45 s of silence reconnects). `run` retries from 5 s to 300 s; `wake` (Reconnect) cuts the wait.
- `--remote` (`REMOTE`): listens on `state/mute.sock` only (`tcp_keepalive=False`: aiohttp's keepalive fails on a unix socket); sessions run through `bin/mute-dtach` (`DTACH_CMD`) and get `MUTE_SOCKET`, `MUTE_PYTHON` (the hooks' fallback when there is no curl), `CLAUDE_CONFIG_DIR`, the token, `DISABLE_AUTOUPDATER`; `install_claude` downloads `--claude-version` for `claude_platform()` and checks it against the release's `manifest.json`; `bin/`'s `#!/usr/bin/env python3` lines are rewritten to uv's Python.
- Ids from there are `id@host` (`tag_ids`, `REMOTE_ID`); `snapshot()` merges each online computer's sessions and projects with `host` set, and lists `hosts`. The `to_remote` middleware sends what concerns `id@host` there, with `?host=` for folders and conversations, and `ws_term_remote` relays its terminals. Moving a session or project to another computer is refused (`same_host`).
- Each `CLAUDE.md` sent there imports that computer's own (`OWN_CLAUDE_MD`; see the decision above). `remote_test.py` checks the copy ends with it.
- Claude there: `claude_state_prefs` takes the preferences and seen/done flags of the local `~/.claude.json` (`CLAUDE_STATE_KEYS`, `CLAUDE_STATE_FLAGS`; never `machineID`, `userID`, `oauthAccount`, `projects`, caches), and each connection posts them to `/api/remote/claude-state` there (a remote-only route), which merges them into `$CLAUDE_CONFIG_DIR/.claude.json` and writes only when something differs. So Claude there skips its first-run wizard (the user hit it on 2026-12-15). The login is a `claude setup-token` token (the user chose it over copying the Mac's Keychain login, which would share one rotating refresh token), read from `claude_token_file` (default `~/.config/mute/claude-token`, optional) and passed on stdin.
- `take_notes` copies a computer's new notes into the bell here (`remote = "host:id"`), which pushes them; one read there is read here. Its push titles read `mute@host`.
- `Remote.remove` closes its sessions, stops mute, kills what still runs from the folder (`ps`, or `/proc` without procps) and deletes the folder.
- No procps on minimal Linux: `proc_table()` reads `/proc` without `ps`; `Session.kill` and `running_claudes` have the same fallback.
- Debian's and Ubuntu's `/etc/profile` reset `PATH` in a login shell, which dropped `$MUTE_BIN` and Claude. So there, bash starts as `bash --rcfile state/bashrc -i` (`write_rcfile`): the login files in a login shell's order, then mute's `bin` and Claude's folder in front of `PATH`. Only on the remote side: sessions here still start `bash -l`.
- A slim Linux has no CA certificates, and uv's Python brings none: the Claude download trusts certifi's too (`tls_context`; `certifi` is in the script's dependencies).
- `bin/mute-dtach` speaks its own packets (`d` data, `w` size, `r` redraw), not dtach's: a dtach client can't attach to it, nor it to dtach.
- Log in… (`Remote.login`, `host_key`, `logout`; `loginDialog` in app.js; the user guide's "Logging in with a password"):
  - A failed ssh (`SshError`, with all it wrote) goes through `login_need`: `hostkey` for "Host key verification failed" (not a changed key: that one is the user's to fix), `password` for "Permission denied" listing password or keyboard-interactive. `run` then waits for Log in or Try again now, instead of retrying: a computer may ban an address whose logins keep failing.
  - `login` runs `ssh -f -N` as a ControlMaster (`ControlPersist=yes`; `ctl` is `state/hosts/<name>.ctl`, or a hashed name in `/tmp/mute-<uid>` when that path would not fit a socket: ssh binds a name 17 characters longer first) with `SSH_ASKPASS_REQUIRE=force`. `bin/mute-askpass` hands each of ssh's questions to mute over a unix socket (`askpass`) open for that login only. The host-key question gets yes only for the fingerprint the page sent (`HOSTKEY_QUESTION`); a password prompt gets the password, twice at most (keyboard-interactive, then password). No password: password methods are off, so nothing empty is tried.
  - `host_key` stops at that question (answered no): no login is tried.
  - `ssh_cmd` adds the `ControlPath` while the master answers (`is_alive`). The tunnel is then the master's forward (`-O cancel`, then `-O forward`): a mux client's `-N -L` hands its forward to the master and exits, and the master takes the same forward again as done without binding it. A cancelled forward leaves its socket file, so it is unlinked first (and the master has `StreamLocalBindUnlink`).
  - ssh's `-f` daemonizes the master (its own session), so it outlives a restart of mute, as the sessions do. `remove` and Log out end it (`-O exit`).

**The page**
- It gets one snapshot per change over `/ws/events`.
  - A proxy or a sleep can leave that socket dead without closing it, and the server's heartbeat pings never reach the page's script. So the page sends `ping` (the server answers `{"type":"pong"}`): every 15 s, on returning to the tab, and after starting something. A socket that stays silent is replaced (`probeEvents`).
  - What a dialog creates is added to `S` from the server's reply (`learn`), so it shows without waiting for the socket.
  - `/static/*` is sent with `Cache-Control: no-cache`, so a browser revalidates instead of running an old `app.js`.
- On a wide screen, `render()` fills three areas separately:
  - `#side`: `explorerView`, or a plugin's side view;
  - `#view`: the main area;
  - `#status`: the status bar.
- On a phone, the side views are pages: Projects is the Explorer. The plain totals in the bottom bar (`.count`, not the Inbox's +n) hide under 440 px.
- The side panel's view, width, hidden state and folded projects are kept in `localStorage` (`mute.*`).
- While something is being dragged, `render()` waits, so the tree doesn't move under the pointer.
- Re-renders morph the DOM. `data-key` replaces an element; `data-keep` protects the terminal; an open `<details>` stays open.
- Emoji pickers (2026-12-15: the user could not type emoji in a rename box or a terminal). A picker that opens its own window takes the focus, and types into the page once it closes.
  - A rename box ends on focusout only when the focus moved within the page (`document.activeElement` changed); the window losing it keeps the box open, for two minutes at most. Its Enter is ignored while an input method composes.
  - xterm takes keyless text (`_inputEvent`) only while no key is down for it, and a picker's shortcut leaves a keydown without its keyup. The terminal's textarea resets xterm's private `_keyDownSeen` and `_keyPressHandled` on blur: check they still exist when xterm.js is upgraded (`tests/input_ui.py` fails if not).

## Testing

Tests run against a **throwaway server on port 7710**. Never point tests at 1984, which is the user's real mute with their live sessions. Never let tests push to the real ntfy or Discord.

```sh
tests/test-server &                       # fresh /tmp/mute-test.XXXXXX state, fake ntfy on 7799, fake ntfy_send → pushed.log, fake vmtop, one broken plugin
python3 tests/hooks_test.py               # scripted hook transitions + queued reply; no Claude needed
python3 tests/notes_test.py               # notes are marked read when their session closes, its question is answered, or their project goes
python3 tests/pr_notes_test.py            # a PR watched by three projects: one note per change (canned PRs), each project still logs it
python3 tests/worktree_test.py            # New worktree on throwaway repos: new, origin's and refused branches; removal refused with a session or changes, not for build/
uv run --no-project --with playwright==1.63.0 python -I tests/worktree_ui.py /tmp/shots [firefox]     # New worktree from the page: the button, the menu, what each branch gives, Create, Delete with the worktree, phone
uv run --no-project --with playwright==1.63.0 python -I tests/crumb_ui.py /tmp/shots [firefox]        # a project page's breadcrumb: folder, repo, branch, and the projects sharing its folder or PR; folders in the home without ~/
uv run --no-project --python 3.13 --with playwright==1.63.0 python -I tests/fold_ui.py /tmp/shots [firefox]   # the Explorer's folding: a click folds one project, Alt+click and the menu everything inside (Python 3.12+: nested f-string quotes)
uv run --no-project --with aiohttp python -I tests/remote_update_test.py   # its own mute on 7718, the fake ssh, a fake claude here and a fake download server: Claude 1.0.0 → 1.0.1 → 1.0.2 there within a ping, the same shell, a Claude running kept, versions removed; uv replaced; nothing restarted there
python3 tests/nohooks_test.py            # its own mute on 7717 with [claude] hooks = false and a fake claude (tests/fake/sessionfile): no function or MUTE_HOOKS, the conversation id read from Claude's file, resumed after a restart without --settings
uv run --no-project --with playwright==1.63.0 python -I tests/reorder_ui.py /tmp/shots [firefox]      # reordering sessions: drops above and below in the Explorer, into another project, the Sessions card, Move up/down
uv run --no-project --with playwright==1.63.0 python -I tests/colors_ui.py /tmp/shots [firefox]       # a session's colour: the API's checks, the menu's swatches, own colour and No colour, tinted rows and terminal bar, phone
python3 tests/folders_test.py             # a sub-project without a folder starts its sessions in its parent's, and follows it
python3 tests/populate.py > /tmp/ids.json # made-up sessions/projects (cli/cli PR read-only via gh)
uv run --no-project --with playwright==1.63.0 python tests/shots.py /tmp/ids.json /tmp/shots   # desktop + phone screenshots
uv run --no-project --with playwright==1.63.0 --with pillow python -I tests/readme_shots.py [OUT]   # the README's pictures and GIF into docs/: its own mute on 7718, a made-up home folder, repos, PRs (its own gh, no network) and agents (demo-agent, real hooks)
python3 tests/claude_live.py [deny]       # real Claude (Haiku): question + permission answered from the API
python3 tests/questions_live.py           # real Claude (Haiku): three questions at once (a choice, own words, boxes, the review), then one multiple-choice alone
uv run --no-project --with playwright==1.63.0 python -I tests/questions_ui.py /tmp/shots [firefox]   # the same three questions from the bar under the terminal (Haiku)
uv run --no-project --with playwright==1.63.0 python -I tests/builds_ui.py /tmp/shots [firefox]      # a branch's latest build in the strip, on canned runs: passed, failed (Log), running, cancelled, none, main
python3 tests/resume_live.py              # one throwaway Haiku conversation, resumed in mute; open ones refused
python3 tests/restore_live.py             # its own mute on 7715: sessions die, then mute; restarted, they come back, Claude resumed (Haiku)
uv run --no-project --with playwright==1.63.0 python -I tests/opencode_live.py [type]   # real opencode, terminal fallback
uv run --no-project --with playwright==1.63.0 python -I tests/vms_ui.py /tmp/vms-shots     # the VMs plugin, desktop + phone, on the fake vmtop
uv run --no-project --with playwright==1.63.0 python -I tests/project_terminal.py /tmp/shots [firefox]   # a session open inside its project page; it must stay put
uv run --no-project --with playwright==1.63.0 python -I tests/folders_ui.py /tmp/shots [firefox]        # a sub-project's inherited folder: breadcrumb, New shell, dialogs
uv run --no-project --with playwright==1.63.0 python -I tests/input_ui.py /tmp/shots [firefox]          # emoji from a picker, into a terminal and a rename box
uv run --no-project --with playwright==1.63.0 python -I tests/slack_ui.py /tmp/slack-shots [firefox]      # the Slack plugin on the fake slackntfy, desktop + phone, live messages dropped in
uv run --no-project --with aiohttp python -I tests/remote_test.py                                        # another computer through the fake ssh: deploy, sessions, terminal, hooks, notes, projects, a worktree there, a restart there, removal
uv run --no-project --with playwright==1.63.0 python -I tests/remote_ui.py /tmp/remote-shots [firefox]  # Add a computer, its group in the Explorer (folding it too), its shell, offline, phone, removal
uv run --no-project --with playwright==1.63.0 --with asyncssh python -I tests/password_live.py /tmp/pw-shots [firefox]  # its own mute on 7716, the real ssh, tests/fake/sshd.py (password only): host key, Log in from the page, a restart, Log out, removal
tests/linux-box up                        # a Debian container (no curl, python3, ps) as ssh host lx; prints <dir>; needs ~500 MB of Docker disk
./server.py --port 7710 --state <dir>/state --config <dir>/config.toml &
uv run --no-project --with aiohttp python -I tests/remote_linux.py   # a real ssh and Linux: uv, uv's Python, Claude's download, PATH, mute-dtach, /proc
tests/linux-box down                      # after stopping that mute
```

- Close test sessions through the API (`DELETE /api/sessions/<id>`) before stopping the server. dtach sessions outlive the server.
- After UI changes, take the screenshots and look at them: the desktop ones and the 390 px phone ones. When the change shows in the README's pictures, run `tests/readme_shots.py` too and look at what it wrote in `docs/` (the GIF's frames as well) before keeping it. Nothing real may show in them: no real home folder, user, repo or session (the computer's own name does show, at the top left).
- `claude_live.py` uses `--setting-sources project,local --permission-mode default`. That keeps the user's own hooks (question light, guard) from firing, and gets real permission prompts despite the alias.
- `resume_live.py` makes its conversation in `tests/tmp/` (git-ignored). Inside the repo, Claude already trusts the folder. A new folder elsewhere stops Claude at its trust prompt, so no hooks arrive.
- The user's browser is Firefox. Playwright's Firefox is installed on the Mac (`playwright install firefox`); run the UI tests in it too when a change is about layout or timing.
- Check JS with `node --check static/app.js` (and `plugins/*/static/plugin.js`).
- The test server's `[plugins.slack]` runs `tests/fake/slackntfy.py`: made-up conversations, and a `.json` file dropped in `<test dir>/slack-inbox` arrives live. To see the real Slack, run a second throwaway mute (port 7711, its own `--state` and `--config`) with a bare `[plugins.slack]`: it only reads, as long as nobody presses Mark read there.
- The test server puts `tests/fake/bin` first in its PATH: its `gh` answers for the made-up repo `mute-test/builds` (`pr view B` prints `<test dir>/gh-prs/B.json`, or finds no PR; `run list --branch B` prints `<test dir>/gh-runs/B.json`, or `[]`; a canned failed log) and hands every other repo to the real `gh`, so `populate.py`'s cli/cli PR still works.
- The test server's `[remote]` uses `tests/fake/ssh`: it runs the command here with `HOME=<test dir>/far` and forwards `-L` unix sockets, so "another computer" is a folder of the test dir and needs no second machine; host `unreachable` fails like a refused connection. `dir` is `.mute-far` and `claude_version` `none`. A remote mute's processes run from `<test dir>/far/.mute-far/`: the remote tests remove their computer, and a failed run leaves them to kill by that path.
- `tests/fake/sshd.py` is a password-only SSH server (asyncssh) on 127.0.0.1 for `password_live.py`: the real `/usr/bin/ssh` talks to it, so the askpass, the master and the tunnel through it are the real thing; commands run with `sh -c` in a folder of the test, as with the fake ssh. Docker's disk on the Mac was full on 2026-12-16, which is why it is not a `linux-box` with a password.
- Never add a real computer to a test or dev mute without asking: it writes to that computer's home folder. A dev mute on the real config shares `[remote] dir` with the live one, so give it its own `--config` with another `dir`.
- The test server's `[plugins.vms]` runs `tests/fake/vmtop.py` (made-up VMs, no Google, Mac or SSH) with `gcloud = tests/fake/bin/gcloud`, which only answers the audit-log search for a VM's creator (instance 103: carol@example.com) and logs each one in `<test dir>/gcloud.log`; being first in the test server's PATH, it also keeps the real gcloud out of reach. Its `[plugins.broken]` must not load. To see the real VMs, run a second throwaway mute (port 7711, its own `--state` and `--config`) with `ssh = false`: it only reads, but it does ask the real Macs and Google.

## Gotchas on this machine

- Never stop the server with `pkill -f …server.py`: the pattern matches your own shell. Find the pid by port instead: `ss -ltnp | grep ':7710 '` on Crostini.
- On the Mac (`pll-mac-mini`), `lsof` is aliased to `lsof -n -Pi`. The bare `-i` selects every network socket and filters are ORed, so `lsof -t -iTCP:7710 -sTCP:LISTEN` returns every process with a socket. Feeding that to `kill` once took down Docker Desktop, a code-signing server, the real mute and launchd agents. Use `command lsof -a -nP -tiTCP:7710 -sTCP:LISTEN`, print the pids and check them, and kill exactly one.
- `mv` is aliased to interactive mode (use `command mv -f`), `curl` to `curl -k -s` (use `command curl`), and `cat` to bat.
- `/bin/sh` is dash, and dash drops exported bash functions. That's why bash sessions launch through bash.
- Moving the checkout (as `~/mute` became `~/dev/mute` on 2026-12-16) breaks the sessions started from the old place: their `MUTE_BIN`, `MUTE_HOOKS` and `claude` function, and the hook commands a running Claude loaded, hold the old absolute path. Restart those Claudes in new sessions (resume their conversations), or link the old path to the new one until they close.
- Unix socket paths are limited to 108 bytes, so dtach sockets can't live deep in a long temp path.
- The stdout of Claude's `UserPromptSubmit` and `SessionStart` hooks becomes Claude context. `bin/mute-hook` must print nothing and always exit 0.
- Hosts: ChromeOS Crostini (`penguin`) and a Mac (`pll-mac-mini`).
- Playwright's headless Chromium is in `~/.cache/ms-playwright/chromium_headless_shell-*` on Crostini and `~/Library/Caches/ms-playwright/` on the Mac; use it with `playwright==1.63.0`.
