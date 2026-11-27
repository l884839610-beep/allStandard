"""Exercise approval and scope validation through the skill's CLI."""

import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "skills/app-delivery/scripts/check_scope.py"
CONTRACT = "docs/共享 契约.yaml"
SCHEMA = "docs/schema.json"
SOURCE = "src/note.ts"


class DesignApprovalTest(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        (self.root / "docs").mkdir()
        self.contract_digest = self.write(CONTRACT, b"operationId: updateNoteTitle\n")
        self.schema_digest = self.write(SCHEMA, b'{"type": "string"}\n')
        self.design = "docs/design.md"

    def write(self, name, content):
        (self.root / name).write_bytes(content)
        return hashlib.sha256(content).hexdigest()

    def approve(self, document):
        return self.write(self.design, document.encode("utf-8"))

    def document(self, entries=None, source=SOURCE):
        scope = f"```app-files\n{source}\n```\n"
        if entries is None:
            entries = [
                f"{self.contract_digest.upper()}  {CONTRACT}",
                f"{self.schema_digest}  {SCHEMA}",
            ]
        if entries:
            return scope + "\n".join(["```app-design-files", *entries, "```", ""])
        return scope

    def check(self, *args):
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPT), "--root", str(self.root),
             "--design", self.design, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def assert_rejected(self, result, detail):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(detail, result.stderr)

    def test_legacy_design_accepts_the_original_approval_hash(self):
        approval = self.approve(self.document(entries=[]))
        result = self.check("--approved-sha256", approval, "--file", SOURCE)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_stage_record_digest_uses_the_same_scope_and_version_checks(self):
        design_digest = self.approve(self.document())
        new_flag = ("--design-sha256", design_digest)
        result = self.check(*new_flag, "--file", SOURCE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_rejected(self.check(*new_flag, "--file", "src/elsewhere.ts"), "未列入设计清单")
        self.approve(self.document() + "\nChanged design")
        self.assert_rejected(self.check(*new_flag, "--file", SOURCE), "当前设计")

    def test_approved_design_checks_all_children_and_the_candidate_path(self):
        approval = self.approve(self.document())
        result = self.check("--approved-sha256", approval, "--file", SOURCE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已核对子文档：2 个", result.stdout)
        self.assert_rejected(
            self.check("--approved-sha256", approval, "--file", "src/elsewhere.ts"),
            "未列入设计清单",
        )

    def test_change_to_either_child_invalidates_an_unchanged_main_design(self):
        approval = self.approve(self.document())
        for path in (CONTRACT, SCHEMA):
            with self.subTest(path=path):
                original = (self.root / path).read_bytes()
                self.write(path, original + b"\n")
                self.assert_rejected(self.check(), path)
                self.assert_rejected(self.check("--approved-sha256", approval, "--file", SOURCE), path)
                self.write(path, original)

    def test_recording_a_new_child_hash_requires_a_new_main_approval(self):
        approval = self.approve(self.document())
        self.schema_digest = self.write(SCHEMA, b'{"type": "number"}\n')
        revised = self.approve(self.document())
        self.assert_rejected(self.check("--approved-sha256", approval, "--file", SOURCE), "当前设计")
        result = self.check("--approved-sha256", revised, "--file", SOURCE)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_progress_updates_outside_the_manifest_leave_approval_valid(self):
        self.write("docs/board.md", b"Pending verification\n")
        self.write("docs/verification.md", b"R-07-A1: pending\n")
        approval = self.approve(self.document())
        self.write("docs/board.md", b"Verified\n")
        self.write("docs/verification.md", b"R-07-A1: passed\n")
        result = self.check("--approved-sha256", approval, "--file", SOURCE)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_child_is_reported_at_review(self):
        self.approve(self.document(entries=[f"{self.contract_digest}  docs/missing.yaml"]))
        self.assert_rejected(self.check(), "送审子文档缺失")

    def test_child_cannot_be_an_implementation_file(self):
        self.approve(self.document(source=CONTRACT))
        self.assert_rejected(self.check(), "不能同时列入实施文件清单")

    def test_malformed_child_lists_are_rejected_at_review(self):
        digest = self.contract_digest
        invalid_entries = (
            ([f"bad  {CONTRACT}"], "完整 SHA-256"),
            ([f"{digest}  {CONTRACT}"] * 2, "重复路径"),
            ([f"{digest}  {self.design}"], "自己的子文档"),
            ([f"{digest}  ../outside.md"], "路径分段无效"),
        )
        for entries, detail in invalid_entries:
            with self.subTest(entries=entries):
                self.approve(self.document(entries))
                self.assert_rejected(self.check(), detail)

    def test_child_fence_must_be_unique_closed_and_nonempty(self):
        valid = self.document()
        invalid_documents = (
            (valid + f"```app-design-files\n{self.schema_digest}  {SCHEMA}\n```\n", "多个 app-design-files"),
            (valid.removesuffix("```\n"), "缺少结束围栏"),
            (self.document(entries=[]) + "```app-design-files\n```\n", "至少一个子文档"),
        )
        for document, detail in invalid_documents:
            with self.subTest(detail=detail):
                self.approve(document)
                self.assert_rejected(self.check(), detail)

    def test_examples_in_other_fences_do_not_add_child_entries(self):
        example = "````text\n```app-design-files\nexample\n```\n````\n"
        self.approve(example + self.document())
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已核对子文档：2 个", result.stdout)


if __name__ == "__main__":
    unittest.main()
