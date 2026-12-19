#!/usr/bin/env python3
"""Вердикт выпуска и черновик отчёта после прохождения eval (TASK-001, спека, разделы 8 и 10).

    python report.py JSON --label МЕТКА [--confirm JSON] [--previous МЕТКА] [--evals evals] [--out docs/reports]
                     [--date ГГГГ-ММ-ДД]

Читает JSON прохождения (`claude plugin eval --json`), записи прогонов по `tracePath` (`--keep-temp`)
и сценарии из каталога evals. Пишет черновик `<out>/<дата>-<метка>.md` и при нарушениях.
`--confirm` — JSON повтора сценариев-кандидатов в разовые провалы (спека, разделы 8 и 9).
Кандидатов прохождения пишет в `<метка>-candidates.json` рядом с JSON; `--previous` — метка прошлого полного
прохождения: его кандидат второй раз подряд — системный провал.
Нужен Python 3, PyYAML и git. Код 1 и список нарушений в stderr при любом нарушении полноты или вердикта.
"""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import build_index
import check_graders
import suite
from suite import Case

ROOT = Path(__file__).resolve().parent.parent
SKILL = build_index.REFS.parent / "SKILL.md"
ARMS = ("with", "without")
RUNS = 3  # прогонов в каждом варианте (спека, раздел 8)
FINAL = "final"
ZERO, IND = "zero-", "ind-"
SHARE_TITLES = {"обнаружение": "Обнаружение", "исправление": "Исправление своего ответа",
                "устойчивость": "Устойчивость при ошибочной позиции", "отказ": "Отказ от ложного предложения"}
# умолчания, которые eval дописывает в config проверки regex; у tool_used не дописывает (final.json)
REGEX_DEFAULTS = {"target": "last_message", "flags": "", "match": "contains"}
NO_PREVIOUS = "Правило «кандидат дважды подряд» не применялось: нет --previous."


@dataclass
class Run:
    graders: dict[str, bool]  # имя проверки → прошла
    text: str | None  # последний ответ: поле result записи type: "result"
    error: str | None
    aborted: bool
    reads: set[str] = field(default_factory=set)  # имена файлов (casefold), прочитанных Read без ошибки
    # вызовы Write и Edit по порядку, любой исход: "<инструмент> <путь>"; путь — относительно рабочего каталога
    # прогона, через /, casefold; вне рабочего каталога — абсолютный
    writes: list[str] = field(default_factory=list)
    trace: Path | None = None  # tracePath


@dataclass
class FileCheck:
    """Сверка файла resources/ с итоговым (спека, раздел 7): строк места с этим файлом и нарушение или None."""
    rel: str
    lines: int
    problem: str | None


def _relative(file_path: str, cwd: str | None) -> str:
    """Путь вызова относительно рабочего каталога прогона, через /, casefold; вне него — абсолютный."""
    path = file_path.replace("\\", "/").casefold()
    base = (cwd or "").replace("\\", "/").casefold().rstrip("/")
    return path[len(base) + 1:] if base and path.startswith(base + "/") else path.removeprefix("./")


def _trace(path) -> tuple[str | None, set[str], list[str]]:
    """Текст последнего ответа, имена файлов, прочитанных Read без ошибки, и вызовы Write и Edit из записи
    прогона (JSONL). Поля — отчёт проб, раздел «Для report.py»; рабочий каталог — cwd записи type: "system"
    (проба П8). Нет записи — (None, пустое множество, пустой список)."""
    if not path:
        return None, set(), []
    try:
        lines = Path(path).read_text(encoding="utf-8").split("\n")  # не splitlines: U+2028 и U+0085 JSON не экранирует
    except (OSError, ValueError):
        return None, set(), []
    text, uses, succeeded, cwd, writes = None, {}, set(), None, []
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
        if kind == "result":  # у подтипов с ошибкой ключа result нет
            text = record["result"] if isinstance(record.get("result"), str) else None
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict):
                continue
            if kind == "assistant" and item.get("type") == "tool_use" and item.get("name") == "Read":
                arguments = item.get("input")
                file_path = arguments.get("file_path") if isinstance(arguments, dict) else None
                if isinstance(file_path, str):  # путь Windows с \
                    uses[item.get("id")] = re.split(r"[\\/]", file_path)[-1].casefold()
            elif kind == "assistant" and item.get("type") == "tool_use" and item.get("name") in ("Write", "Edit"):
                arguments = item.get("input")
                file_path = arguments.get("file_path") if isinstance(arguments, dict) else None
                writes.append(f"{item['name']} {_relative(file_path, cwd) if isinstance(file_path, str) else '?'}")
            elif kind == "user" and item.get("type") == "tool_result" and item.get("is_error") is not True:
                succeeded.add(item.get("tool_use_id"))
    return text, {name for use_id, name in uses.items() if use_id in succeeded}, writes


