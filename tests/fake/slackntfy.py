"""A stand-in for slackntfy.py, for mute's tests: made-up conversations, nothing reaches Slack.

It offers what plugins/slack/slack_feed.py uses of the real module, with the same names.
The history is a fixed set of messages in the last few hours. A live message is any
*.json file dropped in the folder that `[fake] inbox` names in the config.toml the feed is
given: {"cid", "text", "user"?, "thread_ts"?, "files"?: [names]}. It is delivered, then
deleted.

Read markers, for Mark read: #sensor-dev was never read, the DM with Alice was read up to
before its messages, #ops was read far into the future (so it must never be marked, or it
would go back), and the group DM has no marker at all (so it must be left alone). Each
conversations.mark is a JSON line in the file `[fake] marks` names.

Threads have markers of their own: #sensor-dev's "Does anyone know why" was read up to before its
replies, and ten threads of a channel the feed does not show, busy at every moment, keep it on the
second page of the threads Slack lists; yesterday's thread was read far into the future. No other thread is
followed. Each subscriptions.thread.mark is a line there too, with its "thread".
"""
from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

JSON = dict[str, Any]
LOG = logging.getLogger("slackntfy")
DEFAULT_CONFIG = Path("/nonexistent/slackntfy/config.toml")
DEFAULT_CREDS = Path("/nonexistent/slackntfy/credentials.json")

RE_USERREF = re.compile(r"<@([UWB][A-Z0-9]+)(?:\|([^>]*))?>")
RE_CHANREF = re.compile(r"<#(C[A-Z0-9]+)(?:\|([^>]*))?>")
RE_SPECIAL = re.compile(r"<!(here|channel|everyone)(?:\|[^>]*)?>")
RE_SUBTEAMREF = re.compile(r"<!subteam\^[A-Z0-9_-]+(?:\|([^>]*))?>")
EMOJI = {"tada": "\U0001f389", "+1": "\U0001f44d", "eyes": "\U0001f440", "white_check_mark": "✅"}

ME = "UME0000001"
USERS = {ME: "Sam Tester", "UALICE0001": "Alice Doe", "UBOB000001": "Bob Roe", "UCAROL0001": "Carol Poe"}
CHANNELS = {
    "C0SENSOR01": ("sensor-dev", False, False, ""),
    "C0OPS00001": ("ops", False, False, ""),
    "D0ALICE001": ("", True, False, "UALICE0001"),
    "G0GROUP001": ("mpdm-alice--bob--sam-1", False, True, ""),
}


def ts_float(ts: str) -> float:
    try:
        return float(ts)
    except ValueError:
        return 0.0


def setup_logging(_path: Any, _verbose: bool) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


@dataclass
class Config:
    ignore_bots: bool = False
    fake: JSON = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Config":
        try:
            with open(path, "rb") as f:
                raw = tomllib.load(f)
        except OSError:
            raw = {}
        global MARKS_LOG
        fake = raw.get("fake") or {}
        MARKS_LOG = str(fake.get("marks") or "")
        return cls(fake=fake)


@dataclass
class Identity:
    user: str
    team: str
    user_id: str
    domain: str


@dataclass
class Channel:
    id: str
    name: str
    is_im: bool
    is_mpim: bool
    user: str = ""

    @property
    def label(self) -> str:
        return self.name or self.id


class Slack:
    def __init__(self) -> None:
        self.cookie = ""

    def call(self, method: str, **params: str) -> JSON:
        if method == "client.counts":  # the sidebar's conversations; the group DM is not among them
            return {"ok": True, "channels": [{"id": c, "last_read": READ[c]} for c in READ if c[0] == "C"],
                    "ims": [{"id": c, "last_read": READ[c]} for c in READ if c[0] == "D"], "mpims": []}
        if method == "conversations.info":
            cid = params.get("channel", "")
            return {"ok": True, "channel": {"id": cid, **({"last_read": READ[cid]} if cid in READ else {})}}
        if method == "conversations.mark":
            READ[params["channel"]] = params["ts"]
            if MARKS_LOG:
                with open(MARKS_LOG, "a") as f:
                    f.write(json.dumps({"cid": params["channel"], "ts": params["ts"]}) + "\n")
            return {"ok": True}
        if method == "subscriptions.thread.getView":  # ten at a time, whatever the limit, as Slack does
            roots = [{"channel": c, "thread_ts": t, "ts": t, "last_read": read, "subscribed": True,
                      "latest_reply": max(m["ts"] for m in HISTORY if m.get("thread_ts") == t)}
                     for (c, t), read in THREADS.items()]
            roots += [{"channel": "C0BUSY0001", "thread_ts": f"{n}.000000", "ts": f"{n}.000000", "last_read": f"{n}.000000",
                       "subscribed": True, "latest_reply": f"{time.time() + n:.6f}"} for n in range(1, 11)]
            before = ts_float(params.get("current_ts", "")) or float("inf")
            roots = sorted((r for r in roots if ts_float(r["latest_reply"]) < before), key=lambda r: -ts_float(r["latest_reply"]))
            return {"ok": True, "has_more": len(roots) > 10, "threads": [{"root_msg": r} for r in roots[:10]]}
        if method == "subscriptions.thread.mark":
            key = (params["channel"], params["thread_ts"])
            THREADS[key] = params["ts"]
            if MARKS_LOG:
                with open(MARKS_LOG, "a") as f:
                    f.write(json.dumps({"cid": key[0], "thread": key[1], "ts": params["ts"]}) + "\n")
            return {"ok": True}
        return {"ok": True, "user": "sam", "team": "Fake Team", "user_id": ME, "url": "https://fake.slack.com/"}

    def user_name(self, uid: str | None) -> str:
        return USERS.get(uid or "", uid or "unknown")

    def channel(self, cid: str) -> Channel:
        name, im, mpim, user = CHANNELS.get(cid, ("", cid.startswith("D"), False, ""))
        return Channel(cid, name, im, mpim, user)

    def my_subteams(self) -> set[str]:
        return set()

    def replies(self, cid: str, ts: str) -> list[JSON]:
        found = [m for m in HISTORY if m["channel"] == cid and (m["ts"] == ts or m.get("thread_ts") == ts)]
        if not any(m["ts"] == ts for m in found):  # the old parent's thread, on purpose: how a failure shows
            raise RuntimeError("thread_not_found")
        return sorted((dict(m) for m in found), key=lambda m: ts_float(m["ts"]))


