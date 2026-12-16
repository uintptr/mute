"""Check the terminal fallback (no hooks) with a real opencode and the page attached.

    uv run --no-project --with playwright==1.63.0 python -I tests/opencode_live.py [type]

opencode's start-up screen, and xterm.js answering its terminal queries, must not
read as work. With `type`, a one-word prompt is typed (one cheap model call on your
opencode provider) and must read as working, then as your turn.
"""
import glob
import os
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import U, call, new_session, sess  # noqa: E402

TYPE = "type" in sys.argv[1:]
cwd = tempfile.mkdtemp(prefix="mute-oc-")
sid = new_session("oc-test", cwd=cwd, agent="opencode")
print("session", sid)


def state():
    s = sess(sid)
    return f'{s["state"]}/{s["bucket"]} fg={s.get("fg")}'


exe = glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))[0]
ok = True
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=exe)
    page = b.new_page(viewport={"width": 1440, "height": 900})
    page.goto(f"{U}/#/t/{sid}")
    t0 = time.time()
    while time.time() - t0 < 30:
        page.wait_for_timeout(2000)
        line = state()
        print(f"{time.time() - t0:5.1f}s {line}")
        ok &= not line.startswith("working")
    print("start-up without fake work:", "OK" if ok else "FAIL")
    if TYPE:
        page.click(".tslot")
        page.keyboard.type("say hi in one word")
        page.keyboard.press("Enter")
        seen, t1 = [], time.time()
        while time.time() - t1 < 40:
            page.wait_for_timeout(2000)
            seen.append(state().split()[0])
            print(f"{time.time() - t1:5.1f}s after prompt: {seen[-1]}")
        worked = "working/working" in seen and seen[-1] == "done/done"
        print("prompt -> working -> your turn:", "OK" if worked else "FAIL")
        ok &= worked
    b.close()
call("DELETE", f"/api/sessions/{sid}")
print("ALL OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
