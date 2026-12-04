"""Git for the changes panel: what the AI (or you) changed in a folder, the diff of each
file, commit, discard, and branch switching. Runs git with an argument list (never a
shell) and only inside the home folder. Kept free of app imports so the agent can carry
a copy of this file."""
import asyncio
import os

DIFF_LIMIT = 400_000


async def _git(cwd: str, *args: str, timeout: int = 25):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8", "GIT_OPTIONAL_LOCKS": "0"}
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "-c", "core.quotepath=false", "-c", "color.ui=false", *args,
            cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
            stdin=asyncio.subprocess.DEVNULL)
    except FileNotFoundError:
        return 127, "", "git is not installed on this machine"
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", "git took too long"
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace").strip()


async def _root(path: str):
    """(root, error). `path` may be a folder or a file inside a repository."""
    real = os.path.realpath(path)
    if not _inside_home(real):
        return None, "Not allowed"
    folder = real if os.path.isdir(real) else os.path.dirname(real)
    if not os.path.isdir(folder):
        return None, "Folder not found"
    rc, out, err = await _git(folder, "rev-parse", "--show-toplevel")
    if rc != 0:
        return None, None            # not a repository
    root = os.path.realpath(out.strip())
    if not _inside_home(root):
        return None, "Not allowed"
    return root, None


def _inside_home(p: str) -> bool:
    home = os.path.realpath(os.path.expanduser("~"))
    return p == home or p.startswith(home + os.sep)


def _rel_ok(root: str, rel: str):
    """A path relative to the repository, with no way out of it."""
    if not rel or os.path.isabs(rel) or "\0" in rel:
        return None
    full = os.path.realpath(os.path.join(root, rel))
    if full != root and not full.startswith(root + os.sep):
        return None
    return os.path.normpath(rel)


def _parse_status(raw: str):
    parts = raw.split("\0")
    branch, upstream, ahead, behind, files = "", "", 0, 0, []
    i = 0
    while i < len(parts):
        rec = parts[i]
        i += 1
        if not rec:
            continue
        if rec.startswith("## "):
            head = rec[3:]
            if head.startswith("No commits yet on "):
                branch = head[len("No commits yet on "):]
            elif head.startswith("HEAD (no branch)"):
                branch = "(detached)"
            else:
                name, _, rest = head.partition("...")
                branch = name
                if rest:
                    upstream, _, track = rest.partition(" [")
                    for bit in track.rstrip("]").split(", "):
                        if bit.startswith("ahead "):
                            ahead = int(bit[6:])
                        elif bit.startswith("behind "):
                            behind = int(bit[7:])
            continue
        x, y, path = rec[0], rec[1], rec[3:]
        old = None
        if x in "RC":
            old = parts[i] if i < len(parts) else None
            i += 1
        code = "?" if x == "?" else ("U" if "U" in (x, y) or (x, y) in (("A", "A"), ("D", "D")) else
                                     (x if x not in " " else y))
        files.append({"path": path, "old": old, "status": code, "staged": x not in " ?", "add": 0, "del": 0})
    return branch, upstream, ahead, behind, files


async def status_impl(path: str) -> dict:
    root, err = await _root(path)
    if err:
        return {"error": err}
    if root is None:
        return {"repo": False}
    rc, out, serr = await _git(root, "status", "--porcelain=v1", "-b", "-z", "--untracked-files=all")
    if rc != 0:
        return {"repo": True, "root": root, "error": serr or "git status failed"}
    branch, upstream, ahead, behind, files = _parse_status(out)
    rc, num, _ = await _git(root, "diff", "HEAD", "--numstat", "-z")
    if rc == 0:
        counts = {}
        recs = num.split("\0")
        k = 0
        while k < len(recs):
            r = recs[k]
            k += 1
            if not r:
                continue
            a, d, p = r.split("\t", 2)
            if p == "":                      # rename: the next two records are old and new
                k += 2
                p = recs[k - 1]
            counts[p] = (a, d)
        for f in files:
            a, d = counts.get(f["path"], ("0", "0"))
            f["add"] = int(a) if a.isdigit() else None    # None: binary
            f["del"] = int(d) if d.isdigit() else None
    for f in files:
        if f["status"] == "?":                    # new file: every line counts as added
            full = os.path.join(root, f["path"])
            try:
                if os.path.getsize(full) > 1_000_000:
                    f["add"] = None
                    continue
                with open(full, "rb") as fh:
                    data = fh.read()
                f["add"] = None if b"\0" in data[:8192] else data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
            except OSError:
                f["add"] = 0
    return {"repo": True, "root": root, "branch": branch, "upstream": upstream,
            "ahead": ahead, "behind": behind, "files": files, "clean": not files}


