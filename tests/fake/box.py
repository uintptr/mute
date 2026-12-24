"""An agent with Claude Code's box, for tests/stop_test.py and tests/phone_ui.py: works on the prompt in
the file named first until Esc, then says Interrupt through the real hook and, as Claude does when it had
said nothing yet, puts the prompt back in its box. Ctrl+U clears a line, then joins it to the one above.
What it is sent shows as SENT:<text>, a line break as |. With `keys` second, it shows the keys it gets."""
import json
import os
import re
import select
import subprocess
import sys
import tty

prompt = open(sys.argv[1]).read()
keys = "keys" in sys.argv[2:]
box, sent = "", []


def hook(name, **ev):
    subprocess.run([os.environ["MUTE_BIN"] + "/mute-hook"], check=False, timeout=5, input=json.dumps(
        {"session_id": "box", "transcript_path": "/nonexistent", "hook_event_name": name, **ev}).encode())


def draw():
    rule = "─" * 40
    print("\x1b[2J\x1b[H" + "".join(x + "\r\n" for x in sent[-12:]) + rule + "\r\n❯ " + box.replace("\n", "\r\n  ")
          + "\r\n" + rule + "\r\n  a status line\r\n", end="", flush=True)


tty.setraw(0)
print("\x1b[?2004h", end="")
hook("SessionStart", source="startup")
hook("UserPromptSubmit", prompt=prompt)
draw()
while data := os.read(0, 65536):
    while select.select([0], [], [], 0.03)[0]:  # dtach hands over a few bytes at a time
        data += os.read(0, 65536)
    for key in re.findall(r"\x1b\[200~.*?\x1b\[201~|\x1b[\[O][A-D]|[\x1b\x15\r\t\x03]|[^\x1b\x15\r\t\x03]+", data.decode(), re.S):
        if keys:
            sent.append("KEY:" + repr(key))
        if key == "\x1b":
            box = prompt
            hook("Interrupt", source="user", reason="stop", via="terminal")
        elif key == "\x15":
            head, br, line = box.rpartition("\n")
            box = head + br if line else head
        elif key == "\r":
            sent.append("SENT:" + box.replace("\n", "|"))
            box = ""
        elif len(key) > 1 or key.isprintable():
            box += re.sub(r"\x1b\[20[01]~|\x1b[\[O][A-D]", "", key)
    draw()