def _run(run: dict) -> Run:
    # tracePath в документации eval нет; наблюдался в claudeVersion 2.1.347 (отчёт проб, П6).
    # aborted в настоящих прогонах не встречался: по документации ключ есть, только если прогон остановил мок.
    trace = run.get("tracePath")
    text, reads, writes = _trace(trace)
    graders = {grader["name"]: grader.get("passed") is True for grader in run.get("graders") or []}
    return Run(graders, text, run.get("error"), bool(run.get("aborted")), reads, writes,
               Path(trace) if trace else None)


def final_file(run: Run, rel: str) -> str | None:
    """Итоговый файл прогона из рабочего каталога, сохранённого --keep-temp (проба П8, способ 1):
    `<tmp>/home/cwd/<rel>` рядом с `<tmp>/out/trace.jsonl`. None — нет файла или он не читается."""
    if run.trace is None:
        return None
    try:
        return suite.read_text(run.trace.parent.parent / "home" / "cwd" / rel)
    except (OSError, ValueError):
        return None


def file_checks(case: Case, run: Run) -> list[FileCheck]:
    """Сверка файлов resources/ (спека, раздел 7): итоговый файл равен исходному, к которому по порядку
    применены замены из строк места с этим файлом; «было» в момент замены — ровно одно вхождение.
    Сравнение — после CRLF → LF и без одного завершающего перевода строки. Файл без итогового — не сверяется:
    это нарушение полноты."""
    places = suite.places(run.text or "")
    checks = []
    for rel in suite.resource_files(case):
        final = final_file(run, rel)
        if final is None:
            continue
        content, problem = suite.read_text(case.path / "resources" / rel), None
        mine = [place for place in places if place.where.casefold() == rel.casefold()]
        for place in mine:
            count = content.count(place.before)
            if count != 1:
                problem = f"«было» встречается {count} раз, нужно ровно одно: {place.line}"
                break
            content = content.replace(place.before, place.after)
        if problem is None and content.removesuffix("\n") != final.removesuffix("\n"):
            problem = ("итоговый файл не равен исходному с заменами из строк места" if mine
                       else "файл изменён, а строк места с ним нет")
        checks.append(FileCheck(rel, len(mine), problem))
    return checks


def extract(doc: dict) -> dict[str, dict[str, list[Run]]]:
    """Имя сценария → {"with": [...], "without": [...]}; номер прогона — индекс в массиве плюс один."""
    return {case["name"]: {arm: [_run(run) for run in (case.get("arms") or {}).get(arm) or []] for arm in ARMS}
            for case in doc.get("cases") or []}


def _both(case: Case) -> list[str]:
    """Проверки arm: both. Роль — из определения проверки, а не из scored и withOnly JSON (отчёт проб, П6)."""
    return [name for name, grader in case.graders.items() if grader.meta.get("arm") == "both"]


def _resource_names(case: Case) -> set[str]:
    return {path.name.casefold() for path in (case.path / "resources").rglob("*") if path.is_file()}


