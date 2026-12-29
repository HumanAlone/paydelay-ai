import argparse
import json
import sys
from pathlib import Path

from src.engine import analyze
from src.models import Snapshot


def main(argv: list[str] | None = None) -> int:
    """CLI-точка входа: читает JSON-снимок, считает детерминированный отчёт и пишет его в results/report.json (по умолчанию); при --ai/--cache обогащает строки текстами модели."""
    parser = argparse.ArgumentParser(
        description="Детерминированный слой paydelay-ai (+ опциональный ИИ-слой)"
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="data/Заявки.json",
        help="JSON-снимок: requests (обязательна); money_events/documents/comments/sources опциональны (по умолчанию []). Файл data/Заявки.json — полный учебный снимок (все коллекции заполнены).",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="results/report.json",
        help="Файл отчёта (по умолчанию results/report.json)",
    )
    parser.add_argument(
        "--ai",
        action="store_true",
        help="Включить ИИ-объяснения (GigaChat). Без ключа/сети — мягкий fallback с флагом AI_UNAVAILABLE.",
    )
    parser.add_argument(
        "--cache",
        default=None,
        help="Путь к кэшу ответов модели (по умолчанию results/ai_cache.json)",
    )
    args = parser.parse_args(argv)

    inp = Path(args.input)
    out = Path(args.output)

    # Кэш имеет смысл только при включённом ИИ: --cache подразумевает --ai
    enable_llm = args.ai or bool(args.cache)
    if args.cache and not args.ai:
        print("примечание: --cache включает ИИ-слой (--ai)", file=sys.stderr)

    snapshot = Snapshot.model_validate_json(inp.read_text(encoding="utf-8"))
    if not (snapshot.money_events or snapshot.documents or snapshot.comments):
        print(
            "предупреждение: снимок без money_events/documents/comments — правила по документам, дедупу платежей и связыванию комментариев молча не сработают",
            file=sys.stderr,
        )
    report = analyze(snapshot)

    if enable_llm:
        try:
            from src.ai import enrich_report
        except Exception as exc:
            print("ИИ-слой недоступен, продолжение без него:", exc, file=sys.stderr)
        else:
            enrich_report(report, enable_llm=True, cache_path=args.cache)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    s = report["summary"]
    line_parts = [
        f"requests: {s['total_requests']}",
        f"with_action: {s['requests_with_action']}",
        f"overdue: {s['overdue']}",
        f"missing_nominal: {s['missing_nominal']}",
        f"duplicate_numbers: {s['duplicate_number_requests']}",
        f"stale_sources: {s['stale_sources']}",
        f"future_sources: {s.get('future_sources', 0)}",
        f"bank_stale_requests: {s['bank_stale_requests']}",
        f"needs_human_check_engine: {s.get('needs_human_check_engine', s.get('needs_human_check', 0))}",
        f"needs_human_check_ai: {s.get('needs_human_check_ai', 0)}",
        f"unlinked_comments: {s['unlinked_comments']}",
        f"ai_source: {s.get('ai_source_counts', {})}",
    ]
    print(", ".join(line_parts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
