import asyncio
import hashlib
import mimetypes
import os
import shutil
import stat
import tempfile

from fastapi import Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from backend.config import DATA_DIR, DEFAULT_WORKDIR, HOME



class MkdirRequest(BaseModel):
    path: str
    name: str


def list_files_impl(path: str) -> dict:
    real = os.path.realpath(os.path.expanduser(path or ""))
    outside = not inside_home(real)
    if outside:
        real = DEFAULT_WORKDIR
    # a path given in a chat may be a file or gone: say so, the page then opens the file or tells
    elif os.path.isfile(real):
        return {"path": real, "file": True, "entries": []}
    elif not os.path.exists(real):
        return {"path": real, "missing": True, "entries": [], "error": "Not found"}
    try:
        entries = []
        for name in sorted(os.listdir(real)):
            full = os.path.join(real, name)
            try:
                st = os.stat(full)
                is_dir = stat.S_ISDIR(st.st_mode)
                entries.append({
                    "name": name,
                    "type": "dir" if is_dir else "file",
                    "size": None if is_dir else st.st_size,
                    "modified": int(st.st_mtime),
                    "hidden": name.startswith("."),
                    "link": os.path.islink(full),
                })
            except OSError:
                continue
        entries.sort(key=lambda x: (x["type"] == "file", x["name"].lower()))
        return {"path": real, "entries": entries, **({"outside": True} if outside else {})}
    except PermissionError:
        return {"path": real, "entries": [], "error": "Permission denied"}


def mkdir_impl(req: MkdirRequest) -> dict:
    parent = os.path.realpath(req.path)
    if not inside_home(parent):
        return None  # caller returns 403
    name = req.name.strip().replace("/", "").replace("\0", "")
    if not name:
        return {"ok": False, "error": "Name cannot be empty"}
    new_dir = os.path.join(parent, name)
    try:
        os.makedirs(new_dir, exist_ok=True)
        return {"ok": True, "path": new_dir}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def file_content_impl(path: str) -> dict:
    real = os.path.realpath(path)
    if not inside_home(real):
        return None  # caller returns 403
    try:
        size = os.path.getsize(real)
        with open(real, "rb") as f:
            head = f.read(8192)
        if b"\0" in head:
            return {"content": None, "binary": True, "size": size, "path": real}
        if size > 1024 * 1024:
            return {"content": None, "error": "File too large (>1MB)", "size": size}
        with open(real, "r", errors="replace") as f:
            return {"content": f.read(), "path": real, "size": size}
    except Exception as e:
        return {"content": None, "error": str(e)}


def inside_home(path: str) -> bool:
    return path == HOME or path.startswith(HOME.rstrip(os.sep) + os.sep)


def list_dirs_impl(q: str, limit: int = 30) -> dict:
    """Folder suggestions for a typed path, used by the project picker.

    "~/pro" suggests the folders in ~ that contain "pro" (names starting with it first);
    "~/projects/" lists the folders inside ~/projects. Only folders under HOME are returned.
    """
    q = (q or "").strip()
    if not q:
        q = "~/"
    expanded = os.path.expanduser(q)
    if not os.path.isabs(expanded):
        expanded = os.path.join(HOME, expanded)
    if expanded.endswith(os.sep):
        parent, needle = expanded, ""
    else:
        parent, needle = os.path.dirname(expanded), os.path.basename(expanded)
    parent_real = os.path.realpath(parent)
    exact = os.path.realpath(expanded)
    exact_ok = os.path.isdir(exact) and inside_home(exact)
    if not inside_home(parent_real) or not os.path.isdir(parent_real):
        return {"exact": exact if exact_ok else None, "dirs": []}
    needle_l = needle.lower()
    dirs = []
    try:
        for name in os.listdir(parent_real):
            if name.startswith(".") and not needle.startswith("."):
                continue
            full = os.path.join(parent_real, name)
            if not os.path.isdir(full):
                continue
            low = name.lower()
            if needle_l and needle_l not in low:
                continue
            dirs.append((0 if low.startswith(needle_l) else 1, low, name, full))
    except PermissionError:
        pass
    dirs.sort()
    return {
        "exact": exact if exact_ok else None,
        "dirs": [{"name": n, "path": p} for _, _, n, p in dirs[:limit]],
    }


# ── Raw files and previews ────────────────────────────────────────────────────

