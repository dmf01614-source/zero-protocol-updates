"""Manual checks use the same signed channel as the automatic startup check."""
import asyncio
import time
from aiohttp import web
from . import config
from .save_guard import checked_path

VERSION = "1.0.2"


def _status():
    root = config.ROOT
    folder = checked_path(root / "zero-updates")
    installed = (root / "zero_update.py").is_file() and (folder / "installed.json").is_file()
    return dict(current=VERSION, installed=installed, automatic=installed and not (folder / "disabled.txt").exists(),
                latest=None, checked=time.strftime("%Y-%m-%d %H:%M:%S"))


def _check():
    state = _status()
    if not state["installed"]:
        return dict(state, status="missing")
    import zero_update as update
    try:
        current = update.read(update.STATE)["version"]
        update.ver(current)
        state["current"] = current
        info = update.latest()
        latest = info["version"]
        comparison = update.ver(latest) > update.ver(current)
        state.update(latest=latest, status="available" if comparison else "current",
                     size=info["size"], checked=time.strftime("%Y-%m-%d %H:%M:%S"))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        state.update(status="unavailable")
    return state


def attach(app):
    gate = asyncio.Lock()

    async def route(req):
        if req.headers.get("X-Griffin-Request") != "1":
            raise web.HTTPForbidden()
        if req.content_type != "application/json" or req.content_length is None or req.content_length > 64:
            raise web.HTTPBadRequest()
        obj = await req.json()
        if obj not in ({"action":"check"}, {"action":"resume"}, {"action":"pause"}):
            raise web.HTTPBadRequest()
        if gate.locked():
            return web.json_response({"status":"busy"}, status=409)
        async with gate:
            if obj["action"] == "check":
                result = await asyncio.to_thread(_check)
            else:
                if not _status()["installed"]:
                    raise web.HTTPConflict()
                import zero_update as update
                if obj["action"] == "pause":
                    update.atomic(update.OFF, b"1")
                else:
                    update.safe(update.OFF).unlink(missing_ok=True)
                result = _status()
        return web.json_response(result)
    app.router.add_post("/api/zero-update", route)
