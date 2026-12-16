"""VMs: the test VMs that lc_sensor's vmtop.py watches, in Google Cloud and on the UTM Macs.

Loaded when mute's config has a [plugins.vms] table (see README.md here). vmtop_feed.py,
beside this file, runs vmtop's pollers and prints one JSON line per poll. It runs only
while a page is looking (the page asks GET /api/plugins/vms every few seconds while it
shows the VMs) and stops `idle_minutes` after: each poll asks every UTM Mac for `top`
and Google for metrics, which nobody needs for a view nobody has open.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from aiohttp import web

HERE = Path(__file__).resolve().parent
RETRY = 30  # seconds before a feed that died is started again
# [plugins.vms] keys, and the defaults of the ones vmtop has none for.
SETTINGS = {"vmtop": "", "project": "", "interval": 0, "all": False, "gcp": True, "utm": True, "ssh": True,
            "ssh_keys": "", "utm_configs": [], "account": "", "credentials": "", "quota_project": "",
            "gcloud": "", "idle_minutes": 5}


def setup(plugin: Any) -> None:
    unknown = sorted(set(plugin.config) - set(SETTINGS))
    if unknown:
        raise ValueError(f"[plugins.vms] has no setting {', '.join(unknown)}: see plugins/vms/README.md")
    if not str(plugin.config.get("vmtop") or "").strip():
        raise ValueError("[plugins.vms] needs vmtop: the path of lc_sensor's test/infrastructure/vms/vmtop.py")
    feed = Feed(plugin, {**SETTINGS, **plugin.config})
    plugin.page = {"title": "VMs"}
    plugin.route("GET", "", feed.get)
    plugin.task(feed.idle_loop)
    plugin.on_shutdown(lambda: feed.stop("mute is stopping"))


def expand(path: Any) -> str:
    return os.path.expanduser(str(path))


class Feed:
    def __init__(self, plugin: Any, config: dict[str, Any]) -> None:
        self.plugin, self.config, self.log = plugin, config, plugin.log
        self.proc: asyncio.subprocess.Process | None = None
        self.data: dict[str, Any] | None = None  # the last poll, kept after the feed stops
        self.error = ""  # why the feed stopped, until it polls again
        self.asked = 0.0  # monotonic time a page last asked
        self.retry_at = 0.0
        self.stopping = False
        self.stderr: list[str] = []
        self.idle = max(1.0, float(config["idle_minutes"])) * 60

    def command(self) -> list[str]:
        c = self.config
        cmd = [sys.executable, str(HERE / "vmtop_feed.py"), "--vmtop", expand(c["vmtop"])]
        if c["project"]:
            cmd += ["--project", str(c["project"])]
        if c["interval"]:
            cmd += ["--interval", str(float(c["interval"]))]
        if c["all"]:
            cmd.append("--all")
        for key in ("gcp", "utm", "ssh"):
            if not c[key]:
                cmd.append(f"--no-{key}")
        if c["ssh_keys"]:
            cmd += ["--ssh-keys", expand(c["ssh_keys"])]
        configs = [c["utm_configs"]] if isinstance(c["utm_configs"], str) else c["utm_configs"]
        for path in configs:
            cmd += ["--utm-config", expand(path)]
        if c["gcloud"]:
            cmd += ["--gcloud", expand(c["gcloud"])]
        return cmd

    def environment(self) -> dict[str, str]:
        """mute's own, with what the config says of gcloud's account and credentials."""
        env = dict(os.environ)
        for key, var in (("account", "CLOUDSDK_CORE_ACCOUNT"), ("credentials", "CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE"),
                         ("quota_project", "GCPVMS_QUOTA_PROJECT")):
            if self.config[key]:
                env[var] = expand(self.config[key]) if key == "credentials" else str(self.config[key])
        return env

    async def get(self, request: web.Request) -> web.Response:
        """The last poll. Asking is what keeps the feed running."""
        self.asked = time.monotonic()
        if self.proc is None and time.monotonic() >= self.retry_at:
            await self.start()
        state = "running" if self.proc and self.data else "starting" if self.proc else "stopped"
        retry = round(max(0.0, self.retry_at - time.monotonic())) if self.proc is None and self.error else 0
        return web.json_response({"state": state, "error": self.error, "data": self.data, "retry": retry})

    async def start(self) -> None:
        self.stderr = []
        try:
            # A poll is one line, ~2.5 KB a VM: past asyncio's 64 KB default with many VMs.
            proc = await asyncio.create_subprocess_exec(*self.command(), stdin=subprocess.DEVNULL,
                                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                        env=self.environment(), limit=16 * 1024 * 1024)
        except OSError as e:
            self.error = f"Could not start vmtop_feed.py: {e}"
            self.retry_at = time.monotonic() + RETRY
            self.log.warning("vms: %s", self.error)
            return
        self.proc = proc
        self.log.info("vms: feed started (pid %d), for %s", proc.pid, self.config["vmtop"])
        asyncio.create_task(self.follow(proc))

    async def follow(self, proc: asyncio.subprocess.Process) -> None:
        async def errors() -> None:
            assert proc.stderr
            async for raw in proc.stderr:
                text = raw.decode(errors="replace").rstrip()
                if text:
                    self.stderr = [*self.stderr[-19:], text]
                    self.log.info("vms: %s", text[:300])

        said = asyncio.create_task(errors())
        assert proc.stdout
        try:
            async for raw in proc.stdout:
                try:
                    data = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    self.data, self.error = data, ""
        except ValueError as e:  # a line past the limit
            self.log.warning("vms: %s", e)
            proc.kill()
        code = await proc.wait()
        try:
            await asyncio.wait_for(said, 5)
        except asyncio.TimeoutError:
            pass
        self.proc = None
        if self.stopping:
            self.stopping = False
            self.log.info("vms: feed stopped")
            return
        last = self.stderr[-1] if self.stderr else ""
        self.error = f"vmtop stopped (exit status {code})" + (f": {last}" if last else "")
        self.retry_at = time.monotonic() + RETRY
        self.log.warning("vms: %s; trying again in %ds if a page still looks", self.error, RETRY)

    async def stop(self, why: str) -> None:
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return
        self.stopping = True
        self.log.info("vms: stopping the feed: %s", why)
        proc.terminate()  # it deletes the UTM subscriptions it holds on its way out
        try:
            await asyncio.wait_for(proc.wait(), 10)
        except asyncio.TimeoutError:
            proc.kill()

    async def idle_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            if self.proc is not None and time.monotonic() - self.asked > self.idle:
                await self.stop(f"no page has looked at the VMs for {self.idle / 60:g} min")
