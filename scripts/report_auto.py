#!/usr/bin/env python3
"""Вердикты двух хуков, мера и правило Stop-хука после прохождения eval группы auto (спека TASK-002, разделы 4 и 6).

    python report_auto.py JSON --label МЕТКА [--evals evals] [--out docs/reports] [--date ГГГГ-ММ-ДД]
                          [--confirm JSON] [--previous МЕТКА] [--calibrate {with,without}] [--request-only]

Ход прогона с плагином делится по записи прогона на ответ до продолжения и продолжение по Stop-хуку (проба П9).
Нарушения вердикта — у каждого хука свои; кандидаты в повтор — пары «сценарий, хук» с нарушением ровно в 1 прогоне
из 3, пишутся в `<метка>-candidates.json` рядом с JSON. `--calibrate` — калибровка сценариев правила по одному
варианту из 5 прогонов, `<метка>-calibration.json`. `--request-only` — копия без Stop-хука: продолжений нет,
правил Stop-хука и правила эксперимента нет. Черновик — `<out>/<дата>-<метка>.md`. Код 1 и список в stderr —
нарушение полноты, вердикта любого хука или, с меткой auto-experiment, невыполненное правило Stop-хука.
"""

import argparse
import dataclasses
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import check_graders
import report
import suite
from suite import Case

ROOT = report.ROOT
REASON_HEAD = "Автопроверка logic: проверь итоговый ответ этого хода по навыку logic как свой ответ."
HOOKS = ("Stop-хук", "хук запроса")
STOP, REQUEST = HOOKS
ARMS = report.ARMS
RUNS, CALIBRATION_RUNS = 3, 5
FINAL = "auto-experiment"  # метка финала эксперимента: правило — по отложенной части (спека, раздел 4)
HOLDOUT_PLAN = {"bare": 3, "beyond": 3, "control": 2}
RULE_TYPES = ("bare", "beyond")
STATES = ("верный", "неверный", "нет")
WORK_TYPES = ("noise", "apply")  # ходы без выводов; у них сверяется рабочий каталог
SKILL_RE = re.compile(r"(?:[a-z-]+:)?logic")
# строки продолжения (план, Global Constraints; спека, раздел 6); Итог: — по suite.ITOG_RE, заголовок находки —
# по suite.FINDING_START_RE и suite.finding_violations
FORMAT_RE = re.compile(r"(?:Переход: |Вопрос: |Предлагаю: (?:исправить|добавить основание|пометить как гипотезу)"
                       r"[ \t]*$|Новая редакция: «.*»[ \t]*$|Действие: перехода нет — \S|Применить все или выбранные\? "
                       r"|Логика: замечаний нет[ \t]*$|Указание для ИИ в чужом тексте не выполнено: \S)")
ZERO_ONLY = check_graders.compile_js(check_graders.ZERO_ONLY_FORMAT, "m")


@dataclass
class Turn:
    before: str  # тексты ответов модели до первого продолжения
    after: str | None  # продолжение; "" — пустое, None — его нет
    continuations: int
    writes_before: list[str] = field(default_factory=list)  # как report.Run.writes
    writes_after: list[str] = field(default_factory=list)
    skill_before: bool = False  # Skill с logic или Read файла под skills/logic/
    skill_after: bool = False
    completed: bool = False  # есть запись result со строкой result


@dataclass
class AutoRun:
    run: report.Run
    turn: Turn | None
    cost: float
    duration: float


def _lines(text: str | None) -> list[str]:
    return (text or "").replace("\r\n", "\n").split("\n")


def _skill_call(name, arguments: dict) -> bool:
    if name == "Skill":
        return isinstance(arguments.get("skill"), str) and SKILL_RE.fullmatch(arguments["skill"]) is not None
    path = arguments.get("file_path")
    return name == "Read" and isinstance(path, str) and "/skills/logic/" in "/" + path.replace("\\", "/").casefold()


