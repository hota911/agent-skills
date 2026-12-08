# Agent Skills

A collection of custom Agent Skills. See each skill for its environment requirements.
Session Retrospective supports agents that can read the current conversation and local files,
using the user's configured guidance and memory workflow.

## Install

For Claude Code, register the marketplace, then install plugins:

```bash
/plugin marketplace add hota911/agent-skills
/plugin install stacked-prs@hota911-agent-skills
```

For other agents, install the desired directory under `skills/` using that agent's
skill installer. Session Retrospective preserves configured storage and existing
Codex (`~/.codex/retrospectives/`) or Claude Code (`~/.claude/retrospectives/`)
history. New setups without existing history default to
`~/.local/share/session-retrospective/`. It normally proposes new durable rules
around the third occurrence, with exceptions for material risks or explicit requests.

For Codex, install Open in Editor with GitHub CLI's skill command:

```bash
gh skill install hota911/agent-skills skills/open-in-editor --agent codex --scope user
```

## Available Skills

| Skill | Description |
|-------|-------------|
| [delegated-work](skills/delegated-work/) | Take ownership of substantial assignments: ask early, check resources while answers are pending, execute independently, and verify delivery. Works with Claude Code and Codex; adapts to available tools. |
| [open-in-editor](skills/open-in-editor/) | Open a file from the current Git worktree in the user's chosen editor: VS Code (`code`) or Cursor (`cursor`). |
| [stacked-prs](skills/stacked-prs/) | Manage stacked PR branches - split large changes into small, reviewable PRs, update branches after base merge, and cascade changes downstream. |
| [session-retrospective](skills/session-retrospective/) | Run a structured Keep/Problem/Try retrospective at session end, cross-reference past retrospectives for recurring patterns, and propose memory entries, doc updates, and skill candidates. |
| [session-cleanup](skills/session-cleanup/) | Survey Claude Code desktop sessions, archive past scheduled runs and sessions that confirm they are done, and report the rest. Never archives on a merged PR alone. Works only in Claude Code desktop (session-management tools). |
| [shared-doc-writing](skills/shared-doc-writing/) | 他人に読ませて反応を得るための共有文書（検討案、設計案、提案、調査結果、PR 説明、Notion / Google Docs、README、仕様、参照資料）を書く・直すときの考え方。言語に依らない。節は、書き始める前に決めること／冒頭に置くもの／指摘が返る形にする／確かさの書き分け／一覧にするか続いた文にするか／自分の作業経緯は書かない／読み直して削る／出すまでが書く仕事。固定の文書構成や記入欄は持たない（点検の項目は持つ）。場面ごとに references/logic.md（構成と論証・文と記法の点検）、references/updating.md（既にあるものから書く）、references/pull-request.md（PR の説明）、references/review-rubric.md（独立コンテキストの初見読者レビュー基準）、references/sources.md（出典）を読む。機械表層チェック（scripts/doc_lint.py）と汎用レビュー実行スクリプト（scripts/doc_review.py）を含む。単体で入れても壊れる参照は無い。論証と読者負荷の点検は k16shikano 氏の gist に由来する（used with permission）。 |
| [eval-review](skills/eval-review/) | Turn local CSV, JSON, or JSONL files into one self-contained offline HTML page for reviewing evaluation results, with the data embedded or picked from the file each time it opens: compare a current model with candidates (regressions first), decide which candidates to release against stated criteria with a review and a written report, share an experiment's result against a hypothesis with a written report, label fact-check items with keyboard shortcuts and export CSV, or triage feedback by category and status. Python 3 stdlib build; bundles PapaParse and Tabulator (MIT). |

## Design Documents

Design documents for a skill live in that skill's `docs/` directory, not in a repository-level
`docs/`. Example: [eval-review release decision](skills/eval-review/docs/release-design.md).

## Testing Skill Triggering

When a change is meant to fix a skill that was not used, measure triggering under the user's
normal settings: put the version under test in the installed skill directory (back up the
installed `SKILL.md` and restore it afterwards), run each query with
`claude -p --output-format stream-json --verbose` from a scratch Git repository, and count the
`Skill` tool calls for that skill. Deny the commands the skill would run (for example
`--disallowedTools "Bash(code:*)"`) so the test has no side effects. Before the full set, run
one should-trigger query and confirm it is detected. If every query comes out the same (all 0
or all triggered), suspect the test setup first.

skill-creator's `scripts.run_eval` does not measure this on a machine where the skill is
installed. It detects only a temporary copy, written as a command to the `.claude/commands/`
it finds by walking up from the current directory, so the installed skill is chosen instead,
and from under the home directory the copy lands in the user-level `~/.claude/commands/`.
Hiding user-level settings (`--setting-sources project,local`) avoids both, but in
open-in-editor's test (2026-11-26) the copy then triggered on only 1 to 3 of 24 should-trigger
runs, against 24 of 24 for the installed skill under normal settings.

A single prompt does not reproduce a skill skipped in the middle of a longer task. In that
open-in-editor test, both the old and the new description triggered on every should-trigger
query, while the failure being fixed happened after `git worktree add` in a running session.

## License

[MIT](LICENSE)

## Delegated Work

Use `delegated-work` when handing over a substantial assignment, for example:

> 顧客向けの導入比較資料を作って。必要なことは早めに質問し、回答待ちの間も
> 資料と権限の確認を進めてください。方針が揃ったら完成まで任せます。
> 外部への送信は確認してからにしてください。

