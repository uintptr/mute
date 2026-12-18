"""The tab's icon on the throwaway mute (tests/test-server, port 7710): the > and sparkle, the
sparkle green when all is quiet and blue while a session works; an amber square with the count
(9+ past nine) when sessions need you. The page's <head> names static/favicon.svg (the quiet one)
and a 180 px home-screen PNG, and the server sends both. Chromium by default, or the browser named
second. The icons, at 16, 32 and 64 px, go to OUT/favicon.png.

    uv run --no-project --with playwright==1.63.0 python -I tests/favicon_ui.py /tmp/shots [firefox]
"""
import glob
import json
import os
import struct
import sys
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:7710"
OUT = sys.argv[1]
BROWSER = sys.argv[2] if len(sys.argv) > 2 else "chromium"
os.makedirs(OUT, exist_ok=True)
fails = []
GREEN, BLUE, AMBER = "#7CD992", "#8FBCFF", "#F5B83D"


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(what)


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read() or b"null")


def fetch(path):
    with urllib.request.urlopen(BASE + path) as r:
        return r.status, r.headers.get("Content-Type", ""), r.read()


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


# The files, before any script runs.
status, ctype, body = fetch("/")
check("the page names the fixed icon", 'rel="icon" id="favicon" type="image/svg+xml" href="/static/favicon.svg"' in body.decode())
check("…and the home-screen PNG", 'rel="apple-touch-icon" href="/static/icon-180.png"' in body.decode())
status, ctype, svg = fetch("/static/favicon.svg")
check("favicon.svg is sent as SVG", status == 200 and ctype.startswith("image/svg+xml"), (status, ctype))
check("favicon.svg is the quiet icon: the > and a green sparkle", b'd="M11 19l13 12-13 12"' in svg and GREEN.encode() in svg)
status, ctype, png = fetch("/static/icon-180.png")
size = struct.unpack(">II", png[16:24]) if png[:8] == b"\x89PNG\r\n\x1a\n" else None
check("icon-180.png is a 180 px PNG", status == 200 and ctype == "image/png" and size == (180, 180), (status, ctype, size))
check("…opaque, as iOS wants (RGB, no alpha)", png[25] == 2, png[25])

pid = call("POST", "/api/projects", {"name": "Favicon"})["id"]
sid = call("POST", "/api/sessions", {"project": pid, "name": "fav", "cwd": "/tmp"})["id"]
call("POST", f"/api/hook/{sid}", {"hook_event_name": "SessionStart", "source": "startup"})

ICON = """() => {
  const href = document.querySelector('#favicon').getAttribute('href');
  const svg = new DOMParser().parseFromString(decodeURIComponent(href.replace('data:image/svg+xml,', '')), 'image/svg+xml');
  const fill = el => el && el.getAttribute('fill');
  const paths = [...svg.querySelectorAll('path')];
  return { href, tile: fill(svg.querySelector('rect')), text: svg.querySelector('text')?.textContent ?? null,
           prompt: paths.some(p => p.getAttribute('d') === 'M11 19l13 12-13 12'), sparkle: fill(paths.find(p => p.getAttribute('transform'))),
           needs: inbox().decisions.length, working: S.sessions.some(s => s.bucket === 'working') };
}"""


def expected(i):
    """What the icon should show for the state the page has."""
    if i["needs"]:
        return {"tile": AMBER, "text": str(i["needs"]) if i["needs"] <= 9 else "9+", "prompt": False, "sparkle": None}
    return {"tile": "#16191E", "text": None, "prompt": True, "sparkle": BLUE if i["working"] else GREEN}


def wait_icon(page, pred, timeout=8000):
    try:
        page.wait_for_function(f"() => ({pred})(({ICON})())", timeout=timeout)
    except Exception:
        pass
    return page.evaluate(ICON)


shots = {}
try:
    with sync_playwright() as pw:
        browser = launch(pw)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/#/project/{pid}")
        page.wait_for_selector(f'.trow.sess[data-sid="{sid}"]')

        i = page.evaluate(ICON)
        got = {k: i[k] for k in ("tile", "text", "prompt", "sparkle")}
        check("loaded: the icon matches the page's state", got == expected(i), (got, i["needs"], i["working"]))
        if not i["needs"] and not i["working"]:
            shots["quiet"] = i["href"]

        call("POST", f"/api/hook/{sid}", {"hook_event_name": "UserPromptSubmit", "prompt": "go"})
        i = wait_icon(page, "i => i.working")
        check("a session works: the page knows", i["working"])
        if not i["needs"]:
            check("…and the sparkle turns blue", i["sparkle"] == BLUE and i["prompt"] and i["tile"] == "#16191E", i)
            shots["working"] = i["href"]

        call("POST", f"/api/hook/{sid}", {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "ls"}})
        i = wait_icon(page, "i => i.needs > 0")
        check("it needs you: an amber square with the count", i["needs"] > 0 and i["tile"] == AMBER and i["text"] == expected(i)["text"] and not i["prompt"], i)
        shots["needs"] = i["href"]

        page.evaluate("() => setFavicon(12, false)")
        i = page.evaluate(ICON)
        check("past nine: 9+", i["text"] == "9+" and i["tile"] == AMBER, i)
        shots["needs 12"] = i["href"]
        page.evaluate("() => render()")

        call("POST", f"/api/hook/{sid}", {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {}, "tool_response": {}})
        call("POST", f"/api/hook/{sid}", {"hook_event_name": "Stop", "last_assistant_message": "Done.", "session_crons": [], "background_tasks": []})
        i = wait_icon(page, "i => !i.working && !i.needs && !i.text")  # unless another session works or needs you
        got = {k: i[k] for k in ("tile", "text", "prompt", "sparkle")}
        check("its turn ends: the icon follows the page's state again", got == expected(i), (got, i["needs"], i["working"]))
        if not i["needs"] and not i["working"]:
            check("…green again", i["sparkle"] == GREEN, i)
            shots.setdefault("quiet", i["href"])
        check("no page errors", not errors, errors)
        page.close()

        # The icons as a tab shows them.
        sheet = browser.new_page(viewport={"width": 520, "height": 60 + 80 * len(shots)})
        rows = "".join(f'<tr><td>{name}</td>' + "".join(f'<td><img width="{px}" height="{px}" src="{href}"></td>' for px in (16, 32, 64)) + "</tr>"
                       for name, href in shots.items())
        sheet.set_content(f'<body style="margin:12px;background:#1C1B22;color:#ddd;font:13px sans-serif"><table cellpadding="8">{rows}</table>'
                          f'<img width="64" height="64" src="{BASE}/static/icon-180.png"></body>')
        sheet.wait_for_timeout(300)
        sheet.screenshot(path=f"{OUT}/favicon.png", full_page=True)
        browser.close()
finally:
    call("DELETE", f"/api/sessions/{sid}")
    call("DELETE", f"/api/projects/{pid}")

print("ALL OK" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
