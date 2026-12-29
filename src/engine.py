from collections import Counter, defaultdict

STALE_THRESHOLD_SECONDS = 3600
BANK_SOURCE = "bank"
PAYMENT_KEYWORDS = ("оплач", "платеж", "оплата")

UNKNOWN = "unknown"

ACTION_CHECK_HUMAN = "передать сотруднику на проверку"
ACTION_NO_URGENT = "срочное действие не требуется"
ACTION_REQUEST_DOCS = "запросить документы"
ACTION_CHECK_PAYMENT = "проверить оплату"
ACTION_CONTACT_CLIENT = "связаться с клиентом по оплате"


def _is_stale(checked_at, source_status):
    """Актуален ли источник: True, если source_as_of в будущем относительно checked_at, (checked_at - source_as_of) > 3600 c или status != "OK"; также возвращает дельту в секундах."""
    delta = (checked_at - source_status.source_as_of).total_seconds()
    if source_status.source_as_of > checked_at:
        return True, int(delta)  # FUTURE_SOURCE: часы источника убежали вперёд
    return (delta > STALE_THRESHOLD_SECONDS or source_status.status != "OK"), int(delta)


def _documents_confirmed(docs, accepts_etrn):
    """Подтверждён ли обязательный комплект: RECEIVED по любому документу заявки ИЛИ etrn_status COMPLETED при accepts_completed_etrn. Единственная точка проверки комплекта (унификация)."""
    for d in docs:
        if d.delivery_set_status == "RECEIVED":
            return True
        if d.etrn_status == "COMPLETED" and accepts_etrn:
            return True
    return False


def _payment_conflict(texts, client_debt_numeric):
    """Есть ли конфликт: числовой долг клиента > 0 и хотя бы один привязанный комментарий про оплату (ключевые слова) — банк этого не подтверждает."""
    if client_debt_numeric is None or client_debt_numeric <= 0:
        return False
    for t in texts:
        low = (t or "").lower()
        if any(k in low for k in PAYMENT_KEYWORDS):
            return True
    return False


def _render_amount(value):
    """Значение или литерал "unknown", если значение None (нет номинала — «неизвестно», не «ноль»)."""
    return value if value is not None else UNKNOWN


