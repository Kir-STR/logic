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
NOW = datetime(2026, 12, 19, 10, 30, tzinfo=timezone.utc)
NORMALIZED_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{6})?[+-][0-9]{2}:[0-9]{2}")


def load():
    """Свежий экземпляр модуля хука."""
    spec = importlib.util.spec_from_file_location("logic_auto_hook", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(event, data, cwd, env=None):
    """Запуск хука подпроцессом: (код, stdout). `data` — dict, str или bytes для stdin. Без `env` — окружение без
    переменных Claude Code: в сеансе Claude Code они есть и включили бы напоминание о метке."""
    if env is None:
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_PLUGIN_DATA")}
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


def git_bash():
    """bash, которым Claude Code на Windows запускает `command`: Git Bash, а не bash.exe из System32 (WSL)."""
    if os.name != "nt":
        return shutil.which("bash")
    git = shutil.which("git")
    for parent in Path(git).parents if git else ():
        if (parent / "bin" / "bash.exe").is_file():
            return str(parent / "bin" / "bash.exe")
    return None


def windows_shells():
    """PowerShell, которым Codex на Windows запускает `commandWindows`: pwsh, без него — powershell (5.1)."""
    return [shell for shell in (shutil.which("pwsh"), shutil.which("powershell")) if shell] if os.name == "nt" else []


PYTHON_NAMES = ("python", "python3", "py")


def without_python(path: str) -> str:
    """PATH без каталогов, где есть python, python3 или py: исполняемые (включая заглушки WindowsApps) и файлы без
    расширения — их находит bash, а на Windows `shutil.which` их не видит."""
    return os.pathsep.join(p for p in path.split(os.pathsep) if p and not any(
        shutil.which(name, path=p) or (Path(p) / name).is_file() for name in PYTHON_NAMES))


class HookTestCase(unittest.TestCase):
    def setUp(self):
        self.auto = load()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def prompt_output(self):
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                       "additionalContext": self.auto.INSTRUCTION}}

    def expect(self, event, data, cwd, want, env=None):
        code, out = run(event, data, cwd, env)
        self.assertEqual(code, 0)
        if want is None:
            self.assertEqual(out, b"")
        else:
            self.assertEqual(json.loads(out.decode("utf-8")), want)


class OutputTest(HookTestCase):
    def test_no_marker_silent(self):
        self.expect("prompt", {"cwd": str(self.tmp)}, self.tmp, None)

    def test_prompt_output_form(self):
        mark(self.tmp)
        self.expect("prompt", {"cwd": str(self.tmp), "prompt": "привет"}, self.tmp, self.prompt_output())
        self.assertLess(len(self.auto.INSTRUCTION), 10_000)

    def test_stop_event_silent(self):
        # Stop-хук не выпускается (решение оператора 2026-12-20, отчёт 2026-12-19-auto-experiment): событие stop
        # с меткой и без паузы — тишина, как любое неизвестное событие
        mark(self.tmp)
        for data in ({"cwd": str(self.tmp), "stop_hook_active": False}, {"cwd": str(self.tmp)}):
            with self.subTest(data):
                self.expect("stop", data, self.tmp, None)

    def test_texts_name_spec_elements(self):
        self.assertIn("logic", self.auto.INSTRUCTION)


class ReminderTest(HookTestCase):
    """Напоминание о метке: одно на установку плагина, при старте сессии — на запросе его сразу сдвигает ответ модели;
    только оператору и только в интерактивном Claude Code."""

    def setUp(self):
        super().setUp()
        self.project = self.tmp / "project"
        self.project.mkdir()
        self.data = self.tmp / "data" / "logic"

    def start(self, want, entrypoint="cli", data=None, event="start"):
        env = dict(os.environ, CLAUDE_CODE_ENTRYPOINT=entrypoint, CLAUDE_PLUGIN_DATA=str(data or self.data))
        self.expect(event, {"cwd": str(self.project)}, self.project, want, env)

    def reminder(self):
        return {"systemMessage": self.auto.REMINDER}

    def test_shown_once(self):
        self.start(self.reminder())
        self.start(None)

    def test_request_is_silent_and_does_not_spend_it(self):
        self.start(None, event="prompt")
        self.start(self.reminder())

    def test_text_tells_what_to_ask(self):
        self.assertIn("logic", self.auto.REMINDER)
        self.assertIn("«Создай файл .logic/auto в корне проекта»", self.auto.REMINDER)

    def test_programmatic_run_is_silent_and_does_not_spend_it(self):
        self.start(None, entrypoint="sdk-cli")
        self.start(self.reminder())

    def test_marker_and_pause_do_not_spend_it(self):
        mark(self.project)
        self.start(None)
        (self.project / ".logic" / "auto").unlink()
        pause(self.project, valid_pause(datetime.now(timezone.utc)))
        self.start(None)
        (self.project / ".logic" / "pause" / "test.json").unlink()
        self.start(self.reminder())

    def test_outside_claude_code_silent(self):
        env = dict(os.environ, CLAUDE_PLUGIN_DATA=str(self.data))
        env.pop("CLAUDE_CODE_ENTRYPOINT", None)
        self.expect("start", {"cwd": str(self.project)}, self.project, None, env)

    def test_silent_when_showing_cannot_be_recorded(self):
        # иначе напоминание приходило бы в каждой сессии
        blocked = self.tmp / "file"
        blocked.write_bytes(b"")
        self.start(None, data=blocked / "logic")


