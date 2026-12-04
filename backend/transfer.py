"""Copying files between machines. The hub streams the bytes, so nothing is
buffered in memory and a 2 GB file costs the same as a small one."""
import asyncio
import os
import time
import uuid

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from backend.files import MAX_UPLOAD, claim_file, clean_name, inside_home, list_files_impl, raw_file_impl, stat_impl, upload_impl

CHUNK = 1024 * 1024
JOBS: dict = {}
_TASKS: dict = {}
KEEP_JOBS = 50


class TransferError(Exception):
    pass


def _agent(node: dict):
    return node["url"].rstrip("/"), {"Authorization": f"Bearer {node['token']}"}


async def _need_node(get_node, node_id: str):
    if node_id == "local":
        return {"id": "local", "name": "Local"}
    node = await get_node(node_id)
    if not node:
        raise TransferError("Machine not found")
    return node


def _http_error(resp, what: str) -> TransferError:
    if resp.status_code in (404, 405):
        return TransferError(f"{what}: this machine needs an update (agent too old)")
    if resp.status_code in (401, 403):
        return TransferError(f"{what}: not allowed")
    return TransferError(f"{what}: HTTP {resp.status_code}")


async def stat_on(node: dict, path: str) -> dict:
    if node["id"] == "local":
        info = stat_impl(path)
    else:
        url, headers = _agent(node)
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(f"{url}/api/file/stat", params={"path": path}, headers=headers)
        if r.status_code != 200:
            raise _http_error(r, "Read failed")
        info = r.json()
    if not info:
        raise TransferError("File not found")
    return info


async def _read_chunks(node: dict, path: str):
    if node["id"] == "local":
        real = os.path.realpath(path)
        f = await asyncio.to_thread(open, real, "rb")
        try:
            while True:
                chunk = await asyncio.to_thread(f.read, CHUNK)
                if not chunk:
                    return
                yield chunk
        finally:
            f.close()
    else:
        url, headers = _agent(node)
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=120)) as c:
            async with c.stream("GET", f"{url}/api/file/raw", params={"path": path, "download": "true"}, headers=headers) as r:
                if r.status_code != 200:
                    raise _http_error(r, "Read failed")
                async for chunk in r.aiter_bytes(CHUNK):
                    yield chunk


async def _write_local(job: dict, directory: str, name: str, source):
    real_dir = os.path.realpath(directory)
    if not inside_home(real_dir) or not os.path.isdir(real_dir):
        raise TransferError("Destination folder not found")
    try:
        full, fd = claim_file(real_dir, name)
    except OSError as e:
        raise TransferError(f"Cannot write there: {e.strerror or e}")
    ok = False
    try:
        with os.fdopen(fd, "wb") as out:
            async for chunk in source:
                await asyncio.to_thread(out.write, chunk)
                job["done"] += len(chunk)
        ok = True
        return full
    except OSError as e:
        raise TransferError(f"Write failed: {e.strerror or e}")
    finally:
        if not ok:
            try:
                os.remove(full)
            except OSError:
                pass


async def _write_remote(job: dict, node: dict, directory: str, name: str, source, size: int):
    url, headers = _agent(node)

    async def body():
        async for chunk in source:
            job["done"] += len(chunk)
            yield chunk

    async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=600)) as c:
        r = await c.put(f"{url}/api/file/upload", params={"dir": directory, "name": name},
                        content=body(), headers={**headers, "Content-Length": str(size)})
    if r.status_code != 200:
        try:
            msg = r.json().get("error")
        except Exception:
            msg = None
        if msg:
            raise TransferError(msg)
        raise _http_error(r, "Write failed")
    return r.json()["path"]


MAX_TREE_FILES = 20000
MAX_TREE_DEPTH = 30


async def _list_dir(node: dict, path: str, strict: bool = True) -> list:
    """Entries of a folder on a machine: dicts with name, type and size."""
    if node["id"] == "local":
        real = os.path.realpath(path)
        if not inside_home(real):
            raise TransferError("Folder not found")
        data = await asyncio.to_thread(list_files_impl, real)
    else:
        url, headers = _agent(node)
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{url}/api/files", params={"path": path}, headers=headers)
        if r.status_code != 200:
            raise _http_error(r, "Read failed")
        data = r.json()
        if os.path.realpath(data.get("path") or "") != os.path.realpath(path):
            if strict:
                raise TransferError("Folder not found")   # the agent falls back to home for paths it will not list
            return []
    if data.get("error"):
        raise TransferError(f"Cannot read {os.path.basename(path)}: {data['error']}")
    return data.get("entries") or []


