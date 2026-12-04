---
name: manual-consolidated-statement-extraction
description: Manually transcribe difficult consolidated financial statements into the hash-scoped extraction overrides in this project, validate them, and persist the extraction to report_digestion.
---

# Manual consolidated statement extraction

Use this skill when a registered report is readable but automatic table extraction cannot produce reliable rows for its consolidated balance sheet, income statement, or cash flow statement. The completed workflow includes writing the report-specific override and storing the verified Markdown and extraction JSON in `report_digestion`.

## 1. Identify and inspect the registered source

- Obtain the report's `pdf_hash`, local PDF path, stock code, reporting date, and current `digestion_stage` from `report_digestion` using `LineItemStorage.get_report_by_hash` or a read-only query.
- Compute the source PDF's MD5 and confirm it matches `pdf_hash` before reading or rendering statement pages. Stop if the bytes do not match the registered report.
- Before each manual extraction, look up the exact lowercase `pdf_hash` in `extract.py`'s `MANUAL_BALANCE_SHEET_TRANSCRIPTIONS`, `MANUAL_INCOME_STATEMENT_TRANSCRIPTIONS`, `MANUAL_CASH_FLOW_STATEMENT_TRANSCRIPTIONS`, and `MANUAL_BALANCE_SHEET_CONTINUATIONS`. Reuse existing transcripts rather than transcribing those pages again or adding duplicate entries. Run `extract_report(pdf_path)` in memory to confirm the overrides apply and identify any missing statements, incomplete continuations, or validation problems; manually transcribe only the missing or demonstrably incorrect portions. Existing transcripts still require the validation and persistence checks below. If the stored extraction already matches the validated result, including statement metadata, report it as already completed without rewriting it or changing a later digestion stage.
- Inspect existing statement fields and `extraction_report` so a partial extraction is understood before changing anything. Keep the existing source row and metadata intact.
- If [run.py](../../../run.py) created a handoff, read `reports/ai-extract/manual-extraction-requests/<pdf_hash>.md` and use its copied PDF as the review source. A handoff may remain after completion; verify the PDF hash and check existing transcripts and stored results before deciding whether manual work remains.
- Locate each consolidated statement and all continuation pages. Prefer titles containing `合并`; exclude `母公司` pages, notes-only tables, and historical summary tables.

## 2. Visually transcribe the complete statements

- Render every selected page and compare the transcription against the page images. Use the PDF text layer or OCR to assist, but resolve clipped, joined, or misaligned values visually.
- Preserve the source labels, note references, current and comparative periods, unit, signs, parentheses, dashes, asterisks, and blank cells. Join wrapped labels with their values. Do not turn a blank or source marker into zero.
- For each consolidated statement, capture its own `amount_unit` and `reporting_date` when available. Use the balance-sheet date for the balance sheet and the current period end for the income and cash-flow statements. Record unavailable values as `null`; do not silently substitute another statement's date. A per-share unit such as `人民币元` in an EPS row is not the statement-wide amount unit.
- Keep each statement's unit and date in its Markdown caption and in its serialized statement result. The report-level `reporting_date` is not a replacement for statement-level metadata.
- Keep each row's page provenance. For multi-page tables, make page counts sum exactly to the number of rows, including the table header row.
- Use consistent row widths. For the current manual override format, rows include the item label, note column, current-period value, and comparative-period value.

## 3. Add a report-specific override in `extract.py`

Add data only under the exact lowercase MD5 key. Use the existing statement-specific maps and follow their tuple layout:

- [MANUAL_BALANCE_SHEET_TRANSCRIPTIONS](../../extract.py#sym:MANUAL_BALANCE_SHEET_TRANSCRIPTIONS): `(first_page, last_page, rows)`.
- [MANUAL_INCOME_STATEMENT_TRANSCRIPTIONS](../../extract.py#sym:MANUAL_INCOME_STATEMENT_TRANSCRIPTIONS): `(first_page, last_page, page_row_counts, rows)`.
- [MANUAL_CASH_FLOW_STATEMENT_TRANSCRIPTIONS](../../extract.py#sym:MANUAL_CASH_FLOW_STATEMENT_TRANSCRIPTIONS): `(first_page, last_page, page_row_counts, rows)`.
- [extract_report](../../extract.py#sym:extract_report) applies a mapping only when the corresponding consolidated title matches. Preserve that guard and the `manual_visual_transcription` provenance and warning.

For income and cash flow overrides, `page_row_counts` must have one count per page and its sum must equal `len(rows)`. Include the four-cell header as the first row so amount columns and notes are identified correctly. Use the same header and widths across continuation pages. Keep one exact-hash mapping per report; do not add company-specific row aliases to a global extraction rule based on one document.

If the current `Statement` result model does not expose `amount_unit` and `reporting_date`, add these optional per-statement fields in `extract.py` and populate them from that statement's own title, period headers, and unit caption. Include them in the `ReportExtraction` JSON serialization stored as `extraction_report`, and render them in that statement's Markdown caption. When a statement omits its unit but the report explicitly establishes one shared unit, the verified inherited unit may be recorded; preserve the original statement text and document the inheritance in a warning. Do not infer a statement date from a different statement.

## 4. Validate in memory before persisting

Call `extract_report(pdf_path)` without writing to the database. Confirm the resulting hash, stock code, report-level reporting date, and each statement's own `reporting_date` and `amount_unit`, plus statement titles, page numbers, and row counts. Inspect `Statement.markdown()` for all three statements and compare it row-by-row against the rendered pages. Confirm statement-level metadata is serialized in each statement object in the extraction JSON, not only held in a temporary local variable.

Run the applicable in-memory checkers from `digest_bs.check_report`, `digest_is.check_report`, and `digest_cf.check_report` with `LineItemChart`. Resolve transcription errors and accounting mismatches before database persistence. A real disclosure that has no chart item (for example, an EPS row or a non-additive detail) may remain unmapped; preserve it and report it clearly rather than fabricating a mapping or amount. Check applicable totals, including assets = liabilities + equity, income subtotals, and cash-flow subtotals and closing cash.

## 5. Store the validated extraction in `report_digestion`

After the source hash, transcription, and validation are confirmed, run the normal extractor for this report only with the project's configured Python environment and `DATABASE_URL` set:

```sh
.venv/bin/python extract.py --hash <pdf_hash>
```

The targeted CLI path invokes [_extract_one_report](../../extract.py#sym:_extract_one_report), which serializes the report and all available Markdown statements, then calls [store_extracted_report](../../line_item_storage.py#sym:store_extracted_report). This upserts `extraction_report`, `balance_sheet`, `income_statement`, and `cash_flow_statement` in `report_digestion` and marks the row `ExtractOK`. It also checks the registered PDF hash and metadata before storing. Do not write the statement fields through ad hoc SQL or run the entire extraction queue for a single manual report.

Confirm the command reports all three consolidated statements and expected page spans. Then read the row back by hash and confirm the report JSON contains each statement's `amount_unit` and `reporting_date` when available, the three statement columns contain the corresponding unit/date captions, and `digestion_stage` is `ExtractOK`. The report-level `reporting_date` column remains report metadata; preserve per-statement dates in the serialized statement results. If persistence fails, report the database error and leave the hand-authored override in place; do not claim the database was updated.

If standalone Markdown or JSON files are also wanted, pass `--output-dir <directory>` to the same targeted command. The database persistence remains the primary requested output of this workflow.
