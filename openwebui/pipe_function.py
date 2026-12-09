"""
title: Document Intelligence
description: Answers questions about uploaded documents (PDF, Excel, CSV, Word, PowerPoint, images) with exact calculations, using the local pipeline service.

Paste this whole file into Open WebUI: Admin Panel -> Functions -> New
Function, with the function ID document_intelligence (SETUP.md step 8).
Only this one file is needed there. The pipeline service runs separately.

What it does:

- It offers the main model (Qwen4) in the model dropdown, and a second
  model only when SHOW_FALLBACK is on and FALLBACK_MODEL is set in .env.
  The labels are settings (valves) of this function.
- It reads the uploaded files of a message and hands them to the pipeline
  service, then asks the question. A chat can hold many documents; the
  service decides which one a question is about, or asks back.
- The language of each question decides the language of the answer and of
  the status lines: English question -> English, German -> German.
- "Thinking" (valve) switches the model's thinking mode: off (fast,
  default), low or high (slower, more careful).
- Results the user asks to download (cleaned CSV, Excel extract) are put
  into Open WebUI's own file storage under the user's account and linked
  in the answer, so only that user can open them.

Why it is written this way:

- Open WebUI removes `files` and `chat_id` from `body` before a Pipe runs
  and passes them separately, as `__files__` and `__chat_id__`.
- It is an `async def` that returns the finished answer as one string. A
  sync generator would run on Open WebUI's event loop, so its blocking
  network calls would freeze Open WebUI for every user. Here, blocking
  calls run in a worker thread (asyncio.to_thread).
- Open WebUI's own background jobs (chat title, tags) also arrive here;
  they get an instant reply instead of a model call.
- Pictures (JPG, PNG, ...) arrive as data URLs inside the message, not as
  files. They are taken from there.
- A file already read is never read again: it is recognised by its content
  (a SHA-256 fingerprint).
"""

import asyncio
import base64
import glob
import hashlib
import json
import os
import re
import time

import requests
from pydantic import BaseModel, Field

_USER_QUERY = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.DOTALL)
_ATTACHED_FILES = re.compile(r"<attached_files>.*?</attached_files>\s*", re.DOTALL)
_DETAILS = re.compile(r"\s*<details>.*?</details>\s*", re.DOTALL)
_DATA_URL = re.compile(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)
_WORD = re.compile(r"[a-zäöüß]+", re.IGNORECASE)

# A small copy of the pipeline's language check (language.py), used only
# for the status lines and messages shown by this function.
_EN = set(
    "the a an is are what which who how many much where when why please show list give tell me my of on for with "
    "from to and or not does do did can could would should there this that it you your we all each total sum "
    "average count number file document table page explain translate mean summarize compare between only by "
    "per make create export hello hi thanks yes no have has find first last".split()
)
_DE = set(
    "der das den dem des ein eine einen und oder nicht ist sind wie viele welche welcher wer wo wann warum bitte "
    "zeige gib mir ich sie du wir mit für auf von zu zum zur im aus bei nach über alle insgesamt gesamt summe "
    "anzahl gibt haben hat kann datei dokument tabelle seite erkläre übersetze bedeutet vergleiche nur pro "
    "erstelle hallo danke ja nein auch diese erste letzte steht liste".split()
)