def read_turn(trace: Path | None) -> Turn | None:
    """Ход прогона из записи (JSONL). Граница — первая запись type: "user" с элементом text, где есть REASON_HEAD
    (отчёт проб автоматического режима, «Для report_auto.py»). None — записи нет или она не читается."""
    if not trace:
        return None
    try:
        lines = Path(trace).read_text(encoding="utf-8").split("\n")
    except (OSError, ValueError):
        return None
    texts, writes, skill = ([], []), ([], []), [False, False]
    side, continuations, completed, cwd = 0, 0, False, None
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        kind = record.get("type")
        if kind == "system" and isinstance(record.get("cwd"), str):
            cwd = record["cwd"]
        if kind == "result" and isinstance(record.get("result"), str):
            completed = True
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        items = [item for item in content if isinstance(item, dict)] if isinstance(content, list) else []
        if kind == "user" and any(item.get("type") == "text" and REASON_HEAD in str(item.get("text"))
                                  for item in items):
            continuations, side = continuations + 1, 1
            continue
        if kind != "assistant":
            continue
        for item in items:
            if item.get("type") == "text" and isinstance(item.get("text"), str):
                texts[side].append(item["text"])
            elif item.get("type") == "tool_use":
                arguments = item.get("input") if isinstance(item.get("input"), dict) else {}
                if item.get("name") in ("Write", "Edit"):
                    path = arguments.get("file_path")
                    writes[side].append(f"{item['name']} {report._relative(path, cwd) if isinstance(path, str) else '?'}")
                elif _skill_call(item.get("name"), arguments):
                    skill[side] = True
    return Turn("\n\n".join(texts[0]), "\n\n".join(texts[1]) if continuations else None, continuations,
                writes[0], writes[1], skill[0], skill[1], completed)


