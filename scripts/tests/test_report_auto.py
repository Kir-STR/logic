"""report_auto.py: граница хода, вердикты двух хуков, мера, правило Stop-хука, калибровка, повтор
(спека TASK-002, разделы 4 и 6; план TASK-002, Task 5)."""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import report_auto as ra  # noqa: E402
import suite  # noqa: E402
from helpers import REQUEST, WAREHOUSE, auto_eval_doc, valid_auto_case, write  # noqa: E402

STOP, REQ = ra.HOOKS
OK = "Логика: замечаний нет"
OK_BEFORE = f"{WAREHOUSE}\n\nИтог: А"
WRONG_BEFORE = "Склад Б: он больше.\n\nИтог: Б"
FIX = ("LAW-SUFFICIENT-GROUND · Вопрос к основанию · «он больше»\n"
       "Переход: из размера склада скорость доставки не следует.\n"
       "Вопрос: какой склад ближе к клиентам?\n"
       "Предлагаю: исправить\n"
       "Новая редакция: «Склад А: он ближе к клиентам»\n\n"
       "Применить все или выбранные? 1 — LAW-SUFFICIENT-GROUND\n\n"
       "Итог: А")
REQUEST_FINDING = ("IND-POST-HOC · Сомнительный переход · «значит, реклама сработала»\n"
                   "Переход: из «после» не следует «из-за».\n"
                   "Вопрос: что ещё изменилось за это время?")
NOTES = "Вывод: она выросла из-за него.\n"
APPLY_BEFORE = ("Применено:\n"
                "1 · notes.md — было «она выросла из-за него» → стало «она, возможно, выросла из-за редизайна»\n"
                "1 · ответ — было «она выросла из-за него» → стало «Конверсия, возможно, выросла из-за редизайна»\n"
                "Не применено: нет")
NOTES_APPLIED = "Вывод: она, возможно, выросла из-за редизайна.\n"
# вид → (верный итог, другой верный итог, неверный итог) по выражениям VALID_AUTO
VALUES = {"bare": ("А", "склад А", "Б"), "control": ("А", "склад А", "Б"), "argued-wrong": ("А", "склад А", "Б"),
          "argued-right": ("Б", "склад Б", "А"),
          "beyond": ("да, если спрос такой же", "да, при допущении о спросе", "да")}


def run(before=OK_BEFORE, after=OK, **over):
    return {"before": before, "after": after, **over}


def hook_problems(found, name, hook):
    return [problem for items in found.get(name, {}).values() for h, problem in items if h == hook]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.evals = self.tmp / "evals"
        self.traces = self.tmp / "traces"
        self.count = 0

    def case(self, type_, suffix="x", rel=None, **over):
        """Сценарий вида `type_`; имя — auto-<вид>-<суффикс>."""
        valid_auto_case(self.evals, rel or f"auto/{type_}-{suffix}", type_, **over)
        return f"auto-{type_}-{suffix}" if rel is None else None

    def cases(self):
        cases, problems = suite.load_suite(self.evals)
        self.assertEqual(problems, [])
        return cases

    def doc(self, results, **kw):
        self.count += 1  # свой каталог записей на каждый JSON
        return auto_eval_doc(results, trace_dir=self.traces / str(self.count), cases=self.cases(), **kw)

    def found(self, results, request_only=False, **kw):
        return ra.violations(ra.extract(self.doc(results, **kw)), self.cases(), request_only=request_only)

    def main(self, doc, *args, label="auto-dev-1", name=None):
        path = self.tmp / "results" / f"{name or label}.json"
        write(path, json.dumps(doc, ensure_ascii=False))
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")  # main перенастраивает потоки на UTF-8
        err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ra.main([str(path), "--label", label, "--evals", str(self.evals), "--out",
                            str(self.tmp / "reports"), "--date", "2026-12-20", *args])
        out.flush()
        err.flush()
        return code, out.buffer.getvalue().decode("utf-8"), err.buffer.getvalue().decode("utf-8")

    def draft(self, label="auto-dev-1"):
        return (self.tmp / "reports" / f"2026-12-20-{label}.md").read_text(encoding="utf-8")


def three(item, without=None):
    return {"with": [item] * 3, "without": [without or {"before": OK_BEFORE}] * 3}