OFFICE_EXT = {".ppt", ".pptx", ".odp", ".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".rtf"}
# Files a browser could run as a page or script are sent as plain text, never as themselves.
_AS_TEXT_EXT = {".html", ".htm", ".xhtml", ".xml", ".js", ".mjs", ".css", ".php"}
PREVIEW_DIR = os.path.join(DATA_DIR, "preview-cache")
_convert_lock = asyncio.Lock()


def soffice_path():
    return shutil.which("soffice") or shutil.which("libreoffice")


def capabilities() -> dict:
    return {"office": bool(soffice_path())}


def _safe_real(path: str):
    real = os.path.realpath(path)
    return real if inside_home(real) and os.path.isfile(real) else None


def _file_headers(extra: dict = None) -> dict:
    headers = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"}
    headers.update(extra or {})
    return headers


def raw_file_impl(path: str, download: bool = False):
    """Serve a file for the viewer (images, PDF, audio, video) or as a download.
    Returns None when the path is outside the home folder or is not a file."""
    real = _safe_real(path)
    if real is None:
        return None
    ext = os.path.splitext(real)[1].lower()
    media = mimetypes.guess_type(real)[0] or "application/octet-stream"
    if ext in _AS_TEXT_EXT:
        media = "text/plain; charset=utf-8"
    name = os.path.basename(real)
    disposition = "attachment" if download else "inline"
    return FileResponse(
        real, media_type=media,
        headers=_file_headers({"Content-Disposition": f"{disposition}; filename*=UTF-8''{_quote(name)}"}),
    )


def _quote(name: str) -> str:
    from urllib.parse import quote
    return quote(name, safe="")


def _prune_previews(keep: int = 40) -> None:
    try:
        files = sorted((os.path.join(PREVIEW_DIR, f) for f in os.listdir(PREVIEW_DIR) if f.endswith(".pdf")),
                       key=os.path.getmtime, reverse=True)
        for old in files[keep:]:
            os.remove(old)
    except OSError:
        pass


async def office_preview_impl(path: str):
    """Convert a Word / PowerPoint / Excel / OpenDocument file to PDF with LibreOffice.
    Returns (pdf_path, None) or (None, error message). Results are cached by file content stamp."""
    real = _safe_real(path)
    if real is None:
        return None, "File not found"
    if os.path.splitext(real)[1].lower() not in OFFICE_EXT:
        return None, "Not an Office document"
    binary = soffice_path()
    if not binary:
        return None, "LibreOffice is not installed on this machine"
    st = os.stat(real)
    key = hashlib.sha1(f"{real}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    cached = os.path.join(PREVIEW_DIR, key + ".pdf")
    if os.path.isfile(cached):
        os.utime(cached)
        return cached, None
    async with _convert_lock:                      # one LibreOffice at a time
        if os.path.isfile(cached):
            return cached, None
        with tempfile.TemporaryDirectory(dir=PREVIEW_DIR) as out:
            profile = "file://" + os.path.join(PREVIEW_DIR, "lo-profile")
            proc = await asyncio.create_subprocess_exec(
                binary, "--headless", "--norestore", f"-env:UserInstallation={profile}",
                "--convert-to", "pdf", "--outdir", out, real,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(proc.wait(), timeout=180)
            except asyncio.TimeoutError:
                proc.kill()
                return None, "Converting the file took too long"
            made = [f for f in os.listdir(out) if f.lower().endswith(".pdf")]
            if not made:
                return None, "LibreOffice could not convert this file"
            shutil.move(os.path.join(out, made[0]), cached)
    _prune_previews()
    return cached, None


# ── File transfer: stat and streaming upload ──────────────────────────────────
MAX_UPLOAD = int(os.environ.get("NEXMESH_MAX_UPLOAD", str(2 * 1024 ** 3)))


def stat_impl(path: str):
    real = os.path.realpath(path)
    if not inside_home(real) or not os.path.isfile(real):
        return None
    st = os.stat(real)
    return {"name": os.path.basename(real), "size": st.st_size, "mtime": st.st_mtime}


def clean_name(name: str) -> str:
    name = os.path.basename((name or "").replace("\\", "/")).strip().strip(".")
    name = "".join(c for c in name if c >= " " and c != "\x7f")
    return name[:200]


# ── Rename and delete ─────────────────────────────────────────────────────────
def _entry_parts(path: str):
    """(parent folder, name) of an entry. The parent is resolved, the last part is not, so a link
    is renamed or removed itself and never what it points to."""
    path = (path or "").rstrip("/")
    parent = os.path.realpath(os.path.dirname(path) or "/")
    name = os.path.basename(path)
    if not name or name in (".", ".."):
        return None, None
    return parent, name


def delete_impl(path: str) -> dict:
    parent, name = _entry_parts(path)
    if not parent or not inside_home(parent):
        return {"ok": False, "error": "Not allowed"}
    full = os.path.join(parent, name)
    if os.path.realpath(full) == HOME.rstrip(os.sep) and not os.path.islink(full):
        return {"ok": False, "error": "The home folder cannot be deleted"}
    try:
        if os.path.islink(full) or not os.path.isdir(full):
            os.remove(full)
        else:
            shutil.rmtree(full)   # links inside are removed themselves, never followed
        return {"ok": True}
    except FileNotFoundError:
        return {"ok": False, "error": "Not found"}
    except OSError as e:
        return {"ok": False, "error": e.strerror or str(e)}


def rename_impl(path: str, new_name: str) -> dict:
    parent, name = _entry_parts(path)
    new_name = clean_name(new_name)
    if not parent or not inside_home(parent):
        return {"ok": False, "error": "Not allowed"}
    if not new_name:
        return {"ok": False, "error": "Name cannot be empty"}
    source, target = os.path.join(parent, name), os.path.join(parent, new_name)
    if not os.path.lexists(source):
        return {"ok": False, "error": "Not found"}
    if os.path.lexists(target):
        return {"ok": False, "error": f"“{new_name}” already exists here"}
    try:
        os.rename(source, target)
        return {"ok": True, "path": target, "name": new_name}
    except OSError as e:
        return {"ok": False, "error": e.strerror or str(e)}


def move_impl(path: str, dst_dir: str) -> dict:
    """Move an entry into another folder on this machine (no copy, so it is instant)."""
    parent, name = _entry_parts(path)
    dest = os.path.realpath(dst_dir or "")
    if not parent or not inside_home(parent) or not inside_home(dest) or not os.path.isdir(dest):
        return {"ok": False, "error": "Destination folder not found"}
    source = os.path.join(parent, name)
    if not os.path.lexists(source):
        return {"ok": False, "error": "Not found"}
    if os.path.isdir(source) and not os.path.islink(source):
        real = os.path.realpath(source)
        if dest == real or dest.startswith(real + os.sep):
            return {"ok": False, "error": "A folder cannot be moved into itself"}
    if dest == parent:
        return {"ok": False, "error": "It is already in that folder"}
    stem, ext = os.path.splitext(name)
    target = os.path.join(dest, name)
    for i in range(1, 1000):
        if not os.path.lexists(target):
            break
        target = os.path.join(dest, f"{stem} ({i}){ext}")
    try:
        shutil.move(source, target)   # a rename on one disk, copy and remove across disks
        return {"ok": True, "path": target, "name": os.path.basename(target)}
    except OSError as e:
        return {"ok": False, "error": e.strerror or str(e)}


def claim_file(directory: str, name: str):
    """Create an empty file that does not exist yet (name, name (1).ext, ...) and
    return (path, fd). O_EXCL makes two uploads of the same name safe."""
    stem, ext = os.path.splitext(name)
    for i in range(0, 1000):
        candidate = name if i == 0 else f"{stem} ({i}){ext}"
        full = os.path.join(directory, candidate)
        try:
            fd = os.open(full, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
            return full, fd
        except FileExistsError:
            continue
    raise FileExistsError(name)


async def upload_impl(request, directory: str, name: str):
    """Stream the request body into a new file in `directory`.
    Returns (status, payload)."""
    real_dir = os.path.realpath(directory)
    if not inside_home(real_dir) or not os.path.isdir(real_dir):
        return 404, {"error": "Folder not found"}
    name = clean_name(name)
    if not name:
        return 400, {"error": "Missing file name"}
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_UPLOAD:
        return 413, {"error": f"File is larger than the {MAX_UPLOAD // 1024 ** 2} MB limit"}
    try:
        full, fd = claim_file(real_dir, name)
    except OSError as e:
        return 403, {"error": f"Cannot write here: {e.strerror or e}"}
    written = 0
    ok = False
    try:
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                written += len(chunk)
                if written > MAX_UPLOAD:
                    return 413, {"error": f"File is larger than the {MAX_UPLOAD // 1024 ** 2} MB limit"}
                out.write(chunk)
        ok = True
        return 200, {"path": full, "name": os.path.basename(full), "size": written}
    except OSError as e:
        return 507, {"error": f"Write failed: {e.strerror or e}"}
    finally:
        if not ok:
            try:
                os.remove(full)
            except OSError:
                pass


# ── File search for @mentions ─────────────────────────────────────────────────
# (the standalone agent carries a copy of this function)
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".cache", ".next", "target"}


def search_files_impl(root: str, query: str, limit: int = 30) -> list:
    """Files under root whose relative path contains the query (case-insensitive), best matches first."""
    q = (query or "").lower()
    hits, scanned = [], 0
    root = os.path.realpath(root)
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        depth = base[len(root):].count(os.sep)
        if depth >= 8:
            dirs[:] = []
        for name in files:
            scanned += 1
            if scanned > 20000:
                break
            rel = os.path.relpath(os.path.join(base, name), root)
            low = rel.lower()
            if q in low:
                # file name match first, then shorter paths
                hits.append((0 if q in name.lower() else 1, len(rel), rel))
        if scanned > 20000:
            break
    hits.sort()
    return [h[2] for h in hits[:limit]]
