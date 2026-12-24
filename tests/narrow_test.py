"""Claude's question answered from the page when its terminal is a phone's size. On 2026-12-23 nearly
every answer from the user's phone was refused ("The question is not on screen"): Claude 2.1.357 draws a
bar before each line of a question, which came in the middle of its text once it wrapped, and on a
short screen the question scrolls away and leaves its options. The screens here are Claude's own,
copied at 47 columns, printed by cat, which shows the keys an answer sends. No Claude needed.

    python3 tests/narrow_test.py        # the throwaway mute (tests/test-server, port 7710)
"""
import os
import sys
import tempfile
import time

from common import call, hook, new_session, screen, sess

LONG = "The daily briefs get lost after the forwarding step. Which address should the daily brief go to from now on?"
EMAIL = {"question": LONG, "header": "Email", "multiSelect": False, "options": [
    {"label": "Personal inbox"}, {"label": "Work inbox"}, {"label": "Both of them, one copy to each of the two inboxes"}, {"label": "None for now"}]}
COLOUR = {"question": "Which colour do you like best for the sidebar of the page?", "header": "Colour", "multiSelect": False,
          "options": [{"label": "Red"}, {"label": "Blue"}]}
SURE = {"question": "Are you quite sure about that colour for the sidebar?", "header": "Sure", "multiSelect": False,
        "options": [{"label": "Red"}, {"label": "Blue"}]}

RULE = "─" * 47
TEXT = """\
  Ask · Email

  │ The daily briefs get lost after the
  │ forwarding step. Which address should the
  │ daily brief go to from now on?
"""
OPTIONS = """\
  ❯ 1. Personal inbox
       Deliver straight to the personal inbox
    2. Work inbox
       Deliver to the work inbox
    3. Both of them, one copy to each of the
       two inboxes
       So that a lost one is noticed
    4. None for now
    5. Type something else
"""
FOOT = "\n  enter to select · esc to cancel\n"
CUT = """\
  │ daily brief go to from now on?
  ❯ 1. Personal inbox
       Deliver straight to the personal inbox
  ↓ 2. Work inbox
       Deliver to the work inbox
 ↑ 5 more lines · +3 more options
  enter to select · esc to cancel
"""
TWO = """\
  ❯ 1. Red
    2. Blue
    3. Type something else
 ↑ 4 more lines
  enter to select · esc to cancel
"""

failed = []


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra != '' and not ok else ''}", flush=True)
    if not ok:
        failed.append(label)


def until(fn, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


made = []


def asked(name, shown, questions):
    """A session whose screen is `shown`, whose Claude asked `questions`; the keys sent show after it."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(shown + "KEYS:")
    # -icanon: a key reaches cat without Enter, as in a dialog. cat may be an alias (bat).
    sid = new_session(name, command=f"clear; stty -icanon -echo; command cat {f.name}; command cat -v")
    made.append(sid)
    until(lambda: any(line.startswith("KEYS:") for line in screen(sid).splitlines()) and sess(sid).get("fg") == "cat")
    os.unlink(f.name)
    hook(sid, {"hook_event_name": "SessionStart", "source": "startup"})
    hook(sid, {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": {"questions": questions}})
    return sid


def answer(sid, **body):
    return call("POST", f"/api/sessions/{sid}/answer", body)


def got(sid, keys):
    return until(lambda: any(line == f"KEYS:{keys}" for line in screen(sid).splitlines()), 3)


try:
    sid = asked("narrow-whole", RULE + "\n" + TEXT + OPTIONS + FOOT, [EMAIL])
    r = answer(sid, action="option", index=1, step=0)
    check("a wrapped question, a bar before each line: answered", r.get("said") == "Answered: Work inbox", r)
    check("…with its key", got(sid, "2"), screen(sid)[-80:])

    sid = asked("narrow-scrolled", OPTIONS + " ↑ 6 more lines" + FOOT, [EMAIL])
    r = answer(sid, action="option", index=2, step=0)
    check("its text scrolled away, its options left (one wrapped): answered", str(r.get("said")).startswith("Answered: Both of them"), r)
    check("…with its key", got(sid, "3"), screen(sid)[-80:])

    sid = asked("narrow-cut", CUT, [EMAIL])
    r = answer(sid, action="option", index=3, step=0)
    check("only two options on screen: another one can be picked", r.get("said") == "Answered: None for now", r)
    check("…with its key", got(sid, "4"), screen(sid)[-80:])

    sid = asked("narrow-other", OPTIONS + " ↑ 8 more lines" + FOOT, [COLOUR])
    r = answer(sid, action="option", index=1, step=0)
    check("another question's options: refused, no key sent", r.get("error") == 409 and got(sid, ""), r)

    sid = asked("narrow-twins", TWO, [COLOUR, SURE])
    r = answer(sid, action="option", index=1, step=0)
    check("two questions with the same options, no text to tell which: refused", r.get("error") == 409 and got(sid, ""), r)

    sid = asked("narrow-gone", "Pick one:\n  1. Red\n  2. Blue\n", [COLOUR])
    r = answer(sid, action="option", index=1, step=0)
    check("a list in the conversation, no dialog: refused", r.get("error") == 409 and got(sid, ""), r)
finally:
    for sid in made:
        call("DELETE", f"/api/sessions/{sid}")

print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