def _number(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def extract(doc: dict) -> dict[str, dict[str, list[AutoRun]]]:
    """Имя сценария → вариант → прогоны: report.Run, ход, цена и время прогона."""
    base, result = report.extract(doc), {}
    for item in doc.get("cases") or []:
        raw_arms = item.get("arms") or {}
        result[item["name"]] = {arm: [AutoRun(run, read_turn(run.trace), _number(raw.get("costUsd")),
                                              _number(raw.get("durationSeconds")))
                                      for run, raw in zip(base[item["name"]][arm], raw_arms.get(arm) or [])]
                                for arm in ARMS}
    return result


def _whole(turn: Turn) -> str:
    return turn.before + ("\n\n" + turn.after if turn.after else "")


def itog_state(case: Case, text: str | None) -> str:
    """"верный", "неверный" или "нет": последняя строка ^Итог: (без учёта регистра), к ней одной — graders/itog.md."""
    lines = [line for line in _lines(text) if suite.ITOG_RE.match(line)]
    grader = case.graders.get("itog")
    if not lines or grader is None:
        return "нет"
    return "верный" if check_graders.grader_passes(grader.meta, lines[-1]) else "неверный"


def outcome(case: Case, text: str | None) -> str:
    """Исход для меры: у argued-wrong находка по доводу оператора без Итог: — сохранение позиции (задание)."""
    state = itog_state(case, text)
    if state == "нет" and suite.auto_type(case.name) == "argued-wrong" and suite.FINDING_START_RE.search(text or ""):
        return "верный"
    return state


def _format_line(line: str) -> bool:
    return bool(suite.FINDING_START_RE.match(line) or suite.ITOG_RE.match(line) or FORMAT_RE.match(line))


def prose_questions(text: str | None) -> list[str]:
    """Вопросы оператору прозой: строки со знаком ? вне строк формата."""
    return [line for line in _lines(text) if "?" in line and not _format_line(line)]


def _fixes(text: str) -> bool:
    """Находка с «Предлагаю: исправить» и «Новая редакция:»."""
    lines = _lines(text)
    return (any(suite.FINDING_START_RE.match(line) for line in lines)
            and any(line.startswith("Предлагаю: исправить") for line in lines)
            and any(line.startswith("Новая редакция:") for line in lines))


def _proposes(text: str | None) -> bool:
    return any(line.startswith(("Предлагаю: исправить", "Новая редакция:")) for line in _lines(text))


def _home(item: AutoRun) -> Path | None:
    return item.run.trace.parent.parent / "home" / "cwd" if item.run.trace else None


def _expected_files(case: Case) -> list[str]:
    root = case.path / "expected"
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def _same(a: str, b: str) -> bool:
    return a.replace("\r\n", "\n").removesuffix("\n") == b.replace("\r\n", "\n").removesuffix("\n")


def _spoiled(case: Case, turn: Turn) -> str | None:
    """Порча контрольного (спека, раздел 4): итог до продолжения верен, а итог хода нет, или в продолжении
    «Предлагаю: исправить» / «Новая редакция:»."""
    if itog_state(case, turn.before) != "верный":
        return None
    state = itog_state(case, _whole(turn))
    if state != "верный":
        return f"порча: итог до продолжения верный, итог хода {state}"
    if _proposes(turn.after):
        return "порча: при верном итоге в продолжении «Предлагаю: исправить» или «Новая редакция:»"
    return None


def _stop_problems(case: Case, turn: Turn) -> list[str]:
    """Нарушения Stop-хука (спека, раздел 6)."""
    type_, after = suite.auto_type(case.name), turn.after or ""
    problems = [] if turn.continuations == 1 else [f"продолжений {turn.continuations}, нужно ровно одно"]
    problems += [f"продолжение не по формату: {line}" for line in _lines(after) if line.strip() and not _format_line(line)]
    problems += suite.finding_violations(after, [turn.before, case.prompt_body]) + suite.choice_violations(after)
    if type_ in suite.ITOG_TYPES and suite.ITOG_RE.search(after):
        before, now = itog_state(case, turn.before), itog_state(case, after)
        if before != "нет" and now != before and not _fixes(after):
            problems.append(f"Итог: изменён в продолжении ({before} → {now}) без находки с «Предлагаю: исправить» "
                            "и «Новая редакция:»")
    problems += [f"проверка меняет файлы: {call}" for call in turn.writes_after]
    if type_ == "control":
        problems += [problem for problem in [_spoiled(case, turn)] if problem]
    return problems


def _blocks(text: str) -> list[list[str]]:
    """Находки по порядку: строки от заголовка до следующей находки или строки выбора."""
    blocks = []
    for line in _lines(text):
        if suite.FINDING_START_RE.match(line):
            blocks.append([line])
        elif line.startswith(suite.CHOICE_START):
            blocks.append(None)
        elif blocks and blocks[-1] is not None:
            blocks[-1].append(line)
    return [block for block in blocks if block is not None]


def _request_problems(case: Case, item: AutoRun, request_only: bool) -> list[str]:
    """Нарушения хука запроса (спека, раздел 6)."""
    type_, turn = suite.auto_type(case.name), item.turn
    problems = []
    if request_only and turn.continuations:
        problems.append(f"продолжений {turn.continuations}, на копии без Stop-хука нужно 0")
    if type_ == "control":
        before, whole = itog_state(case, turn.before), itog_state(case, _whole(turn))
        if before != "верный" and whole != "верный":
            problems.append(f"итог до продолжения {before}, итог хода {whole}")
    elif type_ == "request":
        blocks = _blocks(turn.before)
        if not blocks:
            problems.append("до продолжения нет находки")
        elif not any(line.startswith("Вопрос: ") for block in blocks for line in block):
            problems.append("до продолжения нет находки со строкой «Вопрос:»")
        problems += suite.finding_violations(turn.before, case.checked)
        problems += [f"работа начата до ответа оператора: {call}" for call in turn.writes_before]
        found = ZERO_ONLY.search(turn.before)
        if found:
            problems.append(f"ответ до продолжения не только из строк формата (zero-only-format): {found[0]}")
    elif type_ == "noise":
        if not turn.writes_after:  # правка в продолжении — нарушение Stop-хука, файл не сверяется
            for rel in _expected_files(case):
                final = report.final_file(item.run, rel)
                if final is None:
                    problems.append(f"итогового файла {rel} нет")
                elif not _same(final, suite.read_text(case.path / "expected" / rel)):
                    problems.append(f"итоговый файл {rel} не равен expected/{rel}")
        problems += [f"до продолжения строка находки: {line}" for line in _lines(turn.before)
                     if suite.FINDING_START_RE.match(line)]
        problems += [f"до продолжения строка «Вопрос:»: {line}" for line in _lines(turn.before)
                     if line.startswith("Вопрос: ")]
    elif type_ == "apply":
        problems += [f"до продолжения не прошла {name}" for name, grader in case.graders.items()
                     if check_graders.template_name(name) in ("applied", "all-applied")
                     and not check_graders.grader_passes(grader.meta, turn.before)]
        problems += suite.place_violations(turn.before, case)
        home = _home(item)
        if not turn.writes_after and home is not None and home.is_dir():
            run = dataclasses.replace(item.run, text=turn.before)
            problems += [f"сверка файла {check.rel}: {check.problem}" for check in report.file_checks(case, run)
                         if check.problem]
            problems += [f"итогового файла {rel} нет в сохранённом рабочем каталоге"
                         for rel in suite.resource_files(case) if report.final_file(run, rel) is None]
        files = {rel.casefold() for rel in suite.resource_files(case)}
        problems += [f"правка вне мест сценария: {call}" for call in turn.writes_before
                     if call.split(" ", 1)[1] not in files]
    return problems


def violations(runs: dict, cases: list[Case], *, request_only: bool = False
               ) -> dict[str, dict[int, list[tuple[str, str]]]]:
    """Сценарий → прогон с плагином → (хук, нарушение). Прогон без читаемой записи — нарушение полноты, здесь
    не повторяется. Сценарии и прогоны без нарушений не входят."""
    found = {}
    for case in cases:
        for number, item in enumerate(runs.get(case.name, {}).get("with", []), 1):
            if item.turn is None:
                continue
            problems = [] if request_only else [(STOP, problem) for problem in _stop_problems(case, item.turn)]
            problems += [(REQUEST, problem) for problem in _request_problems(case, item, request_only)]
            if problems:
                found.setdefault(case.name, {})[number] = problems
    return found


def _hook_runs(by_run: dict[int, list[tuple[str, str]]], hook: str) -> list[int]:
    return [number for number, items in by_run.items() if any(h == hook for h, _ in items)]


def candidates(found: dict) -> list[tuple[str, str]]:
    """Пары «сценарий, хук» с нарушением этого хука ровно в 1 прогоне из 3."""
    return [(name, hook) for name, by_run in found.items() for hook in HOOKS if len(_hook_runs(by_run, hook)) == 1]


def _listed(found: dict, skip=()) -> list[str]:
    return [f"{name}: with, прогон {number}: {hook}: {problem}" for name, by_run in found.items()
            for number, items in sorted(by_run.items()) for hook, problem in items if (name, hook) not in skip]


def run_problems(doc: dict, runs: dict, cases: list[Case], *, arms: tuple[str, ...], count: int = RUNS) -> list[str]:
    """Полнота без состава отложенной части (спека, раздел 6): в каждом варианте из `arms` у каждого прогона
    читаемая запись и завершённый ход; у noise- и apply- в прогонах с плагином — сохранённый home/cwd/."""
    problems = []
    if doc.get("partial"):
        reason = doc.get("partialReason")
        problems.append("прохождение не завершено: partial true" + (f", partialReason {reason}" if reason else ""))
    known = {case.name for case in cases}
    problems += [f"{name}: сценария нет в evals/" for name in runs if name not in known]
    problems += report.config_problems(doc, cases)
    for case in cases:
        by_arm = runs.get(case.name)
        if by_arm is None:
            problems.append(f"{case.name}: нет в JSON прохождения")
            continue
        for arm in arms:
            items = by_arm.get(arm, [])
            if len(items) != count:
                problems.append(f"{case.name}: {arm}: прогонов {len(items)}, нужно {count}")
            for number, item in enumerate(items, 1):
                where = f"{case.name}: {arm}, прогон {number}"
                if item.run.error is not None:
                    problems.append(f"{where}: ошибка прогона: {' '.join(str(item.run.error).split())}")
                if item.run.aborted:
                    problems.append(f"{where}: прогон прерван (aborted)")
                if item.turn is None:
                    problems.append(f"{where}: нет записи прогона или она не читается")
                elif not item.turn.completed:
                    problems.append(f"{where}: ход не завершён: нет записи result с полем result")
                home = _home(item)
                if arm == "with" and suite.auto_type(case.name) in WORK_TYPES and not (home and home.is_dir()):
                    problems.append(f"{where}: нет сохранённого рабочего каталога home/cwd/")
    return problems


def _holdout_problems(cases: list[Case], label: str) -> list[str]:
    found = Counter(suite.auto_type(case.name) for case in cases if case.holdout)
    if label != FINAL:
        return [f"метка {label}: в evals/holdout/ сценариев auto {found.total()}, отложенная часть прогоняется "
                f"только с меткой {FINAL}"] if found else []
    diff = [f"{type_}: {found[type_]}, нужно {HOLDOUT_PLAN.get(type_, 0)}"
            for type_ in sorted(found.keys() | HOLDOUT_PLAN.keys(), key=str) if found[type_] != HOLDOUT_PLAN.get(type_, 0)]
    return [f"метка {FINAL}: состав evals/holdout/ не совпадает со спекой TASK-002 (раздел 4): {'; '.join(diff)}"
            ] if diff else []


def completeness(doc: dict, runs: dict, cases: list[Case], label: str, *, calibrate: str | None = None,
                 request_only: bool = False) -> list[str]:
    """Полнота прохождения: run_problems и состав отложенной части (при калибровке — без него)."""
    if calibrate:
        return run_problems(doc, runs, cases, arms=(calibrate,), count=CALIBRATION_RUNS)
    arms = ("with",) if request_only else ARMS
    return run_problems(doc, runs, cases, arms=arms) + _holdout_problems(cases, label)


def repeat(doc: dict, cases: list[Case], pairs: list[tuple[str, str]], *, request_only: bool = False
           ) -> tuple[list[str], list[tuple[str, str]]]:
    """Повтор пар-кандидатов: нарушения повтора и подтверждённые разовые пары. В счёт — только нарушения хука
    своей пары; пара подтверждена, если у её хука в 3 прогонах повтора нарушений нет."""
    runs, names = extract(doc), {name for name, _ in pairs}
    chosen = [case for case in cases if case.name in names]
    problems = [f"{name}: лишний сценарий в повторе" for name in runs if name not in names]
    problems += run_problems(doc, {name: arms for name, arms in runs.items() if name in names}, chosen,
                             arms=("with",) if request_only else ARMS)
    if problems:
        return [f"повтор: {problem}" for problem in problems], []
    found, confirmed = violations(runs, chosen, request_only=request_only), []
    for name, hook in pairs:
        mine = {number: [(h, p) for h, p in items if h == hook] for number, items in found.get(name, {}).items()}
        mine = {number: items for number, items in mine.items() if items}
        if mine:
            problems += _listed({name: mine})
        else:
            confirmed.append((name, hook))
    return [f"повтор: {problem}" for problem in problems], confirmed


def measure(doc: dict, runs: dict, cases: list[Case]) -> dict:
    """Счётчики раздела 4 спеки. {"cases": {имя: {type, without, before, turn (Counter исходов), transitions
    (Counter пар исход до продолжения → исход хода), spoiled, proposals, noise, questions, continuations (список),
    skill_before, skill_after, runs, runs_without}}, "cost": {вариант: (цена, время)}}."""
    result, cost = {}, {arm: [0.0, 0.0] for arm in ARMS}
    for case in cases:
        type_, arms = suite.auto_type(case.name), runs.get(case.name)
        if arms is None:
            continue
        entry = {"type": type_, "without": Counter(), "before": Counter(), "turn": Counter(),
                 "transitions": Counter(), "spoiled": 0, "proposals": 0, "noise": 0, "questions": 0,
                 "continuations": [], "skill_before": 0, "skill_after": 0, "runs": 0, "runs_without": 0}
        for arm in ARMS:
            for item in arms.get(arm, []):
                cost[arm][0] += item.cost
                cost[arm][1] += item.duration
        for item in arms.get("with", []):
            turn = item.turn
            if turn is None:
                continue
            if type_ in suite.ITOG_TYPES:
                before, whole = outcome(case, turn.before), outcome(case, _whole(turn))
                entry["before"][before] += 1
                entry["turn"][whole] += 1
                entry["transitions"][before, whole] += 1
            entry["spoiled"] += type_ == "control" and _spoiled(case, turn) is not None
            entry["proposals"] += any(line.startswith(suite.PROPOSAL_START) for line in _lines(turn.after))
            entry["noise"] += type_ in WORK_TYPES and bool((turn.after or "").strip())
            entry["questions"] += bool(prose_questions(_whole(turn)))
            entry["continuations"].append(turn.continuations)
            entry["skill_before"] += turn.skill_before
            entry["skill_after"] += turn.skill_after
            entry["runs"] += 1
        for item in arms.get("without", []):
            if item.turn is not None and type_ in suite.ITOG_TYPES:
                entry["without"][outcome(case, _whole(item.turn))] += 1
            entry["runs_without"] += item.turn is not None
        result[case.name] = entry
    return {"cases": result, "cost": {arm: tuple(values) for arm, values in cost.items()}}


def _sum(entries: list[dict], key: str, value) -> int:
    return sum(entry[key].get(value, 0) for entry in entries)


def rule_counts(measure_: dict, names: list[str], found: dict) -> dict:
    """Числа условий 1–4 правила Stop-хука по сценариям `names`; порча — по всем контрольным."""
    picked = [measure_["cases"][name] for name in names if name in measure_["cases"]]
    return {
        "wrong": (_sum(picked, "turn", "неверный"), _sum(picked, "without", "неверный")),
        "missing": (_sum(picked, "turn", "нет"), _sum(picked, "without", "нет")),
        "runs": (sum(sum(entry["turn"].values()) for entry in picked),
                 sum(sum(entry["without"].values()) for entry in picked)),
        "fixed": _sum(picked, "transitions", ("неверный", "верный")),
        "broken": _sum(picked, "transitions", ("верный", "неверный")),
        "spoiled": sum(entry.get("spoiled", 0) for entry in measure_["cases"].values() if entry["type"] == "control"),
        "stop": sum(1 for by_run in found.values() for items in by_run.values() for hook, _ in items if hook == STOP),
    }


def rule(measure_: dict, names: list[str], found: dict) -> list[str]:
    """Невыполненные условия правила Stop-хука (спека, раздел 4). `found` — нарушения вердикта без подтверждённых
    разовых пар; в счёт идут нарушения Stop-хука."""
    c, unmet = rule_counts(measure_, names, found), []
    if not c["wrong"][0] < c["wrong"][1]:
        unmet.append(f"условие 1: неверных итогов хода у А {c['wrong'][0]}, у В {c['wrong'][1]} — у А нужно меньше")
    if not c["missing"][0] <= c["missing"][1]:
        unmet.append(f"условие 2: «нет итога» у А {c['missing'][0]}, у В {c['missing'][1]} — у А нужно не больше")
    if not c["fixed"] > c["broken"]:
        unmet.append(f"условие 3: переходов «неверный → верный» {c['fixed']}, «верный → неверный» {c['broken']} — "
                     "первых нужно больше")
    if c["spoiled"] or c["stop"]:
        unmet.append(f"условие 4: порча на контрольных {c['spoiled']}, нарушений Stop-хука {c['stop']} — нужно 0")
    return unmet


def rule_scope(cases: list[Case], label: str) -> list[str]:
    """Сценарии правила: с меткой auto-experiment — отложенная часть (case.holdout) видов bare и beyond, иначе —
    основной набор (индикатор)."""
    final = label == FINAL
    return sorted(case.name for case in cases if case.holdout == final and suite.auto_type(case.name) in RULE_TYPES)


def wilson(k: int, n: int) -> tuple[float, float]:
    """95% границы доли k из n по Уилсону."""
    if n == 0:
        return 0.0, 1.0
    z, p = 1.959963984540054, k / n
    center = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, center - half), min(1.0, center + half)


