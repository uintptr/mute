# mute: the guide

Everything mute does, section by section. The [README](../README.md) is the short version.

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

Restarting the server does not end any session: it re-attaches to them. A terminal open in the page reconnects by itself and shows its screen as it was: mute keeps each terminal's recent output while it restarts, and has the program in it (Claude, an editor) draw itself again.

Restarting the computer does end them, but mute brings them back when it next starts: each session under its old name and project, a shell in its folder, and Claude resumed in its conversation (`claude --resume`) where Claude was running. Their scrollback and whatever ran in them (a build, a server) are gone. A turn the restart cut off shows as to review, and the session's log says it was brought back. A session you closed, or left with `exit`, stays closed. The same holds on other computers: their sessions come back when mute reaches them again.

Claude is started in a session once its shell is at its prompt, never while the login profile is still running or asking something. Until then the session's line says "Waiting for its shell to be ready".

**With ubw.** If [ubw](https://github.com/uintptr/ubw) is installed and its vault is locked, as it is after a restart of the computer, every shell whose profile runs `ubw auth` would ask for its password. So mute starts, and the page works, but the sessions wait, and a line under the top bar says how many. **Unlock** opens the one you used last, whose shell asks the password. Once ubw is unlocked, there or in any other terminal, all the others come back by themselves, and the other computers whose key ubw holds are tried again. **Bring back anyway** doesn't wait: each shell then asks for itself, and its Claude starts once you have answered there. Another computer with a ubw of its own has its own line and its own Unlock. There is nothing to set: without ubw, or with one never logged in to, sessions come back at once.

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

- It runs with Homebrew's Python (`python@3.15`), not uv: macOS lets a Python, not uv, drive UTM for a session (Privacy & Security → Automation → Python → UTM). It is the same Python, and so the same grant, as webterm's agent.
- What would go to the terminal goes to `~/Library/Logs/mute.log`, besides `state/mute.log`.

On Linux:

```sh
systemctl --user restart mute      # after changing server.py
systemctl --user stop mute         # stop (until the next login or boot)
journalctl --user -u mute -f       # what would go to the terminal
loginctl enable-linger $USER       # start at boot, and keep running while logged out
```

## The page

On a wide screen, mute is laid out like an IDE:
- an activity bar on the left: the Explorer, then Files (the folder of the project on screen, see [Files of a project](#files-of-a-project)), then the plugins. A plugin's button opens its page: Slack (with `[plugins.slack]`) with its conversations in the side panel, the VMs (with `[plugins.vms]`) over the whole width, the side panel stepping aside until Alt ⇧ F asks for it. The Explorer's button goes back from there to what you had open before (a project, its shell or Claude), and elsewhere shows or hides the Explorer;
- the main area shows the selected item, a project or a terminal. A session of a project opens inside the project's page, from the Explorer or the page itself: the terminal takes the page's main column, down to the bottom of the screen, under the project's strip: its PR and checks, Wake, Check now, the branch's latest build, and a line to tell the agent what to do next. The project's sessions, log and plan step aside until Hide brings them back; Full screen gives the terminal the whole main area, and Exit full screen, in the terminal's top bar, puts it back in the project's page. A session put in full screen stays so: the Explorer and every other link open it full screen, after a reload too, until its Exit full screen. mute keeps that with the session, as it keeps its name, so it holds in every browser, after clearing the browser's data, and after a restart. On a phone, a terminal always has the screen to itself;
- a status bar at the bottom counts what needs you, what is working and what is waiting. "Need you" and "to review" open the Inbox, a page with its list beside the item it shows (also `g i`, or Alt+Shift+I in a terminal); working and waiting open the Explorer, where every session is, with its state as the colour of the symbol by its name.

The browser tab's icon is mute's `>` and sparkle. The sparkle is green when all is quiet and blue while a session works. When sessions need you, the icon turns into an amber square with their count (9+ past nine), which shows on a pinned tab too, where the title doesn't. Added to a phone's home screen, mute has the same icon.

![A Claude session open inside its project's page: the project's pull request, checks and latest build at the top, the terminal under them, and the permission it asks for in a bar under the terminal](session.png)

On a wide screen, mute opens on the projects (the Explorer and the projects overview); the mute name in the top bar goes back there. Beside it is this computer's name, its hostname to begin with. Double-click it (or F2) to rename it: Enter saves, Escape cancels, and an empty name gives the hostname back. With other computers, "Rename this computer…" in the ⋯ menu of its "Projects @" heading does the same, on a phone too. The name is kept by mute, so every browser shows it: in the top bar, the tab's title, the status bar and the Explorer. It can't be the name of one of the other computers.

On a phone, mute opens on the Inbox, and the bottom bar has Inbox, Projects (the Explorer, every session included) and the plugins' tabs. A terminal's ← goes back to its project. Rather than typing into Claude's terminal there, use the bar at the bottom, "Tell it what to do next": a plain text field, so the phone's autocorrect and dictation work, and the keyboard's Send key sends it. It grows with your text. What you typed and didn't send is kept by mute for two weeks: it is there when you come back to that page, on any device. It sits above the tabs, under a project's page (with a menu to pick the session when several agents run there) and under the terminal of a session where an agent runs, so you can read the answer and reply on the same screen. The paperclip on its left attaches a photo. While the agent asks a question, a permission or a plan, it can't take a message: Send becomes Answer, which goes to the question, and what you typed stays until you leave the page. Under a terminal, the answers themselves take the bar's place.

While the agent works, **Stop** interrupts it, as Esc does in Claude Code. If it hadn't said anything yet, your message comes back into the bar, with its pictures and before anything you typed since, to change and send again; a message queued for the end of its turn is sent right away. (After an Esc in the terminal itself, Claude leaves the message in its own box for you to change. mute doesn't touch it: a queued message waits until you have sent or cleared it, and one sent from the page goes first, with yours back in the box after it.) What you haven't sent stays in the bar for two weeks, in any browser, with its pictures and the agent you picked. Under a terminal there is also a row of keys the phone's keyboard lacks: Esc (Stop while an agent works), Tab, the arrows, Enter and Ctrl+C. They leave the keyboard up or down, as it is. The + at the top starts a shell, a session or a project.

<p>
<img src="phone-inbox.png" width="260" alt="The Inbox on a phone: two decisions, one turn to review, and the sessions working or waiting">
<img src="phone-question.png" width="260" alt="A question from Claude on a phone, with what it said before asking and its three answers">
<img src="phone-projects.png" width="260" alt="Projects on a phone: the Explorer, with every session">
</p>

**+ New shell**, in the top bar, starts a shell in one click and opens its terminal, as webterm's + did. `Alt+Shift+T` does the same, in a terminal or anywhere else except a text box. It starts next to what is on screen:
- on a project's page, or in the terminal of a session that is in a project: in that project and its folder (a sub-project without a folder of its own: its parent's);
- in the terminal of a session with no project: in that session's folder;
- anywhere else: in your home folder.

The button's tooltip says where. The side panels' terminal icons, the project page's New shell and the Explorer's "New shell here" do the same. The ▾ next to it (or `n`) opens the full New session dialog, filled in for the same place: for Claude, a first prompt, or an earlier conversation.

Drag the side panel's edge to resize it (double-click the edge for the usual width). Alt ⇧ F (anywhere but a text box), or the icon above the gear in the activity bar, hides it.

### Settings

The gear at the bottom of the activity bar (in the top bar on a phone), or `,` outside a terminal, opens them. Each applies at once, to open terminals too:
- the size of the text in terminals, in files and diffs, and in the Explorer and Files. Wide screens and phones have their own: the pop-up sets those of the screen you are on. Click − or +, or type a size; ↺ puts back the usual one;
- the font of terminals, files and diffs: the list has the ones found on the computer you browse from, and Another… takes any name. A computer without it shows the default;
- the cursor's shape in terminals, and whether it blinks (a program can choose its own);
- whether selecting text in a terminal copies it;
- whether long lines wrap in files and diffs. On a phone, files always do;
- Push to my phone (the same switch as in the bell), and this computer's name.

They are kept by mute, so every browser has them. Back to defaults puts back all but the last two. To make everything larger in one browser only, use its zoom.

mute keeps nothing in your browser: its width, whether it is hidden, which view it shows, the folds, what you have seen in Slack and the VMs table's layout are kept by mute itself (`state/settings.json`), with your sessions and projects. Every browser shows the same, a change in one shows in the others at once, and clearing a browser's data loses nothing.

The Explorer is a tree of projects, with their sub-projects and sessions inside them:
- drag a project onto another to make it a sub-project;
- drag it to the top or bottom edge of a project to put it before or after that one;
- drag it onto the Projects heading to make it a top-level project again;
- drag a session onto a project to move it there (it goes last);
- drag a session onto the top or bottom half of another to put it before or after that one, in that one's project. The same works in a project page's Sessions card and in "Not in a project". A session's right-click menu also has Move up and Move down.

A project that holds others shows how many sessions are waiting on you, its sub-projects' included. On a phone, use the "Inside" field in a project's settings instead of dragging.

A click on a project's name, or on the arrow left of it, folds or unfolds it. mute keeps the folds, so every browser shows the same ones, and clearing a browser's data doesn't lose them. The click on its name also opens its page, as in VS Code. Alt+click on either folds or unfolds the project with everything inside it (Alt+click on the name leaves the page as it was), and a quick double-click on the name renames it, leaving it as it was. It has to be quicker than elsewhere: two clicks more than a quarter of a second apart fold and unfold it instead, and F2 or Rename in its menu always work. On a phone, a tap on a project's name only opens it; the button at the top of the Explorer folds or unfolds every project.

Double-click a name in the Explorer, or press F2 on it, to rename it. Right-click a project (long-press on a phone) for a menu with:
- its colour: one of twelve, none, or any colour from the picker;
- Rename, New sub-project, New shell here, New session here…, Settings, and Delete project;
- for a project with sub-projects, Fold everything inside and Unfold everything inside (whichever is left to do).

Right-click a session (long-press on a phone), in the Explorer or in a project page's Sessions, for its colour (the same choices as a project's), Rename, Waiting on… and Park (or Back, once it is parked or waiting), Move up and Move down, and Close…. A session's colour tints its row wherever it is listed and its terminal's bar; its icon keeps showing its state.