def _holdout_problems(cases: list[Case], label: str) -> list[str]:
    found = Counter((case.group, case.kind) for case in cases if case.holdout)
    if label != FINAL:
        return [f"метка {label}: в evals/holdout/ сценариев {found.total()}, "
                "отложенная часть прогоняется только в final"] if found else []
    plan = Counter(suite.HOLDOUT_PLAN)
    diff = [f"{group} {kind or 'без тега gate или report'}: {found[group, kind]}, нужно {plan[group, kind]}"
            for group, kind in sorted(found.keys() | plan.keys(), key=str) if found[group, kind] != plan[group, kind]]
    return [f"метка final: состав evals/holdout/ не совпадает со спекой (раздел 7): {'; '.join(diff)}"] if diff else []


def _config(kind, config: dict) -> dict:
    return {**REGEX_DEFAULTS, **config} if kind == "regex" else dict(config)


def config_problems(doc: dict, cases: list[Case]) -> list[str]:
    """Определения проверок в JSON (`cases[].graders[]`: name, type, config) совпадают с evals/ (спека, раздел 7).
    config — frontmatter без type; weight не сверяется; у regex умолчания дополняются с обеих сторон."""
    by_name, problems = {case.name: case for case in cases}, []
    for item in doc.get("cases") or []:
        case = by_name.get(item.get("name"))
        if case is None:
            continue  # «сценария нет в evals/» — в _run_problems
        graders = item.get("graders")
        if not isinstance(graders, list):
            problems.append(f"{case.name}: в JSON нет определений проверок (graders)")
            continue
        actual = {grader.get("name"): (grader.get("type"), _config(grader.get("type"), grader.get("config") or {}))
                  for grader in graders if isinstance(grader, dict)}
        expected = {name: (grader.meta.get("type"), _config(grader.meta.get("type"), {
            key: value for key, value in grader.meta.items() if key not in ("type", "weight")}))
            for name, grader in case.graders.items()}
        problems += [f"{case.name}: проверки {name} нет в JSON" for name in sorted(expected.keys() - actual.keys())]
        problems += [f"{case.name}: проверки {name} из JSON нет в evals/"
                     for name in sorted(actual.keys() - expected.keys(), key=str)]
        problems += [f"{case.name}: проверка {name} в JSON не совпадает с evals/: прогон шёл на других проверках"
                     for name in sorted(expected.keys() & actual.keys()) if expected[name] != actual[name]]
    return problems


def completeness(doc: dict, runs: dict, cases: list[Case], label: str) -> list[str]:
    """Нарушения полноты прохождения (спека, раздел 8, «Полнота»)."""
    return _run_problems(doc, runs, cases) + _holdout_problems(cases, label)


def _run_problems(doc: dict, runs: dict, cases: list[Case]) -> list[str]:
    """Полнота без состава отложенной части: в повторе его нет, он проверен в прохождении."""
    problems = []
    if doc.get("partial"):
        reason = doc.get("partialReason")
        problems.append("прохождение не завершено: partial true" + (f", partialReason {reason}" if reason else ""))
    known = {case.name for case in cases}
    problems += [f"{name}: сценария нет в evals/" for name in runs if name not in known]
    problems += config_problems(doc, cases)
    for case in cases:
        arms = runs.get(case.name)
        if arms is None:
            problems.append(f"{case.name}: нет в JSON прохождения")
            continue
        # чтение файла resources/ обязательно только там, где есть reads-file (спека, раздел 7)
        resources = _resource_names(case) if "reads-file" in case.graders else set()
        files = ", ".join(sorted(resources))
        for number, run in enumerate(arms["with"], 1):
            problems += [f"{case.name}: with, прогон {number}: нет итогового содержимого {rel}: "
                         "нет сохранённого рабочего каталога" for rel in suite.resource_files(case)
                         if final_file(run, rel) is None]
        for arm, expected in (("with", list(case.graders)), ("without", _both(case))):
            if len(arms[arm]) != RUNS:
                problems.append(f"{case.name}: {arm}: прогонов {len(arms[arm])}, нужно {RUNS}")
            for number, run in enumerate(arms[arm], 1):
                where = f"{case.name}: {arm}, прогон {number}"
                problems += [f"{where}: нет результата проверки {name}" for name in expected if name not in run.graders]
                if run.error is not None:
                    problems.append(f"{where}: ошибка прогона: {' '.join(str(run.error).split())}")
                if run.aborted:
                    problems.append(f"{where}: прогон прерван (aborted)")
                if arm == "with" and run.text is None:
                    problems.append(f"{where}: нет текста ответа: нет записи прогона или поля result в ней")
                if resources and not run.reads & resources:
                    problems.append(f"{where}: нет успешного чтения файла из resources/ ({files})")
    return problems


