"""Claude's several questions at once (AskUserQuestion), answered from the API one at a time, with
a real Claude Code (Haiku) in a test-server session:

    python3 tests/questions_live.py

- three questions: a choice; a second click on the same one is refused once the dialog moved on;
  one in its own words; a multiple-choice one (two boxes); the review, then Submit;
- one multiple-choice question alone: its boxes, then Submit, with no review;
- one in a phone's 47 columns, with room for all of it, then with its last options cut off.

Costs a few Haiku calls. Your own settings' hooks are left out (--setting-sources project,local).
"""
import json
import sys
import time

from common import ROOT, call, new_session, screen, sess, wait

failed = []


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra and not ok else ''}")
    if not ok:
        failed.append(label)


def claude(name, prompt, before=""):
    cmd = (before + 'command claude --model haiku --setting-sources project,local --permission-mode default '
           '--settings "$MUTE_HOOKS" ' + json.dumps(prompt + " After I answer, reply with one short sentence "
                                                     "repeating my answers, and do nothing else."))
    sid = new_session(name, cwd=str(ROOT), command=cmd)
    wait(sid, lambda s: s["hooks"], "hooks arrived", 60)
    return sid, wait(sid, lambda s: s["bucket"] == "needs", "the questions", 180)


def answer(sid, **body):
    time.sleep(0.6)  # as a person would: the dialog has drawn
    return call("POST", f"/api/sessions/{sid}/answer", body)


def step_is(sid, n):
    return wait(sid, lambda s: s["need"] and s["need"].get("step") == n, f"step {n}", 20)


def logged(sid, text):
    for _ in range(20):
        if any(e.get("text") == text for e in call("GET", f"/api/sessions/{sid}/log")):
            return True
        time.sleep(0.5)
    return False


made = []
try:
    sid, s = claude("questions-three", "Use the AskUserQuestion tool ONCE, with exactly three questions in that one call: "
                    "1) header 'Colour', question 'Which colour do you prefer?', options Red and Blue; "
                    "2) header 'Pet', question 'Cats or dogs?', options Cats and Dogs; "
                    "3) header 'Fruit', question 'Which fruits do you like?', multiSelect true, options Apples, Pears and Plums.")
    made.append(sid)
    qs = s["need"].get("questions") or []
    check("three questions, the first on screen", len(qs) == 3 and s["need"].get("step") == 0, (len(qs), s["need"].get("step")))
    r = answer(sid, action="option", index=1, step=0)
    check("a choice answers the first, and the prompt is not over", r.get("said") == "Answered: Blue" and r.get("done") is False, r)
    step_is(sid, 1)
    r = answer(sid, action="option", index=0, step=0)
    check("a second click on the first is refused: it moved on", r.get("error") == 409 and "moved on" in r.get("text", ""), r)
    r = answer(sid, action="other", text="Hamsters", step=1)
    check("the second in its own words", r.get("said") == "Answered: Hamsters" and r.get("done") is False, r)
    step_is(sid, 2)
    r = answer(sid, action="options", indices=[0, 2], step=2)
    check("the third: two boxes, then Next", r.get("said") == "Answered: Apples, Plums", r)
    s = step_is(sid, 3)
    review = s["need"].get("review")
    check("then the review, with every answer", review == [["Colour", "Blue"], ["Pet", "Hamsters"], ["Fruit", "Apples, Plums"]], review)
    check("nothing logged as answered before the end", not any(e.get("text", "").startswith("Answered") for e in call("GET", f"/api/sessions/{sid}/log")))
    r = answer(sid, action="submit", step=3)
    check("Submit ends it", r.get("said") == "Sent the answers" and r.get("done") is True, r)
    wait(sid, lambda s: s["state"] in ("done", "working") and s["bucket"] != "needs", "answered", 60)
    check("Claude's own summary of the answers goes to the log", logged(sid, "Answered: Blue; Hamsters; Apples, Plums"),
          [e.get("text") for e in call("GET", f"/api/sessions/{sid}/log")][-4:])
    wait(sid, lambda s: s["state"] == "done", "turn over", 90)
    print("   ", [line for line in screen(sid).splitlines() if line.startswith("⏺")][-1:])

    sid, s = claude("questions-one-multi", "Use the AskUserQuestion tool ONCE, with exactly one question: header 'Fruit', "
                    "question 'Which fruits do you like?', multiSelect true, options Apples, Pears and Plums.")
    made.append(sid)
    check("one multiple-choice question", len(s["need"].get("questions") or []) == 1 and s["need"]["questions"][0].get("multiSelect"))
    r = answer(sid, action="options", indices=[1], step=0)
    check("its box, then Submit: over at once", r.get("said") == "Answered: Pears" and r.get("done") is True, r)
    wait(sid, lambda s: s["bucket"] != "needs", "answered", 60)
    check("logged as answered", logged(sid, "Answered: Pears"))
    wait(sid, lambda s: s["state"] == "done", "turn over", 90)

    # A phone's terminal (2026-12-23): the question wraps, then has no room at all. stty sets the
    # size Claude draws for; nothing resizes a terminal no page shows.
    ask = ("Use the AskUserQuestion tool ONCE, with exactly one question: header 'Email', question 'The daily briefs get lost after "
           "the forwarding step. Which address should the daily brief go to from now on?', options 'Personal' (description 'Deliver "
           "straight to the personal inbox and skip the forwarding step entirely'), 'Work' (description 'Deliver to the work inbox, "
           "which has stricter filtering') and 'Nowhere' (description 'Keep the brief on disk only until the forwarding is fixed').")
    for rows in (36, 11):
        sid, s = claude(f"questions-phone-{rows}", ask, f"stty cols 47 rows {rows}; ")
        made.append(sid)
        time.sleep(0.6)
        shown = "3. Nowhere" in screen(sid)
        check(f"47x{rows}: its last option {'is' if rows == 36 else 'is not'} on screen", shown == (rows == 36), screen(sid)[-500:])
        r = answer(sid, action="option", index=2, step=0)
        check(f"47x{rows}: answered with its last option", r.get("said") == "Answered: Nowhere" and r.get("done") is True, r)
        wait(sid, lambda s: s["bucket"] != "needs", "answered", 60)
        check(f"47x{rows}: Claude took that one", logged(sid, "Answered: Nowhere"), [e.get("text") for e in call("GET", f"/api/sessions/{sid}/log")][-4:])
finally:
    for sid in made:
        if sess(sid):
            call("DELETE", f"/api/sessions/{sid}")

print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
