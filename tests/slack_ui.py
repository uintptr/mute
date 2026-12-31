"""The Slack plugin's page parts, on the throwaway mute (tests/test-server, port 7710), whose
[plugins.slack] runs tests/fake/slackntfy.py: made-up conversations, nothing reaches Slack.
A live message is a .json file dropped in the test server's slack-inbox folder (the newest
/tmp/mute-test.*/slack-inbox unless INBOX is given). Desktop and phone; screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/slack_ui.py /tmp/slack-shots [INBOX] [firefox]
"""
import atexit
import glob
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

U = "http://127.0.0.1:7710"
OUT = sys.argv[1]
args = sys.argv[2:]
BROWSER = "firefox" if "firefox" in args else "chromium"
args = [a for a in args if a != "firefox"]
INBOX = args[0] if args else max(glob.glob("/tmp/mute-test.*/slack-inbox"), key=os.path.getmtime)
os.makedirs(OUT, exist_ok=True)
fails = 0
RUN = os.urandom(3).hex()  # in the texts dropped, so a second run does not find the first one's


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra else ""))


n_drop = 0


def drop(**msg):
    """A message arriving live from the fake Slack."""
    global n_drop
    n_drop += 1
    tmp = f"{INBOX}/.{n_drop}.tmp"
    with open(tmp, "w") as f:
        json.dump(msg, f)
    os.rename(tmp, f"{INBOX}/{n_drop:03d}.json")


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))[-1]
    return pw.chromium.launch(executable_path=exe)


def held():
    """What the server holds now: the test can run again on the same test server."""
    with urllib.request.urlopen(f"{U}/api/plugins/slack") as r:
        return json.load(r)["messages"]


def name(m):
    if m["kind"] == "im":
        return m["where"].lstrip("@")
    if m["kind"] == "mpim":
        return ", ".join(m["where"].removeprefix("mpdm-").rsplit("-", 1)[0].split("--"))
    return m["where"].lstrip("#")


MARKS = os.path.join(os.path.dirname(INBOX), "slack-marks.jsonl")  # each conversations.mark the fake took


