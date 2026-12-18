"""Meter per chat: speed and time of the answers, from the stats stored with each answer.

Both chat backends (MLX and llama.cpp) store the same `stats` with every answer
(`llm.LLMService.generate`): `tokens`, `tokens_per_second`, `seconds`, optional
`first_token_seconds`, `thinking_seconds` and `context_tokens`. `chat_meter(chat)` sums
them up for the chat view (`GET /api/chats/{id}` → `meter`, and the SSE `done` event of
an answer). Pure function: no I/O, nothing stored.
"""

from __future__ import annotations

from typing import Any


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return float(value)


def _answers(chat: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        m for m in chat.get("messages") or []
        if isinstance(m, dict) and m.get("role") == "assistant" and not m.get("partial")
        and isinstance(m.get("stats"), dict)
    ]


def chat_meter(chat: dict[str, Any]) -> dict[str, Any]:
    """{"last": {...} | None, "total_seconds": float, "answers": int}.

    `last`: the newest answer with measurements (`tokens_per_second`, `seconds`, `tokens`,
    `first_token_seconds`, `thinking_seconds`, `at` = its creation time). An answer stopped
    before the first token (0 tokens) still counts as an answer but is not "last".
    `total_seconds`: sum of `seconds` of all answers (generation time, without waiting).
    """
    answers = _answers(chat)
    total = 0.0
    last: dict[str, Any] | None = None
    for m in answers:
        seconds = _number(m["stats"].get("seconds"))
        if seconds is not None and seconds > 0:
            total += seconds
    for m in reversed(answers):
        stats = m["stats"]
        tokens = _number(stats.get("tokens"))
        if not tokens:
            continue
        first = _number(stats.get("first_token_seconds"))
        thinking = _number(stats.get("thinking_seconds"))
        last = {
            "tokens_per_second": round(_number(stats.get("tokens_per_second")) or 0.0, 1),
            "seconds": round(_number(stats.get("seconds")) or 0.0, 2),
            "first_token_seconds": round(first, 2) if first is not None else None,
            "tokens": int(tokens),
            "thinking_seconds": round(thinking, 1) if thinking is not None else None,
            "at": m.get("created_at") if isinstance(m.get("created_at"), str) else None,
        }
        break
    return {"last": last, "total_seconds": round(total, 2), "answers": len(answers)}
