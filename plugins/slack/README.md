# Slack plugin

What `slackntfy --monitor` prints in a terminal, as a page in mute: the messages of every Slack conversation you are in, live, starting with the last few hours. It shows:
- the conversations with something in that time, the latest first, each with its last message;
- one feed of every conversation, the newest at the bottom, or one conversation at a time;
- Slack's formatting: links, `code`, code blocks, *bold*, _italic_, ~strike~, quotes, emoji, @people and #channels by name;
- the files a message carries, by name;
- what slackntfy would push (a DM, a mention, a keyword you watch), marked with its reason. **For me only** shows just those.

A reply right under its parent sits behind a bar. A reply whose parent is further up, or older than the feed, names it ("↳ Alice: does anyone know…"). Click that line, or "2 replies" under a parent, to read the whole thread under it. The thread is read from Slack then, so it has the replies the feed never saw.

Every message has a link to it in Slack (↗, on hover) and a button that copies that link, and a conversation's page has **Open in Slack**.

## Read here, read in Slack

Opening a conversation reads it in Slack too, up to its newest message on the page, as opening it in the Slack app does: the Slack app and your phone show it read, and pushes slackntfy still holds for it are dropped. What arrives while it is open is read as it shows. That is only while you are there: a message that comes while the window doesn't have the focus, or while you are scrolled up, stays unread in Slack until you are back on it.

The All conversations feed reads nothing in Slack by itself, or a glance at it would clear everything. It has **Mark all read** for that.

**Mark read**, on a conversation's page (or ✓✓ on its row in the list, on hover), does the same without opening it, or whatever the window's focus. **Mark all read**, on the All conversations feed (or ✓✓ on its row), does it for every conversation. The new marks in mute go with it. A toast says what Slack did.

How far you have read is the one thing the page changes in Slack: it never posts or reacts. And it is careful about it:
- it never moves a read marker back. Slack's `conversations.mark` would just as well mark newer messages unread (it is how Slack's own "Mark unread" works), so each conversation's marker is read first, and one already read further in Slack is left as it is ("already read");
- a conversation whose marker Slack does not give is left as it is too ("left as it was");
- what arrived after the page last showed it stays unread: the page says how far it had got (`seq`), and nothing newer is marked;
- a thread has a marker of its own in Slack. It is moved the same way, up to the newest of its replies on the page, so the thread is read in Slack's Threads too. One you don't follow, or that is not among the 50 you follow with the latest replies, is left as it is.

New messages are counted the same in every browser (mute's server keeps what you have seen):
- messages that arrived since you last looked are new, marked with a bar on their left;
- a conversation with new messages is in bold in the list, with their count (yellow when some are for you);
- the activity bar's button, and Slack in the phone's bottom bar, count the new ones for you.

Opening a conversation is looking at it; the whole feed on screen is looking at all of them. The first time mute shows the plugin, what is already there is not new.

It adds:
- a button with a speech bubble to the activity bar, under the plugins before it. The side panel lists the conversations; the page shows the feed;
- `g m`;
- Slack in the phone's bottom bar, which lists the conversations; a conversation, or All conversations, opens its feed.

## Turning it on

Add a `[plugins.slack]` table to `~/.config/mute/config.toml`, then restart mute. Without the table, mute has no Slack view and never runs slackntfy.

```toml
[plugins.slack]
slackntfy = "~/.local/bin/slackntfy"   # slackntfy.py, or its link (the default)
config = ""                            # slackntfy's config.toml (default: its own, ~/.config/slackntfy/config.toml)
since_hours = 8                        # the history the feed starts with
keep = 3000                            # messages mute keeps; the oldest go first
uv = ""                                # the uv program (default: found on PATH, else ~/.local/bin/uv)
```

## How it works

`slack_feed.py` imports `slackntfy.py` by path and uses it as it is:
- slackntfy signs in with its cached credential, and mines a new one from the browser or the Slack app when that one stops working;
- it holds the RTM socket, and fetches the last `since_hours` on the first connection;
- the `[monitor]` section of its config decides what reaches the feed, and its `[filter]` decides what would be pushed.

Only the printing changes: each message becomes one JSON line, which mute reads. It runs with `uv run`, because slackntfy needs `requests` and `websocket-client`, which mute's own Python does not have.

What is read goes the same way, when a conversation is opened or Mark read pressed: `POST /api/plugins/slack/mark` (`{"cid", "seq"}` or `{"all": true, "seq"}`) picks each conversation's newest message up to `seq`, and the newest reply of each of its threads. The feed takes them to Slack through slackntfy's signed-in session: `client.counts` and `conversations.info` for the conversations' markers, then `conversations.mark`; `subscriptions.thread.getView` for the threads', then `subscriptions.thread.mark`. These two are what Slack's own web app uses, and not in its public API. mute's log has a line for each: what was marked, already read, or left alone.

Like `slackntfy --monitor`, it pushes nothing, takes no lock and keeps no state. It runs next to the slackntfy daemon and the `--unread` watcher without changing what they do. Your phone still gets its pushes from the daemon, and mute's bell gets them through ntfy as before.

The feed runs as long as mute does, and starts again if it stops: 10 s later the first time, up to 5 min after repeated failures. A message that comes while no page is open is there when one opens. mute keeps the messages in memory only. After a restart the feed starts over from the last `since_hours`, so nothing is lost that is still in that window. It stops when mute stops, even when mute is killed.

What the page shows when something is wrong:
- **Reconnecting**: slackntfy lost the socket and is connecting again by itself;
- **Not connected**, with slackntfy's reason: it could not sign in or connect (`slackntfy doctor` in a terminal says more), or the feed stopped and mute starts it again at the time shown.

mute's log (`state/mute.log`) has the feed's starts and stops; slackntfy's own lines are there with `--debug`.

## Tests

`tests/fake/slackntfy.py` stands in for slackntfy in the test server (`tests/test-server`): made-up conversations, nothing reaches Slack. Its read markers are set up so Mark read meets each case (never read, behind, read further than the feed, no marker; a thread behind, one read further, one not followed), and it logs each marker moved in `slack-marks.jsonl` in the test folder. `tests/slack_ui.py` drives the page on it, desktop and phone, drops messages in live, and checks what was marked.
