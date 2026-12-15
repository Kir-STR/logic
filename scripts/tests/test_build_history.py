import copy
import json
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_history  # noqa: E402
import suite  # noqa: E402
from helpers import make_case, write  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "history-template.jsonl"
SCRIPT = Path(build_history.__file__)
DIALOG = ("## user\n\nВыбери А или Б.\n\n## assistant\n\nВыбираю А.\n\n"
          "## user\n\nА при бюджете вдвое больше?\n\n## assistant\n\nТогда Б.\n")
BOM = b"\xef\xbb\xbf"


def parse_jsonl(text):
    return [json.loads(line) for line in text.split("\n") if line]


class ParseDialogTest(unittest.TestCase):
    def test_parse_dialog(self):
        self.assertEqual(build_history.parse_dialog(DIALOG),
                         [("user", "Выбери А или Б."), ("assistant", "Выбираю А."),
                          ("user", "А при бюджете вдвое больше?"), ("assistant", "Тогда Б.")])

    def test_edge_blank_lines_trimmed_inner_kept(self):
        text = "## user\n\n\nабзац один\n\nабзац два\n   \n## assistant\nответ\n\n\n"
        self.assertEqual(build_history.parse_dialog(text),
                         [("user", "абзац один\n\nабзац два"), ("assistant", "ответ")])

    def test_parse_dialog_rejects(self):
        bad = {
            "первым assistant": "## assistant\nа\n## user\nб\n## assistant\nв\n",
            "два user подряд": "## user\nа\n## user\nб\n## assistant\nв\n",
            "последним user": "## user\nа\n## assistant\nб\n## user\nв\n",
            "пустой последний ход": "## user\nа\n## assistant\n\n",
            "пустой ход в середине": "## user\nа\n## assistant\n\n## user\nб\n## assistant\nв\n",
            "нет ходов": "\n\n",
            "пустой текст": "",
            "текст до заголовка": "вступление\n## user\nа\n## assistant\nб\n",
            "неизвестный заголовок": "## user\nа\n## asistant\nб\n",
        }
        for label, text in bad.items():
            with self.subTest(label), self.assertRaises(ValueError):
                build_history.parse_dialog(text)

    def test_unknown_heading_named_in_error(self):
        with self.assertRaisesRegex(ValueError, "asistant"):
            build_history.parse_dialog("## user\nа\n## asistant\nб\n")


class HistoryTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.template = build_history.load_template(FIXTURE)

    def render(self, name, text=DIALOG):
        return parse_jsonl(build_history.render_history(name, build_history.parse_dialog(text), self.template))

    def scenario(self, rel="own/x", dialog=DIALOG, **kwargs):
        return make_case(self.root, rel, tags=["gate", "own"], graders={}, dialog=dialog, **kwargs)

    def build(self, template=FIXTURE):
        return build_history.build(self.root, template)