def authenticate(_args: Any) -> tuple[Slack, Identity, str]:
    return Slack(), Identity("sam", "Fake Team", ME, "fake"), "fake"


def _acquire(_args: Any, force: bool = False) -> tuple[Slack, str]:
    return Slack(), "fake"


def convo_label(slack: Slack, chan: Channel) -> str:
    if chan.is_im:
        return f"@{slack.user_name(chan.user)}"
    if chan.is_mpim:
        return chan.name
    return f"#{chan.label}"


def author(ev: JSON, slack: Slack) -> str:
    if ev.get("user"):
        return slack.user_name(str(ev["user"]))
    return str(ev.get("username") or (ev.get("bot_profile") or {}).get("name") or "bot")


def file_name(item: JSON) -> str:
    return str(item.get("name") or item.get("title") or "untitled")


def body_text(ev: JSON) -> str:
    return str(ev.get("text") or ("(file)" if ev.get("files") else ""))


def emojify(text: str) -> str:
    return re.sub(r":([a-z0-9_+'-]+):", lambda m: EMOJI.get(m.group(1), m.group(0)), text)


def message_url(domain: str, cid: str, ts: str, thread_ts: str = "") -> str:
    url = f"https://{domain}.slack.com/archives/{cid}/p{ts.replace('.', '')}"
    return url + (f"?thread_ts={thread_ts}&cid={cid}" if thread_ts and thread_ts != ts else "")


@dataclass
class Ping:
    reason: str


class Matcher:
    def __init__(self, _cfg: Config, my_id: str, _subteams: set[str]) -> None:
        self.me = my_id

    def classify(self, text: str, chan: Channel) -> Ping | None:
        if chan.is_im or chan.is_mpim:
            return Ping("dm")
        if f"<@{self.me}>" in text:
            return Ping("mention")
        return Ping("broadcast") if "<!here>" in text or "<!channel>" in text else None


class Notifier:
    def __init__(self, _cfg: Config, domain: str, dry_run: bool = False) -> None:
        self.domain = domain


class State:
    def __init__(self, _path: Any) -> None:
        pass


class Shutdown:
    def __init__(self) -> None:
        self.event = threading.Event()

    def install(self) -> None:
        import signal
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: self.request())

    def request(self) -> None:
        self.event.set()

    @property
    def stopping(self) -> bool:
        return self.event.is_set()


