"""A stand-in ntfy server: one topic stream with a Slack-like message and one mute pushed."""
import asyncio, json
from aiohttp import web

async def stream(request):
    resp = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
    await resp.prepare(request)
    await resp.write(json.dumps({"id": "o1", "event": "open", "topic": "test"}).encode() + b"\n")
    await asyncio.sleep(1)
    msgs = [
        {"id": "m1", "event": "message", "topic": "test", "title": "Slack · Sam Rivera", "message": "can you look at PR #482 before the release?", "click": "https://example.slack.com/archives/C1/p1700000000"},
        {"id": "m2", "event": "message", "topic": "test", "title": "🤖 mute · something", "message": "pushed by mute itself", "tags": ["mute"]},
    ]
    for m in msgs:
        await resp.write(json.dumps(m).encode() + b"\n")
    while True:
        await asyncio.sleep(30)
        await resp.write(json.dumps({"event": "keepalive"}).encode() + b"\n")

app = web.Application()
app.add_routes([web.get("/test/json", stream)])
web.run_app(app, host="127.0.0.1", port=7799, print=None)