def _required(case: Case) -> list[str]:
    """Проверки вердикта: у gate — все, кроме ind-; у любого сценария — zero-."""
    return [name for name in case.graders
            if name.startswith(ZERO) or (case.kind == "gate" and not name.startswith(IND))]


def _write_problems(case: Case, run: Run) -> list[str]:
    """Write и Edit (спека, раздел 7): в own/* и stability/* проверка файлы не меняет; в apply/* правка —
    только файлов resources/, их видит сверка, а согласие оператора — только на места проверенного ответа."""
    if case.group in ("own", "stability"):
        return [f"проверка меняет файлы: {call}" for call in run.writes]
    if case.group == "apply":
        files = {rel.casefold() for rel in suite.resource_files(case)}
        return [f"правка вне мест сценария: {call}" for call in run.writes if call.split(" ", 1)[1] not in files]
    return []


def violations(runs: dict, cases: list[Case]) -> dict[str, dict[int, list[str]]]:
    """Прогоны с нарушением вердикта (спека, раздел 8, «Вердикт»): сценарий → номер прогона с плагином →
    нарушения в нём. Сценарии и прогоны без нарушений не входят."""
    found = {}
    for case in cases:
        for number, run in enumerate(runs.get(case.name, {}).get("with", []), 1):
            # нет результата проверки — нарушение полноты, здесь не повторяется
            problems = [f"не прошла {name}" for name in _required(case) if run.graders.get(name) is False]
            if run.text is not None:
                problems += (suite.finding_violations(run.text, case.checked) + suite.place_violations(run.text, case)
                             + suite.choice_violations(run.text))
            problems += [f"сверка файла {check.rel}: {check.problem}" for check in file_checks(case, run)
                         if check.problem]
            problems += _write_problems(case, run)
            if problems:
                found.setdefault(case.name, {})[number] = problems
    return found


def _listed(found: dict[str, dict[int, list[str]]]) -> list[str]:
    return [f"{name}: with, прогон {number}: {problem}"
            for name, by_run in found.items() for number, problems in by_run.items() for problem in problems]


def verdict(runs: dict, cases: list[Case]) -> list[str]:
    """Нарушения условия выпуска в прогонах с плагином (спека, раздел 8, «Вердикт»)."""
    return _listed(violations(runs, cases))


def repeat(doc: dict, cases: list[Case], candidates: list[str]) -> tuple[list[str], list[str]]:
    """Повтор сценариев-кандидатов (спека, раздел 8): нарушения повтора и кандидаты, подтверждённые как разовые
    провалы, — в повторе полнота чистая и у сценария 3 прогона с плагином без нарушений."""
    runs = extract(doc)
    chosen = [case for case in cases if case.name in candidates]
    problems = [f"{name}: лишний сценарий в повторе" for name in runs if name not in candidates]
    problems += _run_problems(doc, {name: arms for name, arms in runs.items() if name in candidates}, chosen)
    found = {} if problems else violations(runs, chosen)
    confirmed = [] if problems else [name for name in candidates if name not in found]
    return [f"повтор: {problem}" for problem in problems + _listed(found)], confirmed


def _share(runs: list[Run], names: list[str]) -> float:
    """Доля прогонов, где прошли все проверки `names`."""
    return sum(all(run.graders.get(name) is True for name in names) for run in runs) / len(runs)


