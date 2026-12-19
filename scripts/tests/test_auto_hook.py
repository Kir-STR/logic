"""Механика hooks/auto.py (задание TASK-002, «Сценарии», «Механика»; спека TASK-002, 3.2–3.4)."""
import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "auto.py"
HOOKS_JSON = ROOT / "hooks" / "hooks.json"
REASON_HEAD = "Автопроверка logic: проверь итоговый ответ этого хода по навыку logic как свой ответ."
NOW = datetime(2026, 12, 19, 10, 30, tzinfo=timezone.utc)
NORMALIZED_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{6})?[+-][0-9]{2}:[0-9]{2}")


def load():
    """Свежий экземпляр модуля хука."""
    spec = importlib.util.spec_from_file_location("logic_auto_hook", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(event, data, cwd, env=None):
    """Запуск хука подпроцессом: (код, stdout). `data` — dict, str или bytes для stdin."""
    if isinstance(data, (dict, list)):
        data = json.dumps(data, ensure_ascii=False)
    if isinstance(data, str):
        data = data.encode("utf-8")
    args = [sys.executable, str(HOOK)] + ([event] if event else [])
    done = subprocess.run(args, input=data, capture_output=True, cwd=str(cwd), env=env, timeout=60)
    return done.returncode, done.stdout


def mark(root: Path) -> None:
    (root / ".logic").mkdir(parents=True, exist_ok=True)
    (root / ".logic" / "auto").write_bytes(b"")


def pause(root: Path, content, name="test.json") -> None:
    folder = root / ".logic" / "pause"
    folder.mkdir(parents=True, exist_ok=True)
    raw = content if isinstance(content, bytes) else (
        content if isinstance(content, str) else json.dumps(content)).encode("utf-8")
    (folder / name).write_bytes(raw)


def valid_pause(now=NOW, **over):
    data = {"by": "test", "since": (now - timedelta(minutes=10)).isoformat(), "ttl_minutes": 60}
    data.update(over)
    return data


class HookTestCase(unittest.TestCase):
    def setUp(self):
        self.auto = load()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def prompt_output(self):
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                       "additionalContext": self.auto.INSTRUCTION}}

    def stop_output(self):
        return {"decision": "block", "reason": self.auto.REASON}

    def expect(self, event, data, cwd, want, env=None):
        code, out = run(event, data, cwd, env)
        self.assertEqual(code, 0)
        if want is None:
            self.assertEqual(out, b"")
        else:
            self.assertEqual(json.loads(out.decode("utf-8")), want)


class OutputTest(HookTestCase):
    def test_no_marker_silent(self):
        for event in ("prompt", "stop"):
            with self.subTest(event):
                self.expect(event, {"cwd": str(self.tmp)}, self.tmp, None)

    def test_prompt_output_form(self):
        mark(self.tmp)
        self.expect("prompt", {"cwd": str(self.tmp), "prompt": "привет"}, self.tmp, self.prompt_output())
        self.assertLess(len(self.auto.INSTRUCTION), 10_000)

    def test_stop_output_form(self):
        mark(self.tmp)
        self.expect("stop", {"cwd": str(self.tmp), "stop_hook_active": False}, self.tmp, self.stop_output())
        self.assertEqual(self.auto.REASON.split("\n", 1)[0], REASON_HEAD)

    def test_stop_hook_active_silent(self):
        mark(self.tmp)
        self.expect("stop", {"cwd": str(self.tmp), "stop_hook_active": True}, self.tmp, None)

    def test_stop_without_active_field_blocks(self):
        mark(self.tmp)
        self.expect("stop", {"cwd": str(self.tmp)}, self.tmp, self.stop_output())

    def test_texts_name_spec_elements(self):
        for element in ("logic", "Логика: замечаний нет", "Предлагаю:", "Применить все или выбранные?"):
            with self.subTest(element):
                self.assertIn(element, self.auto.REASON)
        # П10: продолжение без текста — 0 из 5, тишина заменена строкой «Логика: замечаний нет» (Task 1),
        # пара «Файл создан» / «Файл создан, значит, всё работает» не нужна
        self.assertIn("logic", self.auto.INSTRUCTION)


