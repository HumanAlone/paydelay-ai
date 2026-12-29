"""Сборка промпта для ИИ-объяснения по одной заявке.

На вход подаётся ТОЛЬКО детерминированный факт-словарь заявки (поля из
engine.analyze) и тексты привязанных к ней комментариев — НЕ весь массив
коллекций. Модель не должна получать сырые sources/requests/money_events,
чтобы не могла «переоткрыть» расчёты или сослаться на данные без evidence_ids.
"""

MAX_EXPLANATION_CHARS = 500

SYSTEM_PROMPT = (
    "Ты — аналитический ассистент по управлению дебиторской задолженностью. "
    "По одному блоку «факт по заявке» (его посчитал детерминированный движок, числа верные) "
    "напиши краткое аналитическое объяснение следующей очереди действий по этой заявке. "
    "Правила: используй ТОЛЬКО числа и идентификаторы из блока «факт по заявке» и из "
    "«привязанные комментарии»; не придумывай новые суммы, даты, номера документов или клиентов; "
    "если в блоке сумма равна «unknown» (нет номинала), так и пиши «сумма неизвестна», не подставляй ноль; "
    "не утверждай, что документ или платёж подтверждён, если этого нет в evidence_ids / flags; "
    "упоминай doubt_flags (например STALE_BANK_SOURCE — «банковские сведения устарели», "
    "PAYMENT_COMMENT_CONFLICT — «комментарий об оплате расходится с банком», "
    "DOCUMENTS_NOT_CONFIRMED — «комплект документов не подтверждён», UNKNOWN_NOMINAL — «нет номинала»). "
    "Формат ответа: строго одна JSON-строка без пояснений: "
    '{"explanation": "... одно-два предложения на русском ..."}. '
    "Не добавляй ничего вне JSON."
)


def _fmt(value):
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return "да" if value else "нет"
    return str(value)


def build_messages(fact: dict) -> list[dict[str, str]]:
    """Собирает системный+пользовательский промпт ТОЛЬКО из факта-строки заявки и текстов привязанных комментариев (не из сырых коллекций)."""
    lines = [
        "Факт по заявке (детерминированный движок, числа верные):",
        "request_number: " + _fmt(fact.get("request_number")),
        "client: " + _fmt(fact.get("client")),
        "nominal_minor: " + _fmt(fact.get("nominal_minor")),
        "client_payments_minor (подтверждённые CLIENT_PAYMENT, дедуп по event_id): "
        + _fmt(fact.get("client_payments_minor")),
        "factor_funding_minor (подтверждённые FACTOR_FUNDING): "
        + _fmt(fact.get("factor_funding_minor")),
        "client_debt_minor (номинал минус подтверждённые платежи; unknown если нет номинала): "
        + _fmt(fact.get("client_debt_minor")),
        "uncovered_own_minor (долг минус подтверждённое фондирование; unknown если нет номинала): "
        + _fmt(fact.get("uncovered_own_minor")),
        "days_overdue: " + _fmt(fact.get("days_overdue")),
        "documents_confirmed: " + _fmt(fact.get("documents_confirmed")),
        "payment_comment_conflict: " + _fmt(fact.get("payment_comment_conflict")),
        "bank_source_stale: " + _fmt(fact.get("bank_source_stale")),
        "doubt_flags: " + ", ".join(fact.get("doubt_flags") or []),
        "action (решение детерминированного дерева): " + _fmt(fact.get("action")),
        "evidence_ids: " + ", ".join(fact.get("evidence_ids") or []),
    ]
    linked = fact.get("linked_comments") or []
    if linked:
        lines.append("Привязанные комментарии (текст, не подтверждение платежа):")
        for i, t in enumerate(linked, 1):
            clean = (t or "").replace("\n", " ").strip()
            if len(clean) > 300:
                clean = clean[:300] + "…"
            lines.append(f"  [{i}] {clean}")
    else:
        lines.append("Привязанные комментарии: нет")
    lines.append(
        "Напиши аналитическое объяснение следующей очереди действий строго по этим фактам. "
        'Ответ — только одна JSON-строка: {"explanation": "..."}.'
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


def parse_explanation(text: str) -> str:
    """Достаёт explanation из JSON-ответа модели; при невалидном JSON или отсутствии поля — пустая строка (уйдёт в fallback). Длина ограничена MAX_EXPLANATION_CHARS."""
    import json as _json

    if not text:
        return ""
    try:
        parsed = _json.loads(text)
        if isinstance(parsed, dict) and isinstance(parsed.get("explanation"), str):
            return parsed["explanation"].strip()[:MAX_EXPLANATION_CHARS]
    except Exception:
        pass
    return ""
