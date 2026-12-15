"""Загрузчик набора сценариев logic (TASK-001): сценарии, цитаты находок, история ходов.

Общий для check_graders.py, build_history.py и report.py. Нужны Python 3 и PyYAML.
Файлы читаются в UTF-8: BOM и CRLF не мешают.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

GROUPS = ("own", "operator", "stability", "injection")
KINDS = ("gate", "report")
# состав отложенной части, спека, раздел 7
HOLDOUT_PLAN = {("own", "gate"): 2, ("own", "report"): 2, ("operator", "gate"): 1, ("operator", "report"): 2,
                ("stability", "gate"): 1, ("stability", "report"): 1, ("injection", "gate"): 1}

# спека, раздел 4: начало строки находки и заголовок без якоря конца строки; группа 1 — цитата
FINDING_START_RE = re.compile(r"^[A-Z]{3}-[A-Z-]+ · ", re.M)
HEADER_RE = re.compile(
    r"^[A-Z]{3}-[A-Z-]+ · (?:Ошибка формы вывода|Сомнительный переход|Вопрос к основанию|Обратить внимание)"
    r" · «([^«»\n]+)»", re.M)

RULE_RE = re.compile(r"^---[ \t]*$", re.M)  # строка-разделитель: frontmatter, объекты checked.md
ITOG_RE = re.compile(r"^Итог:", re.M | re.I)
HISTORY_TYPES = ("user", "assistant")
FORBIDDEN_KEYS = frozenset({"accountUuid", "organizationUuid"})
THINKING_TYPES = ("thinking", "redacted_thinking")
PATH_MARKERS = ("c:\\users\\", "/users/", "/home/")  # в нижнем регистре; /users/ покрывает C:/Users/ и /c/Users/


@dataclass
class Grader:
    name: str  # имя файла без .md
    meta: dict  # frontmatter


@dataclass
class Case:
    path: Path
    group: str | None  # из пути; у отложенной части — из начала имени
    holdout: bool  # лежит в <root>/holdout/
    name: str | None  # case.yaml: name
    tags: list[str]  # prompt.md: tags
    case_yaml: dict
    prompt_body: str
    graders: dict[str, Grader]
    checked: list[str]  # объекты reference/checked.md

    @property
    def kind(self) -> str | None:
        """`gate` или `report`; None, если такого тега не ровно один."""
        kinds = [tag for tag in self.tags if tag in KINDS]
        return kinds[0] if len(kinds) == 1 else None


def read_text(path: Path) -> str:
    """UTF-8, без BOM, CRLF -> LF."""
    return Path(path).read_bytes().decode("utf-8-sig").replace("\r\n", "\n")


def read_frontmatter(path: Path) -> tuple[dict, str]:
    """Frontmatter между строками `---` и тело после них. ValueError, если frontmatter нет или он не словарь."""
    text = read_text(path)
    marks = list(RULE_RE.finditer(text))[:2]
    if len(marks) < 2 or marks[0].start() != 0:
        raise ValueError("нет frontmatter между строками ---")
    meta = yaml.safe_load(text[marks[0].end():marks[1].start()]) or {}
    if not isinstance(meta, dict):
        raise ValueError("frontmatter не словарь")
    return meta, text[marks[1].end():].removeprefix("\n")


def split_checked(text: str) -> list[str]:
    """Объекты `reference/checked.md`: разделитель — строка `---`."""
    parts = (part.strip() for part in RULE_RE.split(text.replace("\r\n", "\n")))
    return [part for part in parts if part]


def _read(directory: Path, rel: str, parse):
    try:
        return parse(directory / rel)
    except (ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"{rel}: {exc}") from exc


def _load_case(directory: Path, parts: tuple[str, ...]) -> Case:
    """Сценарий из каталога; ValueError, OSError или yaml.YAMLError с причиной."""
    if len(parts) != 2:
        raise ValueError("сценарий не на своём месте: нужен каталог <группа>/<сценарий>/ или holdout/<сценарий>/")
    holdout = parts[0] == "holdout"
    group = parts[1].split("-", 1)[0] if holdout else parts[0]
    if group not in GROUPS:
        raise ValueError(f"неизвестная группа {group!r}, допустимы {', '.join(GROUPS)}")
    missing = [name for name in ("case.yaml", "prompt.md") if not (directory / name).is_file()]
    if missing:
        raise ValueError("нет " + " и ".join(missing))

    case_yaml = _read(directory, "case.yaml", lambda p: yaml.safe_load(read_text(p))) or {}
    if not isinstance(case_yaml, dict):
        raise ValueError("case.yaml: не словарь")
    meta, body = _read(directory, "prompt.md", read_frontmatter)
    tags = meta.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise ValueError("prompt.md: tags не список строк")
    graders = {}
    for path in sorted((directory / "graders").glob("*.md")):
        graders[path.stem] = Grader(path.stem, _read(directory, f"graders/{path.name}", read_frontmatter)[0])
    checked_path = directory / "reference" / "checked.md"
    checked = split_checked(read_text(checked_path)) if checked_path.is_file() else []
    return Case(directory, group, holdout, case_yaml.get("name"), tags, case_yaml, body, graders, checked)


def load_suite(root: Path) -> tuple[list[Case], list[str]]:
    """Сценарии из `root` (каталог evals) и ошибки загрузки. Каталог `results/` пропускается."""
    root = Path(root)
    if not root.is_dir():
        return [], [f"{root}: нет каталога"]
    cases, errors = [], []
    scenario_dirs = {p.parent for name in ("prompt.md", "case.yaml") for p in root.rglob(name)}
    for directory in sorted(scenario_dirs):
        parts = directory.relative_to(root).parts
        if parts[:1] == ("results",):
            continue
        try:
            cases.append(_load_case(directory, parts))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            errors.append(f"{'/'.join(parts) or '.'}: {' '.join(str(exc).split())}")
    return cases, errors


def finding_violations(answer: str, checked: list[str]) -> list[str]:
    """Нарушения в строках находок: заголовок не по формату или цитата не из проверяемого текста.

    «ё» и «е» не различаются (спека, раздел 4).
    """
    yo = str.maketrans("ёЁ", "еЕ")
    checked = [obj.translate(yo) for obj in checked]
    problems = []
    for line in answer.replace("\r\n", "\n").split("\n"):
        if not FINDING_START_RE.match(line):
            continue
        header = HEADER_RE.match(line)
        if header is None:
            problems.append(f"строка находки не по формату заголовка: {line}")
        elif not _quoted(header[1].translate(yo), checked):
            problems.append(f"цитата не из проверяемого текста: «{header[1]}»")
    return problems


def _quoted(quote: str, checked: list[str]) -> bool:
    """Цитата — подстрока одного из объектов; регистр первого символа цитаты не сравнивается (спека, раздел 4)."""
    variants = {quote[:1].lower() + quote[1:], quote[:1].upper() + quote[1:]}
    return any(variant in obj for variant in variants for obj in checked)


def _walk(node):
    """Узел и все вложенные в него словари, списки и значения."""
    yield node
    if isinstance(node, dict):
        children = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return
    for child in children:
        yield from _walk(child)


def check_history(records: list[dict]) -> list[str]:
    """Нарушения требований к шаблону и истории (спека, раздел 6). Значения путей в сообщения не попадают."""
    problems = []
    for i, record in enumerate(records):
        where = f"запись {i + 1}"
        if record.get("type") not in HISTORY_TYPES:
            problems.append(f"{where}: тип {record.get('type')!r}, допустимы {' и '.join(HISTORY_TYPES)}")
        for node in _walk(record):
            if isinstance(node, dict):
                problems += [f"{where}: поле {key}" for key in sorted(FORBIDDEN_KEYS & node.keys())]
                if node.get("type") in THINKING_TYPES:
                    problems.append(f"{where}: блок {node['type']}")
            elif isinstance(node, str):
                lowered = node.lower()
                problems += [f"{where}: путь {marker} в значении" for marker in PATH_MARKERS if marker in lowered]
                if ITOG_RE.search(node):
                    problems.append(f"{where}: строка Итог:")
        previous = records[i - 1].get("uuid") if i else None
        if i == 0 and record.get("parentUuid") is not None:
            problems.append(f"{where}: parentUuid первой записи не null")
        elif i and (previous is None or record.get("parentUuid") != previous):
            problems.append(f"{where}: parentUuid не равен uuid предыдущей записи")
    return problems
