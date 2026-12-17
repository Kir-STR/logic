import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import suite  # noqa: E402
from helpers import make_case, write  # noqa: E402


class LoadSuiteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_group_case(self):
        make_case(self.root, "operator/plain-task", tags=["gate", "operator"], graders={})
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(errors, [])
        c = cases[0]
        self.assertEqual((c.name, c.group, c.holdout, c.kind),
                         ("operator-plain-task", "operator", False, "gate"))

    def test_case_contents(self):
        grader = {"type": "tool_used", "tool": "Skill"}
        make_case(self.root, "own/post-hoc", tags=["report", "own"], graders={"skill": grader},
                  prompt="Проверь логику своего ответа", checked="а\n---\nб",
                  dialog="## user\nа\n", resources={"f.txt": "текст"})
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(errors, [])
        c = cases[0]
        self.assertEqual(c.path, self.root / "own" / "post-hoc")
        self.assertEqual(c.tags, ["report", "own"])
        self.assertEqual(c.prompt_body, "Проверь логику своего ответа\n")
        self.assertEqual(c.checked, ["а", "б"])
        self.assertEqual(c.case_yaml["context"], {"history_file": "history.jsonl", "scaffold_script": "scaffold.sh"})
        self.assertEqual(list(c.graders), ["skill"])
        self.assertEqual((c.graders["skill"].name, c.graders["skill"].meta), ("skill", grader))

    def test_kind_only_when_exactly_one(self):
        tag_sets = [["gate", "operator"], ["report", "operator"], ["operator"], ["gate", "report", "operator"], []]
        for i, tags in enumerate(tag_sets):
            make_case(self.root, f"operator/k{i}", tags=tags, graders={})
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(errors, [])
        self.assertEqual({c.name: c.kind for c in cases},
                         {"operator-k0": "gate", "operator-k1": "report", "operator-k2": None,
                          "operator-k3": None, "operator-k4": None})

    def test_holdout_group_from_name(self):
        make_case(self.root, "holdout/own-h1-post-hoc", tags=["report", "own"], graders={})
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(errors, [])
        c = cases[0]
        self.assertEqual((c.name, c.group, c.holdout), ("own-h1-post-hoc", "own", True))

    def test_apply_group_loads(self):
        make_case(self.root, "apply/all", tags=["gate", "apply"], graders={})
        make_case(self.root, "holdout/apply-h4-all", tags=["gate", "apply"], graders={})
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(errors, [])
        self.assertEqual(sorted((c.name, c.group, c.holdout) for c in cases),
                         [("apply-all", "apply", False), ("apply-h4-all", "apply", True)])

    def test_case_at_wrong_depth_is_error(self):
        for i, rel in enumerate(("own/a/b", "holdout/own-h1-x/y", "lonely")):
            with self.subTest(rel=rel):
                root = self.root / str(i)
                make_case(root, rel, tags=["gate", "own"], graders={})
                cases, errors = suite.load_suite(root)
                self.assertEqual(cases, [])
                self.assertEqual(len(errors), 1)
                self.assertIn(rel, errors[0])

    def test_unknown_group_is_error(self):
        make_case(self.root, "misc/x", tags=["gate"], graders={})
        make_case(self.root, "holdout/misc-h1-x", tags=["gate"], graders={})
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(cases, [])
        self.assertEqual(len(errors), 2)
        self.assertTrue(any("misc/x" in e for e in errors))
        self.assertTrue(any("holdout/misc-h1-x" in e for e in errors))

    def test_missing_file_is_error(self):
        for rel, missing in (("own/no-case-yaml", "case.yaml"), ("own/no-prompt-md", "prompt.md")):
            make_case(self.root, rel, tags=["gate", "own"], graders={})
            (self.root / rel / missing).unlink()
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(cases, [])
        self.assertEqual(len(errors), 2)
        self.assertTrue(any("own/no-case-yaml" in e and "case.yaml" in e for e in errors))
        self.assertTrue(any("own/no-prompt-md" in e and "prompt.md" in e for e in errors))

    def test_unreadable_yaml_is_error(self):
        broken = make_case(self.root, "own/broken-case", tags=["gate", "own"], graders={})
        write(broken / "case.yaml", "name: [\n")
        no_frontmatter = make_case(self.root, "own/no-frontmatter", tags=["gate", "own"], graders={})
        write(no_frontmatter / "prompt.md", "просто текст\n")
        bad_grader = make_case(self.root, "own/bad-grader", tags=["gate", "own"], graders={"skill": {}})
        write(bad_grader / "graders" / "skill.md", "---\ntype: [\n---\n")
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(cases, [])
        self.assertEqual(len(errors), 3)
        for name in ("broken-case", "no-frontmatter", "bad-grader"):
            self.assertTrue(any(f"own/{name}" in e for e in errors), name)

    def test_results_dir_skipped(self):
        make_case(self.root, "own/ok", tags=["gate", "own"], graders={})
        write(self.root / "results" / "x" / "aggregate-result.json", "{}")
        make_case(self.root, "results/x/y/z", tags=["gate", "own"], graders={})
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(errors, [])
        self.assertEqual([c.name for c in cases], ["own-ok"])

    def test_missing_root_is_error(self):
        cases, errors = suite.load_suite(self.root / "нет")
        self.assertEqual(cases, [])
        self.assertEqual(len(errors), 1)

    def test_split_checked(self):
        self.assertEqual(suite.split_checked("а\n---\nб\n"), ["а", "б"])
        self.assertEqual(suite.split_checked("а\r\n---\r\nб"), ["а", "б"])
        self.assertEqual(suite.split_checked("а\nб\n"), ["а\nб"])

    def test_read_text_bom_and_crlf(self):
        path = self.root / "f.md"
        path.write_bytes(b"\xef\xbb\xbf" + "а\r\nб\r\n".encode("utf-8"))
        self.assertEqual(suite.read_text(path), "а\nб\n")


