"""
Talking to the local model through Ollama (http://127.0.0.1:11434).

One function, `chat`, used for every step: routing, writing code, phrasing
answers, normal conversation. Nothing leaves the Mac.

Thinking mode: Qwen4 thinks before answering unless told not to. Thinking
improves hard questions but makes every answer much slower, so the default
is off (THINKING_DEFAULT in .env, or the "Thinking" setting of the Open
WebUI function). Ollama's `think` field takes false, true, or a level
("low", "high"); models that don't support levels get true instead, and
models without thinking get no `think` field at all. What works is
remembered per model.

keep_alive -1 keeps the model in memory between questions, so nobody
waits for it to load.

Sampling (SAMPLING below) follows the Qwen4 model card. With thinking on,
every step uses the card's thinking values (it warns that greedy decoding
makes thinking loop). With thinking off, steps whose output is checked by
code (routing, table code, summaries) use temperature 0; answers and
conversation use the card's non-thinking values, except presence_penalty,
which stays 0: the card says higher values can mix in other languages,
and Chinese words in German answers were seen in testing.
"""

from __future__ import annotations

import logging
import re

import requests

import config

logger = logging.getLogger("pipeline")

SAMPLING = {
    "exact": {"temperature": 0.0, "top_p": 1.0, "top_k": 20, "min_p": 0.0},
    "answer": {"temperature": 0.3, "top_p": 0.8, "top_k": 20, "min_p": 0.0},
    "chat": {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0},
    "thinking": {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0},
}

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_think_style: dict[str, str] = {}  # model -> "level" | "bool" | "none"


class ModelError(Exception):
    pass


def _think_value(model: str, thinking: str):
    style = _think_style.get(model, "level")
    if thinking not in ("low", "high"):
        return False if style != "none" else None
    if style == "level":
        return thinking
    if style == "bool":
        return True
    return None


def options_for(profile: str, thinking: str, max_tokens: int = 0) -> dict:
    thinks = thinking in ("low", "high")
    options = {"num_ctx": config.NUM_CTX, "repeat_penalty": 1.0, "presence_penalty": 0.0}
    options.update(SAMPLING["thinking" if thinks else profile if profile in SAMPLING else "exact"])
    if max_tokens > 0:
        options["num_predict"] = max_tokens + (config.THINKING_EXTRA_TOKENS if thinks else 0)
    return options


def chat(
    model: str,
    messages: list[dict],
    thinking: str = "off",
    json_mode: bool = False,
    profile: str = "exact",
    max_tokens: int = 0,
    timeout: int = 600,
) -> str:
    """Send messages, return the model's reply text."""
    for _attempt in range(3):
        options = options_for(profile, thinking, max_tokens)
        body = {
            "model": model,
            "messages": messages,
            "stream": False,
            "keep_alive": -1,
            "options": options,
        }
        think = _think_value(model, thinking)
        if think is not None:
            body["think"] = think
        if json_mode:
            body["format"] = "json"
        try:
            response = requests.post(f"{config.OLLAMA_HOST}/api/chat", json=body, timeout=timeout)
        except requests.RequestException as e:
            raise ModelError(f"the model service is not reachable: {e}") from e

        if response.status_code == 400 and "think" in response.text.lower():
            # Adjust how thinking is requested for this model, then retry.
            current = _think_style.get(model, "level")
            _think_style[model] = "bool" if current == "level" else "none"
            logger.info("model %s: think style %s -> %s", model, current, _think_style[model])
            continue
        if response.status_code == 404:
            raise ModelError(f"model {model} is not installed (run: ollama pull {model})")
        if not response.ok:
            raise ModelError(f"model error {response.status_code}: {response.text[:300]}")

        reply = response.json()
        if reply.get("done_reason") == "length":
            logger.warning("model %s: reply cut at num_predict=%s", model, options.get("num_predict"))
        content = (reply.get("message") or {}).get("content", "")
        return _THINK_BLOCK.sub("", content).strip()
    raise ModelError("the model refused every way of setting thinking mode")


def warm(model: str) -> None:
    """Load a model into memory and keep it there."""
    try:
        requests.post(
            f"{config.OLLAMA_HOST}/api/generate",
            json={"model": model, "keep_alive": -1},
            timeout=900,
        ).raise_for_status()
        logger.info("model %s loaded", model)
    except requests.RequestException:
        logger.exception("could not pre-load model %s", model)


def installed_models() -> list[str]:
    try:
        response = requests.get(f"{config.OLLAMA_HOST}/api/tags", timeout=10)
        response.raise_for_status()
        return [m.get("name", "") for m in response.json().get("models", [])]
    except requests.RequestException:
        return []
