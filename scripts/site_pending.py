"""Local history of incomplete extension jobs."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
STATE = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
FILE = STATE / "extension-panel" / hashlib.sha256(str(ROOT).encode()).hexdigest()[:16] / "pending.json"
LOCK = threading.RLock()
PLATFORMS = ("mihon", "usagi")


def safe_url(value: str) -> str:
    try:
        url = urlsplit(value if "://" in value else "https://" + value)
        if url.scheme in ("http", "https") and url.hostname:
            return urlunsplit((url.scheme, url.hostname.lower(), url.path or "/", "", ""))
    except ValueError:
        pass
    return ""


def safe_message(value: str) -> str:
    value = re.sub(r"https?://[^\s<>'\"]+", lambda match: safe_url(match[0]) or "[URL]", value)
    value = re.sub(r"(?i)\b(?:bearer\s+|(?:token|cookie|password|authorization)\s*[:=]\s*)\S+", "[redigido]", value)
    value = re.sub(r"\b(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]+", "[redigido]", value)
    return " ".join(value.split())[:600]


def load() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8")) if FILE.is_file() else {}


@contextmanager
def writer_lock():
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with FILE.with_suffix(".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def save(records: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=FILE.parent, delete=False) as output:
        temporary = Path(output.name)
        json.dump(records, output, ensure_ascii=False, indent=2)
    try:
        temporary.replace(FILE)
    finally:
        temporary.unlink(missing_ok=True)


def record(platform: str, outcome: dict, options: dict | None = None, *, identifier: str = "", checkpoint: bool = False) -> None:
    original = safe_url(outcome.get("url", ""))
    normalized = safe_url(outcome.get("normalized", "")) or original
    module = outcome.get("module") or ""
    artifact = outcome.get("artifact") or ""
    key = normalized or module or Path(artifact).name
    if not key and not identifier:
        return
    failure = outcome.get("category")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with LOCK, writer_lock():
        records = load()
        key = identifier or next(
            (entry["id"] for entry in records.values() if entry["platform"] == platform and (
                normalized and entry["normalized"] == normalized or module and entry.get("module") == module
                or artifact and entry.get("artifact") == artifact
            )), f"{platform}:{key}",
        )
        old = records.get(key)
        if not failure and not old:
            return
        records[key] = {
            "id": key, "platform": platform, "url": original or (old or {}).get("url", ""),
            "normalized": normalized or (old or {}).get("normalized", ""),
            **{field: outcome.get(field) or (old or {}).get(field, "") for field in
               ("name", "language", "slug", "module", "theme", "artifact")},
            "first": old["first"] if old else now, "last": now,
            "attempts": (old["attempts"] if old else 0) + (0 if checkpoint else 1),
            "stage": outcome.get("stage", ""), "category": failure or "",
            "message": safe_message(outcome.get("error") or outcome.get("message") or ""),
            "status": "pending" if failure else "resolved",
            "options": {**(old or {}).get("options", {}), **(options or {})},
        }
        resolved = sorted((row for row in records.values() if row["status"] == "resolved"),
                          key=lambda row: row["last"], reverse=True)
        for row in resolved[100:]:
            del records[row["id"]]
        save(records)


def select(platform: str, ids: list[str] | None = None) -> list[dict]:
    with LOCK:
        rows = [row for row in load().values() if row["platform"] == platform and
                (ids is None or row["id"] in ids)]
    return sorted(rows, key=lambda row: row["last"], reverse=True)


def remove(platform: str, ids: list[str] | None) -> None:
    with LOCK, writer_lock():
        records = load()
        keys = {row["id"] for row in select(platform, ids) if row["status"] == "pending"}
        save({key: row for key, row in records.items() if key not in keys})


def export(rows: list[dict], detailed: bool) -> bytes:
    pending = [row for row in rows if row["status"] == "pending"]
    if detailed:
        return json.dumps(pending, ensure_ascii=False, indent=2).encode("utf-8")
    urls = dict.fromkeys(row["url"] for row in pending if row["url"])
    return "".join(url + "\n" for url in urls).encode("utf-8")
