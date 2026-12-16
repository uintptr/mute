#!/usr/bin/env python3
"""Install mute as a service of the logged-in user: a LaunchAgent on macOS, a
systemd user service on Linux.

The templates beside this script (launchd/ca.uintptr.mute.plist and
systemd/mute.service) get their placeholders filled in: @MUTE_DIR@ is this
checkout, @NAME@ the service's name, @ARGS@ server.py's arguments (everything
after `--`). The result goes where launchd or systemd looks for it, and the
service is (re)started, which leaves every session running. Run it again to
change the arguments, or after moving the checkout.
"""
from __future__ import annotations  # the Mac's own python3 is 3.9

import argparse
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HOME = Path.home()
# The name also goes into the plist's XML comments, where "--" is not allowed.
NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
PLAIN = re.compile(r"[\w@%+=:,./-]+")


def shell_word(s: str) -> str:
    """One word of the plist's `bash -c` line, escaped for the XML around it."""
    return escape(shlex.quote(s))


def systemd_word(s: str) -> str:
    """One word of an ExecStart line: systemd expands % and $ even inside quotes."""
    s = s.replace("%", "%%").replace("$", "$$")
    return s if PLAIN.fullmatch(s) else '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def fill(template: Path, name: str, args: list[str], word) -> str:
    text = template.read_text()
    text = text.replace("@NAME@", name)
    # @MUTE_DIR@ starts a path to a program: the whole path is quoted as one word.
    text = re.sub(r"@MUTE_DIR@([^\s<]*)", lambda m: word(str(ROOT) + m.group(1)), text)
    text = text.replace(" @ARGS@", "".join(" " + word(a) for a in args))
    left = sorted(set(re.findall(r"@[A-Z_]+@", text)))
    if left:
        sys.exit(f"install.py: {template} still has {', '.join(left)} after filling it in")
    return text


