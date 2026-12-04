import asyncio
import fcntl as fcntl_lib
import json
import os
import pty
import shlex
import struct
import termios
import uuid

from fastapi import WebSocket, WebSocketDisconnect

from backend.config import DEFAULT_WORKDIR, HOME

terminal_sessions: dict = {}
MAX_SCROLLBACK = 64 * 1024


def resolve_dir(raw: str):
    """The folder asked for, if it exists here; otherwise None."""
    if not raw:
        return None
    path = os.path.realpath(os.path.expanduser(raw))
    return path if os.path.isdir(path) else None


def cd_if_idle(sess: dict, path: str) -> str:
    """Move the shell to path, but only while it sits at its prompt.

    When a program runs in the foreground (vim, a build, ssh) the typed line would go to that
    program, so nothing is sent. Ctrl-E Ctrl-U first clears a half-typed line (readline keeps it,
    Ctrl-Y brings it back), and the leading space keeps the cd out of the shell's history.
    Returns "moved", "here" (already there), "busy" (nothing sent) or "" (no folder).
    """
    if not path:
        return ""
    process = sess.get("process")
    try:
        if not process or os.tcgetpgrp(sess["master_fd"]) != process.pid:
            return "busy"
    except OSError:
        return "busy"
    try:  # already there: leave it alone (no /proc on macOS, so then just cd)
        if os.path.realpath(os.readlink(f"/proc/{process.pid}/cwd")) == path:
            return "here"
    except OSError:
        pass
    os.write(sess["master_fd"], f"\x05\x15 cd -- {shlex.quote(path)}\n".encode())
    return "moved"


async def terminal_reader(session_id: str):
    """Background task: reads pty output, stores in scrollback, notifies waiters."""
    sess = terminal_sessions.get(session_id)
    if not sess:
        return
    loop = asyncio.get_running_loop()
    master_fd = sess["master_fd"]
    while True:
        fut = loop.create_future()

        def on_readable(fd=master_fd, f=fut):
            loop.remove_reader(fd)
            try:
                data = os.read(fd, 4096)
                if not f.done():
                    f.set_result(data)
            except OSError as e:
                if not f.done():
                    f.set_exception(e)

        loop.add_reader(master_fd, on_readable)
        try:
            data = await fut
        except (OSError, asyncio.CancelledError):
            loop.remove_reader(master_fd)
            break
        if not data:
            break
        sess["scrollback"] += data
        if len(sess["scrollback"]) > MAX_SCROLLBACK:
            sess["scrollback"] = sess["scrollback"][-MAX_SCROLLBACK:]
        for w in list(sess["waiters"]):
            w.set()
    terminal_sessions.pop(session_id, None)


async def proxy_terminal_ws(websocket: WebSocket, node_id: str, session_id: str, get_node, cwd: str = ""):
    import websockets as _ws

    node = await get_node(node_id)
    if not node:
        await websocket.close(1008)
        return
    token = node.get("token", "")
    base = node["url"].rstrip("/").replace("https://", "wss://").replace("http://", "ws://")
    from urllib.parse import urlencode
    query = urlencode({k: v for k, v in (("session_id", session_id), ("cwd", cwd)) if v})
    url = f"{base}/ws/terminal" + (f"?{query}" if query else "")
    try:
        async with _ws.connect(url, additional_headers={"Authorization": f"Bearer {token}"}) as remote:
            async def to_remote():
                try:
                    while True:
                        msg = await websocket.receive()
                        if msg["type"] == "websocket.disconnect":
                            break
                        if msg.get("bytes"):
                            await remote.send(msg["bytes"])
                        elif msg.get("text"):
                            await remote.send(msg["text"])
                except Exception:
                    pass
                try:
                    await remote.close()
                except Exception:
                    pass

            async def to_client():
                try:
                    async for msg in remote:
                        if isinstance(msg, bytes):
                            await websocket.send_bytes(msg)
                        else:
                            await websocket.send_text(msg)
                except Exception:
                    pass

            t1 = asyncio.create_task(to_remote())
            t2 = asyncio.create_task(to_client())
            await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
            t1.cancel()
            t2.cancel()
    except Exception as e:
        try:
            await websocket.send_text(json.dumps({"type": "error", "message": str(e)}))
        except Exception:
            pass
        try:
            await websocket.close()
        except Exception:
            pass