def analyze(snapshot) -> dict:
    """Весь детерминированный проход: актуальность источников → дедуп платежей → подтверждение документов → связывание комментариев → долги/флаги → дерево решений → отчёт schema 2.0 (без сети и ИИ)."""
    checked_at = snapshot.checked_at
    checked_date = checked_at.date()

    source_report = {}
    stale_sources = {}
    future_sources = set()
    for name, s in snapshot.sources.items():
        stale, seconds = _is_stale(checked_at, s)
        source_report[name] = {
            "status": s.status,
            "source_as_of": s.source_as_of.isoformat(),
            "captured_at": s.captured_at.isoformat(),
            "stale_seconds": seconds,
            "stale": stale,
            "future_source": s.source_as_of > checked_at,
        }
        if stale:
            stale_sources[name] = seconds
        if s.source_as_of > checked_at:
            future_sources.add(name)
    bank_stale = BANK_SOURCE in stale_sources
    bank_future = BANK_SOURCE in future_sources
    requests = list(snapshot.requests)
    req_by_uuid = {r.request_uuid: r for r in requests}
    number_groups = Counter(r.request_number for r in requests)
    duplicated_numbers = {n for n, c in number_groups.items() if c > 1}

    seen_events = set()
    client_paid = defaultdict(int)
    factor_funded = defaultdict(int)
    request_has_bank_events = set()
    request_evidence_events = defaultdict(list)
    for ev in snapshot.money_events:
        if ev.event_id in seen_events:
            continue
        seen_events.add(ev.event_id)
        rq = req_by_uuid.get(ev.request_uuid)
        if rq is None:
            continue
        request_evidence_events[rq.request_uuid].append(ev.event_id)
        if ev.source_id == BANK_SOURCE:
            request_has_bank_events.add(ev.request_uuid)
        if ev.event_type == "CLIENT_PAYMENT":
            client_paid[rq.request_uuid] += ev.amount_minor
        elif ev.event_type == "FACTOR_FUNDING":
            factor_funded[rq.request_uuid] += ev.amount_minor

    docs_by_request = defaultdict(list)
    doc_confirming = defaultdict(list)
    for d in snapshot.documents:
        docs_by_request[d.request_uuid].append(d)
    for r in requests:
        for d in docs_by_request.get(r.request_uuid, []):
            if d.delivery_set_status == "RECEIVED" or (
                d.etrn_status == "COMPLETED" and r.accepts_completed_etrn
            ):
                doc_confirming[r.request_uuid].append(d.record_id)

    comments_by_request = defaultdict(list)
    unlinked_comments = []
    for c in snapshot.comments:
        target = None
        reason = None
        if c.request_uuid and c.request_uuid in req_by_uuid:
            target = req_by_uuid[c.request_uuid]
        elif c.request_number:
            matches = [rq for rq in requests if rq.request_number == c.request_number]
            if len(matches) == 1:
                target = matches[0]
            elif len(matches) > 1:
                reason = "неоднозначная связь: номер заявки повторяется"
            else:
                reason = "не найдена заявка по номеру"
        else:
            reason = "нет ссылки на заявку"
        if target is not None:
            comments_by_request[target.request_uuid].append(c)
        else:
            unlinked_comments.append(
                {
                    "comment_id": c.comment_id,
                    "request_number": c.request_number,
                    "text": c.text,
                    "reason": reason or "нет ссылки на заявку",
                }
            )

    results = []
    count_overdue = 0
    count_missing_nominal = 0
    count_duplicate_number_requests = 0
    count_needs_human = 0
    count_bank_stale_requests = 0
    count_docs_confirmed = 0
    for r in requests:
        nominal = r.nominal_minor
        debt_num = (
            None if nominal is None else nominal - client_paid.get(r.request_uuid, 0)
        )
        funded = factor_funded.get(r.request_uuid, 0)
        paid = client_paid.get(r.request_uuid, 0)
        uncovered_num = None if debt_num is None else debt_num - funded
        days_overdue = (checked_date - r.due_date).days
        docs_confirmed = _documents_confirmed(
            docs_by_request.get(r.request_uuid, []), r.accepts_completed_etrn
        )
        if docs_confirmed:
            count_docs_confirmed += 1
        if days_overdue > 0:
            count_overdue += 1
        if nominal is None:
            count_missing_nominal += 1
        if r.request_number in duplicated_numbers:
            count_duplicate_number_requests += 1

        linked_texts = [c.text for c in comments_by_request.get(r.request_uuid, [])]
        payment_conflict = _payment_conflict(linked_texts, debt_num)

        request_bank_stale = bank_stale and r.request_uuid in request_has_bank_events
        if request_bank_stale:
            count_bank_stale_requests += 1
        doubt_flags = []
        if nominal is None:
            doubt_flags.append("UNKNOWN_NOMINAL")
        if r.request_number in duplicated_numbers:
            doubt_flags.append("DUPLICATE_NUMBER")
        if request_bank_stale:
            doubt_flags.append("STALE_BANK_SOURCE")
        if bank_future and r.request_uuid in request_has_bank_events:
            doubt_flags.append("FUTURE_BANK_SOURCE")
        if not docs_confirmed and uncovered_num is not None and uncovered_num > 0:
            doubt_flags.append("DOCUMENTS_NOT_CONFIRMED")
        if payment_conflict:
            doubt_flags.append("PAYMENT_COMMENT_CONFLICT")

        needs_human = nominal is None or request_bank_stale
        if needs_human:
            count_needs_human += 1

        if nominal is None:
            action = ACTION_CHECK_HUMAN
            explanation = "Сумма заявки неизвестна: невозможно посчитать долг — передать сотруднику на проверку."
        elif uncovered_num is not None and uncovered_num <= 0:
            # ACTION_NO_URGENT: полное покрытие долга (факторинг/платежи), независимо от срока оплаты.
            action = ACTION_NO_URGENT
            explanation = "Долг покрыт подтверждённым фондированием фактора и/или платежами; срочное действие в этой очереди не требуется."
        elif not docs_confirmed:
            action = ACTION_REQUEST_DOCS
            explanation = "Получение обязательных документов не подтверждено — запросить документы."
        elif payment_conflict:
            action = ACTION_CHECK_PAYMENT
            explanation = "Комментарий об оплате расходится с банковскими сведениями — проверить оплату."
        elif days_overdue > 0:
            action = ACTION_CONTACT_CLIENT
            explanation = "Документы подтверждены, срок оплаты наступил, деньги не покрыты — связаться с клиентом по оплате."
        else:
            action = ACTION_NO_URGENT
            explanation = "Срок оплаты ещё не наступил; срочное действие в этой очереди не требуется."
        if request_bank_stale:
            explanation = (
                "Банковские сведения устарели (источник '%s'): денежные суммы не подтверждены. "
                % BANK_SOURCE
                + explanation
            )
        if nominal is None:
            explanation = (
                "Сумма заявки не указана — это «неизвестно», не «ноль». " + explanation
            )

        evidence = [r.record_id]
        evidence += request_evidence_events.get(r.request_uuid, [])
        evidence += doc_confirming.get(r.request_uuid, [])
        if payment_conflict:
            evidence += [
                c.comment_id
                for c in comments_by_request.get(r.request_uuid, [])
                if any(k in (c.text or "").lower() for k in PAYMENT_KEYWORDS)
            ]
        if request_bank_stale:
            evidence.append(BANK_SOURCE)
        evidence = list(dict.fromkeys(evidence))

        results.append(
            {
                "record_id": r.record_id,
                "request_uuid": r.request_uuid,
                "request_number": r.request_number,
                "client": r.client,
                "nominal_minor": nominal,
                "client_payments_minor": paid,
                "factor_funding_minor": funded,
                "client_debt_minor": _render_amount(debt_num),
                "uncovered_own_minor": _render_amount(uncovered_num),
                "days_overdue": days_overdue,
                "documents_confirmed": docs_confirmed,
                "payment_comment_conflict": payment_conflict,
                "bank_source_stale": request_bank_stale,
                "needs_human_check": needs_human,
                "doubt_flags": doubt_flags,
                "action": action,
                "explanation": explanation,
                "evidence_ids": evidence,
                "linked_comments": linked_texts,
                "ai_explanation": None,
                "ai_source": "none",
            }
        )

    report = {
        "schema_version": "2.0",
        "checked_at": checked_at.isoformat(),
        "currency": snapshot.currency,
        "sources": source_report,
        "summary": {
            "total_requests": len(requests),
            "requests_with_action": sum(
                1 for r in results if r["action"] != ACTION_NO_URGENT
            ),
            "overdue": count_overdue,
            "missing_nominal": count_missing_nominal,
            "duplicate_number_requests": count_duplicate_number_requests,
            "duplicate_number_groups": len(duplicated_numbers),
            "stale_sources": len(stale_sources),
            "future_sources": len(future_sources),
            "bank_source_stale": bank_stale,
            "bank_stale_requests": count_bank_stale_requests,
            "documents_confirmed": count_docs_confirmed,
            "needs_human_check": count_needs_human,
            "needs_human_check_engine": count_needs_human,
            "needs_human_check_ai": 0,
            "unlinked_comments": len(unlinked_comments),
            "ai_source_counts": {"none": len(requests)},
            "ai_explanations_model": 0,
            "ai_explanations_fallback": 0,
        },
        "requests": results,
        "unlinked_comments": unlinked_comments,
    }
    return report