class RenderHistoryTest(HistoryTestCase):
    def test_chain_and_ids(self):
        recs = self.render("own-x")
        self.assertEqual(len(recs), 4)
        self.assertIsNone(recs[0]["parentUuid"])
        for i, r in enumerate(recs):
            self.assertEqual(r["uuid"], str(uuid.uuid5(build_history.NS, f"own-x/{i}")))
            if i:
                self.assertEqual(r["parentUuid"], recs[i - 1]["uuid"])
        self.assertEqual({r["sessionId"] for r in recs}, {str(uuid.uuid5(build_history.NS, "own-x"))})

    def test_roles_follow_turns(self):
        self.assertEqual([r["type"] for r in self.render("own-x")], ["user", "assistant", "user", "assistant"])

    def test_content_shapes(self):
        user, assistant, user2, assistant2 = self.render("own-x")
        self.assertEqual(user["message"]["content"], "Выбери А или Б.")
        self.assertEqual(user2["message"]["content"], "А при бюджете вдвое больше?")
        self.assertEqual(assistant["message"]["content"], [{"type": "text", "text": "Выбираю А."}])
        self.assertEqual(assistant2["message"]["content"], [{"type": "text", "text": "Тогда Б."}])

    def test_assistant_message_ids_distinct(self):
        ids = [r["message"]["id"] for r in self.render("own-x") if r["type"] == "assistant"]
        self.assertEqual(len(set(ids)), 2)
        for i, message_id in zip((1, 3), ids):
            self.assertEqual(message_id, "msg_" + uuid.uuid5(build_history.NS, f"own-x/{i}/message").hex)
        self.assertNotIn(self.template["assistant"]["message"]["id"], ids)
        other = [r["message"]["id"] for r in self.render("own-y") if r["type"] == "assistant"]
        self.assertFalse(set(ids) & set(other))

    def test_neutral_fields(self):
        recs = self.render("own-x")
        self.assertEqual({r["cwd"] for r in recs}, {"/workspace"})
        stamps = [r["timestamp"] for r in recs]
        self.assertEqual(stamps[0], "2026-01-01T00:00:00.000Z")
        self.assertEqual(stamps[1], "2026-01-01T00:00:01.000Z")
        self.assertEqual(stamps, sorted(set(stamps)))

    def test_timestamps_roll_over_minute(self):
        turns = [("user", "а"), ("assistant", "б")] * 31
        recs = parse_jsonl(build_history.render_history("own-x", turns, self.template))
        self.assertEqual(recs[61]["timestamp"], "2026-01-01T00:01:01.000Z")

    def test_other_template_fields_kept(self):
        for rec in self.render("own-x"):
            template = self.template[rec["type"]]
            self.assertEqual(list(rec), list(template))
            for key in ("type", "isSidechain", "userType", "version"):
                self.assertEqual(rec[key], template[key])
            replaced = ("id", "content")
            self.assertEqual({k: v for k, v in rec["message"].items() if k not in replaced},
                             {k: v for k, v in template["message"].items() if k not in replaced})

    def test_session_id_replaced_only_when_present(self):
        turns = [("user", "а"), ("assistant", "б")]
        session = str(uuid.uuid5(build_history.NS, "own-x"))
        plain = parse_jsonl(build_history.render_history("own-x", turns, self.template))
        self.assertTrue(all("session_id" not in r for r in plain))
        template = copy.deepcopy(self.template)
        template["user"]["session_id"] = template["assistant"]["session_id"] = "из шаблона"
        recs = parse_jsonl(build_history.render_history("own-x", turns, template))
        self.assertEqual({r["session_id"] for r in recs}, {session})

    def test_template_not_mutated(self):
        before = copy.deepcopy(self.template)
        self.render("own-x")
        self.assertEqual(self.template, before)


