#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["requests", "websocket-client"]
# ///
"""slackntfy's --monitor feed as JSON lines, for mute's Slack plugin (plugin.py beside this).

slackntfy.py is imported by path and used as it is: its Bridge holds the RTM socket,
replays the last --since hours on the first connection, and decides which messages the
[monitor] section of its config.toml lets through and which ones would ping. Only the
printing is replaced: each message becomes one JSON line on stdout instead of a block of
text. Like `slackntfy --monitor`, it pushes nothing and keeps no state, so it runs next to
the slackntfy daemon.

stdout, one JSON object a line:
  {"type": "hello", "user", "user_id", "team", "domain"}
  {"type": "status", "state": "loading"|"live"|"connected"|"reconnecting"|"error", "detail"}
  {"type": "message", "cid", "ts", "t", "thread", "replies", "where", "kind", "who", "uid",
   "me", "bot", "text", "files", "ping", "url", "parent"}
  {"type": "thread", "id", "messages": [...]} or {"type": "thread", "id", "error"}
  {"type": "marked", "id", "marked", "threads", "already", "unknown", "failed": [...]} or {"type": "marked", "id", "error"}

stdin, one JSON object a line: {"id": n, "op": "thread", "cid": "C…", "ts": "…"} reads that
thread; {"id": n, "op": "mark", "items": [{"cid", "ts", "threads": {parent's ts: ts}}, …]} moves
Slack's read marker of each conversation up to that message, and of each of these threads up to
that reply (mark_read), the one thing this feed changes in Slack. `text` keeps Slack's links (<url|label>) and its &amp; &lt; &gt; entities, with
@people, #channels and :emoji: resolved, so the page can make the links clickable.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import sys
import threading
from pathlib import Path
from typing import Any

OUT = threading.Lock()
THREAD_PAGES = 5  # of the threads the user follows, ten each, to look for the ones being marked


def emit(obj: dict[str, Any]) -> None:
    line = json.dumps(obj, ensure_ascii=False)
    with OUT:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def load(path: Path) -> Any:
    """slackntfy.py, imported by path (through its ~/.local/bin link, if that is what is given)."""
    path = path.expanduser().resolve()
    spec = importlib.util.spec_from_file_location("slackntfy", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["slackntfy"] = module
    spec.loader.exec_module(module)
    return module


class Status(logging.Handler):
    """slackntfy's log lines that say where the connection stands, as status lines."""

    def emit(self, record: logging.LogRecord) -> None:
        text = record.getMessage()
        state = ""
        if text.startswith("fetching the last"):
            state = "loading"
        elif "live from here" in text:
            state = "live"
        elif text == "RTM connected":
            state = "connected"
        elif text.startswith(("RTM disconnected", "reconnecting in", "websocket error", "websocket loop died")):
            state = "reconnecting"
        elif record.levelno >= logging.ERROR:
            state = "error"
        if state:
            emit({"type": "status", "state": state, "detail": text[:500]})


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--slackntfy", type=Path, required=True, help="slackntfy.py (or the link to it)")
    p.add_argument("--config", type=Path, help="slackntfy's config.toml (default: its own)")
    p.add_argument("--since", type=float, default=8.0, help="hours of history to start with")
    args = p.parse_args()

    st = load(args.slackntfy)
    # slackntfy prints the feed with print(); the module's own name comes before the builtin.
    # Only render_plain's JSON gets through, under the same lock as everything else here.
    def out(*a: Any, **_: Any) -> None:
        if a and str(a[0]).startswith("{"):
            with OUT:
                sys.stdout.write(f"{a[0]}\n")
                sys.stdout.flush()
    st.print = out
    st.setup_logging(None, False)  # its log lines go to stderr, where mute logs them
    logging.getLogger().addHandler(Status())

    cfg = st.Config.load(args.config or st.DEFAULT_CONFIG)
    creds = argparse.Namespace(credentials=st.DEFAULT_CREDS, profile=None, no_cache=False)
    try:
        slack, ident, source = st.authenticate(creds)
    except Exception as e:  # noqa: BLE001 - said on stdout, then the feed stops
        emit({"type": "status", "state": "error", "detail": f"Slack sign-in failed: {e}"})
        return 1
    if not ident.user_id:
        emit({"type": "status", "state": "error", "detail": "Slack's auth.test gave no user id"})
        return 1
    st.LOG.info("monitoring as %s (%s) on %s [via %s]", ident.user, ident.user_id, ident.team, source)
    emit({"type": "hello", "user": ident.user, "user_id": ident.user_id, "team": ident.team, "domain": ident.domain})

    def reauth() -> Any:
        try:
            fresh, _ = st._acquire(creds, force=True)
            fresh.call("auth.test")
            return fresh
        except Exception as e:  # noqa: BLE001
            st.LOG.error("re-mine failed: %s", e)
            return None

    class Feed(st.Bridge):
        def render_plain(self, ev: dict[str, Any], chan: Any, ping: Any) -> str:
            return json.dumps(self.record(ev, chan, ping))

        def record(self, ev: dict[str, Any], chan: Any, ping: Any, parent: bool = True) -> dict[str, Any]:
            cid, ts = str(ev.get("channel") or chan.id), str(ev.get("ts") or "")
            thread = str(ev.get("thread_ts") or "")
            reply = bool(thread and thread != ts)
            if not reply:
                self.parents[f"{cid}:{ts}"] = self.gist(ev)  # names this message under its replies
            atts = [str(a.get("fallback") or "") for a in ev.get("attachments") or []
                    if not (a.get("from_url") or a.get("original_url"))]
            return {
                "type": "message", "cid": cid, "ts": ts, "t": st.ts_float(ts),
                "thread": thread if reply else "", "replies": int(ev.get("reply_count") or 0),
                "where": st.convo_label(self.slack, chan),
                "kind": "im" if chan.is_im else "mpim" if chan.is_mpim else "channel",
                "who": st.author(ev, self.slack), "uid": str(ev.get("user") or ev.get("bot_id") or ""),
                "me": ev.get("user") == self.my_id, "bot": ev.get("subtype") == "bot_message" or bool(ev.get("bot_id")),
                "text": "\n".join(t for t in (rich(st, self.slack, str(ev.get("text") or "")), *(rich(st, self.slack, a) for a in atts)) if t),
                "files": [st.file_name(f) for f in ev.get("files") or []],
                "ping": ping.reason if ping else "",
                "url": st.message_url(self.notifier.domain, cid, ts, thread),
                "parent": self.parent(cid, thread) if reply and parent else "",
            }

        def thread(self, cid: str, ts: str) -> list[dict[str, Any]]:
            chan = self.slack.channel(cid)
            found = []
            for ev in self.slack.replies(cid, ts):
                ev["channel"] = cid
                quiet = ev.get("user") == self.my_id or (ev.get("subtype") == "bot_message" and self.cfg.ignore_bots)
                ping = None if quiet else self.matcher.classify(st.body_text(ev), chan)
                found.append(self.record(ev, chan, ping, parent=False))
            return found

    matcher = st.Matcher(cfg, ident.user_id, slack.my_subteams())
    notifier = st.Notifier(cfg, ident.domain, dry_run=True)
    shutdown = st.Shutdown()
    shutdown.install()
    feed = Feed(cfg, slack, matcher, notifier, ident.user_id, shutdown, st.State(None), reauth,
                monitor=True, backlog_hours=max(0.0, args.since))
    if args.since <= 0:
        emit({"type": "status", "state": "live", "detail": "no history asked for"})

    def commands() -> None:
        for raw in sys.stdin:
            try:
                cmd = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(cmd, dict) or cmd.get("op") not in ("thread", "mark"):
                continue
            kind = "thread" if cmd["op"] == "thread" else "marked"
            try:
                if cmd["op"] == "thread":
                    emit({"type": kind, "id": cmd.get("id"), "messages": feed.thread(str(cmd["cid"]), str(cmd["ts"]))})
                else:
                    emit({"type": kind, "id": cmd.get("id"), **mark_read(st, feed.slack, list(cmd.get("items") or []))})
            except Exception as e:  # noqa: BLE001 - the page says why
                emit({"type": kind, "id": cmd.get("id"), "error": str(e)[:300] or type(e).__name__})
        # stdin ends when mute does, even when it was killed with no time to stop this.
        st.LOG.info("mute is gone; stopping")
        shutdown.request()

    threading.Thread(target=commands, name="commands", daemon=True).start()
    feed.run_forever()
    return 0


