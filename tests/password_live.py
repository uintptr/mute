"""Logging in to another computer with a password, from the page (Log in…), through the real
ssh. Its own throwaway mute on port 7716 (state and config in /tmp; never 1984), and
tests/fake/sshd.py as the other computer: a password-only SSH server on 127.0.0.1 whose
"home" is a folder of the test, with a host key ssh has never seen.

    uv run --no-project --with playwright==1.63.0 --with asyncssh python -I tests/password_live.py /tmp/pw-shots [firefox]

- Added, it waits for a login (no host key known), and tries nothing more by itself.
- The host key: GET …/hostkey gives the server's own fingerprint; a login for another
  fingerprint is refused and leaves known_hosts alone.
- The page: Log in… shows the fingerprint; a wrong password is said in the dialog, the right
  one connects (mute deployed there, a shell answers).
- The password is in no file: state, log, known_hosts, the other computer's folder.
- A restart of mute keeps the login (its ssh master runs on its own).
- Log out ends it: the computer waits for a password again, and Log in… (the password only
  now) brings it back.
- Removing the computer cleans up there and ends the login.
"""
import glob
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PORT = 7716
os.environ["MUTE_TEST_URL"] = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I leaves the script's folder out
from common import ROOT, call, screen  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/pw-shots"
BROWSER = "firefox" if "firefox" in sys.argv[2:] else "chromium"
PASSWORD = "pw-" + os.urandom(6).hex()  # found in no file afterwards
os.makedirs(OUT, exist_ok=True)
fails = 0


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra and not ok else ""))


def listening():
    r = subprocess.run(["lsof", "-a", "-nP", "-tiTCP:%d" % PORT, "-sTCP:LISTEN"], capture_output=True, text=True)
    return [int(p) for p in r.stdout.split()]


