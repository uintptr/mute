# mute

An IDE for LLM sessions. mute runs many Claude Code, opencode and Codex sessions at once, in one browser page laid out like VS Code or Zed: an Explorer on the left with your projects and the sessions working on them, the session or project you picked in the main area, and a status bar that counts what needs you. Where an editor has files, mute has sessions, and each one says where it stands: it needs you (a permission, a question, a plan to approve), it is working, it is waiting on something outside (CI, a review, a person), or it finished and has something for you to review.

![The projects overview: the Explorer on the left, with projects, sub-projects and their sessions, each with a dot for its state; the projects' cards on the right, with their pull requests; the status bar counting what needs you](docs/projects.png)

Projects group the sessions for one piece of work and follow its pull request on GitHub. The shells are real terminals held by `dtach`, as in webterm. They outlive the server and the browser, and the full xterm.js terminal is one click away. The rest of the page is built from what the agents report.

## What it does

- **An IDE layout, in the browser**: an activity bar, an Explorer you can resize, fold or hide, the session or project you picked in the main area, a status bar, and `Ctrl K` to jump to anything. A session opens inside its project's page, under the project's pull request. On a phone, the Inbox and a list. See [The page](#the-page).
- **Who needs you, at a glance.** The dot by each session, the status bar, the tab's title and its icon all show what needs you, what is working and what is waiting. Claude reports through its hooks; opencode and Codex are read from the terminal. See [How it knows what an agent is doing](#how-it-knows-what-an-agent-is-doing).
- **Answers without the terminal.** Permissions, questions (several at once, too) and plans show in the Inbox with what the agent said before asking, and in a bar under its terminal: allow, deny, pick an answer or reply in your own words. See [Answering from the page](#answering-from-the-page).
- **Projects that follow their pull request**: its status, its checks and the log of a failing one, the branch's latest build, and how far along it is, from Plan to Merged. A change can wake the agent. Projects nest, and New worktree gives a branch its own folder. See [Projects](#projects).
- **Sessions that last.** They outlive the server and the browser, and come back after the computer restarts, Claude resumed in its conversation. An earlier Claude conversation can be carried on in mute. See [Run it](#run-it) and [Carrying on an earlier Claude conversation](#carrying-on-an-earlier-claude-conversation).
- **Other computers**, over SSH, the way VS Code's Remote-SSH works: nothing to install there by hand, and their sessions in the same Explorer, Inbox and bell. See [Other computers](#other-computers).
- **A bell** for notes from agents, from mute and from ntfy, pushed to your phone when left unread. See [Notifications](#notifications).
- **Plugins** for what not everyone needs: a Slack view and a VMs view so far. See [Plugins](#plugins).

A permission answered from the Inbox: the agent carries on in its project's page, pushes, and its pull request turns ready for review.

![A session asks to run its tests; Allow in the Inbox; the agent carries on in its project's page and finishes](docs/demo.gif)

The pictures show made-up projects (see [Files](#files)).

## Run it

```sh
./server.py                 # needs uv and dtach; gh for the GitHub panel
```

Then open http://127.0.0.1:1984. To reach it from another machine, as with webterm:

```sh
./server.py --address 0.0.0.0 --allow 10.0.0.2
```

| Argument | Default | |
|---|---|---|
| `--address`, `--port` | `127.0.0.1`, `1984` | where it listens |
| `--allow IPS` | everyone who can connect | comma-separated IPs or CIDRs; loopback is always allowed |
| `--token SECRET`, `--token-file FILE` | none | a shared secret; open the page once as `/?token=…` and a cookie keeps you signed in. `--token` shows in `ps`, the file does not |
| `--hosts NAMES` | IPs, `localhost`, this host's name | other host names the page may be reached by (a reverse proxy's, say) |
| `--config FILE` | `~/.config/mute/config.toml` | the default folder, notifications, ntfy and plugins; see `config.example.toml` |
| `--state DIR` | `./state` | sessions, projects, notifications, dtach sockets |
| `--gh-poll SECONDS` | `60` | time between GitHub checks of each project |

Restarting the server does not end any session: it re-attaches to them.

Restarting the computer does end them, but mute brings them back when it next starts: each session under its old name and project, a shell in its folder, and Claude resumed in its conversation (`claude --resume`) where Claude was running. Their scrollback and whatever ran in them (a build, a server) are gone. A turn the restart cut off shows as to review, and the session's log says it was brought back. A session you closed, or left with `exit`, stays closed. The same holds on other computers: their sessions come back when mute reaches them again.

### As a service

`services/install.py` installs mute as a service of the logged-in user, as webterm's are: a LaunchAgent on macOS, a systemd user service on Linux. It starts at login, restarts if it stops, and needs no terminal open.

```sh
services/install.py -- --address 0.0.0.0 --allow 10.0.0.2   # server.py's arguments go after --
services/install.py --dry-run -- --port 1985                  # show the file and the commands; change nothing
services/install.py --uninstall
```

- It fills in the templates in `services/` (`launchd/ca.uintptr.mute.plist`, `systemd/mute.service`) with this checkout's folder, the service's name and server.py's arguments, writes the result where launchd or systemd looks for it, (re)starts mute and checks it is running. With no arguments, mute listens on 127.0.0.1:1984.
- To change the arguments, or after moving the checkout, run it again with all the arguments you want: it replaces the file and restarts mute.
- Installing, restarting, stopping and uninstalling all leave every session running.
- `--name NAME` installs another mute beside the first (another checkout, say, with its own `--port` and `--state`): `NAME.service`, or `ca.uintptr.NAME` on macOS. The default is `mute`.

On macOS:

```sh
launchctl kickstart -k gui/$(id -u)/ca.uintptr.mute    # restart, after changing server.py
launchctl bootout gui/$(id -u)/ca.uintptr.mute         # stop (until the next login)
```

- It runs through `services/launchd/run`, which starts `server.py` with Homebrew's Python (`python@3.15`) from a venv in `~/.local/share/mute/venv`, not with uv. macOS asks the program launchd started whether a session may drive UTM (`utmctl`), and only Python can be granted that (Privacy & Security → Automation → Python → UTM). It is the same Python, and so the same grant, as webterm's agent.
- `services/launchd/run` makes the venv on the first start, makes it again if a Homebrew upgrade broke it, and installs `server.py`'s packages into it with uv.
- What would go to the terminal goes to `~/Library/Logs/mute.log`, besides `state/mute.log`.
- The plist sets what launchd leaves out and a terminal gives its shells: `PATH` with Homebrew, `LANG`, a limit of 1048576 open files instead of 256, and `SSH_AUTH_SOCK` pointing to ubw's agent (launchd's is Apple's, without the keys), for what the server runs itself, such as the VMs plugin's SSH.

On Linux:

```sh
systemctl --user restart mute      # after changing server.py
systemctl --user stop mute         # stop (until the next login or boot)
journalctl --user -u mute -f       # what would go to the terminal
loginctl enable-linger $USER       # start at boot, and keep running while logged out
```

- It runs `server.py` through its own `uv run` shebang: Linux has nothing like macOS's question about UTM.
- `KillMode=process` stops only the server, as webterm's unit does, which is how the sessions outlive it (systemd logs that their processes "remain running").
- The unit sets what the user manager leaves out and a terminal gives its shells: `~/.local/bin` in `PATH` (for uv, `ntfy_send` and Claude), a limit of 524288 open files instead of 1024, and `SSH_AUTH_SOCK` pointing to ubw's agent, for what the server runs itself (SSH to other computers, `git fetch`, the VMs plugin's SSH).

## The page

On a wide screen, mute is laid out like an IDE:
- an activity bar on the left. A plugin's button opens its page: Slack (with `[plugins.slack]`) with its conversations in the side panel, the VMs (with `[plugins.vms]`) over the whole width, the side panel stepping aside until Alt ⇧ F asks for it. The Explorer's button goes back from there to what you had open before (a project, its shell or Claude), and elsewhere shows or hides the Explorer;
- the main area shows the selected item, a project or a terminal. A session of a project opens inside the project's page, from the Explorer or the page itself: the terminal takes the page's main column, down to the bottom of the screen, under the project's strip: its PR and checks, Wake, Check now, the branch's latest build, and a line to tell the agent what to do next. The project's sessions, log and plan step aside until Hide brings them back; Full screen gives the terminal the whole main area, and Exit full screen, in the terminal's top bar, puts it back in the project's page. A session put in full screen stays so: the Explorer and every other link open it full screen, after a reload too, until its Exit full screen (remembered per browser). On a phone, a terminal always has the screen to itself;
- a status bar at the bottom counts what needs you, what is working and what is waiting. "Need you" and "to review" open the Inbox, a page with its list beside the item it shows (also `g i`, or Alt+Shift+I in a terminal); working and waiting open the Explorer, where every session is, with its state as the dot by its name.

![A Claude session open inside its project's page: the project's pull request, checks and latest build at the top, the terminal under them, and the permission it asks for in a bar under the terminal](docs/session.png)

On a wide screen, mute opens on the projects (the Explorer and the projects overview); the mute name in the top bar goes back there.

On a phone, mute opens on the Inbox, and the bottom bar has Inbox, Projects (the Explorer, every session included) and the plugins' tabs. A terminal's ← goes back to its project.

<p>
<img src="docs/phone-inbox.png" width="260" alt="The Inbox on a phone: two decisions, one turn to review, and the sessions working or waiting">
<img src="docs/phone-question.png" width="260" alt="A question from Claude on a phone, with what it said before asking and its three answers">
<img src="docs/phone-projects.png" width="260" alt="Projects on a phone: the Explorer, with every session">
</p>

**+ New shell**, in the top bar, starts a shell in one click and opens its terminal, as webterm's + did. `Alt+Shift+T` does the same, in a terminal or anywhere else except a text box. It starts next to what is on screen:
- on a project's page, or in the terminal of a session that is in a project: in that project and its folder (a sub-project without a folder of its own: its parent's);
- in the terminal of a session with no project: in that session's folder;
- anywhere else: in your home folder.

The button's tooltip says where. The side panels' terminal icons, the project page's New shell and the Explorer's "New shell here" do the same. The ▾ next to it (or `n`) opens the full New session dialog, filled in for the same place: for Claude, a first prompt, or an earlier conversation.

Drag the side panel's edge to resize it. Alt ⇧ F (anywhere but a text box), or the bottom icon of the activity bar, hides it.

The Explorer is a tree of projects, with their sub-projects and sessions inside them:
- drag a project onto another to make it a sub-project;
- drag it to the top or bottom edge of a project to put it before or after that one;
- drag it onto the Projects heading to make it a top-level project again;
- drag a session onto a project to move it there (it goes last);
- drag a session onto the top or bottom half of another to put it before or after that one, in that one's project. The same works in a project page's Sessions card and in "Not in a project". A session's right-click menu also has Move up and Move down.

A project that holds others shows how many sessions are waiting on you, its sub-projects' included. On a phone, use the "Inside" field in a project's settings instead of dragging.

The arrow left of a project folds it, and folds stay as they are in this browser. Alt+click on the arrow folds or unfolds the project with everything inside it, as in VS Code; the button at the top of the Explorer folds or unfolds every project.

Double-click a name in the Explorer, or press F2 on it, to rename it. Right-click a project (long-press on a phone) for a menu with:
- its colour: one of twelve, none, or any colour from the picker;
- Rename, New sub-project, New shell here, New session here…, Settings, and Delete project;
- for a project with sub-projects, Fold everything inside and Unfold everything inside (whichever is left to do).

Right-click a session, in the Explorer or in a project page's Sessions, for Rename, Waiting on… and Park (or Back, once it is parked or waiting), and Close….

### Keys

`?` lists them all. The ones used most:

| Key | |
|---|---|
| `Ctrl K` or `/` | jump to a session or project |
| `g i`, `g p` | the Inbox, the projects |
| `n` | New session… |
| `Alt ⇧ T` | a new shell, next to what is on screen |
| `Alt ⇧ F` | the side panel, on or off |
| `b` | the notifications |
| `j`, `k` | the next or previous item in the Inbox |
| `a`, `⇧ A`, `d` | allow, always allow, deny |
| `1` – `9` | pick an answer |
| `s`, `e`, `o`, `r` | snooze it 10 minutes, mark a finished turn seen, open its terminal, write a reply |
| `F2` | rename what is picked in the Explorer |

A terminal keeps plain keys (and `Ctrl K`) for itself; there, `Alt ⇧ I` opens the Inbox, `Alt ⇧ P` the Explorer, `Alt ⇧ J` the next session that needs you, `Alt ⇧ K` jumps, and `Alt ⇧ B` opens the notifications.

## Projects

![A project's page: where it works (a worktree of another project's repo), its approved pull request and its checks, and its session waiting on CI](docs/project.png)

A project is one piece of work: a name, a folder if it has one, and the sessions working on it. Its page shows where it works, its status, and how far along it is, on a track from Plan through Build, PR open, CI and Review to Merged. Under that, a strip watches GitHub for you:
- the pull request and its checks: the passing ones fold into one line; a failing one has a Log button, which shows the end of the failed job's log;
- Check now, rather than waiting for the next check (every minute; `--gh-poll`);
- Wake the agent when CI or review changes: ticked, a change is typed into the project's idle Claude sessions as their next prompt (`[mute] CI failed on PR #482: lint. Carry on from there.`);
- the branch's latest build (below);
- a line to tell the agent what to do next, kept until its current step ends.

A project with a GitHub repo follows the pull request of its branch (or the one set in Project settings). Its status shows as GitHub words it — Draft, Ready for review, Approved, Changes requested, Merged or Closed — next to the project's name, on its card, in the strip at the top of its page and in the status bar; a change of status goes to the project's log and the bell. When several projects follow the same pull request (two checkouts on its branch, or projects sharing a folder), a change is one note in the bell; each project's log still has it.

The strip also shows the branch's latest build: the newest run started by hand on that branch (Run workflow on GitHub, or `gh workflow run`), with or without a PR. It gives the workflow and run number (a link to it), whether it passed, failed, was cancelled or is still running, when it finished and how long it took (or when it started), and the commit it built, followed by the folder's own ("the folder is at …") when the folder has moved on since. A failed one has a Log button, like failing checks. A build is only shown: it sends no note, writes nothing in the log and never wakes the agent. `main` and `master` show none, as they show no PR.

The top of a project's page says where it works: its folder (double-click to change it), its GitHub repo (a link), and its branch. When other projects use the same folder or follow the same pull request, it ends with "also:" and their names, each a link; hovering one says which it shares.

A project's folder can be set or changed later from its page: double-click the end of the path at the top ("no folder" when there is none; one tap on a phone), type or pick a folder, and press Enter. Escape cancels; an empty box takes the folder away. Project settings has the same field.

Folders in your home folder are shown without `~/` (`lc_sensor`, `.Misc/mute`), the home folder itself as `~`, and any other folder in full (`/tmp/build`); on another computer, its own home folder counts. Folder boxes still show and take `~/`.

The Folder fields (new project, new session, project settings, and the folder at the top of a project's page) complete what you type, the way Tab does in a shell: a list under the field shows the folders whose path starts with it, each ending in `/` so you can go on into it. ↓ and ↑ pick one, Enter or a click takes it, Tab takes the only one (or what they all start with), and Escape closes the list. A path without `/` or `~` at the start is taken as under the home folder; hidden folders show once you type the dot. Clicked while empty (or with ↓), a field lists the folders in your home folder.

`[projects] default_folder` is where a shell or session with no folder of its own starts (instead of the home folder), and what New project's Folder field starts with.

**Worktrees: one folder per branch.** To work on several branches of one repo at once without keeping copies of it, use **New worktree** on a project whose folder is a git repo (on its page, or in its right-click menu). Type a branch, or pick one from the list:
- one of your local branches;
- one of origin's, checked out tracking it;
- a new name, for a new branch from origin's default branch (origin/master), not tracking it, so a push makes a branch of its own.

The dialog says which it will be and where, and warns when the branch is already checked out somewhere (git takes a branch in one folder at a time). mute fetches origin, runs `git worktree add` into `<repo>-worktrees/<branch>` beside the repo (`~/lc_sensor-worktrees/fix-foo`), and makes a sub-project of the repo's project there, named after the branch, which follows that branch's PR. Its page's breadcrumb says "worktree of lc_sensor" after its folder, in yellow, linked to the repo's project. Start Claude in it if you like. Asked from a worktree's own project, the new one goes beside it. A worktree starts with no build output: its first build is a full one.

Deleting a worktree's project offers to remove the worktree too (checked). The branch stays, and so do its commits. mute refuses while a session runs in the worktree, or while it has uncommitted changes; ignored files such as `build/` go with it.

Deleting a project asks first. Its sessions keep running and move up into its parent project, or to "Not in a project"; its sub-projects move up the same way, and one that worked in its folder keeps that folder as its own.

A sub-project can leave its folder empty, and New sub-project leaves it empty to begin with: its shells and sessions then start in its parent's folder (or the nearest one up the tree), and follow it when the parent's changes. Its page shows that folder dimmed, with whose it is; double-click it to give the sub-project one of its own, and empty it again to go back to the parent's. Its branch and PR are only read from a folder of its own, so a sub-project does not show its parent's PR a second time.

A project's row is its folder and name only; what it waits on is in the row's tooltip and on its page. A project's folder is blue, or its colour when it has one: filled while it is closed, an outline once it is opened in the Explorer. A sub-project without a colour of its own shows its parent's, filled lighter. A dot in the folder's corner shows when the project waits on you, an agent or someone else. The blue is `--folder` at the top of `static/app.css`. The project dialogs have the same colour choices.

## Carrying on an earlier Claude conversation

In New session, with Claude picked, the Conversation list holds your Claude conversations from the last 30 days, newest first (the 80 most recent). Each shows its title, folder and age. When the dialog's folder is set, as from a project, that folder's conversations come first.

Pick one to resume it in mute:
- the session runs `claude --resume <id>`, with mute's hooks (unless they are off), in the folder the conversation started in, which is where Claude looks for it;
- the Folder field shows that folder and can't be changed;
- the project whose folder it is gets picked when none was;
- the last prompt, branch and PR show under the list;
- the prompt box, if you fill it in, is sent as the next message.

A conversation still open in another Claude can't be picked: it is marked "open in another terminal", or "open in" a mute session, which means Claude is running it there. Two Claudes writing to the same conversation would garble it, so quit it there first (`/exit`), then resume it here. The list comes from what Claude keeps in `~/.claude`: the conversation files, and one file per running Claude.

Resuming by hand also works: in a mute shell, `claude --resume` shows Claude's own picker, and `claude -c` carries on the latest conversation in that folder. Both report to mute, like any `claude` typed in a mute shell.

## Other computers

One mute can also run shells and agents on other computers (a VM, a Linux box, a laptop), and show them in the same page, in the same Explorer, bell and Inbox. It reaches them over SSH, the way VS Code's Remote-SSH does: nothing is installed there by hand, and nothing there needs to reach back.

**Add a computer**: the monitor icon at the top of the Explorer. Give it an SSH host, a name from `~/.ssh/config` (the field suggests them) or `user@host`, and a short name for the page. A key (your agent's) is best: mute's own connections never ask (`BatchMode=yes`). A computer that refuses your key but takes a password, or one ssh has no host key for yet, gets a **Log in…** button instead: see "Logging in with a password" below. A port or other ssh options go in `~/.ssh/config`, under a `Host` name.

mute then, over SSH:
1. copies itself into a private folder there, `~/.mute-remote` (mode 700): `server.py`, `bin/`, the page, and uv. uv is the one that runs here when the system matches, or else downloaded from uv's GitHub releases and checked against their sha256;
2. copies your Claude settings into `~/.mute-remote/claude`: `CLAUDE.md` and the other `*.md`, `settings.json`, `hooks/`, `commands/`, `agents/`, `skills/`, `output-styles/`, `statusline.*`. Claude there runs with `CLAUDE_CONFIG_DIR` pointing to it, so it is your setup, not that computer's `~/.claude`. Paths to `~/.claude/` in `settings.json` are rewritten to that folder. The `CLAUDE.md` sent there ends with `@~/.claude/CLAUDE.md`, so Claude there also follows that computer's own `CLAUDE.md`, after yours, when it has one (Claude would otherwise skip it, and says so once);
3. starts mute there with `uv run`. uv downloads a Python of its own the first time (into the same folder: the computer's own Python is never used), and mute downloads the same Claude Code version as here, checked against Anthropic's manifest;
4. opens an SSH tunnel to it. mute there listens only on a unix socket in its folder, not on the network.

A computer's heading in the Explorer is "Projects @ name", with its projects and its sessions, and a dot: green once connected, pulsing while it connects or copies, in the needs-you colour when it can't be reached (the line under it says why). mute tries again by itself, from 5 seconds up to 5 minutes apart; right-click the heading (or its ⋯) for Try again now. The first connection to a new computer takes a minute or two (uv's Python and Claude are downloaded there); later ones take a few seconds, and only what changed is copied again.

**Logging in with a password.** When a computer refuses your key and takes a password, or ssh has no host key for it yet, its heading says so, with a **Log in…** button (also in its menu), and mute stops trying by itself: a computer may ban an address whose logins keep failing. Log in… asks for the password. The first time, it also shows the computer's host key fingerprint, to check on that computer (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) and tick before anything is sent: ssh then accepts that key and no other. mute logs in once and forgets the password: it goes to ssh through `bin/mute-askpass` and a socket that exists for that login only, and is never written to a file, an argument or an environment variable. What stays is that one SSH connection (an ssh master, `state/hosts/<name>.ctl`), and all of mute's SSH traffic to that computer, the tunnel included, goes through it. It runs on its own, so it outlives a restart of mute. It ends when the network drops or either computer sleeps (or with Log out, in the heading's menu), and the Explorer then asks again; the computer's sessions keep running there meanwhile.

A click on a computer's heading (or its arrow) folds its group, this computer's included; Alt+click folds or unfolds its projects too. A folded group's heading counts the sessions in it that are waiting on you. Folds are kept in this browser.

Its heading's menu also starts a shell or a session there, and makes a project there. New session and New project have a Computer field, and everything else works as it does here: the terminal, the hooks, answering from the page, `mute-notify` and `mute-state`, the Folder fields' completion (that computer's folders, as you type), the earlier conversations to resume (its own). Notes from there come to the bell here, which pushes them to your phone. Sessions and projects stay on their computer: dragging one onto another computer's project is refused.

Shells there are bash, as a login shell reads its files, with mute's commands and Claude put back in front of `PATH` afterwards (Debian's and Ubuntu's `/etc/profile` reset it). Sessions there outlive a dropped connection and a restart of mute here, as they do here, and come back after that computer restarts: they are held by `bin/mute-dtach`, a Python stand-in for dtach, so the computer needs nothing compiled.

Claude there starts as it does here, without its first-run wizard: on each connection, mute copies your preferences from `~/.claude.json` into Claude's state file there. That covers the theme, onboarding done, release notes and notices already seen. Your settings win over changes made there. Nothing that identifies this computer or your account goes over (`machineID`, `userID`, `oauthAccount`), nor your projects' history. Claude still asks, once per folder, whether you trust it (in the home folder, once per session).

To sign Claude in there, make a token once, on this computer, and keep it in `~/.config/mute/claude-token`:

```sh
claude setup-token                     # opens the browser; prints a token valid for a year
(umask 077; pbpaste > ~/.config/mute/claude-token)   # after copying the token (or paste it with cat > …)
```

mute hands it to mute there over SSH's stdin (never in a command line), which gives it to its sessions as `CLAUDE_CODE_OAUTH_TOKEN`. It is a login of its own, apart from this computer's: when it expires or is revoked, only the other computers are affected. Another file can be named in `[remote] claude_token_file`. A new or changed token reaches the shells opened after the next connection: Try again now / Reconnect in the computer's menu. Without a token, Claude there is not signed in, and since its first-run wizard is skipped it does not ask: run `/login` once in a Claude there.

**Remove computer** (in the same menu) closes its sessions, stops mute there and deletes `~/.mute-remote` there, which is everything mute put on it. A computer that can't be reached is only removed from the page, and the toast says so.

`[remote]` in the config sets it up; every key is optional:

```toml
[remote]
dir = ".mute-remote"           # the folder, in the home folder there
claude_version = ""            # "" = the one that runs here; "none" = no Claude there
claude_args = "--permission-mode bypassPermissions"   # added to `claude` there
claude_token_file = "~/.config/mute/claude-token"     # from `claude setup-token` (the default)
drop_hooks = ["question_light"]  # settings.json hooks that only make sense here
claude_files = ["*.md", "settings.json", "hooks", "commands", "agents", "skills", "output-styles", "statusline.*"]

[remote.computers]             # always there; the page cannot remove these
deb = "deb"                    # name = ssh host
```

Computers added from the page are kept in `state/hosts.json`. Two mutes (a test one, say) must not share a computer's folder: give one of them another `dir`.

## How it knows what an agent is doing

- **Claude Code** reports through hooks: every event is posted to mute by `bin/mute-hook`. The hooks are loaded only in mute sessions, with `claude --settings state/claude-hooks.json`. Mute adds that flag when it starts Claude itself. When you type `claude` in a mute shell yourself (your alias included), a `claude` function exported into that shell adds it. Nothing is installed globally, and `claude` outside mute is unchanged.
- **Claude Code without hooks**: with `[claude] hooks = false` in the config, Claude in mute's sessions gets none of this, and mute reads it from the terminal, as below. The page can then no longer answer Claude's questions, permissions or plans, nor show its last words or to-do list, and a turn that ends on a scheduled wakeup no longer counts as waiting. mute still learns which conversation runs in a session, from Claude's own `~/.claude/sessions/<pid>.json`, so a restart still resumes it. Restart mute after changing it; a Claude already running keeps what it started with.
- **opencode and Codex** are read from the terminal. While the agent is the foreground program, these rules apply:
  - output after you typed something means it is working;
  - a quiet terminal means it is your turn;
  - a bell or a terminal notification means it needs you.
- **Waiting on something outside**: an agent runs `mute-state waiting "CI on #482"`. A turn that ends with a scheduled wakeup or background tasks counts as waiting too. You can also choose Waiting on… or Park in a session's right-click menu. It comes back by itself the next time the agent needs you or you send it something.

## Answering from the page

Permission prompts, questions and plan approvals show in the Inbox together with what the agent said before asking, and in a bar under the agent's terminal. Answering types the same keys you would, and only once the prompt is actually on screen. When Claude asks several questions at once, the page shows them one at a time ("Question 2 of 3"), follows the terminal when you answer there instead, and ends with the review of your answers and Submit answers. A question that takes several answers has boxes to tick, then Next. You can also send a reply. If the agent is working, the reply is queued and typed in when its turn ends.

![The Inbox: decisions waiting on you (a question, a permission), a finished turn to review, and Claude's question open beside them with its three answers](docs/inbox.png)

An item can also be snoozed for 10 minutes, and a finished turn marked seen once you have looked; typing into its terminal does that too.

## Notifications

The bell collects:
- notes from agents (`mute-notify "tests are green" -t "Release 2.4" -u <link>`);
- notes from mute itself ("X is waiting on you", CI and review changes);
- messages from the ntfy topics you subscribe to.

![The bell open: a note from mute (CI passed on a pull request) and one from an agent (a docs preview is up), each with its link](docs/bell.png)

A note still unread after a few minutes is pushed to your phone through `ntfy_send`. Mute tags these pushes so it does not read them back.

Read marks are kept by the server (`state/notifications.json`), not in the browser, so every computer that opens the same mute sees the same ones. If marking read fails, the page says why. Behind a sign-in proxy, a page left open can outlive its sign-in: the page still updates, but what you do is turned away, and the message says to reload.

## Plugins

A plugin adds a part to mute that not everyone needs: the VMs view is one. A plugin loads only when the config has a `[plugins.<name>]` table, and its settings go in that table. Without the table, mute is as if the plugin did not exist.

```toml
[plugins.vms]
vmtop = "~/lc_sensor/test/infrastructure/vms/vmtop.py"
project = "lc-developers"
```

mute reads two keys of the table itself:
- `enabled = false` turns a plugin off and keeps its settings;
- `path` loads it from another folder (the default is `plugins/<name>` here).

The other keys are the plugin's own. A plugin that fails to load is left out: mute starts anyway, and the bell says why. Restart mute after changing the config.

| Plugin | |
|---|---|
| `vms` | the test VMs that lc_sensor's `vmtop.py` watches, in Google Cloud and on the UTM Macs: [plugins/vms/README.md](plugins/vms/README.md) |
| `slack` | what `slackntfy --monitor` shows: every Slack conversation, live, with threads; it never posts, and Mark read marks conversations read in Slack: [plugins/slack/README.md](plugins/slack/README.md) |

### Writing one

A plugin is a folder with any of these:
- `plugin.py`, the server's part. mute calls its `setup(plugin)` once, before it starts. `plugin` gives:
  - `plugin.config`: its table, without `enabled` and `path`;
  - `plugin.log`: a logger writing to `mute.log`;
  - `plugin.state_dir`: `<state>/plugins/<name>`, made by the plugin when it needs it;
  - `plugin.route(method, path, handler)`: an aiohttp route at `/api/plugins/<name><path>`;
  - `plugin.task(fn)`: a coroutine run while mute runs;
  - `plugin.on_startup(fn)`, `plugin.on_shutdown(fn)`;
  - `plugin.notify(title, body, url)`: a note in the bell;
  - `plugin.page`: a dict the page's script reads as `mute.config(name)`;
  - `plugin.changed()`: sends the page a new snapshot.

  `setup` raises to refuse its settings, and that refusal is what the bell shows. It runs in mute's own Python, so it should start a subprocess for anything slow or with its own dependencies, as `vms` does.
- `static/plugin.js` and `static/plugin.css`, the page's part, served at `/plugins/<name>/`. The script calls `mute.register(name, spec)`. `spec` can give:
  - `side`, `{ icon, title, view }`: a button in the activity bar and its side panel. Without `view`, the button opens the plugin's page at the whole width, and the side panel steps aside there until asked for (as `vms` does);
  - `view(id)`: a page at `#/<name>/<id>`;
  - `status(id)`: the status bar's right end on that page;
  - `nav`: its label in the phone's bottom bar;
  - `key`: `g <key>` opens it;
  - `keepScroll`: its items open in place, so going from one item to another keeps the scroll instead of going back to the top;
  - `actions`: handlers for `data-act` buttons, called with the element's `data-` attributes and the click;
  - `badge()`: a count on its activity bar button and its phone tab;
  - `afterRender()`: called after every render.

  Plugins' buttons and tabs are in the config's order.

  `window.mute` has the page's helpers (`api`, `esc`, `btn`, `clock`, `go`, `render`, …). `mute.showing(name)` says whether the plugin's page or panel is on screen. All of it is in the plugins section of `static/app.js`.

## Logs

The server logs to `state/mute.log` (rotated at 5 MB, three old files kept) and to the terminal it runs in, in local time:
- every request that changes something, and every refusal with its reason, with the client's address (`203.0.113.7 via 10.0.0.2` behind a proxy);
- pages connecting and disconnecting, with the browser ("Chrome on ChromeOS"), and terminals opening and closing;
- sessions starting, their state changes (`working -> needs (permission: …)`), answers, closing;
- notes arriving, marked read (by whom), pushed to the phone;
- ntfy and GitHub trouble, and anything that crashes, with its traceback.

`tail -f state/mute.log` follows it. `--debug` adds every hook event, page load and ntfy message; `--log FILE` puts it elsewhere, and `--log none` keeps it to the terminal. Tokens never reach the log: requests are logged by path, without the query.

## Files

- `server.py`: the whole server (aiohttp; pyte reads the screens).
- `static/`: the page, in plain JS with no build step; `vendor/` holds xterm.js 6.0.0.
- `bin/mute-hook`, `bin/mute-state`, `bin/mute-notify`: what sessions call. Mute puts `bin/` on their `PATH`, and `$MUTE_BIN` points to it.
- `bin/mute-dtach`: a Python stand-in for dtach, used on other computers.
- `plugins/`: plugins, each loaded only when the config names it; `plugins/vms` is the VMs view, `plugins/slack` the Slack one.
- `services/`: running mute as a service. `install.py` installs one from the templates: `launchd/ca.uintptr.mute.plist` (the macOS LaunchAgent) with `launchd/run`, which it starts, and `systemd/mute.service` (the Linux user service).
- `tests/`: a throwaway test server (port 7710, fake ntfy, fake vmtop, fake ssh), a throwaway Linux computer in Docker (`linux-box`), and the scripts that drive them; see `CLAUDE.md`.
- `docs/`: this page's pictures. `tests/readme_shots.py` takes them again, after a change to the page:

  ```sh
  uv run --no-project --with playwright==1.63.0 --with pillow python -I tests/readme_shots.py
  ```

  It runs a mute of its own (port 7718) with a made-up home folder, made-up repos and pull requests (its `gh` answers for them and nothing else), and made-up agents that report through mute's real hooks. Nothing from your own home folder, sessions or GitHub shows. The GIF is a real click on Allow, typed into one of those agents.
- `plan.md`: what is done, what is blocked, what is next.
