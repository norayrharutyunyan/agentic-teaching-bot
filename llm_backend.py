"""Thin, swappable wrapper around a local OpenAI-compatible LLM server.

Both vLLM (`vllm serve ...`) and llama.cpp (`llama-server ...`) expose
POST /v1/chat/completions, so the same client works for both. Switching
backend = changing LLM_BASE_URL / LLM_MODEL in .env.

Public API:
    generate(messages, temperature=0.3, max_tokens=1024) -> str
    generate_json(messages, ...) -> dict | list
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Protocol

from config import settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    def generate(self, messages: list[dict], temperature: float = 0.3, max_tokens: int = 1024,
                 json_mode: bool = False) -> str: ...


class OpenAICompatibleLLM:
    """Works with vLLM and llama.cpp servers (and, optionally, any cloud OpenAI-compatible API for comparison)."""

    def __init__(self, base_url: str | None = None, model: str | None = None,
                 api_key: str | None = None, timeout: float | None = None):
        from openai import OpenAI

        self.base_url = base_url or settings.llm_base_url
        self.model = model or settings.llm_model
        self.client = OpenAI(base_url=self.base_url, api_key=api_key or settings.llm_api_key,
                             timeout=timeout or settings.llm_timeout, max_retries=1)
        self.total_calls = 0
        self.total_seconds = 0.0

    def generate(self, messages: list[dict], temperature: float = 0.3, max_tokens: int = 1024,
                 json_mode: bool = False) -> str:
        kwargs: dict[str, Any] = dict(model=self.model, messages=messages,
                                      temperature=temperature, max_tokens=max_tokens)
        if json_mode and settings.llm_json_mode:
            # Supported by vLLM (guided decoding) and llama.cpp server (grammar-constrained JSON).
            kwargs["response_format"] = {"type": "json_object"}
        t0 = time.perf_counter()
        try:
            resp = self.client.chat.completions.create(**kwargs)
        except Exception as e:  # network error, server down, bad response_format support, ...
            if json_mode and "response_format" in kwargs:
                log.warning("JSON mode failed (%s); retrying without response_format", e)
                kwargs.pop("response_format")
                try:
                    resp = self.client.chat.completions.create(**kwargs)
                except Exception as e2:
                    raise LLMError(f"LLM request failed: {e2}") from e2
            else:
                raise LLMError(f"LLM request failed: {e}") from e
        dt = time.perf_counter() - t0
        self.total_calls += 1
        self.total_seconds += dt
        text = (resp.choices[0].message.content or "").strip()
        log.info("LLM call %.1fs, %d chars out", dt, len(text))
        return strip_thinking(text)

    def health(self) -> str:
        """Returns the served model id(s) or raises."""
        models = self.client.models.list()
        return ", ".join(m.id for m in models.data)


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> blocks emitted by reasoning models (Qwen3, DeepSeek-R1 distills)."""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def extract_json(text: str) -> Any:
    """Best-effort JSON extraction from model output (handles ```json fences and trailing prose)."""
    text = strip_thinking(text)
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # find the first balanced {...} or [...]
    for open_c, close_c in (("{", "}"), ("[", "]")):
        start = text.find(open_c)
        while start != -1:
            depth, in_str, esc = 0, False, False
            for i in range(start, len(text)):
                ch = text[i]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == open_c:
                    depth += 1
                elif ch == close_c:
                    depth -= 1
                    if depth == 0:
                        candidate = text[start:i + 1]
                        try:
                            return json.loads(candidate)
                        except json.JSONDecodeError:
                            break
            start = text.find(open_c, start + 1)
    raise ValueError("No valid JSON found in model output")


def generate_json(llm: LLM, messages: list[dict], temperature: float = 0.2, max_tokens: int = 1500,
                  default: Any = None, retries: int = 1) -> Any:
    """Ask for JSON; on parse failure, ask the model once to repair its own output."""
    raw = llm.generate(messages, temperature=temperature, max_tokens=max_tokens, json_mode=True)
    for attempt in range(retries + 1):
        try:
            return extract_json(raw)
        except ValueError:
            if attempt == retries:
                break
            log.warning("Invalid JSON from LLM, asking for repair")
            raw = llm.generate(
                [{"role": "system", "content": "You fix broken JSON. Output only valid JSON, nothing else."},
                 {"role": "user", "content": f"Rewrite this as valid JSON with the same content:\n\n{raw[:6000]}"}],
                temperature=0.0, max_tokens=max_tokens, json_mode=True)
    if default is not None:
        log.error("Falling back to default after JSON failures")
        return default
    raise LLMError("Model did not return valid JSON")


_llm_singleton: OpenAICompatibleLLM | None = None


def get_llm() -> OpenAICompatibleLLM:
    global _llm_singleton
    if _llm_singleton is None:
        _llm_singleton = OpenAICompatibleLLM()
    return _llm_singleton


def generate(messages: list[dict], temperature: float = 0.3, max_tokens: int = 1024) -> str:
    """The function required by the assignment: generate(messages, temperature, max_tokens)."""
    return get_llm().generate(messages, temperature=temperature, max_tokens=max_tokens)


if __name__ == "__main__":  # quick connectivity check: python llm_backend.py
    llm = get_llm()
    print("Server:", llm.base_url)
    print("Models:", llm.health())
    print(generate([{"role": "user", "content": "Say hello in English and Armenian, one line."}], max_tokens=60))