async def _walk(node: dict, root: str):
    """(folders, files) below root, as paths relative to it. Links are skipped, not followed."""
    dirs, files, pending = [], [], [("", 0)]
    while pending:
        rel, depth = pending.pop()
        if depth > MAX_TREE_DEPTH:
            raise TransferError("Folder is nested too deeply")
        here = os.path.join(root, rel) if rel else root
        for entry in await _list_dir(node, here, strict=not rel):   # a folder inside that cannot be read is left out
            sub = os.path.join(rel, entry["name"]) if rel else entry["name"]
            full = os.path.join(root, sub)
            if entry.get("link") or (node["id"] == "local" and os.path.islink(full)):
                continue
            if entry["type"] == "dir":
                dirs.append(sub)
                pending.append((sub, depth + 1))
            else:
                files.append((sub, entry.get("size") or 0))
                if len(files) > MAX_TREE_FILES:
                    raise TransferError(f"Folder has more than {MAX_TREE_FILES} files")
    return sorted(dirs), files


async def _make_dir(node: dict, parent: str, name: str):
    """Create parent/name and return its path."""
    path = os.path.join(parent, name)
    if node["id"] == "local":
        real = os.path.realpath(parent)
        if not inside_home(real):
            raise TransferError("Destination folder not found")
        try:
            await asyncio.to_thread(os.makedirs, os.path.join(real, name), 0o755, True)
        except OSError as e:
            raise TransferError(f"Cannot write there: {e.strerror or e}")
        return os.path.join(real, name)
    url, headers = _agent(node)
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{url}/api/mkdir", json={"path": parent, "name": name}, headers=headers)
    if r.status_code != 200:
        raise _http_error(r, "Write failed")
    result = r.json()
    if not result.get("ok"):
        raise TransferError(result.get("error") or "Cannot create the folder")
    return result["path"]


async def _free_name(node: dict, directory: str, name: str) -> str:
    taken = {e["name"] for e in await _list_dir(node, directory)}
    if name not in taken:
        return name
    for i in range(1, 1000):
        candidate = f"{name} ({i})"
        if candidate not in taken:
            return candidate
    raise TransferError("Too many folders with that name")


async def _copy_folder(job: dict, src: dict, dst: dict):
    root = job["src_path"]
    dirs, files = await _walk(src, root)
    job["size"] = sum(size for _, size in files)
    for rel, size in files:
        if size > MAX_UPLOAD:
            raise TransferError(f"“{rel}” is larger than the {MAX_UPLOAD // 1024 ** 2} MB limit")
    name = await _free_name(dst, job["dst_dir"], clean_name(os.path.basename(root.rstrip("/"))) or "folder")
    job["name"] = name
    top = await _make_dir(dst, job["dst_dir"], name)
    for rel in dirs:   # parents come first; one level at a time, as the agent's mkdir takes a single name
        await _make_dir(dst, os.path.join(top, os.path.dirname(rel)) if os.path.dirname(rel) else top, os.path.basename(rel))
    job["result"] = top
    for rel, size in files:
        source = _read_chunks(src, os.path.join(root, rel))
        target_dir = os.path.join(top, os.path.dirname(rel)) if os.path.dirname(rel) else top
        file_name = clean_name(os.path.basename(rel)) or "file"
        if dst["id"] == "local":
            await _write_local(job, target_dir, file_name, source)
        else:
            await _write_remote(job, dst, target_dir, file_name, source, size)


async def _run(job: dict, get_node):
    try:
        src = await _need_node(get_node, job["src_node"])
        dst = await _need_node(get_node, job["dst_node"])
        if job.get("is_dir"):
            if src["id"] == dst["id"]:   # a folder copied into itself would copy its own copy
                a, b = os.path.normpath(job["src_path"]), os.path.normpath(job["dst_dir"])
                if src["id"] == "local":
                    a, b = os.path.realpath(a), os.path.realpath(b)
                if b == a or b.startswith(a.rstrip("/") + "/"):
                    raise TransferError("A folder cannot be copied into itself")
            await _copy_folder(job, src, dst)
            job["state"] = "done"
            return
        info = await stat_on(src, job["src_path"])
        job["size"] = info["size"]
        job["name"] = clean_name(info["name"]) or "file"
        if info["size"] > MAX_UPLOAD:
            raise TransferError(f"File is larger than the {MAX_UPLOAD // 1024 ** 2} MB limit")
        source = _read_chunks(src, job["src_path"])
        if dst["id"] == "local":
            job["result"] = await _write_local(job, job["dst_dir"], job["name"], source)
        else:
            job["result"] = await _write_remote(job, dst, job["dst_dir"], job["name"], source, info["size"])
        job["state"] = "done"
    except asyncio.CancelledError:
        job["state"] = "cancelled"
    except TransferError as e:
        job["state"] = "error"
        job["error"] = str(e)
    except httpx.HTTPError as e:
        job["state"] = "error"
        job["error"] = f"Connection problem: {e.__class__.__name__}"
    except Exception as e:
        job["state"] = "error"
        job["error"] = f"Unexpected error: {e!r}"
    finally:
        job["finished"] = time.time()
        _TASKS.pop(job["id"], None)
        _prune()