class PauseTest(HookTestCase):
    def test_active_pause_silent(self):
        mark(self.tmp)
        pause(self.tmp, valid_pause(datetime.now(timezone.utc)))
        for event in ("prompt", "stop"):
            with self.subTest(event):
                self.expect(event, {"cwd": str(self.tmp)}, self.tmp, None)

    def test_pause_not_active_cases(self):
        base = valid_pause()
        cases = {
            "просрочена": valid_pause(since=(NOW - timedelta(minutes=61)).isoformat(), ttl_minutes=60),
            "since в будущем": valid_pause(since=(NOW + timedelta(minutes=5)).isoformat()),
            "содержимое {": "{",
            "содержимое []": "[]",
            "без by": {k: v for k, v in base.items() if k != "by"},
            "без since": {k: v for k, v in base.items() if k != "since"},
            "без ttl_minutes": {k: v for k, v in base.items() if k != "ttl_minutes"},
            "by пустой": valid_pause(by=""),
            "since без часового пояса": valid_pause(since=(NOW - timedelta(minutes=10)).replace(tzinfo=None)
                                                    .isoformat()),
            "ttl 0": valid_pause(ttl_minutes=0),
            "ttl -5": valid_pause(ttl_minutes=-5),
            # since = NOW: принятые по ошибке 1.5 и true (= 1) дали бы действующую паузу
            "ttl 1.5": valid_pause(since=NOW.isoformat(), ttl_minutes=1.5),
            "ttl строкой": valid_pause(ttl_minutes="60"),
            "ttl true": valid_pause(since=NOW.isoformat(), ttl_minutes=True),
        }
        for label, content in cases.items():
            with self.subTest(label):
                root = self.tmp / re.sub(r"\W", "_", label)
                root.mkdir()
                mark(root)
                pause(root, content)
                self.assertFalse(self.auto.pause_active(root, NOW))
                self.assertIsNotNone(self.auto.handle("prompt", {"cwd": str(root)}, NOW))

    def test_pause_boundaries(self):
        since = NOW - timedelta(minutes=10)
        pause(self.tmp, valid_pause(since=since.isoformat(), ttl_minutes=60))
        self.assertTrue(self.auto.pause_active(self.tmp, since))
        self.assertFalse(self.auto.pause_active(self.tmp, since + timedelta(minutes=60)))

    def test_pause_with_bom_is_active(self):
        pause(self.tmp, b"\xef\xbb\xbf" + json.dumps(valid_pause()).encode("utf-8"))
        self.assertTrue(self.auto.pause_active(self.tmp, NOW))

    def test_pause_since_formats(self):
        for since in ("2026-12-19T10:00:00.123Z", "2026-12-19T10:00:00z", "2026-12-19T10:00:00.1234567+03:00",
                      "2026-12-19T10:00:00+0300"):
            with self.subTest(since):
                root = self.tmp / str(abs(hash(since)))
                root.mkdir()
                pause(root, {"by": "test", "since": since, "ttl_minutes": 600})
                self.assertTrue(self.auto.pause_active(root, NOW))
                self.assertRegex(self.auto.normalize_since(since), NORMALIZED_RE)
                self.assertIsNotNone(NORMALIZED_RE.fullmatch(self.auto.normalize_since(since)))


