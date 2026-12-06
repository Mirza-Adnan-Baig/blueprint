"""
Which documents belong to which chat.

storage/duckdb/registry.json remembers:

  sources   file fingerprint (SHA-256 of the content) -> doc_id
            so the same file is never read twice, whoever uploads it
  docs      doc_id -> file name, type, when it was read
  chats     chat_id -> the chat's documents in upload order

A chat can hold any number of documents. Questions go to the newest one
unless the user names another, or the routing step decides a question
needs several (see pipeline_api.py). Documents are tied to chats, so one
user's chat never sees another chat's documents.

Survives restarts of this service and of Open WebUI.
"""

from __future__ import annotations

import json
import logging
import threading
import time

import config

logger = logging.getLogger("pipeline")

_lock = threading.Lock()


def _path():
    return config.DUCKDB_DIR / "registry.json"


def _load() -> dict:
    path = _path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {
                "sources": data.get("sources", {}),
                "docs": data.get("docs", {}),
                "chats": data.get("chats", {}),
            }
        except (json.JSONDecodeError, OSError):
            logger.exception("registry.json unreadable, starting a fresh one")
    return {"sources": {}, "docs": {}, "chats": {}}


def _save(registry: dict) -> None:
    path = _path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(registry, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _exists(doc_id: str) -> bool:
    return (config.DUCKDB_DIR / f"{doc_id}.duckdb").exists()


def known_source(source_id: str | None) -> str | None:
    """doc_id for a file fingerprint, only if its database still exists."""
    if not source_id:
        return None
    with _lock:
        doc_id = _load()["sources"].get(source_id)
    return doc_id if doc_id and _exists(doc_id) else None


def remember(source_id: str | None, chat_id: str | None, doc_id: str, name: str, source_type: str = "") -> None:
    with _lock:
        registry = _load()
        if source_id:
            registry["sources"][source_id] = doc_id
        registry["docs"].setdefault(doc_id, {"name": name, "type": source_type, "added": time.time()})
        if chat_id:
            entries = [e for e in registry["chats"].get(chat_id, []) if e["doc_id"] != doc_id]
            # The newest upload goes last; a re-attached file moves to the end.
            entries.append({"doc_id": doc_id, "name": name, "added": time.time()})
            registry["chats"][chat_id] = entries
        _save(registry)


def chat_documents(chat_id: str | None) -> tuple[list[dict], list[dict]]:
    """(available, missing) documents of a chat, oldest first. Missing ones
    were deleted by a cleanup and must be uploaded again."""
    if not chat_id:
        return [], []
    with _lock:
        entries = list(_load()["chats"].get(chat_id, []))
    available = [e for e in entries if _exists(e["doc_id"])]
    missing = [e for e in entries if not _exists(e["doc_id"])]
    return available, missing


def prune() -> int:
    """Forget files whose database was deleted. Chats keep listing them as
    missing, so the user is asked to upload them again instead of the
    question silently going to another document."""
    with _lock:
        registry = _load()
        before = len(registry["sources"])
        registry["sources"] = {k: d for k, d in registry["sources"].items() if _exists(d)}
        registry["docs"] = {d: v for d, v in registry["docs"].items() if _exists(d)}
        _save(registry)
        return before - len(registry["sources"])
