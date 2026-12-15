import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_index  # noqa: E402

CATALOG = """version: 0.0.1

schemes:
  practical:
    name: "Практическое рассуждение"
    pattern: "Цель G; действие A ведёт к G."
    critical_questions:
      - "Есть ли другие способы достичь {goal}?"

entries:

  - id: R-ONE
    name: { ru: "Первое правило" }
    norm: "Первая норма."
    applicability:
      applies_to: [assistant, user]
      when:
        - "условие первого правила"
      not_when:
        - "исключение первого правила"

  - id: R-TWO
    name: { ru: "Второе правило" }
    norm: "Вторая норма."
    applicability:
      applies_to: [assistant]
"""


def git(repo, *args):
    # core.autocrlf=false: на этой машине он может быть true и подменить блоб
    subprocess.run(
        ["git", "-C", str(repo), "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false",
         "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True, capture_output=True)


class BuildIndexTests(unittest.TestCase):
    def setUp(self):
        # объекты git только для чтения: на Windows обычная очистка может упасть
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.checker = root / "checker"
        self.refs = root / "refs"
        (self.checker / "spec").mkdir(parents=True)
        self.refs.mkdir()
        self.blob = CATALOG.encode("utf-8")
        (self.checker / "spec" / "catalog.yaml").write_bytes(self.blob)
        git(self.checker, "init", "-q")
        git(self.checker, "add", "spec/catalog.yaml")
        git(self.checker, "commit", "-q", "-m", "init")

    def index_text(self):
        return (self.refs / "norms-index.md").read_text(encoding="utf-8")

    def edit_copy(self):
        with (self.refs / "catalog.yaml").open("ab") as copy:
            copy.write(b"#")

    def make_index_stale(self):
        with (self.refs / "norms-index.md").open("a", encoding="utf-8", newline="\n") as index:
            index.write("лишняя строка\n")

    def test_update_copies_blob_bytes(self):
        sha = build_index.update(self.checker, "HEAD", self.refs)
        self.assertEqual((self.refs / "catalog.yaml").read_bytes(), self.blob)
        self.assertRegex(sha, r"^[0-9a-f]{40}$")

    def test_header(self):
        sha = build_index.update(self.checker, "HEAD", self.refs)
        text = self.index_text()
        digest = hashlib.sha256(self.blob).hexdigest()
        self.assertIn(f"Сгенерирован `build_index.py` из `catalog.yaml` версии `0.0.1`, "
                      f"коммит `{sha}`, SHA-256 `{digest}`. Не редактировать.", text)
        self.assertEqual(build_index.read_header(text), ("0.0.1", sha, digest))

    def test_applies_to_line(self):
        build_index.update(self.checker, "HEAD", self.refs)
        lines = self.index_text().splitlines()
        self.assertIn("Применимо к: assistant, user", lines)
        self.assertIn("Применимо к: assistant", lines)

    def test_update_rejects_crlf_blob(self):
        (self.checker / "spec" / "catalog.yaml").write_bytes(self.blob.replace(b"\n", b"\r\n"))
        git(self.checker, "add", "spec/catalog.yaml")
        git(self.checker, "commit", "-q", "-m", "crlf")
        with self.assertRaisesRegex(RuntimeError, "CR"):
            build_index.update(self.checker, "HEAD", self.refs)
        self.assertEqual(list(self.refs.iterdir()), [])

    def test_update_bad_commit(self):
        with self.assertRaises(RuntimeError):
            build_index.update(self.checker, "0000000", self.refs)
        self.assertEqual(list(self.refs.iterdir()), [])

    def test_check_clean(self):
        build_index.update(self.checker, "HEAD", self.refs)
        self.assertEqual(build_index.check(self.refs), [])

    def test_check_edited_copy(self):
        build_index.update(self.checker, "HEAD", self.refs)
        self.edit_copy()
        problems = build_index.check(self.refs)
        self.assertEqual(len(problems), 1)
        self.assertIn("SHA-256", problems[0])
        self.assertNotIn("устарел", problems[0])  # простая пересборка тут не лечит

    def test_check_stale_index(self):
        build_index.update(self.checker, "HEAD", self.refs)
        self.make_index_stale()
        problems = build_index.check(self.refs)
        self.assertEqual(len(problems), 1)
        self.assertIn("устарел", problems[0])

    def test_rebuild_keeps_commit(self):
        sha = build_index.update(self.checker, "HEAD", self.refs)
        before = self.index_text()
        build_index.rebuild(self.refs)
        self.assertEqual(build_index.read_header(self.index_text())[1], sha)
        self.assertEqual(self.index_text(), before)

    def test_rebuild_repairs_stale_index(self):
        build_index.update(self.checker, "HEAD", self.refs)
        self.make_index_stale()
        build_index.rebuild(self.refs)
        self.assertEqual(build_index.check(self.refs), [])

    def test_rebuild_rejects_edited_copy(self):
        build_index.update(self.checker, "HEAD", self.refs)
        self.edit_copy()
        before = (self.refs / "norms-index.md").read_bytes()
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            build_index.rebuild(self.refs)
        self.assertEqual((self.refs / "norms-index.md").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