class RootTest(HookTestCase):
    def test_subdirectory_of_git_project(self):
        subprocess.run(["git", "init", "-q", str(self.tmp)], check=True, capture_output=True)
        cwd = self.tmp / "a" / "b"
        cwd.mkdir(parents=True)
        mark(self.tmp)
        self.expect("prompt", {"cwd": str(cwd)}, cwd, self.prompt_output())
        pause(self.tmp, valid_pause(datetime.now(timezone.utc)))
        self.expect("prompt", {"cwd": str(cwd)}, cwd, None)

    def test_outside_git_root_is_cwd(self):
        above = [str(p) for p in (self.tmp, *self.tmp.resolve().parents) if (p / ".git").exists()]
        self.assertEqual(above, [], "предпосылка: временный каталог вне git")
        cwd = self.tmp / "child"
        cwd.mkdir()
        mark(cwd)
        self.expect("prompt", {"cwd": str(cwd)}, cwd, self.prompt_output())
        other = self.tmp / "parent"
        (other / "child").mkdir(parents=True)
        mark(other)
        self.expect("prompt", {"cwd": str(other / "child")}, other / "child", None)

    def test_no_git_binary_uses_cwd(self):
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                      if p and shutil.which("git", path=p) is None)
        self.assertIsNone(shutil.which("git", path=env["PATH"]), "предпосылка: git не найден по PATH")
        mark(self.tmp)
        self.expect("prompt", {"cwd": str(self.tmp)}, self.tmp, self.prompt_output(), env=env)

    def test_git_failure_silent(self):
        (self.tmp / ".git").mkdir()
        pause(self.tmp, valid_pause())
        cwd = self.tmp / "a"
        mark(cwd)

        def timeout(args, **kwargs):
            raise subprocess.TimeoutExpired(args, 5)

        def refused(args, **kwargs):
            return subprocess.CompletedProcess(args, 128, b"", b"fatal: detected dubious ownership")

        for label, fake in (("таймаут", timeout), ("код 128", refused)):
            for event in ("prompt", "stop"):
                with self.subTest(label, event=event), mock.patch.object(self.auto.subprocess, "run", fake):
                    self.assertIsNone(self.auto.project_root(str(cwd)))
                    self.assertIsNone(self.auto.handle(event, {"cwd": str(cwd)}, NOW))


class RobustnessTest(HookTestCase):
    def test_errors_exit_zero_silent(self):
        mark(self.tmp)
        cases = {
            "не json": ("prompt", "не json"),
            "[]": ("prompt", []),
            "без cwd": ("prompt", {"prompt": "привет"}),
            "несуществующий cwd": ("stop", {"cwd": str(self.tmp / "нет такого")}),
            "событие foo": ("foo", {"cwd": str(self.tmp)}),
            "без аргумента": (None, {"cwd": str(self.tmp)}),
        }
        for label, (event, data) in cases.items():
            with self.subTest(label):
                self.expect(event, data, self.tmp, None)

    def test_utf8_io(self):
        cwd = self.tmp / "проект с пробелом"
        cwd.mkdir()
        mark(cwd)
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        code, out = run("prompt", {"cwd": str(cwd)}, cwd, env)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.decode("utf-8", errors="strict")), self.prompt_output())

    def test_python38_compatible(self):
        source = HOOK.read_text(encoding="utf-8")
        tree = ast.parse(source, feature_version=(3, 8))
        first = tree.body[1] if ast.get_docstring(tree) is not None else tree.body[0]
        self.assertIsInstance(first, ast.ImportFrom)
        self.assertEqual((first.module, [alias.name for alias in first.names]), ("__future__", ["annotations"]))
        for name in ("removeprefix", "removesuffix"):
            self.assertNotIn(name, source)

    def test_hooks_json(self):
        data = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        for event, arg in (("UserPromptSubmit", "prompt"), ("Stop", "stop")):
            with self.subTest(event):
                groups = data["hooks"][event]
                self.assertEqual(len(groups), 1)
                hooks = groups[0]["hooks"]
                self.assertEqual(len(hooks), 1)
                self.assertEqual((hooks[0]["type"], hooks[0]["timeout"]), ("command", 10))
                self.assertIn('"${CLAUDE_PLUGIN_ROOT}/hooks/auto.py"', hooks[0]["command"])
                self.assertTrue(hooks[0]["command"].endswith(" " + arg))


if __name__ == "__main__":
    unittest.main()
