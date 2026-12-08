"""Behavioral unit tests for doc_lint.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS_DIR))

import doc_lint  # noqa: E402


class TestDocLintRules(unittest.TestCase):
    def test_clean_document_has_no_findings(self) -> None:
        doc = """# 問い合わせ自動化の検討案

- 対象：カスタマーサポート責任者
- 目的：初期検証の方式を決める

負荷試験が通る限り、案B（下書き生成＋人による送信）を採る。

## 検討した3つの案

- **案A**：検索の改善だけを行う。
- **案B**：生成モデルで下書きを作り、人が確認して送る。

範囲は 2026–2027 年の運用を対象とする。

> 引用文の中では「正面から扱う」や——ダッシュ——が出てきても指摘しない。

```markdown
## 1. コードブロック内の見出し、読点あり
相談した結果、多角的に検証した。
```

~~~text
## 2. チルダフェンス内の見出し、読点あり
調査したところ、問題があった。
~~~~
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="read-through")
        self.assertEqual(findings, [])

    def test_english_document_has_no_japanese_false_positives(self) -> None:
        doc = """# Migration Plan

- Target: Platform engineering team

Use the `--strict` flag — it catches warnings in CI as well as errors without slowing down the pipeline, and every engineer on the team can run the exact same command locally before opening a pull request.

## Rollout Steps

- **Step A**: Enable checks in dry-run mode across repositories.
- **Step B**: Turn on blocking mode for new documents.
- **Step C**: Review metrics after two weeks.
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="read-through")
        self.assertEqual(findings, [])

    def test_mixed_english_and_japanese_labels_has_no_false_long_sentence(self) -> None:
        doc = """# Subagent Brief

Before editing, read the repository's AGENTS.md (root) and project docs, keep user notes untouched, and verify every changed file before opening a draft pull request in the 「作業メモ」 directory.

- Checkbox 「全市場」 adds a summary row. When turned on, include total figures across all segments and keep badge 「未決」 visible until reviewed by the team lead.
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="auto")
        self.assertEqual(findings, [])

    def test_flat_noun_enumerations_do_not_trigger_long_sentence(self) -> None:
        doc = """# スキーマと出典

README、仕様、設計の文書、コードのコメントのように残り続けるものに「確かめていない」と書くと、マージ後も「著者は中身が正しいかを知らない」と言い続けることになり、確かめる手間を読者に回す。

比べる列は、得意先、納入先、ユーザ、品目、品名、規格、注文番号、受注日、希望納期、確定納期、出荷予定日、受注数、単位、単価、金額、摘要の16項目である。

根拠は、総務省「税金の控除について」、国税庁「控除の計算と手続き」、国税庁「基礎控除と所得控除」、自治体「申請の手引き」、財務省「税制改正の概要」である。
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="auto")
        self.assertEqual(findings, [])

    def test_heading_comma_ignores_parenthetical_metadata_and_quotes(self) -> None:
        doc = """# シミュレーションのモック案（たたき台、2026-12-04）

## 時間料金とパック（ミニバン、税込）

## 講演「その構成図に、AIエージェントは描かれていますか」

## 明細を足す、分ける、外す決まり
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="auto")
        self.assertEqual([(f.rule, f.line) for f in findings], [("heading-comma", 7)])

    def test_heading_comma_chapter_number_and_heading_banned_phrase(self) -> None:
        doc = """# タイトル、読点あり

## 1. 背景

## 2-1. 数字と、その確かさ

## 3 つの案

## 10 分で読む要点

## 2026-08-12 追記

## 相談した結果
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="auto")
        rules = [(f.rule, f.line) for f in findings]
        self.assertIn(("heading-comma", 1), rules)
        self.assertIn(("heading-number", 3), rules)
        self.assertIn(("heading-number", 5), rules)
        self.assertIn(("heading-comma", 5), rules)
        self.assertIn(("process-history", 13), rules)
        # heading-number is advisory (warning) so long structured docs can opt in.
        self.assertTrue(
            all(f.severity == "warning" for f in findings if f.rule == "heading-number")
        )
        # Non-chapter numeric headings must not be flagged.
        flagged_lines = {f.line for f in findings if f.rule == "heading-number"}
        self.assertNotIn(7, flagged_lines)
        self.assertNotIn(9, flagged_lines)
        self.assertNotIn(11, flagged_lines)

    def test_broken_bold_punct(self) -> None:
        doc = """# 見出し

