"""ИИ-обогащение детерминированного отчёта (слой «позже» из плана).

Детерминированное ядро (engine.analyze) остаётся единственным источником чисел.
Этот модуль лишь добавляет к каждой строке отчёта ai_explanation: текст модели,
построенный строго из факта-строки + привязанных комментариев (не из сырых коллекций).
Если модель недоступна/сбой/пустой ответ — ai_explanation=None, ai_source="fallback",
ставится флаг AI_UNAVAILABLE и needs_human_check=True (движок отдаёт свои суммы).
Идемпотентность повторного запуска — кэш ответов в ai_cache.json (ключи sha256 промпта).
"""

from typing import Callable, Optional

from .llm import call_gigachat, load_config
from .prompts import build_messages, parse_explanation


def _make_default_llm(
    cache_path: Optional[str],
) -> Callable[[list[dict[str, str]]], str]:
    def _fn(messages: list[dict[str, str]]) -> str:
        return call_gigachat(messages, cache_path=cache_path)

    return _fn


def enrich_report(
    report: dict,
    *,
    enable_llm: bool = False,
    cache_path: Optional[str] = None,
    llm_fn: Optional[Callable[[list[dict[str, str]]], str]] = None,
) -> dict:
    """Добавляет ai_explanation/ai_source к каждой строке requests и счётчики в summary."""
    for row in report.get("requests", []):
        messages = build_messages(row)
        if not enable_llm:
            row["ai_explanation"] = None
            row["ai_source"] = "none"
            continue
        fn = llm_fn or _make_default_llm(cache_path)
        try:
            raw = fn(messages)
            text = parse_explanation(raw)
            if text:
                row["ai_explanation"] = text
                row["ai_source"] = "model"
            else:
                row["ai_explanation"] = None
                row["ai_source"] = "fallback"
                _mark_ai_unavailable(row)
        except Exception:
            row["ai_explanation"] = None
            row["ai_source"] = "fallback"
            _mark_ai_unavailable(row)

    counts: dict[str, int] = {}
    needs_human = 0
    for row in report.get("requests", []):
        src = row.get("ai_source", "none")
        counts[src] = counts.get(src, 0) + 1
        if row.get("needs_human_check"):
            needs_human += 1
    summary = report.setdefault("summary", {})
    summary["ai_source_counts"] = counts
    summary["ai_explanations_model"] = counts.get("model", 0)
    summary["ai_explanations_fallback"] = counts.get("fallback", 0)
    summary["needs_human_check"] = needs_human
    return report


def _mark_ai_unavailable(row: dict) -> None:
    flags = row.setdefault("doubt_flags", [])
    if "AI_UNAVAILABLE" not in flags:
        flags.append("AI_UNAVAILABLE")
    row["needs_human_check"] = True
