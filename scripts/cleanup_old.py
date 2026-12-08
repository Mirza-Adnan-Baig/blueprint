"""
Delete old chats, old uploaded files and old documents to free disk space.

  uv run python scripts/cleanup_old.py --days 180            only SHOWS what would go
  uv run python scripts/cleanup_old.py --days 180 --apply    deletes it (asks first)

What counts as old:
  chats       not used for more than --days days. Pinned chats are kept
              (users can pin a chat they want to keep).
  files       files uploaded to Open WebUI more than --days days ago that no
              remaining chat uses any more.
  documents   the pipeline's copies and databases of documents read more
              than --days days ago. A chat that still needs one asks the
              user to upload it again.
  summaries   notes kept for long chats (compaction.py) of deleted chats
              and of chats not used for more than --days days.

With --apply it first makes a backup copy of Open WebUI's database (the
newest 3 backups are kept in ~/open-webui-data/backups), stops Open WebUI
for a few seconds, deletes, and starts it again. Users, settings and the
function are never touched. STORAGE.md explains all of it.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import compaction  # noqa: E402
import config  # noqa: E402
import registry  # noqa: E402
from gc_cleanup import remove_document  # noqa: E402

AGENT = "com.docintel.openwebui"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{AGENT}.plist"


def _unit(con) -> float:
    """Open WebUI stores times as epoch seconds; older or newer versions
    may use milliseconds or nanoseconds. Find out from the data."""
    value = con.execute("SELECT MAX(updated_at) FROM chat").fetchone()[0] or 0
    return 1e9 if value > 1e15 else 1e3 if value > 1e12 else 1.0


def plan(db: Path, cutoff: float):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    unit = _unit(con)
    limit = cutoff * unit
    chats = con.execute(
        "SELECT id FROM chat WHERE updated_at < ? AND COALESCE(pinned, 0) = 0", (limit,)
    ).fetchall()
    chat_ids = {c[0] for c in chats}
    file_unit = unit
    files = con.execute(
        """
        SELECT id, path FROM file
        WHERE created_at < ?
          AND id NOT IN (SELECT file_id FROM knowledge_file)
          AND id NOT IN (SELECT file_id FROM chat_file WHERE chat_id NOT IN (SELECT id FROM chat WHERE updated_at < ? AND COALESCE(pinned, 0) = 0))
        """,
        (cutoff * file_unit, limit),
    ).fetchall()
    con.close()
    return chat_ids, files


def old_documents(cutoff: float) -> set[str]:
    return {
        f.name.split("_", 1)[0]
        for f in config.STORAGE_DIR.glob("*_*")
        if f.is_file() and f.stat().st_mtime < cutoff
    }


def launchctl(*args: str) -> None:
    if sys.platform == "darwin":
        subprocess.run(["launchctl", *args], check=False, capture_output=True)


def backup(db: Path) -> Path:
    folder = db.parent / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"webui-{time.strftime('%Y%m%d-%H%M%S')}.db"
    shutil.copy2(db, target)
    for old in sorted(folder.glob("webui-*.db"))[:-3]:
        old.unlink()
    return target


def apply(db: Path, chat_ids: set[str], files: list, documents: set[str], cutoff: float = 0) -> None:
    if chat_ids or files:
        clean_openwebui(db, chat_ids, files)
    compaction.remove(chat_ids)
    if cutoff:
        compaction.remove_older_than(cutoff)
    for doc_id in documents:
        remove_document(doc_id)
    registry.prune()


def clean_openwebui(db: Path, chat_ids: set[str], files: list) -> None:
    uid = str(os.getuid()) if hasattr(os, "getuid") else ""
    print("Stopping Open WebUI ...")
    launchctl("bootout", f"gui/{uid}", str(PLIST))
    time.sleep(3)
    try:
        print(f"Backup: {backup(db)}")
        con = sqlite3.connect(db)
        con.execute("PRAGMA foreign_keys = ON")
        con.executemany("DELETE FROM chat WHERE id = ?", [(c,) for c in chat_ids])
        try:
            con.execute("DELETE FROM chat_views WHERE chat_id NOT IN (SELECT id FROM chat)")
        except sqlite3.Error:
            pass
        uploads = db.parent / "uploads"
        for file_id, path in files:
            con.execute("DELETE FROM file WHERE id = ?", (file_id,))
            if path:
                candidate = Path(path)
                for p in (candidate, uploads / candidate.name):
                    if p.is_file():
                        p.unlink()
                        break
        con.commit()
        con.execute("VACUUM")
        con.close()
    finally:
        print("Starting Open WebUI again ...")
        launchctl("bootstrap", f"gui/{uid}", str(PLIST))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, required=True, help="delete what is older than this many days")
    parser.add_argument("--apply", action="store_true", help="really delete (without it, only show)")
    parser.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    parser.add_argument("--keep-chats", action="store_true", help="only clean up the pipeline's documents")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be at least 1")

    cutoff = time.time() - args.days * 86400
    db = config.OPENWEBUI_DATA_DIR / "webui.db"
    chat_ids, files = (set(), [])
    if not args.keep_chats:
        if db.exists():
            chat_ids, files = plan(db, cutoff)
        else:
            print(f"(Open WebUI database not found at {db}, skipping chats and files)")
    documents = old_documents(cutoff)

    print(f"Older than {args.days} days (before {time.strftime('%Y-%m-%d', time.localtime(cutoff))}):")
    print(f"  chats (not pinned):        {len(chat_ids)}")
    print(f"  uploaded files in no chat: {len(files)}")
    print(f"  pipeline documents:        {len(documents)}")
    if not args.apply:
        print("\nNothing was deleted. Add --apply to delete these.")
        return 0
    if not (chat_ids or files or documents):
        print("\nNothing to delete.")
        return 0
    if not args.yes:
        answer = input("\nThis cannot be undone (except from the database backup). Type yes to delete: ")
        if answer.strip().lower() != "yes":
            print("Cancelled, nothing was deleted.")
            return 1
    apply(db, chat_ids, files, documents, cutoff)
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
