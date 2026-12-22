"""The Changes card: a project's files not committed yet, or changed since the branch left origin's,
and a file's diff under it, which stays put through updates and follows the file; the same on a
finished turn's page in the Inbox; on a phone, nothing wider than the screen. On a throwaway repo and
the throwaway mute (tests/test-server, port 7710). Chromium by default, or the browser named second.

    uv run --no-project --with playwright==1.63.0 python -I tests/changes_ui.py /tmp/shots [firefox]
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui import BASE, BROWSER, OUT, PHONE, WIDE, check, finish, hook, launch, project, session, watch  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402


def git(cwd, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, env=env)


with tempfile.TemporaryDirectory(prefix="mute-changes.") as d:
    up, repo = Path(d) / "up.git", Path(d) / "repo"
    git(d, "init", "-q", "--bare", "-b", "main", str(up)); git(d, "clone", "-q", str(up), str(repo))
    git(repo, "checkout", "-qB", "main")
    (repo / "src").mkdir()
    code = [f"def step_{i}(x):\n    return x + {i}\n" for i in range(60)]
    (repo / "src/collector.py").write_text("\n".join(code)); (repo / "README.md").write_text("# Collector\n")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "start"); git(repo, "push", "-q", "origin", "main"); git(repo, "remote", "set-head", "origin", "main")
    git(repo, "checkout", "-qb", "disk-io"); (repo / "README.md").write_text("# Collector\n\nNow with <b>disk</b> I/O.\n"); git(repo, "commit", "-qam", "Say what it does")
    code[3] = "def step_3(x):\n    return x * 3  # <script>alert(1)</script>\n"; code[50] = "def step_50(x):\n    " + "y = x\n    " * 30 + "return y\n"
    (repo / "src/collector.py").write_text("\n".join(code)); (repo / "src/disk.py").write_text("READS = 0\nWRITES = 0\n")
    pid = project("Changes UI", repo=str(repo))
    sid = session("collector", project=pid, cwd=str(repo), command="sleep 1000")
    hook(sid, "SessionStart", source="startup"); hook(sid, "UserPromptSubmit", prompt="Add disk I/O")
    try:
        with sync_playwright() as pw:
            b = launch(pw)
            pg = watch(b.new_page(viewport=WIDE))
            pg.goto(f"{BASE}/#/project/{pid}")
            card = pg.locator("#view .card.changes")
            card.wait_for(timeout=8000)
            names = lambda: card.locator(".chrow .chn").all_inner_texts()  # noqa: E731
            check("the files not committed yet", names() == ["src/collector.py", "src/disk.py"], names())
            card.locator(".chrow", has_text="collector").click()
            card.locator(".diff .dl.add").first.wait_for()
            check("a click shows its diff, as text", "<script>alert(1)</script>" in card.locator(".diff").inner_text())
            check("…its lines numbered as in the file", card.locator(".diff .dl.add i").first.inner_text() == "11", card.locator(".diff .dl.add i").first.inner_text())
            pg.screenshot(path=f"{OUT}/changes-wide-{BROWSER}.png")
            pg.evaluate("() => { const e = document.querySelector('.diff'); e.scrollTop = 200; e.mark = 1; }")
            hook(sid, "PreToolUse", tool_name="Edit", tool_input={"file_path": "/x/y.py"}); pg.wait_for_timeout(700)
            check("an update leaves it alone, scroll and all", pg.evaluate("() => { const e = document.querySelector('.diff'); return e.mark === 1 && e.scrollTop === 200; }"))
            (repo / "src/collector.py").write_text("\n".join(code) + "# the end\n"); (repo / "src/more.py").write_text("x = 1\n")
            hook(sid, "Stop", last_assistant_message="Added disk I/O to the collector.")
            pg.wait_for_function("document.querySelector('.diff')?.textContent.includes('# the end')", timeout=6000)
            check("the turn's end reads it again, the open diff too", "src/more.py" in names(), names())
            card.locator(".chrow", has_text="collector").click()
            check("a second click closes it", card.locator(".diff").count() == 0)
            card.locator("button", has_text="Since origin/main").click()
            check("since the branch started: the commit's files too", "README.md" in names() and len(names()) == 4, names())
            card.locator("summary").click()
            check("…and its commits", "Say what it does" in card.locator(".chlog").inner_text())

            ph = watch(b.new_context(viewport=PHONE).new_page())
            ph.goto(f"{BASE}/#/inbox/{sid}")
            ph.locator("#view .changes .chrow", has_text="collector").click(timeout=8000)
            ph.locator("#view .diff .dl.add").first.wait_for()
            ph.locator("#view .changes").scroll_into_view_if_needed()
            ph.screenshot(path=f"{OUT}/changes-phone-{BROWSER}.png")
            check("phone: a finished turn shows what it changed, no wider than the screen",
                  ph.evaluate("() => { const p = document.querySelector('#view .detail'); return p.scrollWidth <= p.clientWidth && document.documentElement.scrollWidth <= innerWidth; }"))
            none = project("No repo", repo=d)
            pg.goto(f"{BASE}/#/project/{none}"); pg.locator("#view .card", has_text="What happened").wait_for(); pg.wait_for_timeout(500)
            check("no card for a folder that is no repo", card.count() == 0)
            b.close()
    finally:
        finish()
