from contextlib import redirect_stdout
from collections import Counter
from dataclasses import asdict
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from audit_extraction import (audit_extracted_reports, audit_report, audit_reports,
                              load_cached_report, main, _missing_source_label_lines,
                              _print_flagged_markdown, _report_with_exported_markdown)
from extract import STATEMENTS, ReportExtraction, Statement


def sample_report():
    report = ReportExtraction("sample.pdf", stock_code="002304",
                              reporting_date="2025-12-31")
    for title, key in STATEMENTS.items():
        setattr(report, key, Statement(title, pages=[1],
                                      rows=[["项目", "1.00", "2.00"] for _ in range(10)],
                                      text="1.00 2.00"))
    return report


class AuditPDFExtractionTests(unittest.TestCase):
    def test_reporting_date_sources_disagreement_is_an_audit_issue(self):
        report = sample_report()
        report.title_reporting_date = "2025-09-30"
        report.balance_sheet_reporting_date = "2025-12-31"
        report.reporting_dates_match = False
        entry = audit_report(report, Path("report.pdf"))
        self.assertIn("reporting_date sources disagree: title 2025-09-30, balance sheet 2025-12-31",
                      entry["issues"])
        self.assertFalse(entry["reporting_dates_match"])
        report.title_reporting_date = "2025-12-31"
        report.reporting_dates_match = True
        self.assertEqual(audit_report(report, Path("report.pdf"))["issues"], [])

    def test_legacy_extraction_json_without_date_sources_still_loads(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "extraction_report.json"
            data = asdict(sample_report())
            for key in ("title_reporting_date", "balance_sheet_reporting_date", "reporting_dates_match"):
                del data[key]
            path.write_text(json.dumps(data))
            report = load_cached_report(path)
            self.assertEqual(report.reporting_date, "2025-12-31")
            self.assertEqual(report.title_reporting_date, "")
            self.assertIsNone(report.reporting_dates_match)

    def test_database_audit_uses_saved_json_and_continues_after_invalid_rows(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch("audit_extraction.LineItemStorage") as storage_class, \
                patch("audit_extraction.extract_report") as extract, \
                redirect_stdout(io.StringIO()):
            storage = storage_class.return_value.__enter__.return_value
            storage.get_extracted_reports.return_value = [
                {"pdf_hash": "bad", "local_path": None, "extraction_report": None},
                {"pdf_hash": "good", "local_path": "missing/2025.pdf",
                 "stock_code": "002304", "reporting_date": "2025-12-31",
                 "extraction_report": json.dumps(asdict(sample_report()))},
                {"pdf_hash": "fallback", "local_path": None,
                 "stock_code": "002304", "reporting_date": "2025-12-31",
                 "extraction_report": json.dumps(asdict(sample_report()))},
            ]
            results = audit_extracted_reports(Path(directory))
            self.assertEqual(len(results), 3)
            self.assertIn("error", results[0])
            self.assertEqual(results[1]["pdf_hash"], "good")
            self.assertEqual(results[1]["file"], "missing/2025.pdf")
            self.assertEqual(results[1]["issues"], [])
            self.assertEqual(results[2]["file"], "sample.pdf")
            self.assertEqual(json.loads((Path(directory) / "audit.json").read_text()), results)
            self.assertEqual(storage.store_extraction_audit.call_count, len(results))
            for call, entry in zip(storage.store_extraction_audit.call_args_list, results):
                self.assertEqual(call.args, (entry["pdf_hash"], entry["issues"], entry["statements"]))
            storage_class.return_value.__exit__.assert_called_once()
            extract.assert_not_called()

    def test_database_audit_does_not_hide_persistence_errors(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch("audit_extraction.LineItemStorage") as storage_class, \
                redirect_stdout(io.StringIO()):
            storage = storage_class.return_value.__enter__.return_value
            storage.get_extracted_reports.return_value = [
                {"pdf_hash": "hash", "local_path": "sample.pdf",
                 "extraction_report": json.dumps(asdict(sample_report()))},
            ]
            storage.store_extraction_audit.side_effect = RuntimeError("write failed")
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                audit_extracted_reports(Path(directory))
            self.assertEqual(len(json.loads((Path(directory) / "audit.json").read_text())), 1)

    def test_database_audit_prints_only_flagged_statements_and_highlights_evidence(self):
        report = sample_report()
        report.balance_sheet.rows[1:4] = [
            ["货币资金", "1.00", "2.00"], ["应收账款", "3.00"], ["存货", "4.00", ""],
        ]
        report.balance_sheet.text = (
            "合并资产负债表\n"
            "1.00 2.00 3.00\n存货 4.00 5.00\n  固定资产  六、 4  6.00 7.00\n"
            "应收保费*  8.00  9.00\n流动负债  300  400\n\n公司负责人：\n"
        )
        report.balance_sheet.source_rows = [
            {"page_number": 1, "cells": ["存货", "4.00", "5.00"]},
            {"page_number": 1, "cells": ["固定资产", "6.00", "7.00"]},
        ]
        for color in (True, False):
            with self.subTest(color=color), tempfile.TemporaryDirectory() as directory, \
                    patch("audit_extraction.LineItemStorage") as storage_class, \
                    redirect_stdout(io.StringIO()) as output, \
                    patch("sys.stdout.isatty", return_value=color):
                storage = storage_class.return_value.__enter__.return_value
                storage.get_extracted_reports.return_value = [
                    {"pdf_hash": "hash", "local_path": "sample.pdf", "stock_code": "002304",
                     "reporting_date": "2025-12-31", "extraction_report": json.dumps(asdict(report))},
                ]
                self.assertEqual(main(["--hash", "hash", "--output-dir", directory]), 0)
                console = output.getvalue()
                self.assertIn("Extracted balance_sheet Markdown:", console)
                self.assertNotIn("Extracted income_statement Markdown:", console)
                self.assertNotIn("Extracted cash_flow_statement Markdown:", console)
                self.assertIn("Saved PDF text (balance_sheet.text):\n合并资产负债表\n", console)
                self.assertNotIn("Saved PDF text (income_statement.text)", console)
                for line in ("| 应收账款 | 3.00 |  |", "| 存货 | 4.00 |  |",
                             "Page 1: | 固定资产 | 6.00 | 7.00 |"):
                    expected = f"\033[96m{line}\033[0m" if color else line
                    self.assertIn(expected + "\n", console)
                for line in (
                    "  固定资产  六、 4  6.00 7.00",
                    "|固定资产  |  六、 4  |  6.00  |  7.00|",
                    "应收保费*  8.00  9.00", "|应收保费*  |  8.00  |  9.00|",
                    "流动负债  300  400",
                    "|流动负债  |  300  |  400|",
                ):
                    expected = f"\033[91m{line}\033[0m" if color else line
                    self.assertIn(expected + "\n", console)
                self.assertIn("\n| 货币资金 | 1.00 | 2.00 |\n", console)
                self.assertIn("\n存货 4.00 5.00\n", console)
                self.assertIn("\n\n公司负责人：\n", console)
                audit_json = (Path(directory) / "audit.json").read_text()
                self.assertNotIn("\\u001b", audit_json)
                if not color:
                    self.assertNotIn("\033[", console)

    def test_cli_defaults_to_database_and_supports_fail_on_issues(self):
        with patch("audit_extraction.audit_extracted_reports",
                   return_value=[{"issues": ["missing stock_code"]}]) as audit:
            self.assertEqual(main([]), 0)
            self.assertEqual(main(["--fail-on-issues"]), 1)
            self.assertEqual(audit.call_count, 2)

    def test_empty_database_writes_empty_audit(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch("audit_extraction.LineItemStorage") as storage_class, \
                redirect_stdout(io.StringIO()):
            storage_class.return_value.__enter__.return_value.get_extracted_reports.return_value = []
            self.assertEqual(audit_extracted_reports(Path(directory)), [])
            self.assertEqual(json.loads((Path(directory) / "audit.json").read_text()), [])
            storage_class.return_value.__enter__.return_value.store_extraction_audit.assert_not_called()

    def test_empty_stock_audit_lists_all_registered_report_stages(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch("audit_extraction.LineItemStorage") as storage_class, \
                redirect_stdout(io.StringIO()) as output:
            storage = storage_class.return_value.__enter__.return_value
            storage.get_extracted_reports.return_value = []
            storage.get_report_listing.return_value = [
                {"pdf_hash": "first", "digestion_stage": "AuditOK",
                 "local_path": "reports/first.pdf"},
                {"pdf_hash": "second", "digestion_stage": "ExtractErr", "local_path": None},
            ]

            self.assertEqual(audit_extracted_reports(Path(directory), stock_code="601117"), [])

            console = output.getvalue()
            self.assertIn("Registered reports for 601117: 2", console)
            self.assertIn("Hash\tStage\tFile path", console)
            self.assertIn(f"first\tAuditOK\t{(Path(__file__).parents[1] / 'reports/first.pdf').resolve()}", console)
            self.assertIn("second\tExtractErr\t-", console)

    def test_good_report_and_filename_stock_code_not_mistaken_for_year(self):
        result = audit_report(sample_report(), Path("002027_分众传媒：2025年年度报告.pdf"))
        self.assertEqual(result["issues"], [])

    def test_filename_reporting_period_patterns(self):
        for label, date in (
            ("年年度", "12-31"), ("年第三季度", "09-30"),
            ("年三季度", "09-30"), ("年第一季度", "03-31"),
            ("年一季度", "03-31"), ("年半年度", "06-30"),
            ("q1", "03-31"), ("Q2", "06-30"),
            ("q3", "09-30"), ("Q4", "12-31"),
        ):
            with self.subTest(label=label):
                report = sample_report()
                report.reporting_date = "2025-" + date
                path = Path(f"2025{label}报告.pdf")
                self.assertEqual(audit_report(report, path)["issues"], [])
                report.reporting_date = "2024-" + date
                self.assertIn(f"reporting_date {report.reporting_date} differs from filename expected 2025-{date}",
                              audit_report(report, path)["issues"])

    def test_metadata_date_and_missing_statement(self):
        report = sample_report()
        report.stock_code = ""
        report.cash_flow_statement = None
        issues = audit_report(report, Path("2025q2.pdf"))["issues"]
        self.assertIn("missing stock_code", issues)
        self.assertIn(f"reporting_date {report.reporting_date} differs from filename expected 2025-06-30", issues)
        self.assertIn("missing cash_flow_statement", issues)

    def test_structure_and_repeated_decimal_counts(self):
        report = sample_report()
        report.balance_sheet = Statement("合并资产负债表", pages=list(range(1, 12)),
                                         rows=[["项目", "1.00"]], text="1.00 1.00 1.00 1.00")
        result = audit_report(report, Path("2025.pdf"))
        self.assertEqual(result["statements"]["balance_sheet"]["missing_decimal_sum"], 3)
        self.assertEqual(len(result["issues"]), 3)

    def test_manual_exports_are_audited_against_saved_source_text(self):
        report = sample_report()
        report.balance_sheet.text = "货币资金 1.00 2.00"
        markdowns = {
            "balance_sheet": "# 手工资产负债表\n\n| 项目 | 本期 | 上期 |\n| --- | --- | --- |\n| 应收账款 | 3.00 | 4.00 |\n",
            "income_statement": "# 利润表\n",
            "cash_flow_statement": "# 现金流量表\n",
        }

        audited = _report_with_exported_markdown(report, markdowns)
        result = audit_report(audited, Path("report.pdf"))

        self.assertEqual(audited.balance_sheet.title, "手工资产负债表")
        self.assertEqual(audited.balance_sheet.rows[-1], ["应收账款", "3.00", "4.00"])
        self.assertEqual(audited.balance_sheet.text, "货币资金 1.00 2.00")
        self.assertTrue(any("source labels missing from Markdown" in issue
                            and "货币资金" in issue for issue in result["issues"]))

    def test_source_label_footnote_marker_matches_normalized_markdown_label(self):
        statement = Statement(
            "合并资产负债表",
            rows=[["项目", "本期", "上期"], ["向中央银行借款", "", ""]],
            text="向中央银行借款*",
        )

        self.assertEqual(
            _missing_source_label_lines(statement, "balance_sheet", statement.text.splitlines()),
            set(),
        )

    def test_bare_source_label_without_fields_is_not_a_missing_markdown_row(self):
        statement = Statement(
            "合并资产负债表",
            rows=[["项目", "本期", "上期"]],
            text="向中央银行借款*",
        )

        self.assertEqual(
            _missing_source_label_lines(statement, "balance_sheet", statement.text.splitlines()),
            set(),
        )
        self.assertEqual(
            _missing_source_label_lines(
                statement, "balance_sheet", statement.text.splitlines(), include_label_only=True,
            ),
            {0},
        )

        report = sample_report()
        report.balance_sheet = statement
        entry = audit_report(report, Path("report.pdf"))
        self.assertFalse(any("source labels missing from Markdown" in issue
                             for issue in entry["issues"]))
        with redirect_stdout(io.StringIO()) as output, patch("sys.stdout.isatty", return_value=True):
            _print_flagged_markdown(report, {"balance_sheet": (set(), Counter())})
        self.assertIn("\033[93m向中央银行借款*\033[0m", output.getvalue())
        self.assertIn("\033[93m|向中央银行借款*|\033[0m", output.getvalue())

    def test_source_label_split_across_page_break_matches_markdown(self):
        statement = Statement(
            "合并利润表",
            rows=[["重新计量设定受益计划净负债或净资产的变动", "-6,544,000.00", "-1,886,237.15"]],
            text=("1.重新计量设定受益计划净负债或净资  -6,544,000.00  -1,886,237.15\n\n"
                  "12 / 17\n2018 年第一季度报告\n\n产的变动"),
            source_rows=[
                {"page_number": 12, "cells": ["1.重新计量设定受益计划净负债或净资",
                                               "-6,544,000.00", "-1,886,237.15"]},
                {"page_number": 13, "cells": ["产的变动", "", ""]},
            ],
        )

        lines = statement.text.splitlines()
        self.assertEqual(
            _missing_source_label_lines(statement, "income_statement", lines, include_label_only=True),
            set(),
        )
        statement.rows.clear()
        self.assertEqual(_missing_source_label_lines(statement, "income_statement", lines), {0})

    def test_statement_rows_must_match_width_within_each_table_segment(self):
        report = sample_report()
        report.balance_sheet = Statement(
            "合并资产负债表", pages=[1],
            rows=[
                ["项目", "本期", "上期"],
                ["货币资金", "1.00", "2.00"],
                ["应收账款", "3.00"],
                ["项目", "附注", "本期", "上期"],
                ["存货", "六、1", "4.00", "5.00"],
            ],
            text="1.00 2.00 3.00 4.00 5.00",
        )
        result = audit_report(report, Path("2025.pdf"))
        self.assertIn(
            "balance_sheet[1]: row 3 has 2 columns; expected 3",
            result["issues"],
        )
        self.assertFalse(any("row 5" in issue for issue in result["issues"]))

    def test_recursive_batch_continues_after_error_and_writes_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            (source / "nested").mkdir(parents=True)
            (source / "a.pdf").touch()
            (source / "nested/b.PDF").touch()
            (source / "ignore.md").touch()
            with patch("audit_extraction.extract_report", side_effect=[ValueError("bad PDF"), sample_report()]), redirect_stdout(io.StringIO()):
                results = audit_reports(source, root / "output")
            self.assertEqual(len(results), 2)
            self.assertIn("error", results[0])
            self.assertEqual(results[1]["issues"], [])
            self.assertTrue((root / "output/nested/b/balance_sheet.md").exists())
            self.assertEqual(json.loads((root / "output/audit.json").read_text()), results)

    def test_cached_legacy_results_do_not_reextract(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            source.mkdir()
            (source / "2025.pdf").touch()
            folder = root / "output/2025"
            folder.mkdir(parents=True)
            data = asdict(sample_report())
            del data["pdf_hash"]
            (folder / "extraction_report.json").write_text(json.dumps(data))
            self.assertEqual(load_cached_report(folder / "extraction_report.json").pdf_hash, "")
            with patch("audit_extraction.extract_report") as extract, redirect_stdout(io.StringIO()):
                results = audit_reports(source, root / "output", cached=True)
            extract.assert_not_called()
            self.assertEqual(results[0]["issues"], [])

    def test_empty_directory_and_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            root = Path(directory)
            results = audit_reports(root, root / "output")
            self.assertEqual(results, [])
            self.assertEqual(json.loads((root / "output/audit.json").read_text()), [])
            with patch("audit_extraction.audit_reports", return_value=[{"issues": ["missing stock_code"]}]):
                args = ["--input-dir", str(root), "--output-dir", str(root / "output")]
                self.assertEqual(main(args), 0)
                self.assertEqual(main(args + ["--fail-on-issues"]), 1)


if __name__ == "__main__":
    unittest.main()
