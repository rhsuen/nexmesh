import os
import stat

from fastapi import Response
from pydantic import BaseModel

HOME_PREFIX = "/home/youruser"
DEFAULT_WORKDIR = "/home/youruser"


class MkdirRequest(BaseModel):
    path: str
    name: str


def list_files_impl(path: str) -> dict:
    real = os.path.realpath(path)
    if not real.startswith(HOME_PREFIX):
        real = DEFAULT_WORKDIR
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
                })
            except OSError:
                continue
        entries.sort(key=lambda x: (x["type"] == "file", x["name"].lower()))
        return {"path": real, "entries": entries}
    except PermissionError:
        return {"path": real, "entries": [], "error": "Permission denied"}


def mkdir_impl(req: MkdirRequest) -> dict:
    parent = os.path.realpath(req.path)
    if not parent.startswith(HOME_PREFIX):
        return None  # caller returns 403
    name = req.name.strip().replace("/", "").replace("\0", "")
    if not name:
        return {"ok": False, "error": "名稱不能為空"}
    new_dir = os.path.join(parent, name)
    try:
        os.makedirs(new_dir, exist_ok=True)
        return {"ok": True, "path": new_dir}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def file_content_impl(path: str) -> dict:
    real = os.path.realpath(path)
    if not real.startswith(HOME_PREFIX):
        return None  # caller returns 403
    try:
        if os.path.getsize(real) > 1024 * 1024:
            return {"content": None, "error": "檔案太大（>1MB）"}
        with open(real, "r", errors="replace") as f:
            return {"content": f.read(), "path": real}
    except Exception as e:
        return {"content": None, "error": str(e)}
