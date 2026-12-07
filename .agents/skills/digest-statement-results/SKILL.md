---
name: digest-statement-results
description: Diagnose and digest one report's extracted or manually edited financial statements, repairing report-specific extraction issues through export_edit when appropriate.
---

# Digest statement results

Use this skill when a report's balance sheet, income statement, or cash-flow statement needs digestion, a `digest_*.py` check fails, or extracted rows need report-specific correction. Work on the requested hash/report only unless the user asks for a batch.

## Identify the source

- Read the report's `pdf_hash`, `local_path`, `stock_code`, `reporting_date`, `digestion_stage`, statement Markdown, and extraction/digestion reports from `LineItemStorage`.
- Set the terminal tab title to the report's stock code as soon as it is identified: `printf '\033]0;%s\007' "$stock_code"`.
- Determine whether digestion will use the in-database extraction or the `export_edit` manual override. `load_exported_markdown` only activates when the full canonical `.bs.md`, `.is.md`, and `.cf.md` set exists for the same stock/date/hash; a partial set is ignored.
- Inspect existing exports before editing. Preserve user changes and do not overwrite a later successful result without a specific reason.
- For database-sourced extraction, the original statement Markdown is the input to the digesters. For manual exports, the files under `export_edit/<last_two_digits>/<stock_code>/` are the input.

## Diagnose before changing anything

Run only the applicable targeted checker(s), first in dry-run mode:

```sh
.venv/bin/python digest_bs.py --hash <pdf_hash> --dry-run --equation
.venv/bin/python digest_is.py --hash <pdf_hash> --dry-run --equation
.venv/bin/python digest_cf.py --hash <pdf_hash> --dry-run --equation
```

Use the project's configured Python environment and `DATABASE_URL`. Omit unrelated statement commands. Read the full JSON failure, equation terms, `unmapped_rows`, fuzzy matches, amount unit, and stored statement values. Check whether the failure is caused by a transcription/label error, an unsupported but valid disclosure, a period/column/unit/sign issue, a wrong chart match, or a genuine source-statement inconsistency. Do not assume a balancing difference belongs to the first plausible row; reconcile all reported adjustments and subtotals against the statement.

When the failure depends on source wording or amount placement, inspect the relevant source PDF page(s). Verify the registered PDF's MD5 before treating it as the source. Use the manual consolidated statement extraction skill if complete manual transcription or visual review of all three statements is needed.

## Choose the narrowest durable correction

- For OCR/extraction mistakes or a one-report label/value error, correct the report's canonical manual Markdown override under `export_edit/<last_two_digits>/<stock_code>/`, using the `exported_markdown.exported_markdown_paths(...)` convention. Preserve the actual source meaning, current and comparative periods, units, signs, blanks/dashes, and provenance.
- For every valid unmapped disclosure, search `line-item-chart.txt` for an existing semantically equivalent item and inspect its chart parent and accounting section. If no suitable item exists, decide whether the source caption is a broadly valid synonym for an existing chart item. Add a chart alias under the correct item ID when it is; retain the source wording in the report export and add a nearby note when helpful. When the same caption appears in different accounting sections, use the active parent section to distinguish the correct item IDs and preserve each disclosure separately. Use a specific chart item when the disclosure is materially distinct; do not force it into an unrelated “other” item just to balance a subtotal. Keep genuinely unsupported rows unmapped and explain their effect on equations.
- Because the manual override is all-or-nothing, ensure all three statement files are present and complete. For statements that need no correction, reuse their verified database Markdown; do not create placeholders or silently drop rows. If the missing statements cannot be verified from stored extraction, manually extract them from the PDF rather than activating a partial override.
- If correcting an extracted bad item name to a canonical chart caption is necessary, use it only when the source caption has the same meaning; retain the source wording in a nearby note/comment when useful. Never rename a valid source item merely to make an equation pass.
- For a one-off accounting presentation, prefer a report-local Markdown correction or a tightly scoped source-hash exception, with evidence and an explanation. Do not weaken tolerances or alter a shared equation to fit one report.
- Change `line-item-chart.txt`, `statement_digestion.py`, `digest_bs.py`, `digest_is.py`, or `digest_cf.py` only when the issue demonstrates a reusable semantic/matching/checker bug or a broadly valid chart synonym. Keep that change narrow and validate the affected report plus relevant neighboring cases when practical. Do not add a global alias from a single report unless the alias is genuinely a broadly valid synonym.
- Preserve the source rows and existing exports; do not store report-specific transcript data in `extract.py` maps.

Canonical exports are:

```text
export_edit/<last_two_digits>/<stock_code>/<stock_code>.<reporting_date>.<pdf_hash>.bs.md
export_edit/<last_two_digits>/<stock_code>/<stock_code>.<reporting_date>.<pdf_hash>.is.md
export_edit/<last_two_digits>/<stock_code>/<stock_code>.<reporting_date>.<pdf_hash>.cf.md
```

## Validate and save

1. Re-run the affected checker(s) with `--dry-run` against the final Markdown source. Resolve transcription or mapping mistakes; confirm all relevant subtotal/equation checks, required items, and unmapped rows. Do not persist a failed dry run as a successful digestion.
2. For an `export_edit` override that is not yet active, run targeted `extract.py --hash <pdf_hash>`; the complete export set is detected and extraction is skipped. If needed, run `audit_extraction.py --hash <pdf_hash>` to advance the target to `AuditOK`. Do not run a stock-wide `run.py` workflow for a single report.
3. Persist passing digestion in normal order: `digest_bs.py --hash ...`, then `digest_is.py --hash ...`, then `digest_cf.py --hash ...` as applicable. A targeted rerun of an earlier stage can move the report back from a later stage; rerun the downstream digesters needed to restore the final stage.
4. Read the saved report record and confirm the expected digest JSONs pass and the final `digestion_stage` is correct. Report any remaining checker failure, source inconsistency, or database error accurately; an export file by itself is not proof that digestion succeeded.

If a valid source row cannot be represented without distorting its meaning, stop at the narrowest failed check and explain the evidence and remaining limitation instead of forcing a pass.

## Final summary

- Include the report's `stock_code` and `reporting_date` in the completion summary. For batch runs, list both fields for every processed report.
- Also state the final digestion stage and any remaining validation or persistence issue.