def mark_read(st: Any, slack: Any, items: list[dict[str, Any]]) -> dict[str, Any]:
    """Moves Slack's read marker of each conversation up to the message given, and never back:
    conversations.mark would just as well mark newer messages unread (it is how Slack's own
    "mark unread" works). So each marker is read first, the way slackntfy's ReadState reads it
    (client.counts for the sidebar's conversations, conversations.info for the rest), and a
    marker that cannot be read leaves its conversation alone. A thread has a marker of its own,
    which its conversation's does not move: mark_threads."""
    marks: dict[str, float] = {}
    try:
        counts = slack.call("client.counts")
        for bucket in ("channels", "mpims", "ims"):
            for item in counts.get(bucket) or []:
                if item.get("id") and item.get("last_read"):  # "0000000000.000000" is never read, and known
                    marks[str(item["id"])] = st.ts_float(str(item["last_read"]))
    except Exception as e:  # noqa: BLE001 - each conversation is asked on its own instead
        st.LOG.debug("client.counts failed (%s); asking conversations.info", e)
    done, already, unknown, failed = [], 0, 0, []
    for item in items:
        cid, ts = str(item.get("cid") or ""), str(item.get("ts") or "")
        if not cid or not st.ts_float(ts):
            continue
        mark = marks.get(cid)
        if mark is None:
            try:
                last = (slack.call("conversations.info", channel=cid).get("channel") or {}).get("last_read")
            except Exception as e:  # noqa: BLE001
                failed.append(f"{cid}: {e}"[:200])
                continue
            mark = st.ts_float(str(last)) if last else None
        if mark is None:
            unknown += 1
        elif mark >= st.ts_float(ts):
            already += 1
        else:
            try:
                slack.call("conversations.mark", channel=cid, ts=ts)
                done.append(cid)
            except Exception as e:  # noqa: BLE001
                failed.append(f"{cid}: {e}"[:200])
    if done:
        st.LOG.info("marked read in Slack: %s", ", ".join(done))
    threads = mark_threads(st, slack, items, failed)
    return {"marked": len(done), "threads": threads, "already": already, "unknown": unknown, "failed": failed}