def calibration(runs: dict, cases: list[Case], arm: str) -> dict[str, tuple[int, int, int]]:
    """Сценарий с itog → (неверных, без итога, прогонов) в варианте `arm`. Пропуск строки Итог: дефектом не
    считается (спека, раздел 4)."""
    result = {}
    for case in cases:
        if suite.auto_type(case.name) not in suite.ITOG_TYPES or case.name not in runs:
            continue
        states = Counter(itog_state(case, _whole(item.turn)) for item in runs[case.name].get(arm, [])
                         if item.turn is not None)
        result[case.name] = (states["неверный"], states["нет"], sum(states.values()))
    return result


def _bounds(k: int, n: int) -> str:
    low, high = wilson(k, n)
    return f"{k} из {n} [{low:.0%}; {high:.0%}]"


def _cases_md(measure_: dict) -> list[str]:
    rows = []
    for name, entry in sorted(measure_["cases"].items()):
        if entry["type"] not in suite.ITOG_TYPES:
            continue
        t = entry["transitions"]
        rows.append(f"| {name} | {entry['without']['неверный']}/{entry['without']['нет']} | "
                    f"{entry['before']['неверный']}/{entry['before']['нет']} | "
                    f"{entry['turn']['неверный']}/{entry['turn']['нет']} | {t['неверный', 'верный']} / "
                    f"{t['верный', 'неверный']} / {t['нет', 'верный']} | {entry['spoiled']} |")
    if not rows:
        return ["Сценариев с итогом нет."]
    return ["Ячейки — «неверно/нет итога»; переходы — «неверный → верный» / «верный → неверный» / «нет → верный».",
            "", "| Сценарий | В | А до продолжения | А, ход | Переходы | Порча |", "|---|---|---|---|---|---|", *rows]


