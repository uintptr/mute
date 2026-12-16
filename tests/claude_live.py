"""Run a real Claude Code (Haiku) in a test-server session and answer it from the API:
a question (option 1), then a permission prompt (allow, or deny with `deny`).

    python3 tests/claude_live.py [deny]

Costs a few Haiku calls. Your own settings' hooks are left out (--setting-sources
project,local) so they do not fire, and permissions are asked (--permission-mode
default) even though your `claude` alias bypasses them.
"""
import json
import os
import sys
import tempfile
import time

from common import ROOT, call, new_session, screen, wait

DENY = "deny" in sys.argv[1:]
out = os.path.join(tempfile.mkdtemp(prefix="mute-claude-"), "colour.txt")
prompt = ("First use the AskUserQuestion tool to ask me which colour I prefer, with exactly two options: Red and Blue. "
          f"After I answer, run this bash command, with my colour in it: echo <the colour> > {out} "
          "Then reply with one short sentence.")  # no backticks: the prompt goes through bash in double quotes
# `command` skips the alias; $MUTE_HOOKS is set in mute's bash sessions.
cmd = ('command claude --model haiku --setting-sources project,local --permission-mode default '
       '--settings "$MUTE_HOOKS" ' + json.dumps(prompt))
sid = new_session("claude-live", cwd=str(ROOT), command=cmd)
print("session", sid)
ok = True
wait(sid, lambda s: s["hooks"], "hooks arrived", 60)
s = wait(sid, lambda s: s["bucket"] == "needs", "question", 120)
ok &= s["need"]["kind"] == "question"
time.sleep(1.0)
print("answer ->", call("POST", f"/api/sessions/{sid}/answer", {"action": "option", "index": 1}))
s = wait(sid, lambda s: (s["bucket"] == "needs" and s["need"]["kind"] == "permission") or s["state"] == "done", "permission", 120)
ok &= s["bucket"] == "needs"
print("command:", (s["need"] or {}).get("input", {}).get("command"))
time.sleep(1.0)
print("answer ->", call("POST", f"/api/sessions/{sid}/answer", {"action": "deny" if DENY else "allow"}))
wait(sid, lambda s: s["state"] == "done", "turn over", 120)
wrote = open(out).read().strip() if os.path.exists(out) else ""
print("file:", wrote or "(none)")
ok &= (wrote == "") if DENY else (wrote == "Blue")
print(screen(sid).splitlines()[-6:])
call("DELETE", f"/api/sessions/{sid}")
print("ALL OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
