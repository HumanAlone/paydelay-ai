"""ИИ-слой: вызов GigaChat (OpenAI-совместимый клиент) + идемпотентный кэш.

Модуль не выполняет сетевых вызовов при импорте; работает и без установленного openai.
PAYDELAY_AI_OFFLINE=1 / пустой ключ / placeholder → RuntimeError до чтения кэша и до сети.

enrich_report(report, enable_llm, cache_path, llm_fn):
    Для каждой строки строит промпт (только факт-строка заявки + тексты привязанных комментариев).
    Успех → ai_explanation=text, ai_source=model.
    Пустой ответ/сбой/исключение → ai_explanation=None, ai_source=fallback, флаг AI_UNAVAILABLE.
    Счётчики в summary разделены:
        needs_human_check_engine — движок (нет номинала / устаревший банк)
        needs_human_check_ai — только отказ ИИ (AI_UNAVAILABLE)
        needs_human_check — объединение обоих; остаётся в JSON для обратной совместимости (в stdout main.py печатает только два раздельных счётчика, не объединение)
"""

from typing import Callable, Optional

from .llm import call_gigachat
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
    ai_unavailable_count = sum(
        1
        for row in report.get("requests", [])
        if "AI_UNAVAILABLE" in row.get("doubt_flags", [])
    )
    summary["ai_source_counts"] = counts
    summary["ai_explanations_model"] = counts.get("model", 0)
    summary["ai_explanations_fallback"] = counts.get("fallback", 0)
    summary["needs_human_check_ai"] = ai_unavailable_count
    summary["needs_human_check"] = (
        needs_human  # объединение: движок (nominal None / bank stale) ИЛИ отказ ИИ
    )
    return report


def _mark_ai_unavailable(row: dict) -> None:
    flags = row.setdefault("doubt_flags", [])
    if "AI_UNAVAILABLE" not in flags:
        flags.append("AI_UNAVAILABLE")
    row["needs_human_check"] = True
