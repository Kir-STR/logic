#!/usr/bin/env python3
"""Копия каталога норм Logic Checker и индекс норм (TASK-001).

    python build_index.py                         пересобрать индекс из копии
    python build_index.py --update ПУТЬ [--commit SHA]
                                                  обновить копию из Logic Checker (по умолчанию HEAD)
    python build_index.py --check                 код 1, если копия или индекс разошлись с заголовком

Нужен Python 3, PyYAML и git. Файлы читаются и пишутся в UTF-8 с LF.
"""

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

import yaml

REFS = Path(__file__).resolve().parent.parent / "skills" / "logic" / "references"
CATALOG_NAME = "catalog.yaml"
INDEX_NAME = "norms-index.md"
SOURCE = f"spec/{CATALOG_NAME}"
HEADER = re.compile(
    r"Сгенерирован `build_index\.py` из `catalog\.yaml` версии `([^`]+)`, "
    r"коммит `([0-9a-f]{40})`, SHA-256 `([0-9a-f]{64})`\. Не редактировать\."
)


def load(text):
    """Данные каталога и узлы записей `entries` с позициями в тексте."""
    loader = yaml.SafeLoader(text)
    try:
        root = loader.get_single_node()
        data = loader.construct_document(root)
    finally:
        loader.dispose()
    entries = next(value for key, value in root.value if key.value == "entries")
    return data, entries.value


def line_range(node, lines, rule_id):
    """Строки записи в каталоге, с 1 и включительно, без хвостовых пустых строк и комментариев."""
    start = node.start_mark.line
    end = min(node.end_mark.line, len(lines))  # строка следующего токена, не входит в запись
    while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
        end -= 1
    if lines[start].strip() != f"- id: {rule_id}":
        raise ValueError(f"{rule_id}: запись начинается не там, где ожидалось (строка {start + 1})")
    return start + 1, end


def render(data, nodes, lines, commit, digest):
    out = [
        "# Индекс норм",
        "",
        f"Сгенерирован `build_index.py` из `catalog.yaml` версии `{data['version']}`, "
        f"коммит `{commit}`, SHA-256 `{digest}`. Не редактировать.",
        "",
        "Полная запись правила — в `catalog.yaml`, строки указаны под заголовком правила. "
        "Читать её при необходимости, например чтобы сверить пример-двойник (`examples.twin`).",
        "",
        "## Схемы аргументации",
    ]
    for scheme in data["schemes"].values():
        out += ["", f"### {scheme['name']}", "", f"Шаблон: {scheme['pattern']}", "", "Критические вопросы:"]
        out += [f"- {question}" for question in scheme["critical_questions"]]

    out += ["", "## Правила"]
    for rule, node in zip(data["entries"], nodes, strict=True):
        first, last = line_range(node, lines, rule["id"])
        applicability = rule.get("applicability") or {}
        out += [
            "",
            f"### {rule['id']} — {rule['name']['ru']}",
            "",
            f"`catalog.yaml:{first}-{last}`",
            "",
            f"Норма: {rule['norm']}",
            "",
            f"Применимо к: {', '.join(applicability['applies_to'])}",
        ]
        for title, key in (("Применимо (`when`)", "when"), ("Неприменимо (`not_when`)", "not_when")):
            items = applicability.get(key) or []
            if items:
                out += ["", f"{title}:"] + [f"- {item}" for item in items]
    return "\n".join(out) + "\n"


def build(blob, commit):
    """Текст индекса по байтам копии. RuntimeError, если каталог не разбирается."""
    try:
        text = blob.decode("utf-8")
        data, nodes = load(text)
        return render(data, nodes, text.splitlines(), commit, hashlib.sha256(blob).hexdigest())
    except (ValueError, KeyError, StopIteration, yaml.YAMLError) as exc:
        raise RuntimeError(f"{CATALOG_NAME}: {type(exc).__name__}: {exc}") from exc