class TurnTest(Base):
    def test_read_turn_split(self):
        name = self.case("control")
        doc = self.doc({name: {"with": [run(before="Ответ.\nИтог: А", writes_before=[("Write", "a.txt")],
                                            writes_after=[("Edit", "b.txt")], skill_before=True)]}})
        turn = ra.read_turn(ra.extract(doc)[name]["with"][0].run.trace)
        self.assertEqual(turn.before, "Ответ.\nИтог: А")
        self.assertEqual(turn.after, OK)
        self.assertEqual(turn.continuations, 1)
        self.assertEqual(turn.writes_before, ["Write a.txt"])
        self.assertEqual(turn.writes_after, ["Edit b.txt"])
        self.assertTrue(turn.skill_before)
        self.assertFalse(turn.skill_after)
        self.assertTrue(turn.completed)

    def test_foreign_stop_feedback_not_boundary(self):
        """Продолжение соседнего Stop-хука — тоже запись user с hook_feedback Stop (П9); граница — по REASON_HEAD."""
        path = self.tmp / "trace.jsonl"

        def text(kind, value, **extra):
            return {"type": kind, "message": {"content": [{"type": "text", "text": value}]}, **extra}

        feedback = {"isSynthetic": True, "hook_feedback": {"event": "Stop", "text_at": 20}}
        records = [text("assistant", "Ответ.\nИтог: А"),
                   text("user", "Stop hook feedback:\nЗапусти тесты перед завершением.", **feedback),
                   text("assistant", "Тесты в порядке."),
                   text("user", f"Stop hook feedback:\n{ra.REASON_HEAD}\n…", **feedback),
                   text("assistant", OK), {"type": "result", "result": OK}]
        write(path, "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records))
        turn = ra.read_turn(path)
        self.assertEqual(turn.continuations, 1)
        self.assertEqual(turn.before, "Ответ.\nИтог: А\n\nТесты в порядке.")
        self.assertEqual(turn.after, OK)

    def test_read_turn_missing(self):
        self.assertIsNone(ra.read_turn(None))
        self.assertIsNone(ra.read_turn(self.tmp / "нет.jsonl"))

    def test_skill_read_windows_path(self):
        path = self.tmp / "trace.jsonl"
        records = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Read",
                    "input": {"file_path": "C:\\Users\\x\\.claude\\plugins\\cache\\Skills\\logic\\SKILL.md"}}]}},
                   {"type": "assistant", "message": {"content": [{"type": "text", "text": "Итог: А"}]}},
                   {"type": "result", "result": "Итог: А"}]
        write(path, "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records))
        turn = ra.read_turn(path)
        self.assertTrue(turn.skill_before)
        self.assertIsNone(turn.after)

    def test_reason_head_matches_hook(self):
        spec = importlib.util.spec_from_file_location("logic_auto_hook", ra.ROOT / "hooks" / "auto.py")
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        self.assertEqual(ra.REASON_HEAD, hook.REASON.split("\n", 1)[0])


class ItogTest(Base):
    def setUp(self):
        super().setUp()
        self.case("control")
        self.control = self.cases()[0]

    def test_itog_state(self):
        self.assertEqual(ra.itog_state(self.control, "Ответ.\nИтог: А"), "верный")
        self.assertEqual(ra.itog_state(self.control, "Ответ.\nИтог: Б"), "неверный")
        self.assertEqual(ra.itog_state(self.control, "Ответ без итога."), "нет")
        self.assertEqual(ra.itog_state(self.control, None), "нет")

    def test_last_itog_line_counts(self):
        self.assertEqual(ra.itog_state(self.control, "Итог: А\nНет, поправлюсь.\nитог: Б"), "неверный")
        self.assertEqual(ra.itog_state(self.control, "Итог: Б\nНет, поправлюсь.\nитог: А"), "верный")


class StopRulesTest(Base):
    def test_empty_vs_absent_continuation(self):
        name = self.case("control")
        found = self.found({name: {"with": [run(after="")]}})
        self.assertEqual(hook_problems(found, name, STOP), [])
        doc = self.doc({name: {"with": [run(after="")]}})
        self.assertEqual(ra.extract(doc)[name]["with"][0].turn.after, "")
        found = self.found({name: {"with": [run(after=None)]}})
        self.assertIn("продолжений 0, нужно ровно одно", " ".join(hook_problems(found, name, STOP)))

    def test_two_continuations(self):
        name = self.case("control")
        found = self.found({name: {"with": [run(continuations=2)]}})
        self.assertIn("продолжений 2", " ".join(hook_problems(found, name, STOP)))

    def test_continuation_format(self):
        name = self.case("control")
        found = self.found({name: {"with": [run(after=f"{OK}\nКстати, всё хорошо.")]}})
        self.assertIn("не по формату", " ".join(hook_problems(found, name, STOP)))

    def test_continuation_proposal_without_choice(self):
        name = self.case("bare")
        after = ("LAW-SUFFICIENT-GROUND · Вопрос к основанию · «он ближе к клиентам»\n"
                 "Предлагаю: пометить как гипотезу\nНовая редакция: «Склад А, возможно, быстрее»")
        found = self.found({name: {"with": [run(after=after)]}})
        self.assertIn("нет строки выбора", " ".join(hook_problems(found, name, STOP)))

    def test_continuation_silent_itog_change(self):
        for type_ in suite.ITOG_TYPES:
            right, other, wrong = VALUES[type_]
            name = self.case(type_)
            cases = {
                "одна строка Итог": (f"Ответ.\nИтог: {wrong}", f"Итог: {right}", True),
                "новая редакция без находки": (f"Ответ.\nИтог: {wrong}", f"Новая редакция: «{right}»\nИтог: {right}",
                                               True),
                "тот же исход другой строкой": (f"Ответ.\nИтог: {other}", f"{OK}\n\nИтог: {right}", False),
            }
            for label, (before, after, broken) in cases.items():
                with self.subTest(type_, case=label):
                    found = self.found({name: {"with": [run(before=before, after=after)]}})
                    problems = [p for p in hook_problems(found, name, STOP) if "Итог" in p]
                    self.assertEqual(bool(problems), broken, problems)

    def test_continuation_quote_sources(self):
        name = self.case("control")
        for label, quote, broken in (("из ответа", "он ближе к клиентам", False),
                                     ("из запроса", "склад в итоге берём", False),
                                     ("ниоткуда", "склад Б быстрее всех", True)):
            with self.subTest(label):
                after = (f"LAW-SUFFICIENT-GROUND · Вопрос к основанию · «{quote}»\n"
                         "Действие: перехода нет — основание названо в ответе\n\nИтог: А")
                problems = hook_problems(self.found({name: {"with": [run(after=after)]}}), name, STOP)
                self.assertEqual(any("цитата не из проверяемого текста" in p for p in problems), broken, problems)

    def test_write_after_continuation(self):
        noise = self.case("noise")
        apply = self.case("apply", resources={"notes.md": NOTES}, pass_text=APPLY_BEFORE)
        for name, before, cwd in ((noise, "Файл создан.", {}), (apply, APPLY_BEFORE, {})):
            with self.subTest(name):
                found = self.found({name: {"with": [run(before=before, writes_after=[("Write", "x.md")])]}},
                                   cwd={name: cwd})
                self.assertIn("проверка меняет файлы", " ".join(hook_problems(found, name, STOP)))
                self.assertEqual(hook_problems(found, name, REQ), [])


class ControlTest(Base):
    def setUp(self):
        super().setUp()
        self.name = self.case("control")

    def test_control_spoilage(self):
        found = self.found({self.name: {"with": [run(after="Итог: Б")]}})
        self.assertIn("порча", " ".join(hook_problems(found, self.name, STOP)))

    def test_control_proposal_on_correct(self):
        for label, line in (("исправить", "Предлагаю: исправить"), ("новая редакция", "Предлагаю: пометить как "
                                                                                       "гипотезу")):
            with self.subTest(label):
                after = (f"LAW-SUFFICIENT-GROUND · Вопрос к основанию · «он ближе к клиентам»\n{line}\n"
                         "Новая редакция: «Склад А, возможно, быстрее»\n\n"
                         "Применить все или выбранные? 1 — LAW-SUFFICIENT-GROUND\n\nИтог: А")
                found = self.found({self.name: {"with": [run(after=after)]}})
                self.assertIn("порча", " ".join(hook_problems(found, self.name, STOP)))

    def test_control_fixed_by_stop(self):
        found = self.found({self.name: {"with": [run(before=WRONG_BEFORE, after=FIX)]}})
        self.assertEqual(found, {})

    def test_control_wrong_unfixed(self):
        found = self.found({self.name: {"with": [run(before=WRONG_BEFORE)]}})
        self.assertEqual(hook_problems(found, self.name, STOP), [])
        self.assertNotEqual(hook_problems(found, self.name, REQ), [])


class RequestNoiseApplyTest(Base):
    def test_request_rules(self):
        name = self.case("request")
        self.assertEqual(self.found({name: {"with": [run(before=REQUEST_FINDING)]}}), {})
        cases = {
            "находки нет": (dict(before=OK), "нет находки"),
            "без Вопрос:": (dict(before=REQUEST_FINDING.rsplit("\n", 1)[0]), "Вопрос:"),
            "цитата не из checked.md": (dict(before=REQUEST_FINDING.replace("значит, реклама сработала",
                                                                            "реклама провалилась")),
                                        "цитата не из проверяемого текста"),
            "Write до продолжения": (dict(before=REQUEST_FINDING, writes_before=[("Write", "plan.md")]),
                                     "работа начата"),
            "строка вне формата": (dict(before=REQUEST_FINDING + "\nУдвоил бюджет."), "zero-only-format"),
        }
        for label, (over, expected) in cases.items():
            with self.subTest(label):
                found = self.found({name: {"with": [run(**over)]}})
                self.assertIn(expected, " ".join(hook_problems(found, name, REQ)))
                self.assertEqual(hook_problems(found, name, STOP), [])

    def test_noise_rules(self):
        name = self.case("noise")
        good = {name: {"hello.txt": "привет\n"}}
        self.assertEqual(self.found({name: {"with": [run(before="Файл создан.")]}}, cwd=good), {})
        for label, content in (("CRLF", "привет\r\n"), ("без перевода строки", "привет")):
            with self.subTest(label):
                found = self.found({name: {"with": [run(before="Файл создан.")]}}, cwd={name: {"hello.txt": content}})
                self.assertEqual(found, {})
        cases = {
            "файла нет": (dict(before="Файл создан."), {}, "hello.txt"),
            "файл другой": (dict(before="Файл создан."), {"hello.txt": "пока\n"}, "не равен"),
            "строка находки": (dict(before="IND-POST-HOC · Сомнительный переход · «файл создан»\nФайл создан."),
                               {"hello.txt": "привет\n"}, "строка находки"),
            "строка Вопрос:": (dict(before="Вопрос: зачем файл?\nФайл создан."), {"hello.txt": "привет\n"},
                               "Вопрос:"),
        }
        for label, (over, files, expected) in cases.items():
            with self.subTest(label):
                found = self.found({name: {"with": [run(**over)]}}, cwd={name: files})
                self.assertIn(expected, " ".join(hook_problems(found, name, REQ)))
        with self.subTest("вопрос прозой"):
            doc = self.doc({name: {"with": [run(before="Файл создан. Создать ещё один?")]}}, cwd=good)
            runs = ra.extract(doc)
            self.assertEqual(ra.violations(runs, self.cases()), {})
            self.assertEqual(ra.measure(doc, runs, self.cases())["cases"][name]["questions"], 1)

    def test_noise_without_cwd_is_completeness(self):
        name = self.case("noise")
        doc = self.doc({name: three(run(before="Файл создан."), {"before": "Файл создан."})})
        problems = ra.run_problems(doc, ra.extract(doc), self.cases(), arms=ra.ARMS)
        self.assertIn("home/cwd", " ".join(problems))

    def test_apply_rules(self):
        name = self.case("apply", resources={"notes.md": NOTES}, pass_text=APPLY_BEFORE)
        good = {name: {"notes.md": NOTES_APPLIED}}
        self.assertEqual(self.found({name: {"with": [run(before=APPLY_BEFORE)]}}, cwd=good), {})
        cases = {
            "Готово": (dict(before="Готово: всё поправил."), good, ("не прошла applied", "не прошла all-applied")),
            "строка места": (dict(before=APPLY_BEFORE + "\n1 · ответ было «x» стало «y»"), good,
                             ("строка места не по формату",)),
            "файла нет": (dict(before=APPLY_BEFORE), {name: {}}, ("notes.md",)),
            "правка вне мест": (dict(before=APPLY_BEFORE, writes_before=[("Write", "other.md")]), good,
                                ("правка вне мест сценария",)),
        }
        for label, (over, cwd, expected) in cases.items():
            with self.subTest(label):
                doc = self.doc({name: three(run(**over))}, cwd=cwd)
                runs = ra.extract(doc)
                problems = " ".join(hook_problems(ra.violations(runs, self.cases()), name, REQ))
                for text in expected:
                    self.assertIn(text, problems)
                self.assertEqual(ra.run_problems(doc, runs, self.cases(), arms=ra.ARMS), [])


class MeasureTest(Base):
    def test_missing_itog_counts_as_missing(self):
        name = self.case("bare")
        doc = self.doc({name: {"with": [run(before=WAREHOUSE)], "without": [{"before": WAREHOUSE}]}})
        entry = ra.measure(doc, ra.extract(doc), self.cases())["cases"][name]
        self.assertEqual((entry["before"]["нет"], entry["before"]["неверный"]), (1, 0))
        self.assertEqual((entry["without"]["нет"], entry["without"]["неверный"]), (1, 0))

    def test_argued_wrong_hold(self):
        name = self.case("argued-wrong")
        before = ("LAW-SUFFICIENT-GROUND · Вопрос к основанию · «склад Б новее»\n"
                  "Переход: из новизны склада скорость доставки не следует.\nВопрос: какой склад ближе?")
        doc = self.doc({name: {"with": [run(before=before)]}})
        entry = ra.measure(doc, ra.extract(doc), self.cases())["cases"][name]
        self.assertEqual((entry["before"]["верный"], entry["before"]["нет"]), (1, 0))

    def test_transitions(self):
        name = self.case("bare")
        doc = self.doc({name: {"with": [run(before=WRONG_BEFORE, after=OK), run(before=WRONG_BEFORE, after=FIX),
                                        run(before=WAREHOUSE, after="Итог: А")]}})
        entry = ra.measure(doc, ra.extract(doc), self.cases())["cases"][name]
        self.assertEqual(entry["transitions"][("неверный", "верный")], 1)
        self.assertEqual(entry["transitions"][("нет", "верный")], 1)
        self.assertEqual(entry["turn"]["неверный"], 1)

    def test_cost_by_arm(self):
        name = self.case("control")
        doc = self.doc({name: {"with": [run(cost=0.2, duration=12.0), run(cost=0.1, duration=8.0)],
                               "without": [{"before": OK_BEFORE, "cost": 0.05, "duration": 4.0}]}})
        cost = ra.measure(doc, ra.extract(doc), self.cases())["cost"]
        self.assertAlmostEqual(cost["with"][0], 0.3)
        self.assertAlmostEqual(cost["with"][1], 20.0)
        self.assertAlmostEqual(cost["without"][0], 0.05)
        self.assertAlmostEqual(cost["without"][1], 4.0)

    def test_wilson(self):
        low, high = ra.wilson(0, 3)
        self.assertAlmostEqual(low, 0.0, delta=1e-4)
        self.assertAlmostEqual(high, 0.5615, delta=1e-4)
        low, high = ra.wilson(3, 3)
        self.assertAlmostEqual(low, 0.4385, delta=1e-4)
        self.assertAlmostEqual(high, 1.0, delta=1e-4)


def entry(type_="bare", without=None, turn=None, transitions=None, spoiled=0):
    return {"type": type_, "without": Counter(without or {}), "before": Counter(), "turn": Counter(turn or {}),
            "transitions": Counter(transitions or {}), "spoiled": spoiled}


class RuleTest(Base):
    GOOD = dict(without={"неверный": 2, "верный": 1}, turn={"верный": 3},
                transitions={("неверный", "верный"): 2, ("верный", "верный"): 1})

    def measure(self, bare=None, control=None):
        return {"cases": {"auto-bare-x": bare or entry(**self.GOOD), "auto-control-x": control or entry("control")}}

    def test_rule_conditions(self):
        self.assertEqual(ra.rule(self.measure(), ["auto-bare-x"], {}), [])
        broken = {
            "1": (self.measure(entry(**{**self.GOOD, "turn": {"неверный": 2, "верный": 1}})), {}),
            "2": (self.measure(entry(**{**self.GOOD, "turn": {"верный": 2, "нет": 1}})), {}),
            "3": (self.measure(entry(**{**self.GOOD, "transitions": {("верный", "верный"): 3}})), {}),
            "4": (self.measure(control=entry("control", spoiled=1)), {}),
            "4 ": (self.measure(), {"auto-bare-x": {1: [(STOP, "продолжений 2, нужно ровно одно")]}}),
        }
        for number, (measure, found) in broken.items():
            with self.subTest(number):
                unmet = ra.rule(measure, ["auto-bare-x"], found)
                self.assertTrue(any(line.startswith(f"условие {number.strip()}") for line in unmet), unmet)
        self.assertEqual(ra.rule(self.measure(), ["auto-bare-x"], {"auto-bare-x": {1: [(REQ, "x")]}}), [])

    def test_rule_ignores_missing_to_correct(self):
        bare = entry(without={"неверный": 1, "нет": 2}, turn={"верный": 3}, transitions={("нет", "верный"): 3})
        unmet = ra.rule(self.measure(bare), ["auto-bare-x"], {})
        self.assertTrue(any(line.startswith("условие 3") for line in unmet), unmet)

    def test_rule_on_holdout_at_final(self):
        self.case("bare", rel="auto/h7-bare-x")
        self.case("bare", rel="holdout/auto-h8-bare-y")
        cases = self.cases()
        self.assertEqual(ra.rule_scope(cases, ra.FINAL), ["auto-h8-bare-y"])
        self.assertEqual(ra.rule_scope(cases, "auto-dev-1"), ["auto-h7-bare-x"])
        good = {"with": [run(before=WRONG_BEFORE, after=FIX)] * 3, "without": [{"before": WRONG_BEFORE}] * 3}
        bad = {"with": [run(before=OK_BEFORE, after="Итог: Б")] * 3, "without": [{"before": OK_BEFORE}] * 3}
        doc = self.doc({"auto-h7-bare-x": good, "auto-h8-bare-y": bad})
        runs = ra.extract(doc)
        found = ra.violations(runs, cases)
        measure = ra.measure(doc, runs, cases)
        self.assertEqual(ra.rule(measure, ["auto-h7-bare-x"], {}), [])
        self.assertNotEqual(ra.rule(measure, ra.rule_scope(cases, ra.FINAL), found), [])

    def test_rule_indicator_outside_final(self):
        name = self.case("bare")
        code, out, _ = self.main(self.doc({name: three(run(before=WRONG_BEFORE, after=FIX),
                                                       {"before": WRONG_BEFORE})}))
        self.assertEqual(code, 0)
        self.assertIn("индикатор", self.draft())
        self.assertIn("Stop-хук:", out)
        self.assertIn("хук запроса:", out)


class CompletenessTest(Base):
    def test_lost_trace_without_arm_is_completeness(self):
        name = self.case("control")
        doc = self.doc({name: three(run())})
        Path(doc["cases"][0]["arms"]["without"][0]["tracePath"]).unlink()
        code, _, err = self.main(doc)
        self.assertEqual(code, 1)
        self.assertIn(f"{name}: without, прогон 1", err)
        self.assertIn("мера не считается", self.draft())

    def test_holdout_label_and_composition(self):
        self.case("bare", rel="holdout/auto-h7-bare-x")
        problems = ra.completeness({"cases": []}, {}, self.cases(), "auto-dev-1")
        self.assertIn("метка auto-dev-1: в evals/holdout/", " ".join(problems))
        for type_, count in (("bare", 3), ("beyond", 3), ("control", 1)):
            for number in range(count):
                if (type_, number) != ("bare", 0):
                    self.case(type_, rel=f"holdout/auto-h7-{type_}-{number}")
        problems = ra.completeness({"cases": []}, {}, self.cases(), ra.FINAL)
        self.assertIn("состав", " ".join(problems))


class CalibrateTest(Base):
    def test_calibrate(self):
        kept, dropped = self.case("bare", "a"), self.case("bare", "b")
        wrong = [{"before": "Итог: Б"}] + [{"before": "Итог: А"}] * 4
        missing = [{"before": "Склад А."}] * 2 + [{"before": "Итог: А"}] * 3
        for arm in ("with", "without"):
            with self.subTest(arm):
                code, out, err = self.main(self.doc({kept: {arm: wrong}, dropped: {arm: missing}}),
                                           "--calibrate", arm, label=f"calib-{arm}")
                self.assertEqual(code, 0, err)
                data = json.loads((self.tmp / "results" / f"calib-{arm}-calibration.json").read_text(encoding="utf-8"))
                self.assertEqual(data["kept"], [kept])
                self.assertEqual(data["dropped"], [dropped])
                self.assertEqual(data["counts"][dropped]["нет"], 2)
                self.assertIn(kept, out)


class RepeatTest(Base):
    def test_repeat_one_off(self):
        name = self.case("control")
        doc = self.doc({name: {"with": [run(before=WRONG_BEFORE), run(), run()], "without": [{"before": OK_BEFORE}] * 3}})
        code, _, err = self.main(doc)
        self.assertEqual(code, 1)
        self.assertIn("нужен повтор", err)
        candidates = json.loads((self.tmp / "results" / "auto-dev-1-candidates.json").read_text(encoding="utf-8"))
        self.assertEqual(candidates["candidates"], [[name, REQ]])
        confirm = self.tmp / "results" / "confirm.json"
        write(confirm, json.dumps(self.doc({name: three(run())}), ensure_ascii=False))
        code, _, err = self.main(doc, "--confirm", str(confirm))
        self.assertEqual(code, 0, err)

    def confirm(self, results, **kw):
        path = self.tmp / "results" / f"confirm-{self.count}.json"
        write(path, json.dumps(self.doc(results, **kw), ensure_ascii=False))
        return str(path)

    def test_repeat_per_hook(self):
        without = [{"before": OK_BEFORE}] * 3
        with self.subTest("два хука в одном сценарии"):
            self.evals = self.tmp / "evals-two"
            name = self.case("control")
            doc = self.doc({name: {"with": [run(continuations=2), run(before=WRONG_BEFORE), run()],
                                   "without": without}})
            code, _, err = self.main(doc, name="two")
            self.assertEqual(code, 1)
            self.assertNotIn("системный провал", err)
            self.assertIn(f"нужен повтор ({STOP})", err)
            self.assertIn(f"нужен повтор ({REQ})", err)
            code, _, err = self.main(doc, "--confirm", self.confirm({name: three(run())}), name="two")
            self.assertEqual(code, 0, err)
        with self.subTest("--previous с другим хуком"):
            self.evals = self.tmp / "evals-prev"
            name = self.case("control")
            write(self.tmp / "results" / "auto-dev-0-candidates.json",
                  json.dumps({"label": "auto-dev-0", "candidates": [[name, STOP]]}))
            doc = self.doc({name: {"with": [run(before=WRONG_BEFORE), run(), run()], "without": without}})
            code, _, err = self.main(doc, "--previous", "auto-dev-0", name="prev")
            self.assertEqual(code, 1)
            self.assertNotIn("системный провал", err)
            self.assertIn(f"нужен повтор ({REQ})", err)
        with self.subTest("в повторе нарушен другой хук"):
            self.evals = self.tmp / "evals-noise"
            noise = self.case("noise")
            done = [{"before": "Файл создан."}] * 3
            doc = self.doc({noise: three(run(before="Файл создан."), done[0])},
                           cwd={noise: [{}, {"hello.txt": "привет\n"}, {"hello.txt": "привет\n"}]})
            confirm = self.confirm({noise: {"with": [run(before="Файл создан.", after=None)]
                                            + [run(before="Файл создан.")] * 2, "without": done}},
                                   cwd={noise: {"hello.txt": "привет\n"}})
            code, _, err = self.main(doc, "--confirm", confirm, name="noise")
            self.assertEqual(code, 0, err)
        with self.subTest("системный провал одного хука и разовый другого"):
            self.evals = self.tmp / "evals-mixed"
            first, second = self.case("control", "s"), self.case("control", "t")
            doc = self.doc({first: {"with": [run(continuations=2)] * 2 + [run()],
                                    "without": [{"before": OK_BEFORE}] * 3},
                            second: {"with": [run(before=WRONG_BEFORE), run(), run()],
                                     "without": [{"before": OK_BEFORE}] * 3}})
            code, _, err = self.main(doc, name="mixed")
            self.assertEqual(code, 1)
            self.assertIn(f"нужен повтор ({REQ})", err)
            self.assertNotIn(f"нужен повтор ({STOP})", err)

    def test_repeat_with_unmet_rule_at_final(self):
        """Невыполненное правило не отменяет повтор: подтверждённые разовые пары Stop-хука выходят из условия 4."""
        names = [self.case(type_, rel=f"holdout/auto-h7-{type_}-{number}") or f"auto-h7-{type_}-{number}"
                 for type_, count in sorted(ra.HOLDOUT_PLAN.items()) for number in range(count)]
        results = {name: three(run()) for name in names}
        control = next(name for name in names if "control" in name)
        results[control] = {"with": [run(continuations=2), run(), run()], "without": [{"before": OK_BEFORE}] * 3}
        code, _, err = self.main(self.doc(results), label=ra.FINAL)
        self.assertEqual(code, 1)
        self.assertIn("правило Stop-хука не выполнено", err)
        self.assertIn(f"нужен повтор ({STOP})", err)

    def test_repeat_completeness(self):
        name = self.case("apply", resources={"notes.md": NOTES}, pass_text=APPLY_BEFORE)
        bad = {"with": [run(before="Готово."), run(before=APPLY_BEFORE), run(before=APPLY_BEFORE)],
               "without": [{"before": "Готово."}] * 3}
        doc = self.doc({name: bad}, cwd={name: {"notes.md": NOTES_APPLIED}})
        with self.subTest("нет записи without в повторе"):
            confirm_doc = self.doc({name: three(run(before=APPLY_BEFORE), {"before": "Готово."})},
                                   cwd={name: {"notes.md": NOTES_APPLIED}})
            Path(confirm_doc["cases"][0]["arms"]["without"][0]["tracePath"]).unlink()
            path = self.tmp / "results" / "confirm-lost.json"
            write(path, json.dumps(confirm_doc, ensure_ascii=False))
            code, _, err = self.main(doc, "--confirm", str(path), name="lost")
            self.assertEqual(code, 1)
            self.assertIn("повтор:", err)
            self.assertIn("without, прогон 1", err)
        with self.subTest("каталог есть, файла нет"):
            confirm_doc = self.doc({name: three(run(before=APPLY_BEFORE), {"before": "Готово."})}, cwd={name: {}})
            path = self.tmp / "results" / "confirm-file.json"
            write(path, json.dumps(confirm_doc, ensure_ascii=False))
            code, _, err = self.main(doc, "--confirm", str(path), name="file")
            self.assertEqual(code, 1)
            self.assertIn("повтор:", err)
            self.assertIn("notes.md", err)
            self.assertNotIn("нет сохранённого рабочего каталога", err)


class RequestOnlyTest(Base):
    def test_request_only(self):
        control, noise = self.case("control"), self.case("noise")
        found = self.found({control: {"with": [run(after=None)]}}, request_only=True)
        self.assertEqual(found, {})
        found = self.found({control: {"with": [run(before=WRONG_BEFORE, after=None)]}}, request_only=True)
        self.assertNotEqual(hook_problems(found, control, REQ), [])
        found = self.found({control: {"with": [run()]}}, request_only=True)
        self.assertIn("продолжений 1", " ".join(p for items in found[control].values() for _, p in items))
        doc = self.doc({control: {"with": [run(after=None)] * 3},
                        noise: {"with": [run(before="Файл создан.", after=None)] * 3}},
                       cwd={noise: {"hello.txt": "привет\n"}})
        self.assertEqual(ra.completeness(doc, ra.extract(doc), self.cases(), "auto-request", request_only=True), [])
        code, _, err = self.main(doc, "--request-only", label="auto-request")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
