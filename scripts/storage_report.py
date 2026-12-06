"""
How much disk space everything uses, and a warning when the disk fills up.

  uv run python scripts/storage_report.py              show the report
  uv run python scripts/storage_report.py --check      report, and warn if the
                                                       disk is fuller than
                                                       DISK_WARN_PERCENT
  uv run python scripts/storage_report.py --test-email send a test email

A background service runs --check every Monday at 9:00 (set up by
scripts/setup_mac.sh). The report is always saved to
logs/storage_report.txt. A warning appears as a Mac notification, in
logs/storage.log, and by email if the SMTP_ settings in .env are filled
in (STORAGE.md explains them).
"""

from __future__ import annotations

import argparse
import shutil
import smtplib
import sqlite3
import subprocess
import sys
import time
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402

HOME = Path.home()


def folder_size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for f in path.rglob("*"):
        try:
            if f.is_file() and not f.is_symlink():
                total += f.stat().st_size
        except OSError:
            pass
    return total


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def openwebui_counts(db: Path) -> list[str]:
    if not db.exists():
        return ["Open WebUI database not found"]
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        users = con.execute("SELECT COUNT(*) FROM user").fetchone()[0]
        chats, oldest = con.execute("SELECT COUNT(*), MIN(updated_at) FROM chat").fetchone()
        files = con.execute("SELECT COUNT(*) FROM file").fetchone()[0]
        con.close()
    except sqlite3.Error as e:
        return [f"Open WebUI database could not be read: {e}"]
    lines = [f"Accounts: {users}   Chats: {chats}   Uploaded files: {files}"]
    if oldest:
        seconds = oldest / 1e9 if oldest > 1e15 else oldest / 1e3 if oldest > 1e12 else oldest
        lines.append(f"Oldest chat last used: {time.strftime('%Y-%m-%d', time.localtime(seconds))}")
    return lines


def build_report() -> tuple[str, float]:
    disk = shutil.disk_usage(HOME)
    percent = disk.used / disk.total * 100
    webui = config.OPENWEBUI_DATA_DIR
    parts = [
        ("Open WebUI: uploaded files", webui / "uploads"),
        ("Open WebUI: database (chats, users)", webui / "webui.db"),
        ("Open WebUI: cache", webui / "cache"),
        ("Pipeline: document copies", config.STORAGE_DIR),
        ("Pipeline: document databases", config.DUCKDB_DIR),
        ("Pipeline: download files", config.EXPORT_DIR),
        ("Logs", config.LOG_FILE.parent),
        ("AI models (Ollama)", HOME / ".ollama" / "models"),
        ("Docling models", HOME / ".cache" / "docling"),
        ("Other model files (Hugging Face cache)", HOME / ".cache" / "huggingface"),
    ]
    lines = [
        f"Storage report {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"Disk: {human(disk.used)} used of {human(disk.total)} ({percent:.0f}%), {human(disk.free)} free",
        f"Warning level: {config.DISK_WARN_PERCENT:.0f}%",
        "",
    ]
    width = max(len(p[0]) for p in parts)
    for label, path in parts:
        lines.append(f"  {label.ljust(width)}  {human(folder_size(path)).rjust(9)}")
    lines += [""] + openwebui_counts(webui / "webui.db")
    return "\n".join(lines), percent


def notify_mac(title: str, message: str) -> None:
    if sys.platform != "darwin":
        return
    script = f'display notification "{message}" with title "{title}" sound name "Basso"'
    subprocess.run(["osascript", "-e", script], check=False, capture_output=True)


def send_email(subject: str, body: str) -> bool:
    if not (config.SMTP_HOST and config.ALERT_EMAIL_TO and config.SMTP_FROM):
        return False
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config.SMTP_FROM
    message["To"] = config.ALERT_EMAIL_TO
    message.set_content(body)
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as smtp:
        if config.SMTP_STARTTLS:
            smtp.starttls()
        if config.SMTP_USER:
            smtp.login(config.SMTP_USER, config.SMTP_PASSWORD)
        smtp.send_message(message)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="warn if the disk is fuller than DISK_WARN_PERCENT")
    parser.add_argument("--test-email", action="store_true", help="send a test email with the current report")
    args = parser.parse_args()

    report, percent = build_report()
    print(report)
    (config.LOG_FILE.parent / "storage_report.txt").write_text(report + "\n", encoding="utf-8")

    if args.test_email:
        try:
            sent = send_email("Document assistant: test email", report)
        except Exception as e:
            print(f"\nEmail FAILED: {e}")
            return 1
        print("\nTest email sent." if sent else "\nEmail is not set up: fill in ALERT_EMAIL_TO and the SMTP_ settings in .env.")
        return 0

    if args.check:
        log = config.LOG_FILE.parent / "storage.log"
        stamp = time.strftime("%Y-%m-%d %H:%M")
        if percent >= config.DISK_WARN_PERCENT:
            text = f"Disk {percent:.0f}% full. Clean up old chats and documents (STORAGE.md)."
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"{stamp} WARNING {text}\n")
            notify_mac("Document assistant: disk almost full", text)
            try:
                send_email("Document assistant: disk almost full", text + "\n\n" + report)
            except Exception as e:
                with open(log, "a", encoding="utf-8") as f:
                    f.write(f"{stamp} email failed: {e}\n")
        else:
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"{stamp} ok, disk {percent:.0f}% full\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