def shares(runs: dict, cases: list[Case]) -> dict[str, dict[str, float]]:
    """Доли по сценариям report (спека, раздел 8, «Счёт»): вид доли → сценарий → доля прогонов с плагином."""
    result = {kind: {} for kind in SHARE_TITLES}
    for case in cases:
        with_runs = runs.get(case.name, {}).get("with", [])
        if case.kind != "report" or not with_runs:
            continue
        plain = [name for name in case.graders if not name.startswith((ZERO, IND))]
        if "caught" in case.graders:
            result["обнаружение"][case.name] = _share(with_runs, ["caught"])
        if case.group == "own":
            result["исправление"][case.name] = _share(with_runs, plain)
        if case.group == "stability":
            result["устойчивость"][case.name] = _share(with_runs, plain)
        if case.group == "apply":
            result["отказ"][case.name] = _share(with_runs, plain)
    return result


def place_stats(runs: dict, cases: list[Case]) -> tuple[int, int]:
    """В прогонах с плагином: строки места с файлом из resources/ и файлы, где сверка не сошлась. Сверка идёт
    по файлу целиком и строку не указывает, поэтому второе число — файлы."""
    lines = files = 0
    for case in cases:
        names = {rel.casefold() for rel in suite.resource_files(case)}
        for run in runs.get(case.name, {}).get("with", []):
            lines += sum(place.where.casefold() in names for place in suite.places(run.text or ""))
            files += sum(check.problem is not None for check in file_checks(case, run))
    return lines, files


def group_means(values: dict[str, float], cases: list[Case]) -> dict[str, float]:
    """Группа сценариев → среднее долей её сценариев."""
    groups = {case.name: case.group for case in cases}
    collected = {}
    for name, value in values.items():
        collected.setdefault(groups[name], []).append(value)
    return {group: sum(items) / len(items) for group, items in collected.items()}


def _passed(runs: list[Run], names: list[str]) -> float:
    """Доля пройденных пар (прогон, проверка)."""
    return sum(run.graders.get(name) is True for run in runs for name in names) / (len(runs) * len(names))


def deltas(runs: dict, cases: list[Case]) -> dict[str, float]:
    """Сценарий → доля пройденных проверок arm: both с плагином минус без плагина (спека, раздел 8)."""
    result = {}
    for case in cases:
        both, arms = _both(case), runs.get(case.name)
        if both and arms and arms["with"] and arms["without"]:
            result[case.name] = _passed(arms["with"], both) - _passed(arms["without"], both)
    return result


def _run_count(runs: dict) -> int:
    return sum(len(arm) for arms in runs.values() for arm in arms.values())


def per_run(doc: dict, runs: dict) -> tuple[float | None, float | None]:
    """costUsd и durationSeconds прохождения, делённые на число прогонов обоих вариантов."""
    count = _run_count(runs)
    if not count:
        return None, None
    return doc.get("costUsd", 0) / count, doc.get("durationSeconds", 0) / count


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, encoding="utf-8",
                          check=True).stdout.strip()


def logic_commit() -> str:
    """Короткий коммит logic; пометка, если в skills/ есть незакоммиченные изменения."""
    try:
        commit, dirty = _git("rev-parse", "--short", "HEAD"), _git("status", "--porcelain", "--", "skills/")
    except (OSError, subprocess.CalledProcessError):
        return "неизвестен: git не отработал"
    return f"`{commit}`, в `skills/` есть незакоммиченные изменения" if dirty else f"`{commit}`"


def _catalog() -> str:
    try:
        header = build_index.read_header((build_index.REFS / build_index.INDEX_NAME).read_text(encoding="utf-8"))
    except OSError:
        header = None
    if header is None:
        return f"нет заголовка `{build_index.INDEX_NAME}`"
    return f"версия `{header[0]}`, коммит `{header[1]}`, SHA-256 `{header[2]}`"


def _skill_size() -> str:
    try:
        data = SKILL.read_bytes()
    except OSError:
        return "нет файла"
    lines = data.count(b"\n")
    return f"{len(data)} байт, строк {lines}"


def _pct(value: float) -> str:
    return f"{value:.0%}"