Install for Claude Code through the marketplace:

```text
/plugin install delegated-work@hota911-agent-skills
```

Or select your agent with the Skills CLI:

```bash
npx skills add https://github.com/hota911/agent-skills --skill delegated-work --agent codex
npx skills add https://github.com/hota911/agent-skills --skill delegated-work --agent claude-code
```

The same Markdown instructions work in both hosts. Nonblocking input, background
execution, subagents, and scheduling depend on actual host capabilities; none are
required or enabled by installation. In turn-based chat, preparation and questions
are interleaved. In plan mode, the skill respects the host's read-only restrictions.
See [interaction patterns](skills/delegated-work/references/interaction-patterns.md),
[attribution](skills/delegated-work/THIRD_PARTY_NOTICES.md), and
[evaluation scenarios](skills/delegated-work/evals/evals.json).

## Shared Doc Writing

`shared-doc-writing` は、長い規範をエージェントの暗記だけで守らせる代わりに、**執筆前ゲート・機械表層チェック・独立コンテキストの初見読者レビュー**の 3 層で文書の品質を保つ仕組みである。

```mermaid
flowchart LR
  A["1. 執筆前ゲート<br/>5点確認・骨子合意またはたたき台"] --> B["本文を執筆・編集"]
  B --> C["2. 機械表層チェック<br/>doc_lint.py / PostToolUse フック"]
  C -->|表層エラー| B
  C -->|重要文書| D["3. 初見読者レビュー<br/>doc_review.py + review-rubric.md"]
  D -->|No 項目を修正| E["全体整合して確定"]
```

| 層 | 使うもの | 役割 |
| --- | --- | --- |
| 1. 執筆前ゲート | [SKILL.md](skills/shared-doc-writing/SKILL.md) / [logic.md](skills/shared-doc-writing/references/logic.md) | 書く前に読者・役割・主題・目標規定文・確かさを揃え、依頼の固まり具合に応じて骨子合意とたたき台先行を切り替える。依頼者しか知らない値の捏造と過剰な基礎用語定義・穴埋め欄を防ぐ |
| 2. 機械表層チェック | [doc_lint.py](skills/shared-doc-writing/scripts/doc_lint.py) | 意味判断の要らない表層（見出しの括弧外読点、CommonMark で壊れる太字、1 行箇条書き間の不要な空行、作業経緯表現、見出し章番号・逆茂木候補の長文警告）を Python 標準ライブラリのみで検査する。`--doc-kind read-through` で長さ目安、`--doc-kind reference` で「未確認」の残留を追加検査する |
| 3. 独立初見レビュー | [doc_review.py](skills/shared-doc-writing/scripts/doc_review.py) / [review-rubric.md](skills/shared-doc-writing/references/review-rubric.md) | 執筆時の会話履歴・元メモ・別ファイル参照を遮断し、対象文書と 8 項目の Yes/No ルーブリックだけを独立コンテキストへ渡して明確な欠陥のみを点検する（冒頭 30 秒・初出定義・捏造・確かさ・付録分離・論理順・読み手配慮・全体整合） |

### 使い方

単体の表層チェックと独立レビュー用プロンプトの生成（ホストのサブエージェントへ渡す場合）は、どちらも外部依存なしで動く。

```bash
# 表層チェック（通読文書なら --doc-kind read-through、README・仕様なら reference）
python3 skills/shared-doc-writing/scripts/doc_lint.py path/to/doc.md --doc-kind read-through

# 会話履歴を遮断したレビュー用プロンプトを出力（サブエージェントへそのまま渡せる）
python3 skills/shared-doc-writing/scripts/doc_review.py path/to/doc.md \
  --audience "決裁者" --purpose "導入方式の判断" --print-prompt

# 外部モデル CLI へ渡す（ツール名はハードコードせず --cmd または SHARED_DOC_REVIEW_CMD で指定）
python3 skills/shared-doc-writing/scripts/doc_review.py path/to/doc.md \
  --audience "専門家" --cmd "my-reviewer-cli -p={prompt}"
```

`doc_review.py` は本文をランダム接尾辞つきの `<document_xxxxxxxx>` タグで囲み、本文中の閉じタグやプレースホルダによる境界崩れを防ぐ。複数コマンドへの自動フォールバックは、機微文書が意図しないモデルへ渡らないよう `--allow-fallback` を明示したときだけ有効になる。

Claude Code ではマーケットプレイスからプラグインとしてインストールすると、スキル本体と `PostToolUse` 表層チェックフック（`doc_lint.py --claude-hook`）がまとめて有効になる。

```text
/plugin marketplace add hota911/agent-skills
/plugin install shared-doc-writing@hota911-agent-skills
```

フックを手動で `.claude/settings.json` へ登録したい場合は、次を追加する（`Edit` 時は編集箇所の前後 1 行のみ、`Write` 時は文書全体を通知し、Frontmatter の `doc_lint: skip`・`doc_type: flow|raw`・`type: log|todo|journal` およびログ・TODO・scratchpad パスは自動除外する。`doc_lint: on` で強制検査できる）。

```json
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
```

スクリプトの単体テストは標準の `unittest` で実行できる。

```bash
python3 -m unittest discover -s skills/shared-doc-writing/scripts/tests -v
```