これは**「引用」**である。
これは**本当に？**です。
正しい書き方は「**中身**」である。
- **対象**：冒頭の太字ラベルも許可する。
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="auto")
        rules = [(f.rule, f.line) for f in findings]
        self.assertEqual(
            rules,
            [("broken-bold-punct", 3), ("broken-bold-punct", 4)],
        )

    def test_blank_line_between_simple_bullets_flagged(self) -> None:
        doc = """# 箇条書きの検証

## 項目

- 項目1

- 項目2
- 項目3
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="auto")
        rules = [(f.rule, f.line) for f in findings]
        self.assertEqual(rules, [("blank-line-in-list", 6)])

    def test_process_history_skips_quotes_code_and_html_comments(self) -> None:
        doc = """# 報告

## 概要

相談した結果、方式Bに決めた。
調査したところ、遅延の原因はキャッシュだった。
引用符の「相談した結果」や『調べてみたところ』や "調査したところ" は対象外。
インラインコードの `相談した結果` も対象外。

    相談した結果、4スペース字下げコードブロック内は対象外。

<!--
相談した結果、HTML コメント内も対象外。
-->
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="auto")
        self.assertEqual([(f.rule, f.line) for f in findings], [
            ("process-history", 5),
            ("process-history", 6),
        ])

    def test_unverified_marker_only_checked_in_reference_kind(self) -> None:
        doc = """# 運用手順

この設定値は未確認である。
執筆中に根拠の不足が分かったら、追加で確かめるか、未確認と記す。
マージされて残り続ける文書とコードには、未確認の記述を置かない。
確かめたことと確かめていないことの区別を保つ。
"""
        ref_findings = doc_lint.lint_markdown(doc, doc_kind="reference")
        self.assertEqual([(f.rule, f.line) for f in ref_findings], [("unverified-in-stock", 3)])

        auto_findings = doc_lint.lint_markdown(doc, doc_kind="auto")
        self.assertEqual(auto_findings, [])

        rt_findings = doc_lint.lint_markdown(doc, doc_kind="read-through")
        self.assertEqual(rt_findings, [])

    def test_length_budget_excludes_appendix_and_code_and_skips_auto(self) -> None:
        long_para = "あ" * 100 + "。\n"
        main_body = "# 検討案\n\n## 本文\n\n" + (long_para * 27)
        findings = doc_lint.lint_markdown(main_body, doc_kind="read-through")
        self.assertIn("length-budget", [f.rule for f in findings])
        # auto mode must not emit length-budget.
        self.assertNotIn("length-budget", [f.rule for f in doc_lint.lint_markdown(main_body, doc_kind="auto")])

        with_appendix = "# 検討案\n\n## 本文\n\n" + (long_para * 10) + "\n## 付録\n\n" + (long_para * 30)
        self.assertNotIn(
            "length-budget",
            [f.rule for f in doc_lint.lint_markdown(with_appendix, doc_kind="read-through")],
        )

        with_large_code = (
            "# 検討案\n\n## 本文\n\n"
            + (long_para * 5)
            + "\n```text\n"
            + (long_para * 30)
            + "```\n"
        )
        self.assertNotIn(
            "length-budget",
            [f.rule for f in doc_lint.lint_markdown(with_large_code, doc_kind="read-through")],
        )

    def test_long_sentence_in_prose_and_bullets_is_warning(self) -> None:
        doc = """# 検証

## 節

一、二、三、四、五、六の条件がすべて同時に重なってしまい、さらに前置修飾節が主語の前に何段も積み上がると、初めてこの仕様を読む開発者は文末の述語に到達するまで何の話か分からなくなり、理解に余計な負荷がかかる。

- 箇条書きであっても、一、二、三、四、五、六のように読点を重ねて長い説明を一文に詰め込むと、同じように読みにくくなり、初めてこの文書を読む開発者が文の主語や結論を最後まで見失ってしまう原因になる。
"""
        findings = doc_lint.lint_markdown(doc, doc_kind="auto")
        self.assertEqual([(f.rule, f.severity, f.line) for f in findings], [
            ("long-sentence", "warning", 5),
            ("long-sentence", "warning", 7),
        ])

    def test_frontmatter_skip_and_unclosed_frontmatter(self) -> None:
        skipped = """---
nested:
  doc_lint: skip
doc_lint: skip # opt-out
---
## 1. 相談した結果、決めた
"""
        self.assertEqual(doc_lint.lint_markdown(skipped, doc_kind="auto"), [])

        nested_only = """---
nested:
  doc_lint: skip
---
## 1. 背景
"""
        self.assertEqual([f.rule for f in doc_lint.lint_markdown(nested_only, doc_kind="auto")], ["heading-number"])

        unclosed = """---
title: unclosed
## 1. 背景
"""
        self.assertEqual([f.rule for f in doc_lint.lint_markdown(unclosed, doc_kind="auto")], ["heading-number"])

        flow_doc = """---
doc_type: flow
---
## 1. 相談した結果、決めた
"""
        self.assertEqual(doc_lint.lint_markdown(flow_doc, doc_kind="auto"), [])

        log_doc = """---
type: log
---
## 2026-12-01、変更の記録
"""
        self.assertEqual(doc_lint.lint_markdown(log_doc, doc_kind="auto"), [])

        forced_flow_doc = """---
doc_type: flow
doc_lint: on
---
## 1. 背景
"""
        self.assertEqual([f.rule for f in doc_lint.lint_markdown(forced_flow_doc, doc_kind="auto")], ["heading-number"])


