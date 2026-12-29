"""ИИ-слой: вызов GigaChat (OpenAI-совместимый клиент) + идемпотентный кэш.

Модуль не выполняет сетевых вызовов при импорте — только функции ниже.
Основное (детерминированное) ядро движка (engine.py) остаётся независимым
от openai/dotenv: этот модуль импортируется только когда включён режим --ai.
"""

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable, Optional

try:
    from dotenv import load_dotenv
    from openai import OpenAI

    _OPENAI_AVAILABLE = True
except ImportError:  # pragma: no cover
    load_dotenv = None  # type: ignore
    OpenAI = None  # type: ignore
    _OPENAI_AVAILABLE = False

BASE_URL_DEFAULT = "https://foundation-models.api.cloud.ru/v1"
DEFAULT_MODEL = "GigaChat/GigaChat-4-708B-A41"
CACHE_FILENAME = "ai_cache.json"


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _default_dotenv() -> Path:
    return _project_root() / ".env"


def _default_cache_path() -> Path:
    """Путь кэша по умолчанию: <проект>/results/ai_cache.json (создаётся при записи)."""
    return _project_root() / "results" / CACHE_FILENAME


def load_config(dotenv_path: Optional[str] = None) -> dict[str, str]:
    """Читает .env корня проекта (если есть) и возвращает CLOUDRU_API_KEY / CLOUDRU_BASE_URL / MODEL."""
    p = Path(dotenv_path) if dotenv_path else _default_dotenv()
    if p.exists() and load_dotenv is not None:
        try:
            load_dotenv(str(p))
        except Exception:
            pass
    return {
        "api_key": os.getenv("CLOUDRU_API_KEY") or "",
        "base_url": os.getenv("CLOUDRU_BASE_URL") or BASE_URL_DEFAULT,
        "model": os.getenv("MODEL") or DEFAULT_MODEL,
    }


def _cache_key(model: str, messages: list[dict[str, Any]]) -> str:
    payload = json.dumps(
        {"model": model, "messages": messages}, ensure_ascii=False, sort_keys=True
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_cache(cache_path: Optional[str] = None) -> dict[str, str]:
    p = Path(cache_path) if cache_path else _default_cache_path()
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in raw.items()}
    except Exception:
        return {}


def save_cache(cache: dict[str, str], cache_path: Optional[str] = None) -> None:
    """Атомарно пишет кэш ответов (tmp → rename), создавая папку results при необходимости."""
    p = Path(cache_path) if cache_path else _default_cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    try:
        tmp.write_text(
            json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(p)
    except Exception:
        pass


def _is_offline(cfg: Optional[dict[str, str]] = None) -> bool:
    cfg = cfg or load_config()
    key = (cfg.get("api_key") or "").strip()
    return (
        os.getenv("PAYDELAY_AI_OFFLINE") == "1"
        or not key
        or key in {"YOUR_API_KEY", "None"}
    )


def get_client(cfg: Optional[dict[str, str]] = None):
    if not _OPENAI_AVAILABLE:
        raise ImportError("openai/python-dotenv не установлены; ИИ-слой недоступен")
    if _is_offline(cfg):
        raise RuntimeError(
            "CLOUDRU_API_KEY пустой/placeholder или PAYDELAY_AI_OFFLINE=1: ИИ-вызов отключён, движок отдаёт суммы"
        )
    cfg = cfg or load_config()
    return OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"])


def call_gigachat(
    messages: list[dict[str, Any]],
    *,
    model: Optional[str] = None,
    max_tokens: int = 700,
    temperature: float = 0.0,
    timeout: float = 20.0,
    cache_path: Optional[str] = None,
    client: Optional[Any] = None,
) -> str:
    """Один вызов модели. Чтение/запись кэша делает повторный запуск идемпотентным."""
    cfg = load_config()
    model = model or cfg["model"]
    if _is_offline(cfg):
        raise RuntimeError(
            "ИИ-вызов отключён (нет ключа или PAYDELAY_AI_OFFLINE=1): движок отдаёт суммы"
        )
    cache = load_cache(cache_path)
    key = _cache_key(model, messages)
    if key in cache:
        return cache[key]
    c = client or get_client(cfg)
    response = c.chat.completions.create(
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
        top_p=0.95,
        presence_penalty=0,
        messages=messages,
        timeout=timeout,
    )
    text = response.choices[0].message.content or ""
    cache[key] = text
    save_cache(cache, cache_path)
    return text


def make_llm_fn(
    *,
    model: Optional[str] = None,
    cache_path: Optional[str] = None,
    client: Optional[Any] = None,
) -> Callable[[list[dict[str, Any]]], str]:
    """Возвращает функцию (messages) -> str для передачи в ai.enrich_report."""

    def _fn(messages: list[dict[str, Any]]) -> str:
        return call_gigachat(
            messages,
            model=model,
            cache_path=cache_path,
            client=client,
            max_tokens=700,
            temperature=0.0,
        )

    return _fn
