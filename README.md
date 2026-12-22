# mute

An IDE for LLM sessions. mute runs many Claude Code, opencode and Codex sessions at once, in one browser page laid out like VS Code or Zed: your projects and their sessions in an Explorer on the left, the session you picked in the middle, and a status bar that counts what needs you.

![The projects overview: the Explorer on the left, with projects, sub-projects and their sessions, each with a terminal icon (a shell) or a sparkle (Claude) in its state's colour; the projects' cards on the right, with their pull requests; the status bar counting what needs you](docs/projects.png)

- **See who needs you.** Each session says whether it needs you (a permission, a question, a plan to approve), is working, is waiting on something outside (CI, a review), or has finished.
- **Answer from the page.** Allow, deny or pick an answer in the Inbox, with what the agent said before asking.
- **Review from the page.** What a session changed, file by file, with the diffs, on a phone too.
- **Projects follow their pull request**: its status, its checks, the branch's latest build. A change can wake the agent.
- **Sessions last.** They are real terminals, and they outlive the browser, the server and a reboot, with Claude resumed in its conversation.
- **Other computers**, over SSH, in the same page. Nothing to install there.
- **A bell** for notes from agents, CI and ntfy. What you leave unread goes to your phone.

![A session asks to run its tests; Allow in the Inbox; the agent carries on in its project's page and finishes](docs/demo.gif)

## Run it

```sh
./server.py      # needs uv and dtach; gh for GitHub
```

Then open http://127.0.0.1:1984. `./server.py --address 0.0.0.0 --allow 10.0.0.2` lets another machine in, and `services/install.py` runs mute as a service (launchd or systemd). Settings go in `~/.config/mute/config.toml`: see `config.example.toml`.

Claude Code reports to mute through its hooks, which load only in mute's sessions: nothing is installed globally. opencode and Codex are read from the terminal.

## A tour

**A session inside its project.** The terminal sits under the project's pull request, its checks and its latest build; what the agent asks shows in a bar under it.

![A Claude session open inside its project's page: the project's pull request, checks and latest build at the top, the terminal under them, and the permission it asks for in a bar under the terminal](docs/session.png)

**The Inbox.** Everything waiting on you, one decision at a time.

![The Inbox: decisions waiting on you (a question, a permission), a finished turn to review, and Claude's question open beside them with its three answers](docs/inbox.png)

**A project.** Where it works (here a git worktree: one folder per branch), its pull request, its sessions.

![A project's page: where it works (a worktree of another project's repo), its approved pull request and its checks, and its session waiting on CI](docs/project.png)

**On a phone**, the Inbox is the home screen.

<p>
<img src="docs/phone-inbox.png" width="260" alt="The Inbox on a phone: two decisions, one turn to review, and the sessions working or waiting">
<img src="docs/phone-question.png" width="260" alt="A question from Claude on a phone, with what it said before asking and its three answers">
<img src="docs/phone-projects.png" width="260" alt="Projects on a phone: the Explorer, with every session">
</p>

## More

[The guide](docs/guide.md) has the rest:
- [the page](docs/guide.md#the-page), and [every key](docs/guide.md#keys) (or press `?`);
- [projects](docs/guide.md#projects), worktrees and sub-projects;
- [resuming an earlier Claude conversation](docs/guide.md#carrying-on-an-earlier-claude-conversation);
- [other computers](docs/guide.md#other-computers);
- [how mute knows what an agent is doing](docs/guide.md#how-it-knows-what-an-agent-is-doing);
- [notifications](docs/guide.md#notifications), [plugins](docs/guide.md#plugins) and [logs](docs/guide.md#logs).

The pictures show made-up projects. `tests/readme_shots.py` takes them.