TEXT = {
    "de": {
        "no_question": "Bitte stellen Sie eine Frage.",
        "reading": "Dokument wird eingelesen: {name}",
        "waiting": "Warte auf die vorherige Frage eines Kollegen ...",
        "thinking": "Antwort wird erarbeitet",
        "still": "{step} (läuft seit {minutes} Min.)",
        "unreadable": "Die Datei {name} konnte nicht geöffnet werden. Bitte laden Sie sie erneut hoch.",
        "service_down": "Der Dokumenten-Dienst ist gerade nicht erreichbar. Bitte informieren Sie den Administrator.",
        "failed": "Das hat leider nicht geklappt: {detail}",
        "download_failed": "(Die Download-Datei konnte nicht bereitgestellt werden.)",
        "download": "Download:",
        "notes_one": "Hinweise zur Datei ({n})",
        "notes_many": "Hinweise zu den Dateien ({n})",
        "title": "Dokumentenfrage",
    },
    "en": {
        "no_question": "Please ask a question.",
        "reading": "Reading document: {name}",
        "waiting": "Waiting for a colleague's question to finish ...",
        "thinking": "Working on the answer",
        "still": "{step} (running for {minutes} min)",
        "unreadable": "The file {name} could not be opened. Please upload it again.",
        "service_down": "The document service is not reachable right now (administrator: see TROUBLESHOOTING.md).",
        "failed": "Sorry, that did not work: {detail}",
        "download_failed": "(The download file could not be provided.)",
        "download": "Download:",
        "notes_one": "Notes about the file ({n})",
        "notes_many": "Notes about the files ({n})",
        "title": "Document question",
    },
}

_TASK_REPLIES = {
    "query_generation": '{"queries": []}',
    "tags_generation": '{"tags": []}',
    "follow_up_generation": '{"follow_ups": []}',
    "autocomplete_generation": '{"text": ""}',
}


def detect_language(text: str, previous: str = "de") -> str:
    words = [w.lower() for w in _WORD.findall(text or "")]
    en = sum(1 for w in words if w in _EN)
    de = sum(1 for w in words if w in _DE)
    if en > de:
        return "en"
    if de > en:
        return "de"
    return previous


def _text_of(content) -> str:
    if isinstance(content, list):
        content = " ".join(
            part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"
        )
    return str(content or "")


def question_from(body: dict) -> str:
    """The user's actual question, even if Open WebUI wrapped it in a file
    context template (when "File Context" is accidentally left on)."""
    messages = body.get("messages") or []
    last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
    content = _ATTACHED_FILES.sub("", _text_of((last_user or {}).get("content")))
    match = _USER_QUERY.search(content)
    if match:
        content = match.group(1)
    elif "</context>" in content:
        content = content.rsplit("</context>", 1)[1]
    return content.strip()


def title_source(task_prompt: str) -> str:
    """For Open WebUI's title job: the user's first message. The job sends
    its own instructions with the chat inside <chat_history>, one line per
    message as "USER: ..." / "ASSISTANT: ..."."""
    history = task_prompt.rsplit("<chat_history>", 1)[-1].split("</chat_history>", 1)[0]
    match = re.search(r"^USER:\s*(.+)$", history, re.MULTILINE)
    if match:
        return match.group(1).strip()
    return "" if "<chat_history>" in task_prompt or task_prompt.lstrip().startswith("###") else task_prompt


def _clean_history_text(content) -> str:
    # The folded file notes under earlier answers are not part of the conversation.
    text = _DETAILS.sub("", _ATTACHED_FILES.sub("", _text_of(content)))
    if "</context>" in text:
        text = text.rsplit("</context>", 1)[1]
    return text.strip()


def _match_key(role: str, text: str) -> tuple:
    return role, " ".join(text.split())[:300]


def history_from(body: dict, limit: int = 1000, times: dict | None = None) -> list[dict]:
    """Earlier messages of the chat (without the current question). The
    pipeline decides how much of it fits (chat_memory.py); here only the
    file blocks and notes come off. `times` (from message_times) adds when
    each message was sent."""
    messages = [m for m in (body.get("messages") or []) if m.get("role") in ("user", "assistant")]
    if messages and messages[-1].get("role") == "user":
        messages = messages[:-1]
    history = []
    for m in messages[-limit:]:
        text = _clean_history_text(m.get("content"))
        if text:
            entry = {"role": m["role"], "content": text[:6000]}
            # Repeated messages ("ja", "ok") take their times in order.
            stamps = (times or {}).get(_match_key(m["role"], text))
            stamp = stamps.pop(0) if stamps else None
            if stamp:
                entry["time"] = stamp
            history.append(entry)
    return history