def git(checker, *args):
    try:
        done = subprocess.run(["git", "-C", str(checker), *args], capture_output=True)
    except OSError as exc:
        raise RuntimeError(f"git не запустился: {exc}") from exc
    if done.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def write_index(refs, index):
    refs.mkdir(parents=True, exist_ok=True)
    (refs / INDEX_NAME).write_text(index, encoding="utf-8", newline="\n")


def read_header(index_text):
    """`(version, commit, sha256)` из заголовка индекса или None."""
    found = HEADER.search(index_text)
    return found.groups() if found else None


def update(checker, commit, refs=REFS):
    """Копия `spec/catalog.yaml` коммита `commit` из `checker` и индекс. Возвращает полный SHA."""
    sha = git(checker, "rev-parse", "--verify", f"{commit}^{{commit}}").decode("ascii").strip()
    blob = git(checker, "show", f"{sha}:{SOURCE}")
    if b"\r" in blob:
        raise RuntimeError(f"{SOURCE} в коммите {sha}: в блобе есть CR")
    index = build(blob, sha)
    refs.mkdir(parents=True, exist_ok=True)
    (refs / CATALOG_NAME).write_bytes(blob)
    write_index(refs, index)
    return sha


def digest_problem(blob, header):
    """Сообщение, если SHA-256 копии не равен значению в заголовке индекса, иначе None."""
    digest = hashlib.sha256(blob).hexdigest()
    if digest != header[2]:
        return (f"{CATALOG_NAME}: SHA-256 {digest} не равен значению в заголовке {header[2]}: "
                "копия изменена, верните её или выполните build_index.py --update")


def rebuild(refs=REFS):
    """Индекс из копии; коммит — из заголовка текущего индекса. Изменённую копию не принимает."""
    path = refs / INDEX_NAME
    header = read_header(path.read_text(encoding="utf-8")) if path.exists() else None
    if header is None:
        raise RuntimeError(f"{INDEX_NAME}: нет заголовка с коммитом, начните с --update")
    blob = (refs / CATALOG_NAME).read_bytes()
    problem = digest_problem(blob, header)
    if problem:
        raise RuntimeError(problem)
    write_index(refs, build(blob, header[1]))


def check(refs=REFS):
    """Нарушения: список строк, пустой — всё в порядке."""
    catalog, path = refs / CATALOG_NAME, refs / INDEX_NAME
    missing = [f"{p.name}: нет файла" for p in (catalog, path) if not p.exists()]
    if missing:
        return missing
    text = path.read_text(encoding="utf-8")
    header = read_header(text)
    if header is None:
        return [f"{INDEX_NAME}: нет заголовка с коммитом"]
    blob = catalog.read_bytes()
    problem = digest_problem(blob, header)
    if problem:  # индекс при этом заведомо расходится с копией, но простая пересборка не лечит
        return [problem]
    try:
        if build(blob, header[1]) != text:
            return [f"{INDEX_NAME} устарел: запустите build_index.py"]
    except RuntimeError as exc:
        return [str(exc)]
    return []


def summary(refs=REFS):
    data, _ = load((refs / CATALOG_NAME).read_text(encoding="utf-8"))
    return f"версия {data['version']}, норм {len(data['entries'])}, схем {len(data['schemes'])}"


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Копия каталога норм и индекс норм.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update", type=Path, metavar="ПУТЬ", help="Logic Checker: взять из него spec/catalog.yaml")
    mode.add_argument("--check", action="store_true", help="проверить копию и индекс, ничего не писать")
    parser.add_argument("--commit", metavar="SHA", help="коммит для --update, по умолчанию HEAD")
    args = parser.parse_args(argv)
    if args.commit and not args.update:
        parser.error("--commit имеет смысл только с --update")

    try:
        if args.check:
            problems = check()
            if problems:
                print("\n".join(problems), file=sys.stderr)
                return 1
            print(f"{INDEX_NAME} актуален ({summary()})")
        elif args.update:
            sha = update(args.update, args.commit or "HEAD")
            print(f"{CATALOG_NAME} и {INDEX_NAME} обновлены: {summary()}, коммит {sha}")
        else:
            rebuild()
            print(f"{INDEX_NAME} пересобран: {summary()}")
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
