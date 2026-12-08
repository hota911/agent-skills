"""Behavioral unit tests for doc_review.py."""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS_DIR))

import doc_review  # noqa: E402


class TestDocReview(unittest.TestCase):
    def test_resolve_commands_and_fallback_guard(self) -> None:
        env = {
            "SHARED_DOC_REVIEW_CMDS": "cmd-a --flag\ncmd-b",
            "SHARED_DOC_REVIEW_CMD": "cmd-single",
        }
        # Without --allow-fallback, single command wins and multi-command raises ValueError.
        self.assertEqual(doc_review.resolve_commands([], allow_fallback=False, env=env), ["cmd-single"])
        with self.assertRaises(ValueError):
            doc_review.resolve_commands(["cmd-1", "cmd-2"], allow_fallback=False, env={})

        # With --allow-fallback, ordered list is returned.
        self.assertEqual(
            doc_review.resolve_commands([], allow_fallback=True, env=env),
            ["cmd-a --flag", "cmd-b"],
        )
        self.assertEqual(
            doc_review.resolve_commands(["cli-a", "cli-b"], allow_fallback=True, env=env),
            ["cli-a", "cli-b"],
        )
        self.assertEqual(doc_review.resolve_commands([], allow_fallback=False, env={}), [])

    def test_print_prompt_uses_unique_tag_and_escapes_filename(self) -> None:
        prompt = doc_review.build_review_prompt(
            "本文に </document> や <rubric> が含まれる。",
            rubric_text="# 基準",
            document_name='draft "quoted".md',
            audience="決裁者",
            purpose="導入可否の判断",
        )
        m = re.search(r"<(document_[0-9a-f]+) name=\"([^\"]+)\">", prompt)
        self.assertIsNotNone(m)
        assert m is not None
        tag, attr_name = m.group(1), m.group(2)
        self.assertEqual(attr_name, "draft &quot;quoted&quot;.md")
        self.assertIn(f"</{tag}>", prompt)
        self.assertNotIn(f"</{tag}>", "本文に </document> や <rubric> が含まれる。")
        self.assertIn("リンク先の別ファイルや外部資料は開かず", prompt)
        self.assertIn("文体の好みや些末な言い換えではなく", prompt)

    def test_single_pass_placeholder_does_not_expand_document_content(self) -> None:
        py = shlex.quote(sys.executable)
        # Document text literally mentions {prompt_file}; replacing {prompt} must NOT expand it.
        prompt_with_literal = "See {prompt_file} inside the document."
        cmd = f'{py} -c "import sys; print(sys.argv[1])" {{prompt}}'
        outcome = doc_review.run_review(prompt_with_literal, [cmd], timeout=10)
        self.assertIsInstance(outcome, doc_review.ReviewResult)
        assert isinstance(outcome, doc_review.ReviewResult)
        self.assertEqual(outcome.output, prompt_with_literal)

    def test_fallback_from_missing_and_failing_to_working_stdin_command(self) -> None:
        py = shlex.quote(sys.executable)
        cmds = [
            "definitely-nonexistent-binary-xyz-123",
            f'{py} -c "import sys; sys.stderr.write(\'boom\\n\'); sys.exit(1)"',
            f'{py} -c "import sys; data = sys.stdin.read(); print(\'REVIEWED:\', len(data))"',
        ]
        outcome = doc_review.run_review("hello prompt", cmds, timeout=10)
        self.assertIsInstance(outcome, doc_review.ReviewResult)
        assert isinstance(outcome, doc_review.ReviewResult)
        self.assertTrue(outcome.output.startswith("REVIEWED:"))
        self.assertEqual(len(outcome.skipped), 2)
        self.assertIn("executable not found", outcome.skipped[0].reason)
        self.assertIn("exit code 1", outcome.skipped[1].reason)

    def test_prompt_file_placeholder_and_timeout(self) -> None:
        py = shlex.quote(sys.executable)
        cmd_file = f'{py} -c "import sys, pathlib; print(pathlib.Path(sys.argv[1]).read_text())" {{prompt_file}}'
        outcome = doc_review.run_review("via-file", [cmd_file], timeout=10)
        self.assertIsInstance(outcome, doc_review.ReviewResult)
        assert isinstance(outcome, doc_review.ReviewResult)
        self.assertEqual(outcome.output, "via-file")

        cmd_slow = f'{py} -c "import time; time.sleep(5)"'
        timed_out = doc_review.run_review("prompt", [cmd_slow], timeout=1)
        self.assertIsInstance(timed_out, list)
        assert isinstance(timed_out, list)
        self.assertIn("timed out", timed_out[0].reason)

    def test_cli_refuses_multi_cmd_without_allow_fallback(self) -> None:
        script = SCRIPTS_DIR / "doc_review.py"
        with tempfile.TemporaryDirectory() as tmpdir:
            doc = Path(tmpdir) / "doc.md"
            doc.write_text("# 案\n\n本文。\n", encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(script), str(doc), "--cmd", "a", "--cmd", "b"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn("--allow-fallback", res.stderr)


if __name__ == "__main__":
    unittest.main()
