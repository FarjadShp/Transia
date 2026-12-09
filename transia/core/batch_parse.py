"""Reliable id<->translation mapping for multi-sentence requests.

Protocol: the request is a JSON list ``[{"id": 1, "text": "..."}]`` and the
model must answer ``{"translations": [{"id": 1, "text": "..."}]}``.
The parser is tolerant of fences, chatter and ``<think>`` blocks but strict
about ids: a sentence is accepted only if its id is one we asked for.
"""
from __future__ import annotations

import json
import re

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"^```[a-zA-Z0-9]*\s*|\s*```$", re.M)


def build_payload(texts: list[str]) -> str:
    return json.dumps([{"id": i + 1, "text": t} for i, t in enumerate(texts)], ensure_ascii=False)


def _json_candidates(raw: str):
    dec, i = json.JSONDecoder(), 0
    while i < len(raw):
        if raw[i] in "[{":
            try:
                obj, end = dec.raw_decode(raw, i)
                yield obj
                i = end
                continue
            except ValueError:
                pass
        i += 1


def parse_batch_response(raw: str, count: int) -> dict[int, str]:
    """Return {index(0-based): translation} for every sentence that could be matched safely."""
    cleaned = _FENCE.sub("", _THINK.sub("", raw or "")).strip()
    out: dict[int, str] = {}
    for obj in _json_candidates(cleaned):
        items = obj.get("translations") if isinstance(obj, dict) else obj
        if not isinstance(items, list):
            continue
        # plain list of strings: trust only when the length matches exactly
        if items and all(isinstance(x, str) for x in items):
            if len(items) == count:
                return {i: x.strip() for i, x in enumerate(items) if x.strip()}
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            try:
                idx = int(it.get("id")) - 1
            except (TypeError, ValueError):
                continue
            text = it.get("text", it.get("translation"))
            if 0 <= idx < count and isinstance(text, str) and text.strip():
                out.setdefault(idx, text.strip())
        if out:
            return out
    return out


def parse_single_response(raw: str) -> str:
    """For single-sentence calls: accept JSON protocol or plain text."""
    got = parse_batch_response(raw, 1)
    if 0 in got:
        return got[0]
    text = _FENCE.sub("", _THINK.sub("", raw or "")).strip()
    if text.startswith(("{", "[")):
        return ""             # looked like JSON but had no usable id: treat as failure
    return text.strip('"').strip()
