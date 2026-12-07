---
name: manual-consolidated-statement-extraction
description: Manually transcribe difficult consolidated financial statements into the report's three exported Markdown files, validate them, and run the extraction and digestion workflow.
---

# Manual consolidated statement extraction

Use this skill when automatic table extraction cannot produce reliable consolidated balance-sheet, income-statement, or cash-flow rows. Save reviewed manual statements as three files under `export_edit/<last_two_digits>/<stock_code>/`; do not add report transcripts to `extract.py`'s `MANUAL_*_TRANSCRIPTIONS` maps.

## 1. Identify and inspect the registered source

- Read `pdf_hash`, local PDF path, stock code, reporting date, current `digestion_stage`, existing statement fields, and `extraction_report` from `report_digestion` using `LineItemStorage` or a read-only query.
- Set the terminal tab title to the identified report's stock code: `printf '\033]0;%s\007' "$stock_code"`. For a batch, set it to the stock code of the report currently being handled.
- **Always ignore existing extraction results for statement content.** Do not use, copy, compare against, or repair the report's existing database statement fields, `extraction_report`, extracted Markdown/JSON, OCR output, or earlier automatic extraction results when transcribing. The registered PDF (or its verified hash-matched review copy) is the sole source for statement rows, labels, values, periods, and units. Database fields may be read only for identifying the report and checking its workflow stage. Rebuild all three statements from the PDF even when prior extraction results look complete or correct.
- Compute the PDF's MD5 and confirm it matches the registered hash before reading or rendering statement pages. Stop on a mismatch.
- Inspect any existing exported Markdown files and legacy exact-hash overrides before writing only to preserve user-authored edits. Do not treat their existing statement rows as transcription evidence or carry them forward without verifying each retained row against the PDF; rebuild all statement content from the PDF. Preserve existing files and user edits, making focused corrections where possible. Do not alter a later digestion stage when the validated result is already stored.
- If `run.py` created `reports/ai-extract/manual-extraction-requests/<pdf_hash>.md`, read it and use its copied PDF as the review source. Verify its hash.
- Locate all pages of each consolidated statement. Prefer titles containing `合并`; exclude `母公司`, notes-only tables, and historical summaries.

## 2. Review and transcribe the statements

- Render every selected page. Compare each row with the page image; use PDF text or OCR only as aids. Resolve clipped, joined, or misaligned values visually.
- Preserve source labels, notes, reporting periods, units, signs, parentheses, dashes, asterisks, and blanks. Join wrapped labels to their values. Never replace a blank or source marker with zero.
- Capture each statement's own `amount_unit` and `reporting_date`. Use the balance-sheet date for the balance sheet and the current period end for income and cash flow. Use `null` when unavailable; do not borrow another statement's date. A per-share EPS unit is not the statement-wide unit.
- Put statement date and unit in the Markdown caption. Use consistent-width tables; each row should contain label, note, current-period value, and comparative-period value where the source has those columns. Preserve continuation pages and their page provenance in the review notes.
- For every income statement whose reporting date is September 30 (`20xx-09-30`), use the **nine-month year-to-date** columns: amounts for the period beginning January 1 and ending September 30, typically captioned `截至9月30日止9个月`. Do not use the three-month July–September columns, typically captioned `截至9月30日止3个月`, even when they appear first or are easier to select. Use the matching prior-year nine-month comparative column as well. Choose columns from their printed period captions and confirm them visually; do not infer the period from column order. This special rule is for the income statement only; select balance-sheet and cash-flow periods from their own statement captions.

## 3. Save the three exported Markdown files

Use `exported_markdown.exported_markdown_paths(stock_code, reporting_date, pdf_hash)` to derive the canonical paths:

```text
export_edit/<last_two_digits>/<stock_code>/<stock_code>.<reporting_date>.<pdf_hash>.bs.md
export_edit/<last_two_digits>/<stock_code>/<stock_code>.<reporting_date>.<pdf_hash>.is.md
export_edit/<last_two_digits>/<stock_code>/<stock_code>.<reporting_date>.<pdf_hash>.cf.md
```

- Save the complete reviewed balance sheet, income statement, and cash-flow statement Markdown to the corresponding files. Create the directory as needed. These files are the manual extraction record; do not add their rows to Python transcription maps.
- Preserve existing files in `export_edit/`, including user edits. Inspect them before writing; do not overwrite or delete existing content. If a correction is needed, make a focused edit that retains the user's changes.
- Before proceeding, confirm all three canonical files exist, are non-empty, have the expected statement title, and contain their own date and unit captions. A partial set does not activate the exported-Markdown path. Files using the prior extra-leading-zero convention remain readable for compatibility; create new manual results using the canonical names above.
- Keep all manual result files even when validation or digestion checks fail. Record the failure and any needed correction in the report or review notes; never delete unvalidated drafts to reset a report.
- When a corresponding request file exists at `reports/ai-extract/manual-extraction-requests/<pdf_hash>.md`, remove that request file after all three canonical manual result files have been saved and confirmed present, whether or not the checks pass. Keep the copied source PDF unless separately instructed. Do not remove the request file if the three result files are missing or incomplete.
- The extractor detects the complete three-file set. When all three exist, `extract.py` skips PDF extraction and marks the report `ExtractOK`. Downstream digest commands load these files as the statement source. Do not expect this skip path to rewrite `extraction_report` or the statement Markdown columns in the database.

## 4. Validate the exported files before digestion

- Confirm the source PDF hash, stock code, and report-level reporting date.
- Use the report row plus each exported Markdown value as input to `digest_bs.check_report`, `digest_is.check_report`, and `digest_cf.check_report`, with `LineItemChart`. Resolve transcription errors and accounting mismatches before running the workflow. A genuine disclosure that has no chart item may remain unmapped; preserve it and explain the limitation instead of inventing a mapping or amount.
- Check applicable totals, including assets = liabilities + equity, income subtotals, cash-flow subtotals, and closing cash. Inspect all three Markdown files row by row against the rendered pages.
- Do not add source-specific row aliases to a global extraction rule based on one document.

## 5. Run the targeted extraction and digestion workflow

After all three files exist, run the targeted extractor with the configured environment and `DATABASE_URL`, even if validation found issues, so the saved manual results are available to the workflow:

```sh
.venv/bin/python extract.py --hash <pdf_hash>
```

The targeted command recognizes the complete exported Markdown set, skips PDF extraction, and marks the report `ExtractOK`. Then run the project's normal targeted audit/digestion workflow for this report so the checker and persistence stages consume the exported files. Do not run the whole extraction queue for a single report.

Finally, verify the files remain present and that the targeted workflow reports the statement checks and digestion stage. Report any checker failures or database errors accurately; file creation alone does not mean the database digestion passed.

## Final summary

- Include the report's `stock_code` and `reporting_date` in the completion summary. For batch runs, list both fields for every processed report.
- Also state whether all three statements passed validation and the final digestion stage, along with any remaining checker failure or database error.
