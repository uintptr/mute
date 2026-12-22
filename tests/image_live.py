"""A picture given to a real Claude Code (Haiku) from the page: pasted on its terminal, Claude takes
the path typed there as an image ([Image #1]); attached to a message, it sees what is in it.

    python3 tests/image_live.py

Costs two short Haiku calls at most. Your own settings' hooks are left out, as in claude_live.py.
"""
import json
import struct
import sys
import time
import urllib.request
import zlib

from common import ROOT, U, call, new_session, screen, wait


def png(rgb, size=96):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + bytes(rgb) * size) * size)) + chunk(b"IEND", b""))


def give(sid, name, data, typed):
    req = urllib.request.Request(f"{U}/api/sessions/{sid}/files?name={name}{'&type=1' if typed else ''}", method="POST", data=data)
    req.add_header("Content-Type", "application/octet-stream")
    return json.load(urllib.request.urlopen(req, timeout=30))


sid = new_session("image-live", cwd=str(ROOT), command='command claude --model haiku --setting-sources project,local --permission-mode default --settings "$MUTE_HOOKS"')
ok = True
try:
    wait(sid, lambda s: s["hooks"], "hooks arrived", 60)
    time.sleep(2)
    give(sid, "green.png", png((0, 170, 0)), True)
    time.sleep(2)
    seen = "[Image #" in screen(sid)
    print("pasted on the terminal, Claude shows it as an image:", seen)
    ok &= seen
    call("POST", f"/api/sessions/{sid}/send", {"text": "What colour is this picture? Answer with one word."})
    s = wait(sid, lambda s: s["state"] == "done", "first answer", 90)
    print("it says:", s["last_message"])
    ok &= "green" in s["last_message"].lower()
    path = give(sid, "red.png", png((220, 0, 0)), False)["path"]
    call("POST", f"/api/sessions/{sid}/send", {"text": f"And this one? One word. {path}"})  # what the page sends for an attached one
    wait(sid, lambda s: s["state"] in ("working", "needs"), "second turn started", 20)
    s = wait(sid, lambda s: s["state"] in ("done", "needs"), "second answer", 90)
    print("it says:", s["last_message"], "| asks:", (s["need"] or {}).get("title"))
    ok &= s["state"] == "done" and "red" in s["last_message"].lower()
    if not ok:
        print(screen(sid)[-1500:])
finally:
    call("DELETE", f"/api/sessions/{sid}")
print("ALL OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
