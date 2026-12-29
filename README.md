# paydelay-ai

Детерминированный движок расчёта дебиторской задолженности по JSON-снимку (`requests` обязательна; `money_events`/`documents`/`comments`/`sources` опциональны, по умолчанию пустые `[]`) + опциональный ИИ-слой (GigaChat), который **поверх** проверенных фактов движка пишет аналитическое объяснение на строку. ИИ не участвует в расчётах: суммы, статусы, флаги и следующая очередь полностью детерминированы и работают без сети.

## Что в репозитории

- `src/engine.py` — детерминированное ядро: актуальность источников, дедуп платежей по `event_id`, подтверждение комплекта документов, связывание комментариев, расчёт `client_debt_minor`/`uncovered_own_minor` в копейках, флаги сомнений и дерево решений «следующего действия».
- `src/models.py` — pydantic-схемы коллекций снимка (`Snapshot.sources` — dict, ключи `erp/bank/factor/documents`); отсутствующие коллекции по умолчанию `[]`.
- `src/prompts.py` — сборка промпта для одной заявки: на вход только факт-строка отчёта + тексты привязанных комментариев; сырые коллекции модели не передаются.
- `src/llm.py` — вызов GigaChat (OpenAI-совместимый), офлайн-гард (нет ключа / placeholder / `PAYDELAY_AI_OFFLINE=1` — исключение **до** сети и кэша), идемпотентный кэш ответов.
- `src/ai.py` — `enrich_report`: добавляет `ai_explanation`/`ai_source`, при сбое — `None` + `AI_UNAVAILABLE` + `needs_human_check=True`. Счётчики в `summary` разделены: `needs_human_check_engine` (движок: нет номинала / устаревший банк), `needs_human_check_ai` (отказ ИИ), `needs_human_check` — их объединение (для обратной совместимости).
- `main.py` — CLI. Без флагов — офлайн-прогон движка. `--ai` включает ИИ-объяснения. `--cache <путь>` задаёт кэш ответов (сам по себе включает ИИ, т.к. кэш осмыслен только с ним).
- `data/` — `Заявки.json` (основной прогон), `Устаревшие данные.json` (фикстура: у банка `source_as_of` на сутки раньше `checked_at` — кейс «устаревший банковский источник»).
- `.env.example` — шаблон конфигурации (без секретов). `.env` — реальный ключ, в git не попадает (gitignored).

## Запуск

```powershell
# окружение: .venv (python 3.13), зависимости — requirements.txt
.venv\Scripts\python.exe main.py                                                             # детерминированный прогон → results/report.json, без сети
.venv\Scripts\python.exe main.py --ai                                                        # + ИИ-объяснения (GigaChat), кэш по умолчанию results\ai_cache.json
.venv\Scripts\python.exe main.py --cache .\results\ai_cache.json                             # --cache включает ИИ-слой (эквивалент --ai + путь кэша)
$env:PAYDELAY_AI_OFFLINE='1'; .venv\Scripts\python.exe main.py --ai                          # офлайн-режим: ноль сетевых вызовов, все строки fallback + AI_UNAVAILABLE, exit 0
.venv\Scripts\python.exe main.py 'data\Устаревшие данные.json' -o results\report_stale.json  # прогон фикстуры устаревшего банка
```

> 💡 Примечание про кириллицу в argv: PowerShell может искажать кириллические аргументы (`data\Заявки.json` из командной строки). Поэтому путь по умолчанию зашит в `main.py` литералом UTF-8 — так он читается корректно. При снимке, где заполнена только `requests` (а `money_events`/`documents`/`comments` пусты), CLI печатает в stderr предупреждение, что правила по документам, дедупу платежей и связыванию комментариев молча не сработают. В печатной строке помимо суммарного `needs_human_check` выводятся раздельные `needs_human_check_engine` (движок) и `needs_human_check_ai` (отказ ИИ); хелп `input` описывает фактический формат (`requests` обязательна, остальные коллекции опциональны), а не «5 коллекций».

## Выход: `results/report.json`