class TestDocLintHookAndCLI(unittest.TestCase):
    def test_claude_hook_write_edit_scoping_and_invalid_json(self) -> None:
        script = SCRIPTS_DIR / "doc_lint.py"
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            doc = base / "proposal.MARKDOWN"
            doc.write_text("# 案\n\n## 1. 古い見出し、読点あり\n\n## 新しい節\n\nここは問題ない。\n", encoding="utf-8")

            # Write checks the whole file.
            write_payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(doc)}})
            res = subprocess.run(
                [sys.executable, str(script), "--claude-hook"],
                input=write_payload,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0)
            ctx = json.loads(res.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("heading-comma", ctx)
            self.assertIn("heading-number", ctx)

            # Edit touching only the clean line does not dump pre-existing findings from L3.
            edit_payload = json.dumps(
                {
                    "tool_name": "Edit",
                    "tool_input": {"file_path": str(doc), "new_string": "ここは問題ない。"},
                }
            )
            edit_res = subprocess.run(
                [sys.executable, str(script), "--claude-hook"],
                input=edit_payload,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(edit_res.returncode, 0)
            self.assertEqual(edit_res.stdout.strip(), "")

            # Invalid JSON reports to stderr and exits 1.
            bad_json = subprocess.run(
                [sys.executable, str(script), "--claude-hook"],
                input="{broken",
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad_json.returncode, 1)
            self.assertIn("invalid JSON", bad_json.stderr)

            # Hook skips operational logs, TODO lists, and scratchpad files unless doc_lint: on.
            for rel_skip in ("TODO.md", "AGENTS.log.md", "logs/2026-12-01.md", "scratchpad/brief.md"):
                skip_path = base / rel_skip
                skip_path.parent.mkdir(parents=True, exist_ok=True)
                skip_path.write_text("# 悪い、見出し\n\n相談した結果、決めた。\n", encoding="utf-8")
                skip_res = subprocess.run(
                    [sys.executable, str(script), "--claude-hook"],
                    input=json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(skip_path)}}),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(skip_res.returncode, 0)
                self.assertEqual(skip_res.stdout.strip(), "", msg=f"expected hook skip for {rel_skip}")

            forced_todo = base / "TODO.md"
            forced_todo.write_text("---\ndoc_lint: on\n---\n# 悪い、見出し\n", encoding="utf-8")
            forced_res = subprocess.run(
                [sys.executable, str(script), "--claude-hook"],
                input=json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(forced_todo)}}),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(forced_res.returncode, 0)
            self.assertIn("heading-comma", forced_res.stdout)

    def test_cli_exit_codes_for_warning_vs_error_and_strict(self) -> None:
        script = SCRIPTS_DIR / "doc_lint.py"
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "doc.md"
            p.write_text(
                "# 検証\n\n一、二、三、四、五、六の条件がすべて同時に重なってしまい、さらに前置修飾節が主語の前に何段も積み上がると、初めてこの仕様を読む開発者は文末の述語に到達するまで何の話か分からなくなり、理解に余計な負荷がかかる。\n",
                encoding="utf-8",
            )
            # Warning alone exits 0 unless --strict is set.
            warn_ok = subprocess.run(
                [sys.executable, str(script), str(p), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(warn_ok.returncode, 0)
            self.assertEqual(json.loads(warn_ok.stdout)[0]["severity"], "warning")

            warn_strict = subprocess.run(
                [sys.executable, str(script), str(p), "--strict"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(warn_strict.returncode, 1)

            p.write_text("# 悪い、見出し\n", encoding="utf-8")
            err = subprocess.run(
                [sys.executable, str(script), str(p), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(err.returncode, 1)
            self.assertEqual(json.loads(err.stdout)[0]["rule"], "heading-comma")


if __name__ == "__main__":
    unittest.main()
