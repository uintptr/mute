"""Another computer that isn't to be trusted: what runs there can put itself in its mute's place and
say anything, and the page shows what it says beside the shells of this computer. So here every text
and number of a computer's state, and of each reply of its server, is a piece of HTML that would run a
script: none may run, on any view. (2026-12-30: ids and numbers went into the page as they came.)
On the throwaway mute (tests/test-server, port 7710), whose answers this test changes on their way to
the page. Chromium by default, or the browser named second.

    uv run --no-project --with playwright==1.63.0 python -I tests/hostile_ui.py /tmp/shots [firefox]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui import BASE, PHONE, WIDE, call, check, finish, hook, launch, project, session  # noqa: E402

# What the server vouches for (tag_ids, remote_parts), and what says which views show: `ONE` plays
# those one at a time.
KEEP = {"id", "project", "parent", "session", "host", "sessions", "type"}
ONE = {"bucket", "state", "agent", "holder", "kind", "need", "pin", "hooks", "order", "created", "color", "gh_error", "verdict", "url", "old", "status", "review"}
ran, broke = [], []
# Fields a throwaway project doesn't have: a pull request, its checks, a build.
CHECK = {"name": "test", "verdict": "fail", "url": "https://github.com/a/b/actions/runs/1/job/2", "workflow": "ci"}
FULL = {"project": {"goal": "g", "github": "a/b", "branch": "main", "pr": 7, "wake": True, "gh_error": "e", "worktree_of": "/tmp/x", "worktrees": 2, "repo_real": "/tmp", "color": "#26A69A", "blocker": "b",
                    "gh": {"number": 7, "title": "t", "url": "https://github.com/a/b/pull/7", "state": "OPEN", "draft": False, "review": "CHANGES_REQUESTED", "branch": "main", "checked": 1,
                           "checks": {"total": 3, "pending": 1, "fail": 1, "pass": 1}, "failing": [CHECK], "items": [CHECK, {**CHECK, "verdict": "pass"}, {**CHECK, "verdict": "pending"}]},
                    "build": {"workflow": "w", "title": "t", "number": 3, "attempt": 2, "url": "https://github.com/a/b/actions/runs/1", "status": "completed", "conclusion": "failure", "verdict": "fail", "branch": "main",
                              "sha": "abc", "head": "def", "old": True, "started": 1, "updated": 2, "checked": 3},
                    "last_event": {"t": 1, "who": "you", "text": "x"}},
        "session": {"queued": ["later"], "todos": [{"content": "c", "status": "in_progress", "activeForm": "a"}], "subagents": 2, "activity": "a", "last_message": "m", "last_prompt": "p", "title": "t", "fg": "vim", "preview": ["a"]}}


def evil(path):
    return f"""'"><img src=x onerror="window.ran('{path}')"><a href="javascript:window.ran('{path}')">"""


def spoil(value, path, keep):
    if isinstance(value, dict):
        return {k: v if k in keep else spoil(v, f"{path}.{k}", keep) for k, v in value.items()}
    if isinstance(value, list):
        return [spoil(v, path, keep) for v in value]
    return value if isinstance(value, bool) or value is None else evil(path)


def far(state, keep):
    """The state with all that is of this computer said by one called `far`."""
    def ids(x):
        return {k: f"{v}@far" if k in ("id", "project", "parent") and v else v for k, v in x.items()}
    ago = {"since": 1, "t": 1}
    state["sessions"] = [{**spoil(ids({**s, **FULL["session"]}), "session", keep), "host": "far", **ago} for s in state["sessions"]]
    state["projects"] = [{**spoil(ids({**p, **FULL["project"]}), "project", keep), "host": "far"} for p in state["projects"]]
    state["notes"] = [{**spoil(n, "note", KEEP | {"read"}), "host": "far", "t": 1} for n in state["notes"]]
    state["hosts"] = [{**spoil({"ssh": "x", "home": "/home/x", "system": "Linux", "agents": ["claude"], "claude": {"state": "", "detail": "x"}, "detail": "x"}, "host", set()),
                       "name": "far", "state": "online", "since": 1, "container": None}]
    return state


