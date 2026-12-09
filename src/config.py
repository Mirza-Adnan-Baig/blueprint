"""
Single place where settings are read. Loads .env before anything else reads
os.environ, so every module sees the same values regardless of import order.
Relative paths are resolved against the repo root, not the current working
directory, so the service behaves the same whether it's started from
Terminal or from a launchd job.

Every setting here is explained for a human in SETTINGS.md.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")


def _path(name: str, default: str) -> Path:
    p = Path(os.environ.get(name, default)).expanduser()
    return p if p.is_absolute() else REPO_ROOT / p


def _bool(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")

# The model that answers everything: routing, code, text answers and chat.
# FALLBACK_MODEL is an optional second model for the dropdown; empty (the
# default) means none is installed, and a request for it uses MAIN_MODEL.
MAIN_MODEL = os.environ.get("MAIN_MODEL", "qwen4:35b-a3b-nvfp4")

# The name the assistant gives itself. Empty = the name shown in Open WebUI
# (WEBUI_NAME), so the chat and the page use the same name.
ASSISTANT_NAME = (os.environ.get("ASSISTANT_NAME", "").strip()
                  or os.environ.get("WEBUI_NAME", "").strip() or "Document Assistant")
FALLBACK_MODEL = os.environ.get("FALLBACK_MODEL", "").strip()
MODEL_CHOICES = {"main": MAIN_MODEL, **({"fallback": FALLBACK_MODEL} if FALLBACK_MODEL else {})}

# Context window per request, in tokens. Big documents never go into the
# prompt whole (tables live in DuckDB, long text is searched first), so this
# only has to hold the question, a short history and the relevant parts.
NUM_CTX = int(os.environ.get("NUM_CTX", "131072"))

# How many answers Ollama works on at the same time (set for Ollama by the
# setup script; read here so the status knows when a question has to wait).
_parallel = os.environ.get("OLLAMA_NUM_PARALLEL", "1").strip()
OLLAMA_NUM_PARALLEL = max(1, int(_parallel)) if _parallel.isdigit() else 1

# Thinking mode when the Pipe doesn't say otherwise: off, low or high.
THINKING_DEFAULT = os.environ.get("THINKING_DEFAULT", "off").strip().lower()

# Text documents: up to this many characters go to the model in full. A
# longer document is searched first and only the best sections are sent.
# About 4 characters per token, so 240000 characters is roughly 60000
# tokens, half of NUM_CTX, leaving room for the answer and the history.
TEXT_FULL_BUDGET_CHARS = int(os.environ.get("TEXT_FULL_BUDGET_CHARS", "240000"))

# The chat so far goes along with each question (chat_memory.py, about 4
# characters per token). Answers in conversation and from document text get
# the most (HISTORY_BUDGET_CHARS, 48000 is about 12000 tokens); choosing the
# documents and writing table code get a short version
# (HISTORY_ROUTER_CHARS), because those steps only need to know what the
# user means, and every token there costs waiting time.
# The newest HISTORY_MESSAGES messages always go along almost whole.
HISTORY_MESSAGES = int(os.environ.get("HISTORY_MESSAGES", "6"))
HISTORY_BUDGET_CHARS = int(os.environ.get("HISTORY_BUDGET_CHARS", "48000"))
HISTORY_ROUTER_CHARS = int(os.environ.get("HISTORY_ROUTER_CHARS", "12000"))

# Compaction: once a chat is longer than this share of HISTORY_BUDGET_CHARS,
# its older part is summarised in the background (when no question is
# waiting) and the summary goes along instead of the old messages. The
# questions themselves are always listed, with their times.
COMPACT_AT = float(os.environ.get("COMPACT_AT", "0.75"))
SUMMARY_MAX_CHARS = int(os.environ.get("SUMMARY_MAX_CHARS", "6000"))

# Longest reply per step, in tokens (num_predict). Thinking gets
# THINKING_EXTRA_TOKENS more on top. 0 = no limit.
MAX_TOKENS_ROUTER = int(os.environ.get("MAX_TOKENS_ROUTER", "1024"))
MAX_TOKENS_CODE = int(os.environ.get("MAX_TOKENS_CODE", "4096"))
MAX_TOKENS_ANSWER = int(os.environ.get("MAX_TOKENS_ANSWER", "6144"))
THINKING_EXTRA_TOKENS = int(os.environ.get("THINKING_EXTRA_TOKENS", "16384"))

STORAGE_DIR = _path("STORAGE_DIR", "storage/ingested")
DUCKDB_DIR = _path("DUCKDB_DIR", "storage/duckdb")
EXPORT_DIR = _path("EXPORT_DIR", "storage/exports")
MEMORY_DIR = _path("MEMORY_DIR", "storage/chat_memory")
LOG_FILE = _path("LOG_FILE", "logs/pipeline.log")

# Upload limits: a clear message instead of an endless wait.
MAX_UPLOAD_MB = float(os.environ.get("MAX_UPLOAD_MB", "200"))
MAX_PDF_PAGES = int(os.environ.get("MAX_PDF_PAGES", "1500"))

# OCR for scanned pages and photos: "auto" uses Apple's built-in text
# recognition on a Mac, "off" switches OCR off.
OCR_MODE = os.environ.get("OCR_MODE", "auto").strip().lower()
OCR_LANGUAGES = [s.strip() for s in os.environ.get("OCR_LANGUAGES", "de-DE,en-US").split(",") if s.strip()]

SANDBOX_TIMEOUT_SECONDS = int(os.environ.get("SANDBOX_TIMEOUT_SECONDS", "60"))
SANDBOX_MEMORY_LIMIT_GB = float(os.environ.get("SANDBOX_MEMORY_LIMIT_GB", "8"))
SANDBOX_MAX_CONCURRENT = int(os.environ.get("SANDBOX_MAX_CONCURRENT", "1"))
DUCKDB_MEMORY_LIMIT = os.environ.get("DUCKDB_MEMORY_LIMIT", "6GB")

# How many result rows reach the answer prompt (the full count is always
# reported alongside, and the full result can be downloaded as a file).
MAX_RESULT_ROWS = int(os.environ.get("MAX_RESULT_ROWS", "200"))

# How to read a number like "1.234" when a column gives no other clue:
# "german" -> 1234 (thousands dot), "us" -> 1.234 (decimal point).
NUMBER_FORMAT_DEFAULT = os.environ.get("NUMBER_FORMAT_DEFAULT", "german").lower()

# Automatic deletion of the pipeline's copies of uploaded documents, in
# hours. 0 = never delete (testing phase). See STORAGE.md.
GC_MAX_AGE_HOURS = float(os.environ.get("GC_MAX_AGE_HOURS", "0"))
# Generated download files (CSV/Excel) are deleted after this many hours.
EXPORT_MAX_AGE_HOURS = float(os.environ.get("EXPORT_MAX_AGE_HOURS", "72"))

# Disk warning (scripts/storage_report.py --check, run weekly).
DISK_WARN_PERCENT = float(os.environ.get("DISK_WARN_PERCENT", "80"))
ALERT_EMAIL_TO = os.environ.get("ALERT_EMAIL_TO", "").strip()
SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", "").strip() or SMTP_USER
SMTP_STARTTLS = _bool("SMTP_STARTTLS", "true")

OPENWEBUI_DATA_DIR = _path("OPENWEBUI_DATA_DIR", "~/open-webui-data")

for _d in (STORAGE_DIR, DUCKDB_DIR, EXPORT_DIR, MEMORY_DIR, LOG_FILE.parent):
    _d.mkdir(parents=True, exist_ok=True)
