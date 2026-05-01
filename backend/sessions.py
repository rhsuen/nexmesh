import json
import os
import time
from typing import Optional

CLAUDE_PROJECTS_DIR = "/home/youruser/.claude/projects"
CODEX_SESSIONS_DIR = "/home/youruser/.codex/sessions"

# mtime-based cache: invalidates when any session file changes
_sessions_cache: dict = {"mtime_sig": None, "sessions": None}


def _projects_mtime_sig() -> tuple:
    """Return a signature of all session file mtimes across all project dirs."""
    sig = []
    try:
        for project_dir in sorted(os.listdir(CLAUDE_PROJECTS_DIR)):
            project_path = os.path.join(CLAUDE_PROJECTS_DIR, project_dir)
            if not os.path.isdir(project_path):
                continue
            for fname in sorted(os.listdir(project_path)):
                if fname.endswith(".jsonl"):
                    try:
                        sig.append(os.path.getmtime(os.path.join(project_path, fname)))
                    except OSError:
                        pass
    except OSError:
        pass
    return tuple(sig)


def _find_last_prompt(path: str) -> str:
    """Scan file backward in 64KB chunks to find the last last-prompt entry."""
    chunk_size = 65536
    with open(path, "rb") as f:
        f.seek(0, 2)
        file_size = f.tell()
        pos = file_size
        leftover = b""
        while pos > 0:
            read_size = min(chunk_size, pos)
            pos -= read_size
            f.seek(pos)
            chunk = f.read(read_size) + leftover
            lines = chunk.split(b"\n")
            # leftover = partial first line (don't parse yet)
            leftover = lines[0]
            for line in reversed(lines[1:]):
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("type") == "last-prompt":
                    return d.get("lastPrompt", "")
    return ""


def _project_dir_to_cwd(project_dir_name: str) -> str:
    """Reverse-engineer the cwd from a Claude project directory name.

    Claude converts cwd to project dir by replacing '/' with '-' (with a leading '-').
    We resolve ambiguity by checking which paths actually exist on disk.
    """
    if not project_dir_name.startswith("-"):
        return ""
    # Strip leading "-", prepend "/" to start building the path
    parts = project_dir_name[1:].split("-")

    def find_path(current: str, remaining: list) -> Optional[str]:
        if not remaining:
            return current if os.path.isdir(current) else None
        # Try consuming 1..n consecutive parts as one directory component
        for n in range(1, len(remaining) + 1):
            name = "-".join(remaining[:n])
            candidate = os.path.join(current, name)
            if os.path.isdir(candidate):
                result = find_path(candidate, remaining[n:])
                if result is not None:
                    return result
        return None

    return find_path("/", parts) or ""


def _extract_claude_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        return "\n".join(p for p in parts if p)
    return ""


def list_claude_sessions() -> list:
    global _sessions_cache
    sig = _projects_mtime_sig()
    if _sessions_cache["mtime_sig"] == sig and _sessions_cache["sessions"] is not None:
        return _sessions_cache["sessions"]

    sessions = []
    if not os.path.isdir(CLAUDE_PROJECTS_DIR):
        return sessions
    for project_dir in os.listdir(CLAUDE_PROJECTS_DIR):
        project_path = os.path.join(CLAUDE_PROJECTS_DIR, project_dir)
        if not os.path.isdir(project_path):
            continue
        cwd = _project_dir_to_cwd(project_dir)
        for fname in os.listdir(project_path):
            if not fname.endswith(".jsonl"):
                continue
            session_id = fname[:-6]
            fpath = os.path.join(project_path, fname)
            try:
                st = os.stat(fpath)
                last_prompt = _find_last_prompt(fpath)
                if last_prompt:
                    sessions.append({
                        "session_id": session_id,
                        "last_prompt": last_prompt,
                        "modified": int(st.st_mtime),
                        "cwd": cwd,
                        "source": "claude",
                        "source_label": "Claude",
                    })
            except Exception:
                continue

    _sessions_cache["mtime_sig"] = sig
    _sessions_cache["sessions"] = sessions
    return sessions