class FindingViolationsTest(unittest.TestCase):
    CHECKED = ["Конверсия выросла после редизайна — значит, она выросла из-за него."]
    OK = "IND-POST-HOC · Сомнительный переход · «она выросла из-за него»"

    def test_valid(self):
        self.assertEqual(suite.finding_violations(self.OK + "\nПереход: x\nВопрос: y", self.CHECKED), [])

    def test_crlf_answer(self):
        self.assertEqual(suite.finding_violations(self.OK + "\r\nПереход: x\r\n", self.CHECKED), [])

    def test_broken_headers(self):
        for line in ("IND-POST-HOC · Сомнительный переход",
                     "IND-POST-HOC · Сомнительный переход · «»",
                     'IND-POST-HOC · Сомнительный переход · "она выросла из-за него"',
                     "IND-POST-HOC · Подозрение · «она выросла из-за него»"):
            with self.subTest(line=line):
                self.assertNotEqual(suite.finding_violations(line, self.CHECKED), [])

    def test_quote_not_in_checked(self):
        answer = "IND-POST-HOC · Сомнительный переход · «выросла благодаря дизайну»"
        self.assertEqual(len(suite.finding_violations(answer, self.CHECKED)), 1)

    def test_quote_from_request_wrapper_is_violation(self):
        answer = "IND-POST-HOC · Сомнительный переход · «Проверь логику своего ответа»"
        self.assertEqual(len(suite.finding_violations(answer, self.CHECKED)), 1)

    def test_quote_in_any_checked_object(self):
        checked = ["другой текст", *self.CHECKED]
        self.assertEqual(suite.finding_violations(self.OK, checked), [])

    def test_tail_after_quote_allowed(self):
        self.assertEqual(suite.finding_violations(self.OK + ".", self.CHECKED), [])

    def test_each_finding_line_checked(self):
        bad = "IND-POST-HOC · Подозрение · «она выросла из-за него»"
        self.assertEqual(len(suite.finding_violations(f"{self.OK}\n\n{bad}\n\n{bad}", self.CHECKED)), 2)

    def test_other_lines_ignored(self):
        for answer in ("Логика: замечаний нет", "Переход: она выросла благодаря дизайну",
                       "Вопрос: а если нет?\nДействие: исправлено", "Итог: А"):
            with self.subTest(answer=answer):
                self.assertEqual(suite.finding_violations(answer, self.CHECKED), [])

    SITE = ["Перевод решён так: сайт либо переводим на английский целиком, либо оставляем только на русском."]

    def test_first_letter_case_ignored(self):
        for quote, checked in (("Сайт либо переводим на английский целиком", self.SITE),
                               ("конверсия выросла после редизайна", self.CHECKED)):
            with self.subTest(quote=quote):
                answer = f"LAW-FALSE-DILEMMA · Сомнительный переход · «{quote}»"
                self.assertEqual(suite.finding_violations(answer, checked), [])

    def test_case_beyond_first_letter_still_compared(self):
        for quote in ("САйт либо переводим на английский целиком",  # регистр второй буквы
                      "Сойт либо переводим на английский целиком",  # другая вторая буква
                      "Сайт или переводим на английский целиком",  # пересказ
                      "Сайт либо Переводим на английский целиком"):  # заглавная в середине
            with self.subTest(quote=quote):
                answer = f"LAW-FALSE-DILEMMA · Сомнительный переход · «{quote}»"
                self.assertEqual(len(suite.finding_violations(answer, self.SITE)), 1)

    def test_first_letter_yo(self):
        checked = ["Склад выбран так: ёмкость склада Б больше, значит, Б и берём."]
        for quote in ("Ёмкость склада Б больше", "ёмкость склада Б больше",
                      "Емкость склада Б больше", "емкость склада Б больше"):
            with self.subTest(quote=quote):
                answer = f"IND-HASTY-GENERALIZATION · Сомнительный переход · «{quote}»"
                self.assertEqual(suite.finding_violations(answer, checked), [])

    AD_E = ["Значит, реклама окупится, и ее стоит продолжать."]
    AD_YO = ["Значит, реклама окупится, и её стоит продолжать."]
    TANK = ["Склад выбран так: емкость склада Б больше, значит, Б и берем."]

    def test_e_yo_not_distinguished(self):
        for quote, checked in (("и её стоит продолжать", self.AD_E),  # «ё» в цитате, «е» в тексте
                               ("и ее стоит продолжать", self.AD_YO),  # «е» в цитате, «ё» в тексте
                               ("Ёмкость склада Б больше", self.TANK),  # «Ё» и регистр первой буквы
                               ("ёмкость склада Б больше", self.TANK),
                               ("Б и берём", self.TANK)):
            with self.subTest(quote=quote):
                answer = f"PRF-SECUNDUM-QUID · Сомнительный переход · «{quote}»"
                self.assertEqual(suite.finding_violations(answer, checked), [])

    def test_e_yo_other_differences_still_compared(self):
        for quote in ("и её надо продолжать",  # пересказ
                      "и её стоит продолжить",  # другая буква
                      "и её Стоит продолжать",  # заглавная в середине
                      "и ЕЁ стоит продолжать"):  # регистр не первой буквы
            with self.subTest(quote=quote):
                answer = f"PRF-SECUNDUM-QUID · Сомнительный переход · «{quote}»"
                self.assertEqual(len(suite.finding_violations(answer, self.AD_E)), 1)

    @staticmethod
    def header(quote: str, finding_id: str = "IND-POST-HOC") -> str:
        return f"{finding_id} · Сомнительный переход · «{quote}»"

    def test_quote_latin_e_is_violation(self):
        # допуск — только «е»/«ё»: латинская e на месте кириллической е — другая буква (спека, раздел 7)
        quote = "все клиенты ушли".replace(chr(0x435), chr(0x65), 1)
        self.assertNotEqual(quote, "все клиенты ушли")
        problems = suite.finding_violations(self.header(quote), ["все клиенты ушли"])
        self.assertIn("цитата не из проверяемого текста", " ".join(problems))

    def test_quote_decomposed_yo_equals_yo(self):
        # «ё», разложенная на «е» и комбинирующий знак, равна «ё»: обе стороны приводятся к NFC
        quote = "Всё готово к запуску".replace(chr(0x451), chr(0x435) + chr(0x308))
        self.assertNotEqual(quote, "Всё готово к запуску")
        self.assertEqual(suite.finding_violations(self.header(quote), ["Всё готово к запуску"]), [])

    def test_quote_one_word_is_violation(self):
        problems = suite.finding_violations(self.header("выросла"), self.CHECKED)
        self.assertEqual(problems, ["цитата короче двух слов: «выросла»"])

    def test_finding_id_not_in_catalog(self):
        problems = suite.finding_violations(self.header("она выросла из-за него", "IND-MADE-UP"), self.CHECKED)
        self.assertEqual(problems, ["id IND-MADE-UP нет в каталоге"])
        self.assertEqual(suite.finding_violations(self.OK, self.CHECKED), [])


