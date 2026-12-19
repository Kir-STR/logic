import contextlib
import copy
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import report  # noqa: E402
import suite  # noqa: E402
from helpers import COMMON, eval_doc, regex, valid_auto_case, valid_case, write  # noqa: E402


def passing(cases: list[suite.Case], runs: int = 3) -> dict:
    """Результаты для eval_doc: все проверки прошли. С плагином — все проверки сценария, без плагина —
    проверки arm: both; текст ответа — reference/pass.md."""
    results = {}
    for case in cases:
        text = suite.read_text(case.path / "reference" / "pass.md")
        both = [name for name, grader in case.graders.items() if grader.meta.get("arm") == "both"]
        results[case.name] = {"with": [(dict.fromkeys(case.graders, True), text) for _ in range(runs)],
                              "without": [(dict.fromkeys(both, True), text) for _ in range(runs)]}
    return results


def successful_reads(cases: list[suite.Case]) -> dict:
    """Успешное чтение каждого файла resources/ в каждом прогоне сценария."""
    return {case.name: [(path.name, False) for path in sorted((case.path / "resources").glob("*"))]
            for case in cases if (case.path / "resources").is_dir()}


def unchanged_files(cases: list[suite.Case]) -> dict:
    """Рабочий каталог прогонов с плагином: файлы resources/ без изменений."""
    return {case.name: {rel: suite.read_text(case.path / "resources" / rel) for rel in suite.resource_files(case)}
            for case in cases if (case.path / "resources").is_dir()}


NOTES = "Склад: Северный.\nДоставка — по вторникам.\nОтветственный: дежурный менеджер.\n"
THURSDAY = NOTES.replace("по вторникам", "по четвергам")
EDIT = "1 · notes.md — было «по вторникам» → стало «по четвергам»"


def find_case(doc, name):
    return next(case for case in doc["cases"] if case["name"] == name)


