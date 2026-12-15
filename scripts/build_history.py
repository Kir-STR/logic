#!/usr/bin/env python3
"""История ходов history.jsonl из dialog.md и шаблона записей (TASK-001, спека, раздел 6).

    python build_history.py [КАТАЛОГ_EVALS]       по умолчанию evals/

Нужен Python 3 и PyYAML. Файлы читаются и пишутся в UTF-8 с LF.
"""

import argparse
import copy
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from suite import check_history, read_text

NS = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/Kir-STR/logic")
CWD = "/workspace"
TEMPLATE = Path(__file__).resolve().parent / "history-template.jsonl"
ROLES = ("user", "assistant")  # порядок ходов: чётные — user, нечётные — assistant
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def parse_dialog(text: str) -> list[tuple[str, str]]:
    """Ходы `dialog.md` (текст с LF): `[(роль, текст)]`. ValueError при нарушении формата."""
    blocks = []  # (роль, строки хода)
    for number, line in enumerate(text.split("\n"), 1):
        if line.startswith("## "):
            role = line[3:].strip()
            if role not in ROLES:
                raise ValueError(f"строка {number}: заголовок {line!r}, допустимы ## user и ## assistant")
            blocks.append((role, []))
        elif blocks:
            blocks[-1][1].append(line)
        elif line.strip():
            raise ValueError(f"строка {number}: текст до первого заголовка")
    if not blocks:
        raise ValueError("нет ходов")
    turns = []
    for i, (role, lines) in enumerate(blocks):
        if role != ROLES[i % 2]:
            raise ValueError(f"ход {i + 1}: {role}, ожидается {ROLES[i % 2]}")
        body = "\n".join(lines).strip()
        if not body:
            raise ValueError(f"ход {i + 1} ({role}): пустой")
        turns.append((role, body))
    if turns[-1][0] != "assistant":
        raise ValueError("последний ход не assistant")
    return turns


def load_template(path: Path) -> dict[str, dict]:
    """Шаблонные записи по ролям. ValueError, если файл не из двух записей user и assistant
    или `check_history` нашёл нарушения; OSError, если файл не прочитан."""
    records = [json.loads(line) for line in read_text(path).split("\n") if line.strip()]
    if not all(isinstance(record, dict) for record in records):
        raise ValueError("запись шаблона не объект JSON")
    problems = check_history(records)
    if problems:
        raise ValueError("; ".join(problems))
    if sorted(record["type"] for record in records) != sorted(ROLES):
        raise ValueError("в шаблоне нужны ровно две записи: user и assistant")
    return {record["type"]: record for record in records}


def render_history(name: str, turns: list[tuple[str, str]], template: dict[str, dict]) -> str:
    """Текст `history.jsonl` для сценария `name`: запись на ход, строки с LF."""
    session = str(uuid.uuid5(NS, name))
    lines, parent = [], None
    for i, (role, text) in enumerate(turns):
        record = copy.deepcopy(template[role])
        record_uuid = str(uuid.uuid5(NS, f"{name}/{i}"))
        record.update(uuid=record_uuid, parentUuid=parent, sessionId=session, cwd=CWD,
                      timestamp=(START + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        if "session_id" in record:
            record["session_id"] = session
        if role == "assistant":
            record["message"]["id"] = "msg_" + uuid.uuid5(NS, f"{name}/{i}/message").hex
            record["message"]["content"] = [{"type": "text", "text": text}]
        else:
            record["message"]["content"] = text
        lines.append(json.dumps(record, ensure_ascii=False) + "\n")
        parent = record_uuid
    return "".join(lines)


def case_name(directory: Path) -> str:
    """`name` из `case.yaml` рядом с `dialog.md`. ValueError, если файла или имени нет."""
    path = directory / "case.yaml"
    if not path.is_file():
        raise ValueError("нет case.yaml")
    data = yaml.safe_load(read_text(path))
    name = data.get("name") if isinstance(data, dict) else None
    if not isinstance(name, str) or not name:
        raise ValueError("в case.yaml нет name")
    return name


def build(root: Path, template: Path = TEMPLATE) -> list[str]:
    """Пишет `history.jsonl` рядом с каждым `dialog.md` под `root` (`results/` пропускается).
    Возвращает ошибки; сценарий с ошибкой файла не получает."""
    root = Path(root)
    if not root.is_dir():
        return [f"{root}: нет каталога"]
    dialogs = sorted(p for p in root.rglob("dialog.md") if p.relative_to(root).parts[:1] != ("results",))
    if not dialogs:
        return []
    try:
        records = load_template(template)
    except (OSError, ValueError) as exc:
        return [f"{template}: шаблон: {' '.join(str(exc).split())}"]
    errors = []
    for dialog in dialogs:
        where = "/".join(dialog.parent.relative_to(root).parts) or "."
        try:
            text = render_history(case_name(dialog.parent), parse_dialog(read_text(dialog)), records)
            problems = check_history([json.loads(line) for line in text.split("\n") if line])
            if problems:
                errors += [f"{where}: {problem}" for problem in problems]
            else:
                (dialog.parent / "history.jsonl").write_text(text, encoding="utf-8", newline="\n")
        except (OSError, ValueError, yaml.YAMLError) as exc:
            errors.append(f"{where}: {' '.join(str(exc).split())}")
    return errors


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="history.jsonl из dialog.md сценариев.")
    parser.add_argument("root", nargs="?", type=Path, default=Path("evals"), metavar="КАТАЛОГ_EVALS",
                        help="каталог evals, по умолчанию evals/")
    errors = build(parser.parse_args(argv).root)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