def start():
    proc = subprocess.Popen([str(ROOT / "server.py"), "--port", str(PORT), "--state", str(tmp / "state"),
                             "--config", str(tmp / "config.toml"), "--log", str(tmp / "mute.log")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(120):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=2)
            return proc
        except OSError:
            time.sleep(0.5)
    sys.exit("mute did not start; see " + str(tmp / "mute.log"))


def stop(proc):
    pids = listening()
    assert len(pids) == 1, pids
    os.kill(pids[0], signal.SIGTERM)
    proc.wait(timeout=30)
    for _ in range(40):
        if not listening():
            return
        time.sleep(0.25)


def host():
    return next((h for h in call("GET", "/api/state").get("hosts") or [] if h["name"] == "pwbox"), None)


def wait_host(pred, label, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        h = host()
        if h and pred(h):
            print(f"[{time.time() - t0:5.1f}s] {label}: {h['state']} need={h['need']!r} {h['detail']!r}")
            return h
        time.sleep(0.5)
    h = host()
    print(f"TIMEOUT waiting for {label}; last: {h}")
    return None


def logins():
    return (tmp / "sshd.log").read_text().splitlines() if (tmp / "sshd.log").exists() else []


def master_alive():
    return subprocess.run([str(tmp / "ssh"), "-o", f"ControlPath={tmp / 'state/hosts/pwbox.ctl'}", "-O", "check", "pwbox"],
                          capture_output=True).returncode == 0


if listening():
    sys.exit(f"port {PORT} is taken: a test mute left running?")
tmp = Path(tempfile.mkdtemp(prefix="mute-pw.", dir="/tmp"))  # short: socket paths live under it
far = tmp / "far"
sshd = mute = None
try:
    sshd = subprocess.Popen(["uv", "run", "--no-project", "--with", "asyncssh", "python", "-I", str(ROOT / "tests/fake/sshd.py"),
                             "--home", str(far), "--password", PASSWORD, "--key", str(tmp / "hostkey"), "--log", str(tmp / "sshd.log")],
                            stdout=subprocess.PIPE, text=True, start_new_session=True)
    port = int(sshd.stdout.readline().split()[1])
    want = subprocess.run(["ssh-keygen", "-lf", str(tmp / "hostkey.pub")], capture_output=True, text=True).stdout.split()[1]
    (tmp / "ssh_config").write_text(f"""Host pwbox
  HostName 127.0.0.1
  Port {port}
  User muter
  PubkeyAuthentication no
  IdentityAgent none
  UserKnownHostsFile {tmp}/known_hosts
  GlobalKnownHostsFile /dev/null
""")
    (tmp / "ssh").write_text(f'#!/bin/sh\nexec /usr/bin/ssh -F {tmp}/ssh_config "$@"\n')
    (tmp / "ssh").chmod(0o755)
    (tmp / "config.toml").write_text(f"""[notify]
waiting_after_minutes = 0
[ntfy]
push_after_minutes = 0
push_cmd = ""
[remote]
ssh = "{tmp}/ssh"
dir = ".mute-pw"
claude_version = "none"
claude_token_file = ""
""")
    mute = start()

    # ---- added: it waits for a login, and tries nothing more by itself
    r = call("POST", "/api/hosts", {"ssh": "pwbox"})
    check("the computer is added", r.get("name") == "pwbox", r)
    h = wait_host(lambda h: h["need"], "it needs a login", 60)
    check("no host key known for it: it waits for Log in", h and h["need"] == "hostkey" and h["state"] == "offline"
          and "Log in" in h["detail"], h)
    time.sleep(12)
    check("and tries nothing by itself meanwhile", logins() == [] and host()["need"] == "hostkey", logins())

    # ---- the host key
    k = call("GET", "/api/hosts/pwbox/hostkey")
    check("its host key, as the server has it", k.get("fingerprint") == want and k.get("type") == "ED25519", (k, want))
    other = "SHA256:" + "A" * 43
    r = call("POST", "/api/hosts/pwbox/login", {"password": PASSWORD, "fingerprint": other})
    check("a login for another host key is refused", r.get("error") == 409 and "not the one you checked" in r.get("text", ""), r)
    check("and leaves known_hosts alone", not (tmp / "known_hosts").exists() or not (tmp / "known_hosts").read_text().strip())
    check("and tries no password", logins() == [], logins())
    r = call("POST", "/api/hosts/pwbox/login", {"password": PASSWORD})
    check("nor without checking it", r.get("error") == 409 and "Check its host key first" in r.get("text", ""), r)

    exe = sorted(glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell")))[-1]
    with sync_playwright() as pw:
        br = pw.firefox.launch() if BROWSER == "firefox" else pw.chromium.launch(executable_path=exe)
        page = br.new_page(viewport={"width": 1400, "height": 860})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"http://127.0.0.1:{PORT}/#/projects")
        button = page.locator('.hlogin [data-act="host-login"][data-host="pwbox"]')
        button.wait_for(timeout=10000)
        check("page: Log in… under the computer", button.is_visible())
        page.screenshot(path=f"{OUT}/explorer-needs-login.png")
        button.click()
        page.wait_for_selector("#dlg code.fp", timeout=30000)
        check("page: the dialog shows its fingerprint", page.inner_text("#dlg code.fp") == want, page.inner_text("#dlg code.fp"))
        page.check('#dlg [name=fingerprint]')
        page.fill('#dlg [name=password]', "not-" + PASSWORD)
        page.screenshot(path=f"{OUT}/login-hostkey.png")
        page.click('#dlg button.primary')
        page.wait_for_selector('#dlg [data-error]:not([hidden])', timeout=60000)
        check("page: a wrong password is said in the dialog", "password was refused" in page.inner_text("#dlg [data-error]"),
              page.inner_text("#dlg [data-error]"))
        check("page: the password field was emptied", page.input_value('#dlg [name=password]') == "")
        page.screenshot(path=f"{OUT}/login-wrong.png")
        page.fill('#dlg [name=password]', PASSWORD)
        page.click('#dlg button.primary')
        page.wait_for_selector('#dlg', state="hidden", timeout=60000)
        check("page: the right one closes the dialog", True)
        h = wait_host(lambda h: h["state"] == "online", "online through the password login")
        check("online, through the password login", h and h["by_password"] and h["need"] == "", h)
        check("two logins tried: the wrong password, then the right one",
              [x.split()[-1] for x in logins()] == ["refused", "ok"], logins())
        check("its host key is in known_hosts now", want.split(":")[1][:10] in subprocess.run(
            ["ssh-keygen", "-lf", str(tmp / "known_hosts")], capture_output=True, text=True).stdout)
        page.wait_for_timeout(1000)
        page.screenshot(path=f"{OUT}/explorer-online.png")

        # ---- a shell there
        s = call("POST", "/api/sessions", {"host": "pwbox", "name": "pw shell"})
        sid = s.get("id", "")
        check("a shell there", sid.endswith("@pwbox"), s)
        time.sleep(1.5)
        call("POST", f"/api/sessions/{sid}/send", {"text": "echo answer-$((6*7))"})
        t0 = time.time()
        while time.time() - t0 < 20 and "answer-42" not in screen(sid):
            time.sleep(0.5)
        check("it answers", "answer-42" in screen(sid), screen(sid)[-300:])

        # ---- the password is in no file
        found = subprocess.run(["grep", "-rlF", "--binary-files=text", PASSWORD, str(tmp)], capture_output=True, text=True).stdout.split()
        check("the password is in no file (state, log, known_hosts, the other computer's)", found == [], found)

        # ---- a restart of mute keeps the login
        stop(mute)
        check("the ssh master outlives mute", master_alive())
        mute = start()
        h = wait_host(lambda h: h["state"] == "online", "online again after a restart of mute", 120)
        check("after a restart of mute, online again with no login", h and h["by_password"], h)
        check("and no password asked", len(logins()) == 2, logins())

        # ---- Log out: it waits for a password; Log in… asks for it alone
        r = call("POST", "/api/hosts/pwbox/logout")
        check("Log out", r.get("name") == "pwbox" and not r.get("by_password"), r)
        h = wait_host(lambda h: h["need"], "waiting for a login again", 90)
        check("then it waits for a password", h and h["need"] == "password" and h["state"] == "offline", h)
        n = len(logins())
        time.sleep(12)
        check("and tries nothing by itself meanwhile", len(logins()) == n, logins()[n:])
        page.reload()
        page.locator('.hlogin [data-act="host-login"][data-host="pwbox"]').click()
        page.wait_for_selector('#dlg [name=password]', timeout=10000)
        check("page: the password alone this time (the host key is known)", page.locator("#dlg code.fp").count() == 0
              and page.locator('#dlg [name=fingerprint]').count() == 0)
        page.screenshot(path=f"{OUT}/login-password.png")
        page.fill('#dlg [name=password]', PASSWORD)
        page.press('#dlg [name=password]', "Enter")
        page.wait_for_selector('#dlg', state="hidden", timeout=60000)
        h = wait_host(lambda h: h["state"] == "online", "online after logging in again")
        check("online again", h and h["by_password"], h)
        check("its shell is still there", any(x["id"] == sid for x in call("GET", "/api/state")["sessions"]))
        check("page: no errors", not errors, errors)
        br.close()

    # ---- removing it cleans up there and ends the login
    r = call("DELETE", "/api/hosts/pwbox")
    check("removed", r.get("name") == "pwbox" and not r.get("problem"), r)
    check("its folder there is gone", not (far / ".mute-pw").exists())
    check("and the login with it", not master_alive() and not (tmp / "state/hosts/pwbox.ctl").exists())
finally:
    if mute and listening():
        stop(mute)
    subprocess.run([str(tmp / "ssh"), "-o", f"ControlPath={tmp / 'state/hosts/pwbox.ctl'}", "-O", "exit", "pwbox"], capture_output=True)
    if sshd:
        os.killpg(sshd.pid, signal.SIGTERM)
    out = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True).stdout
    for line in out.splitlines():
        pid, _, args = line.strip().partition(" ")
        if str(tmp) in args:
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass
    time.sleep(1)
    shutil.rmtree(tmp, ignore_errors=True)

print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
