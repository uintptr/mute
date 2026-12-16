"""Screenshot every mute screen (desktop and phone) with headless Chromium; report page errors.

    uv run --no-project --with playwright==1.63.0 python -I tests/shots.py IDS.json OUTDIR

IDS.json is what populate.py printed. Uses Playwright's cached headless Chromium.
"""
import json, os, sys, glob
from playwright.sync_api import sync_playwright
U = os.environ.get("MUTE_TEST_URL", "http://127.0.0.1:7710")
ids = json.load(open(sys.argv[1])); OUT = sys.argv[2]; os.makedirs(OUT, exist_ok=True)
# Playwright keeps its browsers in ~/.cache on Linux and ~/Library/Caches on a Mac.
exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
             + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))[-1]
errors = []
def shoot(page, name, hash_, wait=900, action=None):
    page.goto(f"{U}/{hash_}")
    page.wait_for_timeout(wait)
    if action: action(page); page.wait_for_timeout(500)
    page.screenshot(path=f"{OUT}/{name}.png")
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=exe)
    for label, vp in (("d", {"width": 1440, "height": 900}), ("m", {"width": 390, "height": 844})):
        ctx = b.new_context(viewport=vp, device_scale_factor=1 if label == "d" else 2, is_mobile=label == "m", has_touch=label == "m")
        page = ctx.new_page()
        page.on("pageerror", lambda e, l=label: errors.append(f"{l} pageerror: {e}"))
        page.on("console", lambda m, l=label: m.type in ("error", "warning") and errors.append(f"{l} console {m.type}: {m.text}"))
        if label == "d":
            shoot(page, "d1-inbox-permission", f"#/inbox/{ids['a']}")
            shoot(page, "d2-inbox-question", f"#/inbox/{ids['b']}")
            shoot(page, "d3-inbox-review", f"#/inbox/{ids['e']}")
            shoot(page, "d4-projects", "#/projects")
            shoot(page, "d5-project-release", f"#/project/{ids['rel']}", 1500)
            shoot(page, "d6-project-github", f"#/project/{ids['cli']}", 1500)
            shoot(page, "d7-sessions-terminal", f"#/sessions/{ids['a']}", 1500)
            shoot(page, "d7b-explorer-terminal", f"#/t/{ids['c']}", 1500, lambda pg: pg.click("#activity [data-side=explorer]"))
            shoot(page, "d7c-subproject", f"#/project/{ids['win']}", 1500)
            shoot(page, "d8-full-terminal", f"#/t/{ids['g']}", 1500)
            shoot(page, "d9-bell", "#/projects", 900, lambda pg: pg.click("#bell"))
            shoot(page, "d10-new-session", "#/inbox", 900, lambda pg: pg.click("#top .btn.primary"))
            shoot(page, "d11-jump", "#/inbox", 900, lambda pg: (pg.keyboard.press("Control+k"), pg.keyboard.type("dis")))
        else:
            shoot(page, "m1-inbox", "#/inbox")
            shoot(page, "m2-inbox-detail", f"#/inbox/{ids['b']}")
            shoot(page, "m3-projects", "#/projects")
            shoot(page, "m5-terminal", f"#/t/{ids['a']}", 1500)
        ctx.close()
    b.close()
print("\n".join(errors) or "no page errors")