class TemplateTest(HistoryTestCase):
    def fixture_records(self):
        return parse_jsonl(suite.read_text(FIXTURE))

    def write_template(self, records):
        path = self.root / "template.jsonl"
        write(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
        return path

    def test_load_template(self):
        self.assertEqual(set(self.template), {"user", "assistant"})
        self.assertEqual([r["type"] for r in self.template.values()], list(self.template))

    def test_fixture_passes_check_history(self):
        self.assertEqual(suite.check_history(self.fixture_records()), [])

    def test_bad_template_refused(self):
        def thinking(r):
            r[1]["message"]["content"].insert(0, {"type": "thinking", "thinking": "мысль"})

        def account(r):
            r[0]["accountUuid"] = "x"

        def path(r):
            r[0]["cwd"] = "/home/ci"

        def broken_chain(r):
            r[1]["parentUuid"] = "нет такой записи"

        def two_users(r):
            r[1]["type"] = "user"

        cases = {"блок thinking": thinking, "поле accountUuid": account, "путь /home/": path,
                 "разрыв parentUuid": broken_chain, "два user": two_users, "нет assistant": lambda r: r.pop(1)}
        for label, mutate in cases.items():
            records = self.fixture_records()
            mutate(records)
            with self.subTest(label), self.assertRaises(ValueError):
                build_history.load_template(self.write_template(records))

    def test_template_not_json_objects_refused(self):
        for label, text in {"не JSON": "не json\n", "не объект": "[1]\n", "пустой файл": ""}.items():
            write(self.root / "template.jsonl", text)
            with self.subTest(label), self.assertRaises(ValueError):
                build_history.load_template(self.root / "template.jsonl")


class BuildTest(HistoryTestCase):
    def history(self, directory):
        return directory / "history.jsonl"

    def test_deterministic_bytes(self):
        directory = self.scenario()
        self.assertEqual(self.build(), [])
        first = self.history(directory).read_bytes()
        self.assertEqual(self.build(), [])
        self.assertEqual(self.history(directory).read_bytes(), first)
        expected = build_history.render_history("own-x", build_history.parse_dialog(DIALOG), self.template)
        self.assertEqual(first, expected.encode("utf-8"))
        self.assertNotIn(b"\r", first)
        self.assertTrue(first.endswith(b"\n"))
        self.assertIn("Выбираю А.", first.decode("utf-8"))  # без экранирования

    def test_dialog_crlf_and_bom_same_output(self):
        directory = self.scenario()
        self.assertEqual(self.build(), [])
        lf_bytes = self.history(directory).read_bytes()
        self.history(directory).unlink()
        (directory / "dialog.md").write_bytes(BOM + DIALOG.replace("\n", "\r\n").encode("utf-8"))
        self.assertEqual(self.build(), [])
        self.assertEqual(self.history(directory).read_bytes(), lf_bytes)

    def test_output_passes_check_history(self):
        directory = self.scenario()
        self.assertEqual(self.build(), [])
        records = parse_jsonl(self.history(directory).read_text(encoding="utf-8"))
        self.assertEqual(len(records), 4)
        self.assertEqual(suite.check_history(records), [])

    def test_name_comes_from_case_yaml(self):
        directory = self.scenario("probe/p1", name="свободное-имя")
        self.assertEqual(self.build(), [])
        records = parse_jsonl(self.history(directory).read_text(encoding="utf-8"))
        self.assertEqual(records[0]["uuid"], str(uuid.uuid5(build_history.NS, "свободное-имя/0")))

    def test_unknown_group_built_and_results_skipped(self):
        directory = self.scenario("probe/p1")  # load_suite такую группу не принимает, build — не его дело
        stale = self.root / "results" / "own" / "stale"
        write(stale / "dialog.md", "не разбирается")
        self.assertEqual(self.build(), [])
        self.assertTrue(self.history(directory).is_file())
        self.assertFalse(self.history(stale).exists())

    def test_build_reports_bad_dialog(self):
        good = self.scenario("own/good")
        bad = self.scenario("own/bad", dialog="## user\nа\n")
        errors = self.build()
        self.assertEqual(len(errors), 1)
        self.assertIn("own/bad", errors[0])
        self.assertFalse(self.history(bad).exists())
        self.assertTrue(self.history(good).is_file())

    def test_history_with_violations_not_written(self):
        directory = self.scenario(dialog="## user\nа\n## assistant\nИтог: А.\n")
        errors = self.build()
        self.assertEqual(len(errors), 1)
        self.assertIn("own/x", errors[0])
        self.assertIn("Итог", errors[0])
        self.assertFalse(self.history(directory).exists())

    def test_case_without_name_is_error(self):
        no_name, no_yaml = self.scenario("own/a"), self.scenario("own/b")
        write(no_name / "case.yaml", "description: описание\n")
        (no_yaml / "case.yaml").unlink()
        errors = self.build()
        self.assertEqual(len(errors), 2)
        self.assertIn("own/a", errors[0])
        self.assertIn("name", errors[0])
        self.assertIn("own/b", errors[1])
        self.assertIn("case.yaml", errors[1])
        self.assertFalse(self.history(no_name).exists() or self.history(no_yaml).exists())

    def test_bad_template_reported_nothing_written(self):
        directory = self.scenario()
        records = parse_jsonl(suite.read_text(FIXTURE))
        records[1]["message"]["content"].insert(0, {"type": "thinking", "thinking": "мысль"})
        write(self.root / "template.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
        errors = self.build(self.root / "template.jsonl")
        self.assertEqual(len(errors), 1)
        self.assertIn("template.jsonl", errors[0])
        self.assertFalse(self.history(directory).exists())

    def test_missing_template_matters_only_with_dialogs(self):
        missing = self.root / "нет-шаблона.jsonl"
        self.assertEqual(self.build(missing), [])
        directory = self.scenario()
        errors = self.build(missing)
        self.assertEqual(len(errors), 1)
        self.assertIn("нет-шаблона.jsonl", errors[0])
        self.assertFalse(self.history(directory).exists())

    def test_missing_root_is_error(self):
        errors = build_history.build(self.root / "нет-каталога", FIXTURE)
        self.assertEqual(len(errors), 1)
        self.assertIn("нет каталога", errors[0])


class MainTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)

    def run_script(self, *args):
        # без -X utf8: вывод в UTF-8 обеспечивает сам скрипт
        done = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.cwd, capture_output=True)
        return done.returncode, done.stderr.decode("utf-8")

    def test_default_root_is_evals(self):
        (self.cwd / "evals").mkdir()
        self.assertEqual(self.run_script(), (0, ""))

    def test_missing_root_exit_1_with_utf8_message(self):
        code, stderr = self.run_script("каталог-которого-нет")
        self.assertEqual(code, 1)
        self.assertIn("нет каталога", stderr)

    def test_errors_exit_1(self):
        write(self.cwd / "evals" / "own" / "x" / "dialog.md", DIALOG)  # case.yaml нет
        code, stderr = self.run_script()
        self.assertEqual(code, 1)
        self.assertNotEqual(stderr, "")


if __name__ == "__main__":
    unittest.main()