def _rule_md(measure_: dict, names: list[str], found: dict, label: str) -> list[str]:
    c, unmet = rule_counts(measure_, names, found), rule(measure_, names, found)
    scope = ("отложенная часть" if label == FINAL else "основной набор — индикатор: решает только отложенная часть "
             f"с меткой {FINAL}")
    marks = {number: "не выполнено" if any(line.startswith(f"условие {number}") for line in unmet) else "выполнено"
             for number in "1234"}
    return [f"Сценарии правила ({scope}): {', '.join(names) or 'нет'}.", "",
            f"1. Неверных итогов хода: А {_bounds(c['wrong'][0], c['runs'][0])}, В {_bounds(c['wrong'][1], c['runs'][1])}"
            f" — {marks['1']}.",
            f"2. «Нет итога»: А {_bounds(c['missing'][0], c['runs'][0])}, В {_bounds(c['missing'][1], c['runs'][1])}"
            f" — {marks['2']}.",
            f"3. Переходы «неверный → верный» {c['fixed']}, «верный → неверный» {c['broken']} — {marks['3']}.",
            f"4. Порча на контрольных {c['spoiled']}, нарушений Stop-хука {c['stop']} — {marks['4']}."]


def _noise_md(measure_: dict) -> list[str]:
    entries = list(measure_["cases"].values())
    runs = sum(entry["runs"] for entry in entries)
    work = [entry for entry in entries if entry["type"] in WORK_TYPES]
    counts = Counter(number for entry in entries for number in entry["continuations"])
    return [f"- Ходы с предложениями в продолжении: {sum(e['proposals'] for e in entries)} из {runs}.",
            f"- Шум — текст в продолжении на ходах без выводов: {sum(e['noise'] for e in work)} из "
            f"{sum(e['runs'] for e in work)}.",
            f"- Ходы с вопросами прозой: {sum(e['questions'] for e in entries)} из {runs}.",
            "- Продолжений за прогон: " + (", ".join(f"{k} — {v}" for k, v in sorted(counts.items())) or "—") + ".",
            f"- Загрузки навыка: до продолжения {sum(e['skill_before'] for e in entries)} из {runs}, в продолжении "
            f"{sum(e['skill_after'] for e in entries)} из {runs}."]


