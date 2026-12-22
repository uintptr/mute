"""The Files view: the project's folder as a tree in the side panel, its folds kept by the server, what
changed marked and what git ignores dimmed; a file to read, coloured, at a line, following the file on
disk with its scroll kept; back to the terminal with Escape; the paths a terminal shows opening their
file at the line named; files in the jump list; a changed file's page from its diff; the phone's Files
page. On a throwaway repo and the throwaway mute (tests/test-server, port 7710). Chromium by default,
or the browser named second.

    uv run --no-project --with playwright==1.63.0 python -I tests/browse_ui.py /tmp/shots [firefox]
"""
import os
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui import BASE, BROWSER, OUT, PHONE, WIDE, call, check, finish, launch, project, session, watch  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402


def git(cwd, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, env=env)


def png(w, h, rgb):
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress((b"\0" + bytes(rgb) * w) * h)) + chunk(b"IEND", b"")


# The middle of `text` on the last row of the terminal that has it, in the page's pixels.
AT = """text => { const t = terms.get(activeTerm).term, b = t.buffer.active;
  for (let y = t.rows - 1; y >= 0; y--) { const s = b.getLine(b.viewportY + y)?.translateToString() || '', i = s.lastIndexOf(text);
    if (i >= 0) { const r = document.querySelector('.tslot .xterm-screen').getBoundingClientRect();
      return [r.x + (i + text.length / 2) * r.width / t.cols, r.y + (y + .5) * r.height / t.rows]; } } }"""
IN_VIEW = """n => { const b = document.querySelector('.fbody').getBoundingClientRect(), r = document.querySelector(`.fl[data-n="${n}"]`).getBoundingClientRect();
  return r.top >= b.top && r.bottom <= b.bottom; }"""