def write(dest: Path, text: str) -> None:
    """Through a rename, so a symlink left there (the old way linked the repo's
    file) is replaced rather than written through into the repo."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(dest)
    print(f"wrote {dest}")


def run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    print("+ " + shlex.join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode:
        sys.exit(f"install.py: {shlex.join(cmd)} failed ({r.returncode}): {(r.stderr or r.stdout).strip()}")
    return r


def quiet(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def missing(path: str, tools: list[str]) -> None:
    gone = [t for t in tools if not shutil.which(t, path=path)]
    if gone:
        print(f"warning: not found in the service's PATH ({path}): {', '.join(gone)}")


def dry(dest: Path, text: str, steps: list[str]) -> None:
    print(f"would write {dest}:\n")
    print(text)
    print("would run:")
    for s in steps:
        print("  " + s)


class Systemd:
    template = HERE / "systemd/mute.service"

    def __init__(self, name: str):
        self.name = name
        config = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
        self.dest = config / "systemd/user" / f"{name}.service"

    def install(self, args: list[str], dry_run: bool) -> None:
        text = fill(self.template, self.name, args, systemd_word)
        unit = ["systemctl", "--user"]
        steps = [unit + ["daemon-reload"], unit + ["enable", self.name], unit + ["restart", self.name]]
        if dry_run:
            return dry(self.dest, text, [shlex.join(s) for s in steps])
        path = re.search(r"^Environment=PATH=(.*)$", text, re.M).group(1).replace("%h", str(HOME))
        missing(path, ["uv", "dtach"])
        write(self.dest, text)
        for s in steps:
            run(s)
        time.sleep(3)
        state = quiet(unit + ["is-active", self.name]).stdout.strip()
        if state != "active":
            # "activating" is systemd retrying it every RestartSec.
            sys.exit(f"install.py: {self.name} is not running (systemd says {state or 'nothing'}):"
                     f" see journalctl --user -u {self.name}")
        print(f"{self.name} is running: journalctl --user -u {self.name} -f for its log")
        linger = quiet(["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger", "--value"]).stdout.strip()
        if linger == "no":
            print("It starts at login and stops at your last logout; to start it at boot and keep it"
                  " running while logged out: loginctl enable-linger $USER")

    def uninstall(self) -> None:
        unit = ["systemctl", "--user"]
        run(unit + ["disable", "--now", self.name], check=False)
        if self.dest.exists() or self.dest.is_symlink():
            self.dest.unlink()
            print(f"removed {self.dest}")
        run(unit + ["daemon-reload"])


class Launchd:
    template = HERE / "launchd/ca.uintptr.mute.plist"

    def __init__(self, name: str):
        self.name = name
        self.label = f"ca.uintptr.{name}"
        self.dest = HOME / "Library/LaunchAgents" / f"{self.label}.plist"
        self.domain = f"gui/{os.getuid()}"
        self.target = f"{self.domain}/{self.label}"

    def loaded(self) -> bool:
        return quiet(["launchctl", "print", self.target]).returncode == 0

    def install(self, args: list[str], dry_run: bool) -> None:
        text = fill(self.template, self.name, args, shell_word)
        plist = plistlib.loads(text.encode())
        if dry_run:
            return dry(self.dest, text, [f"launchctl bootout {self.target}   (if loaded)",
                                         f"launchctl enable {self.target}",
                                         f"launchctl bootstrap {self.domain} {self.dest}"])
        missing(f"{HOME}/.local/bin:" + plist["EnvironmentVariables"]["PATH"], ["uv", "dtach"])
        python = re.search(r"^python=(.*)$", (HERE / "launchd/run").read_text(), re.M).group(1)
        if not os.access(python, os.X_OK):
            print(f"warning: {python} is missing (services/launchd/run starts server.py with it):"
                  f" brew install {Path(python).parent.parent.name}")
        write(self.dest, text)
        if shutil.which("plutil"):
            run(["plutil", "-lint", str(self.dest)])
        # kickstart would not re-read the file: unload it and load it again.
        if self.loaded():
            run(["launchctl", "bootout", self.target])
        run(["launchctl", "enable", self.target])
        for _ in range(10):  # the old one can take a moment to be gone
            r = run(["launchctl", "bootstrap", self.domain, str(self.dest)], check=False)
            if r.returncode == 0:
                break
            time.sleep(1)
        else:
            sys.exit(f"install.py: launchctl bootstrap failed: {(r.stderr or r.stdout).strip()}")
        time.sleep(3)
        if not re.search(r"^\s*state = running", quiet(["launchctl", "print", self.target]).stdout, re.M):
            sys.exit(f"install.py: {self.label} is not running: see ~/Library/Logs/{self.name}.log")
        print(f"{self.label} is running: its log is ~/Library/Logs/{self.name}.log")

    def uninstall(self) -> None:
        if self.loaded():
            run(["launchctl", "bootout", self.target])
        if self.dest.exists() or self.dest.is_symlink():
            self.dest.unlink()
            print(f"removed {self.dest}")


def main() -> None:
    argv = sys.argv[1:]
    args: list[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, args = argv[:at], argv[at + 1:]
    p = argparse.ArgumentParser(
        description="Install mute as a service of the logged-in user: a LaunchAgent on macOS,"
                    " a systemd user service on Linux. Sessions keep running through all of it.",
        usage="%(prog)s [--name NAME] [--dry-run] [-- SERVER_ARGS...]\n"
              "       %(prog)s --uninstall [--name NAME]",
        epilog="example: %(prog)s -- --address 0.0.0.0 --allow 10.0.0.2")
    p.add_argument("--name", default="mute",
                   help="the service: NAME.service, or ca.uintptr.NAME on macOS (default: %(default)s);"
                        " another name installs a second mute beside the first")
    p.add_argument("--dry-run", action="store_true", help="show the file and the commands, change nothing")
    p.add_argument("--uninstall", action="store_true", help="stop the service and remove its file")
    opts = p.parse_args(argv)
    if not NAME.fullmatch(opts.name):
        p.error("--name takes lowercase letters, digits and single dashes")
    if opts.uninstall and args:
        p.error("--uninstall takes no server arguments")

    if sys.platform == "darwin":
        service = Launchd(opts.name)
    elif sys.platform.startswith("linux") and shutil.which("systemctl"):
        service = Systemd(opts.name)
    else:
        sys.exit(f"install.py: no launchd or systemd on {sys.platform}")
    if opts.uninstall:
        service.uninstall()
    else:
        service.install(args, opts.dry_run)


if __name__ == "__main__":
    main()
