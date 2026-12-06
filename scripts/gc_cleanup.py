"""
Automatic housekeeping, run every hour by a background service.

1. Download files (CSV/Excel made for users) older than EXPORT_MAX_AGE_HOURS
   are deleted. The user's copy in Open WebUI is not affected.
2. The pipeline's copies of uploaded documents older than GC_MAX_AGE_HOURS
   are deleted, with their databases. GC_MAX_AGE_HOURS=0 (the default
   during testing) means never: documents stay until you clean up by hand
   (scripts/cleanup_old.py, see STORAGE.md).

3. Service logs bigger than 20 MB are cut down to their last 2 MB (the
   pipeline's own log rotates by itself).

A chat whose document was deleted asks the user to upload it again.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
import registry  # noqa: E402


def remove_document(doc_id: str) -> None:
    for f in config.STORAGE_DIR.glob(f"{doc_id}_*"):
        f.unlink(missing_ok=True)
    for f in config.DUCKDB_DIR.glob(f"{doc_id}.duckdb*"):
        f.unlink(missing_ok=True)


LOG_LIMIT = 20 * 1024 * 1024
LOG_KEEP = 2 * 1024 * 1024


def trim_logs() -> int:
    """The background services write their console output to log files
    that are never rotated. Cut any that passes 20 MB down to its last
    2 MB. Safe while the service runs: it writes in append mode."""
    logs = [config.LOG_FILE.parent / n for n in ("service.log", "ollama.log", "gc.log", "storage.log")]
    logs.append(config.OPENWEBUI_DATA_DIR / "openwebui.log")
    trimmed = 0
    for log in logs:
        try:
            if not log.is_file() or log.stat().st_size <= LOG_LIMIT:
                continue
            with open(log, "rb") as f:
                f.seek(-LOG_KEEP, 2)
                tail = f.read()
            tail = tail[tail.find(b"\n") + 1:]
            with open(log, "r+b") as f:
                f.truncate(0)
                f.write(b"[older lines removed by gc_cleanup]\n" + tail)
            trimmed += 1
        except OSError:
            pass
    return trimmed


def run() -> None:
    now = time.time()
    logs = trim_logs()

    exports = 0
    for f in config.EXPORT_DIR.glob("*__*"):
        if f.is_file() and now - f.stat().st_mtime > config.EXPORT_MAX_AGE_HOURS * 3600:
            f.unlink(missing_ok=True)
            exports += 1

    documents = 0
    if config.GC_MAX_AGE_HOURS > 0:
        cutoff = now - config.GC_MAX_AGE_HOURS * 3600
        for f in config.STORAGE_DIR.glob("*_*"):
            if f.is_file() and f.stat().st_mtime < cutoff:
                remove_document(f.name.split("_", 1)[0])
                documents += 1
        registry.prune()

    age = "never (GC_MAX_AGE_HOURS=0)" if config.GC_MAX_AGE_HOURS <= 0 else f"after {config.GC_MAX_AGE_HOURS:g}h"
    print(f"{time.strftime('%Y-%m-%d %H:%M')} gc_cleanup: {exports} old download file(s) removed; "
          f"{documents} document(s) removed; {logs} log(s) trimmed; documents are deleted {age}")


if __name__ == "__main__":
    run()