def _prune():
    finished = sorted((j for j in JOBS.values() if j["state"] != "running"), key=lambda j: j["finished"])
    for j in finished[:-KEEP_JOBS]:
        JOBS.pop(j["id"], None)


async def start_job(body: dict, get_node):
    try:
        src_node, src_path = str(body["src_node"]), str(body["src_path"])
        dst_node, dst_dir = str(body["dst_node"]), str(body["dst_dir"])
    except KeyError:
        return JSONResponse({"error": "Missing fields"}, status_code=400)
    job = {"id": uuid.uuid4().hex[:12], "src_node": src_node, "src_path": src_path,
           "dst_node": dst_node, "dst_dir": dst_dir, "name": os.path.basename(src_path), "is_dir": bool(body.get("is_dir")),
           "size": 0, "done": 0, "state": "running", "error": None, "result": None,
           "started": time.time(), "finished": 0}
    JOBS[job["id"]] = job
    _TASKS[job["id"]] = asyncio.create_task(_run(job, get_node))
    return job


def public(job: dict) -> dict:
    return {k: job[k] for k in ("id", "name", "size", "done", "state", "error", "result", "src_node", "dst_node", "dst_dir", "started")}


def cancel_job(job_id: str) -> bool:
    task = _TASKS.get(job_id)
    if not task:
        return False
    task.cancel()
    return True


# ── Streaming pass-through for the browser ────────────────────────────────────
async def node_download(node: dict, path: str, download: bool, request: Request):
    """GET a remote file with Range support; bytes are relayed, never buffered."""
    url, headers = _agent(node)
    if request.headers.get("range"):
        headers["Range"] = request.headers["range"]
    client = httpx.AsyncClient(timeout=httpx.Timeout(30, read=120))
    req = client.build_request("GET", f"{url}/api/file/raw", params={"path": path, "download": str(download).lower()}, headers=headers)
    try:
        r = await client.send(req, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        return JSONResponse({"error": "Machine not reachable"}, status_code=502)
    if r.status_code not in (200, 206):
        await r.aclose(); await client.aclose()
        return JSONResponse({"error": "Not available (the machine may need an update)"}, status_code=r.status_code if r.status_code in (404, 401, 403) else 502)
    keep = ("content-type", "content-length", "content-range", "accept-ranges", "content-disposition",
            "x-content-type-options", "content-security-policy")
    out = {k: v for k, v in r.headers.items() if k.lower() in keep}

    async def relay():
        try:
            async for chunk in r.aiter_raw():
                yield chunk
        finally:
            await r.aclose(); await client.aclose()

    return StreamingResponse(relay(), status_code=r.status_code, headers=out)


async def node_upload(node: dict, directory: str, name: str, request: Request):
    """PUT a file from the browser to a remote machine, streamed."""
    url, headers = _agent(node)
    out = dict(headers)
    if request.headers.get("content-length"):
        out["Content-Length"] = request.headers["content-length"]
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=600)) as c:
            r = await c.put(f"{url}/api/file/upload", params={"dir": directory, "name": name},
                            content=request.stream(), headers=out)
    except httpx.HTTPError:
        return JSONResponse({"error": "Machine not reachable"}, status_code=502)
    try:
        data = r.json()
        if isinstance(data, dict) and ("error" in data or "path" in data):
            return JSONResponse(data, status_code=r.status_code)
    except Exception:
        pass
    if r.status_code in (404, 405):
        return JSONResponse({"error": "This machine needs an update before it can receive files"}, status_code=501)
    return JSONResponse({"error": f"HTTP {r.status_code}"}, status_code=502)