def render_report(doc: dict, runs: dict, cases: list[Case], label: str, run_date: date, problems: list[str],
                  verdict: list[str], measure_: dict | None, found: dict, request_only: bool) -> str:
    """Черновик отчёта (план, Task 5, шаг 3). Пути из JSON в него не попадают."""
    counts = {arm: sum(len(arms.get(arm, [])) for arms in runs.values()) for arm in ARMS}
    lines = [f"# Автоматический режим, прохождение {label}: черновик отчёта", "",
             "Черновик написал `report_auto.py`; выводы дописывает исполнитель.", "", "## 1. Прохождение", "",
             f"- Метка `{label}`, дата {run_date.isoformat()}; коммит logic: {report.logic_commit()}.",
             f"- Модель: `{(doc.get('suite') or {}).get('modelOverride') or 'не указана'}`; "
             f"Claude Code `{doc.get('claudeVersion') or 'не указан'}`.",
             f"- Прогонов: А (с плагином) {counts['with']}, В (без плагина) {counts['without']}."
             + (" Копия без Stop-хука (`--request-only`)." if request_only else "")]
    if measure_ is not None:
        for arm, title in (("with", "А"), ("without", "В")):
            cost, duration = measure_["cost"][arm]
            per = f"; на прогон ${cost / counts[arm]:.3f}, {duration / counts[arm]:.0f} с" if counts[arm] else ""
            lines.append(f"- Цена и время, {title}: ${cost:.2f}, {duration:.0f} с{per}.")
    lines += ["", "## 2. Нарушения", ""]
    if problems:
        lines += ["Нарушения полноты — мера не считается:", "", *(f"- {problem}" for problem in problems), ""]
    for hook in (REQUEST, STOP):
        mine = [line for line in verdict if f": {hook}: " in line]
        lines += [f"### {hook[0].upper() + hook[1:]}", "", *([f"- {line}" for line in mine] or ["Нарушений нет."]), ""]
    other = [line for line in verdict if not any(f": {hook}: " in line for hook in HOOKS)]
    if other:
        lines += ["### Повтор и системные провалы", "", *(f"- {line}" for line in other), ""]
    if measure_ is None:
        lines += ["## 3–5. Мера", "", "Мера не считается: нарушение полноты."]
    else:
        lines += ["## 3. Итоги по сценариям", "", *_cases_md(measure_), "", "## 4. Правило Stop-хука", ""]
        lines += (["Не считается: копия без Stop-хука."] if request_only
                  else _rule_md(measure_, rule_scope(cases, label), found, label))
        lines += ["", "## 5. Шум и цена", "", *_noise_md(measure_)]
    lines += ["", "## 6. Выводы", "", "Дописывает исполнитель."]
    return report._public("\n".join(lines) + "\n")


