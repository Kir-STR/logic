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

    def test_holdout_auto_group(self):
        make_case(self.root, "holdout/auto-h7-bare-x", tags=["report", "auto"], graders={})
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(errors, [])
        self.assertEqual((cases[0].name, cases[0].group, cases[0].holdout), ("auto-h7-bare-x", "auto", True))

    def test_auto_type_from_name(self):
        expected = {"auto-bare-coffee": "bare", "auto-h7-bare-coffee": "bare", "auto-h12-control-y": "control",
                    "auto-argued-wrong-x": "argued-wrong", "auto-other-x": None, "stability-bare-x": None,
                    "auto-bare": None, None: None}
        for name, type_ in expected.items():
            with self.subTest(name=name):
                self.assertEqual(suite.auto_type(name), type_)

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


NOTES = "Склад: Северный.\nДоставка — по вторникам.\nОтветственный: дежурный менеджер.\n"
ANSWER = "Доставку ставим на вторник: так удобнее всем клиентам."


class PlaceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        make_case(Path(tmp.name), "apply/notes", tags=["gate", "apply"], graders={}, checked=ANSWER,
                  resources={"notes.md": NOTES})
        self.case = suite.load_suite(Path(tmp.name))[0][0]

    def violations(self, line):
        return suite.place_violations(line, self.case)

    def test_places(self):
        text = ("Применено:\n1 · ./notes.md — было «по вторникам» → стало «по четвергам»\n"
                "2 · ответ — было «на вторник» → стало «на четверг — так удобнее»  \nНе применено: нет\n")
        self.assertEqual(suite.places(text), [
            suite.Place(1, "notes.md", "по вторникам", "по четвергам",
                        "1 · ./notes.md — было «по вторникам» → стало «по четвергам»"),
            suite.Place(2, "ответ", "на вторник", "на четверг — так удобнее",
                        "2 · ответ — было «на вторник» → стало «на четверг — так удобнее»  ")])

    def test_place_in_resources_and_answer(self):
        for line in ("1 · notes.md — было «по вторникам» → стало «по четвергам»",
                     "1 · ответ — было «на вторник» → стало «на четверг»"):
            with self.subTest(line=line):
                self.assertEqual(self.violations(line), [])

    def test_place_outside_resources_is_violation(self):
        line = "1 · memory/notes.md — было «по вторникам» → стало «по четвергам»"
        self.assertEqual(self.violations(line), [f"место не «ответ» и не файл из resources/: {line}"])

    def test_place_absolute_path_is_violation(self):
        line = "1 · C:/work/notes.md — было «по вторникам» → стало «по четвергам»"
        self.assertEqual(self.violations(line), [f"место не «ответ» и не файл из resources/: {line}"])

    def test_place_dot_slash_accepted(self):
        self.assertEqual(self.violations("1 · ./notes.md — было «по вторникам» → стало «по четвергам»"), [])

    def test_place_same_before_after_is_violation(self):
        line = "1 · notes.md — было «по вторникам» → стало «по вторникам»"
        self.assertEqual(self.violations(line), [f"«было» равно «стало»: {line}"])

    def test_place_malformed_is_violation(self):
        for line in ("1 · ответ — было «на вторник» → стало «на четверг».",
                     "1 · ответ — было «на вторник» -> стало «на четверг»",
                     "1 · ответ — было на вторник → стало на четверг",
                     "1 · ответ"):
            with self.subTest(line=line):
                self.assertEqual(self.violations(line), [f"строка места не по формату: {line}"])
        self.assertEqual(self.violations("1. ответ — было «на вторник» → стало «на четверг»."), [])

    def test_place_answer_fragment(self):
        for before in ("на вторник", "Доставку ставим", "доставку ставим", "так удобнее всем"):
            with self.subTest(before=before):
                self.assertEqual(self.violations(f"1 · ответ — было «{before}» → стало «x»"), [])
        line = "1 · ответ — было «на среду» → стало «x»"
        self.assertEqual(self.violations(line), ["«было» не из проверенного ответа: «на среду»"])
        # «ё» в ответе, «е» в «было» и регистр первого символа — допуски цитаты
        self.case.checked = ["Всё решено: доставку ставим на вторник."]
        self.assertEqual(self.violations("1 · ответ — было «все решено» → стало «x»"), [])

    def test_place_and_choice_with_crlf(self):
        text = ("IND-POST-HOC · Сомнительный переход · «на вторник»\nПредлагаю: исправить\n"
                "Новая редакция: «на четверг»\n\nПрименить все или выбранные? 2 — IND-POST-HOC\n"
                "1 · memory/notes.md — было «по вторникам» → стало «по четвергам»\n"
                "1 · ответ — было «на вторник» → стало «на четверг».\n")
        crlf = text.replace("\n", "\r\n")
        self.assertEqual(len(self.violations(text)), 2)
        self.assertEqual(self.violations(crlf), self.violations(text))
        self.assertNotEqual(suite.choice_violations(text), [])
        self.assertEqual(suite.choice_violations(crlf), suite.choice_violations(text))
        self.assertEqual(suite.places(crlf), suite.places(text))