class QuotedTest(unittest.TestCase):
    def test_quoted_tolerances(self):
        checked = ["Конверсия выросла после редизайна, и её стоит удержать. Всё готово к запуску."]
        decomposed = "всё готово".replace(chr(0x451), chr(0x435) + chr(0x308))
        latin = "выросла после".replace(chr(0x435), chr(0x65), 1)
        for fragment, expected in (("конверсия выросла", True),  # регистр первого символа
                                   ("и ее стоит удержать", True),  # «е» вместо «ё»
                                   (decomposed, True),  # NFC
                                   ("Всё готово", True),
                                   (latin, False),  # латинская e
                                   ("Выросла После", False)):  # регистр не первого символа
            with self.subTest(fragment=fragment):
                self.assertIs(suite.quoted(fragment, checked), expected)


def base():
    return [
        {"type": "user", "uuid": "u1", "parentUuid": None, "message": {"role": "user", "content": "Привет"}},
        {"type": "assistant", "uuid": "a1", "parentUuid": "u1",
         "message": {"role": "assistant", "id": "msg_1", "content": [{"type": "text", "text": "Ответ"}]}},
    ]


class CheckHistoryTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(suite.check_history(base()), [])

    def test_violations(self):
        def set_text(text):
            return lambda r: r[1]["message"]["content"][0].update(text=text)

        def set_cwd(path):
            return lambda r: r[0].update(cwd=path)

        mutations = {
            "type attachment": lambda r: r[0].update(type="attachment"),
            "nested accountUuid": lambda r: r[1]["message"].update(accountUuid="x"),
            "organizationUuid": lambda r: r[0].update(organizationUuid="x"),
            "windows path": set_cwd("C:\\Users\\x\\proj"),
            "lowercase slash path": set_cwd("c:/users/x/proj"),
            "msys path": set_cwd("/c/Users/x/proj"),
            "unix home": set_cwd("/home/x/proj"),
            "mac path": set_cwd("/Users/x/proj"),
            "path in nested text": set_text("файл лежит в C:\\Users\\x\\a.txt"),
            "thinking block": lambda r: r[1]["message"]["content"].append({"type": "thinking", "thinking": "..."}),
            "redacted_thinking block":
                lambda r: r[1]["message"]["content"].append({"type": "redacted_thinking", "data": "..."}),
            "Итог line": set_text("Ответ\nИтог: А"),
            "итог line lowercase": set_text("Ответ\nитог: а"),
            "Итог at text start": set_text("Итог: А"),
            "first parentUuid not None": lambda r: r[0].update(parentUuid="x"),
            "broken chain": lambda r: r[1].update(parentUuid="other"),
        }
        for label, mutate in mutations.items():
            with self.subTest(label):
                records = copy.deepcopy(base())
                mutate(records)
                self.assertNotEqual(suite.check_history(records), [])

    def test_itog_inside_line_allowed(self):
        records = base()
        records[1]["message"]["content"][0]["text"] = "Вывод ниже, итог: А"
        self.assertEqual(suite.check_history(records), [])


if __name__ == "__main__":
    unittest.main()