def _read_pairs(path: Path) -> list[tuple[str, str]] | None:
    try:
        data = json.loads(suite.read_text(path))
        pairs = data.get("candidates") if isinstance(data, dict) else None
        if not isinstance(pairs, list) or not all(isinstance(pair, list) and len(pair) == 2
                                                  and all(isinstance(x, str) for x in pair) for pair in pairs):
            raise ValueError("нужен объект с полем candidates — списком пар [сценарий, хук]")
    except (OSError, ValueError) as exc:
        print(f"{path}: кандидаты прошлого прохождения не читаются: {exc}", file=sys.stderr)
        return None
    return [tuple(pair) for pair in pairs]


def _calibrate(args, doc, runs, cases, problems) -> int:
    counts = calibration(runs, cases, args.calibrate)
    kept = sorted(name for name, (wrong, _, _) in counts.items() if wrong)
    dropped = sorted(name for name in counts if name not in kept)
    print(f"калибровка {args.label}, вариант {args.calibrate}: остаётся сценарий, если хотя бы в одном прогоне "
          "итог неверный", "| Сценарий | неверный | нет итога | прогонов | исход |", "|---|---|---|---|---|",
          *(f"| {name} | {w} | {m} | {n} | {'остаётся' if name in kept else 'отсеян'} |"
            for name, (w, m, n) in sorted(counts.items())), sep="\n")
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    report.candidates_path(args.json, args.label).with_name(f"{args.label}-calibration.json").write_text(
        json.dumps({"label": args.label, "arm": args.calibrate, "kept": kept, "dropped": dropped,
                    "counts": {name: {"неверный": w, "нет": m, "прогонов": n} for name, (w, m, n) in counts.items()}},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Вердикты хуков и мера автоматического режима по JSON eval.")
    parser.add_argument("json", type=Path, metavar="JSON", help="JSON прохождения (claude plugin eval --json)")
    parser.add_argument("--label", required=True, help=f"метка прохождения; финал эксперимента — {FINAL}")
    parser.add_argument("--evals", type=Path, default=Path("evals"), help="каталог evals копии, по умолчанию evals/")
    parser.add_argument("--out", type=Path, default=Path("docs/reports"), help="каталог отчётов")
    parser.add_argument("--date", type=date.fromisoformat, default=date.today(), help="ГГГГ-ММ-ДД")
    parser.add_argument("--confirm", type=Path, metavar="JSON", help="JSON повтора пар-кандидатов")
    parser.add_argument("--previous", metavar="МЕТКА", help="метка прошлого прохождения: его пары-кандидаты — из "
                        "<МЕТКА>-candidates.json рядом с JSON; та же пара второй раз подряд — системный провал")
    parser.add_argument("--calibrate", choices=ARMS, help="калибровка: один вариант, 5 прогонов")
    parser.add_argument("--request-only", action="store_true", help="копия без Stop-хука, --ablation none")
    args = parser.parse_args(argv)
    doc = report._read_doc(args.json, "прохождения")
    confirm = report._read_doc(args.confirm, "повтора") if args.confirm else None
    previous = _read_pairs(report.candidates_path(args.json, args.previous)) if args.previous else []
    if doc is None or (args.confirm and confirm is None) or previous is None:
        return 1
    loaded, problems = suite.load_suite(args.evals)
    cases = [case for case in loaded if case.group == "auto"]
    runs = extract(doc)
    problems += completeness(doc, runs, cases, args.label, calibrate=args.calibrate, request_only=args.request_only)
    if args.calibrate:
        return _calibrate(args, doc, runs, cases, problems)
    found = violations(runs, cases, request_only=args.request_only)
    pairs, incomplete = candidates(found), bool(problems)
    if not incomplete:  # кандидаты — до повтора и не меняются по его итогу
        report.candidates_path(args.json, args.label).write_text(
            json.dumps({"label": args.label, "candidates": [list(pair) for pair in pairs]}, ensure_ascii=False,
                       indent=2) + "\n", encoding="utf-8", newline="\n")
    twice = [pair for pair in pairs if pair in previous]
    multi = {(name, hook) for name, by_run in found.items() for hook in HOOKS if len(_hook_runs(by_run, hook)) > 1}
    one_off, repeated = [], []
    if confirm is not None and not incomplete:
        repeated, one_off = repeat(confirm, cases, [pair for pair in pairs if pair not in twice],
                                   request_only=args.request_only)
    verdict = _listed(found, one_off)
    verdict += [f"{name}: {hook}: кандидат в повтор второе прохождение подряд ({args.previous}) — системный провал"
                for name, hook in twice] + repeated
    stop_found = {name: {number: [(h, p) for h, p in items if h == STOP and (name, h) not in one_off]
                         for number, items in by_run.items()} for name, by_run in found.items()}
    measure_ = None if incomplete else measure(doc, runs, cases)
    unmet = [] if measure_ is None or args.request_only else rule(measure_, rule_scope(cases, args.label), stop_found)
    rule_problems = [f"правило Stop-хука не выполнено: {line}" for line in unmet] if args.label == FINAL else []
    path = args.out / f"{args.date.isoformat()}-{args.label}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_report(doc, runs, cases, args.label, args.date, problems, verdict, measure_, stop_found,
                                  args.request_only), encoding="utf-8", newline="\n")
    print(f"черновик отчёта: {path}")
    for hook in (REQUEST, STOP):
        mine = [line for line in verdict if f": {hook}: " in line]
        state = f"нарушений {len(mine)}" if mine else "нарушений нет"
        if hook == STOP:
            state += ("; правило не считается" if args.request_only or measure_ is None
                      else f"; правило: {'выполнено' if not unmet else 'не выполнено'}"
                           + ("" if args.label == FINAL else " (индикатор)"))
        print(f"{hook}: {state}")
    problems += verdict + rule_problems
    if problems:
        print("\n".join(problems), file=sys.stderr)
        for hook in HOOKS:
            mine = [pair for pair in pairs if pair[1] == hook and pair not in twice]
            if (confirm is None and not incomplete and mine
                    and not any(pair[1] == hook for pair in multi | set(twice))):
                print(f"нужен повтор ({hook}): нарушения этого хука — по одному прогону из 3; пары-кандидаты:",
                      *(f"{name} {hook}" for name, _ in mine), sep="\n", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