async def diff_impl(path: str, rel: str) -> dict:
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    rel = _rel_ok(root, rel)
    if rel is None:
        return {"error": "Bad file path"}
    rc, _, _ = await _git(root, "ls-files", "--error-unmatch", "--", rel)
    tracked = rc == 0
    if tracked:
        rc, out, serr = await _git(root, "diff", "HEAD", "--no-ext-diff", "-U4", "--", rel)
        if rc != 0:                                   # no commits yet
            rc, out, serr = await _git(root, "diff", "--cached", "--no-ext-diff", "-U4", "--", rel)
    else:
        rc, out, serr = await _git(root, "diff", "--no-index", "--no-ext-diff", "-U4", "--", os.devnull, rel)
        if rc == 1:
            rc = 0
    if rc != 0:
        return {"error": serr or "Could not read the diff"}
    truncated = len(out) > DIFF_LIMIT
    return {"path": rel, "diff": out[:DIFF_LIMIT], "truncated": truncated, "untracked": not tracked}


async def commit_impl(path: str, message: str, files: list) -> dict:
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    message = (message or "").strip()
    if not message:
        return {"error": "Write a commit message first"}
    rels = []
    for f in files or []:
        r = _rel_ok(root, f)
        if r is None:
            return {"error": "Bad file path"}
        rels.append(r)
    if not rels:
        return {"error": "Pick at least one file"}
    # Stage what exists (or is still in the index). A path that is already fully gone,
    # such as the old name of a staged rename, has nothing to add; --only below handles it.
    addable = []
    for rel in rels:
        rc, _, _ = await _git(root, "ls-files", "--error-unmatch", "--", rel)
        if rc == 0 or os.path.lexists(os.path.join(root, rel)):
            addable.append(rel)
    if addable:
        rc, _, serr = await _git(root, "add", "-A", "--", *addable)
        if rc != 0:
            return {"error": serr or "git add failed"}
    rc, out, serr = await _git(root, "commit", "-m", message, "--only", "--", *rels, timeout=120)
    if rc != 0:
        return {"error": (serr or out).strip() or "Commit failed"}
    rc, short, _ = await _git(root, "rev-parse", "--short", "HEAD")
    return {"ok": True, "commit": short.strip()}


async def restore_impl(path: str, files: list) -> dict:
    """Throw away changes to the listed files; untracked files are deleted."""
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    if not files:
        return {"error": "Pick at least one file"}
    rels = []
    for f in files:
        r = _rel_ok(root, f)
        if r is None:
            return {"error": "Bad file path"}
        rels.append(r)
    for rel in rels:
        rc, _, _ = await _git(root, "ls-files", "--error-unmatch", "--", rel)
        if rc != 0:
            full = os.path.join(root, rel)
            if os.path.isfile(full) and not os.path.islink(full):
                os.remove(full)
            continue
        rc, _, serr = await _git(root, "restore", "--source=HEAD", "--staged", "--worktree", "--", rel)
        if rc != 0:
            return {"error": serr or f"Could not restore {rel}"}
    return {"ok": True}


async def branches_impl(path: str) -> dict:
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    rc, out, serr = await _git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    if rc != 0:
        return {"error": serr}
    return {"branches": [b for b in out.splitlines() if b]}


async def switch_impl(path: str, branch: str, create: bool) -> dict:
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    branch = (branch or "").strip()
    rc, _, _ = await _git(root, "check-ref-format", "--branch", branch)
    if not branch or branch.startswith("-") or rc != 0:
        return {"error": "That is not a valid branch name"}
    args = ["switch", "-c", branch] if create else ["switch", branch]
    rc, out, serr = await _git(root, *args)
    if rc != 0:
        return {"error": serr or "Could not switch branch"}
    return {"ok": True}