- `schema_version` — "2.0".
- `checked_at`, `currency` — из снимка.
- `sources` — по каждому источнику: status, source_as_of, captured_at, stale_seconds, stale (актуальность от `source_as_of` против `checked_at`, НЕ от `captured_at` — «время чтения не заменяет время данных» из ТЗ), `future_source` (источник `source_as_of > checked_at` — часы убежали вперёд: аномалия, источник считается устаревшим, а не «свежим»).
- `summary` — итоговые счётчики, включая `needs_human_check` (объединение движка и ИИ-слоя, для обратной совместимости — остаётся в JSON-отчёте) и раздельные `needs_human_check_engine` (движок: нет номинала / устаревший банк) и `needs_human_check_ai` (только отказ ИИ `AI_UNAVAILABLE` при `--ai`). Плюс `stale_sources` / `future_sources` (число источников с `source_as_of` в прошлом-будущем относительно `checked_at`; будущий источник одновременно попадает в `stale_sources` — см. §Важные уточнения п.3) и `ai_source_counts` / `ai_explanations_model` / `ai_explanations_fallback` (при `--ai`).
- `requests[]` — на каждую заявку: record_id/request_number/client, nominal_minor, client_payments_minor (подтверждённые CLIENT_PAYMENT, дедуп), factor_funding_minor, client_debt_minor (`"unknown"` при отсутствии номинала — «неизвестно», не «ноль»), uncovered_own_minor, days_overdue, documents_confirmed, payment_comment_conflict, bank_source_stale, needs_human_check, doubt_flags[], action, explanation, evidence_ids[], linked_comments[] (тексты привязанных комментариев), ai_explanation/ai_source (при `--ai`).
- `unlinked_comments[]` — комментарии, не привязанные к заявке: `неоднозначная связь: номер заявки повторяется` (номер повторяется), `не найдена заявка по номеру`, `нет ссылки на заявку`.

Печатаемая строка: `requests, with_action, overdue, missing_nominal, duplicate_numbers, stale_sources, future_sources, bank_stale_requests, needs_human_check_engine, needs_human_check_ai, unlinked_comments, ai_source`. Пример: `requests: 300, with_action: 246, overdue: 300, ... ai_source: {'none': 300}` (без `--ai`) или `{'model': 294, 'fallback': 6}` (с `--ai`, при доступном ключе/сети). Объединение `needs_human_check` печаталось раньше; теперь оно остаётся в JSON, а CLI печатает только два раздельных счётчика (п.2 ниже).

`overdue: 300` — «срок оплаты наступил у всех», не «не оплачено у всех» (в фикстуре все `due_date` раньше `checked_at`). Пропуск оплаты = `client_debt_minor > 0` или `"unknown"`.

## Структура

```
paydelay-ai/
├── 📁data/                     # входные данные: Заявки.json (основной), Устаревшие данные.json (старый банк)
│   ├── Заявки.json
│   └── Устаревшие данные.json
├── 📁results/                  # генерируется прогоном
│   ├── report.json              # отчёт schema
│   └── ai_cache.json            # кэш ответов модели — идемпотентность повторов
├── 📁src/
│   ├── __init__.py
│   ├── engine.py                # детерминированное ядро: деньги/документы/актуальность/дерево решений (без сети)
│   ├── models.py                # модели pydantic для 5 коллекций
│   ├── prompts.py               # промпт одной заявки (факт-строка + привязанные комментарии, не сырые коллекции)
│   ├── llm.py                   # GigaChat-вызов, офлайн-гард до сети/кэша, идемпотентный кэш
│   └── ai.py                    # enrich_report: model/fallback/AI_UNAVAILABLE, пересчёт summary
├── main.py                      # CLI: -o results/report.json, --ai, --cache (--cache включает ИИ)
├── .env.example                 # шаблон конфигурации
├── requirements.txt
├── .gitignore                   # гитигнор
├── README.md                    # ридми
└── ARCHITECTURE.md              # архитектура
```

## Важные уточнения по данным и поведению (по итогам внешнего ревью)

