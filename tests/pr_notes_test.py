"""A pull request watched by several projects gives one note per change, not one per project
(asked for on 2026-12-16). Against the test server, whose fake gh answers `pr view` for the
made-up repo mute-test/builds from <test dir>/gh-prs/<branch>.json (the newest
/tmp/mute-test.* unless PRS is given):

    tests/test-server &
    python3 tests/pr_notes_test.py [PRS]

Two checkouts on one branch and a sub-project in the first one's folder watch PR #77; a fourth
project watches PR #78. Each project still logs every change in its own "What happened".
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

from common import call

PRS = sys.argv[1] if len(sys.argv) > 1 else max(glob.glob("/tmp/mute-test.*/gh-prs"), key=os.path.getmtime)
failed = []


def check(label, ok, info=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}" + (f"  ({info})" if info and not ok else ""))
    if not ok:
        failed.append(label)


def git(folder, *args):
    subprocess.run(["git", "-C", folder, *args], check=True, capture_output=True)


def repo(name, branch):
    """A folder on `branch` whose origin is the made-up repo."""
    folder = os.path.join(base, name)
    os.mkdir(folder)
    git(folder, "init", "-q", "-b", branch)
    git(folder, "-c", "user.name=mute test", "-c", "user.email=test@example.invalid", "commit", "-q", "--allow-empty", "-m", "start")
    git(folder, "remote", "add", "origin", "https://github.com/mute-test/builds.git")
    return folder


def pr(branch, number, *checks):
    """The branch's pull request, as `gh pr view --json` gives it; checks are (name, verdict)."""
    run = {"pass": ("COMPLETED", "SUCCESS"), "fail": ("COMPLETED", "FAILURE"), "pending": ("IN_PROGRESS", "")}
    with open(os.path.join(PRS, f"{branch}.json"), "w") as f:
        json.dump({"number": number, "title": f"Change {number}", "url": f"https://github.com/mute-test/builds/pull/{number}",
                   "state": "OPEN", "isDraft": False, "reviewDecision": "", "headRefName": branch, "mergedAt": None,
                   "statusCheckRollup": [{"__typename": "CheckRun", "name": n, "status": run[v][0], "conclusion": run[v][1],
                                          "detailsUrl": f"https://github.com/mute-test/builds/actions/runs/{i}", "workflowName": "ci"}
                                         for i, (n, v) in enumerate(checks)]}, f)


def notes(number):
    return [n["title"] for n in call("GET", "/api/state")["notes"] if f"PR #{number}" in n["title"]]


def refresh(*pids):
    for pid in pids:
        call("POST", f"/api/projects/{pid}/refresh")


def logged(pid, text):
    return any(text in e["text"] for e in call("GET", f"/api/projects/{pid}/log"))


base = tempfile.mkdtemp(prefix="mute-prnotes.")
made = []
try:
    one, two, other = repo("one", "shared"), repo("two", "shared"), repo("other", "own")
    pr("shared", 77, ("build", "pending"), ("lint", "pass"))
    pr("own", 78, ("build", "pending"))
    a = call("POST", "/api/projects", {"name": "pr-a", "repo": one})["id"]
    made.append(a)
    b = call("POST", "/api/projects", {"name": "pr-b", "repo": two})["id"]
    made.append(b)
    c = call("POST", "/api/projects", {"name": "pr-c", "repo": one, "parent": a})["id"]
    made.append(c)
    d = call("POST", "/api/projects", {"name": "pr-d", "repo": other})["id"]
    made.append(d)
    watched = [a, b, c]
    refresh(*watched, d)
    views = {p["id"]: p for p in call("GET", "/api/state")["projects"]}
    check("three projects find PR #77", all((views[p].get("gh") or {}).get("number") == 77 for p in watched),
          [(views[p].get("gh") or {}).get("number") for p in watched])
    check("finding it is no note", notes(77) == [], notes(77))

    pr("shared", 77, ("build", "pass"), ("lint", "pass"))
    refresh(*watched)
    check("CI passing is one note, not three", len(notes(77)) == 1 and "CI passed on PR #77 (2 of 2)" in notes(77)[0], notes(77))
    check("each project logs it all the same", all(logged(p, "CI passed on PR #77") for p in watched))
    refresh(*watched)
    check("reading it again says nothing more", len(notes(77)) == 1, notes(77))

    pr("own", 78, ("build", "pass"))
    refresh(d)
    check("another PR's change still gets its note", len(notes(78)) == 1, notes(78))

    # A new push: one project sees it running, then all three see it fail.
    pr("shared", 77, ("build", "pending"), ("lint", "pending"))
    refresh(b)
    pr("shared", 77, ("build", "pass"), ("lint", "fail"))
    refresh(*watched)
    failing = [t for t in notes(77) if "CI failed" in t]
    check("the next push failing is one note too", len(notes(77)) == 2 and len(failing) == 1 and "lint" in failing[0], notes(77))
    check("and each project logs that too", all(logged(p, "CI failed on PR #77: lint") for p in watched))
finally:
    for pid in reversed(made):
        call("DELETE", f"/api/projects/{pid}")
    for branch in ("shared", "own"):
        try:
            os.remove(os.path.join(PRS, f"{branch}.json"))
        except FileNotFoundError:
            pass
    shutil.rmtree(base, ignore_errors=True)

print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