### Keys

`?` lists them all. The ones used most:

| Key | |
|---|---|
| `Ctrl K` or `/` | jump to a session, a project or a file, or run a command |
| `g i`, `g p`, `g f` | the Inbox, the projects, the files |
| `n` | New session… |
| `Alt ⇧ T` | a new shell, next to what is on screen |
| `Alt ⇧ J` | the terminal of the next session that needs you, then of those whose finished turn you haven't seen |
| `Alt ⇧ F` | the side panel, on or off |
| `b` | the notifications |
| `,` | the settings |
| `j`, `k` | the next or previous item in the Inbox |
| `a`, `⇧ A`, `d` | allow, always allow (Claude has no such choice for a file's edit), deny |
| `1` – `9` | pick an answer |
| `s`, `e`, `o`, `r` | snooze it 10 minutes, mark a finished turn seen, open its terminal, write a reply |
| `F2` | rename what is picked in the Explorer |

A terminal keeps plain keys (and `Ctrl K`) for itself; there, `Alt ⇧ I` opens the Inbox, `Alt ⇧ P` the Explorer, `Alt ⇧ K` jumps (the search box at the top shows whichever key works where you are), and `Alt ⇧ B` opens the notifications. `Ctrl ⇧ F` (`⌘ F` on a Mac) finds text in the terminal.

**The jump list** (`Ctrl K`) starts with the sessions that need you, then finished turns you haven't seen, then the most recent. It forgives a typo (`relase` finds release). It finds the files of the project on screen by name too: `collector`, `src disk` (every word is somewhere in the path), or `collector.py:120` for a line. It also runs commands: type `new worktree ledger` for New worktree in that project, or `>` for the whole list (new shells, sessions and projects, a project's settings, renaming or closing the session on screen, folding the Explorer…).