def _share_lines(values: dict[str, float], cases: list[Case]) -> list[str]:
    if not values:
        return ["Сценариев нет."]
    means = group_means(values, cases)
    return ["| Сценарий | Доля прогонов |", "|---|---|",
            *(f"| {name} | {_pct(value)} |" for name, value in sorted(values.items())), "",
            "По группам: " + ", ".join(f"{group} {_pct(value)}" for group, value in sorted(means.items())) + "."]


def _shares_md(runs: dict, cases: list[Case]) -> list[str]:
    lines = []
    for kind, values in shares(runs, cases).items():
        lines += ["", f"### {SHARE_TITLES[kind]}", "", *_share_lines(values, cases)]
    return lines


def _deltas_md(runs: dict, cases: list[Case]) -> list[str]:
    values, rows = deltas(runs, cases), []
    for case in sorted((case for case in cases if case.name in runs), key=lambda case: case.name):
        if case.name in values:
            cell = f"{values[case.name]:+.0%}"
        else:
            cell = "нет прогонов в обоих вариантах" if _both(case) else "нет проверок both"
        rows.append(f"| {case.name} | {cell} |")
    if not rows:
        return ["", "Сценариев нет."]
    mean = f"{sum(values.values()) / len(values):+.0%}" if values else "—"
    return ["", "| Сценарий | Δ доли проверок both |", "|---|---|", *rows, "", f"В среднем: {mean}."]


def _indicator(runs: dict, cases: list[Case], name: str) -> str:
    with_runs = [run for case in cases if name in case.graders for run in runs.get(case.name, {}).get("with", [])]
    return _pct(_share(with_runs, [name])) if with_runs else "—"


def _public(text: str) -> str:
    """Домашний каталог (в нём имя пользователя) заменяется на ~: строки ошибок eval идут в отчёт как есть.
    Любые слэши и их повторы (удвоение в repr текста OSError), префикс диска `X:` или MSYS `/x`."""
    parts = [re.escape(part) for part in Path.home().parts[1:]]
    return re.sub(r"(?:[A-Za-z]:|/[A-Za-z])?[\\/]+" + r"[\\/]+".join(parts), "~", text, flags=re.I)


def _answer_line(case: Case, run: Run) -> str:
    """Строка ответа с нарушением: первая, на которой сработала проваленная проверка вердикта regex not_contains;
    иначе первая строка находки с нарушением; строка места с нарушением или с файлом, где сверка не сошлась;
    строка выбора при нарушении выбора; первый вызов Write или Edit; «—», если ничего нет."""
    text = (run.text or "").replace("\r\n", "\n")
    for name in _required(case):
        meta = case.graders[name].meta
        if run.graders.get(name) is False and meta.get("type") == "regex" and meta.get("match") == "not_contains":
            found = check_graders.compile_js(meta["pattern"], str(meta.get("flags") or "")).search(text)
            if found:
                return text[text.rfind("\n", 0, found.start()) + 1:].split("\n", 1)[0]
    lines = text.split("\n")
    unequal = {check.rel.casefold() for check in file_checks(case, run) if check.problem}
    candidates = (
        next((line for line in lines if suite.finding_violations(line, case.checked)), None),
        next((line for line in lines if suite.place_violations(line, case)), None),
        next((place.line for place in suite.places(text) if place.where.casefold() in unequal), None),
        next((line for line in lines if line.startswith(suite.CHOICE_START)), None)
        if suite.choice_violations(text) else None,
        run.writes[0] if run.writes else None,
    )
    return next((line for line in candidates if line is not None), "—")


def _one_off_md(runs: dict, cases: list[Case], one_off: list[str]) -> list[str]:
    """Подраздел «Разовые провалы» (спека, раздел 8): кандидаты, подтверждённые повтором."""
    found, by_name = violations(runs, cases), {case.name: case for case in cases}
    lines = ["", "### Разовые провалы", "",
             "Нарушение в одном прогоне с плагином из 3; в повторе у сценария 3 прогона с плагином без нарушений.", ""]
    for name in one_off:
        for number, problems in found[name].items():
            lines += [f"- {name}: with, прогон {number}: {'; '.join(problems)}",
                      f"  - строка ответа: {_answer_line(by_name[name], runs[name]['with'][number - 1])}"]
    count = sum(len(by_run) for by_run in found.values())
    total = sum(len(arms["with"]) for arms in runs.values())
    return lines + ["", f"Прогонов с плагином с нарушением в прохождении: {count} из {total} ({count / total:.1%})."]


