# paydelay-ai

Детерминированный движок расчёта дебиторской задолженности по JSON-снимку (5 коллекций) + опциональный ИИ-слой (GigaChat), который **поверх** проверенных фактов движка пишет аналитическое объяснение на строку. ИИ не участвует в расчётах: суммы, статусы, флаги и следующая очередь полностью детерминированы и работают без сети.

## Что в репозитории

- `src/engine.py` — детерминированное ядро: актуальность источников, дедуп платежей по `event_id`, подтверждение комплекта документов, связывание комментариев, расчёт `client_debt_minor`/`uncovered_own_minor` в копейках, флаги сомнений и дерево решений «следующего действия».
- `src/models.py` — pydantic-схемы 5 коллекций (`Snapshot.sources` — dict, ключи `erp/bank/factor/documents`).
- `src/prompts.py` — сборка промпта для одной заявки: на вход только факт-строка отчёта + тексты привязанных комментариев; сырые коллекции модели не передаются.
- `src/llm.py` — вызов GigaChat (OpenAI-совместимый), офлайн-гард (нет ключа / placeholder / `PAYDELAY_AI_OFFLINE=1` — исключение **до** сети и кэша), идемпотентный кэш ответов.
- `src/ai.py` — `enrich_report`: добавляет `ai_explanation`/`ai_source`, при сбое — `None` + `AI_UNAVAILABLE` + `needs_human_check=True`, пересчёт счётчиков summary.
- `main.py` — CLI. Без флагов — офлайн-прогон движка. `--ai` включает ИИ-объяснения. `--cache <путь>` задаёт кэш ответов (сам по себе включает ИИ, т.к. кэш осмыслен только с ним).
- `data/` — `Заявки.json` (основной прогон), `Устаревшие данные.json` (фикстура: у банка `source_as_of` на сутки раньше `checked_at` — кейс «устаревший банковский источник»).
- `.env.example` — шаблон конфигурации (без секретов). `.env` — реальный ключ, в git не попадает (gitignored).

## Запуск

```powershell
# окружение уже есть: .venv (python 3.13), зависимости — requirements.txt (UTF-16 BOM, это нормально)
.venv\Scripts\python.exe main.py                        # детерминированный прогон → results/report.json, без сети
.venv\Scripts\python.exe main.py --ai                  # + ИИ-объяснения (GigaChat), кэш по умолчанию results\ai_cache.json
.venv\Scripts\python.exe main.py --cache .\results\ai_cache.json   # --cache включает ИИ-слой (эквивалент --ai + путь кэша)
$env:PAYDELAY_AI_OFFLINE='1'; .venv\Scripts\python.exe main.py --ai  # офлайн-режим: ноль сетевых вызовов, все строки fallback + AI_UNAVAILABLE, exit 0
.venv\Scripts\python.exe main.py 'data\Устаревшие данные.json' -o results\report_stale.json  # прогон фикстуры устаревшего банка (кириллицу в argv PowerShell может искажать — надёжнее писать путь в скрипте)
```

Примечание про кириллицу в argv: PowerShell может искажать кириллические аргументы (`data\Заявки.json` из командной строки). Поэтому путь по умолчанию зашит в `main.py` литералом UTF-8 — так он читается корректно.

## Выход: `results/report.json`

- `schema_version` — "2.0".
- `checked_at`, `currency` — из снимка.
- `sources` — по каждому источнику: status, source_as_of, captured_at, stale_seconds, stale (актуальность считается от `source_as_of` против `checked_at`, НЕ от `captured_at` — «время чтения не заменяет время данных» из ТЗ).
- `summary` — итоговые счётчики. Плюс `ai_source_counts` / `ai_explanations_model` / `ai_explanations_fallback` (при `--ai`).
- `requests[]` — на каждую заявку: record_id/request_number/client, nominal_minor, client_payments_minor (подтверждённые CLIENT_PAYMENT, дедуп), factor_funding_minor, client_debt_minor (`"unknown"` при отсутствии номинала — «неизвестно», не «ноль»), uncovered_own_minor, days_overdue, documents_confirmed, payment_comment_conflict, bank_source_stale, needs_human_check, doubt_flags[], action, explanation, evidence_ids[], linked_comments[] (тексты привязанных комментариев), ai_explanation/ai_source (при `--ai`).
- `unlinked_comments[]` — комментарии, не привязанные к заявке: `неоднозначная связь: номер заявки повторяется` (номер повторяется), `не найдена заявка по номеру`, `нет ссылки на заявку`.

Печатаемая строка: `requests, with_action, overdue, missing_nominal, duplicate_numbers, stale_sources, bank_stale_requests, needs_human_check, unlinked_comments, ai_source`. Пример: `requests: 300, with_action: 246, overdue: 300, ... ai_source: {'none': 300}` (без `--ai`) или `{'model': 294, 'fallback': 6}` (с `--ai`, при доступном ключе/сети).

`overdue: 300` — «срок оплаты наступил у всех», не «не оплачено у всех» (в фикстуре все `due_date` раньше `checked_at`). Пропуск оплаты = `client_debt_minor > 0` или `"unknown"`.

## Структура

```
paydelay-ai/
├── data/                        # входные снимки: Заявки.json (основной), Устаревшие данные.json (старый банк)
│   ├── Заявки.json
│   └── Устаревшие данные.json
├── results/                     # генерируется прогоном (gitignored)
│   ├── report.json              # отчёт schema 2.0
│   └── ai_cache.json            # кэш ответов модели — идемпотентность повторов, не коммитить
├── src/
│   ├── __init__.py
│   ├── engine.py                # детерминированное ядро: деньги/документы/актуальность/дерево решений (без сети)
│   ├── models.py                # pydantic: все 5 коллекций
│   ├── prompts.py               # промпт одной заявки (факт-строка + привязанные комментарии, не сырые коллекции)
│   ├── llm.py                   # GigaChat-вызов, офлайн-гард до сети/кэша, идемпотентный кэш
│   └── ai.py                    # enrich_report: model/fallback/AI_UNAVAILABLE, пересчёт summary
├── main.py                      # CLI: -o results/report.json, --ai, --cache (--cache включает ИИ)
├── .env.example                 # шаблон конфигурации (YOUR_API_KEY)
├── .env                         # CLOUDRU_API_KEY / CLOUDRU_BASE_URL / MODEL (в git не идёт)
├── requirements.txt
├── .gitignore                   # results/, .venv, .env, pycache
├── README.md
└── ARCHITECTURE.md
```

## Идемпотентность и офлайн

- Без `--ai` прогон байт-идемпотентен: никаких сетевых вызовов, `results/report.json` идентичен при повторе.
- С `--ai` ответы модели пишутся в кэш по sha256(промпт+модель); повторный запуск читает кэш — сеть не дёргается повторно (идемпотентность по выводу, время не гарантировано для cache-miss: таймаут по умолчанию 20 с).
- Без ключа, с placeholder-ключом или `PAYDELAY_AI_OFFLINE=1` модель не вызывается вовсе: `ai_source: fallback`, флаг `AI_UNAVAILABLE`, `needs_human_check=True`, exit 0. Детерминированные суммы не меняются.