def _history() -> list[JSON]:
    now = time.time()

    def at(minutes_ago: float) -> str:
        return f"{now - minutes_ago * 60:.6f}"

    parent = at(170)
    old_parent = f"{now - 30 * 3600:.6f}"  # older than the window: named through parent()
    THREADS.update({("C0SENSOR01", parent): at(165), ("C0SENSOR01", old_parent): "9999999999.000000"})
    msgs = [
        {"channel": "C0SENSOR01", "user": "UBOB000001", "ts": at(200), "text": "Morning! The nightly *arm64* build is green again :tada:"},
        {"channel": "C0SENSOR01", "username": "ci", "subtype": "bot_message", "bot_id": "B0CI000001", "ts": at(190),
         "text": "*<https://ci.example.com/run/7|nightly arm64>* passed on `<http://build-3.example.com|build-3.example.com>`"},
        {"channel": "C0SENSOR01", "user": "UALICE0001", "ts": parent, "reply_count": 2,
         "text": "Does anyone know why `collector.rs` reads /proc twice? See <https://github.com/example/sensor/pull/42|PR #42>"},
        {"channel": "C0SENSOR01", "user": "UBOB000001", "ts": at(160), "thread_ts": parent, "text": "It caches the first read; the second is for _pids_ only."},
        {"channel": "C0SENSOR01", "user": ME, "ts": at(150), "thread_ts": parent, "text": "I'll look at it after lunch."},
        {"channel": "C0OPS00001", "username": "deploy-bot", "subtype": "bot_message", "bot_id": "B0DEPLOY01", "ts": at(120),
         "text": "Deployed legion v3.70.2 to exp-1 :white_check_mark:"},
        {"channel": "C0OPS00001", "user": "UCAROL0001", "ts": at(90),
         "text": "<@UME0000001> can you check the sensor on exp-1? It logs this:\n```\nERROR: queue full (4096 &lt; 8192)\n```"},
        {"channel": "D0ALICE001", "user": "UALICE0001", "ts": at(60), "text": "Hey, do you have a minute for the ~old~ new installer?",
         "files": [{"id": "F0FAKE0001", "name": "installer-log.png"}]},
        {"channel": "D0ALICE001", "user": ME, "ts": at(55), "text": "Sure, in 10 :+1:"},
        {"channel": "G0GROUP001", "user": "UBOB000001", "ts": at(30), "text": "Lunch at noon? &amp; who drives"},
        {"channel": "C0SENSOR01", "user": "UCAROL0001", "ts": at(10), "thread_ts": old_parent, "text": "Following up on yesterday's question: fixed in main."},
    ]
    return msgs


HISTORY: list[JSON] = []
MARKS_LOG = ""
# Slack's read markers (last_read): see the top of this file.
READ: dict[str, str] = {"C0SENSOR01": "0000000000.000000", "D0ALICE001": f"{time.time() - 70 * 60:.6f}",
                        "C0OPS00001": "9999999999.000000"}
THREADS: dict[tuple[str, str], str] = {}  # the followed ones, by channel and parent: how far read
OLD_PARENT_TEXT = "Why does the Windows sensor restart twice on upgrade?"


class Bridge:
    def __init__(self, cfg: Config, slack: Slack, matcher: Matcher, notifier: Notifier, my_id: str,
                 shutdown: Shutdown, state: State, reauth: Any = None, monitor: bool = False,
                 tap: Any = None, backlog_hours: float = 0.0) -> None:
        self.cfg, self.slack, self.matcher, self.notifier = cfg, slack, matcher, notifier
        self.my_id, self.shutdown, self.backlog = my_id, shutdown, backlog_hours
        self.parents: dict[str, str] = {}
        self.seen: set[str] = set()
        self.lock = threading.Lock()

    def gist(self, ev: JSON) -> str:
        first = (str(ev.get("text") or "(no text)").splitlines() or ["(no text)"])[0]
        return f"{author(ev, self.slack)}: {emojify(first)}"

    def parent(self, cid: str, thread_ts: str) -> str:
        key = f"{cid}:{thread_ts}"
        if key not in self.parents:
            self.parents[key] = f"Alice Doe: {OLD_PARENT_TEXT}"
        return self.parents[key]

    def render_plain(self, ev: JSON, chan: Channel, ping: Ping | None) -> str:
        return json.dumps(ev)

    def show(self, ev: JSON, live: bool = True) -> Ping | None:
        key = f"{ev['channel']}:{ev['ts']}"
        if key in self.seen:
            return None
        self.seen.add(key)
        chan = self.slack.channel(ev["channel"])
        ping = None if ev.get("user") == self.my_id else self.matcher.classify(body_text(ev), chan)
        with self.lock:
            print(self.render_plain(ev, chan, ping), flush=True)
        return ping

    def run_forever(self) -> None:
        LOG.info("RTM connected")
        HISTORY[:] = _history()
        if self.backlog > 0:
            LOG.info("fetching the last %gh of messages", self.backlog)
            for ev in HISTORY:
                self.show(dict(ev), live=False)
            LOG.info("%d message(s) shown - live from here", len(HISTORY))
        inbox = Path(str(self.cfg.fake.get("inbox") or "")) if self.cfg.fake.get("inbox") else None
        while not self.shutdown.stopping:
            if inbox and inbox.is_dir():
                for drop in sorted(inbox.glob("*.json")):
                    try:
                        ev = json.loads(drop.read_text())
                        drop.unlink()
                    except (OSError, ValueError):
                        continue
                    ev = {"channel": ev.pop("cid", "C0SENSOR01"), "user": ev.pop("user", "UBOB000001"),
                          "ts": f"{time.time():.6f}", **ev}
                    ev["files"] = [{"id": f"F{i}", "name": n} for i, n in enumerate(ev.get("files") or [])]
                    HISTORY.append(ev)
                    self.show(dict(ev))
            self.shutdown.event.wait(0.3)
        LOG.info("shut down cleanly")


if __name__ == "__main__":
    sys.exit("a stand-in for slackntfy.py; it is imported by plugins/slack/slack_feed.py")