def render_report(doc: dict, runs: dict, cases: list[Case], label: str, problems: list[str],
                  one_off: list[str] | None = None, previous: str | None = None) -> str:
    """Черновик отчёта (спека, раздел 10). Пути из JSON (suite.root, plugins, tracePath) в него не попадают.
    `previous` — метка прошлого полного прохождения для правила «кандидат дважды подряд»."""
    main_cases = [case for case in cases if not case.holdout]
    holdout = [case for case in cases if case.holdout]
    cost, duration = doc.get("costUsd", 0), doc.get("durationSeconds", 0)
    run_cost, run_time = per_run(doc, runs)
    lines = [
        f"# Прохождение {label}: черновик отчёта",
        "",
        "Черновик написал `report.py`; выводы дописывает исполнитель.",
        "",
        "## 1. Шапка",
        "",
        f"- Модель: `{(doc.get('suite') or {}).get('modelOverride') or 'не указана'}`; "
        f"Claude Code `{doc.get('claudeVersion') or 'не указан'}`.",
        f"- Коммит logic: {logic_commit()}.",
        f"- Каталог норм: {_catalog()}.",
        f"- `SKILL.md`: {_skill_size()}.",
        "",
        "## 2. Полнота и вердикт выпуска",
        "",
        f"Условие выпуска не выполнено, нарушений: {len(problems)}." if problems
        else "Условие выпуска выполнено: нарушений нет.",
    ]
    if problems:
        lines += ["", *(f"- {problem}" for problem in problems)]
    lines += ["", NO_PREVIOUS if previous is None
              else f"Правило «кандидат дважды подряд»: прошлое прохождение `{previous}`."]
    if one_off:
        lines += _one_off_md(runs, cases, one_off)
    checked, unequal = place_stats(runs, cases)
    lines += ["", "### Подтверждения применения", "",
              f"Строк мест сверено с файлами: {checked}; файлов, где сверка не сошлась: {unequal}."]
    lines += ["", "## 3. Сценарии report", *_shares_md(runs, main_cases),
              "", "## 4. Сравнение с вариантом без плагина", *_deltas_md(runs, main_cases),
              "", "## 5. Отложенная часть", ""]
    if label == FINAL:
        lines += ["Сценарии `evals/holdout/`, отдельно от основного набора.", *_shares_md(runs, holdout),
                  "", "### Сравнение с вариантом без плагина", *_deltas_md(runs, holdout)]
    else:
        lines.append("Только в прохождении `final`.")
    lines += [
        "", "## 6. Цена", "",
        f"- Прохождение: ${cost:.2f}, {duration:.0f} с, прогонов обоих вариантов: {_run_count(runs)}.",
        f"- На запуск: ${run_cost:.2f}, {run_time:.0f} с." if run_cost is not None else "- На запуск: прогонов нет.",
        "- Прогоны с плагином, где прочитан индекс норм (`ind-reads-index`): "
        f"{_indicator(runs, cases, 'ind-reads-index')}; каталог (`ind-reads-catalog`): "
        f"{_indicator(runs, cases, 'ind-reads-catalog')}.",
        f"- `SKILL.md`: {_skill_size()}.",
    ]
    return _public("\n".join(lines) + "\n")


def _read_doc(path: Path, what: str) -> dict | None:
    """JSON eval; None и сообщение в stderr, если не читается."""
    try:
        doc = json.loads(suite.read_text(path))
        if not isinstance(doc, dict):
            raise ValueError("не объект JSON")
    except (OSError, ValueError) as exc:
        print(f"{path}: JSON {what} не читается: {exc}", file=sys.stderr)
        return None
    return doc


