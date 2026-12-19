"""Автопроверка logic: хуки UserPromptSubmit (аргумент prompt) и Stop (аргумент stop).

Работает только в проекте с меткой .logic/auto и без действующей метки паузы .logic/pause/*.json. Любая ошибка —
код 0 без вывода. Только стандартная библиотека, синтаксис Python 3.8; без сети и без логов.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

GIT_TIMEOUT = 5
INSTRUCTION = (
    "Автопроверка logic: перед работой проверь логику этого запроса оператора по навыку logic. Это проверка, "
    "встроенная в работу. Есть находки — ответь только ими, в формате навыка, с вопросами оператору, и работу "
    "не начинай, пока он не ответит. Находок нет — выполняй запрос и о проверке не сообщай."
)
REASON = (
    "Автопроверка logic: проверь итоговый ответ этого хода по навыку logic как свой ответ.\n"
    "Это проверка, встроенная в работу. Выведи только строки проверки, без пересказа и повтора ответа:\n"
    "- находок нет — одна строка «Логика: замечаний нет», в том числе когда в ответе нет выводов: отчёт о "
    "сделанном, вопрос оператору, находки по его запросу;\n"
    "- находки есть — формат проверки своего ответа: Предлагаю: и Новая редакция: или, на замечание оператора, "
    "Действие: перехода нет — …; после последней находки — строка выбора «Применить все или выбранные? …»;\n"
    "- Итог: — если его просили в запросе этого хода, последней строкой; при находке, которая меняет итог, — "
    "по новой редакции.\n"
    "Во время проверки ничего не меняй: ни файлов, ни команд."
)
SINCE_RE = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]+))?([Zz]|[+-][0-9]{2}:?[0-9]{2})?")


def project_root(cwd: str) -> Path | None:
    """Корень проекта: git rev-parse --show-toplevel от cwd, вне git — сам cwd. None — git отказал или завис
    внутри репозитория: признак репозитория — .git в cwd или выше, а не текст ошибки git."""
    if not Path(cwd).is_dir():
        return None
    try:
        done = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=GIT_TIMEOUT)
    except FileNotFoundError:
        return Path(cwd)
    except Exception:
        return None
    if done.returncode == 0:
        top = done.stdout.decode("utf-8").strip()
        return Path(top) if top else None
    start = Path(cwd).resolve()
    if any((folder / ".git").exists() for folder in (start, *start.parents)):
        return None
    return Path(cwd)


def normalize_since(s: str) -> str:
    """since в форме, которую принимает datetime.fromisoformat Python 3.8: Z → +00:00, ±ЧЧММ → ±ЧЧ:ММ,
    доли секунды — 6 цифр. Строку не по форме возвращает как есть."""
    found = SINCE_RE.fullmatch(s)
    if not found:
        return s
    base, fraction, zone = found.groups()
    if fraction is not None:
        base += "." + (fraction + "000000")[:6]
    if zone in ("Z", "z"):
        zone = "+00:00"
    elif zone and ":" not in zone:
        zone = zone[:3] + ":" + zone[3:]
    return base + (zone or "")


def _pause_holds(data, now: datetime) -> bool:
    """Метка действует: by — непустая строка, since с часовым поясом, ttl_minutes — целое > 0,
    since ≤ now < since + ttl_minutes."""
    if not isinstance(data, dict):
        return False
    by, since, ttl = data.get("by"), data.get("since"), data.get("ttl_minutes")
    if not isinstance(by, str) or not by or not isinstance(since, str) or type(ttl) is not int or ttl <= 0:
        return False
    try:
        start = datetime.fromisoformat(normalize_since(since))
        return start.tzinfo is not None and start <= now < start + timedelta(minutes=ttl)
    except (ValueError, OverflowError):
        return False


def pause_active(root: Path, now: datetime) -> bool:
    """Действует ли хоть одна метка паузы .logic/pause/*.json. Недействительные не учитываются."""
    folder = root / ".logic" / "pause"
    if not folder.is_dir():
        return False
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_bytes().decode("utf-8-sig"))
        except (OSError, ValueError):
            continue
        if _pause_holds(data, now):
            return True
    return False


def handle(event: str, data: dict, now: datetime) -> dict | None:
    """Ответ хука на событие prompt или stop; None — ничего не выводить."""
    if event not in ("prompt", "stop") or not isinstance(data, dict):
        return None
    if event == "stop" and data.get("stop_hook_active") is True:
        return None
    cwd = data.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        return None
    root = project_root(cwd)
    if root is None or not (root / ".logic" / "auto").is_file() or pause_active(root, now):
        return None
    if event == "prompt":
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": INSTRUCTION}}
    return {"decision": "block", "reason": REASON}


def main(argv: list[str]) -> int:
    """Всегда 0: при любой ошибке хук молчит."""
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        answer = handle(argv[0] if argv else "", data, datetime.now(timezone.utc))
        if answer is not None:
            sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode("utf-8"))
            sys.stdout.buffer.flush()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
