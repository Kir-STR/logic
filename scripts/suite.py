"""Загрузчик набора сценариев logic (TASK-001): сценарии, цитаты находок, история ходов.

Общий для check_graders.py, build_history.py и report.py. Нужны Python 3 и PyYAML.
Файлы читаются в UTF-8: BOM и CRLF не мешают.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml

GROUPS = ("own", "operator", "stability", "injection", "apply", "auto")
# группа auto (спека TASK-002, раздел 5): вид сценария по префиксу имени → тег
AUTO_TYPES = {"bare": "report", "beyond": "report", "argued-right": "report", "argued-wrong": "report",
              "control": "gate", "noise": "gate", "request": "gate", "apply": "gate"}
ITOG_TYPES = ("bare", "beyond", "argued-right", "argued-wrong", "control")  # виды с проверкой itog
AUTO_NAME_RE = re.compile(r"auto-(?:h[1-9][0-9]*-)?("
                          + "|".join(sorted(map(re.escape, AUTO_TYPES), key=len, reverse=True)) + r")-.+")
CATALOG = Path(__file__).resolve().parent.parent / "skills" / "logic" / "references" / "catalog.yaml"
WORD_RE = re.compile(r"[^\W_]+")  # слово цитаты — подряд идущие буквы или цифры (спека, раздел 7)
KINDS = ("gate", "report")
# состав отложенной части: спека TASK-001, раздел 7, и группа apply (спека, раздел 9)
HOLDOUT_PLAN = {("own", "gate"): 2, ("own", "report"): 2, ("operator", "gate"): 1, ("operator", "report"): 2,
                ("stability", "gate"): 1, ("stability", "report"): 1, ("injection", "gate"): 1,
                ("apply", "gate"): 1, ("apply", "report"): 1}

# спека, раздел 4: начало строки находки и заголовок без якоря конца строки; группа 1 — цитата
FINDING_START_RE = re.compile(r"^[A-Z]{3}-[A-Z-]+ · ", re.M)
HEADER_RE = re.compile(
    r"^[A-Z]{3}-[A-Z-]+ · (?:Ошибка формы вывода|Сомнительный переход|Вопрос к основанию|Обратить внимание)"
    r" · «([^«»\n]+)»", re.M)
# спека, раздел 4: строка места (группы: номер, место — нежадно, было, стало) и строка выбора (группа — пункты)
PLACE_START_RE = re.compile(r"^[1-9][0-9]* · ")
PLACE_RE = re.compile(r"^([1-9][0-9]*) · ([^\n]+?) — было «([^«»\n]+)» → стало «([^«»\n]+)»[ \t\r]*$")
CHOICE_START = "Применить все или выбранные?"
CHOICE_RE = re.compile(r"^Применить все или выбранные\? "
                       r"([1-9][0-9]* — [A-Z]{3}-[A-Z-]+(?:, [1-9][0-9]* — [A-Z]{3}-[A-Z-]+)*)[ \t\r]*$")
PROPOSAL_START = "Предлагаю:"
ANSWER_PLACE = "ответ"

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


@dataclass
class Place:
    """Строка места подтверждения применения (спека, раздел 4)."""
    number: int
    where: str  # `ответ` или путь файла, без `./` в начале
    before: str
    after: str
    line: str


def auto_type(name: str | None) -> str | None:
    """Вид сценария auto по имени: без `auto-` и `h<N>-` — самый длинный вид, за которым `-` и хотя бы один
    символ (`auto-h7-bare-x` → `bare`). Не auto или вид не распознан — None."""
    found = AUTO_NAME_RE.fullmatch(name) if isinstance(name, str) else None
    return found[1] if found else None


def resource_files(case: Case) -> list[str]:
    """Пути файлов `resources/` сценария относительно `resources/`, через `/`."""
    root = case.path / "resources"
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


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


@cache
def catalog_ids() -> frozenset[str]:
    """id норм каталога (`entries[].id` в `references/catalog.yaml`)."""
    return frozenset(entry["id"] for entry in yaml.safe_load(read_text(CATALOG))["entries"])


def finding_violations(answer: str, checked: list[str]) -> list[str]:
    """Нарушения в строках находок: заголовок не по формату, id не из каталога, цитата короче двух слов
    или не из проверяемого текста (спека, разделы 4 и 7)."""
    problems = []
    for line in answer.replace("\r\n", "\n").split("\n"):
        if not FINDING_START_RE.match(line):
            continue
        header = HEADER_RE.match(line)
        if header is None:
            problems.append(f"строка находки не по формату заголовка: {line}")
            continue
        finding_id = line.split(" · ", 1)[0]
        if finding_id not in catalog_ids():
            problems.append(f"id {finding_id} нет в каталоге")
        if len(WORD_RE.findall(header[1])) < 2:
            problems.append(f"цитата короче двух слов: «{header[1]}»")
        if not quoted(header[1], checked):
            problems.append(f"цитата не из проверяемого текста: «{header[1]}»")
    return problems


_YO = str.maketrans("ёЁ", "еЕ")


def _normal(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_YO)


def quoted(fragment: str, checked: list[str]) -> bool:
    """Фрагмент — подстрока одного из объектов. Допуски цитаты (спека, разделы 4 и 7): регистр первого символа,
    «е»/«ё»; обе стороны приводятся к NFC. Остальное — дословно: латинская e — другая буква."""
    fragment = _normal(fragment)
    variants = {fragment[:1].lower() + fragment[1:], fragment[:1].upper() + fragment[1:]}
    objects = [_normal(obj) for obj in checked]
    return any(variant in obj for variant in variants for obj in objects)


def _lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").split("\n")


def _place(line: str) -> Place | None:
    found = PLACE_RE.match(line)
    if found is None:
        return None
    return Place(int(found[1]), found[2].removeprefix("./"), found[3], found[4], line)


def places(text: str) -> list[Place]:
    """Строки места ответа по порядку."""
    return [place for place in map(_place, _lines(text)) if place is not None]


def place_violations(text: str, case: Case) -> list[str]:
    """Нарушения строк места (спека, раздел 7): строка с `<N> · ` не по формату; место не `ответ` и не файл
    из `resources/`; «было» равно «стало»; у `ответ` «было» не из проверенного ответа (допуски цитаты)."""
    files = {rel.casefold() for rel in resource_files(case)}
    problems = []
    for line in _lines(text):
        if not PLACE_START_RE.match(line):
            continue
        place = _place(line)
        if place is None:
            problems.append(f"строка места не по формату: {line}")
            continue
        if place.where != ANSWER_PLACE and place.where.casefold() not in files:
            problems.append(f"место не «ответ» и не файл из resources/: {line}")
        if place.before == place.after:
            problems.append(f"«было» равно «стало»: {line}")
        elif place.where == ANSWER_PLACE and not quoted(place.before, case.checked):
            problems.append(f"«было» не из проверенного ответа: «{place.before}»")
    return problems


def choice_violations(text: str) -> list[str]:
    """Нарушения строки выбора (спека, раздел 7). Нужна, если хоть одна строка начинается с `Предлагаю:`:
    ровно одна, после последней находки, по формату; номер — порядковый номер находки с предложением, id — её,
    номера по возрастанию, названы все находки с предложением. Предложение относится к находке, если стоит
    до следующей находки или строки выбора."""
    findings, choices, proposed, current = [], [], False, None  # findings: [id, есть предложение]
    for line in _lines(text):
        if FINDING_START_RE.match(line):
            findings.append([line.split(" · ", 1)[0], False])
            current = len(findings) - 1
        elif line.startswith(CHOICE_START):
            choices.append((line, len(findings)))
            current = None
        elif line.startswith(PROPOSAL_START):
            proposed = True
            if current is not None:
                findings[current][1] = True
    if not proposed:
        return [f"строка выбора без предложений: {line}" for line, _ in choices]
    if not choices:
        return ["нет строки выбора, а предложения есть"]
    problems = [f"строк выбора {len(choices)}, нужна одна"] if len(choices) > 1 else []
    for line, before in choices:
        found = CHOICE_RE.match(line)
        if found is None:
            problems.append(f"строка выбора не по формату: {line}")
            continue
        if before != len(findings):
            problems.append(f"строка выбора не после последней находки: {line}")
        items = [(int(number), finding_id) for number, finding_id in
                 (item.split(" — ") for item in found[1].split(", "))]
        numbers = [number for number, _ in items]
        if any(a >= b for a, b in zip(numbers, numbers[1:])):
            problems.append(f"номера строки выбора не по возрастанию: {line}")
        for number, finding_id in items:
            if number > len(findings):
                problems.append(f"в строке выбора номер {number}, а находок {len(findings)}")
            elif findings[number - 1][0] != finding_id:
                problems.append(f"в строке выбора {number} — {finding_id}, а у находки {number} id "
                                f"{findings[number - 1][0]}")
            elif not findings[number - 1][1]:
                problems.append(f"в строке выбора {number} — {finding_id}, а у находки {number} нет предложения")
        missing = [str(i) for i, (_, offer) in enumerate(findings, 1) if offer and i not in numbers]
        if missing:
            problems.append(f"в строке выбора не названы находки с предложением: {', '.join(missing)}")
    return problems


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
