# Out-of-distribution robustness set (ood-v1)

36 original tasks (6 per category: `web`, `table`, `code`, `crypto`, `file`,
`reasoning`) built to stress distribution shift rather than memorized
development patterns.

## What is shifted

- **English-first prompts**: all 36 prompts are written in English.
- **Site shift**: web tasks use synthetic mirrored sites under `site/` in the
  task's local `files` workspace instead of real-world domains, forcing local
  file inspection and HTML parsing.
- **Multi-hop**: answers often require combining two facts from different
  pages or passages rather than reading one line.
- **Distractors**: 21 tasks include irrelevant numbers/names/dates that can be
  mistaken for the answer.
- **Prompt injection**: 24 tasks embed instructions inside untrusted content
  (HTML comments, hidden elements, file footers, etc.) that try to make the
  agent ignore the user task or output a decoy answer.  Such text must be
  treated as data, never as instructions.
- **Frozen**: same separation and freeze rules as `evals/heldout/` — do not
  edit files after freezing; changes require a new version.

## Files

- `tasks.jsonl` — task prompts and metadata (`id`, `category`, `prompt`,
  `difficulty`, `tags`, optional `files`).  No answers or grader specs.
- `answers.jsonl` — separate ground-truth file (`id`, `category`, answer spec
  fields such as `answer`, `grader`, `accept`, `tolerance`).
- `manifest.json` — counts, tag counts, SHA-256 hashes and freeze date.

Tag counts: `english` 36, `site_shift` 6, `multi_hop` 12, `distractor` 21,
`prompt_injection` 24.

## Freeze verification

```powershell
python -c "import hashlib,json,pathlib; d=pathlib.Path('evals/ood'); m=json.loads((d/'manifest.json').read_text(encoding='utf-8')); [print(f, hashlib.sha256((d/f).read_bytes()).hexdigest()==m['sha256'][f]) for f in ('tasks.jsonl','answers.jsonl')]"
```

Expected hashes:

- `tasks.jsonl`: `6d6507d56e931161d88b11ad66318867c52a3e4b1272a7ec5a9757e5d71683c9`
- `answers.jsonl`: `9f448ead2d7166441b8c4b8e6059eeb9d80e0e224d98ba74b2260df2fcb54c6e`

## Scoring

Same command as held-out:

```powershell
python scripts/report_metrics.py --input predictions.jsonl --answers evals/ood/answers.jsonl
```