def marks():
    try:
        with open(MARKS) as f:
            return [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        return []


def marked(n, want):
    """Waits for the marks after the first n to be `want`, and gives them."""
    for _ in range(50):
        if len(marks()) >= n + len(want):
            break
        time.sleep(0.1)
    time.sleep(0.3)  # one too many would come right after
    return marks()[n:]


def focus(page, on):
    """Whether the browser's window has the focus, which Playwright always says it has."""
    page.evaluate("on => { document.hasFocus = () => on; if (on) window.dispatchEvent(new Event('focus')); }", on)


def post(path, body):
    req = urllib.request.Request(U + path, method="POST", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def arrived(text):
    """Waits until the server holds the message with this text, and gives it."""
    for _ in range(80):
        m = next((m for m in held() if text in m["text"]), None)
        if m:
            return m
        time.sleep(0.1)
    raise AssertionError(f"never arrived: {text}")


def newest(cid):
    return max((m for m in held() if m["cid"] == cid), key=lambda m: m["t"])["ts"]


def badge(page, sel):
    b = page.locator(sel)
    return "" if b.count() == 0 or b.first.is_hidden() else b.first.inner_text()


# What has been seen is mute's server's (2026-12-19), not the browser's: start from none, as a
# first look would.
urllib.request.urlopen(urllib.request.Request(U + "/api/prefs", method="PATCH", headers={"Content-Type": "application/json"},
                                              data=json.dumps({"slack.seen": None, "slack.pingsOnly": None}).encode())).read()


def reset_side():
    """The side panel's view, width and hidden state are the server's (2026-12-19), shared by
    every test on the test server: put them back, so a test after this one finds the Explorer."""
    urllib.request.urlopen(urllib.request.Request(U + "/api/prefs", method="PATCH", headers={"Content-Type": "application/json"},
                                                  data=json.dumps({"side": None, "sideHidden": None, "sideWidth": None}).encode())).read()


reset_side()
atexit.register(reset_side)  # crashed too

with sync_playwright() as pw:
    br = launch(pw)

    # ---- desktop
    ctx = br.new_context(viewport={"width": 1500, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    # The thread the fake does not have answers 502 on purpose, and the browser says so.
    page.on("console", lambda m: m.type == "error" and "502" not in m.text and errors.append(m.text))
    page.goto(U + "/#/inbox")
    b = page.locator('#activity [data-side="slack"]')
    b.wait_for(timeout=5000)
    sides = page.evaluate("() => [...document.querySelectorAll('#activity [data-side]')].map(b => b.dataset.side).join(',')")
    check("activity button added after the VMs", sides == "explorer,files,vms,slack", sides)
    page.wait_for_timeout(1500)
    check("what was there before the first look is not new: no badge", badge(page, '#activity [data-side="slack"] [data-badge]') == "")

    b.click()
    page.wait_for_selector(".slack-side .slrow:not(.all)", timeout=10000)
    msgs = held()
    count = lambda cid: sum(m["cid"] == cid for m in msgs)
    latest = {}
    for m in sorted(msgs, key=lambda m: m["t"]):
        latest[m["cid"]] = m
    want = [name(m) for m in sorted(latest.values(), key=lambda m: -m["t"])]
    names = page.locator(".slack-side .slrow:not(.all) .nm").all_inner_texts()
    check("side panel: conversations, latest first", names == want and len(names) == 4, names)
    check("button is on", b.get_attribute("aria-pressed") == "true")
    page.goto(U + "/#/slack")
    page.wait_for_selector(".page.slack.feed .slmsg", timeout=5000)
    feed = page.locator(".slfeed")
    check(f"{len(msgs)} messages", page.locator(".slfeed > .slmsg").count() == len(msgs), page.locator(".slfeed > .slmsg").count())
    check("a conversation heading where the feed moves to another", page.locator(".slfeed .slconv").count() >= 5, page.locator(".slfeed .slconv").count())
    check("a day separator", page.locator(".slfeed .slday").count() >= 1)
    link = page.locator('.sltext a[href="https://github.com/example/sensor/pull/42"]')
    check("a link shows its label and opens in a new tab", link.count() == 1 and link.inner_text() == "PR #42" and link.get_attribute("target") == "_blank")
    check("inline code", page.locator(".sltext code", has_text="collector.rs").count() == 1)
    check("a bold link is a bold link", page.locator('.sltext b a[href="https://ci.example.com/run/7"]', has_text="nightly arm64").count() == 1)
    check("a link in code is its text", page.locator(".sltext code", has_text="build-3.example.com").inner_text() == "build-3.example.com")
    check("a code block, its entities decoded", page.locator(".slcode", has_text="queue full (4096 < 8192)").count() == 1)
    check("bold", "arm64" in page.locator(".sltext b").all_inner_texts())
    check("italic, with a snake_case word left alone", page.locator(".sltext i", has_text="pids").count() == 1)
    check("strike", page.locator(".sltext s", has_text="old").count() == 1)
    check(":tada: is an emoji", "🎉" in feed.inner_text())
    check("&amp; is &", "Lunch at noon? & who drives" in feed.inner_text())
    check("a file is named", page.locator(".slfile", has_text="installer-log.png").count() == 1)
    check("@mention resolved", "@Sam Tester can you check" in feed.inner_text())
    tags = page.locator(".sltag.ping").all_inner_texts()
    pings = sorted(m["ping"] for m in msgs if m["ping"])
    check("ping tags as slackntfy decided them", sorted(tags) == pings and "mention" in tags and "dm" in tags, tags)
    check("a bot is marked", page.locator(".slmsg", has_text="deploy-bot").locator(".sltag", has_text="bot").count() == 1)
    check("a reply far from its parent names it", page.locator(".slctx", has_text="Alice Doe: Why does the Windows sensor").count() == 1)
    check("replies right under their parent are behind a bar, without naming it again",
          page.locator(".slmsg.inthread").count() == 2 and page.locator(".slmsg.inthread .slctx").count() == 0, page.locator(".slmsg.inthread").count())
    check("a parent says how many replies", page.locator(".slreplies", has_text="2 replies").count() == 1)
    check("each message opens in Slack", page.locator(".slfeed > .slmsg > .slacts > .slopen").count() == len(msgs))
    check("and has a button to copy its link", page.locator(".slfeed > .slmsg > .slacts > .slcopy").count() == len(msgs))
    check("both out of sight until hovered", not page.locator(".slfeed > .slmsg .slcopy").first.is_visible())
    page.evaluate("() => { window.copied = []; navigator.clipboard.writeText = t => { window.copied.push(t); return Promise.resolve(); }; }")
    first = page.locator(".slfeed > .slmsg").first
    first.hover()
    first.locator(".slcopy").click()
    page.wait_for_timeout(200)
    check("copy puts the message's link in the clipboard",
          page.evaluate("window.copied") == [first.locator(".slopen").get_attribute("href")] and "Link copied" in page.inner_text("#toast"),
          (page.evaluate("window.copied"), page.inner_text("#toast")))
    check("status bar says live", "Slack: live" in page.inner_text("#status"), page.inner_text("#status"))
    page.screenshot(path=f"{OUT}/desk-feed.png")

    # threads
    page.locator(".slreplies", has_text="2 replies").click()
    page.wait_for_selector(".slthread .slmsg", timeout=5000)
    parent = next(m["ts"] for m in msgs if m["replies"] == 2)
    n = 1 + sum(m["thread"] == parent for m in msgs)  # more than 3 when this runs again on the same server
    check(f"the thread opens under the parent, with its {n} messages", n >= 3 and page.locator(".slthread .slmsg").count() == n, page.locator(".slthread .slmsg").count())
    page.screenshot(path=f"{OUT}/desk-thread.png")
    page.locator(".slthread .slthead button").click()
    page.wait_for_timeout(200)
    check("and closes", page.locator(".slthread").count() == 0)
    page.locator(".slctx", has_text="Why does the Windows sensor").click()
    page.wait_for_selector(".slthread .slbad", timeout=5000)
    check("a thread Slack does not give says why", "thread_not_found" in page.inner_text(".slthread"))
    page.locator(".slthread .slthead button").click()

    # For me only
    page.locator('[data-act="slack-pings"]').click()
    page.wait_for_timeout(200)
    check(f"For me only: the {len(pings)} pings", page.locator(".slfeed > .slmsg").count() == len(pings), page.locator(".slfeed > .slmsg").count())
    page.reload()
    page.wait_for_selector(".page.slack.feed .slmsg", timeout=5000)
    check("kept after a reload", page.locator(".slfeed > .slmsg").count() == len(pings))
    page.locator('[data-act="slack-pings"]').click()
    page.wait_for_timeout(200)
    check("and back to everything", page.locator(".slfeed > .slmsg").count() == len(msgs))

    # one conversation
    page.locator(".slack-side .slrow", has_text="ops").click()
    page.wait_for_function("location.hash === '#/slack/C0OPS00001'", timeout=3000)
    page.wait_for_timeout(300)
    ops = count("C0OPS00001")
    check(f"a conversation: its {ops} messages", page.locator(".slfeed > .slmsg").count() == ops)
    check("no conversation headings in it", page.locator(".slfeed .slconv").count() == 0)
    check("Open in Slack", page.locator('.pagehead a[href="https://fake.slack.com/archives/C0OPS00001"]').count() == 1)
    check("its row is selected", "sel" in page.locator(".slack-side .slrow", has_text="ops").get_attribute("class"))

    # live: a DM while #ops is open
    drop(cid="D0ALICE001", user="UALICE0001", text="Are you there? <@UME0000001>")
    page.wait_for_function("() => { const b = document.querySelector('#activity [data-side=\"slack\"] [data-badge]'); return b && !b.hidden && b.textContent === '1'; }", timeout=8000)
    check("a live DM: the activity badge says 1", True)
    row = page.locator(".slack-side .slrow", has_text="Alice Doe")
    check("its conversation goes to the top, bold, with a badge", page.locator(".slack-side .slrow:not(.all) .nm").first.inner_text() == "Alice Doe"
          and "fresh" in row.get_attribute("class") and row.locator(".badge").inner_text() == "1")
    check("the status bar counts it", "1 new for you" in page.inner_text("#status"), page.inner_text("#status"))
    page.screenshot(path=f"{OUT}/desk-live.png")
    drop(cid="C0OPS00001", user="UCAROL0001", text=f"Never mind, it recovered ({RUN}).")
    page.wait_for_selector(f".slfeed > .slmsg >> text=Never mind, it recovered ({RUN}).", timeout=8000)
    check("a live message in the open conversation shows in it", page.locator(".slfeed > .slmsg").count() == ops + 1)
    page.wait_for_timeout(500)
    check("and is not new: it is on screen", "fresh" not in page.locator(".slack-side .slrow", has_text="ops").get_attribute("class"))
    # Opening a conversation reads it in Slack too (the fake logs each marker it moves)
    n0 = len(marks())
    row.click()
    page.wait_for_function("location.hash === '#/slack/D0ALICE001'", timeout=3000)
    got = marked(n0, [1])
    check("opening the DM reads it in Slack, up to its newest message", got == [{"cid": "D0ALICE001", "ts": newest("D0ALICE001")}], got)
    check("without a word", "in Slack" not in page.inner_text("#toast"), page.inner_text("#toast"))
    check("new marks stay on its messages", page.locator(".slfeed > .slmsg.new").count() == 1)
    check("but the badge goes", badge(page, '#activity [data-side="slack"] [data-badge]') == "")
    n0 = len(marks())
    drop(cid="D0ALICE001", user="UALICE0001", text=f"While you look ({RUN})")
    arrived(f"While you look ({RUN})")
    got = marked(n0, [1])
    check("so is what comes while it is on screen", got == [{"cid": "D0ALICE001", "ts": newest("D0ALICE001")}], got)
    focus(page, False)
    n0 = len(marks())
    drop(cid="D0ALICE001", user="UALICE0001", text=f"While you are away ({RUN})")
    page.wait_for_selector(f".slfeed .slmsg >> text=While you are away ({RUN})", timeout=8000)
    page.wait_for_timeout(1000)
    check("but not while the window has no focus: nobody saw it", marks()[n0:] == [], marks()[n0:])
    focus(page, True)
    got = marked(n0, [1])
    check("until it has it again", got == [{"cid": "D0ALICE001", "ts": newest("D0ALICE001")}], got)

    # Mark read: the button, on a message Slack was not told of
    focus(page, False)
    drop(cid="D0ALICE001", user="UALICE0001", text=f"Mark me ({RUN})")
    page.wait_for_selector(f".slfeed .slmsg >> text=Mark me ({RUN})", timeout=8000)
    n0 = len(marks())
    page.locator('.pagehead [data-act="slack-mark"]').click()
    page.wait_for_function("document.querySelector('#toast').textContent.includes('in Slack')", timeout=8000)
    got = marks()[n0:]
    check("Mark read: Slack's marker goes to the conversation's newest message", got == [{"cid": "D0ALICE001", "ts": newest("D0ALICE001")}], got)
    check("and the toast says so", "Marked read in Slack" in page.inner_text("#toast"), page.inner_text("#toast"))
    check("and the page's new marks go", page.locator(".slfeed > .slmsg.new").count() == 0)
    page.locator('.pagehead [data-act="slack-mark"]').click()
    page.wait_for_function("document.querySelector('#toast').textContent.includes('Already read')", timeout=8000)
    check("again: already read, and nothing asked of Slack", len(marks()) == n0 + 1)
    focus(page, True)
    # Only up to what the page had: a message after its seq stays unread, and so does a reply in a
    # thread, which has a marker of its own in Slack.
    drop(cid="C0SENSOR01", user="UBOB000001", thread_ts=parent, text=f"A reply seen ({RUN}).")
    reply = arrived(f"A reply seen ({RUN}).")
    drop(cid="C0SENSOR01", user="UBOB000001", text=f"Seen by the page ({RUN}).")
    a = arrived(f"Seen by the page ({RUN}).")
    drop(cid="C0SENSOR01", user="UBOB000001", thread_ts=parent, text=f"A reply after ({RUN}).")
    late = arrived(f"A reply after ({RUN}).")
    drop(cid="C0SENSOR01", user="UBOB000001", text=f"After the page ({RUN}).")
    b = arrived(f"After the page ({RUN}).")
    n0 = len(marks())
    r = post("/api/plugins/slack/mark", {"cid": "C0SENSOR01", "seq": a["seq"]})
    check("a message newer than what the page had shown stays unread", r["marked"] == 1 and marks()[n0:n0 + 1] == [{"cid": "C0SENSOR01", "ts": a["ts"]}], (r, marks()[n0:]))
    check("its thread is read up to the last reply shown, though ten busier ones come first",
          r["threads"] == 1 and marks()[n0 + 1:] == [{"cid": "C0SENSOR01", "thread": parent, "ts": reply["ts"]}], (r, marks()[n0 + 1:]))
    n0 = len(marks())
    r = post("/api/plugins/slack/mark", {"cid": "C0SENSOR01", "seq": b["seq"]})
    check("and both are marked once the page has them", marks()[n0:] == [{"cid": "C0SENSOR01", "ts": b["ts"]}, {"cid": "C0SENSOR01", "thread": parent, "ts": late["ts"]}], (r, marks()[n0:]))
    n0 = len(marks())
    r = post("/api/plugins/slack/mark", {"cid": "C0SENSOR01", "seq": b["seq"]})
    check("again: nothing asked of Slack", marks()[n0:] == [] and r["already"] == 1 and r["threads"] == 0 and r["failed"] == [], r)
    drop(cid="D0ALICE001", user="UALICE0001", thread_ts=next(m["ts"] for m in held() if m["cid"] == "D0ALICE001"), text=f"Not followed ({RUN})")
    c = arrived(f"Not followed ({RUN})")
    r = post("/api/plugins/slack/mark", {"cid": "D0ALICE001", "seq": c["seq"]})
    check("a thread you do not follow is left alone", r["threads"] == 0 and r["failed"] == [] and not any(m.get("thread") and m["cid"] == "D0ALICE001" for m in marks()), r)

    # Scrolled up, what arrives below is out of sight: not read until it is scrolled to.
    page.set_viewport_size({"width": 1500, "height": 420})
    page.goto(U + "/#/slack/C0SENSOR01")
    page.wait_for_selector(".slfeed > .slmsg", timeout=5000)
    page.wait_for_timeout(600)
    scroll = lambda to: page.evaluate("to => { const el = document.querySelector('#view .page.slack.feed'); el.scrollTop = to < 0 ? el.scrollHeight : to; }", to)
    scroll(0)
    page.wait_for_timeout(300)
    n0 = len(marks())
    drop(cid="C0SENSOR01", user="UBOB000001", text=f"Below the fold ({RUN})")
    page.wait_for_selector(f".slfeed .slmsg >> text=Below the fold ({RUN})", state="attached", timeout=8000)
    page.wait_for_timeout(1000)
    check("scrolled up: what arrives below is not read in Slack", marks()[n0:] == [], marks()[n0:])
    scroll(-1)
    got = marked(n0, [1])
    check("until it is scrolled to", got == [{"cid": "C0SENSOR01", "ts": newest("C0SENSOR01")}], got)
    page.set_viewport_size({"width": 1500, "height": 900})

    # Slack refuses: said once, not at each message.
    page.route("**/api/plugins/slack/mark", lambda r: r.fulfill(status=502, body="Slack did not take the read markers: 502"))
    page.evaluate("() => { window.toasts = 0; new MutationObserver(() => { if (document.querySelector('#toast').textContent.includes('Not marked read')) window.toasts++; }).observe(document.querySelector('#toast'), { childList: true, characterData: true, subtree: true }); }")
    for n in (1, 2):
        drop(cid="C0SENSOR01", user="UBOB000001", text=f"Refused {n} ({RUN})")
        page.wait_for_selector(f".slfeed .slmsg >> text=Refused {n} ({RUN})", timeout=8000)
        page.wait_for_timeout(700)
    check("Slack refusing is said, once", page.evaluate("window.toasts") == 1 and "Not marked read in Slack" in page.inner_text("#toast"),
          (page.evaluate("window.toasts"), page.inner_text("#toast")))
    page.unroute("**/api/plugins/slack/mark")
    # The row's button, on hover
    page.goto(U + "/#/slack/C0OPS00001")
    page.wait_for_selector(".slfeed > .slmsg", timeout=5000)
    drop(cid="D0ALICE001", user="UALICE0001", text=f"One more thing ({RUN})")
    arrived(f"One more thing ({RUN})")
    item = page.locator(".slack-side .slitem", has_text="Alice Doe")
    page.wait_for_selector(f".slack-side .slrow.fresh .gist >> text=One more thing ({RUN})", timeout=8000)
    check("a row's Mark read is out of sight until hovered", not item.locator(".slmark").is_visible())
    item.hover()
    check("and shows on hover", item.locator(".slmark").is_visible())
    page.screenshot(path=f"{OUT}/desk-mark-hover.png")
    n1 = len(marks())
    item.locator(".slmark").click()
    page.wait_for_function("() => ![...document.querySelectorAll('.slack-side .slrow.fresh .nm')].some(e => e.textContent === 'Alice Doe')", timeout=8000)
    check("the row's button marks that conversation read in Slack, and its badge goes",
          marks()[n1:] == [{"cid": "D0ALICE001", "ts": newest("D0ALICE001")}], marks()[n1:])
    # Mark all read: forward only, and a conversation whose marker Slack does not give is left alone.
    page.goto(U + "/#/slack")
    page.wait_for_selector(".slfeed > .slmsg", timeout=5000)
    drop(cid="G0GROUP001", user="UBOB000001", text=f"Group news ({RUN})")
    drop(cid="C0SENSOR01", user="UBOB000001", thread_ts=parent, text=f"Thread news ({RUN})")
    news = arrived(f"Thread news ({RUN})")
    drop(cid="C0SENSOR01", user="UCAROL0001", text=f"Channel news ({RUN})")
    arrived(f"Group news ({RUN})")
    arrived(f"Channel news ({RUN})")
    page.wait_for_selector(f".slfeed .slmsg >> text=Channel news ({RUN})", timeout=8000)
    n2 = len(marks())
    page.wait_for_timeout(1000)
    check("the whole feed on screen reads nothing in Slack by itself", marks()[n2:] == [], marks()[n2:])
    page.locator('.pagehead [data-act="slack-mark"]').click()
    page.wait_for_function("document.querySelector('#toast').textContent.includes('conversation')", timeout=15000)
    toast = page.inner_text("#toast")
    behind = [m for m in marks()[n2:] if m["cid"] == "C0SENSOR01"]
    check("Mark all read: what is behind in Slack is marked, threads too", behind == [{"cid": "C0SENSOR01", "ts": newest("C0SENSOR01")},
          {"cid": "C0SENSOR01", "thread": parent, "ts": news["ts"]}] and len(marks()) == n2 + 2, marks()[n2:])
    check("one already read further in Slack is never moved back, nor a thread", all(m["cid"] != "C0OPS00001" and m.get("thread", parent) == parent for m in marks()))
    check("one whose marker Slack does not give is left alone", all(m["cid"] != "G0GROUP001" for m in marks()))
    check("and the toast says all three", "Marked 1 conversation and 1 thread read in Slack" in toast and "already read" in toast and "1 left as it was" in toast, toast)
    check("this browser's new marks and the badge go too", page.locator(".slfeed .slmsg.new").count() == 0
          and badge(page, '#activity [data-side="slack"] [data-badge]') == "" and page.locator(".slack-side .slrow.fresh").count() == 0)
    page.keyboard.press("Escape")
    page.goto(U + "/#/inbox")
    page.wait_for_timeout(300)
    page.keyboard.press("g")
    page.keyboard.press("m")
    page.wait_for_timeout(300)
    check("g m opens the Slack page", page.evaluate("location.hash") == "#/slack")
    sc = page.evaluate("() => { const el = document.querySelector('#view .page.slack.feed'); return el.scrollHeight - el.scrollTop - el.clientHeight; }")
    check("the feed opens at its newest", sc < 5, sc)
    check("no page errors (desktop)", not errors, errors[:3])
    ctx.close()

    # ---- phone
    ctx = br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=BROWSER != "firefox", has_touch=True)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(U + "/#/inbox")
    page.wait_for_selector('#nav [data-nav="slack"]', timeout=5000)
    page.wait_for_timeout(1000)
    drop(cid="G0GROUP001", user="UBOB000001", text="Phone test: who is in?")
    page.wait_for_function("() => { const b = document.querySelector('#nav [data-nav=\"slack\"] [data-badge]'); return b && !b.hidden && b.textContent === '1'; }", timeout=8000)
    check("phone: the Slack tab counts a new ping", True)
    page.locator('#nav [data-nav="slack"]').click()
    page.wait_for_selector(".page.slack .slrow:not(.all)", timeout=5000)
    check("phone: the tab lists the conversations", page.locator(".page.slack .slrow:not(.all)").count() == 4)
    check("phone: no row buttons in the list", not page.locator(".page.slack .slmark").first.is_visible())
    check("phone: no messages on the list page", page.locator(".slmsg").count() == 0)
    page.screenshot(path=f"{OUT}/phone-list.png")
    page.locator(".page.slack .slrow", has_text="alice, bob, sam").click()
    page.wait_for_function("location.hash === '#/slack/G0GROUP001'", timeout=3000)
    page.wait_for_selector(".slfeed > .slmsg", timeout=3000)
    group = sum(m["cid"] == "G0GROUP001" for m in held())
    check("phone: Mark read on a conversation's page", page.locator('.pagehead [data-act="slack-mark"]').is_visible())
    check("phone: a conversation, with a way back", page.locator(".slback").count() == 1 and page.locator(".slfeed > .slmsg").count() == group)
    check("phone: copy and open show without hovering", page.locator(".slfeed > .slmsg .slcopy").first.is_visible()
          and page.locator(".slfeed > .slmsg .slopen").first.is_visible())
    page.screenshot(path=f"{OUT}/phone-conv.png")
    page.locator(".slback").click()
    page.wait_for_function("location.hash === '#/slack'", timeout=3000)
    page.locator(".page.slack .slrow.all").click()
    page.wait_for_function("location.hash === '#/slack/all'", timeout=3000)
    page.wait_for_selector(".slfeed > .slmsg", timeout=3000)
    check("phone: All conversations is the whole feed", page.locator(".slfeed > .slmsg").count() == len(held()), page.locator(".slfeed > .slmsg").count())
    w = page.evaluate("() => document.documentElement.scrollWidth")
    check("phone: nothing wider than the screen", w <= 390, w)
    page.screenshot(path=f"{OUT}/phone-all.png")
    check("no page errors (phone)", not errors, errors[:3])
    ctx.close()
    br.close()

print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