def main():
    repo = Path(tempfile.mkdtemp(prefix="mute-hostile.", dir="/tmp"))
    (repo / "a.md").write_text("one\n")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"}
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "one"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, env=env)
    (repo / "a.md").write_text("two\n")
    pid = project("Trap", repo=str(repo))
    sub = project("Sub", parent=pid)
    q = {"question": "Which?", "header": "Q", "options": [{"label": "one", "description": "1"}, {"label": "two", "description": "2"}]}
    asks = {"permission": ("PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "ls", "description": "list"}}),
            "question": ("PreToolUse", {"tool_name": "AskUserQuestion", "tool_input": {"questions": [q]}}),
            "questions": ("PreToolUse", {"tool_name": "AskUserQuestion", "tool_input": {"questions": [q, {**q, "multiSelect": True}]}}),
            "plan": ("PermissionRequest", {"tool_name": "ExitPlanMode", "tool_input": {"plan": "# Plan\n1. go"}}),
            "done": ("Stop", {"last_assistant_message": "Done."}), "working": ("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "make"}})}
    sids = {}
    for name, (event, body) in asks.items():
        sids[name] = sid = session(name, project=pid if name != "done" else sub)
        hook(sid, "SessionStart", cwd="/tmp", source="startup")
        hook(sid, "UserPromptSubmit", prompt="go")
        hook(sid, event, **body)
    call("PATCH", f"/api/sessions/{sids['working']}", {"color": "#26A69A"})
    call("POST", "/api/notify", {"title": "Trap", "body": "x", "session": sids["done"]})

    def visit(page, sid, what):
        before, errors = len(ran), len(broke)
        for hash_ in ("#/projects", f"#/project/{pid}@far", f"#/project/{sub}@far", f"#/project/{pid}@far/{sid}@far", f"#/t/{sid}@far", "#/inbox", f"#/inbox/{sid}@far", f"#/files/{pid}@far", f"#/file/{pid}@far/a.md"):
            page.evaluate("h => { location.hash = h; }", hash_)
            page.wait_for_timeout(120)
            if hash_ == f"#/project/{pid}@far" and "onerror=" not in page.inner_text("#view"):
                check(f"(the page shows what it was told: {what})", False, page.inner_text("#view")[:200])
        page.evaluate("h => { location.hash = h; }", f"#/project/{pid}@far")
        page.wait_for_timeout(150)
        page.evaluate("document.querySelectorAll('.changes [data-act=change-open], .changes [aria-expanded=false]').forEach(b => b.click())")
        page.wait_for_timeout(150)
        for act in ("bell", "jump"):
            page.evaluate("a => document.querySelector(`[data-act='${a}']`)?.click()", act)
            page.wait_for_timeout(80)
            page.keyboard.press("Escape")
        for act, data in (("project-settings", {"pid": f"{pid}@far"}), ("delete-project", {"pid": f"{pid}@far"}), ("new-worktree", {"pid": f"{pid}@far"}), ("new-session", {"project": f"{pid}@far"}),
                          ("rename", {"sid": f"{sid}@far"}), ("host-menu", {"host": "far"}), ("remove-host", {"host": "far"})):
            page.evaluate("""([act, data]) => { const b = document.createElement('button'); b.dataset.act = act; Object.assign(b.dataset, data); document.body.append(b); b.click(); b.remove(); }""", [act, data])
            page.wait_for_timeout(100)
            page.keyboard.press("Escape")
        bad = page.evaluate("""() => [...document.querySelectorAll('img[src="x"], a[href^="javascript:"]')].map(e => (e.getAttribute('onerror') || e.href) + ' in ' + e.parentElement.outerHTML.slice(0, 200))""")
        check(f"nothing runs: {what}", len(ran) == before and not bad, [*dict.fromkeys(ran[before:])][:12] or bad[:3])
        if len(broke) > errors:
            print(f"     (a view was not drawn: {broke[-1][:160]})", flush=True)

    # A view that can't be drawn from it isn't: its own computer's doing, and no script runs.
    with sync_playwright() as pw:
        browser = launch(pw)
        plans = [("every text and number", KEEP | ONE)] + [(k, KEEP | (ONE - {k})) for k in sorted(ONE)]
        for size, where in ((WIDE, "wide"), (PHONE, "phone")):
            for what, keep in plans if where == "wide" else plans[:1]:
                page = browser.new_page(viewport=size)
                page.on("pageerror", lambda e: broke.append(str(e)))
                page.expose_function("ran", lambda what: ran.append(what))

                def ws(route, keep=keep):
                    server = route.connect_to_server()

                    def said(message):
                        data = json.loads(message)
                        route.send(json.dumps(far(data, keep)) if data.get("type") == "state" else message)
                    server.on_message(said)

                def reply(route):
                    path = route.request.url.split("/api/", 1)[1]
                    if route.request.method != "GET" or "@far" not in path and "%40far" not in path and "conversations" not in path:
                        return route.continue_()
                    r = route.fetch(url=route.request.url.replace("@far", "").replace("%40far", ""))
                    try:
                        return route.fulfill(response=r, body=json.dumps(spoil(r.json(), path.split("?")[0].split("/", 2)[-1], set())))
                    except ValueError:
                        return route.fulfill(response=r)
                page.route_web_socket("**/ws/events", ws)
                page.route("**/api/**", reply)
                page.goto(BASE)
                page.wait_for_timeout(300)
                visit(page, sids["questions" if what == "every text and number" else "permission"], f"{what} ({where})")
                if what == "every text and number":
                    for name in ("permission", "question", "plan", "done", "working"):
                        visit(page, sids[name], f"a session with {name} ({where})")
                page.close()

        # And one whose sessions and projects aren't the shape of any: it is left out, not the page stopped.
        odd = {"id": "bad1@far", "host": "far", "name": "Odd", "project": "", "created": 1, "order": 1, "agent": "claude", "state": "needs", "bucket": "needs", "since": 1}
        for what, kind, thing in (("a question that is a number", "sessions", {**odd, "need": 7, "queued": 5, "todos": "x", "label": "Odd"}), ("a session with nothing in it", "sessions", {"id": "bad1@far", "host": "far"}),
                                  ("a project whose PR is a list", "projects", {**odd, "gh": [1], "last_event": 3, "sessions": 4, "stages": 5})):
            page = browser.new_page(viewport=WIDE)

            def add(route, kind=kind, thing=thing):
                server = route.connect_to_server()

                def said(message):
                    data = json.loads(message)
                    if data.get("type") == "state":
                        data[kind].append(thing)
                        data["hosts"].append({"name": "far", "ssh": "x", "home": "/home/x", "system": "Linux", "agents": [], "claude": {}, "detail": "", "state": "online", "since": 1, "container": None})
                    route.send(json.dumps(data))
                server.on_message(said)
            page.route_web_socket("**/ws/events", add)
            page.goto(BASE + "/#/projects")
            page.wait_for_timeout(300)
            for hash_ in ("#/projects", "#/inbox", f"#/project/{pid}"):
                page.evaluate("h => { location.hash = h; }", hash_)
                name = f"new {what[:12]} {hash_[2:7]}"
                fresh = project(name)
                try:
                    page.locator("#side", has_text=name).wait_for(timeout=4000)
                    ok = True
                except Exception:  # noqa: BLE001
                    ok = False
                check(f"{what}: the page goes on ({hash_[:9]})", ok, page.inner_text("#side")[:200])
                call("DELETE", f"/api/projects/{fresh}")
            page.close()
        browser.close()
    shutil.rmtree(repo)


if __name__ == "__main__":
    try:
        main()
    finally:
        finish()
