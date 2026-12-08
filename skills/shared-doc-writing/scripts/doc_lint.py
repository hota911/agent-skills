#!/usr/bin/env python3
"""Deterministic surface linter for shared-doc-writing Markdown documents.

Checks only high-precision surface and structural patterns that can be verified
mechanically without semantic judgment. Skips YAML frontmatter, fenced and
4-space indented code blocks, inline code spans, HTML comments, and blockquotes
to minimize false positives.

Usage:
  CLI mode:
    python3 doc_lint.py path/to/doc.md [--doc-kind auto|read-through|reference] [--strict] [--json]
  Claude Code PostToolUse hook mode (Edit / Write / MultiEdit):
    python3 doc_lint.py --claude-hook

Hook configuration example (.claude/settings.json):
  {
    "hooks": {
      "PostToolUse": [
        {
          "matcher": "Edit|Write|MultiEdit",
          "hooks": [
            {
              "type": "command",
              "command": "python3 /path/to/shared-doc-writing/scripts/doc_lint.py --claude-hook",
              "timeout": 15
            }
          ]
        }
      ]
    }
  }

Frontmatter opt-out / opt-in:
  - `doc_lint: skip` (or `doc_type: flow|raw`, `type: log|todo|journal`) skips linting.
  - `doc_lint: on` forces linting even when the file has flow/log frontmatter or a log/todo filename.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

DocKindArg = Literal["auto", "read-through", "reference"]
Severity = Literal["error", "warning"]

# Read-through guidelines in SKILL.md are ~2,000 Japanese chars / ~1,000 English words.
# Use a +25% buffer before warning so near-budget drafts are not nagged prematurely.
READ_THROUGH_CHAR_LIMIT = 2500
READ_THROUGH_WORD_LIMIT = 1250
# Heuristic thresholds for Japanese sakamogi-type (over-nested) sentences.
LONG_SENTENCE_CHAR_LIMIT = 140
LONG_SENTENCE_WITH_COMMAS_CHAR_LIMIT = 90
LONG_SENTENCE_COMMA_LIMIT = 5
LONG_SENTENCE_CLAUSE_COMMA_MIN = 3
MIN_JP_CHARS_FOR_SENTENCE_CHECK = 15
MIN_JP_RATIO_FOR_SENTENCE_CHECK = 0.25

MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
HOOK_SKIP_FILENAMES = frozenset({"todo.md", "todo.agent.md", "pomodoro.md", "log.md", "changelog.md"})
HOOK_SKIP_SUFFIXES = (".log.md", "-daily.md", "-mentions.md")
HOOK_SKIP_DIRNAMES = frozenset({"logs", "journal", "raw", "scratch", "scratchpad"})

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
# Require explicit delimiter after digits (e.g. "1. ", "2-1 ") or "第1章" so headings
# like "## 3 つの案" or "## 2026-08-12 追記" are not misclassified as chapter numbers.
CHAPTER_NUM_RE = re.compile(
    r"^(?:\d{1,2}(?:\.\d{1,2})*[.\uff0e]\s+|\d{1,2}-\d{1,2}[.\uff0e]?\s+|\u7b2c\d+\u7ae0\s*)"
)
# CommonMark fences allow 0 to 3 leading spaces.
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
MD_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]+\)")
URL_RE = re.compile(r"https?://\S+")
QUOTED_SPAN_RE = re.compile(
    r"\u300c[^\u300d\n]+\u300d|\u300e[^\u300f\n]+\u300f|\"[^\"\n]+\""
)
JP_PAREN_RE = re.compile(r"\uff08[^\uff09\n]+\uff09")
ASCII_PAREN_RE = re.compile(r"\([^)\n]+\)")
BOLD_SPAN_RE = re.compile(r"\*\*([^*\n]+)\*\*")
BULLET_LINE_RE = re.compile(r"^(\s*)([-*])\s+\S")
ORDERED_LIST_PREFIX_RE = re.compile(r"^\s*\d+\.\s+")
BULLET_PREFIX_RE = re.compile(r"^\s*[-*]\s+")
APPENDIX_HEADING_RE = re.compile(r"^(?:\u4ed8\u9332|Appendix)\b", re.IGNORECASE)
JP_CHAR_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
HIRAGANA_RE = re.compile(r"[\u3040-\u309f]$")
CLAUSE_KANJI_ENDINGS = ("場合", "結果", "一方", "限り", "段階", "時点", "状態", "理由", "前提", "際")
SENTENCE_SPLIT_RE = re.compile(r"(?<=。)|(?<=[.!?])\s+(?=[A-Z\"'`(\u3000-\u9fff])")

PROCESS_HISTORY_PATTERNS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"相談した結果"), "相談した結果", "作業の時系列を削り、決まった事実だけを書く"),
    (
        re.compile(r"(?:調査したところ|調べてみたところ)"),
        "調査したところ",
        "作業の時系列を削り、分かった事実だけを書く",
    ),
)

UNVERIFIED_MARKERS: tuple[str, ...] = (
    "未確認",
    "確かめていない",
    "検証していない",
)
# Exclude meta-instructions that explain how to use unverified markers in rulebooks.
META_UNVERIFIED_RE = re.compile(
    r"未確認と(?:記す|記し|書く|書き|して|する)|未確認の(?:記述|まま)|事実未確認の可能性|(?:確かめていない|検証していない)こと"
)


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: Severity
    line: int | None
    message: str
    excerpt: str = ""


@dataclass(frozen=True)
class Frontmatter:
    skip: bool
    force_lint: bool
    body_start_line: int


def parse_frontmatter(lines: list[str]) -> Frontmatter:
    """Parse simple top-level YAML frontmatter without external dependencies.

    Only unindented top-level `key: value` pairs are read; nested YAML structures
    are ignored. If the opening `---` has no closing `---`, the file is treated
    as having no frontmatter so body checks still run.
    """
    if not lines or lines[0].strip() != "---":
        return Frontmatter(skip=False, force_lint=False, body_start_line=1)

    explicit_skip = False
    auto_skip = False
    force_lint = False
    for idx in range(1, len(lines)):
        raw = lines[idx]
        if raw.strip() == "---":
            skip = explicit_skip or (auto_skip and not force_lint)
            return Frontmatter(skip=skip, force_lint=force_lint, body_start_line=idx + 2)
        # Skip indented lines (nested YAML maps/lists) and comments.
        if not raw or raw[0].isspace() or raw.lstrip().startswith("#"):
            continue
        key, sep, rest = raw.partition(":")
        if not sep:
            continue
        # Strip optional inline comment outside quotes.
        k = key.strip()
        value = rest.split("#", 1)[0].strip().strip("'\"").lower()
        if k == "doc_lint":
            if value in ("skip", "ignore", "off", "false"):
                explicit_skip = True
            elif value in ("on", "true", "force"):
                force_lint = True
        elif k == "doc_type" and value in ("flow", "raw"):
            auto_skip = True
        elif k == "type" and value in ("log", "todo", "journal"):
            auto_skip = True
    return Frontmatter(skip=False, force_lint=False, body_start_line=1)


def should_skip_hook_path(target: Path) -> bool:
    """Return True for logs, TODO lists, journals, and scratch files in PostToolUse hook mode."""
    name_lower = target.name.lower()
    if name_lower in HOOK_SKIP_FILENAMES or name_lower.endswith(HOOK_SKIP_SUFFIXES):
        return True
    return any(part.lower() in HOOK_SKIP_DIRNAMES for part in target.parts[:-1])


def _is_unicode_punct_or_symbol(ch: str) -> bool:
    cat = unicodedata.category(ch)
    return cat.startswith("P") or cat.startswith("S")


def _is_non_ascii_punct(ch: str) -> bool:
    return ord(ch) > 127 and _is_unicode_punct_or_symbol(ch)


def _is_word_char(ch: str) -> bool:
    return bool(ch) and not ch.isspace() and not _is_unicode_punct_or_symbol(ch)


def has_broken_bold_punct(line: str) -> bool:
    """Detect **...** spans that break CommonMark flanking due to inner non-ASCII punctuation."""
    for match in BOLD_SPAN_RE.finditer(line):
        inner = match.group(1)
        start, end = match.span()
        before = line[start - 1] if start > 0 else ""
        after = line[end] if end < len(line) else ""
        if _is_non_ascii_punct(inner[0]) and _is_word_char(before):
            return True
        if _is_non_ascii_punct(inner[-1]) and _is_word_char(after):
            return True
    return False


def strip_inline_syntax(text: str) -> str:
    """Mask inline code and replace Markdown links with visible label text."""
    no_code = INLINE_CODE_RE.sub(" ", text)
    no_links = MD_LINK_RE.sub(r"\1", no_code)
    return URL_RE.sub(" ", no_links)


def _strip_parens(text: str) -> str:
    return ASCII_PAREN_RE.sub("", JP_PAREN_RE.sub("", text))


def _count_comma_kinds(sentence_no_parens: str) -> tuple[int, int, int]:
    """Return (total_commas, clause_commas, noun_commas) for a Japanese sentence."""
    parts = sentence_no_parens.split("、")
    if len(parts) <= 1:
        return (0, 0, 0)
    clause_commas = 0
    noun_commas = 0
    for seg in parts[:-1]:
        trimmed = seg.rstrip()
        if not trimmed:
            continue
        if HIRAGANA_RE.search(trimmed) or trimmed.endswith(CLAUSE_KANJI_ENDINGS):
            clause_commas += 1
        else:
            noun_commas += 1
    return (len(parts) - 1, clause_commas, noun_commas)


def _is_overlong_japanese_sentence(sentence: str) -> tuple[bool, int]:
    """Check whether `sentence` is a Japanese sakamogi-type long sentence candidate.

    Returns (is_flagged, commas_outside_parens). Skips mixed-language English sentences
    that merely quote a short Japanese label, and skips flat noun catalogs (`A、B、C、D`).
    """
    compact = re.sub(r"\s+", "", sentence)
    if not compact:
        return (False, 0)
    jp_count = len(JP_CHAR_RE.findall(compact))
    if jp_count < MIN_JP_CHARS_FOR_SENTENCE_CHECK:
        return (False, 0)
    if jp_count / len(compact) < MIN_JP_RATIO_FOR_SENTENCE_CHECK:
        return (False, 0)

    no_parens = _strip_parens(sentence)
    total_commas, clause_commas, noun_commas = _count_comma_kinds(no_parens)

    if len(sentence) > LONG_SENTENCE_CHAR_LIMIT:
        # Exempt flat item catalogs (e.g. schema column lists) with at most 1 topic comma.
        if clause_commas <= 1 and noun_commas >= 3:
            return (False, total_commas)
        return (True, total_commas)

    if (
        len(sentence) >= LONG_SENTENCE_WITH_COMMAS_CHAR_LIMIT
        and total_commas >= LONG_SENTENCE_COMMA_LIMIT
        and clause_commas >= LONG_SENTENCE_CLAUSE_COMMA_MIN
    ):
        return (True, total_commas)

    return (False, total_commas)


def _truncate(text: str, limit: int = 60) -> str:
    compact = " ".join(text.split())
    return compact if len(compact) <= limit else compact[: limit - 1] + "…"


def lint_markdown(
    text: str,
    *,
    doc_kind: DocKindArg = "auto",
) -> list[Finding]:
    """Lint Markdown text and return deterministic surface findings."""
    lines = text.splitlines()
    fm = parse_frontmatter(lines)
    if fm.skip:
        return []

    check_unverified = doc_kind == "reference"
    check_length = doc_kind == "read-through"

    findings: list[Finding] = []

    in_fence = False
    fence_char = ""
    fence_len = 0
    in_html_comment = False
    in_appendix = False
    prev_was_blank_or_indented_code = True
    in_list_context = False

    body_chunks: list[str] = []
    # Track visible lines for blank-line-in-list detection: (line_no, raw_line, is_ignored)
    visible_lines: list[tuple[int, str, bool]] = []

    for line_no in range(fm.body_start_line, len(lines) + 1):
        raw = lines[line_no - 1]

        if in_fence:
            visible_lines.append((line_no, raw, True))
            m_close = FENCE_RE.match(raw)
            if m_close:
                token = m_close.group(1)
                if token[0] == fence_char and len(token) >= fence_len and raw.strip() == token:
                    in_fence = False
            continue

        m_fence = FENCE_RE.match(raw)
        if m_fence:
            in_fence = True
            token = m_fence.group(1)
            fence_char = token[0]
            fence_len = len(token)
            in_list_context = False
            prev_was_blank_or_indented_code = False
            visible_lines.append((line_no, raw, True))
            continue

        if in_html_comment:
            visible_lines.append((line_no, raw, True))
            if "-->" in raw:
                in_html_comment = False
            continue

        stripped = raw.strip()
        if stripped.startswith("<!--"):
            visible_lines.append((line_no, raw, True))
            if "-->" not in stripped:
                in_html_comment = True
            continue

        # 4-space or tab-indented code block (outside a list item continuation).
        if (raw.startswith("    ") or raw.startswith("\t")) and stripped and not in_list_context and prev_was_blank_or_indented_code:
            visible_lines.append((line_no, raw, True))
            prev_was_blank_or_indented_code = True
            continue

        visible_lines.append((line_no, raw, False))

        if not stripped:
            prev_was_blank_or_indented_code = True
            continue

        prev_was_blank_or_indented_code = False

        # Skip blockquotes entirely (quoted text belongs to its original author).
        if stripped.startswith(">"):
            in_list_context = False
            continue

        # Track whether we are inside a list so indented continuations are not treated as code.
        if BULLET_LINE_RE.match(raw) or ORDERED_LIST_PREFIX_RE.match(raw):
            in_list_context = True
        elif not raw[0].isspace():
            in_list_context = False

        # Check headings.
        m_heading = HEADING_RE.match(raw)
        if m_heading:
            hashes, title = m_heading.group(1), m_heading.group(2).strip()
            level = len(hashes)
            if level == 2:
                in_appendix = bool(APPENDIX_HEADING_RE.match(title))
            title_clean = strip_inline_syntax(title)
            title_unquoted = QUOTED_SPAN_RE.sub(" ", title_clean)
            title_core = _strip_parens(title_unquoted)
            if "、" in title_core:
                findings.append(
                    Finding(
                        rule="heading-comma",
                        severity="error",
                        line=line_no,
                        message="見出しに読点（、）を入れない。2つの要素を並べているなら1つに絞るか上位語でまとめる。",
                        excerpt=_truncate(raw),
                    )
                )
            if level >= 2 and CHAPTER_NUM_RE.match(title_clean):
                findings.append(
                    Finding(
                        rule="heading-number",
                        severity="warning",
                        line=line_no,
                        message="節見出しに章番号がある。節の増減で番号や参照がずれやすいため、長い章で位置を示す目的でなければ節名のみを検討する（付ける場合は編集時に必ず振り直す）。",
                        excerpt=_truncate(raw),
                    )
                )
            for pattern, label, hint in PROCESS_HISTORY_PATTERNS:
                if pattern.search(title_unquoted):
                    findings.append(
                        Finding(
                            rule="process-history",
                            severity="error",
                            line=line_no,
                            message=f"作業経緯表現「{label}」が見出しにある。{hint}。",
                            excerpt=_truncate(raw),
                        )
                    )
            if not in_appendix:
                body_chunks.append(title_clean)
            continue

        is_table_line = stripped.startswith("|") and "|" in stripped[1:]
        if not in_appendix and not re.fullmatch(r"[-*_]{3,}", stripped):
            body_chunks.append(strip_inline_syntax(raw))

        clean_no_code = INLINE_CODE_RE.sub(" ", raw)
        if has_broken_bold_punct(clean_no_code):
            findings.append(
                Finding(
                    rule="broken-bold-punct",
                    severity="error",
                    line=line_no,
                    message=(
                        "太字の ** の内側に全角約物が接して直後に文字が続くと CommonMark で壊れる。"
                        "約物を ** の外に出すか（例：「**中身**」・**見出し**。）、閉じ ** の直後に空白を入れる。"
                    ),
                    excerpt=_truncate(raw),
                )
            )

        clean_prose = strip_inline_syntax(raw)
        clean_unquoted = QUOTED_SPAN_RE.sub(" ", clean_prose)

        for pattern, label, hint in PROCESS_HISTORY_PATTERNS:
            if pattern.search(clean_unquoted):
                findings.append(
                    Finding(
                        rule="process-history",
                        severity="error",
                        line=line_no,
                        message=f"作業経緯表現「{label}」がある。{hint}。",
                        excerpt=_truncate(raw),
                    )
                )

        if check_unverified:
            unverified_target = META_UNVERIFIED_RE.sub(" ", clean_unquoted)
            for marker in UNVERIFIED_MARKERS:
                if marker in unverified_target:
                    findings.append(
                        Finding(
                            rule="unverified-in-stock",
                            severity="error",
                            line=line_no,
                            message=(
                                f"残り続ける文書に「{marker}」がある。マージ前に出典で確かめるか、"
                                "本文から外して PR 説明・Issue へ出す。"
                            ),
                            excerpt=_truncate(raw),
                        )
                    )
                    break

        # Japanese long sentence / sakamogi-type candidate check (includes long bullet prose).
        if not is_table_line:
            sentence_source = ORDERED_LIST_PREFIX_RE.sub("", BULLET_PREFIX_RE.sub("", clean_prose))
            if JP_CHAR_RE.search(sentence_source):
                for sentence in SENTENCE_SPLIT_RE.split(sentence_source):
                    s = sentence.strip()
                    if not s:
                        continue
                    flagged, commas_outside_parens = _is_overlong_japanese_sentence(s)
                    if flagged:
                        findings.append(
                            Finding(
                                rule="long-sentence",
                                severity="warning",
                                line=line_no,
                                message=(
                                    f"1文が長い（{len(s)}字・括弧外の読点{commas_outside_parens}個）。"
                                    "逆茂木型になっていないか確かめ、文の分割か修飾先の前出しを検討する。"
                                ),
                                excerpt=_truncate(s),
                            )
                        )

    # Check unnecessary single blank lines between simple single-line bullets at the same indent.
    for idx in range(1, len(visible_lines) - 1):
        _, prev_raw, prev_ignored = visible_lines[idx - 1]
        cur_no, cur_raw, cur_ignored = visible_lines[idx]
        _, next_raw, next_ignored = visible_lines[idx + 1]
        if prev_ignored or cur_ignored or next_ignored or cur_raw.strip() != "":
            continue
        m_prev = BULLET_LINE_RE.match(prev_raw)
        m_next = BULLET_LINE_RE.match(next_raw)
        if not (m_prev and m_next):
            continue
        if m_prev.group(1) != m_next.group(1) or m_prev.group(2) != m_next.group(2):
            continue
        # Skip loose multi-paragraph list items where the next bullet has an indented continuation.
        if idx + 2 < len(visible_lines):
            _, after_next_raw, after_next_ignored = visible_lines[idx + 2]
            if (
                not after_next_ignored
                and after_next_raw.strip()
                and not BULLET_LINE_RE.match(after_next_raw)
                and after_next_raw.startswith(m_next.group(1) + "  ")
            ):
                continue
        findings.append(
            Finding(
                rule="blank-line-in-list",
                severity="error",
                line=cur_no,
                message="箇条書きの項目のあいだに不要な空行がある。1行項目の列挙では空行を入れない。",
                excerpt=f"{_truncate(prev_raw, 25)} / {_truncate(next_raw, 25)}",
            )
        )

    # Length budget check runs only when --doc-kind read-through is explicitly requested.
    if check_length:
        body_text = "\n".join(body_chunks)
        compact_body = re.sub(r"\s+", "", body_text)
        jp_chars = len(JP_CHAR_RE.findall(compact_body))
        if jp_chars >= 50:
            if len(compact_body) > READ_THROUGH_CHAR_LIMIT:
                findings.append(
                    Finding(
                        rule="length-budget",
                        severity="warning",
                        line=None,
                        message=(
                            f"付録を除く本文が約 {len(compact_body)} 字ある（通読文書の目安は 2,000 字）。"
                            "結論と主要な数字だけ本文に残し、詳細を付録か別文書へ移すことを検討する。"
                        ),
                    )
                )
        else:
            words = re.findall(r"\b\w+\b", body_text)
            if len(words) > READ_THROUGH_WORD_LIMIT:
                findings.append(
                    Finding(
                        rule="length-budget",
                        severity="warning",
                        line=None,
                        message=(
                            f"Body excluding appendix is ~{len(words)} words (read-through guideline: ~1,000 words). "
                            "Keep conclusion and key figures in the main body and move details to an appendix."
                        ),
                    )
                )

    findings.sort(key=lambda item: (item.line if item.line is not None else 10**9, item.rule))
    return findings


def _edited_line_range(text: str, new_string: str) -> tuple[int, int] | None:
    """Locate the unique line span of `new_string` inside `text` for scoped Edit hook feedback."""
    if not new_string:
        return None
    pos = text.find(new_string)
    if pos == -1 or text.find(new_string, pos + 1) != -1:
        return None
    start_line = text.count("\n", 0, pos) + 1
    end_line = start_line + new_string.count("\n")
    return (max(1, start_line - 1), end_line + 1)


def format_findings(findings: list[Finding], path_label: str) -> str:
    lines = [f"{path_label}: {len(findings)} 件の表層チェック指摘（shared-doc-writing）"]
    for item in findings:
        loc = f"L{item.line}" if item.line is not None else "全体"
        suffix = f" | {item.excerpt}" if item.excerpt else ""
        lines.append(f"- [{item.severity}:{item.rule}] {loc}: {item.message}{suffix}")
    return "\n".join(lines)


def run_claude_hook() -> int:
    """Claude Code PostToolUse hook handler for Edit/Write/MultiEdit."""
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError) as exc:
        print(f"doc_lint hook error: invalid JSON on stdin: {exc}", file=sys.stderr)
        return 1
    if not isinstance(payload, dict):
        print("doc_lint hook error: expected JSON object on stdin", file=sys.stderr)
        return 1

    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str):
        return 0

    target = Path(os.path.realpath(file_path))
    if target.suffix.lower() not in MARKDOWN_SUFFIXES or not target.is_file():
        return 0

    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"doc_lint hook error: failed to read {target}: {exc}", file=sys.stderr)
        return 1

    fm = parse_frontmatter(text.splitlines())
    if fm.skip or (not fm.force_lint and should_skip_hook_path(target)):
        return 0

    findings = lint_markdown(text, doc_kind="auto")

    # For Edit, scope feedback to the edited region so touching 1 line does not dump pre-existing findings.
    if payload.get("tool_name") == "Edit" and isinstance(tool_input.get("new_string"), str):
        span = _edited_line_range(text, tool_input["new_string"])
        if span is not None:
            lo, hi = span
            findings = [f for f in findings if f.line is not None and lo <= f.line <= hi]

    if not findings:
        return 0

    shown = findings[:15]
    summary = format_findings(shown, target.name)
    if len(findings) > len(shown):
        summary += f"\n（ほか {len(findings) - len(shown)} 件。全件は doc_lint.py で確認）"

    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": summary,
            }
        },
        sys.stdout,
        ensure_ascii=False,
    )
    sys.stdout.write("\n")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic surface linter for shared-doc-writing Markdown documents."
    )
    parser.add_argument("path", nargs="?", help="Path to Markdown file to lint.")
    parser.add_argument(
        "--doc-kind",
        choices=("auto", "read-through", "reference"),
        default="auto",
        help=(
            "Document kind: 'auto' runs only kind-independent checks; "
            "'read-through' adds length-budget (~2,000 JP chars / ~1,000 EN words); "
            "'reference' adds unverified-in-stock check."
        ),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 on warnings as well as errors.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit findings as JSON.",
    )
    parser.add_argument(
        "--claude-hook",
        action="store_true",
        help="Run as a Claude Code PostToolUse hook reading JSON from stdin.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.claude_hook:
        return run_claude_hook()

    if not args.path:
        parser.error("path is required unless --claude-hook is set.")

    target = Path(args.path)
    if not target.is_file():
        print(f"error: file not found: {target}", file=sys.stderr)
        return 2

    text = target.read_text(encoding="utf-8")
    findings = lint_markdown(text, doc_kind=args.doc_kind)

    if args.json:
        json.dump([asdict(f) for f in findings], sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    elif findings:
        print(format_findings(findings, str(target)))

    has_failure = any(f.severity == "error" or args.strict for f in findings)
    return 1 if has_failure else 0


if __name__ == "__main__":
    sys.exit(main())