with tempfile.TemporaryDirectory(prefix="mute-browse.") as d:
    repo = Path(d).resolve() / "collector"
    (repo / "src/disk").mkdir(parents=True); (repo / "node_modules/x").mkdir(parents=True); (repo / "docs").mkdir()
    git(d, "init", "-q", "-b", "main", str(repo))
    code = ['"""Reads the disks.', "", 'Runs <b>often</b>."""', "import os", "", ""] + [f"def step_{i}(x):\n    return x + {i}  # step {i}\n" for i in range(150)]
    (repo / "src/collector.py").write_text("\n".join(code)); (repo / "src/disk/io.py").write_text("READS = 0\n"); (repo / "README.md").write_text("# Collector\n\nReads disks.\n")
    (repo / "docs/logo.png").write_bytes(png(160, 90, (124, 217, 146))); (repo / "blob.bin").write_bytes(b"\0\1\2" * 999); (repo / ".gitignore").write_text("node_modules/\n")
    (repo / "node_modules/x/index.js").write_text("x\n"); (repo / "Makefile").write_text("all:\n\techo hi\n")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "start")
    (repo / "src/disk/io.py").write_text("READS = 0\nWRITES = 0\n"); (repo / "src/disk/new.py").write_text("x = 1\n")
    pid = project("Collector", repo=str(repo))
    sid = session("collector shell", project=pid, cwd=str(repo))
    other = project("No folder here")
    side = {k: call("GET", "/api/state")["prefs"].get(k) for k in ("side", "sideHidden")}
    try:
        with sync_playwright() as pw:
            b = launch(pw)
            ctx = b.new_context(viewport=WIDE)
            pg = watch(ctx.new_page())
            shot = lambda name, p=None: (p or pg).screenshot(path=f"{OUT}/browse-{name}-{BROWSER}.png")  # noqa: E731
            rows = lambda p=None: (p or pg).locator(".tree.files .trow .nm").all_inner_texts()  # noqa: E731
            row = lambda name, p=None: (p or pg).locator(".tree.files .trow", has=(p or pg).get_by_text(name, exact=True)).first  # noqa: E731
            where = lambda: pg.evaluate("decodeURIComponent(location.hash)")  # noqa: E731
            pg.goto(f"{BASE}/#/project/{pid}/{sid}")
            pg.locator(".tslot .xterm-helper-textarea").wait_for(state="attached")

            # -- the tree
            pg.click('#activity [data-side="files"]')
            row("src").wait_for(timeout=8000)
            check("the project's folder, folders first", rows() == ["docs", "node_modules", "src", ".gitignore", "blob.bin", "Makefile", "README.md"], rows())
            check("its button is on, the Explorer's off", pg.locator('#activity [aria-pressed="true"]').evaluate_all("bs => bs.map(b => b.dataset.side)") == ["files"])
            check("the terminal stays", pg.locator(".tslot .xterm").count() == 1)
            check("what git ignores is dimmed", "ignored" in row("node_modules").get_attribute("class") and "ignored" not in row("src").get_attribute("class"))
            pg.wait_for_function("document.querySelector('.trow.dir.changed .nm')?.textContent === 'src'", timeout=5000)
            row("src").click(); row("disk").click(); row("io.py").wait_for()
            check("folders unfold in place", rows() == ["docs", "node_modules", "src", "disk", "io.py", "new.py", "collector.py", ".gitignore", "blob.bin", "Makefile", "README.md"], rows())
            check("a changed file, and a new one, say so", [row(n).locator(".fst").inner_text() for n in ("io.py", "new.py")] == ["M", "A"] and row("collector.py").locator(".fst").count() == 0)
            pg.wait_for_timeout(400)
            check("the server keeps the folds", call("GET", "/api/state")["prefs"].get("files.open") == {f"projects/{pid}": ["src", "src/disk"]}, call("GET", "/api/state")["prefs"].get("files.open"))
            pg.reload(); row("io.py").wait_for(timeout=8000)
            check("a reload has them, and the view", len(rows()) == 11, rows())
            (repo / "src/later.py").write_text("y = 2\n")
            pg.click('.tree.files [data-act="files-refresh"]'); row("later.py").wait_for(timeout=4000)
            check("Look again finds a new file", row("later.py").count() == 1)

            # -- a file
            row("collector.py").click()
            pg.locator(".fl .hljs-keyword").first.wait_for(timeout=8000)
            check("a click opens it, its row selected", where() == f"#/file/{pid}/src/collector.py" and "sel" in row("collector.py").get_attribute("class"), where())
            text = pg.locator(".fbody").inner_text()
            check("its text as it is, HTML included", 'Runs <b>often</b>."""' in text and "def step_149(x):" in text)
            check("a string over several lines is one colour on each", pg.locator('.fl[data-n="1"] .hljs-string, .fl[data-n="3"] .hljs-string').count() == 2)
            check("as many lines as the file", pg.locator(".fl").count() == len("\n".join(code).splitlines()), pg.locator(".fl").count())
            check("the head says where, and how long", pg.locator(".fname").inner_text() == "src/collector.py" and f"{len(chr(10).join(code).splitlines())} lines" in pg.locator(".ffacts").inner_text(), pg.locator(".ffacts").inner_text())
            shot("file")
            pg.evaluate("() => { document.querySelector('.fbody').scrollTop = 900; }")
            pg.mouse.click(pg.locator(".fbody").bounding_box()["x"] + 30, pg.locator(".fbody").bounding_box()["y"] + 200)
            line = pg.locator(".fl.on").get_attribute("data-n")
            check("a click on a number puts the line in the address, without moving", where().endswith(f"collector.py/{line}") and pg.evaluate("document.querySelector('.fbody').scrollTop") == 900, where())
            code[10] = "def step_4(x):\n    return x * 4  # changed under it\n"
            (repo / "src/collector.py").write_text("\n".join(code)); pg.wait_for_timeout(4200)
            pg.evaluate("render()"); pg.wait_for_function("document.querySelector('.fbody').textContent.includes('changed under it')", timeout=6000)
            check("the file changes: so does what is shown, its scroll and line kept", pg.evaluate("document.querySelector('.fbody').scrollTop") == 900 and pg.locator(".fl.on").get_attribute("data-n") == line)
            row("blob.bin").click(); pg.locator(".fnote", has_text="binary").wait_for(timeout=4000)
            check("a binary file says so", True)
            row("docs").click(); row("logo.png").click()
            pg.wait_for_function("document.querySelector('.fpic img')?.naturalWidth === 160", timeout=5000)
            check("a picture shows", True); shot("picture")
            with pg.expect_download() as got:
                pg.locator(".fhead a", has_text="Download").click()
            check("Download gives the file", got.value.suggested_filename == "logo.png" and Path(got.value.path()).read_bytes() == (repo / "docs/logo.png").read_bytes(), got.value.suggested_filename)
            pg.locator(".fbody").focus(); pg.keyboard.press("Escape"); pg.locator(".tslot .xterm").wait_for(timeout=4000)
            check("Escape goes back past the files, to the page before them", where() == f"#/project/{pid}/{sid}", where())

            # -- the paths a terminal shows
            def click_path(cmd, text, wait=700):
                pg.click(".tslot .xterm-screen", position={"x": 600, "y": 20})
                pg.keyboard.type(f"clear; {cmd}\n"); pg.wait_for_timeout(wait)
                x, y = pg.evaluate(AT, text)
                pg.mouse.move(x, y + 90); pg.mouse.move(x - 4, y); pg.mouse.move(x, y); pg.wait_for_timeout(500)
                link = pg.evaluate("!!document.querySelector('.tslot .xterm-cursor-pointer')")
                if link and text == "src/collector.py:91":
                    shot("terminal")
                pg.mouse.click(x, y); pg.wait_for_timeout(500)
                return link

            pg.click('.tree.files [data-act="files-fold-all"]'); pg.wait_for_timeout(300)
            check("Fold all folds them all", len(rows()) == 7, rows())
            check("a path with its line is a link", click_path("echo 'See src/collector.py:91 (and docs).'", "src/collector.py:91"))
            pg.locator(".fl.on").wait_for(timeout=5000)
            check("a click opens the file at that line, in view", where() == f"#/file/{pid}/src/collector.py/91" and pg.locator(".fl.on").get_attribute("data-n") == "91" and pg.evaluate(IN_VIEW, 91), where())
            row("collector.py").wait_for(timeout=4000)
            check("the tree unfolds to it", rows()[:4] == ["docs", "node_modules", "src", "disk"] and "sel" in row("collector.py").get_attribute("class"), rows())
            row("src").click(); pg.wait_for_timeout(400)
            check("…and can be folded again", "collector.py" not in rows(), rows())
            back = pg.locator(".fhead a", has_text="Terminal"); check("back says it is a terminal", back.count() == 1); back.click()
            pg.locator(".tslot .xterm").wait_for()
            for cmd, text, want in (("cd src/disk; echo 'File \"io.py\", line 2, in x'; cd ../..", "io.py", None), ("cd src/disk; echo 'File \"io.py\", line 2, in x'", "io.py", "src/disk/io.py/2"),
                                    ("cd ../..; git --no-pager diff --no-color src/disk | head -4", "b/src/disk/io.py", "src/disk/io.py"), (f"echo {repo}/README.md", "README.md", "README.md"),
                                    ("echo --config=Makefile", "Makefile", "Makefile"), ("echo nowhere/at-all.py", "nowhere/at-all.py", None)):
                link = click_path(cmd, text)
                check(f"{cmd[-44:]!r}: {want or 'no link'}", link == bool(want) and where() == (f"#/file/{pid}/{want}" if want else f"#/project/{pid}/{sid}"), (link, where()))
                if link:
                    pg.keyboard.press("Escape"); pg.locator(".tslot .xterm").wait_for()
            long = "src/disk/../../src/disk/../../src/disk/../../src/disk/../../src/disk/../../src/disk/../../src/disk/../../src/disk/../../src/collector.py"
            pg.click(".tslot .xterm-screen", position={"x": 600, "y": 20}); pg.keyboard.type(f"clear; echo '{'·' * 40} {long}:7'\n"); pg.wait_for_timeout(700)
            x, y = pg.evaluate(AT, "collector.py:7"); pg.mouse.move(x, y + 90); pg.mouse.move(x - 4, y);  # from another row: xterm keeps its answer for the one it is on
            pg.mouse.move(x, y); pg.wait_for_timeout(500); pg.mouse.click(x, y); pg.wait_for_timeout(500)
            check("a path the terminal wrapped is read whole", where() == f"#/file/{pid}/src/collector.py/7", where())
            pg.keyboard.press("Escape"); pg.locator(".tslot .xterm").wait_for()

            # -- the jump list
            pg.keyboard.press("Alt+Shift+K"); pg.fill(".palette input", "collector.py:12")
            pg.locator(".palette li a", has_text="collector.py").first.wait_for(timeout=4000)
            shot("jump")
            pg.keyboard.press("Enter"); pg.locator(".fl.on").wait_for(timeout=5000)
            check("a file by name, at a line", where() == f"#/file/{pid}/src/collector.py/12", where())
            pg.keyboard.press("Control+k"); pg.fill(".palette input", "new"); pg.wait_for_timeout(600)
            tops = pg.locator(".palette li a").all_inner_texts()
            check("files beside the rest, sessions and commands before one that fits as well", tops[0].startswith("New shell") and any(x.startswith("new.py") for x in tops), tops[:4])
            pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
            check("Escape closes the list, not the file", where().startswith("#/file/"), where())

            # -- from a diff
            pg.goto(f"{BASE}/#/project/{pid}"); pg.locator(".card.changes .chrow", has_text="collector").click(timeout=8000)
            pg.locator(".chopen").click(); pg.locator(".fl.on").wait_for(timeout=5000)
            check("a changed file opens from its diff, at the change", pg.locator(".fl.on").inner_text().strip() == "return x * 4  # changed under it", (where(), pg.locator(".fl.on").inner_text()))
            pg.keyboard.press("g"); pg.keyboard.press("p"); pg.wait_for_timeout(400)
            check("g p: the projects, with the Explorer", where() == "#/projects" and pg.locator("#side .tree.files").count() == 0)
            pg.keyboard.press("g"); pg.keyboard.press("f"); pg.locator("#side .tree.files").wait_for(timeout=3000)
            check("g f: the last project's files", "README.md" in rows(), rows())
            pg.goto(f"{BASE}/#/project/{other}"); pg.wait_for_timeout(400)
            check("a project without a folder says so", "has no folder yet" in pg.locator("#side .tree.files").inner_text(), pg.locator("#side").inner_text())
            pg.goto(f"{BASE}/#/file/{pid}/{'gone.py'}"); pg.locator(".fnote.bad").wait_for(timeout=4000)
            check("a file that isn't there says so", "No such file" in pg.locator(".fnote.bad").inner_text())

            # -- a phone
            ph = watch(b.new_context(viewport=PHONE, has_touch=True, **({} if BROWSER == "firefox" else {"is_mobile": True})).new_page())
            fits = lambda: ph.evaluate("document.documentElement.scrollWidth <= innerWidth && !document.querySelector('.fbody, .page')?.matches('.x') && [...document.querySelectorAll('.fbody, .page')].every(e => e.scrollWidth <= e.clientWidth)")  # noqa: E731
            ph.goto(f"{BASE}/#/project/{pid}"); ph.locator("#view .phead a", has_text="Files").tap()
            row("src", ph).wait_for(timeout=8000)
            if "collector.py" not in rows(ph):
                row("src", ph).tap()
            row("collector.py", ph).wait_for(timeout=4000); ph.wait_for_timeout(400)
            check("phone: Files from the project's page, no wider than the screen", fits()); shot("phone-tree", ph)
            row("collector.py", ph).locator("a").tap(); ph.locator(".fl .hljs-keyword").first.wait_for(timeout=8000)
            check("phone: a file, its long lines wrapped", fits()); shot("phone-file", ph)
            ph.locator(".fhead a", has_text="Files").tap(); row("collector.py", ph).wait_for(timeout=4000)
            check("phone: back to the tree", ph.evaluate("location.hash") == f"#/files/{pid}")
            pg.goto(f"{BASE}/#/files/{pid}"); pg.wait_for_timeout(500)
            check("its address on a wide screen: the project, with Files beside it", where() == f"#/project/{pid}" and pg.locator("#side .tree.files").count() == 1, where())
            b.close()
    finally:
        call("PATCH", "/api/prefs", {**side, "files.open": None})
        finish()