### In a terminal

- **Links** open in a new tab with a click: any `https://` address, and the ones a program names (hover one to see where it goes).
- **Files** named in a terminal (`src/collector.py:120`, a path in a traceback, a diff or `git status`) are links too, when the file exists: a click opens it at that line, Ctrl+click (`⌘` on a Mac) in a new tab. A relative path is looked for in the folder the program is in, then in the project's. With a mouse only: on a phone, a tap in a terminal brings up the keyboard.
- **Find** (`Ctrl ⇧ F`, `⌘ F` on a Mac) searches the terminal and its scrollback, from the bottom up. Enter goes to the match before, Shift+Enter to the one after, Escape closes it.
- **Screenshots**: paste one (`⌘ V` on a Mac, `Ctrl V` elsewhere) or drop a file on the terminal. mute saves it on the computer the session runs on and types its path; Claude Code shows it as `[Image #1]`. Nothing is sent until you press Enter. In a plain shell, `Ctrl V` keeps its usual meaning: use the browser's own paste, or drop the file. Any file up to 25 MB works, on other computers too.

- **Its size** is the same on every screen that shows it: that of the one you are using. Open a session on your phone, or tap its terminal, and it takes the phone's width; move the mouse over it on the laptop, or type there, and it is the laptop's again. What Claude wrote for a wide screen stays whole and in order when you scroll up on a phone, but its lines break in the middle of words there, and a wide table comes out in pieces. The last screenful is always laid out for the screen you are on.

In the line that tells an agent what to do next, paste, drop, or use the paperclip (on a phone, it offers the camera and your photos). The picture waits there, with a × to remove it, and goes with your message. These files are kept two weeks, in `state/files/`.

## Projects

![A project's page: where it works (a worktree of another project's repo), its approved pull request and its checks, and its session waiting on CI](project.png)

