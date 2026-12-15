"""Общие помощники тестов: сценарии во временном каталоге."""

from pathlib import Path

import yaml


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def dump(data):
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def make_case(root: Path, rel: str, *, tags: list[str], graders: dict[str, dict], name: str | None = None,
              prompt: str = "Проверь логику запроса: текст", checked: str = "текст",
              pass_text: str = "Логика: замечаний нет", fail_text: str = "ответ",
              dialog: str | None = None, resources: dict[str, str] | None = None) -> Path:
    """Пишет каталог сценария `root/rel`. `graders`: имя файла без .md → frontmatter проверки."""
    directory = root / rel
    parts = Path(rel).parts
    if name is None:
        name = parts[-1] if parts[0] == "holdout" else f"{parts[0]}-{parts[-1]}"
    context = {}
    if dialog is not None:
        write(directory / "dialog.md", dialog)
        context["history_file"] = "history.jsonl"
    if resources:
        for file_name, text in resources.items():
            write(directory / "resources" / file_name, text)
        context["add_dirs"] = ["resources"]

    meta = {"tags": tags, "max_turns": 10, "allowed_tools": ["Read", "Glob", "Grep", "Skill"]}
    write(directory / "prompt.md", f"---\n{dump(meta)}---\n{prompt}\n")
    case = {"schema_version": "1.1", "name": name, "description": "описание", "expected_outcome": "исход"}
    if context:
        case["context"] = context
    write(directory / "case.yaml", dump(case))
    for grader, grader_meta in graders.items():
        write(directory / "graders" / f"{grader}.md", f"---\n{dump(grader_meta)}---\n")
    write(directory / "reference" / "checked.md", checked)
    write(directory / "reference" / "pass.md", pass_text)
    write(directory / "reference" / "fail.md", fail_text)
    return directory
