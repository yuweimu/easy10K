from contextlib import redirect_stdout
from collections import Counter
from dataclasses import asdict
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from audit_extraction import (audit_extracted_reports, audit_report, audit_reports,
                              _audit_label, _format_audit_issues,
                              load_cached_report, main, _missing_source_label_lines,
                              _print_flagged_markdown, _report_with_exported_markdown,
                              _source_amount_gaps, _source_line_as_markdown_row, _statement_source_amount_rows)
from extract import STATEMENTS, ReportExtraction, Statement


def sample_report():
    report = ReportExtraction("sample.pdf", stock_code="002304",
                              reporting_date="2025-12-31")
    for title, key in STATEMENTS.items():
        setattr(report, key, Statement(title, pages=[1],
                                      rows=[["项目", "1.00", "2.00"] for _ in range(10)],
                                      text="1.00 2.00"))
    return report


def unnumber_markdown_rows(markdown):
    return re.sub(r"(?m)^ *\d+ (?=\|)", "", markdown)


class AuditPDFExtractionTests(unittest.TestCase):
    def test_cash_flow_total_matches_repeated_trailing_annotations(self):
        total = "经营活动使用的现金流量净额"
        heading = "经营活动使用的现金流量"
        for annotation in (" (未经审计)" * 4, "（未经审计）" * 4):
            with self.subTest(annotation=annotation):
                self.assertEqual(_audit_label(total + annotation, "cash_flow_statement"),
                                 _audit_label(total, "cash_flow_statement"))
                self.assertNotEqual(_audit_label(total + annotation, "cash_flow_statement"),
                                    _audit_label(heading, "cash_flow_statement"))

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
                self.assertEqual(call.kwargs, {"warnings": entry.get("warnings")})
            storage_class.return_value.__exit__.assert_called_once()
            extract.assert_not_called()

    def test_database_audit_uses_partial_exports_before_saved_statement_rows(self):
        report = sample_report()
        with tempfile.TemporaryDirectory() as directory, \
                patch("exported_markdown.PROJECT_DIR", Path(directory)), \
                patch("audit_extraction.LineItemStorage") as storage_class, \
                patch("audit_extraction.audit_report", return_value={}) as audit, \
                redirect_stdout(io.StringIO()) as output:
            root = Path(directory)
            exported = root / "manual-edit" / "04" / "002304" / "002304.2025-12-31.abcd.is.md"
            exported.parent.mkdir(parents=True)
            exported.write_text("# 合并利润表\n\n| 项目 | 本期 | 上期 |\n"
                                "| --- | --- | --- |\n| 营业收入 | 30 | 20 |\n", encoding="utf-8")
            storage = storage_class.return_value.__enter__.return_value
            storage.get_extracted_reports.return_value = [
                {"pdf_hash": "abcd", "local_path": "sample.pdf", "stock_code": "002304",
                 "reporting_date": "2025-12-31", "extraction_report": json.dumps(asdict(report))},
            ]
            audit_extracted_reports(root, pdf_hash="abcd", verbose=True)

        audited = audit.call_args.args[0]
        self.assertEqual(audited.income_statement.rows[-1], ["营业收入", "30", "20"])
        self.assertEqual(audited.income_statement.text, report.income_statement.text)
        self.assertEqual(audited.balance_sheet, report.balance_sheet)
        self.assertEqual(audited.cash_flow_statement, report.cash_flow_statement)
        self.assertIn("exported=['income_statement']", output.getvalue())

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
            "合并资产负债表\n货币资金  1.00  2.00\n"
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
                plain = re.sub(r"\033\[[0-9;]*m", "", console)
                self.assertIn("Extracted Markdown  balance_sheet:", plain)
                self.assertNotIn("Extracted Markdown  income_statement:", plain)
                self.assertNotIn("Extracted Markdown  cash_flow_statement:", plain)
                self.assertIn("Saved PDF text  (balance_sheet.text):", plain)
                self.assertNotIn("Saved PDF text  (income_statement.text)", plain)
                width_row = "| 应收账款 | 3.00 |"
                self.assertIn(f"\033[91m{width_row}\033[0m" if color else width_row, console)
                amount_row = "| 存货 | 4.00 |  |"
                self.assertIn(f"\033[96m{amount_row}\033[0m" if color else amount_row, console)
                for line in (
                    "  固定资产  六、 4  6.00 7.00",
                    "|固定资产  |  六、 4  |  6.00 7.00|",
                    "应收保费*  8.00  9.00", "|应收保费*  |  8.00  |  9.00|",
                    "流动负债  300  400",
                    "|流动负债  |  300  |  400|",
                ):
                    self.assertIn(line, plain)
                self.assertRegex(plain, r"\n *\d+ \| 货币资金 \| 1\.00 \| 2\.00 \|\n")
                self.assertIn("\n存货 4.00 5.00\n", plain)
                self.assertIn("\n\n公司负责人：\n", plain)
                audit_json = (Path(directory) / "audit.json").read_text()
                self.assertNotIn("\\u001b", audit_json)
                if color:
                    self.assertIn("\033[96m存货 4.00 5.00\033[0m\n", console)
                    self.assertIn("\033[91m应收保费*", console)
                else:
                    self.assertNotIn("\033[", console)

    def test_dump_highlights_markdown_only_amounts_without_a_blocking_issue(self):
        report = sample_report()
        report.cash_flow_statement = Statement(
            "合并现金流量表",
            rows=[["项目", "本期", "上期"], ["投资支付的现金", "100", "200"],
                  ["支付的各项税费", "200", ""]],
            text="投资支付的现金  100\n",
        )
        with redirect_stdout(io.StringIO()) as output, patch("sys.stdout.isatty", return_value=True):
            _print_flagged_markdown(report, {})

        console = output.getvalue()
        self.assertIn("\033[96m| 投资支付的现金 | 100 | 200 |\033[0m", console)
        self.assertIn("\033[96m| 支付的各项税费 | 200 |  |\033[0m", console)
        self.assertIn("\033[96m投资支付的现金  100\033[0m", console)

    def test_amount_diagnostic_colors_both_lines_of_a_wrapped_label(self):
        report = sample_report()
        prefix = "取得子公司及其他营业单位支付的"
        values_line = "  现金净额  63  307,813,252.43  -"
        report.cash_flow_statement = Statement(
            "合并现金流量表",
            rows=[["项目", "附注", "本期", "上期"],
                  [prefix + "现金净额", "63", "307,813,252.43", "544,580,781.77"]],
            text=f"{prefix}\n{values_line}\n",
        )
        with redirect_stdout(io.StringIO()) as output, patch("sys.stdout.isatty", return_value=True):
            _print_flagged_markdown(report, {})

        self.assertIn(f"\033[96m{prefix}\033[0m\n\033[96m{values_line}\033[0m", output.getvalue())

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
                                         rows=[["货币资金", "1.00"]],
                                         text="货币资金  1.00  1.00  1.00  1.00")
        result = audit_report(report, Path("2025.pdf"))
        self.assertEqual(result["statements"]["balance_sheet"]["missing_decimal_sum"], 3)
        self.assertEqual(len(result["issues"]), 2)
        self.assertEqual(len(result["warnings"]), 1)

    def test_amount_warning_suggests_markdown_labels_without_clearing_the_gap(self):
        amounts = ["11,215,775,785.85", "9,650,002,513.09", "32,412,303,335.96", "26,571,354,958.67"]
        continuing = '1.持续经营净利润（净亏损以“－”号填列）'
        statement = Statement(
            "合并利润表",
            rows=[["五、净利润", *amounts], [continuing, *reversed(amounts)]],
            text="  ".join(["1.持续经", *amounts]),
        )
        report = ReportExtraction("report.pdf", income_statement=statement)
        result = audit_report(report, Path(report.pdf_file))
        issue = next(issue for issue in result["warnings"] if "numeric amounts missing" in issue)
        self.assertIn(f"— 1.持续经 [Markdown: {continuing}] (.text line 1): Counter(", issue)
        self.assertEqual(result["statements"]["income_statement"]["missing_numeric_amount_sum"], 4)

        statement.text = "  ".join(["未匹配项目", *amounts])
        warnings = audit_report(report, Path(report.pdf_file))["warnings"]
        self.assertTrue(any(f"未匹配项目 [Markdown: 五、净利润; {continuing}]" in warning
                            for warning in warnings))

    def test_amount_gap_threshold_counts_source_lines_across_statements(self):
        report = sample_report()
        income_line = "营业收入  1.00  2.00  3.00  4.00"
        balance_line = "货币资金  5.00  6.00  7.00  8.00"
        for key, label in (("income_statement", "营业收入"), ("balance_sheet", "货币资金")):
            getattr(report, key).rows[1:3] = [[label, "", ""], [label, "", ""]]

        report.income_statement.text = "\n".join([income_line] * 2)
        report.balance_sheet.text = balance_line
        flagged = {}
        result = audit_report(report, Path(report.pdf_file), flagged=flagged)
        self.assertEqual(result["issues"], [])
        self.assertEqual(len(result["warnings"]), 3)
        self.assertEqual(flagged, {})
        self.assertEqual(result["statements"]["income_statement"]["missing_numeric_amount_sum"], 8)
        self.assertIn("PASS with warnings\n  - WARNING:",
                      _format_audit_issues(result["issues"], warnings=result["warnings"]))

        report.balance_sheet.text = "\n".join([balance_line] * 2)
        result = audit_report(report, Path(report.pdf_file), flagged=flagged)
        self.assertEqual(len(result["issues"]), 4)
        self.assertEqual(result["warnings"], [])
        self.assertEqual(set(flagged), {"income_statement", "balance_sheet"})

    def test_caption_fragment_matches_only_a_unique_unused_row_with_ordered_amounts(self):
        short = "（一）归属于母公司所有者的"
        full = "(一）归属于母公司所有者的 综合收益总额"
        amounts = ["29,791,779,655.75", "24,650,859,270.11"]
        source = "  ".join([short, *amounts])
        statement = Statement("合并利润表", rows=[[full, *amounts]], text=source)
        family = "income_statement"
        report = ReportExtraction("report.pdf", income_statement=statement)
        result = audit_report(report, Path(report.pdf_file))
        self.assertEqual(result["statements"][family]["missing_numeric_amount_sum"], 0)
        self.assertFalse(any("source labels missing" in issue for issue in result["issues"]))

        for rows, text in (
            ([[full, *reversed(amounts)]], source),
            ([[full, *amounts], [short + "净利润", *amounts]], source),
            ([[full, *amounts]], source + "\n" + "  ".join([full, *amounts])),
        ):
            with self.subTest(rows=rows, text=text):
                statement.rows, statement.text = rows, text
                result = audit_report(report, Path(report.pdf_file))
                self.assertEqual(result["statements"][family]["missing_numeric_amount_sum"], len(amounts))

    def test_amounts_match_only_the_same_label_occurrence_and_in_order(self):
        report = sample_report()
        report.cash_flow_statement = Statement(
            "合并现金流量表",
            rows=[
                ["项目", "本期", "上期"],
                ["收到的税费返还", "20.00", "30.00"],
                ["收到的税费返还", "10.00", "30.00"],
                ["支付的各项税费", "50", "40"],
                ["支付给职工以及为职工支付的现金", "60", "70"],
            ],
            text=("收到的税费返还  10.00  30.00\n"
                  "收到的税费返还  20.00  30.00\n"
                  "支付的各项税费  40  50\n"
                  "支付给职工以及为职工支付的现金  40  60  70\n"),
        )

        flagged = {}
        result = audit_report(report, Path("report.pdf"), flagged=flagged)

        self.assertEqual(list(flagged["cash_flow_statement"][1].items()),
                         [("10.00", 1), ("20.00", 1), ("40", 2)])
        self.assertEqual(result["statements"]["cash_flow_statement"]["missing_numeric_amount_sum"], 4)
        amount_issues = [issue for issue in result["issues"] if "missing or out of order" in issue]
        self.assertEqual(
            [issue.split(" — ", 1)[1] for issue in amount_issues],
            [
                "收到的税费返还 [Markdown: 收到的税费返还] (.text line 1): Counter({'10.00': 1})",
                "收到的税费返还 [Markdown: 收到的税费返还] (.text line 2): Counter({'20.00': 1})",
                "支付的各项税费 [Markdown: 支付的各项税费] (.text line 3): Counter({'40': 1})",
                "支付给职工以及为职工支付的现金 [Markdown: 支付的各项税费] (.text line 4): Counter({'40': 1})",
            ],
        )

        report.cash_flow_statement.rows[1:] = [
            ["收到的税费返还", "10.00", "30.00"],
            ["收到的税费返还", "20.00", "30.00"],
            ["支付的各项税费", "40", "50"],
            ["支付给职工以及为职工支付的现金", "40", "60", "70"],
        ]
        result = audit_report(report, Path("report.pdf"))
        self.assertEqual(result["statements"]["cash_flow_statement"]["missing_numeric_amount_sum"], 0)

    def test_paired_scope_page_carry_forward_does_not_require_second_markdown_row(self):
        cells = ["三、营业利润", "27,302,367", "26,029,504", "26,225,840", "26,072,969"]
        line = "  ".join(cells) + "\n"
        separator = "刊载于第14 页的财务报表附注为本财务报表的组成部分。\n第 4 页\n本集团  本行\n"
        for between, repeated, expected_gaps in (
            (separator, line, 0),
            ("", line, 1),
            (separator, line.replace("26,072,969", "26,072,970"), 1),
        ):
            with self.subTest(between=between, repeated=repeated):
                statement = Statement("合并利润表", rows=[cells], text=line + between + repeated)
                source_rows = _statement_source_amount_rows(statement, "income_statement")
                self.assertEqual(len(_source_amount_gaps(statement, "income_statement", source_rows)), expected_gaps)

    def test_three_line_source_label_matches_complete_markdown_label(self):
        family = "income_statement"
        prefix, middle, suffix = "以摊余成本计量的", "金融资产终止确", "认产生的收益"
        label = prefix + middle + suffix
        amounts = ["5,563,196", "1,504,030", "5,563,196", "1,504,030"]
        statement = Statement(
            "合并利润表", rows=[[label, "", *amounts]],
            text=f"     {prefix}\n\n      {middle}\n      {suffix}                 " + "          ".join(amounts),
        )
        source_rows = _statement_source_amount_rows(statement, family)
        self.assertEqual(len(source_rows), 1)
        self.assertEqual(source_rows[0].cells, [label, *amounts])
        self.assertEqual(source_rows[0].wrapped_label_indices, (0, 2))
        self.assertEqual(_source_amount_gaps(statement, family, source_rows), [])
        self.assertEqual(_missing_source_label_lines(
            statement, family, statement.text.splitlines(), include_label_only=True, source_rows=source_rows,
        ), set())

        statement.rows = [["项目", "附注", "甲", "乙", "丙", "丁"], [suffix, "", *amounts]]
        report = ReportExtraction("report.pdf", income_statement=statement)
        with redirect_stdout(io.StringIO()) as output:
            _print_flagged_markdown(report, {})
        markdown = output.getvalue().split("Saved PDF text")[0]
        self.assertEqual(markdown.count(label), 1)
        self.assertNotIn(f"| {suffix} |", markdown)

    def test_counter_uses_full_caption_when_multiple_fragments_follow_amounts(self):
        prefix = "2.将重分类进"
        label = prefix + "损益的其他综合收益"
        amounts = ["274,656.30", "-506,800.88", "1,571,160.63", "-650,628.86"]
        statement = Statement(
            "合并利润表", rows=[["项目", "甲", "乙", "丙", "丁"]],
            text="  ".join([prefix, *amounts]) + "\n损益的其他综合\n收益\n营业收入\n",
        )
        report = ReportExtraction("report.pdf", income_statement=statement)
        result = audit_report(report, Path(report.pdf_file))
        issue = next(issue for issue in result["warnings"] if "numeric amounts missing" in issue)
        self.assertIn(f"— {label} (.text line 1): Counter({dict.fromkeys(amounts, 1)})", issue)
        with redirect_stdout(io.StringIO()) as output:
            _print_flagged_markdown(report, {})
        markdown = output.getvalue().split("Saved PDF text")[0]
        self.assertEqual(markdown.count(label), 1)

    def test_amount_diagnostic_waits_for_a_wrapped_parenthetical_caption(self):
        amounts = ["11,923,126,865.93", "11,215,775,785.85", "35,850,673,342.16", "32,412,303,335.96"]
        values_line = "  ".join(["1.持续经营", *amounts])
        label = '1.持续经营净利润（净亏损以“－”号填列）'
        statement = Statement("合并利润表", text=f'{values_line}\n净利润（净亏损以\n“－”号填列）\n营业收入')
        report = ReportExtraction("report.pdf", income_statement=statement)
        issue = next(issue for issue in audit_report(report, Path(report.pdf_file))["warnings"]
                     if "numeric amounts missing" in issue)
        self.assertIn(f"— {label} (.text line 1): Counter({dict.fromkeys(amounts, 1)})", issue)

        statement.text = f"{values_line}\n净利润（净亏损以\n营业收入"
        source_rows = _statement_source_amount_rows(statement, "income_statement")
        self.assertEqual(source_rows[0].cells, ["1.持续经营", *amounts])

    def test_wrapped_source_caption_uses_raw_prefix_before_a_synonym_is_complete(self):
        amounts = ["11,225,448,875.71", "10,503,829,776.22", "33,827,103,961.22", "30,454,855,385.44"]
        label = '1.归属于母公司股东的净利润（净亏损以“-”号填列）'
        statement = Statement(
            "合并利润表",
            rows=[[label, *amounts]],
            text="  ".join(["1.归属于母", *amounts]) + '\n公司股东的净利\n润（净亏损以“-”\n号填列）',
        )
        source = _statement_source_amount_rows(statement, "income_statement")
        self.assertEqual(source[0].cells, [label, *amounts])
        self.assertEqual(source[0].wrapped_label_indices, (1, 2, 3))
        self.assertEqual(_source_amount_gaps(statement, "income_statement", source), [])

    def test_wrapped_caption_distinguishes_original_suffix_from_standalone_heading(self):
        prefix = "归属于少数股东"
        suffix = "的综合收益总额"
        amounts = ["290,048,192.62", "225,863,350.72", "864,614,017.75", "702,151,583.16"]
        values_line = "  ".join([prefix, *amounts])
        family = "income_statement"
        statement = Statement("合并利润表", rows=[[f"{prefix} {suffix}", *amounts]],
                              text=f"{values_line}\n{suffix}")
        source_rows = _statement_source_amount_rows(statement, family)
        self.assertEqual(source_rows[0].cells, [prefix + suffix, *amounts])
        self.assertEqual(_source_amount_gaps(statement, family, source_rows), [])
        self.assertEqual(_missing_source_label_lines(statement, family, statement.text.splitlines(),
                                                     include_label_only=True, source_rows=source_rows), set())

        statement.text = f"{values_line}\n综合收益总额"
        self.assertEqual(_statement_source_amount_rows(statement, family)[0].cells, [prefix, *amounts])

    def test_page_fraction_between_caption_fragments_is_not_an_amount(self):
        caption = '加：公允价值变动收益（损失以“－”号填列）'
        statement = Statement(
            "合并利润表",
            rows=[[caption, "", ""], ["投资收益", "18", ""]],
            text='加：公允价值变动收益（损失以“－”号填\n\n13 / 18\n2015 年第一季度报告\n\n列）\n投资收益  18',
        )
        family = "income_statement"
        source_rows = _statement_source_amount_rows(statement, family)
        self.assertEqual([row.cells for row in source_rows], [["投资收益", "18"]])
        self.assertEqual(_source_amount_gaps(statement, family, source_rows), [])

    def test_source_matching_does_not_reuse_a_completed_labels_last_fragment(self):
        parent = "归属母公司所有者的其他综合收益的税后净额"
        child = "（一）不能重分类进损益的其他综合收益"
        statement = Statement(
            "合并利润表",
            rows=[[parent, "78,121,338.95", "-10,641,826.11"], [child, "75,547,997.62", "-13,552,504.82"]],
            text=f"{parent[:-2]}\n78,121,338.95  -10,641,826.11\n净额\n\n{child}  75,547,997.62  -13,552,504.82",
        )
        source = _statement_source_amount_rows(statement, "income_statement")
        self.assertEqual([row.cells for row in source], statement.rows)
        self.assertEqual(_source_amount_gaps(statement, "income_statement", source), [])

    def test_source_matching_does_not_join_totals_when_normalization_discards_one(self):
        subtotal = "筹资活动现金流出小计"
        total = "筹资活动产生的现金流量净额"
        statement = Statement("合并现金流量表", rows=[[subtotal, "", ""], [total, "3,500,000.00", "62,395,846.22"]],
                              text=f"{subtotal}\n\n{total}  3,500,000.00  62,395,846.22")
        source = _statement_source_amount_rows(statement, "cash_flow_statement")
        self.assertEqual([row.cells for row in source], statement.rows[1:])
        self.assertEqual(_source_amount_gaps(statement, "cash_flow_statement", source), [])

    def test_caption_can_wrap_on_both_sides_of_the_line_with_amounts(self):
        family = "income_statement"
        prefix = "1.权益法下在被投资单位"
        middle = "以后将重分类进损益的其他综合收益"
        suffix = "中享有的份额"
        label = prefix + middle + suffix
        amounts = ["-5,214,396.50", "-2,310,264.48"]
        statement = Statement("合并利润表", rows=[[f"{prefix} {middle} {suffix}", *amounts]],
                              text=f"{prefix}\n\n{middle}  {amounts[0]}  {amounts[1]}\n\n{suffix}")
        source = _statement_source_amount_rows(statement, family)
        self.assertEqual(source[0].cells, [label, *amounts])
        self.assertEqual(source[0].wrapped_label_indices, (0, 4))
        self.assertEqual(_source_amount_gaps(statement, family, source), [])
        statement.rows[:] = [["项目", "本期", "上期"]]
        with redirect_stdout(io.StringIO()) as output:
            _print_flagged_markdown(ReportExtraction("report.pdf", income_statement=statement), {})
        markdown = output.getvalue().split("Saved PDF text")[0]
        self.assertIn(f"|{label}  |  {amounts[0]}  |  {amounts[1]}|", markdown)

    def test_amounts_between_two_label_fragments_match_markdown(self):
        prefix = "以公允价值计量且其变动"
        fixtures = [
            ("计入当期损益的金融资产", "88,712,600.00"),
            ("计入其他综合收益的金融资产", "667,920,043.75"),
        ]
        statement = Statement(
            "合并资产负债表",
            rows=[["项目", "本期", "上期"],
                  *[[prefix + suffix, amount, amount] for suffix, amount in fixtures]],
            text="\n\n".join(f"  {prefix}\n    {amount}    {amount}\n{suffix}"
                             for suffix, amount in fixtures),
        )
        report = sample_report()
        report.balance_sheet = statement

        with redirect_stdout(io.StringIO()) as output, patch("sys.stdout.isatty", return_value=True):
            _print_flagged_markdown(report, {}, verbose=True)
        self.assertNotIn("\033[96m", output.getvalue())
        result = audit_report(report, Path("report.pdf"))
        self.assertEqual(result["statements"]["balance_sheet"]["missing_numeric_amount_sum"], 0)

        suffix, amount = fixtures[1]
        statement.rows.pop()
        with redirect_stdout(io.StringIO()) as output, patch("sys.stdout.isatty", return_value=True):
            _print_flagged_markdown(report, {})
        self.assertIn(f"\033[38;5;208m|{prefix}{suffix}  |  {amount}  |  {amount}|\033[0m", output.getvalue())

    def test_note_only_source_caption_does_not_require_matching_amounts(self):
        report = sample_report()
        report.income_statement = Statement(
            "合并利润表",
            rows=[["项目", "本期", "上期"], ["公允价值变动收益", "136,803,316.00", "105,233,320.00"],
                  ["投资收益", "20.00", ""]],
            text="七、70  136,803,316.00  105,233,320.00\n投资收益  20.00  10.00",
        )

        result = audit_report(report, Path(report.pdf_file))

        amounts = result["statements"]["income_statement"]
        self.assertEqual(amounts["missing_numeric_amount_examples"], ["10.00"])
        self.assertFalse(any("七、70" in issue for issue in result["issues"]))

    def test_empty_duplicate_label_does_not_consume_populated_source_row(self):
        report = sample_report()
        label = "利息收入"
        amounts = ["108,493,432.67", "127,341,616.21"]
        source_line = "  ".join([label, *amounts])
        statement = Statement(
            "合并利润表",
            rows=[["项目", "本期", "上期"], [label, "", ""], [label, *amounts]],
            text=f"{label}\n{source_line}",
        )
        report.income_statement = statement

        with redirect_stdout(io.StringIO()) as output, patch("sys.stdout.isatty", return_value=True):
            _print_flagged_markdown(report, {}, verbose=True)

        self.assertNotIn("\033[96m", output.getvalue())
        statement.rows[-1][-1] = ""
        result = audit_report(report, Path("report.pdf"))
        self.assertEqual(result["statements"]["income_statement"]["missing_numeric_amount_examples"],
                         amounts[1:])

    def test_equity_heading_does_not_consume_total_amounts(self):
        report = sample_report()
        amounts = ["63,401,922,963.53", "61,840,349,851.34"]
        statement = Statement(
            "合并资产负债表",
            rows=[["项目", "附注", "本期", "上期"], ["股东权益", "", "", ""],
                  ["股东权益合计", "", *amounts]],
            text="股东权益\n股东权益合计  " + "  ".join(amounts),
        )
        report.balance_sheet = statement

        for total_label in ("股东权益合计", "所有者权益合计"):
            with self.subTest(total_label=total_label):
                statement.rows[-1][0] = total_label
                result = audit_report(report, Path("report.pdf"))
                self.assertEqual(result["statements"]["balance_sheet"]["missing_numeric_amount_sum"], 0)
        statement.rows[-1][-1] = ""
        result = audit_report(report, Path("report.pdf"))
        self.assertEqual(result["statements"]["balance_sheet"]["missing_numeric_amount_examples"],
                         amounts[1:])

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

    def test_single_space_before_explicit_note_keeps_source_columns_separate(self):
        family = "balance_sheet"
        cells = ["卖出回购金融资产款", "五(21)", "119,678,865", "119,589,441", "63,098,863", "57,568,577"]
        for line in (" 卖出回购金融资产款 五(21)   119,678,865    119,589,441     63,098,863     57,568,577",
                     " ".join(cells)):
            with self.subTest(line=line):
                statement = Statement("合并资产负债表", rows=[cells], text=line)
                [source] = sources = _statement_source_amount_rows(statement, family)
                self.assertEqual(source.cells, cells)
                self.assertEqual(_source_amount_gaps(statement, family, sources), [])
                self.assertEqual(_missing_source_label_lines(
                    statement, family, [line], include_label_only=True, source_rows=sources,
                ), set())
                self.assertEqual(_source_line_as_markdown_row(line, [12, 21, 33, 45, 57, 69]),
                                 "|" + "  |  ".join(cells) + "|")

    def test_not_applicable_cells_keep_their_source_columns(self):
        cells = ["使用权资产", "五、13", "1,807,158", "不适用", "1,748,410", "不适用"]
        line = " ".join(cells)
        statement = Statement("合并资产负债表", rows=[cells], text=line)

        [source] = _statement_source_amount_rows(statement, "balance_sheet")
        self.assertEqual(source.cells, cells)
        self.assertEqual(_source_line_as_markdown_row(line), "|" + "  |  ".join(cells) + "|")

    def test_audit_joins_wrapped_labels_defined_only_in_the_banking_chart(self):
        family = "cash_flow_statement"
        lines = ["存放同业及其他金融机构", "款项净减少额   2,826,365   -   2,179,486   -"]
        statement = Statement(
            "合并及银行现金流量表",
            rows=[["存放同业及其他金融机构款项净减少额", "", "2,826,365", "-", "2,179,486", "-"]],
            text="\n".join(lines),
        )
        source_rows = _statement_source_amount_rows(statement, family)
        self.assertEqual(_source_amount_gaps(statement, family, source_rows), [])
        self.assertEqual(_missing_source_label_lines(
            statement, family, lines, include_label_only=True, source_rows=source_rows,
        ), set())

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

    def test_audit_keeps_liability_heading_out_of_bank_borrowing_suggestion(self):
        borrowing = ["向中央银行借款", "四、18", "31,120,000", "4,250,000", "31,000,000", "4,100,000"]
        statement = Statement(
            "合并及银行资产负债表",
            rows=[["向中央银行借款四、18", *borrowing[2:]]],
            text="负债\n" + "    ".join(borrowing),
        )
        [source_row] = _statement_source_amount_rows(statement, "balance_sheet")
        self.assertEqual(source_row.cells, borrowing)
        self.assertEqual(source_row.wrapped_label_indices, ())

        report = ReportExtraction("report.pdf", balance_sheet=statement)
        with redirect_stdout(io.StringIO()) as output:
            _print_flagged_markdown(report, {})
        self.assertIn("|向中央银行借款", output.getvalue())
        self.assertNotIn("|负债向中央银行借款", output.getvalue())

        statement.rows = [["负债", "", "", "", "", ""], borrowing]
        self.assertEqual(_missing_source_label_lines(
            statement, "balance_sheet", statement.text.splitlines(), include_label_only=True,
        ), set())

    def test_strict_audit_flags_known_source_labels_without_amounts(self):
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
        self.assertTrue(any("source labels missing from Markdown" in issue
                            for issue in entry["issues"]))
        with redirect_stdout(io.StringIO()) as output, patch("sys.stdout.isatty", return_value=True):
            _print_flagged_markdown(report, {"balance_sheet": (set(), Counter())})
        self.assertIn("\033[91m向中央银行借款*\033[0m", output.getvalue())
        self.assertIn("\033[38;5;208m|向中央银行借款*|\033[0m", output.getvalue())

    def test_markdown_dump_suggests_wrapped_label_only_once(self):
        prefix = "归属于少数股东的其他综合收益的"
        suffix = "税后净额"
        values = ["43", "(285,719,665.17)", "9,450,773.02"]
        for has_short_row in (False, True):
            with self.subTest(has_short_row=has_short_row):
                report = sample_report()
                rows = [["项目", "附注", "本期", "上期"]]
                if has_short_row:
                    rows.append([suffix, *values])
                rows.append(["综合收益总额", "", "1,235.00", "2,067.00"])
                continuation = "  ".join([suffix, *values])
                report.income_statement = Statement(
                    "合并利润表", rows=rows,
                    text=f"{prefix}\n  {continuation}\n综合收益总额    1,235.00  2,067.00\n",
                )

                with redirect_stdout(io.StringIO()) as output:
                    _print_flagged_markdown(report, {"income_statement": (set(), Counter())})

                markdown, source_dump = output.getvalue().split("Saved PDF text", 1)
                markdown = unnumber_markdown_rows(markdown)
                merged_row = "|" + "  |  ".join([prefix + suffix, *values]) + "|"
                self.assertEqual(markdown.splitlines().count(merged_row), 1)
                self.assertNotIn(f"\n|{suffix} ", markdown)
                self.assertNotIn(f"\n| {suffix} ", markdown)
                self.assertIn(f"{prefix}\n  {continuation}", source_dump)

    def test_markdown_dump_joins_label_around_amount_only_line(self):
        report = sample_report()
        label = "（二）归属于少数股东的其他综合收益的税后净额"
        report.income_statement = Statement(
            "合并利润表", rows=[["项目", "本期", "上期", "累计", "上年累计"]],
            text="（二）归属于少数股东的其他综合收益的\n"
                 "                                                                     -                  -                   -                        -\n"
                 "    税后净额\n",
        )
        with redirect_stdout(io.StringIO()) as output:
            _print_flagged_markdown(report, {"income_statement": (set(), Counter())})
        markdown = output.getvalue().split("Saved PDF text", 1)[0]
        self.assertIn(label, markdown)

    def test_wrapped_cash_flow_amounts_use_original_column_offsets(self):
        prefix = "购买商品、接受劳务"
        suffix = "支付的现金"
        first, second = "6,783,016,303.12", "7,145,888,018.58"
        anchor = f"收到其他现金{'62':>16}{'1,258,632,548.50':>26}{'996,338,870.54':>24}"
        for continuation in (
            f"{first:>54}{second:>24}  {suffix}",
            f"{suffix}{first:>44}{second:>24}",
        ):
            with self.subTest(continuation=continuation):
                report = sample_report()
                report.cash_flow_statement = Statement(
                    "合并现金流量表",
                    rows=[["项目", "附注", "本期", "上期"]],
                    text=f"{anchor}\n{prefix}\n{continuation}\n",
                )
                with redirect_stdout(io.StringIO()) as output:
                    _print_flagged_markdown(report, {"cash_flow_statement": (set(), Counter())})

                markdown = output.getvalue().split("Saved PDF text", 1)[0]
                row = next(line for line in unnumber_markdown_rows(markdown).splitlines()
                           if prefix + suffix in line)
                self.assertEqual(
                    [cell.strip() for cell in row.strip("|").split("|")],
                    [prefix + suffix, "", first, second],
                )

    def test_cash_flow_suggestions_keep_adjacent_amount_rows_separate(self):
        subtotal = "筹资活动现金流出小计"
        net = "筹资活动产生的现金流量净额"
        source_rows = [
            [subtotal, "28,006,247,241.49", "27,601,874,102.30"],
            [net, "-5,695,461,733.08", "-5,163,241,695.32"],
        ]
        report = sample_report()
        report.cash_flow_statement = Statement(
            "合并现金流量表",
            rows=[["项目", "本期", "上期"]],
            text="\n\n".join("    ".join(row) for row in source_rows),
        )

        with redirect_stdout(io.StringIO()) as output, patch("sys.stdout.isatty", return_value=True):
            _print_flagged_markdown(report, {})

        markdown = output.getvalue().split("Saved PDF text", 1)[0]
        for row in source_rows:
            self.assertIn("\033[38;5;208m|" + "  |  ".join(row) + "|\033[0m", markdown)
        self.assertNotIn(subtotal + net, markdown)

    def test_cash_flow_wrap_is_checked_before_matching_a_heading(self):
        prefix = "筹资活动产生 /（使用）的现金流量"
        amounts = ["2,676,004,011.97", "(1,460,200,273.82)"]
        source_lines = [prefix, "  净额    " + "    ".join(amounts)]
        report = sample_report()
        statement = Statement(
            "合并现金流量表",
            rows=[["项目", "本期", "上期"], ["三、筹资活动产生的现金流量：", "", ""]],
            text="\n".join(source_lines),
        )
        report.cash_flow_statement = statement

        with redirect_stdout(io.StringIO()) as output:
            _print_flagged_markdown(report, {"cash_flow_statement": (set(), Counter())})

        markdown = output.getvalue().split("Saved PDF text", 1)[0]
        merged_row = "|" + "  |  ".join([prefix + "净额", *amounts]) + "|"
        markdown = unnumber_markdown_rows(markdown)
        self.assertEqual(markdown.splitlines().count(merged_row), 1)
        self.assertNotIn("\n|净额 ", markdown)

        statement.rows.append([prefix + "净额", *amounts])
        self.assertEqual(
            _missing_source_label_lines(
                statement, "cash_flow_statement", source_lines, include_label_only=True,
            ),
            set(),
        )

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

    def test_page_break_can_complete_an_already_recognized_caption(self):
        family = "balance_sheet"
        prefix = "负债和所有者权益（或股东权益）"
        suffix = "总计"
        amounts = ["304,738,184,929.86", "298,944,579,918.70"]
        values_line = "  ".join([prefix, *amounts])
        statement = Statement("合并资产负债表", rows=[[prefix + suffix, *amounts]],
                              text=f"{values_line}\n\n7 / 12\n2025 年第三季度报告\n\n{suffix}")
        source = _statement_source_amount_rows(statement, family)
        self.assertEqual(source[0].cells, [prefix + suffix, *amounts])
        self.assertEqual(_source_amount_gaps(statement, family, source), [])
        self.assertEqual(_missing_source_label_lines(statement, family, statement.text.splitlines(),
                                                     include_label_only=True, source_rows=source), set())

        statement.rows[0][-1] = "42.00"
        self.assertEqual(_source_amount_gaps(statement, family, source)[0].missing, amounts[1:])
        statement.text = f"{values_line}\n{suffix}"
        source = _statement_source_amount_rows(statement, family)
        self.assertEqual(source[0].cells, [prefix + suffix, *amounts])
        self.assertEqual(_source_amount_gaps(statement, family, source)[0].missing, amounts[1:])
        statement.rows[0][-1] = amounts[1]
        self.assertEqual(_source_amount_gaps(statement, family, source), [])
        statement.rows[:] = [[prefix, *amounts]]
        entry = audit_report(ReportExtraction("report.pdf", balance_sheet=statement), Path("report.pdf"))
        issue = next(issue for issue in entry["warnings"] if "numeric amounts missing" in issue)
        self.assertIn(f"— {prefix + suffix} [Markdown: {prefix}] (.text line 1): Counter(", issue)

    def test_label_without_amounts_can_wrap_over_multiple_continuation_lines(self):
        fragments = ["其中：对联", "营企业和合营企", "业的投资收益"]
        statement = Statement(
            "合并利润表", rows=[["项目", "本期", "上期"], [" ".join(fragments), "", ""]],
            text="\n".join([*fragments, "营业收入  20.00  10.00"]),
        )
        lines = statement.text.splitlines()
        self.assertEqual(_missing_source_label_lines(statement, "income_statement", lines,
                                                     include_label_only=True), {3})
        statement.rows.pop()
        self.assertEqual(_missing_source_label_lines(statement, "income_statement", lines,
                                                     include_label_only=True), {0, 3})

    def test_label_only_fragment_is_covered_by_a_longer_markdown_caption(self):
        fragment = "为交易目的而持有的金融资"
        statement = Statement(
            "合并现金流量表", rows=[["为交易目的而持有的金融资 产净增加额", "", ""]],
            text=fragment + "\n拆出资金净增加额",
        )
        lines = statement.text.splitlines()
        self.assertEqual(_missing_source_label_lines(statement, "cash_flow_statement", lines,
                                                     include_label_only=True), {1})

        statement = Statement("合并利润表", rows=[["其中：非流动 资产处置损失", "", ""]],
                              text="资产处置损失\n动资产处置损")
        self.assertEqual(_missing_source_label_lines(statement, "income_statement", statement.text.splitlines(),
                                                     include_label_only=True), set())

        statement.text = "资产处置损失  42.00"
        gaps = _source_amount_gaps(statement, "income_statement",
                                  _statement_source_amount_rows(statement, "income_statement"))
        self.assertEqual(gaps[0].missing, ["42.00"])

    def test_wrapped_label_with_no_amounts_matches_the_complete_markdown_label(self):
        prefix = "其中：子公司吸收少数股东投资"
        suffix = "收到的现金"
        statement = Statement(
            "合并现金流量表",
            rows=[["项目", "本期", "上期"], [prefix + suffix, "", ""]],
            text=f"  {prefix}\n\n{suffix}\n",
        )
        lines = statement.text.splitlines()
        self.assertEqual(_missing_source_label_lines(
            statement, "cash_flow_statement", lines, include_label_only=True,
        ), set())

        statement.rows.pop()
        self.assertEqual(_missing_source_label_lines(
            statement, "cash_flow_statement", lines, include_label_only=True,
        ), {0})
        self.assertEqual(_missing_source_label_lines(statement, "cash_flow_statement", lines), set())

    def test_cash_flow_label_wrap_skips_page_number_and_company_report_header(self):
        prefix = "处置固定资产、无形资产和其他长期资产收"
        suffix = "回的现金净额"
        amounts = ["6,963.13", "614,177.29"]
        statement = Statement(
            "合并现金流量表",
            rows=[["项目", "本期", "上期"], [prefix + suffix, *amounts]],
            text=(f"{prefix}    {amounts[0]}    {amounts[1]}\n\n"
                  "                  21\n"
                  "招商局公路网络科技控股股份有限公司2018 年第一季度报告全文\n\n"
                  f"{suffix}\n"),
        )
        report = sample_report()
        report.cash_flow_statement = statement
        result = audit_report(report, Path("report.pdf"))
        self.assertEqual(result["statements"]["cash_flow_statement"]["missing_numeric_amount_sum"], 0)
        self.assertFalse(any("source labels missing" in issue for issue in result["issues"]))

        statement.rows.pop()
        with redirect_stdout(io.StringIO()) as output, patch("sys.stdout.isatty", return_value=True):
            _print_flagged_markdown(report, {})
        row = "|" + "  |  ".join([prefix + suffix, *amounts]) + "|"
        self.assertIn(f"\033[38;5;208m{row}\033[0m", output.getvalue())

    def test_statement_rows_must_match_width_across_the_entire_statement(self):
        report = sample_report()
        report.balance_sheet = Statement(
            "合并资产负债表", pages=[1],
            rows=[
                ["项目", "本期", "上期"],
                ["货币资金", "1.00", "2.00"],
                ["应收账款", "3.00"],
                ["项目", "附注", "本期", "上期"],
                ["存货", "六、1", "4.00", "5.00"],
                ["固定资产", "", "6.00", "7.00"],
                ["无形资产", "", "8.00", "9.00"],
            ],
            text="1.00 2.00 3.00 4.00 5.00",
        )
        flagged = {}
        result = audit_report(report, Path("2025.pdf"), flagged=flagged)
        short_row = "balance_sheet[1]: row 3 has 2 columns; expected 3(| 应收账款 | 3.00 |)"
        long_row = "balance_sheet[1]: row 6 has 4 columns; expected 3(| 固定资产 |  | 6.00 | 7.00 |)"
        self.assertIn(short_row, result["issues"])
        self.assertIn(long_row, result["issues"])
        self.assertEqual(_format_audit_issues([long_row], width=40), f"  - {long_row}")
        self.assertEqual(flagged["balance_sheet"][0], {3, 4, 5, 6, 7})
        with redirect_stdout(io.StringIO()) as output:
            _print_flagged_markdown(report, flagged)
        preview = output.getvalue().split("Saved PDF text", 1)[0]
        self.assertIn("| 货币资金 | 1.00 | 2.00 |\n", preview)
        self.assertIn("| 固定资产 |  | 6.00 | 7.00 |\n", preview)
        self.assertNotIn("| 货币资金 | 1.00 | 2.00 |  |", preview)

    def test_exported_markdown_counts_compact_empty_edge_cells(self):
        report = _report_with_exported_markdown(sample_report(), {
            "balance_sheet": "|项目|本期|上期|\n|---|---|---|\n|货币资金|1.00||\n||2.00|3.00|\n",
        })
        result = audit_report(report, Path("report.pdf"))
        self.assertEqual(result["statements"]["balance_sheet"]["column_counts"], [3])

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
