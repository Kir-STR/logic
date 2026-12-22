#!/usr/bin/env python3
"""Применения навыка logic по записям сеансов Claude Code.

    python scripts/usage.py --since ГГГГ-ММ-ДД [--root ~/.claude/projects]

Ход — от сообщения оператора до следующего. Печатает запрос, ответ и следующую реплику ходов, где навык вызван
(«навык»), предложения применены («применение») или автопроверка дала находку либо «Логика: замечаний нет»
(«автопроверка»). Молчаливые срабатывания автопроверки только считает. Дата — по UTC. Вывод содержит тексты чужих
проектов: в репозиторий его не переносить.
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import suite

HOOK_HEAD = "Автопроверка logic:"
SKILLS = ("logic", "logic:logic")
COMMAND_RE = re.compile(r"<command-name>/(?:logic:)?logic</command-name>")
VERSION_RE = re.compile(r"Base directory for this skill: .*[\\/]logic[\\/]logic[\\/]([^\\/]+)[\\/]skills[\\/]logic")
CHECKED_RE = re.compile(suite.FINDING_START_RE.pattern + r"|^Логика: замечаний нет", re.M)
APPLIED_RE = re.compile(r"^(?:Применено|Не применено):", re.M)


@dataclass
class Turn:
    ts: str
    ask: str
    texts: list[str] = field(default_factory=list)
    skill: bool = False
    hook: bool = False
    version: str = "?"

    @property
    def answer(self) -> str:
        return "\n\n".join(self.texts)

    @property
    def kind(self) -> str | None:
        if COMMAND_RE.search(self.ask) or (self.skill and not self.hook):
            return "навык"
        if APPLIED_RE.search(self.answer):
            return "применение"
        return "автопроверка" if self.hook and CHECKED_RE.search(self.answer) else None


def _records(path: Path):
    for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def _items(record: dict) -> list[dict]:
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [item for item in content or [] if isinstance(item, dict)]


def _by_operator(record: dict, items: list[dict]) -> bool:
    """Сообщение оператора, а не служебное: тело навыка, результат инструмента, сводка сжатия, уведомление."""
    return not (record.get("isMeta") or record.get("isCompactSummary")
                or (record.get("origin") or {}).get("kind", "human") != "human"
                or any(item.get("type") == "tool_result" for item in items))


def turns(path: Path) -> list[Turn]:
    found: list[Turn] = []
    for record in _records(path):
        items = _items(record)
        text = "\n".join(item["text"] for item in items if item.get("type") == "text")
        if record.get("type") == "user" and _by_operator(record, items):
            found.append(Turn(record.get("timestamp") or "", text))
        elif not found:
            continue
        elif record.get("type") == "user":
            version = VERSION_RE.search(text)
            found[-1].version = version[1] if version else found[-1].version
        elif record.get("type") == "attachment":
            attachment = record.get("attachment") or {}
            found[-1].hook |= (attachment.get("type") == "hook_additional_context"
                               and HOOK_HEAD in str(attachment.get("content")))
        elif record.get("type") == "assistant":
            found[-1].texts += [text] if text else []
            found[-1].skill |= any(item.get("name") == "Skill" and (item.get("input") or {}).get("skill") in SKILLS
                                   for item in items)
    return found


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Применения навыка logic по записям сеансов Claude Code.")
    parser.add_argument("--since", required=True, metavar="ГГГГ-ММ-ДД", help="с какой даты, UTC")
    parser.add_argument("--root", type=Path, default=Path.home() / ".claude" / "projects", help="каталог записей")
    args = parser.parse_args(argv)
    if not args.root.is_dir():
        print(f"{args.root}: нет каталога", file=sys.stderr)
        return 1
    uses = fired = checked = 0
    for path in sorted(args.root.glob("*/*.jsonl")):
        found = turns(path)
        for turn, after in zip(found, [*found[1:], None]):
            if turn.ts < args.since:
                continue
            fired += turn.hook
            checked += turn.kind == "автопроверка"
            uses += turn.kind == "навык"
            if turn.kind:
                print(f"## {turn.ts} · {path.parent.name} · {path.stem[:8]} · {turn.kind} · плагин {turn.version}\n"
                      f"[запрос]\n{turn.ask}\n[ответ]\n{turn.answer}\n[дальше]\n{after.ask if after else '—'}\n")
    print(f"Итого: применений {uses}; автопроверка: срабатываний {fired}, с ответом проверки {checked}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