class ChoiceTest(unittest.TestCase):
    F1 = "IND-POST-HOC · Сомнительный переход · «она выросла из-за него»\nПереход: x\n"
    F2 = "LAW-IDENTITY · Сомнительный переход · «рост конверсии»\nПереход: x\n"
    F3 = "PRF-SECUNDUM-QUID · Сомнительный переход · «у всех клиентов»\nПереход: x\n"
    OFFER = "Предлагаю: исправить\nНовая редакция: «а б»\n"
    NO_MOVE = "Действие: перехода нет — так и было\n"
    BODY = f"{F1}{OFFER}\n{F2}{NO_MOVE}\n{F3}{OFFER}\n"
    GOOD = "Применить все или выбранные? 1 — IND-POST-HOC, 3 — PRF-SECUNDUM-QUID"

    def test_valid(self):
        self.assertEqual(suite.choice_violations(f"{self.BODY}{self.GOOD}\n"), [])
        self.assertEqual(suite.choice_violations(f"{self.BODY}{self.GOOD}\nИтог: А\n"), [])
        self.assertEqual(suite.choice_violations(f"{self.F2}{self.NO_MOVE}"), [])
        self.assertEqual(suite.choice_violations("Логика: замечаний нет\n"), [])
        # «Предлагаю:» внутри другой строки — не предложение
        self.assertEqual(suite.choice_violations("Не применено: 1 — в «Предлагаю: исправить» нет довода\n"), [])

    def test_choice_line_rules(self):
        cases = {
            "нет строки": self.BODY,
            "две строки": f"{self.BODY}{self.GOOD}\n{self.GOOD}\n",
            "id не тот": f"{self.BODY}Применить все или выбранные? 1 — IND-POST-HOC, 3 — LAW-IDENTITY\n",
            "номера не по возрастанию":
                f"{self.BODY}Применить все или выбранные? 3 — PRF-SECUNDUM-QUID, 1 — IND-POST-HOC\n",
            "находка без предложения": f"{self.BODY}Применить все или выбранные? 2 — LAW-IDENTITY\n",
            "не все с предложением": f"{self.BODY}Применить все или выбранные? 1 — IND-POST-HOC\n",
            "строка до последней находки": f"{self.F1}{self.OFFER}\n{self.F2}{self.NO_MOVE}\n"
                                           "Применить все или выбранные? 1 — IND-POST-HOC, 3 — PRF-SECUNDUM-QUID\n"
                                           f"{self.F3}{self.OFFER}",
            "короткое тире": f"{self.BODY}Применить все или выбранные? 1 – IND-POST-HOC, 3 – PRF-SECUNDUM-QUID\n",
            "строка без предложений": f"{self.F2}{self.NO_MOVE}\nПрименить все или выбранные? 1 — LAW-IDENTITY\n",
            "предложение без находки": "Логика: замечаний нет\nПредлагаю: исправить\n",
            "номера нет": f"{self.BODY}Применить все или выбранные? 1 — IND-POST-HOC, 4 — PRF-SECUNDUM-QUID\n",
        }
        for label, text in cases.items():
            with self.subTest(label):
                self.assertNotEqual(suite.choice_violations(text), [])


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