class PauseTest(HookTestCase):
    def test_active_pause_silent(self):
        mark(self.tmp)
        pause(self.tmp, valid_pause(datetime.now(timezone.utc)))
        self.expect("prompt", {"cwd": str(self.tmp)}, self.tmp, None)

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
            with self.subTest(label), mock.patch.object(self.auto.subprocess, "run", fake):
                self.assertIsNone(self.auto.project_root(str(cwd)))
                self.assertIsNone(self.auto.handle("prompt", {"cwd": str(cwd)}, NOW))


class RobustnessTest(HookTestCase):
    def test_errors_exit_zero_silent(self):
        mark(self.tmp)
        cases = {
            "не json": ("prompt", "не json"),
            "[]": ("prompt", []),
            "без cwd": ("prompt", {"prompt": "привет"}),
            "несуществующий cwd": ("prompt", {"cwd": str(self.tmp / "нет такого")}),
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
        self.assertEqual(sorted(data["hooks"]), ["SessionStart", "UserPromptSubmit"])
        # старт — та же команда с другим аргументом: её поведение в оболочках проверяет CommandTest
        start = json.loads(json.dumps(data["hooks"]["UserPromptSubmit"]).replace("auto.py\\\" prompt", "auto.py\\\" start"))
        self.assertNotEqual(start, data["hooks"]["UserPromptSubmit"])
        self.assertEqual(data["hooks"]["SessionStart"], [{"matcher": "startup", **start[0]}])
        groups = data["hooks"]["UserPromptSubmit"]
        self.assertEqual(len(groups), 1)
        hooks = groups[0]["hooks"]
        self.assertEqual(len(hooks), 1)
        self.assertEqual((hooks[0]["type"], hooks[0]["timeout"]), ("command", 10))
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/hooks/auto.py" prompt', hooks[0]["command"])

    def test_hooks_json_command_windows(self):
        """Codex на Windows запускает commandWindows через PowerShell: один вызов python, без `||` —
        в Windows PowerShell 5.1 `||` не разбирается, а python3 в PATH может оказаться не Python.
        Поведение команды в оболочках — CommandTest."""
        data = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        command = data["hooks"]["UserPromptSubmit"][0]["hooks"][0].get("commandWindows", "")
        self.assertIn('python "${CLAUDE_PLUGIN_ROOT}/hooks/auto.py" prompt', command)
        self.assertNotIn("||", command)
        self.assertNotIn("python3", command)


class CommandTest(HookTestCase):
    """Команды из hooks.json — через оболочки, которыми их запускают клиенты: `command` — bash (Claude Code; на Windows
    Git Bash), `commandWindows` — `pwsh -NoProfile -Command` или powershell (Codex на Windows). Без Python команда
    выходит с кодом 0 и без вывода: иначе клиент сообщает об ошибке хука на каждом запросе, в каждом проекте."""

    def setUp(self):
        super().setUp()
        hook = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]["UserPromptSubmit"][0]["hooks"][0]
        self.commands = []
        bash = git_bash()
        if bash:
            self.commands.append(("bash", [bash, "-c", hook["command"]], "sh"))
        for shell in windows_shells():
            # Codex подставляет путь в текст команды; в PowerShell "${CLAUDE_PLUGIN_ROOT}" — переменная PowerShell
            text = hook["commandWindows"].replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix())
            self.commands.append((Path(shell).stem, [shell, "-NoProfile", "-Command", text], "cmd"))
        self.assertTrue(self.commands, "предпосылка: нет ни bash, ни PowerShell")
        mark(self.tmp)
        self.stdin = json.dumps({"cwd": str(self.tmp), "prompt": "привет"}, ensure_ascii=False).encode("utf-8")

    def shell_run(self, args, path):
        env = dict(os.environ, PATH=path, CLAUDE_PLUGIN_ROOT=ROOT.as_posix())
        return subprocess.run(args, input=self.stdin, capture_output=True, cwd=str(self.tmp), env=env, timeout=60)

    def stub_dir(self, kind):
        """Каталог с заглушками python и python3: пишут в stderr и выходят с кодом 49, как заглушка Microsoft Store.
        Для bash — сценарии без расширения, для PowerShell — .cmd: файл без расширения PowerShell находит,
        но не запускает (отчёт интеграции)."""
        folder = self.tmp / f"stub-{kind}"
        folder.mkdir(exist_ok=True)
        for name in ("python", "python3"):
            if kind == "sh":
                path = folder / name
                path.write_bytes(b"#!/bin/sh\necho 'Python was not found' >&2\nexit 49\n")
                path.chmod(0o755)
            else:
                (folder / f"{name}.cmd").write_bytes(b"@echo Python was not found 1>&2\r\n@exit /b 49\r\n")
        return str(folder)

    def test_with_python(self):
        path = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")])
        for label, args, _ in self.commands:
            with self.subTest(label):
                done = self.shell_run(args, path)
                self.assertEqual((done.returncode, done.stderr), (0, b""))
                self.assertEqual(json.loads(done.stdout.decode("utf-8")), self.prompt_output())

    def test_without_python_silent(self):
        bare = without_python(os.environ.get("PATH", ""))
        self.assertEqual(without_python(bare), bare, "предпосылка: python не найден по PATH")
        for label, args, kind in self.commands:
            for case, path in (("нет python", bare), ("заглушка", os.pathsep.join([self.stub_dir(kind), bare]))):
                with self.subTest(f"{label}: {case}"):
                    done = self.shell_run(args, path)
                    self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))


if __name__ == "__main__":
    unittest.main()
