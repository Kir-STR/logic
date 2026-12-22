import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import write  # noqa: E402

SCRIPT = Path(__file__).resolve().parents[1] / "usage.py"
FINDING = "IND-POST-HOC · Сомнительный переход · «значит, помогла кнопка»\nПереход: …\nВопрос: что ещё изменилось?"
CLEAN = "Логика: замечаний нет"
COMMAND = "<command-message>logic:logic</command-message>\n<command-name>/logic:logic</command-name>"


def user(text, ts="2026-12-21T10:00:00.000Z", **extra):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}, **extra}


def says(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def calls(name, **arguments):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": arguments}]}}


def tool_result(text="ok"):
    return user([{"type": "tool_result", "content": text}])


def skill_body(version):
    return user([{"type": "text", "text": "Base directory for this skill: C:\\x\\plugins\\cache\\logic\\logic\\"
                                          f"{version}\\skills\\logic"}], isMeta=True)


def hook():
    return {"type": "attachment", "attachment": {"type": "hook_additional_context", "hookEvent": "UserPromptSubmit",
                                                 "content": ["Автопроверка logic: перед работой проверь логику"]}}


class UsageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def session(self, *records, project="C--proj", name="aaaaaaaa-1"):
        lines = [record if isinstance(record, str) else json.dumps(record, ensure_ascii=False) for record in records]
        write(self.root / project / f"{name}.jsonl", "\n".join(lines) + "\n")

    def run_script(self, since="2026-12-01", root=None):
        return subprocess.run([sys.executable, str(SCRIPT), "--since", since, "--root", str(root or self.root)],
                              capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL)

    def output(self, since="2026-12-01"):
        done = self.run_script(since)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def test_skill_call_shows_request_answer_reply_and_version(self):
        self.session(user("Проверь логику плана"), calls("Skill", skill="logic:logic"), tool_result(),
                     skill_body("d12ea1f8de8a"), says(FINDING), user("Что скажешь?"), says("Согласен."))
        self.assertEqual(self.output(), (
            "## 2026-12-21T10:00:00.000Z · C--proj · aaaaaaaa · навык · плагин d12ea1f8de8a\n"
            f"[запрос]\nПроверь логику плана\n[ответ]\n{FINDING}\n[дальше]\nЧто скажешь?\n\n"
            "Итого: применений 1; автопроверка: срабатываний 0, с ответом проверки 0\n"))

    def test_command_counts_as_use(self):
        self.session(user(COMMAND), skill_body("d12ea1f8de8a"), says(CLEAN))
        out = self.output()
        self.assertIn("· навык · плагин d12ea1f8de8a\n", out)
        self.assertIn(f"[ответ]\n{CLEAN}\n[дальше]\n—\n", out)

    def test_other_skills_and_plain_format_are_not_uses(self):
        self.session(user("Обсудим формат"), calls("Skill", skill="pishi:pishi"), tool_result(), says(FINDING))
        self.assertEqual(self.output(), "Итого: применений 0; автопроверка: срабатываний 0, с ответом проверки 0\n")

    def test_applying_proposals_is_shown(self):
        self.session(user("все"), says("Применено:\n1 · ответ — было «а б» → стало «в г»\nНе применено: нет"))
        self.assertIn("· применение · плагин ?\n[запрос]\nвсе\n", self.output())

    def test_silent_auto_check_is_only_counted(self):
        self.session(user("Собери отчёт"), hook(), calls("Skill", skill="logic:logic"), tool_result(), says("Готово."),
                     user("Клиенты просили, значит, хотят все"), hook(), says(FINDING))
        out = self.output()
        self.assertNotIn("Собери отчёт", out)
        self.assertIn("· автопроверка · плагин ?\n[запрос]\nКлиенты просили, значит, хотят все\n", out)
        self.assertIn("Итого: применений 0; автопроверка: срабатываний 2, с ответом проверки 1\n", out)

    def test_context_of_another_hook_is_not_auto_check(self):
        other = hook()
        other["attachment"]["content"] = ["You have superpowers."]
        self.session(user("Собери отчёт"), other, says(CLEAN))
        self.assertEqual(self.output(), "Итого: применений 0; автопроверка: срабатываний 0, с ответом проверки 0\n")

    def test_command_in_project_with_auto_check_is_a_use(self):
        self.session(user(COMMAND), hook(), says(CLEAN))
        self.assertIn("Итого: применений 1; автопроверка: срабатываний 1, с ответом проверки 0\n", self.output())

    def test_service_messages_do_not_split_the_turn(self):
        self.session(user("Проверь логику"), calls("Skill", skill="logic"), tool_result(),
                     user("This session is being continued", isCompactSummary=True),
                     user("<task-notification>", origin={"kind": "task-notification"}), says(CLEAN),
                     user("Спасибо", origin={"kind": "human"}))
        self.assertIn(f"[запрос]\nПроверь логику\n[ответ]\n{CLEAN}\n[дальше]\nСпасибо\n", self.output())

    def test_since_cuts_by_turn_time_not_by_file(self):
        self.session(user("старый", ts="2026-12-10T10:00:00.000Z"), calls("Skill", skill="logic"), says(CLEAN),
                     user("новый", ts="2026-12-20T10:00:00.000Z"), calls("Skill", skill="logic"), says(CLEAN))
        out = self.output(since="2026-12-20")
        self.assertNotIn("старый", out)
        self.assertIn("новый", out)

    def test_broken_lines_are_skipped(self):
        self.session("{обрыв", "[1]", user("Проверь"), calls("Skill", skill="logic"), says(CLEAN))
        self.assertIn("Итого: применений 1;", self.output())

    def test_missing_root_is_an_error(self):
        done = self.run_script(root=self.root / "нет")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("нет каталога", done.stderr)


if __name__ == "__main__":
    unittest.main()
