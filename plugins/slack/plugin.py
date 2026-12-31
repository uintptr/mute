"""Slack: the messages slackntfy's --monitor shows, as a page of mute.

Loaded when mute's config has a [plugins.slack] table (see README.md here). slack_feed.py,
beside this file, imports slackntfy.py and prints each message as a JSON line. Unlike the
VMs it runs as long as mute does: Slack's socket costs nothing while quiet, and a message
that came while no page was open has to be there when one opens. It starts with the last
`since_hours` of history; mute keeps the newest `keep` messages, and nothing on disk.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import shutil
import subprocess
import time
from collections import deque
from pathlib import Path
from typing import Any

from aiohttp import web

HERE = Path(__file__).resolve().parent
RETRY = (10, 30, 60, 120, 300)  # seconds before a feed that died is started again, then again…
THREAD_WAIT = 30  # seconds a page waits for a thread
MARK_WAIT = 90  # seconds a page waits for Slack to take its read markers (one call per conversation)
SETTINGS = {"slackntfy": "~/.local/bin/slackntfy", "config": "", "since_hours": 8, "keep": 3000, "uv": ""}


def setup(plugin: Any) -> None:
    unknown = sorted(set(plugin.config) - set(SETTINGS))
    if unknown:
        raise ValueError(f"[plugins.slack] has no setting {', '.join(unknown)}: see plugins/slack/README.md")
    config = {**SETTINGS, **plugin.config}
    script = Path(expand(config["slackntfy"]))
    if not script.is_file():
        raise ValueError(f"[plugins.slack] slackntfy: {config['slackntfy']} is not a file (slackntfy.py, or its link in ~/.local/bin)")
    feed = Feed(plugin, config)
    plugin.page = {"title": "Slack", "state": "starting", "seq": 0, "epoch": feed.epoch}
    plugin.route("GET", "", feed.get)
    plugin.route("GET", "/thread", feed.thread)
    plugin.route("POST", "/mark", feed.mark)
    plugin.task(feed.run)
    plugin.on_shutdown(feed.stop)


def expand(path: Any) -> str:
    return os.path.expanduser(str(path))


class Feed:
    def __init__(self, plugin: Any, config: dict[str, Any]) -> None:
        self.plugin, self.config, self.log = plugin, config, plugin.log
        self.proc: asyncio.subprocess.Process | None = None
        self.messages: deque[dict[str, Any]] = deque(maxlen=max(100, int(config["keep"])))
        self.keys: set[str] = set()  # cid:ts of what `messages` holds, so a restarted feed's history is not doubled
        self.seq = 0
        self.epoch = format(int(time.time() * 1000), "x")  # a page that saw another epoch starts over
        self.me: dict[str, Any] = {}
        self.state, self.detail, self.since = "starting", "", time.time()
        self.stderr: deque[str] = deque(maxlen=20)
        self.waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self.ids = itertools.count(1)
        self.stopping = False
        self.told = 0.0  # when the page was last sent a snapshot for a message
        self.tell_later: asyncio.TimerHandle | None = None

    def command(self) -> list[str]:
        uv = expand(self.config["uv"]) if self.config["uv"] else shutil.which("uv") or expand("~/.local/bin/uv")
        cmd = [uv, "run", "--quiet", "--script", str(HERE / "slack_feed.py"),
               "--slackntfy", expand(self.config["slackntfy"]), "--since", str(float(self.config["since_hours"]))]
        if self.config["config"]:
            cmd += ["--config", expand(self.config["config"])]
        return cmd

    def set_state(self, state: str, detail: str = "") -> None:
        if (state, detail) == (self.state, self.detail):
            return
        if state != self.state:
            self.log.info("slack: %s%s", state, f" ({detail})" if detail else "")
        self.state, self.detail, self.since = state, detail, time.time()
        self.tell(now=True)

    def tell(self, now: bool = False) -> None:
        """A new snapshot for the pages (it carries `seq`, which says there is more to fetch),
        at most one a second while messages pour in."""
        self.plugin.page = {"title": "Slack", "state": self.state, "seq": self.seq, "epoch": self.epoch}
        wait = 0 if now else 1 - (time.monotonic() - self.told)
        if wait <= 0:
            self.told = time.monotonic()
            self.plugin.changed()
        elif self.tell_later is None:
            def later() -> None:
                self.tell_later = None
                self.tell(now=True)
            self.tell_later = asyncio.get_running_loop().call_later(wait, later)

    async def run(self) -> None:
        """Keep the feed running as long as mute does."""
        failures = 0
        while not self.stopping:
            started = time.monotonic()
            code = await self.run_once()
            if self.stopping:
                return
            failures = 0 if time.monotonic() - started > 600 else failures + 1
            wait = RETRY[min(failures, len(RETRY)) - 1] if failures else RETRY[0]
            last = self.stderr[-1] if self.stderr else ""
            if self.state != "error" or not self.detail:
                self.set_state("error", f"slackntfy stopped (exit status {code})" + (f": {last}" if last else ""))
            self.log.warning("slack: the feed stopped (exit status %s); starting it again in %ds", code, wait)
            self.detail = f"{self.detail} · trying again at {time.strftime('%H:%M', time.localtime(time.time() + wait))}"
            self.tell(now=True)
            await asyncio.sleep(wait)

    async def run_once(self) -> int | None:
        self.stderr.clear()
        self.set_state("starting")
        try:
            proc = await asyncio.create_subprocess_exec(*self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                        stderr=subprocess.PIPE, limit=16 * 1024 * 1024)
        except OSError as e:
            self.set_state("error", f"Could not start slack_feed.py: {e}")
            return None
        self.proc = proc
        self.log.info("slack: feed started (pid %d)", proc.pid)

        async def errors() -> None:
            assert proc.stderr
            async for raw in proc.stderr:
                text = raw.decode(errors="replace").rstrip()
                if text:
                    self.stderr.append(text)
                    self.log.debug("slack: %s", text[:300])

        said = asyncio.create_task(errors())
        assert proc.stdout
        try:
            async for raw in proc.stdout:
                try:
                    item = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    self.take(item)
        except ValueError as e:  # a line past the limit
            self.log.warning("slack: %s", e)
            proc.kill()
        code = await proc.wait()
        try:
            await asyncio.wait_for(said, 5)
        except asyncio.TimeoutError:
            pass
        self.proc = None
        for fut in self.waiting.values():
            if not fut.done():
                fut.set_result({"error": "The Slack feed stopped"})
        self.waiting.clear()
        return code

    def take(self, item: dict[str, Any]) -> None:
        kind = item.get("type")
        if kind == "message":
            key = f"{item.get('cid')}:{item.get('ts')}"
            if key in self.keys:
                return
            if len(self.messages) == self.messages.maxlen:
                old = self.messages[0]
                self.keys.discard(f"{old['cid']}:{old['ts']}")
            self.seq += 1
            item["seq"] = self.seq
            del item["type"]
            self.messages.append(item)
            self.keys.add(key)
            self.tell()
        elif kind == "status":
            state = str(item.get("state") or "")
            # "connected" comes before the history is fetched, and again on each reconnect.
            if state == "connected" and self.state in ("loading", "starting"):
                state = "loading"
            elif state == "connected":
                state = "live"
            self.set_state(state, str(item.get("detail") or "") if state in ("error", "reconnecting") else "")
        elif kind == "hello":
            self.me = {k: item.get(k, "") for k in ("user", "user_id", "team", "domain")}
            self.log.info("slack: signed in as %s on %s", self.me["user"], self.me["team"])
        elif kind in ("thread", "marked"):
            fut = self.waiting.pop(item.get("id"), None) if isinstance(item.get("id"), int) else None
            if fut and not fut.done():
                fut.set_result(item)

    async def get(self, request: web.Request) -> web.Response:
        """The messages after `after` (a seq of this `epoch`); all of them otherwise."""
        try:
            after = int(request.query.get("after") or 0)
        except ValueError:
            after = 0
        fresh = request.query.get("epoch") != self.epoch or (self.messages and after < self.messages[0]["seq"] - 1)
        if fresh:
            after = 0
        return web.json_response({
            "epoch": self.epoch, "seq": self.seq, "reset": bool(fresh),
            "state": self.state, "detail": self.detail, "since": self.since, "me": self.me,
            "since_hours": float(self.config["since_hours"]),
            "messages": [m for m in self.messages if m["seq"] > after],
        })

    async def ask(self, cmd: dict[str, Any], wait: float, what: str) -> dict[str, Any]:
        """Sends the feed a command on its stdin and waits for its answer, which `take` hands over."""
        proc = self.proc
        if proc is None or proc.stdin is None or proc.returncode is not None:
            raise web.HTTPServiceUnavailable(text="The Slack feed is not running")
        n = next(self.ids)
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self.waiting[n] = fut
        try:
            proc.stdin.write((json.dumps({"id": n, **cmd}) + "\n").encode())
            await proc.stdin.drain()
            reply = await asyncio.wait_for(fut, wait)
        except (ConnectionError, asyncio.TimeoutError) as e:
            raise web.HTTPGatewayTimeout(text=f"Slack did not {what} ({type(e).__name__})")
        finally:
            self.waiting.pop(n, None)
        if reply.get("error"):
            raise web.HTTPBadGateway(text=f"Slack did not {what}: {reply['error']}")
        return reply

    async def thread(self, request: web.Request) -> web.Response:
        """A whole thread, read from Slack through the feed (conversations.replies)."""
        cid, ts = request.query.get("cid", ""), request.query.get("ts", "")
        if not (cid.isalnum() and ts.replace(".", "").isdigit()):
            raise web.HTTPBadRequest(text="Give cid and ts")
        reply = await self.ask({"op": "thread", "cid": cid, "ts": ts}, THREAD_WAIT, "give the thread")
        return web.json_response({"messages": reply.get("messages") or []})

    async def mark(self, request: web.Request) -> web.Response:
        """Marks one conversation ({"cid"}) or all of them ({"all": true}) read in Slack, up to the
        newest message the page has shown, and their threads up to the newest reply it has shown:
        `seq` is the newest it had, so what came after stays unread. The feed only ever moves a
        read marker forward."""
        try:
            body = await request.json()
            seq = int(body.get("seq") or 0)
        except (ValueError, TypeError, AttributeError):
            raise web.HTTPBadRequest(text="Give a JSON body with seq, and cid or all")
        cid = str(body.get("cid") or "")
        if not (body.get("all") is True or cid.isalnum()):
            raise web.HTTPBadRequest(text="Give cid, or all: true")
        newest: dict[str, dict[str, Any]] = {}
        replies: dict[str, dict[str, dict[str, Any]]] = {}  # cid -> a thread's parent -> its newest reply
        for m in self.messages:
            if m["seq"] > seq or (cid and m["cid"] != cid):
                continue
            if m["t"] > newest.get(m["cid"], {}).get("t", 0):
                newest[m["cid"]] = m
            if m.get("thread"):
                threads = replies.setdefault(m["cid"], {})
                if m["t"] > threads.get(m["thread"], {}).get("t", 0):
                    threads[m["thread"]] = m
        items = [{"cid": c, "ts": m["ts"], "threads": {parent: r["ts"] for parent, r in replies.get(c, {}).items()}}
                 for c, m in newest.items()]
        if not items:
            return web.json_response({"marked": 0, "threads": 0, "already": 0, "unknown": 0, "failed": []})
        reply = await self.ask({"op": "mark", "items": items}, MARK_WAIT, "take the read markers")
        out = {k: reply.get(k) for k in ("marked", "threads", "already", "unknown", "failed")}
        self.log.info("slack: mark read in Slack, %s: %s marked, %s already read, %s left alone, %s threads marked%s",
                      cid or "every conversation", out["marked"], out["already"], out["unknown"], out["threads"],
                      f", failed: {'; '.join(out['failed'])}" if out["failed"] else "")
        return web.json_response(out)

    async def stop(self) -> None:
        self.stopping = True
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return
        self.log.info("slack: stopping the feed")
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 10)
        except asyncio.TimeoutError:
            proc.kill()