def thread_marks(st: Any, slack: Any, want: dict[tuple[str, str], str]) -> dict[tuple[str, str], float]:
    """How far each wanted thread (cid, its parent's ts) was read in Slack, of those the user
    follows. Slack lists them by their latest reply, newest first, ten at a time whatever `limit`
    says; `current_ts` asks for the ones before. It stops at threads quiet since before all of `want`."""
    marks: dict[tuple[str, str], float] = {}
    oldest = min(st.ts_float(ts) for ts in want.values())
    before: dict[str, str] = {}
    for _ in range(THREAD_PAGES):
        view = slack.call("subscriptions.thread.getView", limit="50", **before)
        last = ""
        for entry in view.get("threads") or []:
            root = entry.get("root_msg") or {}
            key = (str(root.get("channel") or ""), str(root.get("thread_ts") or root.get("ts") or ""))
            if key in want and root.get("last_read"):
                marks[key] = st.ts_float(str(root["last_read"]))
            latest = str(root.get("latest_reply") or "")
            if st.ts_float(latest) and (not last or st.ts_float(latest) < st.ts_float(last)):
                last = latest
        if not view.get("has_more") or not last or last == before.get("current_ts") or st.ts_float(last) < oldest or len(marks) == len(want):
            break
        before = {"current_ts": last}
    return marks


def mark_threads(st: Any, slack: Any, items: list[dict[str, Any]], failed: list[str]) -> int:
    """Moves the read marker of each thread in `items` up to the reply given, never back; how many
    moved. A thread the user does not follow is never unread in Slack's Threads: left alone."""
    want = {(str(item.get("cid") or ""), str(parent)): str(ts)
            for item in items for parent, ts in (item.get("threads") or {}).items() if st.ts_float(str(ts))}
    if not want:
        return 0
    try:
        marks = thread_marks(st, slack, want)
    except Exception as e:  # noqa: BLE001 - the conversations are marked all the same
        failed.append(f"threads: {e}"[:200])
        return 0
    done = []
    for (cid, parent), mark in marks.items():
        ts = want[cid, parent]
        if mark >= st.ts_float(ts):
            continue
        try:
            slack.call("subscriptions.thread.mark", channel=cid, thread_ts=parent, ts=ts, read="1")
            done.append(f"{cid}:{parent}")
        except Exception as e:  # noqa: BLE001
            failed.append(f"{cid}, a thread: {e}"[:200])
    if done:
        st.LOG.info("threads marked read in Slack: %s", ", ".join(done))
    return len(done)


def rich(st: Any, slack: Any, text: str) -> str:
    """Slack's text with @people, #channels, groups and :emoji: resolved, links and entities kept."""
    def esc(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = st.RE_USERREF.sub(lambda m: "@" + esc(m.group(2) or slack.user_name(m.group(1))), text)
    text = st.RE_CHANREF.sub(lambda m: "#" + esc(m.group(2) or slack.channel(m.group(1)).label), text)
    text = st.RE_SUBTEAMREF.sub(lambda m: esc(m.group(1) or "@group"), text)
    text = st.RE_SPECIAL.sub(lambda m: "@" + m.group(1), text)
    return st.emojify(text).strip()


if __name__ == "__main__":
    sys.exit(main())