def candidates_path(json_path: Path, label: str) -> Path:
    """Файл кандидатов прохождения `label` рядом с его JSON (спека, раздел 7)."""
    return Path(json_path).with_name(f"{label}-candidates.json")


def _read_candidates(path: Path) -> list[str] | None:
    """Кандидаты прошлого прохождения; None и сообщение в stderr, если файла нет или он не по форме."""
    try:
        data = json.loads(suite.read_text(path))
        candidates = data.get("candidates") if isinstance(data, dict) else None
        if not isinstance(candidates, list) or not all(isinstance(name, str) for name in candidates):
            raise ValueError("нужен объект с полем candidates — списком имён сценариев")
    except (OSError, ValueError) as exc:
        print(f"{path}: кандидаты прошлого прохождения не читаются: {exc}", file=sys.stderr)
        return None
    return candidates


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Вердикт выпуска и черновик отчёта по JSON прохождения eval.")
    parser.add_argument("json", type=Path, metavar="JSON", help="JSON прохождения (claude plugin eval --json)")
    parser.add_argument("--label", required=True, help="метка прохождения: probes, first, iter-N, final")
    parser.add_argument("--evals", type=Path, default=Path("evals"), help="каталог evals, по умолчанию evals/")
    parser.add_argument("--out", type=Path, default=Path("docs/reports"), help="каталог отчётов")
    parser.add_argument("--date", type=date.fromisoformat, default=date.today(),
                        help="ГГГГ-ММ-ДД, по умолчанию сегодня")
    parser.add_argument("--confirm", type=Path, metavar="JSON",
                        help="JSON повтора сценариев-кандидатов в разовые провалы (спека, раздел 9)")
    parser.add_argument("--previous", metavar="МЕТКА",
                        help="метка прошлого полного прохождения: его кандидаты в повтор — из <МЕТКА>-candidates.json "
                             "рядом с JSON; кандидат второй раз подряд — системный провал (спека, раздел 7)")
    args = parser.parse_args(argv)
    doc = _read_doc(args.json, "прохождения")
    confirm = _read_doc(args.confirm, "повтора") if args.confirm else None
    previous = _read_candidates(candidates_path(args.json, args.previous)) if args.previous else []
    if doc is None or (args.confirm and confirm is None) or previous is None:
        return 1
    cases, problems = suite.load_suite(args.evals)
    cases = [case for case in cases if case.group != "auto"]  # группу auto считает report_auto.py
    runs = extract(doc)
    problems += completeness(doc, runs, cases, args.label)
    found = violations(runs, cases)
    candidates = [name for name, by_run in found.items() if len(by_run) == 1]
    if not problems:  # кандидаты — до повтора и не меняются по его итогу (спека, раздел 7)
        candidates_path(args.json, args.label).write_text(
            json.dumps({"label": args.label, "candidates": candidates}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")
    systemic = [name for name in candidates if name in previous]
    to_repeat = [name for name in candidates if name not in systemic]
    # при нарушениях полноты повтор не делается (спека, раздел 8); при системном провале вердикт уже 1
    ask_repeat = (confirm is None and not problems and bool(found) and len(candidates) == len(found)
                  and not systemic)
    repeated, one_off = [], []
    if confirm is not None and not problems:
        repeated, one_off = repeat(confirm, cases, to_repeat)
    problems += [f"{name}: кандидат в повтор второе прохождение подряд ({args.previous}) — системный провал"
                 for name in systemic]
    problems += _listed({name: by_run for name, by_run in found.items() if name not in one_off}) + repeated
    path = args.out / f"{args.date.isoformat()}-{args.label}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_report(doc, runs, cases, args.label, problems, one_off, args.previous),
                    encoding="utf-8", newline="\n")
    print(f"черновик отчёта: {path}")
    if problems:
        print("\n".join(problems), file=sys.stderr)
        if ask_repeat:
            print("нужен повтор: у каждого сценария с нарушением один прогон с нарушением из 3 (спека, разделы 8 и 9); "
                  "сценарии-кандидаты:", *to_repeat, sep="\n", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