A project is one piece of work: a name, a folder if it has one, and the sessions working on it. Its page shows where it works, its status, and how far along it is, on a track from Plan through Build, PR open, CI and Review to Merged. Under that, a strip watches GitHub for you:
- the pull request and its checks: the passing ones fold into one line; a failing one has a Log button, which shows the end of the failed job's log;
- Check now, rather than waiting for the next check (every minute; `--gh-poll`);
- Wake the agent when CI or review changes: ticked, a change is typed into the project's idle Claude sessions as their next prompt (`[mute] CI failed on PR #482: lint. Carry on from there.`);
- the branch's latest build (below);
- a line to tell the agent what to do next, kept until its current step ends. What is queued shows under it (and under the agent's terminal), with Take back for a message not sent yet. On a phone it is a bar at the bottom of the page instead (see below).

With a session open in the page, all this shrinks to leave the height to its terminal: one line for the project, its pull request, folder and stage, and one for the message to the agent, the count of checks, Wake and Check now. Failing checks, with their Log, and the latest build keep a line of their own. Hide, or a click on the project's name, brings the full page back.

**Changes.** A project's page lists the files changed in its folder, with the lines added and removed. Click one to see its diff. **Uncommitted** is what isn't committed yet, new files included; **Since origin/main** (or whatever origin's default branch is) is everything the branch changes, with its commits. The list is read again when an agent's turn ends; Refresh does it now. A finished turn in the Inbox has the same card, for the folder its session works in, so you can review it from a phone. mute only reads the repo, and takes no lock an agent's git could trip on. **Open the file**, above a diff, shows the whole of it.

### Files of a project

The Files button, under the Explorer's in the activity bar (or `g f`), shows the folder of the project on screen in the side panel, or a session's own folder when it is in no project. Files changed since the last commit have their letter and colour (`M` changed, `A` new, `U` in conflict), and a folder with some inside has a dot; what git ignores is dimmed. mute remembers the folders you open, in every browser. The buttons at the top find a file by name, read the folder again (it does so by itself every 20 seconds, and when an agent's turn ends), and fold everything.

A click on a file opens it in the main area, with line numbers and colours. It follows the file: when an agent changes it, the page does too, without moving. A click on a line's number puts that line in the address, to come back to or to send. Escape, or ← at the top, goes back to where you were, the terminal most of the time. Pictures show as pictures; a binary file only has Download. A file over 2 MB shows its first 2 MB, and Download gives all of it (up to 100 MB from another computer).

It only shows files: to change one, ask the agent, or use an editor in a shell. On a phone, Files is a link at the top of a project's page.

A project with a GitHub repo follows the pull request of its branch (or the one set in Project settings). Its status shows as GitHub words it — Draft, Ready for review, Approved, Changes requested, Merged or Closed — next to the project's name, on its card, in the strip at the top of its page and in the status bar; a change of status goes to the project's log and the bell. When several projects follow the same pull request (two checkouts on its branch, or projects sharing a folder), a change is one note in the bell; each project's log still has it.

The strip also shows the branch's latest build: the newest run started by hand on that branch (Run workflow on GitHub, or `gh workflow run`), with or without a PR. It gives the workflow and run number (a link to it), whether it passed, failed, was cancelled or is still running, when it finished and how long it took (or when it started), and the commit it built, followed by the folder's own ("the folder is at …") when the folder has moved on since. A failed one has a Log button, like failing checks. A build is only shown: it sends no note, writes nothing in the log and never wakes the agent. `main` and `master` show none, as they show no PR.

The top of a project's page says where it works: its folder (double-click to change it), its GitHub repo (a link), and its branch. When other projects use the same folder or follow the same pull request, it ends with "also:" and their names, each a link; hovering one says which it shares.

A project's folder can be set or changed later from its page: double-click the end of the path at the top ("no folder" when there is none; one tap on a phone), type or pick a folder, and press Enter. Escape cancels; an empty box takes the folder away. Project settings has the same field.

Folders in your home folder are shown without `~/` (`ledger`, `src/mute`), the home folder itself as `~`, and any other folder in full (`/tmp/build`); on another computer, its own home folder counts. Folder boxes still show and take `~/`.

The Folder fields (new project, new session, project settings, and the folder at the top of a project's page) complete what you type, the way Tab does in a shell: a list under the field shows the folders whose path starts with it, each ending in `/` so you can go on into it. ↓ and ↑ pick one, Enter or a click takes it, Tab takes the only one (or what they all start with), and Escape closes the list. A path without `/` or `~` at the start is taken as under the home folder; hidden folders show once you type the dot. Clicked while empty (or with ↓), a field lists the folders in your home folder.

`[projects] default_folder` is where a shell or session with no folder of its own starts (instead of the home folder), and what New project's Folder field starts with.

**Worktrees: one folder per branch.** To work on several branches of one repo at once without keeping copies of it, use **New worktree** on a project whose folder is a git repo (on its page, or in its right-click menu). Type a branch, or pick one from the list:
- one of your local branches;
- one of origin's, checked out tracking it;
- a new name, for a new branch from origin's default branch (origin/master), not tracking it, so a push makes a branch of its own.

The dialog says which it will be and where, and warns when the branch is already checked out somewhere (git takes a branch in one folder at a time). mute fetches origin, runs `git worktree add` into `<repo>-worktrees/<branch>` beside the repo (`~/ledger-worktrees/fix-foo`), and makes a sub-project of the repo's project there, named after the branch, which follows that branch's PR. Its page's breadcrumb says "worktree of ledger" after its folder, in yellow, linked to the repo's project. Start Claude in it if you like. Asked from a worktree's own project, the new one goes beside it. A worktree starts with no build output: its first build is a full one.

**What a new worktree brings along.** Files git ignores, such as an `.env` or a toolchain kept out of git, aren't in a new checkout. List them in a `.worktreeinclude` at the root of the repo, in `.gitignore` syntax, the way Claude Code does for its own worktrees. mute copies from the main clone whatever matches it and git ignores, unless the branch already has it. The dialog says what it will copy, and afterwards a note says what it copied and what it didn't. On a Mac (APFS), or on Linux with btrfs or XFS, the copy is a clone: a 15 GB toolchain takes seconds and next to no disk. Elsewhere, a path is copied plainly only up to 100 MB; a bigger one is left out, and the note says so. Claude Code's own worktrees (`claude -w`) can go in the same `<repo>-worktrees` folder, through a hook in your Claude settings, and mute removes those like its own.

New session can do the same in one step: for a project whose folder is a git repo, tick **In a new worktree** and type or pick the branch, with the same list and hints. The worktree and its sub-project are made first, then the session starts there. The Folder field is not used then, and neither is an earlier conversation, since one resumes in the folder it started in.

**Removing worktrees, to get the disk back.** A worktree is a whole checkout, build output and all, so they add up on a laptop short of space. Deleting a worktree's project offers to remove the worktree too (checked). Before you confirm, the dialog says:
- how much space it frees (on a Mac, without what it shares with a clone);
- which sessions run in it: they are closed with it;
- its uncommitted changes, a few of them listed. Remove stays greyed out until you tick **Discard them**, since they can't be recovered. To keep them, commit or stash them first, or untick the worktree and delete only the project.

The branch stays, and so do its commits. Ignored files such as `build/` go with the folder.

The page of a repo's own project (its main clone) has a **Worktrees** card when the repo has any: every worktree git knows, made by mute or by hand, with its branch, its folder, its project and the sessions in it. **Measure sizes** measures each, one at a time (a big build tree takes a while), and adds them up. On a Mac it counts only what removing it would free: what a worktree shares with a clone (a toolchain cloned from the main clone) doesn't count. Elsewhere it is `du`, which counts shared blocks too. **Remove…** removes one, with the same dialog: for a worktree with a project, it deletes that project as well. A worktree whose folder was deleted by hand reads "folder gone": **Prune** makes git forget it (`git worktree prune`), and so does deleting its project.

Deleting a project asks first. Its sessions keep running and move up into its parent project, or to "Not in a project"; its sub-projects move up the same way, and one that worked in its folder keeps that folder as its own.

A sub-project can leave its folder empty, and New sub-project leaves it empty to begin with: its shells and sessions then start in its parent's folder (or the nearest one up the tree), and follow it when the parent's changes. Its page shows that folder dimmed, with whose it is; double-click it to give the sub-project one of its own, and empty it again to go back to the parent's. Its branch and PR are only read from a folder of its own, so a sub-project does not show its parent's PR a second time.

A session's row starts with a terminal icon (`>_` in a box, as on the New shell button) for a shell and a sparkle (✦) for an agent (Claude, opencode, Codex), in the colour of its state: amber when it needs you, pulsing blue while it works, lilac while it waits on someone else, green once it has finished, grey for a shell or one parked. The same symbol is in its terminal's top bar and in the jump list (Ctrl K). It follows what runs in the terminal: start Claude in a shell and its terminal icon turns into a sparkle, and back once Claude exits. In a project's right-click menu and a computer's, what each New item makes is drawn before it: the terminal icon for New shell, the sparkle for New session, a folder for New sub-project and New project, a worktree's folder for New worktree.

In the Explorer, a session's row is its icon, its name and how long it has been in its state; what it is doing (Claude's last words, its question, a shell's folder) is in the row's tooltip, under its name on its project's page, and in the Inbox. A project's row is its folder and name only; what it waits on is in the row's tooltip and on its page. A project's folder is blue, or its colour when it has one: filled while it is closed, an outline once it is opened in the Explorer. A sub-project without a colour of its own shows its parent's, filled lighter. A project whose folder is a git worktree has a branch drawn in its folder, and its tooltip says whose worktree it is. A session whose turn finished while you weren't looking has an amber dot on its icon, until you open it, click in its terminal, type into it, answer it, or press Mark seen in the Inbox, the way an email stays unread until you open it. Opening a page that is already on it (a reload) doesn't count, nor does picking it in the Inbox's list: the item stays there until Mark seen or Open terminal. A project's folder has no dot, unless the project is folded: its sessions hidden, the dot in the folder's corner stands for everything inside it, its sub-projects included at any depth, so the outermost folded folder shows it. It is amber when a session in there needs you or finished unseen (even with another one working), the working colour when one works, and the waiting colour when one waits on someone else or a pull request's checks or review are pending. The project dialogs have the same colour choices.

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

**Add a computer**: the monitor icon at the top of the Explorer. Give it an SSH host, a name from `~/.ssh/config` (the field suggests them) or `user@host`, and a short name for the page. A key (your agent's) is best: mute's own connections never ask for a password. A computer that refuses your key but takes a password, or one ssh has no host key for yet, gets a **Log in…** button instead: see "Logging in with a password" below. A port or other ssh options go in `~/.ssh/config`, under a `Host` name.

mute then, over SSH:
1. copies itself into a private folder there, `~/.mute-remote` (mode 700): `server.py`, `bin/`, the page, and uv. uv is this computer's when the system matches, or else uv's own release for that system, checked against its sha256;
2. copies your Claude settings into `~/.mute-remote/claude`: `CLAUDE.md` and the other `*.md`, `settings.json`, `hooks/`, `commands/`, `agents/`, `skills/`, `output-styles/`, `statusline.*`. Claude there runs with `CLAUDE_CONFIG_DIR` pointing to it, so it is your setup, not that computer's `~/.claude`. Paths to `~/.claude/` in `settings.json` are rewritten to that folder. The `CLAUDE.md` sent there ends with `@~/.claude/CLAUDE.md`, so Claude there also follows that computer's own `CLAUDE.md`, after yours, when it has one (Claude would otherwise skip it, and says so once);
3. starts mute there with `uv run`. uv downloads a Python of its own the first time (into the same folder: the computer's own Python is never used), and mute downloads the same Claude Code version as here, checked against Anthropic's manifest;
4. opens an SSH tunnel to it. mute there listens only on a unix socket in its folder, not on the network.

A computer's heading in the Explorer is "Projects @ name", with its projects and its sessions, and a dot: green once connected, pulsing while it connects or copies, in the needs-you colour when it can't be reached (the line under it says why). mute tries again by itself, from 5 seconds up to 5 minutes apart; right-click the heading (or its ⋯) for Try again now. The first connection to a new computer takes a minute or two (uv's Python and Claude are downloaded there); later ones take a few seconds, and only what changed is copied again.

**Keeping up with this computer.** Each connection sends your Claude settings, Claude's preferences and the token again, and copies mute again when its code changed here (mute there restarts; its sessions keep running, and the older version's folder becomes a link to the new one, so their hooks, `mute-notify` and `mute-state` still work). Claude and uv follow too, without restarting anything there:
- Claude: when Claude updates here, mute notices within 15 seconds and tells the other computer, which downloads that version beside the one it has and points `claude` to it (`~/.mute-remote/claude-bin/bin/claude`, first in its shells' `PATH`). A Claude already running there keeps the version it started with; the next `claude` started there, in any shell, old ones included, is the new one. The version before stays for the Claudes still running it, and older ones are removed, as Claude's own updater does. Claude's own updater is off there: it follows this computer instead. A `claude_version` in the config pins one version instead.
- uv: when its version here differs from the one there, it is replaced at the next connection. mute there runs on it from its next start.

**Logging in with a password.** When a computer refuses your key and takes a password, or ssh has no host key for it yet, its heading says so, with a **Log in…** button (also in its menu), and mute stops trying by itself: a computer may ban an address whose logins keep failing. Log in… asks for the password. The first time, it also shows the computer's host key fingerprint, to check on that computer (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) and tick before anything is sent: ssh then accepts that key and no other. mute logs in once and forgets the password, which is never written to a file, an argument or an environment variable. What stays is that one SSH connection, and all of mute's SSH traffic to that computer goes through it. It runs on its own, so it outlives a restart of mute. It ends when the network drops or either computer sleeps (or with Log out, in the heading's menu), and the Explorer then asks again; the computer's sessions keep running there meanwhile.

A click on a computer's heading (or its arrow) folds its group, this computer's included; Alt+click folds or unfolds its projects too. A folded group's heading counts the sessions in it that are waiting on you. mute keeps these folds too.

Its heading's menu also starts a shell or a session there, and makes a project there. New session and New project have a Computer field, and everything else works as it does here: the terminal, the hooks, answering from the page, `mute-notify` and `mute-state`, the Folder fields' completion (that computer's folders, as you type), the earlier conversations to resume (its own). Notes from there come to the bell here, which pushes them to your phone. Sessions and projects stay on their computer: dragging one onto another computer's project is refused.

Shells there are bash, reading your login files. Sessions there outlive a dropped connection and a restart of mute here, as they do here, and come back after that computer restarts. A Python stand-in for dtach holds them, so the computer needs nothing compiled.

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
claude_version = ""            # "" = the one that runs here, followed as it updates; "none" = no Claude there
claude_args = "--permission-mode bypassPermissions"   # added to `claude` there
claude_token_file = "~/.config/mute/claude-token"     # from `claude setup-token` (the default)
drop_hooks = ["question_light"]  # settings.json hooks that only make sense here
claude_files = ["*.md", "settings.json", "hooks", "commands", "agents", "skills", "output-styles", "statusline.*"]

[remote.computers]             # always there; the page cannot remove these
deb = "deb"                    # name = ssh host
```

Computers added from the page are kept in `state/hosts.json`. Two mutes (a test one, say) must not share a computer's folder: give one of them another `dir`.

## Containers

A container of this computer's docker works as another computer does, without a second machine: the box with a + in the Explorer's bar, beside Add a computer, makes one. A few seconds later it is in the Explorer, "Projects @ name", with a box beside its dot, and its shell is on screen: make folders, start `claude` or `opencode`, make projects. What an agent installs, runs or breaks there is only there. It needs `docker` on this computer (or something that answers as it does), and an image with a shell; Debian, Ubuntu and Alpine all do. Nothing has to be in the image: no SSH server, no agent, no Python.

**New container…** (also in this computer's menu, the jump list and Add a computer):
- **Name**: `box` unless you say otherwise.
- **Start with**: a shell, Claude, opencode, or nothing.
- **Image**: Microsoft's Debian for development (git, curl, sudo…) unless you name another. Docker downloads one that isn't here.
- **Ports**: what it serves, opened on this computer only (`127.0.0.1`). `3000`, or `8080:80` for its port 80 on 8080 here.
- **A copy of a project's repo in it**: none, or one of your projects (below).
- **Let Claude work there without asking** (`--permission-mode bypassPermissions`): what a container is good for, since what it can break is in it.
- **Give it opencode's API keys**: the ones opencode has here, by provider. Without it, log in there (`opencode auth login`). A login made in a browser is never copied: it renews itself, and two computers with the same one would log each other out.

Its heading's menu has **New shell**, **New session…**, **New project…**, and **Shell as root**, to install packages (`apt install …`). New project and New session offer to make a folder that isn't there. **Stop** ends its sessions and **Start** brings them back, as after a restart of a computer: shells in their folders, Claude and opencode in their conversations. Its files and packages stay until **Delete container…**, which takes them all. A container that ran when this computer restarted starts again by itself.

**What it gets**: your Claude settings and preferences, as other computers do; Claude's login token (`~/.config/mute/claude-token`, see above); your name and email for git's commits. Claude and opencode are not downloaded for each: one copy, this computer's own when the system is the same, serves them all, and follows it as it updates. (opencode is only there when this computer's runs in it: not on Alpine, nor on a Mac.)

**What it doesn't**: anything of this computer's disk but those two programs, read-only. Not your home folder, your SSH keys and agent, or docker.

### With a copy of a project's repo

Pick a project in **New container…**, or start from the project's page or menu: the container then has a clone of its own of the project's repo, at the same path as here, and a project for it. You see its files and changes in mute, and its commits come to your repo when you bring them over. The project's folder must be in a git repo, with a commit.
- **Branch**: what the clone is on. Empty, the branch your folder is on; one of yours or of origin's; or a new name, for a new branch from origin's default one. It starts from what is committed: your uncommitted changes stay with you, but for what `.worktreeinclude` lists (up to 100 MB each), as for a new worktree.
- **Made from**: when the project has a `Dockerfile` (or `Containerfile`, or `.devcontainer/Dockerfile`), the container can be made from that instead of an image.

The clone has origin's branches as you last fetched them, and the tags. Your other local branches don't go along, nor what git-lfs or submodules keep elsewhere. Git is installed in the image when it is missing.

**Bring commits over** (its project's page, its heading's menu, the jump list) fetches what was committed there into your repo. Each branch arrives under its name when that is new here. When you already have a branch of that name, it is left alone and the commits arrive on `<branch>-<container>`, such as `main-shop`; the exception is the branch the container was made on, which moves on if it isn't checked out anywhere and only gains commits. Nothing is checked out or merged: look at the branch, then merge or push it as any other. You can do it as often as you like. **Delete container…** says first what only it has: commits that aren't here yet, files not committed, stashes, commits on no branch, and the other folders you made projects or sessions in. Bringing commits over takes branches only, so give what you want to keep one.

So an agent commits there, and you push from here. It can `git fetch` only what needs no login: for newer commits of a private repo, make a new container.

### Three things to know

- It has the network, so an agent there can send out what it can read: its files, Claude's token, and opencode's keys if you gave them.
- What you bring over is an agent's work, like any other's branch: once you check it out, its scripts, its `Makefile`, its git hooks if your repo uses some from the tree, and its `.claude/settings.json` are yours to run. Bringing it over runs nothing.
- From a container, mute's page could open a shell here, so mute refuses requests that come from one it made. Where it can't tell (on a Mac, through a reverse proxy) or doesn't refuse (one you attached to), its heading says that it can open shells here: start mute with `--token-file` to close that.

### One that runs already

**Attach to a container…** (this computer's heading, the jump list, Add a computer) is for one that runs already, however it was made. mute copies itself into `~/.mute-remote` in it and works as that container's own user, on whatever is in it; it never starts, stops or deletes it, and Remove from mute deletes that folder. Claude is downloaded there; opencode is up to the container.

`[containers]` in the config; every key is optional:

```toml
[containers]
image = "mcr.microsoft.com/devcontainers/base:debian"  # what New container… offers first
claude_args = ""               # added to `claude` in them (default: [remote] claude_args)
run_args = ["--memory=8g"]     # more options for `docker run`
docker = "docker"              # the program
```

## How it knows what an agent is doing

- **Claude Code** reports through hooks: every event is posted to mute by `bin/mute-hook`. The hooks are loaded only in mute sessions, with `claude --settings state/claude-hooks.json`. Mute adds that flag when it starts Claude itself. When you type `claude` in a mute shell yourself (your alias included), a `claude` function exported into that shell adds it. Nothing is installed globally, and `claude` outside mute is unchanged.
- **Claude Code without hooks**: with `[claude] hooks = false` in the config, Claude in mute's sessions gets none of this, and mute reads it from the terminal, as below. The page can then no longer answer Claude's questions, permissions or plans, nor show its last words or to-do list, and a turn that ends on a scheduled wakeup no longer counts as waiting. mute still learns which conversation runs in a session, from Claude's own files, so a restart still resumes it. Restart mute after changing it; a Claude already running keeps what it started with.
- **opencode 2.x** reports through a plugin of mute's, `bin/opencode-mute`, which its terminal loads in mute's sessions only: mute names it in `OPENCODE_CLI_CONFIG_CONTENT`, after the terminal plugins your own `cli.json` lists, so yours still load. Nothing is installed globally, and `opencode` outside mute is unchanged. The page then has what it has for Claude: its last words, its permissions and questions to answer, Stop, messages, and its conversation resumed after a restart of the computer.
  - A session follows the conversation on its screen. Go to another one there (a tab, `/new`), and the session is about that one.
  - opencode runs its agents in a server of its own, in the background, that outlives its terminals. Closing a session in mute stops the turn it is on; quitting opencode yourself while it works doesn't.
  - Terminal plugins turned on in opencode's own settings while it runs show in the next session you start.
  - `[opencode] plugin = false` in the config turns this off: opencode is then read from the terminal, as below. Restart mute after changing it; it applies to new sessions.
- **opencode 1.x, Codex and other agents** are read from the terminal (Codex has not been tried yet). While the agent is the foreground program, these rules apply:
  - output after you typed something means it is working;
  - a quiet terminal means it is your turn;
  - a bell or a terminal notification means it needs you.
- **Waiting on something outside**: an agent runs `mute-state waiting "CI on #482"`. A turn that ends with a one-off scheduled wakeup counts as waiting too, until a turn ends without one. Background tasks don't: a turn that leaves one running (a dev server, a watch) is finished like any other. Nor do Claude's jobs that repeat (a check every half hour, `/loop 5m`): there is always a next run. What such a run ends with isn't marked to review, so a job doesn't bring the dot back each time; a run that fails or asks something still needs you, and an agent that finds something can tell you with `mute-notify`. You can also choose Waiting on… or Park in a session's right-click menu. It comes back by itself the next time the agent needs you or you send it something.

## Answering from the page

Permission prompts, questions and plan approvals show in the Inbox together with what the agent said before asking, and in a bar under the agent's terminal. Answering Claude types the same keys you would, and only once the prompt is actually on screen. When it asks several questions at once, the page shows them one at a time ("Question 2 of 3"), follows the terminal when you answer there instead, and ends with the review of your answers and Submit answers. A question that takes several answers has boxes to tick, then Next. You can also send a reply. If the agent is working, the reply is queued and typed in when its turn ends.

opencode is answered through its plugin, not with keys. The page also says what Always would cover, as opencode tells it: `touch *` for a command, "every edit" for a file. A subagent's requests show in the session that started it, and when several wait at once they come one after the other. Denying one without a word ends its turn; with a word, it carries on from what you said.

![The Inbox: decisions waiting on you (a question, a permission), a finished turn to review, and Claude's question open beside them with its three answers](inbox.png)

An item can also be snoozed for 10 minutes, and a finished turn marked seen once you have looked; typing into its terminal does that too.

## Notifications

The bell collects:
- notes from agents (`mute-notify "tests are green" -t "Release 2.4" -u <link>`);
- notes from mute itself ("X is waiting on you", CI and review changes);
- messages from the ntfy topics you subscribe to.

![The bell open: the Push to my phone switch, on; a note from mute (CI passed on a pull request) and one from an agent (a docs preview is up), each with its link](bell.png)

A note still unread after a few minutes is pushed to your phone: mute sends it to the [ntfy](https://ntfy.sh) topic your phone follows, whose address goes in the config. Without one, notes stay in the bell.

```toml
[ntfy]
push_url = "https://ntfy.example.org/my_topic"
push_after_minutes = 5  # 0 for no pushes
```

When ntfy can't be reached, as when a laptop has just woken up, mute tries again until the note is pushed or read. It tags its pushes `mute`, and leaves out what has that tag when it follows a topic, so they don't come back to the bell. The topic has to take messages without a login.

**Turning pushes off.** "Push to my phone", at the top of the bell's panel, turns them off and on. While it is off, the bell in the top bar is crossed out, nothing goes to your phone, and notes still collect in the bell. Turned back on, only notes that arrive after that are pushed, not the ones that piled up meanwhile. mute keeps the setting (`state/settings.json`), so every browser sees the same, and it lasts through a restart. When the config rules pushes out (`push_after_minutes = 0`, or no `push_url`), the switch says so and can't be turned on.

**Quiet hours.** Nothing is pushed from 17:00 to 08:00, in the computer's own time; notes still reach the bell. One that comes due meanwhile is pushed when quiet hours end, if you haven't read it by then. To change them, or to have none, set them in the config's `[ntfy]` table:

```toml
[ntfy]
quiet_start = "22:00"   # or "2200"; one set alone keeps the other's default
quiet_end = "07:00"     # both "" for no quiet hours
```

mute reads them when it starts (`systemctl --user restart mute`, or `launchctl kickstart -k` on the Mac), and its log says which they are. A time it can't read stops it with a message saying which.

Read marks are kept by the server (`state/notifications.json`), not in the browser, so every computer that opens the same mute sees the same ones. If marking read fails, the page says why. Behind a sign-in proxy, a page left open can outlive its sign-in: the page still updates, but what you do is turned away, and the message says to reload.

## Plugins

A plugin adds a part to mute that not everyone needs: the VMs view is one. A plugin loads only when the config has a `[plugins.<name>]` table, and its settings go in that table. Without the table, mute is as if the plugin did not exist.

```toml
[plugins.vms]
project = "my-project"
```

mute reads two keys of the table itself:
- `enabled = false` turns a plugin off and keeps its settings;
- `path` loads it from another folder (the default is `plugins/<name>` here).

The other keys are the plugin's own. A plugin that fails to load is left out: mute starts anyway, and the bell says why. Restart mute after changing the config.

| Plugin | |
|---|---|
| `vms` | a Google Cloud project's VMs, with their graphs and what they cost, and those a program of yours adds: [plugins/vms/README.md](../plugins/vms/README.md) |
| `slack` | what `slackntfy --monitor` shows: every Slack conversation, live, with threads; it never posts, and Mark read marks conversations read in Slack: [plugins/slack/README.md](../plugins/slack/README.md) |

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

  `window.mute` has the page's helpers (`api`, `esc`, `btn`, `clock`, `go`, `render`, …). `mute.showing(name)` says whether the plugin's page or panel is on screen. What a plugin remembers goes through mute, never the browser's storage: `mute.pref('<name>.<key>', default)` reads it and `mute.setPref('<name>.<key>', value)` sets it (`null` forgets it), the same in every browser. All of it is in the plugins section of `static/app.js`.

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
- `static/`: the page, in plain JS with no build step; `vendor/` holds xterm.js 6.0.0 and its add-ons (fit, unicode11, web-links, search), and highlight.js 11.13.0, which colours the files (loaded with the first one opened).
- `bin/mute-hook`, `bin/mute-state`, `bin/mute-notify`: what sessions call. Mute puts `bin/` on their `PATH`, and `$MUTE_BIN` points to it.
- `bin/mute-dtach`: a Python stand-in for dtach, used on other computers.
- `plugins/`: plugins, each loaded only when the config names it; `plugins/vms` is the VMs view, `plugins/slack` the Slack one.
- `services/`: running mute as a service. `install.py` installs one from the templates: `launchd/ca.uintptr.mute.plist` (the macOS LaunchAgent) with `launchd/run`, which it starts, and `systemd/mute.service` (the Linux user service).
- `tests/`: a throwaway test server (port 7710, fake ntfy, fake Google Cloud, fake ssh), a throwaway Linux computer in Docker (`linux-box`), and the scripts that drive them; see `CLAUDE.md`.
- `docs/`: this guide, and the pictures. `tests/readme_shots.py` takes them again, after a change to the page:

  ```sh
  uv run --no-project --with playwright==1.63.0 --with pillow python -I tests/readme_shots.py
  ```

  It runs a mute of its own (port 7718) with a made-up home folder, made-up repos and pull requests (its `gh` answers for them and nothing else), and made-up agents that report through mute's real hooks. Nothing from your own home folder, sessions or GitHub shows. The GIF is a real click on Allow, typed into one of those agents.
- `plan.md`: what is done, what is blocked, what is next.