async def local_terminal_ws(websocket: WebSocket):
    params = dict(websocket.query_params)
    session_id = params.get("session_id", "")
    # the folder of the chat the terminal was opened from
    start_dir = resolve_dir(params.get("cwd", ""))

    sess = terminal_sessions.get(session_id) if session_id else None
    cd_result = cd_if_idle(sess, start_dir) if sess else ""

    if not sess:
        session_id = str(uuid.uuid4())
        master_fd, slave_fd = pty.openpty()
        fcntl_lib.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        env = {
            **os.environ,
            "TERM": "xterm-256color",
            "HOME": HOME,
            "SHELL": "/bin/bash",
        }
        process = await asyncio.create_subprocess_exec(
            "/bin/bash", "--login",
            stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
            start_new_session=True,  # own session, with the pty as its controlling terminal
            preexec_fn=lambda: fcntl_lib.ioctl(0, termios.TIOCSCTTY, 0),
            env=env, cwd=start_dir or DEFAULT_WORKDIR,
        )
        os.close(slave_fd)
        sess = {"master_fd": master_fd, "process": process, "scrollback": b"", "waiters": []}
        terminal_sessions[session_id] = sess
        asyncio.create_task(terminal_reader(session_id))

    await websocket.send_text(json.dumps({"type": "session_id", "session_id": session_id}))
    if cd_result == "busy":  # the page keeps the folder and asks again next time
        await websocket.send_text(json.dumps({"type": "cd_skipped", "cwd": start_dir}))

    if sess["scrollback"]:
        await websocket.send_bytes(sess["scrollback"])

    master_fd = sess["master_fd"]
    waiter = asyncio.Event()
    sess["waiters"].append(waiter)

    async def stream_output():
        sent = len(sess["scrollback"])
        while True:
            waiter.clear()
            chunk = sess["scrollback"][sent:]
            if chunk:
                try:
                    await websocket.send_bytes(chunk)
                except Exception:
                    break
                sent += len(chunk)
            if session_id not in terminal_sessions:
                break
            try:
                await asyncio.wait_for(waiter.wait(), timeout=30)
            except asyncio.TimeoutError:
                pass

    async def write_input():
        while True:
            try:
                msg = await websocket.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if msg.get("bytes"):
                    os.write(master_fd, msg["bytes"])
                elif msg.get("text"):
                    try:
                        ev = json.loads(msg["text"])
                        if ev.get("type") == "cd":
                            target = resolve_dir(str(ev.get("cwd") or ""))
                            if cd_if_idle(sess, target) == "busy":
                                await websocket.send_text(json.dumps({"type": "cd_skipped", "cwd": target}))
                        elif ev.get("type") == "resize":
                            cols = max(1, int(ev.get("cols", 80)))
                            rows = max(1, int(ev.get("rows", 24)))
                            fcntl_lib.ioctl(
                                master_fd,
                                termios.TIOCSWINSZ,
                                struct.pack("HHHH", rows, cols, 0, 0),
                            )
                    except (json.JSONDecodeError, ValueError):
                        os.write(master_fd, msg["text"].encode())
            except (WebSocketDisconnect, Exception):
                break

    out_task = asyncio.create_task(stream_output())
    in_task = asyncio.create_task(write_input())
    try:
        await asyncio.wait([out_task, in_task], return_when=asyncio.FIRST_COMPLETED)
    finally:
        out_task.cancel()
        in_task.cancel()
        try:
            sess["waiters"].remove(waiter)
        except ValueError:
            pass
