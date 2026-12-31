"""Containers from the page.

    uv run --no-project --with playwright==1.63.0 python -I tests/container_ui.py /tmp/shots [firefox|webkit]

Its own throwaway mute on port 7724 (tests/dockbox.py) and real containers of its own, all removed at
the end: New container from the icon beside Add a computer, as another computer: its shell opens by
itself, a project in a folder made from the dialog, deleting it with its files; then with a clone of a
project's repo, from the project's menu, its page and a phone; its group in the Explorer, its
menu, a shell as root, its commits brought over, Stop and Start, one on a new branch, one that can't
be made, attaching to one that runs, and deleting, which says what would be lost. Not beside container_test.py, which has the same port.
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui  # noqa: E402
from dockbox import IMAGE, Box, call, docker, git, host, until  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from ui import OUT, PHONE, WIDE, check, launch, watch  # noqa: E402

ui.BASE = os.environ["MUTE_TEST_URL"]
U = ui.BASE
box = Box()
theirs = f"their_box.{os.getpid()}"


def there(name, kind="sessions"):
    return [x for x in call("GET", "/api/state")[kind] if x.get("host") == name]


def up(name, timeout=120):
    return until(lambda: (host(name) or {}).get("state") == "online", timeout)


def fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= innerWidth && (!document.querySelector('#dlg').open || document.querySelector('#dlg').scrollWidth <= document.querySelector('#dlg').clientWidth)")


def said(page, text, timeout=20):
    """Whether the terminal on screen shows a line that is `text`."""
    lines = "() => { const t = terms.get(activeTerm); if (!t) return []; const b = t.term.buffer.active; return Array.from({ length: b.length }, (_, i) => b.getLine(i).translateToString(true).trim()); }"
    return until(lambda: text in page.evaluate(lines), timeout)


def menu(page, name):
    page.locator(f'.tsec.host[data-host="{name}"] [data-act="host-menu"]').click()
    m = page.locator(".menu")
    m.wait_for()
    return m, [x.strip() for x in m.locator("button[role=menuitem]").all_inner_texts()]


def pick(page, name, item):
    m, _ = menu(page, name)
    m.locator("button[role=menuitem]", has_text=item).click()


try:
    box.start()
    shop = box.repo("shop", {"Dockerfile": f"FROM {IMAGE}\nRUN touch /from-the-dockerfile\n"})
    notes = box.home / "notes"
    notes.mkdir()
    pid = call("POST", "/api/projects", {"name": "Shop", "repo": str(shop), "color": "#26A69A"})["id"]
    call("POST", "/api/projects", {"name": "Notes", "repo": str(notes)})
    until(lambda: next(p for p in call("GET", "/api/state")["projects"] if p["id"] == pid)["branch"], 20)
    (shop / "README.md").write_text("not committed\n")
    docker("run", "-d", "--init", "--name", theirs, "--entrypoint", "sleep", IMAGE, "900")
    with sync_playwright() as pw:
        b = launch(pw)
        page = watch(b.new_context(viewport=WIDE).new_page())
        page.goto(U + "/#/projects")
        form = page.locator('form[data-form="container"]')

        # From the icon: another computer, of no project.
        icons = page.locator("#side .sidehead .ib")
        check("an icon for it beside Add a computer", [icons.nth(i).get_attribute("data-act") for i in range(2)] == ["add-computer", "new-container"] and "New container" in icons.nth(1).get_attribute("title"))
        icons.nth(1).click()
        form.wait_for()
        until(lambda: "already" in form.locator("[data-box-hint]").inner_text(), 15)
        shown = {n: form.locator(f"[name={n}]").is_visible() for n in ("name", "image", "ports", "project", "start", "branch", "dockerfile")}
        check("it asks nothing of a repo", shown == {"name": True, "image": True, "ports": True, "project": True, "start": True, "branch": False, "dockerfile": False}, shown)
        check("called box, with a shell, unless you say otherwise", (form.locator("[name=name]").get_attribute("placeholder"), form.locator("[name=start]").input_value(), page.evaluate("document.activeElement.name")) == ("box", "shell", "name"))
        keys = form.locator("[data-box-keys]")
        check("opencode's API keys: offered by name, not ticked", keys.is_visible() == bool(box.opencode) and (not box.opencode or "(openrouter)" in keys.inner_text() and not form.locator("[name=logins]").is_checked()), keys.inner_text())
        page.screenshot(path=f"{OUT}/ct-new-alone.png")
        form.locator("button.primary").click()
        page.locator('.tsec.host[data-host="box"]').wait_for()
        check("its shell opens by itself once it is up", until(lambda: page.evaluate("activeTerm && hostOf(sess(activeTerm)) === 'box'"), 60), host("box"))
        page.wait_for_timeout(1200)
        page.keyboard.type("clear; mkdir -p code && cd code && echo in-$PWD on $(hostname)\n")
        home = host("box")["home"]
        check("ready to type in: a folder made in its home", said(page, f"in-{home}/code on box"))
        page.wait_for_timeout(300)
        page.screenshot(path=f"{OUT}/ct-alone.png")
        _, items = menu(page, "box")
        check("its menu, with no commits to bring", items == ["New shell on box", "New session on box…", "New project on box…", "Shell as root (to install packages)", "Reconnect", "Stop", "Delete container…"], items)
        page.locator(".menu button", has_text="New project on box…").click()
        np = page.locator('form[data-form="new-project"]')
        np.locator("[name=name]").fill("App")
        np.locator("[name=repo]").fill("~/code/app")
        page.keyboard.press("Escape") if page.locator(".fsug:visible").count() else None
        np.locator("button.primary").click()
        line = np.locator("[data-nofolder]")
        line.wait_for()
        check("a folder that isn't there: it offers to make it", f"There is no {home}/code/app on box yet." in line.inner_text(), line.inner_text())
        page.screenshot(path=f"{OUT}/ct-make-folder.png")
        np.locator("[name=repo]").fill("~/code/app2")
        check("another folder typed: the offer goes", line.count() == 0)
        np.locator("button.primary").click()
        line.wait_for()
        line.locator("button").click()
        page.locator("#dlg:not([open])").wait_for(state="attached", timeout=15000)
        check("made, and its project's page opens", until(lambda: [p["repo"] for p in there("box", "projects")] == [f"{home}/code/app2"], 10) and until(lambda: page.evaluate("location.hash").endswith("@box"), 5), there("box", "projects"))
        pick(page, "box", "New session on")
        ns = page.locator('form[data-form="new-session"]')
        ns.wait_for()
        agents = ns.locator("[name=agent] option").evaluate_all("o => o.map(x => x.value)") or ns.locator("[name=agent]").evaluate_all("o => o.map(x => x.value)")
        check("New session there has Claude, and opencode", "claude" in agents and ("opencode" in agents) == bool(box.opencode), agents)
        page.screenshot(path=f"{OUT}/ct-new-session.png")
        page.keyboard.press("Escape")
        pick(page, "box", "Delete container…")
        yes = page.locator('#dlg button[value="yes"]')
        check("Delete: every file in it goes, so it waits for a tick", yes.is_disabled() and "every file in it" in page.locator("#dlg").inner_text() and "clone" not in page.locator("#dlg").inner_text(), page.locator("#dlg").inner_text())
        page.screenshot(path=f"{OUT}/ct-delete-alone.png")
        page.locator("#dlg [name=discard]").check()
        yes.click()
        check("box is gone", until(lambda: not host("box"), 40) and not docker("ps", "-aq", "--filter", "name=^mute-box$"))

        page.goto(U + "/#/projects")
        page.locator(f'#side .trow.proj[data-pid="{pid}"]').click(button="right")
        page.locator(".menu").wait_for()
        page.screenshot(path=f"{OUT}/ct-project-menu.png")
        page.locator(".menu button", has_text="New container…").click()
        form.wait_for()
        until(lambda: "on this computer already" in form.locator("[data-box-hint]").inner_text() or "downloads it" in form.locator("[data-box-hint]").inner_text(), 15)
        until(lambda: "main" in form.locator("[data-wt-hint]").inner_text(), 15)
        hint = form.locator("[data-wt-hint]").inner_text()
        check("and what goes in it, what stays here, and where its commits will go", hint == "main, as last committed here. 1 uncommitted change here stays here. Its commits will come back as main-shop, as main is checked out here.", hint)
        check("the dialog says the folder, and what a name will be", form.locator("[data-box-folder]").inner_text().startswith("A clone of its own of src/shop, at the same path.")
              and form.locator("[name=name]").get_attribute("placeholder") == "shop", form.inner_text())
        check("ready to type a branch", page.evaluate("document.activeElement.name") == "branch")
        page.screenshot(path=f"{OUT}/ct-new.png")
        form.locator("[name=dockerfile]").select_option("Dockerfile")
        check("made from the project's Dockerfile, no image asked", form.locator("[name=image]").is_hidden())
        form.locator("[name=project]").select_option(label="Notes")
        until(lambda: form.locator("[data-box-from]").is_hidden(), 10)
        form.locator("[data-error]:not([hidden])").wait_for()
        check("another project, that is no repo: said, with what makes it one", "git init" in form.locator("[data-error]").inner_text() and form.locator("[name=name]").get_attribute("placeholder") == "notes")
        page.screenshot(path=f"{OUT}/ct-no-repo.png")
        form.locator("[name=project]").select_option(label="Shop")
        until(lambda: form.locator("[data-box-from]").is_visible(), 10)
        check("back: no error left", form.locator("[data-error]").is_hidden())
        form.locator("[name=image]").fill("nothing/like-this:1")
        check("an image not here: it says so", "downloads it first" in form.locator("[data-box-hint]").inner_text())
        form.locator("[name=ports]").fill("http")
        form.locator("[name=image]").fill(IMAGE)
        form.locator("button.primary").click()
        form.locator("[data-error]:not([hidden])").wait_for()
        check("a port that isn't one: said in the dialog, which stays", "http is not a port" in form.locator("[data-error]").inner_text() and form.locator("[name=image]").input_value() == IMAGE)
        form.locator("[name=ports]").fill("")
        form.locator("[name=start]").select_option("claude")
        form.locator("button.primary").click()
        head = page.locator('.tsec.host[data-host="shop"]')
        head.wait_for()
        check("its group is in the Explorer at once, with a container's icon", head.locator(".hbox svg").count() == 1 and not page.locator("#dlg[open]").count())
        page.screenshot(path=f"{OUT}/ct-creating.png")
        check("it comes up", up("shop"), host("shop"))
        page.locator("#side .trow.sess", has_text="Shop").first.wait_for()
        check("Claude's terminal opens by itself", until(lambda: page.evaluate("activeTerm && hostOf(sess(activeTerm)) === 'shop' && sess(activeTerm).agent === 'claude'"), 30), page.evaluate("location.hash"))
        check("with its project and Claude in it", until(lambda: any(s["agent"] == "claude" for s in there("shop")), 30) and len(there("shop", "projects")) == 1)
        page.wait_for_timeout(400)
        page.screenshot(path=f"{OUT}/ct-online.png")

        _, items = menu(page, "shop")
        page.screenshot(path=f"{OUT}/ct-menu.png")
        check("its menu", items == ["New shell on shop", "New session on shop…", "New project on shop…", "Bring its commits over", "Shell as root (to install packages)", "Reconnect", "Stop", "Delete container…"], items)
        page.keyboard.press("Escape")
        pick(page, "shop", "New shell on")
        page.locator(".tslot .xterm-helper-textarea").wait_for(state="attached")
        until(lambda: any(s["agent"] == "" for s in there("shop")), 10)
        page.wait_for_timeout(1200)
        page.keyboard.type("clear; echo $(id -u) in $(hostname) && echo 1 > from-inside && git add . && git commit -qm inside && echo 2 > loose && echo so-$((1+1))\n")
        check("New shell there is in it, as you, in a repo", said(page, f"{os.getuid()} in shop") and said(page, "so-2"))
        check("which isn't the one here", not (shop / "from-inside").exists())
        bring = page.locator('#view [data-act="bring-commits"]')
        check("its project's page has Bring commits over", bring.count() == 1 and page.locator(".phead").evaluate("e => e.scrollWidth <= e.clientWidth"))
        page.screenshot(path=f"{OUT}/ct-bring.png")
        bring.click()
        toast = page.locator("#toast")
        check("brought: how many, onto which branch, and what isn't committed", until(lambda: "1 commit on main-shop. 1 file there is changed and not committed" in toast.inner_text(), 10), toast.inner_text())
        page.screenshot(path=f"{OUT}/ct-brought.png")
        check("they are here, and my folder is as I left it", git(shop, "show", "main-shop:from-inside") == "1" and git(shop, "status", "--porcelain") == "M README.md", git(shop, "status", "--porcelain"))
        pick(page, "shop", "Bring its commits over")
        check("again: nothing new", until(lambda: "no new commits" in toast.inner_text(), 10), toast.inner_text())
        pick(page, "shop", "Shell as root")
        until(lambda: page.evaluate("S.sessions.some(s => !s.host && s.label === 'root @ shop')"), 10)
        page.locator(".tslot .xterm-helper-textarea").wait_for(state="attached")
        page.wait_for_timeout(2500)
        page.keyboard.type("echo user-$(id -u)\n")
        check("Shell as root: a terminal, as root in it", said(page, "user-0"))
        page.screenshot(path=f"{OUT}/ct-root.png")

        pick(page, "shop", "Stop")
        page.locator("#dlg[open]").wait_for()
        text = page.locator("#dlg").inner_text()
        check("Stop says what ends and comes back", "come back when you start it" in text, text)
        page.click('#dlg button[value="yes"]')
        start = page.locator('.hlogin [data-act="host-power"]')
        start.wait_for(timeout=20000)
        page.wait_for_timeout(300)
        page.screenshot(path=f"{OUT}/ct-stopped.png")
        check("stopped: a Start button, and nothing in the status bar", start.inner_text() == "Start" and "stopped" not in page.locator("#status").inner_text(), page.locator("#status").inner_text())
        start.click()
        check("Start: it comes up again, with its sessions", up("shop") and until(lambda: len(there("shop")) == 2, 20), host("shop"))

        page.goto(U + f"/#/project/{pid}")
        login = [not call("GET", f"/api/containers/info?project={pid}")["login"]]
        (box.tmp / "token").unlink()
        login.append(not call("GET", f"/api/containers/info?project={pid}")["login"])
        page.locator('#view [data-act="new-container"]').click()
        form.wait_for()
        until(lambda: form.locator("#wt-branches option").count(), 15)
        form.locator("[name=branch]").fill("try/it")
        check("a new branch: what it starts from", form.locator("[data-wt-hint]").inner_text().startswith("A new branch from HEAD. 1 uncommitted"), form.locator("[data-wt-hint]").inner_text())
        page.screenshot(path=f"{OUT}/ct-new-branch.png")
        check("Claude's login: explained once there is no token, not before", login == [False, True] and form.locator("[data-box-login]").is_visible(), login)
        form.locator("[name=dockerfile]").select_option("Dockerfile")
        form.locator("[name=name]").fill("shop")
        form.locator("button.primary").click()
        form.locator("[data-error]:not([hidden])").wait_for(timeout=20000)
        check("a name taken: said", "already" in form.locator("[data-error]").inner_text(), form.locator("[data-error]").inner_text())
        form.locator("[name=name]").fill("try-it")
        form.locator("[name=start]").select_option("")
        form.locator("button.primary").click()
        page.locator("#dlg:not([open])").wait_for(state="attached", timeout=20000)
        name = "try-it"
        check("created the second time, on that branch", up(name) and host(name)["container"]["branch"] == "try/it" and docker("exec", f"mute-{name}", "git", "-C", str(shop), "branch", "--show-current") == "try/it", host(name))
        check("from the Dockerfile", docker("exec", f"mute-{name}", "ls", "/from-the-dockerfile"))

        page.locator('#side .sidehead [data-act="add-computer"]').click()
        page.locator('form[data-form="add-computer"]').wait_for()
        page.screenshot(path=f"{OUT}/ct-add-computer.png")
        page.locator('form[data-form="add-computer"] [data-act="new-container"]').click()
        check("from Add a computer too", form.is_visible() and not page.locator('form[data-form="add-computer"]').count())
        page.keyboard.press("Escape")
        page.evaluate("openJump()")
        page.locator(".palette input").fill("> container")
        page.wait_for_timeout(200)
        texts = page.locator(".palette li a").all_inner_texts()
        page.screenshot(path=f"{OUT}/ct-jump.png")
        check("the jump list has it", any("New container for Shop…" in x for x in texts) and any("Attach to a container…" in x for x in texts), texts)
        page.locator(".palette li a", has_text="Attach to a container…").click()
        att = page.locator('form[data-form="attach"]')
        att.wait_for()
        until(lambda: att.locator("select").is_enabled(), 15)
        check("Attach lists the one that runs, not mute's own", att.locator(f'option[value="{theirs}"]').count() == 1 and att.locator('option[value^="mute-"]').count() == 0)
        att.locator("select").select_option(theirs)
        att.locator("[name=name]").fill("theirs")
        page.screenshot(path=f"{OUT}/ct-attach.png")
        att.locator("button.primary").click()
        check("attached", up("theirs"), host("theirs"))
        page.locator('.tsec.host[data-host="theirs"]').wait_for()
        until(lambda: page.locator('.tsec.host[data-host="theirs"] .hdot.online').count(), 10)
        _, items = menu(page, "theirs")
        check("its menu has no Stop, and Remove from mute", "Stop" not in items and items[-1] == "Remove from mute…", items)
        page.keyboard.press("Escape")

        page.evaluate("containerDialog()")
        form.wait_for()
        until(lambda: form.locator("[name=image]").get_attribute("placeholder"), 15)
        form.locator("[name=image]").fill("mute-test.invalid/nothing:1")
        form.locator("[name=name]").fill("typo")
        form.locator("button.primary").click()
        again = page.locator('.hlogin [data-act="reconnect-host"][data-host="typo"]')
        again.wait_for(timeout=60000)
        line = page.locator(".hstate.offline", has_text="mute-test.invalid")
        check("one that can't be made: why, Try again and Delete", line.count() == 1 and "was not downloaded" in line.get_attribute("title"), page.locator(".hstate").all_inner_texts())
        page.screenshot(path=f"{OUT}/ct-failed.png")
        page.locator('.hlogin [data-act="remove-host"][data-host="typo"]').click()
        check("nothing to lose in it: Delete is ready", page.locator('#dlg button[value="yes"]').is_enabled())
        page.click('#dlg button[value="yes"]')
        check("Delete takes it away", until(lambda: not host("typo"), 15))

        # As on a Mac, where this mute answers from inside without a token.
        page.evaluate("S.hosts.find(h => h.name === 'shop').container.reach = 'host.docker.internal:1984'; render()")
        warn = page.locator(".hstate.offline", has_text="can open shells")
        check("a container that can use this mute: a warning, and what closes it", warn.count() == 1 and "--token-file" in warn.get_attribute("title"))
        page.locator("#side").screenshot(path=f"{OUT}/ct-reach.png")

        phone = watch(b.new_context(viewport=PHONE, has_touch=True, device_scale_factor=2).new_page())
        phone.goto(U + "/#/projects")
        phone.locator('.tsec.host[data-host="shop"]').wait_for()
        check("phone: the groups fit, with the icon", fits(phone) and phone.locator('.sidehead [data-act="new-container"]').is_visible())
        phone.screenshot(path=f"{OUT}/ct-phone-projects.png")
        phone.goto(U + f"/#/project/{pid}")
        phone.locator('#view [data-act="new-container"]').click()
        pf = phone.locator('form[data-form="container"]')
        pf.wait_for()
        until(lambda: "main" in pf.locator("[data-wt-hint]").inner_text(), 15)
        phone.wait_for_timeout(300)
        check("phone: the dialog fits", fits(phone))
        phone.screenshot(path=f"{OUT}/ct-phone-new.png")
        small = pf.evaluate("f => [...f.querySelectorAll('input:not([type=checkbox]), select')].filter(x => x.offsetParent && parseFloat(getComputedStyle(x).fontSize) < 16).map(x => x.name)")
        check("phone: no field under 16 px", small == [], small)
        phone.keyboard.press("Escape")

        phone.goto(U + f"/#/project/{there('shop', 'projects')[0]['id']}")
        phone.locator('#view [data-act="bring-commits"]').wait_for()
        check("phone: Bring commits over fits", fits(phone))
        phone.screenshot(path=f"{OUT}/ct-phone-box.png")

        dlg, yes = page.locator("#dlg"), page.locator('#dlg button[value="yes"]')
        docker("exec", "-u", str(os.getuid()), "mute-shop", "sh", "-c", f"cd {shop} && git commit -q --allow-empty -m two")
        pick(page, "shop", "Delete container…")
        dlg.locator("[data-left] [name=discard]").wait_for()
        text = dlg.inner_text()
        check("Delete says what only it has, and waits for a tick", "Only it has: 1 commit (main); 1 file changed and not committed." in text and "src/shop here stays as it is" in text and yes.is_disabled(), text)
        page.screenshot(path=f"{OUT}/ct-delete.png")
        dlg.locator('[data-act="bring-commits"]').click()
        check("they can be brought from there", until(lambda: "Only it has: 1 file changed" in dlg.inner_text(), 10) and git(shop, "log", "-1", "--format=%s", "main-shop") == "two" and yes.is_disabled(), dlg.inner_text())
        dlg.locator("[name=discard]").check()
        check("ticked, it can go", yes.is_enabled())
        page.keyboard.press("Escape")
        call("POST", "/api/hosts/shop/power", {"on": False})
        page.locator('.hlogin [data-act="host-power"][data-host="shop"]').wait_for(timeout=20000)
        pick(page, "shop", "Delete container…")
        dlg.locator("[data-left] [name=discard]").wait_for()
        check("stopped, mute can't tell, and says so", "can’t tell" in dlg.inner_text() and yes.is_disabled(), dlg.inner_text())
        page.screenshot(path=f"{OUT}/ct-delete-stopped.png")
        dlg.locator("[name=discard]").check()
        yes.click()
        check("shop is gone", until(lambda: not host("shop"), 40) and not docker("ps", "-aq", "--filter", "name=^mute-shop$"))
        beside = call("POST", "/api/projects", {"host": "try-it", "name": "Tools", "repo": "tools", "mkdir": True})
        page.locator("#side", has_text="Tools").wait_for()
        pick(page, "try-it", "Delete container…")
        dlg.locator("[data-left] [name=discard]").wait_for()
        check("Delete names what else was made in it, and waits for a tick", "Only it has: what is in tools." in dlg.inner_text() and yes.is_disabled(), dlg.inner_text())
        page.keyboard.press("Escape")
        call("DELETE", f"/api/projects/{beside['id']}")
        page.locator("#side", has_text="Tools").wait_for(state="hidden")
        pick(page, "try-it", "Delete container…")
        until(yes.is_enabled, 10)
        check("nothing only there: said, no tick needed", "All its commits are here" in dlg.inner_text(), dlg.inner_text())
        yes.click()
        check("try-it is gone", until(lambda: not host("try-it"), 40) and not docker("ps", "-aq", "--filter", "name=^mute-try-it$"))
        pick(page, "theirs", "Remove from mute…")
        page.locator("#dlg[open]").wait_for()
        check("Remove from mute: says it goes on running", "goes on running" in dlg.inner_text(), dlg.inner_text())
        yes.click()
        check("theirs is gone from here only", until(lambda: not host("theirs"), 40) and docker("ps", "-q", "--filter", f"name=^{theirs}$"))
        check("the folder is as it was", (shop / "README.md").read_text() == "not committed\n" and git(shop, "branch", "--show-current") == "main")
        page.wait_for_timeout(500)
        check("no container left: no headings", page.locator(".tsec.host").count() == 0)
        noisy = [x for x in (box.tmp / "mute.log").read_text().splitlines() if " ERROR " in x or "Traceback" in x]
        check("no error in mute's log", not noisy, noisy[:3])
        b.close()
finally:
    docker("rm", "-f", theirs)
    stopped = sys.exc_info()[1]
    if stopped:
        print(re.sub(r"\s+", " ", str(stopped))[:300])
    box.finish()
    ui.finish()