async def message_times(chat_id: str | None) -> dict:
    """When each message of the chat was sent, from Open WebUI's own chat
    store: {(role, start of text): [unix times, oldest first]}. The messages Open WebUI hands
    to a Pipe carry no times. Anything going wrong here only means the
    history has no times."""
    if not chat_id or chat_id.startswith("local:"):
        return {}
    try:
        from open_webui.models.chats import Chats

        chat = Chats.get_chat_by_id(chat_id)
        if asyncio.iscoroutine(chat):
            chat = await chat
        stored = ((getattr(chat, "chat", None) or {}).get("history") or {}).get("messages") or {}
        times = {}
        for message in sorted(stored.values(), key=lambda m: m.get("timestamp") or 0):
            role, stamp = message.get("role"), message.get("timestamp")
            text = _clean_history_text(message.get("content"))
            if role in ("user", "assistant") and stamp and text:
                times.setdefault(_match_key(role, text), []).append(stamp)
        return times
    except Exception:
        return {}


def file_ref(entry: dict) -> dict | None:
    """id, file name and disk path of one uploaded file in `__files__`."""
    if entry.get("type") not in (None, "file", "image"):
        return None
    info = entry.get("file") if isinstance(entry.get("file"), dict) else {}
    file_id = info.get("id") or entry.get("id")
    name = info.get("filename") or entry.get("name") or (info.get("meta") or {}).get("name")
    path = info.get("path") or entry.get("path")
    if not file_id or not name or (entry.get("type") == "image" and not info):
        return None
    return {"id": file_id, "name": name, "path": path}


def inline_images(body: dict, files: list | None) -> list[tuple[str, bytes]]:
    """Pictures attached in the chat. Open WebUI embeds a JPG or PNG in the
    user's message as a data URL (and may list it in `__files__` as type
    "image" with that same URL)."""
    urls: list[str] = []
    messages = body.get("messages") or []
    last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
    content = (last_user or {}).get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                image = part.get("image_url")
                urls.append(image.get("url", "") if isinstance(image, dict) else str(image or ""))
    for entry in files or []:
        if entry.get("type") == "image" and isinstance(entry.get("url"), str):
            urls.append(entry["url"])

    images: list[tuple[str, bytes]] = []
    for url in urls:
        match = _DATA_URL.match(url.strip())
        if not match:
            continue
        try:
            data = base64.b64decode(match.group(2))
        except ValueError:
            continue
        extension = {"jpeg": "jpg", "svg+xml": "svg"}.get(match.group(1).lower(), match.group(1).lower())
        images.append((f"bild_{len(images) + 1}.{extension}", data))
    return images


def read_file(ref: dict) -> bytes | None:
    path = ref.get("path")
    if path and os.path.isfile(path):
        with open(path, "rb") as handle:
            return handle.read()
    directories = [
        os.environ.get("UPLOAD_DIR", ""),
        os.path.join(os.environ.get("DATA_DIR", ""), "uploads") if os.environ.get("DATA_DIR") else "",
    ]
    try:
        import open_webui

        directories.append(os.path.join(os.path.dirname(open_webui.__file__), "data", "uploads"))
    except ImportError:
        pass
    for directory in directories:
        if directory and os.path.isdir(directory):
            matches = glob.glob(os.path.join(directory, f"*{ref['id']}*"))
            if matches:
                with open(matches[0], "rb") as handle:
                    return handle.read()
    return None


def _detail(error: requests.RequestException) -> str:
    response = getattr(error, "response", None)
    if response is not None:
        try:
            data = response.json()
            return str(data.get("message") or data.get("detail") or response.text)
        except ValueError:
            return response.text[:300]
    return str(error)


class _IngestRefused(Exception):
    pass


def with_notes(answer: str, problems: list[str], notes: list[str], files_with_notes: int, text: dict) -> str:
    """The reply as the user sees it: files that could not be read on top
    (they change what the answer can know), then the answer, then the
    remaining notes about the files folded into a dropdown that Open WebUI
    shows closed (<details>; the blank lines are needed for its parser)."""
    parts = problems + [answer]
    if notes:
        # "(3 more notes about x ...)" stands for notes that aren't listed.
        count = sum(
            int(more.group(1)) if (more := re.match(r"\((\d+) (?:more|weitere)", n)) else 1 for n in notes
        )
        title = text["notes_one" if files_with_notes <= 1 else "notes_many"].format(n=count)
        items = "\n".join("- " + re.sub(r"^(Hinweis|Note):\s*", "", n) for n in notes)
        parts.append(f"<details>\n<summary>{title}</summary>\n\n{items}\n\n</details>")
    return "\n\n".join(p for p in parts if p)