1. **Формат снимка.** `data/Заявки.json` — полный учебный снимок: все коллекции заполнены (`requests`=300, `money_events`=484, `documents`=300, `comments`=608). Валидно: в `src/models.py` у `money_events`/`documents`/`comments` дефолты `[]`. Но правила, зависящие от отсутствующих коллекций (подтверждение комплекта документов, дедуп платежей по `event_id`, связывание комментариев и `unlinked_comments`), молча не срабатывают на снимках с пустыми коллекциями. CLI («Запуск») предупреждает в stderr, когда снимок без событий/документов/комментариев (все три пусты одновременно). Хелп `input` описывает фактический формат: `requests` обязательна, остальные коллекции опциональны.
2. **Метрика `needs_human_check` разделена.** Движок ставит `needs_human_check=True` при `nominal_minor is None` (`UNKNOWN_NOMINAL`) и при `bank_source_stale` — только для заявок с банковскими событиями (`request_has_bank_events`; флаг `STALE_BANK_SOURCE`), счётчик `summary.needs_human_check_engine`. ИИ-слой при `--ai` и недоступной модели ставит `AI_UNAVAILABLE` и отдельный счётчик `summary.needs_human_check_ai`. Итоговый `summary.needs_human_check` — объединение обоих (обратная совместимость: остаётся в JSON-отчёте). CLI печатает только два раздельных счётчика (`needs_human_check_engine`, `needs_human_check_ai`), объединение в stdout больше не печатается.
3. **Актуальность источников.** `_is_stale` ловит аномалию «будущего» времени: `source_as_of > checked_at` → источник устаревший (плюс `future_source: true` в `sources[]`), а не свежий. Итог: будущий источник получает И `stale`/`STALE_BANK_SOURCE` (источник неактуален), И `FUTURE_BANK_SOURCE` (свойство источника, поэтому попадает только в зависимые заявки с банковскими событиями). Двойной флаг — намеренное поведение (документировано здесь и в ARCHITECTURE §1/§6), не баг; счётчик `summary.future_sources` показывает число таких источников (рядом со `stale_sources`).
4. **Дерево решений.** `ACTION_NO_URGENT` при `uncovered_own_minor <= 0` применяется при полном покрытии долга (подтверждённое фондирование фактора и/или платежи), независимо от `days_overdue > 0`. Текст `explanation` уточнён: «долг покрыт подтверждённым фондированием фактора и/или платежами» — прежняя формулировка «собственные деньги полностью покрыты» неверно описывала `uncovered_own_minor` (долг минус фондирование, не «собственные деньги»).
5. **`parse_explanation` (`src/prompts.py`).** Невалидный JSON или отсутствие поля `explanation` → пустая строка: строка уходит в `fallback` + `AI_UNAVAILABLE`, текст модели не попадает в `ai_explanation` целиком. Длина успешного объяснения ограничена `MAX_EXPLANATION_CHARS` (500). `enrich_report` пересчитывает `summary.needs_human_check`/`needs_human_check_ai` и `ai_source_counts` — отчёт самосогласован.

## Идемпотентность и офлайн

- Без `--ai` прогон байт-идемпотентен: никаких сетевых вызовов, `results/report.json` идентичен при повторе (проверено: MD5 стабилен между прогонами).
- С `--ai` ответы модели пишутся в кэш `results/ai_cache.json` по sha256 (промпт+модель); повторный запуск читает кэш — сеть не дёргается повторно. Записи кэша от других прогонов/моделей (ключи не совпадают с текущими промптами) инертны: они никогда не совпадают, при первом `--ai`-прогоне появляются корректные ключи.
- Без ключа, с placeholder-ключом или `PAYDELAY_AI_OFFLINE=1` модель не вызывается вовсе: `ai_source: fallback`, флаг `AI_UNAVAILABLE`, `needs_human_check_ai == число строк`, `needs_human_check` (объединение) включает все строки, exit 0. Детерминированные суммы и `needs_human_check_engine` не меняются.