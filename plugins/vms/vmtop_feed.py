#!/usr/bin/env python3
"""vmtop_feed: vmtop.py's VMs as data, one JSON line per poll, for mute's VMs view.

vmtop.py (lc_sensor, test/infrastructure/vms) watches the test VMs, in Google Cloud and
on the UTM Macs, and draws them as a terminal table. This runs its pollers the way its
watch() does and prints what it would draw, as JSON, instead of drawing it. mute's
server starts it while a page shows the VMs and stops it a while after.

It is the VMs plugin's (plugins/vms/plugin.py), which builds its options from the
[plugins.vms] table of mute's config. vmtop.py is imported from where it is and left as it is. What is used of it is its
pollers (Api, CatalogLoader, Poller, SensorProber, UtmWatcher), estimate(),
guest_notes(), mac_note(), every_vm(), read_guest_attributes(), parse_vm() (wrapped, to keep
the owner label), utm_common.vm_owner() and a few constants: a change there that this does
not follow is an error on stderr, which the page shows.

Each VM's owner, which vmtop does not show: a GCE VM's `owner` label (lc_sensor's
Terraform sets it), a UTM VM's from its name (mac26-arm64-<channel>-<owner>), and for a GCE
VM without the label, the account that created it, from the project's audit log (Creators).

    vmtop_feed.py --vmtop ~/lc_sensor/test/infrastructure/vms/vmtop.py [-p PROJECT] [-n 10] [-a] [--once]

The gcloud account, a credentials file and the price catalog's quota project are vmtop's
and gcloud's own environment variables (CLOUDSDK_CORE_ACCOUNT,
CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE, GCPVMS_QUOTA_PROJECT), which the plugin sets.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

# Where gcloud tends to be when PATH (a service's, say) lacks it.
GCLOUD_PLACES = ("/opt/homebrew/bin", "/usr/local/bin", "~/google-cloud-sdk/bin", "/usr/lib/google-cloud-sdk/bin",
                 "/snap/bin")


def load_vmtop(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("vmtop", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is not a Python file")
    module = importlib.util.module_from_spec(spec)
    sys.modules["vmtop"] = module  # its dataclasses look themselves up there
    # As when it runs as a script: its folder first, for sensor_probe.py beside it.
    sys.path.insert(0, str(path.resolve().parent))
    spec.loader.exec_module(module)
    return module


# The four hex digits `sensor_vms.py prefix` ends a session's owner with (maxime-b183): the
# person is what comes before them.
SESSION_TAG = re.compile(r"^(.+)-[0-9a-f]{4}$")
# The Admin Activity audit log, which Google keeps 400 days.
AUDIT_LOG = "cloudaudit.googleapis.com%2Factivity"
AUDIT_DAYS = 400
AUDIT_RETRY = 600  # seconds before asking again after a failure
AUDIT_TIMEOUT = 120  # a search that finds nothing reads all 400 days: about 20 s
INSTANCE_ID = re.compile(r"^[0-9]+$")


def keep_owner_label(vt: Any) -> None:
    """vmtop reads each GCE VM's labels but keeps only purpose=sensor-test: keep `owner` too,
    as vm.owner_label. Poller.poll calls parse_vm by its module's name, so this wraps it there."""
    parse_vm = vt.parse_vm

    def parse(item: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        vm = parse_vm(item, *args, **kwargs)
        vm.owner_label = str((item.get("labels") or {}).get("owner") or "")
        return vm
    vt.parse_vm = parse


class Creators:
    """Who created the GCE VMs that have no owner label: the account of their
    compute.instances.insert entry in the project's Admin Activity audit log. Asked through
    gcloud (its account and credentials, as vmtop's), once per VM, on a thread of its own,
    since a search that finds nothing takes about 20 s. A failure is asked again 10 minutes
    later."""

    def __init__(self, gcloud: str, project: str) -> None:
        self.gcloud, self.project = gcloud, project
        self.found: dict[str, str] = {}  # instance id → account, "" when the log has none
        self.failed: dict[str, tuple[float, str]] = {}  # instance id → (when, why)
        self.wanted: list[str] = []
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.closed = threading.Event()
        self.proc: subprocess.Popen[str] | None = None
        self.thread = threading.Thread(target=self.run, name="creators", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def aim(self, vms: list[Any]) -> None:
        """The VMs of this poll: those without an owner label are looked up."""
        with self.lock:
            self.wanted = [vm.instance_id for vm in vms
                           if not getattr(vm, "owner_label", "") and INSTANCE_ID.match(vm.instance_id or "")]
        self.wake.set()

    def due(self) -> list[str]:
        now = time.time()
        with self.lock:
            return [i for i in self.wanted
                    if i not in self.found and now - self.failed.get(i, (0.0, ""))[0] >= AUDIT_RETRY]

    def run(self) -> None:
        while not self.closed.is_set():
            self.wake.clear()
            for instance_id in self.due():
                if self.closed.is_set():
                    return
                self.ask(instance_id)
            self.wake.wait(60)

    def ask(self, instance_id: str) -> None:
        query = (f'logName="projects/{self.project}/logs/{AUDIT_LOG}" AND resource.type="gce_instance"'
                 f' AND resource.labels.instance_id="{instance_id}"'
                 f' AND protoPayload.methodName:"compute.instances.insert"')
        argv = [self.gcloud, "logging", "read", query, f"--project={self.project}", f"--freshness={AUDIT_DAYS}d",
                "--order=desc", "--limit=1", "--format=value(protoPayload.authenticationInfo.principalEmail)"]
        why = ""
        try:
            with self.lock:
                if self.closed.is_set():
                    return
                self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, text=True)
            out, err = self.proc.communicate(timeout=AUDIT_TIMEOUT)
            if self.proc.returncode:
                lines = [line.strip() for line in err.splitlines() if line.strip()]
                why = lines[-1] if lines else f"gcloud logging read failed ({self.proc.returncode})"
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.communicate()
            why = f"no answer within {AUDIT_TIMEOUT}s"
        except OSError as e:
            why = str(e)
        finally:
            with self.lock:
                self.proc = None
        if self.closed.is_set():
            return
        with self.lock:
            if why:
                self.failed[instance_id] = (time.time(), why)
            else:
                self.found[instance_id] = next((line.strip() for line in out.splitlines() if line.strip()), "")
                self.failed.pop(instance_id, None)

    def ask_all(self) -> None:
        """--once: every VM now, on this thread."""
        for instance_id in self.due():
            self.ask(instance_id)

    def get(self, instance_id: str) -> tuple[str, str]:
        """(the account that created it, or "", what to say when there is none)."""
        with self.lock:
            if instance_id in self.found:
                account = self.found[instance_id]
                return account, "" if account else f"not in the audit log, which keeps {AUDIT_DAYS} days"
            if instance_id in self.failed:
                return "", f"the audit log could not be read: {self.failed[instance_id][1]}"
        return "", "looking it up in the audit log"

    def close(self) -> None:
        with self.lock:
            self.closed.set()
            if self.proc is not None:
                self.proc.kill()
        self.wake.set()


def person(owner: str) -> str:
    """maxime-b183 → maxime."""
    m = SESSION_TAG.match(owner)
    return m[1] if m else owner


def owner_of(vt: Any, vm: Any, creators: Creators | None) -> tuple[dict[str, str] | None, str]:
    """({user, full, from: label|name|audit}, or None, and a note when there is none)."""
    label = getattr(vm, "owner_label", "")
    if label:
        return {"user": person(label), "full": label, "from": "label"}, ""
    if vm.utm:
        named = vt.utm_common.vm_owner(vm.name)
        return ({"user": person(named), "full": named, "from": "name"}, "") if named else (None, "")
    if creators is None:
        return None, ""
    account, note = creators.get(vm.instance_id)
    if account:
        return {"user": account.partition("@")[0], "full": account, "from": "audit"}, ""
    return None, note


def series(points: list[tuple[float, float]]) -> list[list[float]]:
    """[[epoch, value], ...], oldest first (Cloud Monitoring gives them newest first)."""
    return [[round(t), round(v, 4)] for t, v in sorted(points)]


def vm_data(vt: Any, vm: Any, catalog: Any, creators: Creators | None, now: float) -> dict[str, Any]:
    hourly, complete = None, True
    if catalog is not None and not vm.utm:
        cost = vt.estimate(vm, catalog)
        hourly, complete = cost.hourly, cost.complete
    machine = vm.machine
    owner, owner_note = owner_of(vt, vm, creators)
    return {
        "id": vm.instance_id,
        "name": vm.name,
        "owner": owner,
        "owner_note": owner_note,
        "where": vm.where,
        "utm": vm.utm,
        "zone": vm.zone,
        "machine_type": vm.machine_type,
        "status": vm.status,
        "running": vm.running,
        "started": vm.started.timestamp() if vm.started is not None else None,
        "spot": vm.spot,
        "platform": vm.platform,
        "os": vm.os,
        "arch": vm.arch,
        "cpus": machine.cpus if machine else None,
        "memory_gib": round(machine.memory_gib, 2) if machine else None,
        "shared_cpu": machine.shared if machine else False,
        "gpus": [[kind, count] for kind, count in vm.gpus],
        "disks": [{"type": d.type, "size_gib": d.size_gib, "image": d.image} for d in vm.disks],
        "cpu": series(vm.cpu),
        "mem": series(vm.memory),
        "pressure": vm.pressure if vm.pressure != "normal" else "",
        "sensor_cpu": series(vm.sensor_cpu),
        "sensor_rss": vm.sensor_rss,
        "hourly": hourly,
        "complete": complete,
        "notes": vt.guest_notes(vm.guest, now) if vm.running else "",
        "ip": vm.ip,
        "ssh_user": vm.ssh_user,
        "sensor_test": vm.sensor_test,
    }


def snapshot(vt: Any, args: argparse.Namespace, vms: list[Any], loader: Any, poller: Any, utm: Any,
             creators: Creators | None, error: str) -> dict[str, Any]:
    now = time.time()
    catalog = loader.catalog if loader else None
    macs = utm.macs if utm else []
    return {
        "t": now,
        "project": args.project if args.gcp else "",
        "interval": args.interval,
        "all": args.all_states,
        "priced": catalog is not None,
        "graph": {"width": vt.GRAPH_WIDTH, "step": vt.GRAPH_STEP},
        "vms": [vm_data(vt, vm, catalog, creators, now) for vm in vt.every_vm(vms, utm, args.all_states)],
        "notes": [n for n in (loader.status if loader else "", poller.usage_error if poller else "", error) if n],
        "macs": [{"label": m.label, "answered": m.reply is not None, "asked": m.asked, "error": m.error,
                  "note": vt.mac_note(m)} for m in macs],
        "footnotes": list(vt.FOOTNOTES),
    }


def emit(data: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--vmtop", type=Path, required=True, help="vmtop.py, in lc_sensor's test/infrastructure/vms")
    p.add_argument("-p", "--project", default="", help="GCP project (default: vmtop's)")
    p.add_argument("-n", "--interval", type=float, default=0, help="seconds between polls (default: vmtop's)")
    p.add_argument("-a", "--all", action="store_true", dest="all_states", help="stopped and suspended VMs too")
    p.add_argument("--no-gcp", action="store_false", dest="gcp")
    p.add_argument("--no-utm", action="store_false", dest="utm")
    p.add_argument("--no-ssh", action="store_false", dest="ssh")
    p.add_argument("--utm-config", action="append", default=[], metavar="FILE",
                   help="a UTM Mac's service config, once per Mac (default: every Mac utm_client.py knows)")
    p.add_argument("--ssh-keys", default="", metavar="GLOB",
                   help="the public keys whose VMs are logged in to for their sensor (default: vmtop's, ~/.ssh/*.pub)")
    p.add_argument("--gcloud", default="", help="the gcloud program (default: found on PATH)")
    p.add_argument("--once", action="store_true", help="one poll, every Mac's first answer included, then exit")
    args = p.parse_args()

    path = args.vmtop.expanduser()
    if not path.is_file():
        print(f"vmtop.py is not at {path}: set vmtop in [plugins.vms] of mute's config", file=sys.stderr)
        return 2
    # SIGTERM (mute stopping the feed) unwinds like Ctrl-C, out of a poll that is waiting on the
    # network too, so the UTM subscriptions are deleted rather than left to expire in a day.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    vt = load_vmtop(path)
    keep_owner_label(vt)
    args.project = args.project or vt.DEFAULT_PROJECT
    args.interval = args.interval if args.interval > 0 else vt.DEFAULT_INTERVAL
    if args.ssh_keys:
        # Poller reads the keys through own_public_keys() and its default pattern.
        pattern, own_public_keys = os.path.expanduser(args.ssh_keys), vt.own_public_keys
        vt.own_public_keys = lambda pattern=pattern: own_public_keys(pattern)
    if not args.gcp and not args.utm:
        print("--no-gcp and --no-utm leave nothing to show", file=sys.stderr)
        return 2

    api = loader = poller = prober = utm = creators = None
    if args.gcp:
        gcloud = shutil.which(os.path.expanduser(args.gcloud or "gcloud")) or shutil.which(
            "gcloud", path=os.pathsep.join(os.path.expanduser(d) for d in GCLOUD_PLACES))
        if gcloud is None:
            print(f"{args.gcloud or 'gcloud'} is not found: vmtop needs it for its credentials (gcloud in [plugins.vms])",
                  file=sys.stderr)
            return 1
        # gcloud's own helpers (python, ssh) are found next to it.
        os.environ["PATH"] = os.pathsep.join([os.path.dirname(gcloud), os.environ.get("PATH", "")])
        api = vt.Api(gcloud)
        loader = vt.CatalogLoader(api)
        poller = vt.Poller(api, args.project, args.all_states)
        prober = vt.SensorProber(attributes=lambda zone, name: vt.read_guest_attributes(api, args.project, zone, name),
                                 ssh=args.ssh)
        creators = Creators(gcloud, args.project)
    stop = threading.Event()
    try:
        if args.utm:
            paths = [os.path.expanduser(f) for f in args.utm_config] or vt.utm_common.service_paths()
            utm = vt.UtmWatcher(paths, args.interval)
        if prober and not args.once:
            prober.start()
        if creators and not args.once:
            creators.start()
        vms: list[Any] = []
        while True:
            error = ""
            try:
                vms = poller.poll() if poller else []
                if prober:
                    prober.aim(vms)
                if creators:
                    creators.aim(vms)
            except vt.ApiError as e:
                error = f"Last poll failed, showing the one before: {e}"
            if prober:
                if args.once:
                    prober.probe()  # one sample: the sensor's memory, but no CPU, which takes two
                for vm in vms:
                    prober.apply(vm)
            if args.once and utm:
                utm.wait()
            if args.once and creators:
                creators.ask_all()
            emit(snapshot(vt, args, vms, loader, poller, utm, creators, error))
            if args.once or stop.wait(args.interval):
                return 0
    except KeyboardInterrupt:
        return 0
    except BrokenPipeError:  # mute went away
        return 0
    finally:
        if creators:
            creators.close()
        if prober:
            prober.close()
        if utm:
            utm.close()


if __name__ == "__main__":
    sys.exit(main())