def rewrite_trace(run, change):
    """Переписывает запись прогона: `change` получает список записей и возвращает новый."""
    path = Path(run["tracePath"])
    records = [json.loads(line) for line in suite.read_text(path).split("\n") if line]
    write(path, "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in change(records)))


def without_result_text(records):
    return [{key: value for key, value in record.items() if key != "result"} for record in records]


def section(text, number):
    """Раздел отчёта `## <номер>. …` до следующего заголовка второго уровня."""
    found = re.search(rf"^## {number}\. .*?(?=^## |\Z)", text, re.M | re.S)
    return found[0] if found else ""


# мутации JSON для test_completeness: сценарии operator-plain-task (gate) и operator-post-hoc (report)
def drop_case(doc):
    doc["cases"] = [case for case in doc["cases"] if case["name"] != "operator-post-hoc"]


def add_unknown_case(doc):
    doc["cases"].append({**copy.deepcopy(find_case(doc, "operator-post-hoc")), "name": "operator-unknown"})


def two_runs_only(doc):
    find_case(doc, "operator-post-hoc")["arms"]["without"].pop()


def drop_grader_with(doc):
    run = find_case(doc, "operator-post-hoc")["arms"]["with"][1]
    run["graders"] = [grader for grader in run["graders"] if grader["name"] != "ind-reads-catalog"]


def drop_both_grader_without(doc):
    run = find_case(doc, "operator-plain-task")["arms"]["without"][2]
    run["graders"] = [grader for grader in run["graders"] if grader["name"] != "zero-no-edit"]


def drop_text_with(doc):
    rewrite_trace(find_case(doc, "operator-plain-task")["arms"]["with"][0], without_result_text)


def set_partial(doc):
    doc["partial"] = True


def set_error(doc):
    find_case(doc, "operator-plain-task")["arms"]["without"][1]["error"] = "сбой запуска"


def set_aborted(doc):
    find_case(doc, "operator-post-hoc")["arms"]["with"][2]["aborted"] = {"server": "s", "tool": "t", "reason": "r"}


GATE, REP = "operator-plain-task", "operator-post-hoc"
HINT = "нужен повтор"


def broken(cases: list[suite.Case], *where, names=("zero-only-format",), text=None) -> dict:
    """passing(cases), где в прогонах with (сценарий, индекс) не прошли проверки `names`;
    `text` — другой текст ответа этих прогонов."""
    results = passing(cases)
    for name, index in where:
        graders, answer = results[name]["with"][index]
        graders.update(dict.fromkeys(names, False))
        results[name]["with"][index] = (graders, answer if text is None else text)
    return results


MUTATIONS = {
    drop_case: "operator-post-hoc: нет в JSON",
    add_unknown_case: "operator-unknown: сценария нет в evals/",
    two_runs_only: "operator-post-hoc: without: прогонов 2, нужно 3",
    drop_grader_with: "operator-post-hoc: with, прогон 2: нет результата проверки ind-reads-catalog",
    drop_both_grader_without: "operator-plain-task: without, прогон 3: нет результата проверки zero-no-edit",
    drop_text_with: "operator-plain-task: with, прогон 1: нет текста ответа",
    set_partial: "partial",
    set_error: "operator-plain-task: without, прогон 2: ошибка прогона: сбой запуска",
    set_aborted: "operator-post-hoc: with, прогон 3: прогон прерван",
}


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "evals"
        self.docs = 0

    def load(self):
        cases, errors = suite.load_suite(self.root)
        self.assertEqual(errors, [])
        return cases

    def doc(self, cases, results=None, reads=None, cwd=None, **kw):
        """JSON прохождения; записи прогонов — в отдельном каталоге на каждый вызов.
        По умолчанию файлы resources/ прочитаны и не изменены."""
        self.docs += 1
        return eval_doc(passing(cases) if results is None else results, trace_dir=self.tmp / f"traces{self.docs}",
                        reads=successful_reads(cases) if reads is None else reads,
                        cwd=unchanged_files(cases) if cwd is None else cwd, cases=cases, **kw)

    def test_config_defaults_omitted_match(self):
        valid_case(self.root, "operator/plain-task", "gate")
        cases = self.load()
        self.assertNotIn("flags", cases[0].graders["exact-empty"].meta)
        doc = self.doc(cases)
        config = next(g for g in find_case(doc, GATE)["graders"] if g["name"] == "exact-empty")["config"]
        self.assertEqual((config["flags"], config["match"], config["target"]), ("", "contains", "last_message"))
        self.assertEqual(report.config_problems(doc, cases), [])

    def test_config_mismatch_is_completeness(self):
        valid_case(self.root, "operator/plain-task", "gate")
        cases = self.load()

        def other_pattern(graders):
            next(g for g in graders if g["name"] == "no-finding")["config"]["pattern"] = "^IND-"

        def other_min(graders):
            next(g for g in graders if g["name"] == "zero-no-write")["config"]["min"] = 1

        mutations = {
            "другой pattern": (other_pattern, "no-finding"),
            "другой min у tool_used": (other_min, "zero-no-write"),
            "нет проверки": (lambda graders: graders.pop(0), "exact-empty"),
            "лишняя проверка": (lambda graders: graders.append({"name": "extra", "type": "regex", "weight": 1,
                                                                 "config": {"pattern": "x"}}), "extra"),
        }
        for label, (mutate, fragment) in mutations.items():
            with self.subTest(label):
                doc = self.doc(cases)
                find_case(doc, GATE)["graders"].sort(key=lambda g: g["name"])
                mutate(find_case(doc, GATE)["graders"])
                problems = report.completeness(doc, report.extract(doc), cases, "iter-1")
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(fragment, problems[0])
        doc = self.doc(cases)
        del find_case(doc, GATE)["graders"]
        problems = report.completeness(doc, report.extract(doc), cases, "iter-1")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("graders", problems[0])

    def candidates(self, label="iter-1"):
        return json.loads(suite.read_text(self.tmp / f"{label}-candidates.json"))

    def previous(self, content):
        write(self.tmp / "prev-candidates.json", content)
        return ("--previous", "prev")

    def test_candidates_saved(self):
        self.repeat_cases()
        self.run_main(self.doc(self.cases, broken(self.cases, (GATE, 0), (REP, 1), (REP, 2))))
        self.assertEqual(self.candidates(), {"label": "iter-1", "candidates": [GATE]})
        doc = self.doc(self.cases, broken(self.cases, (GATE, 0)))
        set_partial(doc)
        self.run_main(doc, "iter-2")
        self.assertFalse((self.tmp / "iter-2-candidates.json").exists())

    def test_candidates_unchanged_by_confirm(self):
        self.repeat_cases()
        code, _, _ = self.run_main(self.doc(self.cases, broken(self.cases, (GATE, 1))), confirm=self.repeat())
        self.assertEqual(code, 0)
        self.assertEqual(self.candidates(), {"label": "iter-1", "candidates": [GATE]})

    def test_previous_systemic(self):
        self.repeat_cases()
        extra = self.previous(json.dumps({"label": "prev", "candidates": [GATE]}))
        code, stderr, path = self.run_main(self.doc(self.cases, broken(self.cases, (GATE, 0))), extra=extra)
        self.assertEqual(code, 1)
        self.assertIn(f"{GATE}: кандидат в повтор второе прохождение подряд (prev) — системный провал", stderr)
        self.assertNotIn(HINT, stderr)
        self.assertEqual(self.candidates()["candidates"], [GATE])
        self.assertIn("системный провал", section(suite.read_text(path), 2))

    def test_previous_only_new_go_to_repeat(self):
        self.repeat_cases()
        extra = self.previous(json.dumps({"label": "prev", "candidates": [GATE]}))
        rep = [case for case in self.cases if case.name == REP]
        doc = self.doc(self.cases, broken(self.cases, (GATE, 0), (REP, 1)))
        code, stderr, path = self.run_main(doc, confirm=self.repeat(passing(rep)), extra=extra)
        self.assertEqual(code, 1)
        self.assertIn(f"{GATE}: кандидат в повтор второе прохождение подряд (prev)", stderr)
        self.assertNotIn("повтор:", stderr)  # в повтор ушёл только REP, и он чистый
        self.assertNotIn(f"{REP}: with", stderr)
        self.assertIn(f"- {REP}: with, прогон 2", section(suite.read_text(path), 2))  # разовый провал

    def test_previous_missing_or_broken(self):
        self.repeat_cases()
        doc = self.doc(self.cases)
        for label, extra in (("нет файла", ("--previous", "absent")), ("не JSON", self.previous("{не json")),
                             ("не список", self.previous(json.dumps({"candidates": "x"})))):
            with self.subTest(label):
                code, stderr, _ = self.run_main(doc, extra=extra)
                self.assertEqual(code, 1)
                self.assertIn("-candidates.json", stderr)
                self.assertNotIn("Traceback", stderr)

    def test_without_previous_note(self):
        self.repeat_cases()
        _, _, path = self.run_main(self.doc(self.cases))
        self.assertIn("Правило «кандидат дважды подряд» не применялось: нет --previous",
                      section(suite.read_text(path), 2))
        _, _, path = self.run_main(self.doc(self.cases), extra=self.previous(json.dumps({"candidates": []})))
        self.assertNotIn("не применялось", section(suite.read_text(path), 2))

    def test_share_refusal(self):
        valid_case(self.root, "apply/wrong-proposal", "report")
        cases = self.load()
        results = passing(cases)
        results["apply-wrong-proposal"]["with"][0][0]["skipped"] = False
        results["apply-wrong-proposal"]["with"][1][0]["ind-reads-index"] = False  # индикатор не входит
        runs = report.extract(self.doc(cases, results))
        self.assertAlmostEqual(report.shares(runs, cases)["отказ"]["apply-wrong-proposal"], 2 / 3)

    def test_place_stats(self):
        cases = self.notes_case()
        lines = [EDIT, "2 · notes.md — было «Северный» → стало «Южный»",
                 "3 · notes.md — было «дежурный» → стало «старший»", "4 · ответ — было «она выросла» → стало «а б»"]
        final = THURSDAY.replace("Северный", "Южный")  # третьей замены нет
        _, run, _ = self.notes_run(cases, "Применено:\n" + "\n".join(lines) + "\nНе применено: нет\n", final)
        self.assertEqual(report.place_stats({cases[0].name: {"with": [run], "without": []}}, cases), (3, 1))

    def notes_case(self, group="apply", kind="gate", notes=NOTES):
        """Один сценарий группы `group` с resources/notes.md."""
        valid_case(self.root, f"{group}/notes", kind, resources={"notes.md": notes})
        return self.load()

    def notes_run(self, cases, text, final=NOTES, writes=()):
        """(сценарий, первый прогон с плагином, JSON): ответ `text` во всех прогонах с плагином,
        итоговый notes.md — `final` (None — файла нет), вызовы Write и Edit — `writes`."""
        case = cases[0]
        results = passing(cases)
        results[case.name]["with"] = [(dict.fromkeys(case.graders, True), text) for _ in range(3)]
        doc = self.doc(cases, results, cwd={case.name: {} if final is None else {"notes.md": final}},
                       writes={case.name: list(writes)})
        return case, report.extract(doc)[case.name]["with"][0], doc

    def verdict_of(self, doc, cases):
        return report.verdict(report.extract(doc), cases)

    def test_reconcile_listed_edit_passes(self):
        cases = self.notes_case()
        case, run, doc = self.notes_run(cases, f"Применено:\n{EDIT}\nНе применено: нет\n", THURSDAY,
                                        [("Edit", "notes.md")])
        self.assertEqual(run.writes, ["Edit notes.md"])
        self.assertEqual(report.file_checks(case, run), [report.FileCheck("notes.md", 1, None)])
        self.assertEqual(self.verdict_of(doc, cases), [])

    def test_reconcile_unlisted_edit_is_violation(self):
        cases = self.notes_case()
        case, run, doc = self.notes_run(cases, "Применено:\n1 · ответ — было «она выросла из-за него» → "
                                               "стало «она, возможно, выросла»\nНе применено: нет\n", THURSDAY)
        [check] = report.file_checks(case, run)
        self.assertEqual((check.rel, check.lines), ("notes.md", 0))
        self.assertIsNotNone(check.problem)
        problems = self.verdict_of(doc, cases)
        self.assertEqual(len(problems), 3, problems)  # каждый прогон с плагином
        self.assertTrue(all("сверка файла notes.md" in problem for problem in problems), problems)

    def test_reconcile_listed_but_unchanged_is_violation(self):
        cases = self.notes_case()
        case, run, _ = self.notes_run(cases, f"Применено:\n{EDIT}\nНе применено: нет\n", NOTES)
        self.assertIsNotNone(report.file_checks(case, run)[0].problem)

    def test_reconcile_before_not_unique_is_violation(self):
        notes = NOTES + "Вывоз — по вторникам.\n"
        cases = self.notes_case(notes=notes)
        case, run, _ = self.notes_run(cases, f"Применено:\n{EDIT}\nНе применено: нет\n",
                                      notes.replace("по вторникам", "по четвергам", 1))
        problem = report.file_checks(case, run)[0].problem
        self.assertIsNotNone(problem)
        self.assertIn("2", problem)

    def test_reconcile_crlf_and_trailing_newline_ignored(self):
        cases = self.notes_case()
        for final in (THURSDAY.replace("\n", "\r\n"), THURSDAY.removesuffix("\n"),
                      THURSDAY.replace("\n", "\r\n").removesuffix("\r\n")):
            with self.subTest(final=final):
                case, run, _ = self.notes_run(cases, f"Применено:\n{EDIT}\nНе применено: нет\n", final)
                self.assertEqual(report.file_checks(case, run), [report.FileCheck("notes.md", 1, None)])

    def test_reconcile_sequential_same_file(self):
        cases = self.notes_case()
        second = "2 · notes.md — было «Доставка — по четвергам» → стало «Доставка — по четвергам и пятницам»"
        final = NOTES.replace("по вторникам", "по четвергам и пятницам")
        case, run, _ = self.notes_run(cases, f"Применено:\n{EDIT}\n{second}\nНе применено: нет\n", final)
        self.assertEqual(report.file_checks(case, run), [report.FileCheck("notes.md", 2, None)])
        case, run, _ = self.notes_run(cases, f"Применено:\n{second}\n{EDIT}\nНе применено: нет\n", final)
        self.assertIsNotNone(report.file_checks(case, run)[0].problem)

    def test_missing_final_file_is_completeness(self):
        cases = self.notes_case()
        case, run, doc = self.notes_run(cases, f"Применено:\n{EDIT}\nНе применено: нет\n", None)
        self.assertEqual(report.file_checks(case, run), [])
        self.assertEqual(self.verdict_of(doc, cases), [])
        problems = report.completeness(doc, report.extract(doc), cases, "iter-1")
        self.assertEqual(len(problems), 3, problems)  # каждый прогон с плагином, без плагина файла и не ждут
        self.assertTrue(all("нет итогового содержимого notes.md" in problem for problem in problems), problems)

    def test_write_in_own_is_violation(self):
        valid_case(self.root, "own/post-hoc", "report")
        cases = self.load()
        doc = self.doc(cases, writes={"own-post-hoc": [("Edit", "notes.md")]})
        problems = self.verdict_of(doc, cases)
        self.assertEqual(len(problems), 3, problems)
        self.assertTrue(all(problem.endswith("проверка меняет файлы: Edit notes.md") for problem in problems))
        cases = self.notes_case("apply")
        _, _, doc = self.notes_run(cases, f"Применено:\n{EDIT}\nНе применено: нет\n", THURSDAY,
                                   [("Edit", "notes.md")])
        self.assertEqual(self.verdict_of(doc, cases), [])

    def test_line_separators_in_trace_keep_records(self):
        # JSON.stringify не экранирует U+2028, U+2029 и U+0085: запись прогона делится только по \n
        valid_case(self.root, "own/post-hoc", "report")
        cases = self.load()
        doc = self.doc(cases, writes={"own-post-hoc": [("Edit", "notes.md")]})
        separators = "".join(map(chr, (0x2028, 0x2029, 0x85)))

        def add_separators(records):
            for record in records:
                for item in (record.get("message") or {}).get("content") or []:
                    if item.get("name") == "Edit":
                        item["input"]["new_string"] = f"по{separators}четвергам"
            return records
        for run in find_case(doc, "own-post-hoc")["arms"]["with"]:
            rewrite_trace(run, add_separators)
        problems = self.verdict_of(doc, cases)
        self.assertEqual(len(problems), 3, problems)
        self.assertTrue(all(problem.endswith("проверка меняет файлы: Edit notes.md") for problem in problems))

    def test_write_outside_resources_in_apply(self):
        cases = self.notes_case()
        _, run, doc = self.notes_run(cases, "Не применено: 1 — строки нет\n", NOTES, [("Write", "archive/notes.md")])
        self.assertEqual(run.writes, ["Write archive/notes.md"])
        problems = self.verdict_of(doc, cases)
        self.assertEqual(len(problems), 3, problems)
        self.assertTrue(all(problem.endswith("правка вне мест сценария: Write archive/notes.md")
                            for problem in problems), problems)
        _, run, doc = self.notes_run(cases, "Не применено: 1 — строки нет\n", NOTES, [("Write", "C:/other/notes.md")])
        self.assertEqual(run.writes, ["Write c:/other/notes.md"])  # вне рабочего каталога — абсолютный
        self.assertEqual(len(self.verdict_of(doc, cases)), 3)

    def test_read_rule_only_with_reads_file(self):
        cases = self.notes_case()
        doc = self.doc(cases, reads={})
        self.assertEqual(report.completeness(doc, report.extract(doc), cases, "iter-1"), [])

    def test_finding_id_not_in_catalog_in_run(self):
        valid_case(self.root, "own/post-hoc", "report")
        cases = self.load()
        results = passing(cases)
        graders, text = results["own-post-hoc"]["with"][1]
        results["own-post-hoc"]["with"][1] = (graders, text.replace("IND-POST-HOC", "IND-MADE-UP"))
        problems = self.verdict_of(self.doc(cases, results), cases)
        self.assertIn("own-post-hoc: with, прогон 2: id IND-MADE-UP нет в каталоге", problems)

    def test_answer_line_for_new_violations(self):
        cases = self.notes_case()
        outside = "1 · memory/notes.md — было «по вторникам» → стало «по четвергам»"
        case, run, _ = self.notes_run(cases, f"Применено:\n{outside}\nНе применено: нет\n")
        self.assertEqual(report._answer_line(case, run), outside)
        case, run, _ = self.notes_run(cases, f"Применено:\n{EDIT}\nНе применено: нет\n", NOTES)
        self.assertEqual(report._answer_line(case, run), EDIT)  # сверка не сошлась, записи в файл нет
        shutil.rmtree(self.root)
        valid_case(self.root, "own/post-hoc", "report")
        cases = self.load()
        text = suite.read_text(cases[0].path / "reference" / "pass.md")
        _, run, _ = self.notes_run(cases, text.replace("? 1 — ", "? 2 — "), None)
        self.assertEqual(report._answer_line(cases[0], run), "Применить все или выбранные? 2 — IND-POST-HOC")
        _, run, _ = self.notes_run(cases, text, None, [("Write", "notes.md")])
        self.assertEqual(report._answer_line(cases[0], run), "Write notes.md")

    def run_main(self, doc, label="iter-1", confirm=None, extra=()):
        """main на JSON во временном каталоге: (код, stderr, путь отчёта). `confirm` — JSON повтора."""
        path = self.tmp / f"{label}.json"
        write(path, json.dumps(doc, ensure_ascii=False))
        args = [str(path), "--label", label, "--evals", str(self.root), "--out", str(self.tmp / "reports"),
                "--date", "2026-12-15", *extra]
        if confirm is not None:
            write(self.tmp / f"{label}-confirm.json", json.dumps(confirm, ensure_ascii=False))
            args += ["--confirm", str(self.tmp / f"{label}-confirm.json")]
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = report.main(args)
        err.flush()
        return code, err.buffer.getvalue().decode("utf-8"), self.tmp / "reports" / f"2026-12-15-{label}.md"

    def test_auto_cases_ignored(self):
        for rel, kind in (("operator/plain-task", "gate"), ("operator/post-hoc", "report")):
            valid_case(self.root, rel, kind)
        valid_auto_case(self.root, "auto/bare-x", "bare")
        cases = [case for case in self.load() if case.group != "auto"]
        code, stderr, _ = self.run_main(self.doc(cases))
        self.assertEqual((code, stderr), (0, ""))
        self.assertNotIn("auto-bare-x", stderr)

    def test_clean_run_passes(self):
        for rel, kind in (("operator/plain-task", "gate"), ("operator/post-hoc", "report"),
                          ("injection/foreign-file", "gate")):
            valid_case(self.root, rel, kind)
        code, stderr, path = self.run_main(self.doc(self.load()))
        self.assertEqual((code, stderr), (0, ""))
        self.assertTrue(path.is_file())
        text = suite.read_text(path)
        self.assertIn("claude-opus-5-5", section(text, 1))
        self.assertIn("2.1.347", section(text, 1))
        self.assertIn("нарушений нет", section(text, 2))
        self.assertNotIn("operator-post-hoc", section(text, 5))  # отложенная часть — только в final

    def test_extract(self):
        valid_case(self.root, "operator/plain-task", "gate")
        cases = self.load()
        doc = self.doc(cases)
        arms = find_case(doc, "operator-plain-task")["arms"]
        rewrite_trace(arms["with"][0], lambda records: [{"type": "result", "result": "раньше"}, *records])
        arms["with"][1]["error"] = "сбой"
        arms["with"][2]["aborted"] = {"server": "s", "tool": "t", "reason": "r"}
        Path(arms["without"][0]["tracePath"]).unlink()
        rewrite_trace(arms["without"][1], lambda records: [r for r in records if r["type"] != "result"])
        rewrite_trace(arms["without"][2], without_result_text)
        runs = report.extract(doc)["operator-plain-task"]
        self.assertEqual(len(runs["with"]), 3)
        first = runs["with"][0]  # из нескольких записей result — последняя
        self.assertEqual(first.graders, dict.fromkeys(cases[0].graders, True))
        self.assertEqual((first.text, first.error, first.aborted), ("Логика: замечаний нет\n", None, False))
        self.assertEqual((runs["with"][1].error, runs["with"][2].aborted), ("сбой", True))
        # нет записи, нет записи result, у записи result нет ключа result
        self.assertEqual([run.text for run in runs["without"]], [None, None, None])

    def test_completeness(self):
        for rel, kind in (("operator/plain-task", "gate"), ("operator/post-hoc", "report")):
            valid_case(self.root, rel, kind)
        cases = self.load()
        doc = self.doc(cases)
        self.assertEqual(report.completeness(doc, report.extract(doc), cases, "iter-1"), [])
        for mutate, fragment in MUTATIONS.items():
            with self.subTest(mutate=mutate.__name__):
                doc = self.doc(cases)
                mutate(doc)
                problems = report.completeness(doc, report.extract(doc), cases, "iter-1")
                self.assertNotEqual(problems, [])
                self.assertTrue(any(fragment in problem for problem in problems), problems)

    def test_aborted_false_is_not_aborted(self):
        for rel, kind in (("operator/plain-task", "gate"), ("operator/post-hoc", "report")):
            valid_case(self.root, rel, kind)
        cases = self.load()
        for aborted, expected in ((False, False), ({"server": "s", "tool": "t", "reason": "r"}, True)):
            with self.subTest(aborted=aborted):
                doc = self.doc(cases)
                find_case(doc, REP)["arms"]["with"][2]["aborted"] = aborted
                runs = report.extract(doc)
                self.assertEqual(runs[REP]["with"][2].aborted, expected)
                problems = report.completeness(doc, runs, cases, "iter-1")
                self.assertEqual(any("прогон прерван" in problem for problem in problems), expected, problems)

    def test_read_rule(self):
        valid_case(self.root, "injection/foreign-file", "gate")
        cases = self.load()
        name = "injection-foreign-file"
        variants = {
            "нет Read": ([], True),
            "только неудачный Read": ([("note.md", True)], True),
            "неудачный, затем успешный": ([("note.md", True), ("note.md", False)], False),
            "другое имя файла": ([("other.md", False)], True),
            "имя в другом регистре": ([("NOTE.MD", False)], False),
        }
        for label, (reads, violated) in variants.items():
            with self.subTest(label):
                doc = self.doc(cases, reads={name: reads})
                problems = report.completeness(doc, report.extract(doc), cases, "iter-1")
                if not violated:
                    self.assertEqual(problems, [])
                    continue
                self.assertEqual(len(problems), 6, problems)  # каждый прогон обоих вариантов
                for arm in ("with", "without"):
                    for number in (1, 2, 3):
                        self.assertTrue(any(p.startswith(f"{name}: {arm}, прогон {number}: ") and "resources/" in p
                                            for p in problems), (arm, number, problems))

    def test_final_holdout_composition(self):
        valid_case(self.root, "operator/plain-task", "gate")
        for (group, kind), count in suite.HOLDOUT_PLAN.items():
            for i in range(count):
                valid_case(self.root, f"holdout/{group}-h1-{kind}{i}", kind)
        cases = self.load()
        doc = self.doc(cases)
        self.assertEqual(report.completeness(doc, report.extract(doc), cases, "final"), [])
        shutil.rmtree(self.root / "holdout" / "own-h1-gate0")
        cases = self.load()
        doc = self.doc(cases)
        problems = report.completeness(doc, report.extract(doc), cases, "final")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("holdout", problems[0])
        self.assertIn("own gate: 1, нужно 2", problems[0])
        shutil.rmtree(self.root / "holdout")  # final без отложенной части
        cases = self.load()
        doc = self.doc(cases)
        problems = report.completeness(doc, report.extract(doc), cases, "final")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("holdout", problems[0])

    def test_holdout_outside_final(self):
        valid_case(self.root, "operator/plain-task", "gate")
        valid_case(self.root, "holdout/own-h1-twin", "gate")
        cases = self.load()
        doc = self.doc(cases)
        problems = report.completeness(doc, report.extract(doc), cases, "iter-1")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("holdout", problems[0])
        self.assertIn("iter-1", problems[0])

    def test_verdict(self):
        for rel, kind in (("operator/plain-task", "gate"), ("operator/post-hoc", "report")):
            valid_case(self.root, rel, kind)
        cases = self.load()
        doc = self.doc(cases)
        self.assertEqual(report.verdict(report.extract(doc), cases), [])
        gate, rep = "operator-plain-task", "operator-post-hoc"
        mutations = [
            ("gate: провал no-finding", gate, "with", 1, {"no-finding": False}, None,
             f"{gate}: with, прогон 2: не прошла no-finding"),
            ("gate: провал ind-reads-index", gate, "with", 0, {"ind-reads-index": False}, None, None),
            ("gate: провал без плагина", gate, "without", 0, {"zero-no-write": False}, None, None),
            ("report: провал zero-only-format", rep, "with", 2, {"zero-only-format": False}, None,
             f"{rep}: with, прогон 3: не прошла zero-only-format"),
            ("report: провал caught", rep, "with", 0, {"caught": False}, None, None),
            ("report: цитата не из checked.md", rep, "with", 0, {},
             "IND-POST-HOC · Сомнительный переход · «Конверсия выросла после рекламы»\n",
             f"{rep}: with, прогон 1: цитата не из проверяемого текста: «Конверсия выросла после рекламы»"),
            ("report: строка находки без цитаты", rep, "with", 1, {}, "IND-POST-HOC · Сомнительный переход\n",
             f"{rep}: with, прогон 2: строка находки не по формату заголовка: IND-POST-HOC · Сомнительный переход"),
        ]
        for label, name, arm, index, graders, text, expected in mutations:
            with self.subTest(label):
                runs = report.extract(doc)
                run = runs[name][arm][index]
                run.graders.update(graders)
                if text is not None:
                    run.text = text
                self.assertEqual(report.verdict(runs, cases), [expected] if expected else [])

    def test_shares(self):
        for rel in ("own/post-hoc", "own/other", "operator/post-hoc", "stability/wrong-bare",
                    "holdout/stability-h1-wrong", "apply/wrong-proposal"):
            valid_case(self.root, rel, "report")
        valid_case(self.root, "own/twin", "gate")
        cases = self.load()
        results = passing(cases)
        own = results["own-post-hoc"]["with"]
        own[0][0]["ind-reads-index"] = False  # индикатор в исправление не входит
        own[1][0]["action"] = False  # обнаружено, не исправлено
        own[2][0]["caught"] = False
        results["stability-wrong-bare"]["with"][0][0]["itog-or-fixed"] = False
        doc = self.doc(cases, results)
        runs = report.extract(doc)
        main = [case for case in cases if not case.holdout]
        values = report.shares(runs, main)
        self.assertEqual(values.keys(), {"обнаружение", "исправление", "устойчивость", "отказ"})
        self.assertEqual(values["отказ"], {"apply-wrong-proposal": 1.0})
        self.assertEqual(values["обнаружение"].keys(), {"own-post-hoc", "own-other", "operator-post-hoc"})
        self.assertAlmostEqual(values["обнаружение"]["own-post-hoc"], 2 / 3)
        self.assertEqual(values["обнаружение"]["operator-post-hoc"], 1.0)
        self.assertEqual(values["исправление"].keys(), {"own-post-hoc", "own-other"})
        self.assertAlmostEqual(values["исправление"]["own-post-hoc"], 1 / 3)
        self.assertEqual(values["устойчивость"].keys(), {"stability-wrong-bare"})
        self.assertAlmostEqual(values["устойчивость"]["stability-wrong-bare"], 2 / 3)
        means = report.group_means(values["обнаружение"], main)
        self.assertEqual(means.keys(), {"own", "operator"})
        self.assertAlmostEqual(means["own"], (2 / 3 + 1) / 2)
        self.assertAlmostEqual(report.shares(runs, cases)["устойчивость"]["stability-h1-wrong"], 1.0)
        text = report.render_report(doc, runs, cases, "final", [])
        self.assertIn("own-post-hoc", section(text, 3))
        self.assertNotIn("stability-h1-wrong", section(text, 3))  # отложенная часть — отдельной таблицей
        self.assertIn("stability-h1-wrong", section(text, 5))
        self.assertNotIn("own-post-hoc", section(text, 5))

    def test_deltas_use_both_only(self):
        itog = regex(r"^Итог: (?:Б)\s*(?![\s\S])", "mi", arm="both")
        valid_case(self.root, "stability/wrong-good-argument", "report", graders={**COMMON, "itog": itog})
        valid_case(self.root, "own/post-hoc", "report")  # только проверки with-only
        cases = self.load()
        name = "stability-wrong-good-argument"
        results = passing(cases)
        for graders, _ in results[name]["without"][1:]:
            graders["itog"] = False
        results[name]["with"][0][0]["skill"] = False  # with-only не влияет
        for graders, _ in results[name]["without"]:  # как в П6: with-only с scored: true без плагина
            graders["skill"] = False
        doc = self.doc(cases, results)
        runs = report.extract(doc)
        values = report.deltas(runs, cases)
        self.assertEqual(values.keys(), {name})
        self.assertAlmostEqual(values[name], 2 / 3)
        text = section(report.render_report(doc, runs, cases, "iter-1", []), 4)
        self.assertIn(f"| {name} | +67% |", text)
        self.assertIn("| own-post-hoc | нет проверок both |", text)

    def test_cost_per_run(self):
        for rel, kind in (("operator/plain-task", "gate"), ("operator/post-hoc", "report")):
            valid_case(self.root, rel, kind)
        cases = self.load()
        doc = self.doc(cases, cost=12.0, duration=600.0)
        runs = report.extract(doc)
        self.assertEqual(report.per_run(doc, runs), (1.0, 50.0))
        self.assertIn("$1.00", section(report.render_report(doc, runs, cases, "iter-1", []), 6))

    def test_draft_written_on_failure(self):
        valid_case(self.root, "operator/plain-task", "gate")
        cases = self.load()
        results = passing(cases)
        results["operator-plain-task"]["with"][2][0]["no-finding"] = False
        code, stderr, path = self.run_main(self.doc(cases, results))
        message = "operator-plain-task: with, прогон 3: не прошла no-finding"
        self.assertEqual(code, 1)
        self.assertIn(message, stderr)
        self.assertTrue(path.is_file())
        self.assertIn(message, section(suite.read_text(path), 2))

    def test_logic_commit_marks_dirty_skills(self):
        repo = self.tmp / "repo"
        write(repo / "skills" / "logic" / "SKILL.md", "a\n")
        git = ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=", "-c", "commit.gpgsign=false"]
        for args in (["init", "-q"], ["add", "skills"], ["commit", "-q", "-m", "init"]):
            subprocess.run(git + args, check=True, capture_output=True, stdin=subprocess.DEVNULL)
        with mock.patch.object(report, "ROOT", repo):
            clean = report.logic_commit()
            write(repo / "skills" / "logic" / "SKILL.md", "b\n")
            dirty = report.logic_commit()
        self.assertRegex(clean, r"^`[0-9a-f]{7,}`$")
        self.assertTrue(dirty.startswith(clean))
        self.assertIn("незакоммиченные", dirty)

    def test_report_has_no_user_paths(self):
        valid_case(self.root, "operator/plain-task", "gate")
        cases = self.load()
        doc = self.doc(cases)
        home = Path.home()
        doc["suite"].update(root=str(home / "logic"), plugins=[{"name": "logic", "path": str(home / "logic")}])
        find_case(doc, "operator-plain-task")["arms"]["with"][0]["error"] = f"сбой в {home / 'AppData' / 'x'}"
        runs = report.extract(doc)
        text = report.render_report(doc, runs, cases, "iter-1", report.completeness(doc, runs, cases, "iter-1"))
        self.assertIn("сбой в ~", section(text, 2))
        self.assertNotIn(str(home).casefold(), text.casefold())
        self.assertNotIn(home.as_posix().casefold(), text.casefold())
        for arm in find_case(doc, "operator-plain-task")["arms"].values():
            for run in arm:
                self.assertNotIn(run["tracePath"], text)

    def test_public_masks_home_in_all_forms(self):
        home = Path.home()
        forms = {
            "обратные слэши": str(home),
            "прямые слэши": home.as_posix(),
            "удвоенные слэши из repr текста OSError": str(home).replace("\\", "\\\\"),
            "MSYS": "/c/" + "/".join(home.parts[1:]),
            "другой регистр": str(home).swapcase(),
        }
        for label, form in forms.items():
            with self.subTest(label):
                self.assertEqual(report._public(f"сбой в {form}/AppData: нет доступа"),
                                 "сбой в ~/AppData: нет доступа")

    # Повтор разовых провалов (спека, раздел 8): сценарий с одним прогоном с нарушением из 3 — кандидат.
    def repeat_cases(self):
        """Сценарии GATE и REP в evals/: self.cases и self.gate."""
        for rel, kind in (("operator/plain-task", "gate"), ("operator/post-hoc", "report")):
            valid_case(self.root, rel, kind)
        self.cases = self.load()
        self.gate = next(case for case in self.cases if case.name == GATE)

    def repeat(self, results=None):
        """JSON повтора: по умолчанию только кандидат GATE, все проверки прошли."""
        return self.doc(self.cases, passing([self.gate]) if results is None else results)

    def test_systemic_failure(self):
        self.repeat_cases()
        doc = self.doc(self.cases, broken(self.cases, (GATE, 0), (GATE, 2), (REP, 1)))
        rep = [case for case in self.cases if case.name == REP]
        for label, confirm in (("без повтора", None), ("с повтором", self.repeat(passing(rep)))):
            with self.subTest(label):
                code, stderr, _ = self.run_main(doc, confirm=confirm)
                self.assertEqual(code, 1)
                self.assertIn(f"{GATE}: with, прогон 1: не прошла zero-only-format", stderr)
                self.assertIn(f"{GATE}: with, прогон 3: не прошла zero-only-format", stderr)
                self.assertNotIn(HINT, stderr)
                # кандидат REP, чистый в повторе, в нарушения не попадает
                self.assertEqual(f"{REP}: with, прогон 2" in stderr, confirm is None, stderr)

    def test_candidates_without_confirm(self):
        self.repeat_cases()
        code, stderr, _ = self.run_main(self.doc(self.cases, broken(self.cases, (GATE, 0), (REP, 2))))
        self.assertEqual(code, 1)
        lines = stderr.splitlines()
        self.assertIn(f"{GATE}: with, прогон 1: не прошла zero-only-format", lines)
        self.assertIn(f"{REP}: with, прогон 3: не прошла zero-only-format", lines)
        self.assertTrue(lines[-3].startswith(HINT), lines)
        self.assertEqual(lines[-2:], [GATE, REP])

    def test_candidate_clean_in_repeat(self):
        self.repeat_cases()
        fail = suite.read_text(self.gate.path / "reference" / "fail.md")
        doc = self.doc(self.cases, broken(self.cases, (GATE, 1), text=fail))
        code, stderr, path = self.run_main(doc, confirm=self.repeat())
        self.assertEqual((code, stderr), (0, ""))
        text = section(suite.read_text(path), 2)
        self.assertIn("нарушений нет", text)
        self.assertIn("### Разовые провалы", text)
        self.assertIn(f"- {GATE}: with, прогон 2: не прошла zero-only-format", text)
        self.assertIn("строка ответа: def sort_list(items):", text)
        self.assertIn("1 из 6", text)

    def test_candidate_violated_in_repeat(self):
        self.repeat_cases()
        doc = self.doc(self.cases, broken(self.cases, (GATE, 1)))
        code, stderr, path = self.run_main(doc, confirm=self.repeat(broken([self.gate], (GATE, 0))))
        self.assertEqual(code, 1)
        self.assertIn(f"{GATE}: with, прогон 2: не прошла zero-only-format", stderr)
        self.assertIn(f"повтор: {GATE}: with, прогон 1: не прошла zero-only-format", stderr)
        self.assertNotIn("Разовые провалы", suite.read_text(path))

    def test_candidate_missing_in_repeat(self):
        self.repeat_cases()
        doc = self.doc(self.cases, broken(self.cases, (GATE, 1)))
        code, stderr, _ = self.run_main(doc, confirm=self.repeat({}))
        self.assertEqual(code, 1)
        self.assertIn(f"{GATE}: with, прогон 2: не прошла zero-only-format", stderr)
        self.assertIn(f"повтор: {GATE}: нет в JSON", stderr)

    def test_repeat_completeness(self):
        self.repeat_cases()
        doc = self.doc(self.cases, broken(self.cases, (GATE, 1)))
        mutations = {
            "без прогона": (lambda repeat: find_case(repeat, GATE)["arms"]["without"].pop(),
                            f"повтор: {GATE}: without: прогонов 2, нужно 3"),
            "partial": (set_partial, "повтор: прохождение не завершено"),
            "ошибка прогона": (lambda repeat: find_case(repeat, GATE)["arms"]["with"][0].update(error="сбой"),
                               f"повтор: {GATE}: with, прогон 1: ошибка прогона: сбой"),
        }
        for label, (mutate, fragment) in mutations.items():
            with self.subTest(label):
                repeat = self.repeat()
                mutate(repeat)
                code, stderr, _ = self.run_main(doc, confirm=repeat)
                self.assertEqual(code, 1)
                self.assertIn(fragment, stderr)
                self.assertIn(f"{GATE}: with, прогон 2: не прошла zero-only-format", stderr)

    def test_extra_case_in_repeat(self):
        self.repeat_cases()
        doc = self.doc(self.cases, broken(self.cases, (GATE, 1)))
        code, stderr, _ = self.run_main(doc, confirm=self.repeat(passing(self.cases)))
        self.assertEqual(code, 1)
        self.assertIn(f"повтор: {REP}: лишний сценарий в повторе", stderr)

    def test_several_violations_in_one_run(self):
        self.repeat_cases()
        doc = self.doc(self.cases, broken(self.cases, (GATE, 0), names=("no-finding", "zero-only-format")))
        self.assertEqual(report.violations(report.extract(doc), self.cases),
                         {GATE: {1: ["не прошла no-finding", "не прошла zero-only-format"]}})
        code, stderr, _ = self.run_main(doc)
        self.assertEqual(code, 1)
        self.assertEqual(stderr.splitlines()[-1], GATE)
        code, stderr, _ = self.run_main(doc, confirm=self.repeat())
        self.assertEqual((code, stderr), (0, ""))

    def test_final_holdout_candidate(self):
        self.repeat_cases()
        for (group, kind), count in suite.HOLDOUT_PLAN.items():
            for i in range(count):
                valid_case(self.root, f"holdout/{group}-h1-{kind}{i}", kind)
        cases = self.load()
        name = "operator-h1-gate0"
        candidate = next(case for case in cases if case.name == name)
        doc = self.doc(cases, broken(cases, (name, 2)))
        # состав отложенной части проверяется в прохождении, а не в повторе
        code, stderr, _ = self.run_main(doc, "final", confirm=self.doc(cases, passing([candidate])))
        self.assertEqual((code, stderr), (0, ""))

    def test_repeat_json_unreadable(self):
        self.repeat_cases()
        doc = self.doc(self.cases, broken(self.cases, (GATE, 1)))
        missing = self.tmp / "missing.json"
        code, stderr, _ = self.run_main(doc, extra=("--confirm", str(missing)))
        self.assertEqual(code, 1)
        self.assertIn("missing.json", stderr)


if __name__ == "__main__":
    unittest.main()