class Pipe:
    class Valves(BaseModel):
        API_BASE: str = Field(default="http://127.0.0.1:8080", description="Address of the pipeline service")
        WEBUI_BASE: str = Field(
            default="http://127.0.0.1:3000",
            description="Address of this Open WebUI, used to store download files for the user",
        )
        THINKING: str = Field(
            default="off",
            description="Thinking mode of the model: off (fast), low or high (slower, more careful)",
        )
        MAIN_LABEL: str = Field(default="Dokumente (Qwen4)", description="Name of the main entry in the model list")
        FALLBACK_LABEL: str = Field(default="Dokumente (Qwen3.8)", description="Name of the second entry in the model list")
        SHOW_FALLBACK: bool = Field(default=False, description="Show the second model in the model list (only if FALLBACK_MODEL is set in .env)")
        INGEST_TIMEOUT_SECONDS: int = Field(default=3600, description="Longest wait for reading one document")
        QUERY_TIMEOUT_SECONDS: int = Field(default=1800, description="Longest wait for one answer")
        STATUS_EVERY_SECONDS: int = Field(default=10, description="How often the status line updates")

    def __init__(self):
        self.valves = self.Valves()

    def pipes(self):
        entries = [{"id": "main", "name": self.valves.MAIN_LABEL}]
        if self.valves.SHOW_FALLBACK:
            entries.append({"id": "fallback", "name": self.valves.FALLBACK_LABEL})
        return entries

    async def pipe(
        self,
        body: dict,
        __user__: dict = None,
        __files__: list = None,
        __chat_id__: str = None,
        __event_emitter__=None,
        __task__: str = None,
        __request__=None,
    ) -> str:
        question = question_from(body)
        history = history_from(body, times=await message_times(__chat_id__) if not __task__ else None)
        previous = "de"
        for m in [m for m in history if m["role"] == "user"][-10:]:
            previous = detect_language(m["content"], previous)
        language = detect_language(question, previous)
        text = TEXT[language]

        if __task__:
            if str(__task__) == "title_generation":
                words = " ".join(title_source(question).split()[:6]) or text["title"]
                return json.dumps({"title": words[:60]}, ensure_ascii=False)
            return _TASK_REPLIES.get(str(__task__), "")

        model_key = "fallback" if str(body.get("model", "")).endswith(".fallback") else "main"
        # Without a chat (API calls, some temporary chats) documents are kept per user.
        chat_key = __chat_id__ or f"user-{(__user__ or {}).get('id', 'unknown')}"
        problems: list[str] = []  # files that could not be read: shown above the answer
        notes: list[str] = []  # everything else about the files: folded under the answer
        files_with_notes = 0
        try:
            attachments: list[tuple[str, bytes]] = []
            for entry in __files__ or []:
                ref = file_ref(entry)
                if ref is None:
                    continue
                data = await asyncio.to_thread(read_file, ref)
                if data is None:
                    problems.append(text["unreadable"].format(name=ref["name"]))
                    continue
                attachments.append((ref["name"], data))
            attachments.extend(inline_images(body, __files__))

            seen: set[str] = set()
            for name, data in attachments:
                source_id = hashlib.sha256(data).hexdigest()
                if source_id in seen:
                    continue
                seen.add(source_id)
                step = text["reading"].format(name=name)
                await self._status(__event_emitter__, step)
                try:
                    result = await self._wait(
                        __event_emitter__, text, step, self._ingest, name, data, source_id, chat_key, language
                    )
                except _IngestRefused as refused:
                    problems.append(str(refused))
                    continue
                found = result.get("warnings_text") or []
                notes.extend(found)
                files_with_notes += bool(found)

            if not question:
                # Nothing to answer, so the notes are the reply: keep them open.
                return "\n\n".join(problems + notes + [text["no_question"]])

            busy = await asyncio.to_thread(self._busy)
            step = text["waiting"] if busy else text["thinking"]
            await self._status(__event_emitter__, step)
            reply = await self._wait(
                __event_emitter__, text, text["thinking"], self._query,
                question, chat_key, history, model_key, language,
            )
            answer = reply.get("answer", "")
            export = reply.get("export")
            if export:
                link = await asyncio.to_thread(self._publish_export, export, __request__)
                answer += f"\n\n{text['download']} [{export['name']}]({link})" if link else f"\n\n{text['download_failed']}"
            return with_notes(answer, problems, notes, files_with_notes, text)
        # The file notes are only sent once per chat, so keep them with the error.
        except requests.ConnectionError:
            return with_notes(text["service_down"], problems, notes, files_with_notes, text)
        except requests.RequestException as error:
            return with_notes(text["failed"].format(detail=_detail(error)), problems, notes, files_with_notes, text)
        finally:
            await self._status(__event_emitter__, "", done=True)

    async def _wait(self, emitter, text, step, fn, *args):
        """Run a blocking call in a worker thread; refresh the status line
        while it runs."""
        task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
        started = time.monotonic()
        while True:
            done, _ = await asyncio.wait({task}, timeout=self.valves.STATUS_EVERY_SECONDS)
            if done:
                return task.result()
            minutes = int((time.monotonic() - started) // 60)
            await self._status(emitter, text["still"].format(step=step, minutes=minutes))

    @staticmethod
    async def _status(emitter, description: str, done: bool = False):
        if emitter is None:
            return
        await emitter({"type": "status", "data": {"description": description, "done": done, "hidden": done}})

    def _ingest(self, name, data, source_id, chat_id, language) -> dict:
        response = requests.post(
            f"{self.valves.API_BASE}/ingest",
            files={"file": (name, data)},
            data={"source_id": source_id, "chat_id": chat_id or "", "language": language},
            timeout=self.valves.INGEST_TIMEOUT_SECONDS,
        )
        if response.status_code == 422:
            raise _IngestRefused(response.json().get("message", name))
        response.raise_for_status()
        return response.json()

    def _busy(self) -> bool:
        try:
            status = requests.get(f"{self.valves.API_BASE}/status", timeout=5).json()
            # Only "waiting" when every slot is taken (OLLAMA_NUM_PARALLEL, SETTINGS.md).
            return status.get("busy", 0) >= status.get("slots", 1)
        except (requests.RequestException, ValueError):
            return False

    def _query(self, question, chat_id, history, model_key, language) -> dict:
        response = requests.post(
            f"{self.valves.API_BASE}/query",
            json={
                "question": question,
                "chat_id": chat_id,
                "history": history,
                "model": model_key,
                "thinking": self.valves.THINKING,
                "language": language,
            },
            timeout=self.valves.QUERY_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json()

    def _publish_export(self, export: dict, request) -> str | None:
        """Copy a generated file into Open WebUI's file storage, owned by the
        user who asked, and return a link only that user (and admins) can open."""
        try:
            token = None
            if request is not None:
                token = request.cookies.get("token")
                auth = request.headers.get("authorization", "")
                if not token and auth.lower().startswith("bearer "):
                    token = auth[7:]
            if not token:
                return None
            data = requests.get(f"{self.valves.API_BASE}/export/{export['id']}", timeout=120)
            data.raise_for_status()
            uploaded = requests.post(
                f"{self.valves.WEBUI_BASE}/api/v1/files/",
                params={"process": "false"},
                headers={"Authorization": f"Bearer {token}"},
                files={"file": (export["name"], data.content)},
                timeout=120,
            )
            uploaded.raise_for_status()
            return f"/api/v1/files/{uploaded.json()['id']}/content?attachment=true"
        except (requests.RequestException, KeyError, ValueError):
            return None