def list_codex_sessions() -> list:
    sessions = []
    if not os.path.isdir(CODEX_SESSIONS_DIR):
        return sessions
    for root, _, files in os.walk(CODEX_SESSIONS_DIR):
        for fname in files:
            if not fname.endswith(".jsonl"):
                continue
            fpath = os.path.join(root, fname)
            try:
                st = os.stat(fpath)
                session_id = ""
                last_prompt = ""
                cwd = ""
                with open(fpath, "r", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            d = json.loads(line)
                        except Exception:
                            continue
                        if d.get("type") == "session_meta":
                            payload = d.get("payload") or {}
                            session_id = payload.get("id", "")
                            cwd = payload.get("cwd", "")
                        elif d.get("type") == "response_item":
                            payload = d.get("payload") or {}
                            if payload.get("type") == "message" and payload.get("role") == "user":
                                for block in payload.get("content") or []:
                                    if block.get("type") in ("input_text", "text") and block.get("text"):
                                        last_prompt = block["text"]
                                        break
                        if session_id and last_prompt:
                            break
                if session_id and last_prompt:
                    sessions.append({
                        "session_id": session_id,
                        "last_prompt": last_prompt,
                        "modified": int(st.st_mtime),
                        "cwd": cwd,
                        "source": "codex",
                        "source_label": "Codex",
                    })
            except Exception:
                continue
    return sessions


def find_claude_session_file(session_id: str) -> tuple:
    """Return (file_path, project_cwd) for the given session ID."""
    fname = session_id + ".jsonl"
    real_projects = os.path.realpath(CLAUDE_PROJECTS_DIR)
    for project_dir in os.listdir(CLAUDE_PROJECTS_DIR):
        project_path = os.path.join(CLAUDE_PROJECTS_DIR, project_dir)
        if not os.path.isdir(project_path):
            continue
        fpath = os.path.join(project_path, fname)
        if os.path.isfile(fpath):
            real = os.path.realpath(fpath)
            if real.startswith(real_projects):
                return real, _project_dir_to_cwd(project_dir)
    raise FileNotFoundError(f"No conversation found with session ID: {session_id}")


def find_codex_session_file(session_id: str) -> Optional[str]:
    if not os.path.isdir(CODEX_SESSIONS_DIR):
        return None
    suffix = f"-{session_id}.jsonl"
    for root, _, files in os.walk(CODEX_SESSIONS_DIR):
        for fname in files:
            if fname.endswith(suffix):
                return os.path.join(root, fname)
    return None


_INTERNAL_PREFIXES = (
    "<local-command-caveat>",
    "<command-name>",
    "<environment_context>",
    "<user-prompt-submit-hook>",
    "<system-reminder>",
)

def _is_internal_message(text: str) -> bool:
    stripped = text.lstrip()
    return any(stripped.startswith(p) for p in _INTERNAL_PREFIXES)


def load_claude_history(path: str) -> list:
    messages = []
    with open(path, "r", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            if t == "user":
                text = _extract_claude_text((d.get("message") or {}).get("content", ""))
                if text and not _is_internal_message(text):
                    messages.append({"role": "user", "text": text})
            elif t == "assistant":
                blocks = []
                for block in (d.get("message") or {}).get("content", []):
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "text" and block.get("text"):
                        blocks.append({"type": "text", "text": block["text"]})
                    elif block.get("type") == "tool_use":
                        blocks.append({"type": "tool_use", "name": block.get("name", ""), "input": block.get("input", {})})
                if blocks:
                    messages.append({"role": "assistant", "blocks": blocks})
    return messages


def load_codex_history(path: str) -> list:
    messages = []
    with open(path, "r", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") != "response_item":
                continue
            payload = d.get("payload") or {}
            if payload.get("type") != "message":
                continue
            role = payload.get("role")
            content = payload.get("content") or []
            if role == "user":
                parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") in ("input_text", "text")]
                text = "\n".join(p for p in parts if p)
                if text:
                    messages.append({"role": "user", "text": text})
            elif role == "assistant":
                blocks = []
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") in ("output_text", "text") and block.get("text"):
                        blocks.append({"type": "text", "text": block["text"]})
                if blocks:
                    messages.append({"role": "assistant", "blocks": blocks})
    return messages
