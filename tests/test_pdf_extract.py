import tempfile
import hashlib
from contextlib import redirect_stdout
from dataclasses import asdict
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
import unittest
import json
from unittest.mock import call, patch

import pymupdf

from extract import (STATEMENTS, Statement, ReportExtraction, _collect_statement_region,
                     _income_statement_ending,
                     _markdown_with_merge_diagnostics,
                     _fill_group_and_bank_grid_amounts,
                     _bank_statement_text_rows, _find_statement_tables,
                     _match_statement_heading, _ordered_statement_evidence, _rank_report_headings, _score_statement_heading,
                     _reconcile_statement_rows, _recover_clipped_amount_parenthesis, _recover_incomplete_amounts,
                     _recover_group_and_bank_rows, _recover_split_balance_rows,
                     _recover_combined_flow_rows, _recover_flow_text_tables, _split_combined_row,
                     _recover_blank_table_rows, _recover_titleless_balance_sheet, clean_rows,
                     detect_statement_title as statement_title, extract_report, main)


def heading_evidence(title, lines=()):
    return _score_statement_heading(_match_statement_heading(title), lines)


class PDFExtractTests(unittest.TestCase):
    def test_continuation_grid_ignores_only_missing_cell_positions(self):
        rows = [
            ["资产处置收益", "55", "3,106,625.19", "388,852.05", None],
            ["六、其他综合收益的税后净额", "59", "-74,127.66", None, "-3,854,497.18"],
            ["（一）按经营持续性分类", None, None, None, None],
        ]
        self.assertEqual(clean_rows(rows, table_width=4), [
            ["资产处置收益", "55", "3,106,625.19", "388,852.05"],
            ["六、其他综合收益的税后净额", "59", "-74,127.66", "-3,854,497.18"],
            ["（一）按经营持续性分类", "", "", ""],
        ])

    def test_continuation_grid_keeps_an_actual_extra_column(self):
        rows = [["项目甲", "1", "2", None, "3"], ["项目乙", "4", "5", "6", "7"]]
        self.assertEqual(clean_rows(rows, table_width=4), [
            ["项目甲", "1", "2", "", "3"], ["项目乙", "4", "5", "6", "7"],
        ])

    def test_continuation_joins_a_wrapped_parenthetical_caption_without_moving_values(self):
        from extract import _combine_continuation_rows

        prefix = '信用减值损失（损失以“-”'
        values = ["54", "17,234,379.37", "-23,248,436.03"]
        suffix = ["号填列）", "", "", ""]
        self.assertEqual(_combine_continuation_rows([[prefix, *values], suffix], "income_statement"),
                         [[prefix + suffix[0], *values]])
        completed = [prefix + suffix[0], *values]
        self.assertEqual(_combine_continuation_rows([completed, suffix], "income_statement"),
                         [completed, suffix])
        self.assertEqual(_combine_continuation_rows(
            [["固定资产（仅含", "", "100", "80"], ["自用部分）", "", "", ""]],
            "balance_sheet",
        ), [["固定资产（仅含自用部分）", "", "100", "80"]])

    def test_short_balance_sheet_text_continuation_uses_existing_statement_context(self):
        from extract import _recover_balance_sheet_text_tables

        cells = [["其他权益工具", "10,365,803", "10,365,804", "10,365,803", "10,365,804"]]
        table = SimpleNamespace(rows=[SimpleNamespace(bbox=(72, 92, 770, 103))],
                                bbox=(72, 92, 770, 103))
        args = ([(table, cells)], [], {"其他权益工具"}, 0, 200)
        self.assertEqual(_recover_balance_sheet_text_tables(*args), [])
        recovered = _recover_balance_sheet_text_tables(*args, continuation_width=5)
        self.assertEqual(recovered[0][1], cells)

    def test_wrapped_total_comprehensive_income_suffix_has_amounts(self):
        from extract import _combine_continuation_rows

        prefix = "(一) 归属于母公司股东的综合收益"
        values = ["", "14,447,339", "12,398,249", "14,773,554", "11,182,741"]
        self.assertEqual(
            _combine_continuation_rows(
                [[prefix, "", "", "", "", ""], ["总额", *values]],
                "income_statement",
            ),
            [[prefix + "总额", *values]],
        )

    def test_three_row_oci_label_with_dash_amounts(self):
        from extract import _combine_continuation_rows

        prefix = "（二）归属于少数股东的其他综合收益的"
        rows = [[prefix, "", "", "", ""],
                ["", "-", "-", "-", "-"],
                ["税后净额", "", "", "", ""]]
        self.assertEqual(
            _combine_continuation_rows(rows, "income_statement"),
            [[prefix + "税后净额", "-", "-", "-", "-"]],
        )

    def test_recovered_grid_joins_blank_prefix_but_keeps_numeric_row_separate(self):
        from extract import _combine_continuation_rows

        prefix = "(一) 归属于母公司股东的综合收益"
        values = ["", "14,447,339", "12,398,249", "14,773,554", "11,182,741"]
        rows = [[prefix, "", "", "", "", ""], ["总额", *values]]
        self.assertEqual(
            _combine_continuation_rows(rows, "income_statement", label_only_prefix=True),
            [[prefix + "总额", *values]],
        )
        numeric_rows = [[prefix, *values], ["总额", "", "", "", "", ""]]
        self.assertEqual(
            _combine_continuation_rows(numeric_rows, "income_statement", label_only_prefix=True),
            numeric_rows,
        )

    def test_flow_text_table_without_caption_infers_split_label_columns(self):
        labels = ["销售商品、提供劳务收到的现金", "收到的税费返还",
                  "收到其他与经营活动有关的现金", "经营活动现金流入小计",
                  "购买商品、接受劳务支付的现金"]
        rows = [[label[:2], label[2:], "100", "200"] for label in labels]
        table = SimpleNamespace(bbox=(0, 0, 100, 100))
        self.assertEqual(_recover_flow_text_tables("cash_flow_statement", [(table, rows)]),
                         [(table, [[label, "100", "200"] for label in labels])])

    def test_heading_ranking_subtracts_one_per_unmatched_label_without_reset(self):
        names = ["货币资金", "应收票据", "应收账款", "预付款项", "存货"]
        for gap_size in (1, 2, 3):
            with self.subTest(gap_size=gap_size), patch("extract._statement_item_names", return_value=names):
                gap = ["未知项目甲", "(1,124) (2,616)", "未知项目乙", "未知项目丙"][:gap_size + 1]
                trace = []
                self.assertEqual(_ordered_statement_evidence(
                    [names[0], *gap, *names[1:]],
                    "合并资产负债表", minimum_balance_sheet_anchors=2, trace=trace,
                ), (False, 4))
                penalties = [line for line in trace if "unmatched label (-1)" in line]
                self.assertEqual(len(penalties), gap_size)
                self.assertIn("run=0/5, best=1, anchors=1/2", penalties[-1])
                self.assertIn("score: run=4/5", trace[-1])
                self.assertTrue(any("non-label line ignored" in line and "unmatched labels=1" in line for line in trace))
                self.assertFalse(any("reset" in line for line in trace))

    def test_heading_ranking_retries_chart_prefix_with_normalized_label(self):
        caption = "存放中央银行和存放同业及其他金融机"
        chart_name = "存放中央银行和同业及其他金融机构款项净增加额"
        for lines in ([caption], [caption, "构款项净增加额 (22,578) (4,559)"]):
            with self.subTest(lines=lines), patch("extract._statement_item_names", return_value=[
                "客户贷款及垫款净增加额", chart_name, "向中央银行借款净减少额",
            ]):
                trace = []
                self.assertEqual(_ordered_statement_evidence(
                    ["客户贷款及垫款净增加额 100 90", *lines, "向中央银行借款净减少额 20 10"],
                    "合并现金流量表", minimum_balance_sheet_anchors=3, trace=trace,
                ), (False, 3))
                self.assertTrue(any("normalized prefix match:" in line and chart_name in line for line in trace))
                self.assertFalse(any("reset after" in line for line in trace))

    def test_heading_ranking_counts_matches_regardless_of_chart_order(self):
        names = ["货币资金", "存放同业款项", "贵金属", "应收票据", "应收账款", "拆出资金"]
        for label in ("应收票据", "存放同业款", "货币资金"):
            with self.subTest(label=label), patch("extract._statement_item_names", return_value=names):
                trace = []
                self.assertEqual(_ordered_statement_evidence(
                    ["拆出资金 100 90", f"{label} 20 10"], "合并资产负债表",
                    minimum_balance_sheet_anchors=3, trace=trace,
                ), (False, 2))
                self.assertTrue(trace[-1].startswith("matched row 2"))

    def test_cash_flow_heading_ignores_captions_and_counts_wrapped_bank_labels_once(self):
        bank_names = (
            "存放中央银行款项净减少额", "存放同业及其他金融机构款项净减少额",
            "买入返售金融资产净减少额", "向中央银行借款净增加额", "客户存款净增加额",
        )
        lines = [
            "上海银行股份有限公司", "(金额单位：人民币千元)", "本集团 本行",
            "本公司 人民币百万元", "2019 年 2018 年 2019 年 2018 年",
            "存放中央银行款项净减少额 - 4,902,485 - 4,900,290",
            "", "存放同业及其他金融机构", "", "款项净减少额 1,763,767 13,809,879 1,838,767 13,859,880",
            "买入返售金融资",
            "借款净增加额 - 21,337,000 - 21,332,000",
            "客户存款净增加额 143,657,209 118,904,281 140,562,800 121,855,038",
        ]
        trace = []
        with patch("extract._statement_item_names", return_value=[]), \
                patch("extract._bank_statement_item_names", return_value=bank_names):
            self.assertEqual(_ordered_statement_evidence(
                lines, "合并现金流量表及现金流量表", minimum_balance_sheet_anchors=3, trace=trace,
            ), (True, 5))

        self.assertEqual(sum(line.startswith("layout line ignored") for line in trace), 5)
        self.assertFalse(any("unmatched label (-1)" in line for line in trace))
        self.assertTrue(any("normalized postfix match" in line for line in trace))
        self.assertEqual(sum(line.startswith("matched row") for line in trace), 5)

    def test_cash_flow_heading_counts_banking_rows_without_paired_caption(self):
        lines = [
            "项目 附注 2026年 2025年",
            "存放中央银行款项减少额 – 46,081",
            "存放同业和其他金融机构款项净减少额 – 9,327",
            "拆出资金及买入返售金融资产净减少额 14,118 –",
            "拆入资金及卖出回购金融资产款净增加额 – 54,999",
            "同业和其他金融机构存放款项净增加额 281,177 45,528",
        ]
        trace = []
        self.assertEqual(_ordered_statement_evidence(
            lines, "合并现金流量表", minimum_balance_sheet_anchors=3, trace=trace,
        ), (True, 5))
        self.assertFalse(any("unmatched label (-1)" in line for line in trace))

    def test_balance_and_income_headings_consult_banking_labels_without_paired_caption(self):
        for title, family, label in (
            ("合并资产负债表", "balance_sheet", "存放同业及其他金融机构款项"),
            ("合并利润表", "income_statement", "手续费及佣金净收入"),
        ):
            with self.subTest(family=family), patch("extract._statement_item_names", return_value=[]), \
                    patch("extract._bank_statement_item_names", return_value=(label,)) as bank_names:
                self.assertEqual(_ordered_statement_evidence(
                    [f"{label} 100 90"], title, minimum_balance_sheet_anchors=3,
                ), (False, 1))
                bank_names.assert_called_once_with(family)

    def test_bank_balance_sheet_fallback_keeps_liability_heading_and_note_separate(self):
        borrowing = ["向中央银行借款", "四、18", "31,120,000", "4,250,000", "31,000,000", "4,100,000"]
        without_note = ["拆入资金", "2,877,113", "3,049,215", "2,050,000", "3,000,000"]
        lines = [((index * 80, y, index * 80 + 40, y + 10), text)
                 for y, row in ((20, ["负债"]), (40, borrowing), (60, without_note))
                 for index, text in enumerate(row)]

        self.assertEqual(_bank_statement_text_rows(lines, 0, 100, balance_sheet=True, table_width=6), [
            ["负债", "", "", "", "", ""], borrowing, [without_note[0], "", *without_note[1:]],
        ])

    def test_continuation_restores_missing_outer_columns_and_merges_strict_fragments(self):
        rows = [
            ["外币财务报表折算差额", "七、77", "-18,223,704.00", "8,405,590.28"],
            ["归属于少数股东的其他综合收益的税后净额", "七、77", "-956,619.84", "527,258.92"],
            ["综合收益总额", "", "8,131,199,333.24", "7,640,983,517.82"],
            ["基本每股收益", "", "0.95", "0.90"],
            ["稀释每股收益", "", "0.95", "0.90"],
        ]
        def grid(x0, x1, start, end):
            return SimpleNamespace(
                bbox=(x0, start * 20, x1, end * 20),
                rows=[SimpleNamespace(bbox=(x0, i * 20, x1, (i + 1) * 20))
                      for i in range(start, end)],
            )

        strict = [(grid(230, 415, start, end), [row[1:3] for row in rows[start:end]])
                  for start, end in ((0, 3), (3, 5))]
        relaxed = [(grid(84, 537, 0, 5), rows)]
        with patch("extract._find_table_data", side_effect=[strict, relaxed]):
            self.assertEqual(_find_statement_tables(None, None, "income_statement", 0, 800,
                                                     continuation_width=4), relaxed)

    def test_balance_sheet_continuation_recovers_leading_rows_from_relaxed_grid(self):
        rows = [
            ["非流动负债合计", "881,484,165.56", "781,585,033.60"],
            ["负债合计", "36,067,664,365.30", "42,126,213,104.12"],
            ["所有者权益（或股东权益）：", "", ""],
            ["实收资本（或股本）", "100", "100"],
            ["资本公积", "90", "90"],
        ]
        grid_rows = [SimpleNamespace(bbox=(10, y, 500, y + 20)) for y in range(80, 180, 20)]
        strict = SimpleNamespace(bbox=(10, 140, 500, 180), rows=grid_rows[3:])
        relaxed = SimpleNamespace(bbox=(10, 80, 500, 180), rows=grid_rows)
        with patch("extract._find_table_data", side_effect=[[(strict, rows[3:])], [(relaxed, rows)]]):
            [(table, recovered)] = _find_statement_tables(None, None, "balance_sheet", 0, 800,
                                                          recover_leading_rows=True)
        self.assertEqual(recovered, rows)
        self.assertEqual(table.rows, grid_rows)

    def test_balance_sheet_heading_ranks_first_adoption_adjustment_caption_lower(self):
        rows = ["流动资产：", "货币资金 100 90", "结算备付金", "拆出资金",
                "交易性金融资产 50 40", "衍生金融资产", "应收票据 20 20"]
        adjustment = heading_evidence("合并资产负债表", ["单位:元", "项目 2020 年12 月31 日 2021 年1 月1 日 调整数", *rows])
        regular = heading_evidence("合并资产负债表", ["单位:元", "项目 2021 年12 月31 日 2020 年12 月31 日", *rows])
        self.assertTrue(adjustment.note_table)
        self.assertGreater(regular.rank(), adjustment.rank())

    def test_clean_balance_sheet_compacts_spurious_columns_and_separates_section_label(self):
        rows = [
            ["项目", "", "附注", "2021 年12 月31 日", "", "2020 年12 月31 日"],
            ["货币资金", None, None, "15,986,052,894.48", None, "15,671,338,845.58"],
            ["非流动资产：\n发放贷款和垫款", None, None, None, None, None],
        ]
        cleaned = clean_rows(rows, statement="balance_sheet")
        self.assertEqual(cleaned[:2], [
            ["项目", "附注", "2021 年12 月31 日", "2020 年12 月31 日"],
            ["货币资金", "", "15,986,052,894.48", "15,671,338,845.58"],
        ])
        self.assertEqual([row[0].rstrip(":：") for row in cleaned[2:]], ["非流动资产", "发放贷款和垫款"])

    def test_statement_table_selection_rejects_prose_columns_but_keeps_numeric_table(self):
        commentary = "主要原因系根据新收入准则要求重新分类"
        prose_table = SimpleNamespace(bbox=(0, 10, 500, 120))
        numeric_table = SimpleNamespace(bbox=(0, 140, 500, 250))
        prose_rows = [["项目", "本期金额", "上期金额", "说明", None]] + [
            [f"项目{i}", "100", "90", commentary, ""] for i in range(4)
        ]
        numeric_rows = [["项目", "本期金额", "上期金额"]] + [
            [f"项目{i}", "100", value] for i, value in enumerate(("90", "—", "(30)", commentary))
        ]
        rejected_boxes = []
        with patch("extract._find_table_data", return_value=[(prose_table, prose_rows),
                                                            (numeric_table, numeric_rows)]):
            result = _find_statement_tables(None, None, "income_statement", 0, 800,
                                            rejected_boxes=rejected_boxes)
        self.assertEqual(result, [(numeric_table, numeric_rows)])
        self.assertEqual(rejected_boxes, [prose_table.bbox])

    def test_rejected_prose_table_cannot_return_via_text_recovery(self):
        active = Statement("利润表")
        report = ReportExtraction("report.pdf", "hash", income_statement=active)
        box = (0, 20, 500, 70)
        row_bbox = (10, 30, 490, 40)
        table = SimpleNamespace(bbox=box, rows=[SimpleNamespace(bbox=row_bbox)])
        rows = [["营业收入", "100", "90", "主要原因系本期公司正常经营活动所致"]]
        lines = [(row_bbox, "营业收入 100 90 主要原因系本期公司正常经营活动所致")]
        with (pymupdf.open() as document,
              patch("extract._find_table_data", side_effect=[[(table, rows)], [], []]),
              patch("extract._recover_combined_flow_rows", return_value=[]) as recover):
            page = document.new_page()
            self.assertIsNone(_collect_statement_region(page, 1, lines, active, report, 0, 100))
        recover.assert_not_called()
        self.assertIsNone(report.income_statement)

    def test_income_heading_ranks_variance_analysis_columns_lower(self):
        rows = [
            "销售费用 33,110,834.66 269,490,632.88",
            "研发费用 178,852,750.23 261,641,199.63",
            "财务费用 77,688,361.08 122,408,375.27",
            "其他收益 3,847,263.74 2,553,900.00",
            "公允价值变动损益 -7,744,843.61 -1,000.00",
            "信用减值损失 1,180,985.48 22,531.75",
        ]
        caption = ["单位：元 币种：人民币", "年初至报告期期 上年年初至报告期"]
        variance_header = [*caption, "报表项目 增减幅度% 原因", "末金额 期末金额"]
        variance = heading_evidence("（2）利润表", [*variance_header, *rows])
        regular = heading_evidence("利润表", [*caption, "项目 本期金额 上期金额", *rows])
        self.assertTrue(variance.note_table)
        self.assertGreater(regular.rank(), variance.rank())

    def test_combined_income_keeps_comprehensive_income_after_diluted_eps(self):
        lines = [
            "2016 年度 2015 年度 2016 年度 2015 年度",
            "项目 附注 合并 合并 公司 公司",
            "营业收入 39 1,616,903 1,725,428 996,876 1,085,254",
            "减：营业成本 39 (1,235,707) (1,300,419) (738,834) (787,730)",
            "营业利润 48,874 56,430 (12,697) 14,556",
            "净利润 29,414 42,364 (15,551) 21,029",
            "稀释每股收益 /（亏损）（人民币元） 48 0.04 0.19 (0.08) 0.11",
            "其他综合收益 /（损失） 9,589 (20,239) 255 68",
            "归属于母公司股东的其他综合收益 /（损失）的",
            "税后净额 7,957 (16,552) 255 68",
            "综合收益 /（损失）总额 39,003 22,125 (15,296) 21,097",
            "归属于：", "母公司股东 15,857 19,101 (15,296) 21,097",
            "少数股东 23,146 3,024 - -",
            "后附财务报表附注为财务报表的组成部分",
        ]
        rows = _recover_combined_flow_rows("income_statement", lines)
        self.assertEqual(rows[0], ["", "", "2016 年度", "2015 年度", "2016 年度", "2015 年度"])
        self.assertIn(["归属于母公司股东的其他综合收益 /（损失）的税后净额",
                       "", "7,957", "(16,552)", "255", "68"], rows)
        self.assertEqual(rows[-1], ["少数股东", "", "23,146", "3,024", "-", "-"])

    def test_combined_cash_flow_text_accepts_unparenthesized_note_letters(self):
        lines = [
            "2016 年度 2015 年度 2016 年度 2015 年度",
            "项目 附注 合并 合并 公司 公司",
            "销售商品、提供劳务收到的现金 1,885,956 2,005,109 1,150,520 1,260,617",
            "经营活动产生的现金流量净额 51a 265,179 261,312 187,250 130,947",
            "投资活动产生的现金流量净额 (175,887) (215,879) (75,706) (121,692)",
            "筹资活动产生的现金流量净额 (67,007) (45,439) (109,313) (34,792)",
            "现金及现金等价物净增加 /（减少）额 51b 25,158 (1,005) 2,231 (25,537)",
            "加：期初现金及现金等价物余额 72,773 73,778 12,970 38,507",
            "期末现金及现金等价物余额 51c 97,931 72,773 15,201 12,970",
        ]
        rows = _recover_combined_flow_rows("cash_flow_statement", lines)
        self.assertEqual(rows[3][0:2], ["经营活动产生的现金流量净额", "51a"])
        self.assertEqual(rows[-3][1], "51b")
        self.assertEqual(rows[-1], ["期末现金及现金等价物余额", "51c", "97,931", "72,773", "15,201", "12,970"])
        self.assertEqual(_split_combined_row("营业外收入 55(a) 4 3 2 1")[1], "55(a)")

    def test_combined_income_text_preserves_full_labels_notes_and_four_amounts(self):
        lines = [
            "2022 年度 2021 年度 2022 年度 2021 年度",
            "项目 附注 合并 合并 公司 公司",
            "营业收入 43 3,239,167 2,614,349 1,729,735 1,413,409",
            "减：营业成本 43 (2,527,935) (2,071,504) (1,278,781) (1,036,399)",
            "营业利润 242,564 182,180 166,657 125,867",
            "加：营业外收入 55(a) 3,515 2,983 2,967 2,192",
            "净利润 163,977 114,687 129,869 84,133",
            "稀释每股收益(人民币元) 57 0.82 0.50 0.71 0.46",
            "irrelevant footer",
        ]
        rows = _recover_combined_flow_rows("income_statement", lines)
        self.assertEqual(rows[2], ["营业收入", "43", "3,239,167", "2,614,349", "1,729,735", "1,413,409"])
        self.assertEqual(rows[5][1], "55(a)")
        self.assertEqual(rows[-1], ["稀释每股收益(人民币元)", "57", "0.82", "0.50", "0.71", "0.46"])

    def test_combined_cash_flow_text_joins_wrapped_labels_and_keeps_closing_row(self):
        lines = [
            "2022 年度 2021 年度 2022 年度 2021 年度",
            "项目 附注 合并 合并 公司 公司",
            "经营活动产生的现金流量",
            "销售商品、提供劳务收到的现金 3,377,857 2,575,909 1,924,932 1,585,380",
            "经营活动产生的现金流量净额 60(a) 393,768 341,469 256,657 240,770",
            "投资活动产生的现金流量",
            "处置固定资产、油气资产、无形资产和其他",
            "长期资产收回的现金净额 729 3,780 831 2,798",
            "投资活动使用的现金流量净额 (232,971) (213,032) (140,250) (153,627)",
            "筹资活动使用的现金流量净额 (113,713) (107,971) (79,554) (95,975)",
            "加：期初现金及现金等价物余额 136,789 118,631 31,955 40,787",
            "期末现金及现金等价物余额 60(c) 191,190 136,789 68,808 31,955",
            "后附财务报表附注为财务报表的组成部分",
        ]
        rows = _recover_combined_flow_rows("cash_flow_statement", lines)
        self.assertIn(["处置固定资产、油气资产、无形资产和其他长期资产收回的现金净额",
                       "", "729", "3,780", "831", "2,798"], rows)
        self.assertEqual(rows[-1], ["期末现金及现金等价物余额", "60(c)", "191,190", "136,789", "68,808", "31,955"])
        self.assertEqual(_recover_combined_flow_rows("cash_flow_statement", lines[:-2]), [])

        interim_header = [
            "截至2021 年 截至2020 年 截至2021 年 截至2020 年",
            "6 月30 日止 6 月30 日止 6 月30 日止 6 月30 日止",
            "6 个月期间 6 个月期间 6 个月期间 6 个月期间",
        ]
        interim_rows = _recover_combined_flow_rows("cash_flow_statement", interim_header + lines[1:])
        self.assertEqual(interim_rows[0], ["", "", *[
            f"截至{year} 年 6 月30 日止 6 个月期间" for year in (2021, 2020, 2021, 2020)
        ]])
        self.assertEqual(interim_rows[1:], rows[1:])

    def test_consolidated_balance_sheet_comparative_header_corroborates_two_anchors(self):
        rows = [
            "2018年12月31日",
            "（除特别注明外，金额单位均为人民币千元）",
            "项目 附注五 期末余额 年初余额",
            "流动资产：",
            "货币资金 （一） 6,678,125 7,482,162",
            "应收票据及应收账款 （二） 10,670,383 10,511,497",
            "预付款项 （三） 322,239 222,389",
            "其他应收款 （四） 1,909,306 1,508,722",
            "存货 （五） 3,441,302 2,871,233",
        ]
        title = "合并资产负债表"
        self.assertTrue(heading_evidence(title, rows).ordered_rows)
        rows[2] = "资产 附注五 期末余额 年初余额"
        self.assertTrue(heading_evidence(title, rows).ordered_rows)
        self.assertFalse(heading_evidence(title, rows[:2] + rows[3:]).ordered_rows)

    def test_consolidated_balance_sheet_accepts_opening_balance_caption(self):
        caption = "项目 附注 期末余额 期初余额"
        rows = [
            "流动资产：",
            "货币资金 七、1 5,033,501,000.23 2,878,044,162.40",
            "以公允价值计量且其变动计入当期",
            "七、2 234,960.00 234,600.00",
            "损益的金融资产",
            "应收票据 七、4 573,711,969.42 858,019,636.14",
            "应收账款 七、5 1,438,654,313.38 922,078,089.08",
            "预付款项 七、6 93,961,816.56 87,775,416.94",
            "应收利息",
            "应收股利",
        ]
        title = "合并资产负债表"
        without_caption = heading_evidence(title, ["单位:元", *rows])
        with_caption = heading_evidence(title, ["单位:元", caption, *rows])
        self.assertTrue(with_caption.ordered_rows)
        self.assertGreater(with_caption.rank(), without_caption.rank())

    def test_generic_bank_titles_use_explicit_group_and_bank_columns(self):
        cases = [
            ("资产负债表", "2026年9月30日", [
                "现金及存放中央银行款项 307 339 307 339",
                "存放同业及其他金融机构款项 145 107 119 81",
                "贵金属 2 1 2 1",
                "拆出资金 177 184 184 192",
                "衍生金融资产 5 5 5 5",
            ]),
            ("现金流量表", "截至2026年9月30日止九个月期间", [
                "存放中央银行款项净减少额 - 10 - 10",
                "买入返售金融资产净减少额 - 100 - 98",
                "应收融资租赁款净减少额 8 13 - -",
                "为交易目的而持有的金融资产净减少额 22 - 14 -",
                "向中央银行借款净增加额 12 76 12 76",
            ]),
        ]
        for title, caption, data in cases:
            with self.subTest(title=title):
                rows = [caption, "金额单位为人民币百万元", "本集团 本行", *data]
                with_caption = heading_evidence(f"未经审计{title}", rows)
                without_caption = heading_evidence(f"未经审计{title}", rows[:2] + rows[3:])
                self.assertTrue(with_caption.ordered_rows)
                self.assertGreater(with_caption.rank(), without_caption.rank())

    def test_balance_sheet_detail_rows_do_not_reset_heading_anchors(self):
        rows = [
            "2026年9月30日",
            "单位：元 币种：人民币",
            "项目 2026年9月30日 2025年12月31日",
            "资产：",
            "货币资金 100,111 93,132",
            "其中：客户资金存款 82,980 80,578",
            "结算备付金 5,205 12,782",
            "其中：客户备付金 4,111 10,962",
            "融出资金 54,144 55,625",
            "衍生金融资产 1,763 1,088",
            "应收款项 2,203 1,995",
            "买入返售金融资产 361 6,715",
        ]
        self.assertTrue(heading_evidence("合并资产负债表", rows).ordered_rows)

    def test_group_and_bank_balance_sheet_header_corroborates_two_anchors(self):
        title = "合并及银行资产负债表"
        rows = [
            "2026年9月30日", "金额单位为人民币百万元", "本集团 本银行",
            "现金及存放中央银行款项 351 391 350 390",
            "存放同业及其他金融机构款项 283 201 269 187",
            "贵金属 52 12 52 12",
            "拆出资金 471 421 504 448",
            "衍生金融资产 36 44 36 44",
        ]
        with_caption = heading_evidence(title, rows)
        without_caption = heading_evidence(title, rows[:2] + rows[3:])
        self.assertTrue(with_caption.ordered_rows)
        self.assertGreater(with_caption.rank(), without_caption.rank())

    def test_group_and_bank_income_heading(self):
        title = "合并及银行利润表"
        rows = [
            "截至2026年9月30日止9个月期间", "金额单位为人民币百万元", "本集团 本银行",
            "营业收入 161 160 147 146",
            "利息净收入 108 110 99 101",
            "利息收入 220 235 208 223",
            "利息支出 (111) (125) (109) (122)",
            "手续费及佣金净收入 20 20 17 16",
            "手续费及佣金收入 24 24 20 19",
            "手续费及佣金支出 (4) (3) (2) (3)",
            "投资收益 34 26 33 19",
            "资产处置收益 63 20 61 19",
            "其他收益 589 438 79 52",
            "其他业务收入 545 373 76 137",
            "营业支出 (90,091) (87,541) (81,808) (79,579)",
            "税金及附加 (1,705) (1,749) (1,459) (1,479)",
            "业务及管理费 (43,016) (43,268) (38,648) (38,718)",
            "信用减值损失 (45,089) (42,227) (37,243) (36,358)",
        ]
        self.assertEqual(statement_title(title, rows), title)

    def test_paired_bank_headings_accept_benhang_scope_and_aligned_rows(self):
        for name, caption in (
            ("资产负债表", "2026年9月30日"),
            ("利润表", "截至2026年9月30日止9个月期间"),
            ("现金流量表", "截至2026年9月30日止9个月期间"),
        ):
            with self.subTest(statement=name):
                rows = [
                    caption, "金额单位为人民币百万元", "本集团 本行",
                    "金融明细甲 1 2 3 4", "金融明细乙 1 2 3 4",
                    "金融明细丙 1 2 3 4", "金融明细丁 1 2 3 4",
                    "金融明细戊 1 2 3 4",
                ]
                for conjunction in ("及", "和"):
                    title = f"合并{name}{conjunction}{name}"
                    self.assertTrue(heading_evidence(f"{title}(续)", rows).ordered_rows)
                    self.assertFalse(heading_evidence(title, rows[:2] + rows[3:]).ordered_rows)

    def test_group_and_bank_recovery_keeps_notes_out_of_amounts(self):
        rows = _recover_group_and_bank_rows([
            "本集团 本行",
            "2026 年 2025 年 2026 年 2025 年",
            "附注 6 月30 日 12 月31 日 6 月30 日 12 月31 日",
            "现金及存放中央银行款项 五、1 160,642 150,041 160,296 149,635",
            "资产总计 3,418,811 3,308,751 3,375,163 3,237,070",
        ], include_scope_header=True)
        self.assertEqual(rows[0], ["项目", "附注", "本集团", "本集团", "本行", "本行"])
        self.assertEqual(rows[1], ["现金及存放中央银行款项", "五、1", "160,642", "150,041", "160,296", "149,635"])
        self.assertEqual(rows[2], ["资产总计", "", "3,418,811", "3,308,751", "3,375,163", "3,237,070"])

    def test_group_and_bank_recovery_splits_not_applicable_cells(self):
        for note in ("五、13", "五、 13"):
            with self.subTest(note=note):
                cells = ["使用权资产", note, "1,807,158", "不适用", "1,748,410", "不适用"]
                rows = _recover_group_and_bank_rows([
                    "附注 本集团 本行",
                    " ".join(cells),
                ], include_scope_header=False, statement="balance_sheet")
                self.assertEqual(rows, [cells])

    def test_paired_income_scope_on_note_line_preserves_amount_and_note_columns(self):
        rows = _recover_group_and_bank_rows([
            "附注 本集团 本行",
            "截至2024年 截至2023年 截至2024年 截至2023年",
            "6月30日止 6月30日止 6月30日止 6月30日止",
            "六个月期间 六个月期间 六个月期间 六个月期间",
            "利息收入 46,517,661 47,480,710 44,971,395 46,516,825",
            "利息支出 (30,342,609) (29,350,924) (29,126,368) (28,572,914)",
            "利息净收入 五(35) 16,175,052 18,129,786 15,845,027 17,943,911",
            "手续费及佣金收入 2,435,838 3,072,689 2,044,746 2,587,711",
            "以摊余成本计量的",
            "金融资产终止确",
            "认产生的收益 5,563,196 1,504,030 5,563,196 1,504,030",
            "基本每股收益(人民币元) 五(44) 0.91 0.90",
        ], include_scope_header=True)
        self.assertEqual(rows, [
            ["项目", "附注", "本集团", "本集团", "本行", "本行"],
            ["", "", "截至2024年 6月30日止 六个月期间", "截至2023年 6月30日止 六个月期间",
             "截至2024年 6月30日止 六个月期间", "截至2023年 6月30日止 六个月期间"],
            ["利息收入", "", "46,517,661", "47,480,710", "44,971,395", "46,516,825"],
            ["利息支出", "", "(30,342,609)", "(29,350,924)", "(29,126,368)", "(28,572,914)"],
            ["利息净收入", "五(35)", "16,175,052", "18,129,786", "15,845,027", "17,943,911"],
            ["手续费及佣金收入", "", "2,435,838", "3,072,689", "2,044,746", "2,587,711"],
            ["以摊余成本计量的金融资产终止确认产生的收益", "", "5,563,196", "1,504,030", "5,563,196", "1,504,030"],
            ["基本每股收益(人民币元)", "五(44)", "0.91", "0.90", "", ""],
        ])

    def test_balance_sheet_grid_restores_label_clipped_by_left_edge(self):
        title = "合并及银行资产负债表"
        header = ["项目", "附注", "期末余额", "年初余额"]
        active = Statement(title, rows=[header])
        report = ReportExtraction("report.pdf", "hash", balance_sheet=active)
        rows = [["产", "", "", ""], ["产总计", "", "100", "90"], ["产", "", "", ""],
                ["货币资金", "", "50", "30"]]
        boxes = [(96, y, 520, y + 12) for y in (170, 190, 210, 230)]
        table = SimpleNamespace(bbox=(96, 170, 520, 242), rows=[SimpleNamespace(bbox=box) for box in boxes])
        lines = [((86, 170, 109, 182), "资产"),
                 ((86, 190, 128, 202), "资产总计"),
                 ((98, 210, 120, 222), "资产")]
        with pymupdf.open() as document, patch("extract._find_table_data", side_effect=[[], [], [(table, rows)]]):
            page = document.new_page()
            page.insert_text((90, 175), "statement clip is not empty")
            with redirect_stdout(StringIO()) as output:
                _collect_statement_region(page, 1, lines, active, report, 0, 250, verbose=True)
            self.assertAlmostEqual(active.source_rows[0]["bbox"][0], 86 / page.rect.width)
            self.assertAlmostEqual(active.source_rows[2]["bbox"][0], 96 / page.rect.width)

        self.assertEqual(active.rows, [
            header, ["资产", "", "", ""], ["资产总计", "", "100", "90"], ["产", "", "", ""], rows[-1],
        ])
        self.assertEqual(active.source_rows[1]["cells"], ["资产总计", "", "100", "90"])
        self.assertIn("expanded first-column bound x=96.00 -> 86.00", output.getvalue())

    def test_paired_cash_flow_prefers_visual_columns_for_wrapped_label(self):
        title = "合并及银行现金流量表"
        active = Statement(title)
        report = ReportExtraction("report.pdf", "hash", cash_flow_statement=active)
        amounts = ["5,521,490", "1,531,321", "5,511,569", "1,397,507"]
        lines = [
            ((100, 150, 500, 155), "项目 附注 集团口径 银行口径"),
            ((100, 160, 200, 165), "存放同业及其他金融机构"),
            ((100, 170, 500, 175), "款项净减少额 2,826,365 - 2,179,486 -"),
            ((100, 180, 200, 185), "存放中央银行款项"),
            ((100, 190, 500, 195), "净减少额 " + " ".join(amounts)),
        ]
        box = (100, 190, 500, 195)
        table = SimpleNamespace(bbox=box, rows=[SimpleNamespace(bbox=box)])
        distorted_row = ["净减少额 5,521,490", "1,531,321", "", "5,511,569", "1,397,507"]
        with pymupdf.open() as document, patch(
            "extract._find_statement_tables", return_value=[(table, [distorted_row])]
        ):
            page = document.new_page()
            page.insert_text((100, 175), "statement clip is not empty")
            _collect_statement_region(page, 1, lines, active, report, 100, 250)

        self.assertEqual(active.rows, [
            ["项目", "附注", "", "", "", ""],
            ["存放同业及其他金融机构款项净减少额", "", "2,826,365", "-", "2,179,486", "-"],
            ["存放中央银行款项净减少额", "", *amounts],
        ])

    def test_statement_reconciliation_checks_both_directions_and_column_values(self):
        source = [
            "金额单位：人民币千元", "存放同业及其他金融机构", "款项净减少额 五、13 (7,246) –",
            "利息收入 3 100 90", "客户存款净增加额 20 19", "客户存款净增加额 20 19",
        ]
        collected = [
            ["存放同业及其他金融机构款项净减少额", "五、13", "–", "(7,246)"],
            ["利息收入", "3", "100", "90"],
            ["客户存款净增加额", "", "20", "19"],
            ["拆入资金净增加额", "", "30", "29"],
        ]
        issues = _reconcile_statement_rows(
            "cash_flow_statement", source, collected, [["项目", "附注", "本期", "上期"]],
            first_row_number=8,
        )
        self.assertEqual(len(issues), 3)
        self.assertIn("collected row 8 '存放同业及其他金融机构款项净减少额' could not be reconciled", issues[0])
        self.assertIn("PDF row '客户存款净增加额' has no confirmed collected counterpart", issues[1])
        self.assertIn("collected row 11 '拆入资金净增加额' has no confirmed PDF counterpart", issues[2])

        duplicates = _reconcile_statement_rows(
            "cash_flow_statement", ["客户存款净增加额 20 19", "客户存款净增加额 30 29"],
            [["客户存款净增加额", "30", "29"], ["客户存款净增加额", "20", "19"]],
            [["项目", "本期", "上期"]], first_row_number=1,
        )
        self.assertEqual(len(duplicates), 2)
        self.assertTrue(all("could not be reconciled" in issue for issue in duplicates))

    def test_clipped_amount_parenthesis_requires_matching_source_row(self):
        label = "筹资活动产生的现金流量净额"
        cells = [label, "", "", "", "(7,246)", "(21,365"]
        bbox = (75, 369, 533, 380)
        lines = [
            ((56, 369, 195, 380), label),
            ((435, 369, 465, 380), "(7,246)"),
            ((501, 369, 536, 380), "(21,365)"),
        ]
        self.assertEqual(_recover_clipped_amount_parenthesis(cells, bbox, lines), [*cells[:-1], "(21,365)"])
        for replacement in (((501, 369, 536, 380), "(21,365"),
                            ((501, 369, 536, 380), "(21,366)"),
                            ((501, 390, 536, 401), "(21,365)")):
            with self.subTest(replacement=replacement):
                self.assertIsNone(_recover_clipped_amount_parenthesis(cells, bbox, [*lines[:-1], replacement]))

    def test_incomplete_parenthesized_amounts_require_unique_pdf_confirmation(self):
        label = "筹资活动产生的现金流量净额"
        source = f"{label} (12,345) (3,456) (789) (42)"
        cells = [label, "12,345)", "3,456)", "(", ")"]
        self.assertEqual(_recover_incomplete_amounts(cells, [source]),
                         [label, "(12,345)", "(3,456)", "(789)", "(42)"])
        self.assertIsNone(_recover_incomplete_amounts(cells, [source, source.replace("(42)", "(43)")]))
        self.assertIsNone(_recover_incomplete_amounts(cells, [source.replace("(12,345)", "12,345")]))
        issues = _reconcile_statement_rows(
            "cash_flow_statement", [], [cells], [], first_row_number=3,
        )
        self.assertEqual(sum("incomplete amount" in issue for issue in issues), 4)

    def test_cash_flow_prefers_intact_pdf_values_and_respects_company_boundary(self):
        title = "合并现金流量表"
        header = ["附注", "2025年", "2024年"]
        active = Statement(title, rows=[header, ["收到的税费返还", "1", "2"]])
        report = ReportExtraction("report.pdf", cash_flow_statement=active)
        grid_rows = [
            ["", "", "附注", "2025年", "2024年"],
            ["经营活动现金流出小计", "(566,560) (", "642,635"],
            ["投资活动产生的现金流量", "", ""],
            ["收回投资收到的现金", "911", "900"],
            ["客户存款净增加额", "999", "888"],
        ]
        boxes = [(75, y, 535, y + 10) for y in (20, 40, 60, 80, 120)]
        table = SimpleNamespace(bbox=(75, 20, 535, 130), rows=[SimpleNamespace(bbox=box) for box in boxes])
        lines = list(zip(boxes, [
            "附注 2025年 2024年",
            "经营活动现金流出小计 (566,560) (642,635)",
            "投资活动产生的现金流量",
            "收回投资收到的现金 910 900",
            "客户存款净增加额 999 888",
        ]))
        with pymupdf.open() as document, patch("extract._find_statement_tables", return_value=[(table, grid_rows)]):
            page = document.new_page()
            with patch.object(page, "get_text", return_value="cash flow source"):
                _collect_statement_region(page, 1, lines, active, report, 10, 100, statement_boundary_below=True)

        self.assertEqual(active.rows[2:], [
            ["经营活动现金流出小计", "(566,560)", "(642,635)"],
            ["投资活动产生的现金流量", "", ""],
            ["收回投资收到的现金", "910", "900"],
        ])
        self.assertEqual([entry["cells"] for entry in active.source_rows], active.rows[2:])

    def test_two_amount_cash_flow_grid_repairs_only_proven_splits(self):
        title = "合并现金流量表"
        prior = [["项目", "本期", "上期"], ["收取的利息", "100", "90"]]
        active = Statement(title, rows=prior.copy())
        report = ReportExtraction("report.pdf", "hash", cash_flow_statement=active)
        grid_rows = [
            ["筹资活动产生/(使用)的现金流量净额 67", ",101,012 11,263,222"],
            ["四、汇率变动对现金及现金等价物的影响 (", "211,122) (232,363)"],
            ["自定义项目", "30", "20"],
            ["未收录项目 4", ",000 5,000"],
            ["加：期初现金及现金等价物余额 49", ",970,881 47,309,013"],
            ["购建长期资产支付的现金 (", "556,182 (389,145)"],
        ]
        source = "\n".join([
            "筹资活动产生/(使用)的现金流量净额  67,101,012  11,263,222",
            "四、汇率变动对现金及现金等价物的影响  (211,122)  (232,363)",
            "自定义项目  30  20",
            "未收录项目  4,000  5,000",
            "加：期初现金及现金等价物余额  49,970,881  47,309,013",
            "加：期初现金及现金等价物余额  49,970,881  47,309,013",
            "购建长期资产支付的现金  (556,182  (389,145)",
        ])
        boxes = [(90, y, 500, y + 10) for y in range(100, 220, 20)]
        table = SimpleNamespace(bbox=(90, 100, 500, 210), rows=[SimpleNamespace(bbox=box) for box in boxes])
        with pymupdf.open() as document, patch("extract._find_statement_tables", return_value=[(table, grid_rows)]):
            page = document.new_page()
            with patch.object(page, "get_text", return_value=source):
                _collect_statement_region(page, 2, [], active, report, 0, 250)

        expected = [
            ["筹资活动产生/(使用)的现金流量净额", "67,101,012", "11,263,222"],
            ["四、汇率变动对现金及现金等价物的影响", "(211,122)", "(232,363)"],
            *grid_rows[2:],
        ]
        self.assertEqual(active.rows, prior + [row + [""] * (3 - len(row)) for row in expected])
        self.assertEqual([row["cells"] for row in active.source_rows], expected)
        self.assertEqual(active.text, source + "\n")

    def test_headerless_visual_recovery_uses_label_or_trailing_amounts(self):
        rows = _recover_group_and_bank_rows([
            "上海银行股份有限公司",
            "2024",
            "资产",
            "货币资金",
            "自定义报表项目 1,250.50 (100)",
            "第 2 页",
            "不属于本表的行 300 400",
        ], include_scope_header=True, allow_headerless=True, statement="balance_sheet")

        self.assertEqual(rows, [
            ["项目", "", ""], ["资产", "", ""], ["货币资金", "", ""],
            ["自定义报表项目", "1,250.50", "(100)"],
        ])

    def test_headerless_visual_recovery_keeps_wrapped_chart_heading(self):
        rows = _recover_group_and_bank_rows([
            "不能重分类进损益的其", "他综合收益：", "自定义报表项目 10 20 30 40",
        ], include_scope_header=False, allow_headerless=True)
        self.assertEqual(rows, [["不能重分类进损益的其他综合收益：", "", "", "", ""],
                                ["自定义报表项目", "10", "20", "30", "40"]])

    def test_paired_income_joins_long_banking_labels_before_assigning_amounts(self):
        rows = _recover_group_and_bank_rows([
            "附注 本集团 本行",
            "- 其他权益工具投资", "公允价值变动", "净损益 222,765 17,877 222,765 17,877",
            "- 以公允价值计量且其", "变动计入其他综", "合收益的债务工", "具公允价值变动",
            "净损益 1,331,312 (57,103) 725,915 65,943",
        ], include_scope_header=False)
        self.assertEqual(rows, [
            ["- 其他权益工具投资公允价值变动净损益", "", "222,765", "17,877", "222,765", "17,877"],
            ["- 以公允价值计量且其变动计入其他综合收益的债务工具公允价值变动净损益",
             "", "1,331,312", "(57,103)", "725,915", "65,943"],
        ])

    def test_paired_income_joins_banking_label_after_detached_amounts(self):
        prefix = "-以公允价值计量且其变动计入其他综合收益"
        fair_value = ["(1,003,224)", "(850,170)", "(207,035)", "(587,213)"]
        credit_loss = ["596,755", "(284,565)", "263,394", "(276,487)"]
        rows = _recover_group_and_bank_rows([
            prefix, " ".join(fair_value), "的债务工具公允价值变动",
            prefix, " ".join(credit_loss), "的债务工具信用损失准备",
            "归属于母公司股东的其他综合收益的税后净额", "1 2 3 4",
            "归属于少数股东的其他综合收益的税后净额", "5 6 7 8",
        ], include_scope_header=False, allow_headerless=True, expected_amount_columns=4)

        self.assertEqual(rows, [
            [prefix + "的债务工具公允价值变动", *fair_value],
            [prefix + "的债务工具信用损失准备", *credit_loss],
            ["归属于母公司股东的其他综合收益的税后净额", "1", "2", "3", "4"],
            ["归属于少数股东的其他综合收益的税后净额", "5", "6", "7", "8"],
        ])

    def test_grid_rows_below_repeated_heading_are_collected_only_in_next_region(self):
        title = "合并资产负债表"
        active = Statement(title, rows=[["项目", "期末余额", "年初余额"]])
        report = ReportExtraction("report.pdf", "hash", balance_sheet=active)
        cells = ["货币资金", "100", "90"]
        bbox = (20, 150, 400, 160)
        header_box = (20, 30, 400, 40)
        table = SimpleNamespace(bbox=(20, 30, 400, 160), rows=[
            SimpleNamespace(bbox=header_box), SimpleNamespace(bbox=bbox),
        ])
        grid = [(table, [["上海银行股份有限公司", "", ""], cells])]
        with pymupdf.open() as document, patch("extract._find_statement_tables", return_value=grid):
            page = document.new_page()
            page.insert_text((20, 40), "Page header")
            page.insert_text((20, 155), "100 90")
            self.assertIs(_collect_statement_region(
                page, 2, [], active, report, 0, 100, continuation_heading_below=True
            ), active)
            self.assertEqual(active.rows, [["项目", "期末余额", "年初余额"]])
            _collect_statement_region(page, 2, [], active, report, 115, 250)

        self.assertEqual(active.rows.count(cells), 1)
        self.assertEqual([row["cells"] for row in active.source_rows], [cells])

    def test_group_bank_collection_uses_grid_amounts_when_visual_amounts_are_blank(self):
        label = "现金及存放中央银行款项"
        amounts = ["133,442,836", "136,346,779", "132,697,667", "135,822,668"]
        grid_row = [label, "五、1", *amounts]
        bbox = (97.72, 259.51, 535.99, 265.15)
        lines = [
            ((97, 220, 500, 225), "本集团 本行"),
            ((97, 230, 500, 235), "附注 12 月31 日"),
            ((97, 240, 110, 245), "资产"),
            ((97, 250, 200, 255), f"{label} 五、1"),
            ((240, 260, 535, 265), " ".join(amounts)),
        ]
        table = SimpleNamespace(bbox=bbox, rows=[SimpleNamespace(bbox=bbox)])
        title = "合并资产负债表和资产负债表"

        def collect(page, verbose=False, trace_cell_split=False):
            active = Statement(title)
            report = ReportExtraction("report.pdf", "hash", balance_sheet=active)
            with patch("extract._find_table_data", side_effect=[[], [], [(table, [grid_row])]]):
                # Treat this one-row text grid as a page continuation so it clears the grid threshold.
                active.rows.append(["项目", "附注", "本集团", "本集团", "本行", "本行"])
                _collect_statement_region(page, 170, lines, active, report, 0, 300, verbose=verbose,
                                          trace_cell_split=trace_cell_split)
            return active

        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((97, 255), "statement clip is not empty")
            quiet = collect(page, False)
            with redirect_stdout(StringIO()) as output:
                verbose = collect(page, True)
            with redirect_stdout(StringIO()) as split_output:
                traced = collect(page, trace_cell_split=True)

        self.assertEqual(verbose, quiet)
        self.assertEqual(traced, quiet)
        split_trace = split_output.getvalue().splitlines()
        self.assertTrue(all(line.startswith("\033[35m") and line.endswith("\033[0m")
                            and "\033[91m" not in line for line in split_trace))
        for message in ("Cell split trace:", "PyMuPDF lines_strict detector", "PyMuPDF lines detector",
                        "PyMuPDF text detector", "group/bank visual candidate row", "collected output row"):
            self.assertTrue(any(message in line for line in split_trace), message)
        self.assertIn(grid_row, verbose.rows)
        source = next(row for row in verbose.source_rows if row["cells"] == grid_row)
        self.assertIsNotNone(source["bbox"])
        trace = output.getvalue()
        self.assertIn("forwarded text table 1 row 1, bbox=(97.72, 259.51, 535.99, 265.15)", trace)
        self.assertIn("matched scope caption on visual line 1", trace)
        self.assertIn(f"rejected detached amounts {amounts!r}", trace)
        self.assertIn("including any note", trace)
        self.assertIn("accepted grid row amounts (unique matching group/bank visual row had blank amounts)", trace)
        self.assertIn(f"collected output row: {grid_row!r}", trace)

    def test_group_bank_grid_backfill_skips_populated_or_ambiguous_rows(self):
        label = "现金及存放中央银行款项"
        blank = [label, "五、1", "", "", "", ""]
        grid = [label, "五、1", "133", "136", "132", "135"]
        cases = (
            ([[*blank[:-4], "100", "", "", ""]], [grid], 300),
            ([blank], [grid, grid], 300),
            ([blank, blank], [grid], 300),
            ([blank], [[label, "五、2", *grid[-4:]]], 300),
            ([blank], [[*grid[:-1], ""]], 300),
            ([blank], [grid], 259),
        )
        for visual, detected, bottom in cases:
            with self.subTest(visual=visual, detected=detected, bottom=bottom):
                rows = [list(cells) for cells in visual]
                bbox = (97, 259, 535, 265)
                table = SimpleNamespace(rows=[SimpleNamespace(bbox=bbox) for _ in detected])
                self.assertEqual(_fill_group_and_bank_grid_amounts(rows, [(table, detected)], 0, bottom),
                                 ({}, set()))
                self.assertEqual(rows, visual)

    def test_split_balance_caption_preserves_notes_and_period_amounts(self):
        lines = [
            "2026 年6 月30 日", "金额均以人民币千元列示",
            "2026 年 2025 年", "附注 6 月30 日 12 月31 日",
            "资产",
            "现金及存放中央银行款项 五、1 123,417,614 128,778,161",
            "存放同业及其他金融机构款项 五、2 24,217,466 35,073,384",
            "贵金属 8,755,405 2,611,322",
            "拆出资金 五、3 53,442,042 35,967,066",
            "衍生金融资产 五、4 6,983,805 7,067,061",
            "金融投资： 五、7",
            "- 交易性金融资产 362,101,274 344,054,750",
            "资产总计 3,237,323,805 3,021,819,887",
        ]
        title = "合并资产负债表"
        with_caption = heading_evidence(title, lines)
        without_caption = heading_evidence(title, lines[:2] + lines[4:])
        self.assertTrue(with_caption.ordered_rows)
        self.assertGreater(with_caption.rank(), without_caption.rank())
        rows = _recover_split_balance_rows(lines, include_header=True)
        self.assertEqual(rows[0], ["项目", "附注", "2026年6 月30 日", "2025年12 月31 日"])
        self.assertEqual(rows[2], ["现金及存放中央银行款项", "五、1", "123,417,614", "128,778,161"])
        self.assertEqual(rows[-2], ["交易性金融资产", "", "362,101,274", "344,054,750"])
        self.assertEqual(rows[-1], ["资产总计", "", "3,237,323,805", "3,021,819,887"])

    def test_titleless_combined_balance_sheet_requires_matching_continuation(self):
        assets = [
            "资产 附注 合并 合并 公司 公司", "流动资产",
            "货币资金 7 25 20 15 10", "交易性金融资产 5 4 3 2",
            "衍生金融资产 8 10 8 6 4", "应收账款 9 20 16 12 8",
            "存货 13 40 32 24 16", "资产总计 100 80 60 40",
        ]
        continuation = [
            "2022 年12 月31 日合并及公司资产负债表(续)",
            "金额单位为人民币百万元",
            "2022 年12 月31 日 2021 年12 月31 日 2022 年12 月31 日 2021 年12 月31 日",
            "负债及股东权益 附注 合并 合并 公司 公司", "流动负债",
            "短期借款 26 50 40 30 20", "负债及股东权益总计 100 80 60 40",
        ]
        statement = _recover_titleless_balance_sheet(assets, continuation, 111)
        self.assertIsNotNone(statement)
        self.assertEqual(statement.pages, [111, 112])
        self.assertIn(["货币资金", "7", "25", "20", "15", "10"], statement.rows)
        self.assertIsNone(_recover_titleless_balance_sheet(
            assets, [*continuation[:-1], "负债及股东权益总计 100 80 60 41"], 111))

        sparse_assets = [*assets[:3], "预付款项 5 4 3 2", "其他应收款 8 10 8 6 4", *assets[5:]]
        split_dates = [
            *continuation[:2], "2022 年 2021 年 2022 年 2021 年",
            "12 月31 日 12 月31 日 12 月31 日 12 月31 日", *continuation[3:],
        ]
        self.assertIsNone(_recover_titleless_balance_sheet(sparse_assets, split_dates, 111))
        statement = _recover_titleless_balance_sheet(
            [continuation[0].removesuffix("(续)"), *sparse_assets], split_dates, 111)
        self.assertIsNotNone(statement)
        self.assertEqual(statement.rows[0][2:4], ["2022-12-31（合并）", "2021-12-31（合并）"])

    def test_cli_selected_manual_export_uses_report_metadata_in_progress_log(self):
        pdf_hash = "34c30759e088dc5ddc506267213f7698"
        report = {"pdf_hash": pdf_hash, "stock_code": "000333",
                  "reporting_date": "2017-06-30", "local_path": "report.pdf"}
        with patch("extract.LineItemStorage") as factory, \
                patch("extract.has_exported_markdown", return_value=True), \
                patch("extract.markdown_source", return_value="manual-edited"), \
                patch("extract.extract_report") as extract_pdf, \
                patch("builtins.print") as output, \
                patch("sys.argv", ["extract.py", "--hash", pdf_hash]):
            storage = factory.return_value.__enter__.return_value
            storage.get_report_by_hash.return_value = report
            self.assertEqual(main(), 0)
            output.assert_any_call(
                f"Extract {pdf_hash} 000333 2017-06-30: Markdown source: manual-edited", flush=True)
            storage.update_report_digestion_stage.assert_called_once_with(pdf_hash, "ExtractOK")
            extract_pdf.assert_not_called()

    def test_recover_blank_strict_table_row_from_relaxed_extraction(self):
        strict_row = SimpleNamespace(bbox=(0, 10, 100, 20))
        relaxed_row = SimpleNamespace(bbox=(0, 10, 100, 20))
        strict_table = SimpleNamespace(bbox=(0, 0, 100, 30), rows=[strict_row])
        relaxed_table = SimpleNamespace(bbox=(0, 0, 100, 30), rows=[relaxed_row])
        result = _recover_blank_table_rows(
            "balance_sheet",
            [(strict_table, [["资本公积", "", ""]])],
            [(relaxed_table, [["资本公积", "1,752,043,671.89", "1,720,618,162.56"]])],
        )
        self.assertEqual(result[0][1][0][1:], ["1,752,043,671.89", "1,720,618,162.56"])

    def test_relaxed_grid_wins_when_it_confirms_split_strict_cells(self):
        strict_rows = [
            ["项目 2024 年半年度 2023 年半年度", None, None],
            ["自定义 收益 1,200.00 -850.00", None, None],
            ["自定义支出 500.00 300.00", None, None],
            ["自定义费用 80.00 60.00", None, None],
            ["自定义成本 20.00 10.00", None, None],
        ]
        relaxed_rows = [
            ["项目", "2024 年半年度", None, "2023 年半年度", None],
            ["自定义收益", "1,200.00", None, "-850.00", None],
            ["自定义支出", "300.00", None, "500.00", None],
            ["自定义费用", "80.00", None, "61.00", None],
            ["自定义成本", "20.00", None, "10.00", None],
        ]
        row_bounds = [SimpleNamespace(bbox=(0, y, 100, y + 10)) for y in range(0, 50, 10)]
        strict = SimpleNamespace(bbox=(0, 0, 100, 50), rows=row_bounds, extract=lambda: strict_rows)
        relaxed = SimpleNamespace(bbox=(0, 0, 100, 70), rows=[
            *row_bounds[:-1], SimpleNamespace(bbox=(0, 60, 100, 70)),
        ], extract=lambda: relaxed_rows)
        clip = pymupdf.Rect(0, 0, 100, 100)
        with patch("pymupdf.Page.find_tables", side_effect=[
            SimpleNamespace(tables=[strict]), SimpleNamespace(tables=[relaxed]),
        ]) as find_tables, pymupdf.open() as document:
            result = _find_statement_tables(document.new_page(), clip, "income_statement", 0, 100)
        self.assertEqual(result, [(strict, [
            ["项目", "2024 年半年度", "2023 年半年度"],
            ["自定义收益", "1,200.00", "-850.00"],
            *strict_rows[2:],
        ])])
        self.assertEqual(find_tables.call_args_list, [
            call(clip=clip, strategy="lines_strict"), call(clip=clip, strategy="lines"),
        ])

    def test_packed_statement_caption_triggers_relaxed_grid_and_requires_ordered_agreement(self):
        bounds = (0, 0, 100, 50)
        geometry = [SimpleNamespace(bbox=(0, y, 100, y + 10)) for y in range(0, 50, 10)]
        body = [["货币资金", "100.00", "90.00"]] * 4
        for label, periods, agrees in (
            ("项目", ["期末余额", "期初余额"], True),
            ("科目", ["期末余额", "期初余额"], True),
            ("项目", ["期初余额", "期末余额"], False),
        ):
            with self.subTest(label=label, periods=periods):
                strict_caption = [f"{label} 期末余额 期初余额", None, None]
                relaxed_caption = [label, *periods]
                strict = SimpleNamespace(bbox=bounds, rows=geometry)
                relaxed = SimpleNamespace(bbox=bounds, rows=geometry)
                with patch("extract._find_table_data", side_effect=[
                    [(strict, [strict_caption, *body])], [(relaxed, [relaxed_caption, *body])],
                ]) as detect:
                    result = _find_statement_tables(None, None, "balance_sheet", 0, 50)
                self.assertEqual([args[-1] for args, _ in detect.call_args_list], ["lines_strict", "lines"])
                self.assertEqual(result[0][1][0], relaxed_caption if agrees else strict_caption)

    def test_relaxed_grid_is_used_before_text_when_strict_grid_is_missing(self):
        rows = [["项目", "附注", "2023年12月31日", "2022年12月31日"],
                ["流动资产", "", "", ""],
                ["非流动资产", "", "", ""],
                ["非流动资产合计", "", "823,744,563", "714,716,479"],
                ["资产总计", "", "1,829,439,189", "1,613,282,322"]]
        table = SimpleNamespace(extract=lambda: rows)
        clip = pymupdf.Rect(0, 0, 600, 800)
        with patch("pymupdf.Page.find_tables", side_effect=[
            SimpleNamespace(tables=[]), SimpleNamespace(tables=[table]),
        ]) as find_tables, pymupdf.open() as document:
            self.assertEqual(
                _find_statement_tables(document.new_page(), clip, "balance_sheet", 0, 800),
                [(table, rows)],
            )
        self.assertEqual(find_tables.call_args_list, [
            call(clip=clip, strategy="lines_strict"),
            call(clip=clip, strategy="lines"),
        ])

    def test_cli_queries_downloaded_reports_without_path_arguments(self):
        with patch("extract.extract_report", return_value=ReportExtraction(
                "reports/report.pdf", pdf_hash="registered",
                stock_code="600519", reporting_date="2025-12-31",
                balance_sheet=Statement("合并资产负债表", text="Assets"),
                income_statement=Statement("合并利润表", text="Profit"),
                cash_flow_statement=Statement("合并现金流量表", text="Cash"))) as extract, \
                patch("extract.LineItemStorage") as factory, patch("builtins.print"), \
                patch("sys.argv", ["extract.py"]):
            storage = factory.return_value.__enter__.return_value
            storage.get_reports_at_FileOK.return_value = [
                {"pdf_hash": "registered", "local_path": "reports/report.pdf",
                 "stock_code": "600519", "reporting_date": "2025-12-31"}]
            self.assertEqual(main(), 0)
            storage.get_reports_at_FileOK.assert_called_once_with()
            extract.assert_called_once_with(Path("reports/report.pdf").resolve(), verbose=False, trace_cell_split=False)
            storage.get_report_digestion_stage.assert_not_called()
            self.assertEqual(storage.store_extracted_report.call_args.args[0], "registered")

    def test_cli_retry_queries_extract_errors(self):
        with patch("extract.LineItemStorage") as factory, patch("builtins.print") as output, \
                patch("sys.argv", ["extract.py", "--retry"]):
            storage = factory.return_value.__enter__.return_value
            storage.get_reports_at_FileOK.return_value = []
            self.assertEqual(main(), 0)
            storage.get_reports_at_FileOK.assert_called_once_with(stock_code=None, retry=True)
            output.assert_called_once_with("No reports at ExtractErr stage.")

    def test_cli_marks_metadata_mismatch_as_extraction_error(self):
        with patch("extract.extract_report", return_value=ReportExtraction(
                "report.pdf", pdf_hash="registered", stock_code="000001", reporting_date="2025-12-31")), \
                patch("extract.LineItemStorage") as factory, patch("builtins.print"), \
                patch("sys.argv", ["extract.py"]):
            storage = factory.return_value.__enter__.return_value
            storage.get_reports_at_FileOK.return_value = [{
                "pdf_hash": "registered", "local_path": "report.pdf",
                "stock_code": "600519", "reporting_date": "2025-12-31",
            }]
            self.assertEqual(main(), 1)
            storage.store_extracted_report.assert_not_called()
            storage.update_report_digestion_stage.assert_called_once_with("registered", "ExtractErr")

    def test_merge_diagnostic_uses_default_foreground_only_in_color_output(self):
        family = "cash_flow_statement"
        statement = Statement("合并现金流量表", rows=[
            ["项目", "本期", "上期"],
            ["存放同业及其他金融机构", "", ""],
            ["收到的税费返还", "100", "90"],
        ])
        row_color = "\033[38;2;153;255;153m"
        plain = _markdown_with_merge_diagnostics(statement, family)
        colored = _markdown_with_merge_diagnostics(statement, family, row_color=row_color)

        self.assertIn("|\033[39m  [merge diagnostic:", colored)
        self.assertIn(f"]{row_color}\n| 收到的税费返还", colored)
        self.assertEqual(colored.replace("\033[39m", "").replace(row_color, ""), plain)
        self.assertNotIn("merge diagnostic", statement.markdown())

    def test_cli_verbose_prints_markdown_for_selected_hash_without_fileok_queue(self):
        with patch("extract.extract_report", return_value=ReportExtraction(
                "report.pdf", pdf_hash="registered", stock_code="600519", reporting_date="2025-12-31",
                balance_sheet=Statement("合并资产负债表", text="Assets"),
                income_statement=Statement("合并利润表", text="Profit"),
                cash_flow_statement=Statement("合并现金流量表", text="Cash"))) as extract, \
                patch("extract.has_exported_markdown", return_value=False), \
                patch("extract.LineItemStorage") as factory, patch("builtins.print") as output, \
                patch("sys.argv", ["extract.py", "--hash", "registered", "-v", "--trace-cell-split"]):
            storage = factory.return_value.__enter__.return_value
            storage.get_report_by_hash.return_value = {
                "pdf_hash": "registered", "local_path": "report.pdf",
                "stock_code": "600519", "reporting_date": "2025-12-31",
            }
            with patch("sys.stdout.isatty", return_value=False):
                self.assertEqual(main(), 0)
            extract.assert_called_once_with(Path("report.pdf").resolve(), verbose=True, trace_cell_split=True)
            storage.get_report_by_hash.assert_called_once_with("registered")
            storage.get_reports_at_FileOK.assert_not_called()
            storage.store_extracted_report.assert_called_once()
            for markdown in storage.store_extracted_report.call_args.args[2:5]:
                output.assert_any_call(markdown, flush=True)
            output.reset_mock()
            with patch("sys.stdout.isatty", return_value=True):
                self.assertEqual(main(), 0)
            colors = ("255;204;153", "255;255;153", "153;255;153")
            for color, markdown in zip(colors, storage.store_extracted_report.call_args.args[2:5]):
                output.assert_any_call(f"\033[38;2;{color}m{markdown}\033[0m", flush=True)

    def test_cli_empty_downloaded_queue_does_not_extract_or_write(self):
        with patch("extract.extract_report") as extract, \
                patch("extract.LineItemStorage") as factory, patch("builtins.print") as output, \
                patch("sys.argv", ["extract.py"]):
            storage = factory.return_value.__enter__.return_value
            storage.get_reports_at_FileOK.return_value = []
            self.assertEqual(main(), 0)
            extract.assert_not_called()
            storage.store_extracted_report.assert_not_called()
            storage.update_report_digestion_stage.assert_not_called()
            output.assert_called_once_with("No reports at FileOK stage.")

    def test_cli_empty_stock_queue_lists_registered_reports_without_extracting(self):
        with patch("extract.extract_report") as extract, \
                patch("extract.LineItemStorage") as factory, patch("builtins.print") as output, \
                patch("sys.argv", ["extract.py", "--stock_code", "601390"]):
            storage = factory.return_value.__enter__.return_value
            storage.get_reports_at_FileOK.return_value = []
            storage.get_report_listing.return_value = [
                {"pdf_hash": "first", "digestion_stage": "ExtractErr",
                 "local_path": "reports/中国中铁年度报告.pdf"},
                {"pdf_hash": "second", "digestion_stage": "Deprecated", "local_path": None},
            ]
            self.assertEqual(main(), 0)
            storage.get_reports_at_FileOK.assert_called_once_with(stock_code="601390")
            storage.get_report_listing.assert_called_once_with("601390")
            self.assertEqual(output.call_args_list, [
                call("No reports at FileOK stage."),
                call("Registered reports for 601390: 2"),
                call("Hash\tStage\tFile path"),
                call(f"first\tExtractErr\t{Path('reports/中国中铁年度报告.pdf').resolve()}"),
                call("second\tDeprecated\t-"),
            ])
            extract.assert_not_called()
            storage.update_report_digestion_stage.assert_not_called()

    def test_cli_requires_database_and_handles_query_failure(self):
        for configured in (False, True):
            with self.subTest(configured=configured), patch("extract.LineItemStorage") as factory, \
                    patch("extract.extract_report") as extract, patch("builtins.print"), \
                    patch("sys.argv", ["extract.py"]):
                storage = factory.return_value.__enter__.return_value
                storage.database_url = "test" if configured else ""
                storage.get_reports_at_FileOK.side_effect = RuntimeError("database unavailable")
                self.assertEqual(main(), 1)
                extract.assert_not_called()
                storage.store_extracted_report.assert_not_called()
                if not configured:
                    storage.get_reports_at_FileOK.assert_not_called()

    def test_cli_missing_path_or_file_marks_registered_hash(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch("extract.LineItemStorage") as factory, patch("builtins.print"), \
                patch("sys.argv", ["extract.py"]):
            storage = factory.return_value.__enter__.return_value
            storage.get_reports_at_FileOK.return_value = [
                {"pdf_hash": "no-path", "local_path": None},
                {"pdf_hash": "missing-file", "local_path": str(Path(directory) / "missing.pdf")}]
            self.assertEqual(main(), 1)
            self.assertEqual(storage.update_report_digestion_stage.call_args_list, [
                call("no-path", "ExtractErr"), call("missing-file", "ExtractErr")])
            storage.store_extracted_report.assert_not_called()

    def test_cli_any_missing_or_blank_markdown_marks_extraction_error(self):
        fields = ("balance_sheet", "income_statement", "cash_flow_statement")
        for field in fields:
            for empty in (None, "", " \n\t"):
                with self.subTest(field=field, empty=empty), \
                        patch("extract.LineItemStorage") as factory, \
                        patch("builtins.print"), patch("sys.argv", ["extract.py"]):
                    result = ReportExtraction("report.pdf", pdf_hash="hash", **{
                        name: Statement(name, text="content") for name in fields})
                    if empty is None:
                        setattr(result, field, None)
                    storage = factory.return_value.__enter__.return_value
                    storage.get_reports_at_FileOK.return_value = [
                        {"pdf_hash": "hash", "local_path": "report.pdf"}]
                    with patch("extract.extract_report", return_value=result), \
                            patch.object(Statement, "markdown", autospec=True,
                                         side_effect=lambda statement: empty if statement.title == field else "content"):
                        self.assertEqual(main(), 1)
                    saved = storage.store_extracted_report.call_args
                    self.assertEqual(saved.args[2 + fields.index(field)], empty)
            storage.update_report_digestion_stage.assert_called_once_with("hash", "ExtractErr")

    def test_cli_rejects_obsolete_path_argument(self):
        with patch("sys.argv", ["extract.py", "report.pdf"]), \
                patch("sys.stderr"), patch("extract.LineItemStorage") as factory:
            with self.assertRaises(SystemExit) as error:
                main()
            self.assertEqual(error.exception.code, 2)
            factory.assert_not_called()

    def test_markdown_does_not_repeat_plain_text_table(self):
        statement = Statement(
            title="合并现金流量表",
            rows=[["项目", "2025年度"], ["销售商品收到的现金", "123.45"]],
            text="编制单位：测试公司 单位：元 项目 2025年度销售商品收到的现金 123.45",
        )
        markdown = statement.markdown()
        self.assertEqual(markdown.count("销售商品收到的现金"), 1)
        self.assertEqual(markdown.count("123.45"), 1)
        self.assertIn("单位：元", markdown)
        self.assertNotIn("编制单位", markdown)

    def test_markdown_removes_pdf_layout_spaces_from_chinese_captions_only(self):
        row = ["收到其他与经营活动有关的 现金", "60 (1)", "4,712,295,194.89", "3,258,097,705.14"]
        statement = Statement("合并现金流量表", rows=[["项目", "附注", "本期", "上期"], row])
        self.assertIn(
            "| 收到其他与经营活动有关的现金 | 60 (1) | 4,712,295,194.89 | 3,258,097,705.14 |",
            statement.markdown(),
        )
        self.assertEqual(row[0], "收到其他与经营活动有关的 现金")

    def test_markdown_preserves_dates_units_and_text_fallback(self):
        statement = Statement("合并资产负债表", rows=[["项目", "金额"]],
                              text="2025年12月31日 单位：千元 项目 金额\n单位：千元")
        original_text = statement.text
        markdown = statement.markdown()
        self.assertEqual(statement.markdown(), markdown)
        self.assertEqual(statement.text, original_text)
        self.assertIn("2025-12-31", markdown)
        self.assertEqual(markdown.count("单位：千元"), 1)
        self.assertIn("原始内容", Statement("合并利润表", text="原始内容").markdown())

    def test_headings(self):
        self.assertEqual(statement_title("1、合并资产负债表（续）", ["单位：元"]), "合并资产负债表")
        self.assertEqual(statement_title("3、 合并利润表", ["单位：元"]), "合并利润表")
        self.assertIsNone(statement_title("参见合并资产负债表相关项目"))
        self.assertIsNone(statement_title("合并利润表........32"))
        for title in ("合并年初到报告期末利润表", "合并年初到报告期末现金流量表"):
            with self.subTest(title=title):
                self.assertEqual(statement_title(f"3、 {title}（续）", ["单位：元"]), title)
                self.assertIsNone(statement_title(f"参见{title}相关项目"))
                self.assertIsNone(statement_title(f"{title}........32"))

    def test_dated_unaudited_combined_company_balance_sheet_heading(self):
        heading = "2026 年 6 月 30 日未经审计合并及公司资产负债表"
        self.assertEqual(statement_title(heading), "合并及公司资产负债表")
        self.assertEqual(statement_title("合并及公司资产负债表", ["单位：元"]), "合并及公司资产负债表")
        self.assertIsNone(statement_title("参见" + heading))
        self.assertIsNone(statement_title(heading + "相关项目"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                page.insert_text((30, '50'), heading, fontname="china-s", fontsize=10)
                page.insert_text((30, 80), "ASSETS")
                doc.save(path)
            result = extract_report(path)
        self.assertIsNotNone(result.balance_sheet)
        self.assertEqual(result.balance_sheet.title, "合并及公司资产负债表")
        self.assertIn("ASSETS", result.balance_sheet.text)
        self.assertEqual(result.balance_sheet_reporting_date, "2026-06-30")
        self.assertEqual(result.reporting_date, "2026-06-30")

    def test_period_ending_unaudited_combined_company_headings(self):
        prefix = "截至 2026 年 6 月 30 日止 6 个月期间未经审计"
        for title in ("合并及公司利润表", "合并及公司现金流量表"):
            with self.subTest(title=title):
                heading = prefix + title
                self.assertEqual(statement_title(heading), title)
                self.assertEqual(statement_title(heading + "（续）"), title)
                self.assertIsNone(statement_title("参见" + heading))
                self.assertIsNone(statement_title(heading + "相关项目"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for y, text in (('50', prefix + "合并及公司利润表"), (80, "PROFIT"),
                                (110, prefix + "合并及公司现金流量表"), (140, "CASH")):
                    page.insert_text((30, y), text, fontname="china-s", fontsize=8)
                doc.save(path)
            result = extract_report(path)
        self.assertIsNotNone(result.income_statement)
        self.assertIsNotNone(result.cash_flow_statement)
        self.assertEqual(result.income_statement.title, "合并及公司利润表")
        self.assertEqual(result.cash_flow_statement.title, "合并及公司现金流量表")
        self.assertIn("PROFIT", result.income_statement.text)
        self.assertNotIn("CASH", result.income_statement.text)
        self.assertIn("CASH", result.cash_flow_statement.text)

    def test_embedded_consolidated_heading_candidates_require_their_own_evidence(self):
        for title in ("利润表", "资产负债表", "现金流量表"):
            with self.subTest(title=title):
                self.assertIsNotNone(_match_statement_heading(
                    f"前文合并境内外业务{title}后文", allow_embedded=True,
                ))

        title = "合并及银行利润表"
        labels = ["利息收入", "利息支出", "利息净收入", "手续费及佣金收入", "手续费及佣金支出"]
        text = [f"参见{title}", f"2020 年6 月30 日止上半年度{title}",
                "金额单位：人民币千元", *(f"{label} 100 90" for label in labels)]
        lines = [((0, index * 20, 100, index * 20 + 10), line) for index, line in enumerate(text)]
        with patch("extract._statement_item_names", return_value=labels):
            headings, winners = _rank_report_headings([lines])

        self.assertIn(0, headings[0])  # Prose is a candidate, not the selected heading.
        self.assertIs(winners["income_statement"], headings[0][1])
        self.assertEqual(winners["income_statement"].title, title)

    def test_dated_headings_with_chinese_month_count(self):
        headings = (
            ("2021年6月30日合并资产负债表", "合并资产负债表", "balance_sheet", "ASSETS"),
            ("截至2021年6月30日止六个月期间合并利润表", "合并利润表", "income_statement", "PROFIT"),
            ("截至2021年6月30日止六个月期间合并现金流量表", "合并现金流量表", "cash_flow_statement", "CASH"),
        )
        for heading, title, _, _ in headings:
            with self.subTest(heading=heading):
                self.assertEqual(statement_title(heading), title)
                self.assertIsNone(statement_title("参见" + heading))
                self.assertIsNone(statement_title(heading + "相关项目"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, (heading, _, _, body) in enumerate(headings):
                    page.insert_text((30, '50' + index * 80), heading, fontname="china-s", fontsize=8)
                    page.insert_text((30, 80 + index * 80), body)
                doc.save(path)
            result = extract_report(path)
        for _, title, field, body in headings:
            with self.subTest(field=field):
                statement = getattr(result, field)
                self.assertIsNotNone(statement)
                self.assertEqual(statement.title, title)
                self.assertIn(body, statement.text)
                for _, _, other_field, other_body in headings:
                    if other_field != field:
                        self.assertNotIn(other_body, statement.text)
        self.assertEqual(result.reporting_date, "2021-06-30")

    def test_spaced_dated_combined_company_headings(self):
        headings = (
            ("2026 年 6 月 30 日合并及公司资产负债表", "balance_sheet", "合并及公司资产负债表", "ASSETS"),
            ("截至 2026 年 6 月 30 日止六个月期间合并及公司利润表", "income_statement", "合并及公司利润表", "PROFIT"),
            ("截至 2026 年 6 月 30 日止六个月期间合并及公司现金流量表", "cash_flow_statement", "合并及公司现金流量表", "CASH"),
        )
        for heading, _, title, _ in headings:
            with self.subTest(heading=heading):
                self.assertEqual(statement_title(heading), title)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, (heading, _, _, body) in enumerate(headings):
                    page.insert_text((30, '50' + index * 80), heading, fontname="china-s", fontsize=8)
                    page.insert_text((30, 80 + index * 80), body)
                doc.save(path)
            result = extract_report(path)
        for _, field, title, body in headings:
            with self.subTest(field=field):
                statement = getattr(result, field)
                self.assertIsNotNone(statement)
                self.assertEqual(statement.title, title)
                self.assertIn(body, statement.text)
                for _, other_field, _, other_body in headings:
                    if other_field != field:
                        self.assertNotIn(other_body, statement.text)
        self.assertEqual(result.reporting_date, "2026-06-30")

    def test_hyphenated_section_numbers_and_unprefixed_income_statement(self):
        for heading, title in (("3-1．合并利润表", "合并利润表"), ("4-1．利润表", "利润表")):
            with self.subTest(heading=heading), tempfile.TemporaryDirectory() as directory:
                self.assertEqual(statement_title(heading, ["单位：元"]), title)
                self.assertEqual(statement_title(heading + "（续）", ["单位：元"]), title)
                self.assertEqual(statement_title(heading), title)
                self.assertIsNone(statement_title("参见" + heading, ["单位：元"]))
                self.assertIsNone(statement_title(heading + "相关项目", ["单位：元"]))
                path = Path(directory) / "report.pdf"
                with pymupdf.open() as doc:
                    page = doc.new_page()
                    for index, text in enumerate((heading, "单位：元", "PROFIT", "母公司资产负债表", "单位：元", "OTHER")):
                        page.insert_text((30, '50' + index * 30), text, fontname="china-s", fontsize=10)
                    doc.save(path)
                result = extract_report(path)
                self.assertIsNotNone(result.income_statement)
                self.assertEqual(result.income_statement.title, title)
                self.assertIn("PROFIT", result.income_statement.text)
                self.assertNotIn("OTHER", result.income_statement.text)

    def test_annual_combined_company_headings_with_hegong_variant(self):
        headings = (
            ("2023年12月31日合并及公司资产负债表", "balance_sheet", "合并及公司资产负债表", "ASSETS"),
            ("2023 年度合共及公司利润表", "income_statement", "合并及公司利润表", "PROFIT"),
            ("2023年度合并及公司现金流量表", "cash_flow_statement", "合并及公司现金流量表", "CASH"),
        )
        for heading, _, title, _ in headings:
            with self.subTest(heading=heading):
                self.assertEqual(statement_title(heading), title)
                self.assertEqual(statement_title(heading + "（续）"), title)
                self.assertIsNone(statement_title("参见" + heading))
                self.assertIsNone(statement_title(heading + "相关项目"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, (heading, _, _, body) in enumerate(headings):
                    page.insert_text((30, '50' + index * 80), heading, fontname="china-s", fontsize=8)
                    page.insert_text((30, 80 + index * 80), body)
                doc.save(path)
            result = extract_report(path)
        for _, field, title, body in headings:
            with self.subTest(field=field):
                statement = getattr(result, field)
                self.assertIsNotNone(statement)
                self.assertEqual(statement.title, title)
                self.assertIn(body, statement.text)
                for _, other_field, _, other_body in headings:
                    if other_field != field:
                        self.assertNotIn(other_body, statement.text)
        self.assertEqual(result.reporting_date, "2023-12-31")

    def test_dated_combined_parent_company_headings(self):
        headings = (
            ("2022 年 12 月 31 日合并及母公司资产负债表", "balance_sheet", "合并及母公司资产负债表", "ASSETS"),
            ("2022 年度合并及母公司利润表", "income_statement", "合并及母公司利润表", "PROFIT"),
            ("2022 年度合并及母公司现金流量表", "cash_flow_statement", "合并及母公司现金流量表", "CASH"),
        )
        for heading, _, title, _ in headings:
            with self.subTest(heading=heading):
                self.assertEqual(statement_title(heading), title)
                self.assertEqual(statement_title(heading + "（续）"), title)
                self.assertIsNone(statement_title("参见" + heading))
                self.assertIsNone(statement_title(heading + "相关项目"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, (heading, _, _, body) in enumerate(headings):
                    page.insert_text((30, '50' + index * 80), heading, fontname="china-s", fontsize=8)
                    page.insert_text((30, 80 + index * 80), body)
                doc.save(path)
            result = extract_report(path)
        for _, field, title, body in headings:
            with self.subTest(field=field):
                statement = getattr(result, field)
                self.assertIsNotNone(statement)
                self.assertEqual(statement.title, title)
                self.assertIn(body, statement.text)
                for _, other_field, _, other_body in headings:
                    if other_field != field:
                        self.assertNotIn(other_body, statement.text)
        self.assertEqual(result.reporting_date, "2022-12-31")

    def test_unaudited_standalone_statements_with_date_and_quarter(self):
        headings = (
            ("2025 年 9 月 30 日资产负债表(未经审计)", "balance_sheet", "资产负债表", "ASSETS"),
            ("2025 年三季度利润表(未经审计)", "income_statement", "利润表", "PROFIT"),
            ("2025 年三季度现金流量表(未经审计)", "cash_flow_statement", "现金流量表", "CASH"),
        )
        for heading, _, title, _ in headings:
            with self.subTest(heading=heading):
                self.assertEqual(statement_title(heading), title)
                self.assertEqual(statement_title(heading.replace("(", "（").replace(")", "）")), title)
                self.assertIsNone(statement_title("参见" + heading))
                self.assertIsNone(statement_title(heading + "相关项目"))
                self.assertEqual(statement_title(title + "(未经审计)"), title)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, (heading, _, _, body) in enumerate(headings):
                    page.insert_text((30, '50' + index * 80), heading, fontname="china-s", fontsize=8)
                    page.insert_text((30, 80 + index * 80), body)
                doc.save(path)
            result = extract_report(path)
        for _, field, title, body in headings:
            with self.subTest(field=field):
                statement = getattr(result, field)
                self.assertIsNotNone(statement)
                self.assertEqual(statement.title, title)
                self.assertIn(body, statement.text)
                for _, other_field, _, other_body in headings:
                    if other_field != field:
                        self.assertNotIn(other_body, statement.text)
        self.assertEqual(result.reporting_date, "2025-09-30")

    def test_heading_accepts_units_in_rmb_millions(self):
        for title in ("合并资产负债表", "合并利润表", "合并现金流量表"):
            for units in ("单位为人民币百万元", "单位 为 人民币 百万元"):
                with self.subTest(title=title, units=units):
                    self.assertEqual(statement_title(title, [units]), title)

    def test_interim_consolidated_statement_headings(self):
        headings = (
            ("中期合并资产负债表", "balance_sheet", "ASSETS"),
            ("中期合并利润表", "income_statement", "PROFIT"),
            ("中期合并现金流量表", "cash_flow_statement", "CASH"),
        )
        for title, _, _ in headings:
            with self.subTest(title=title):
                self.assertEqual(statement_title(title, ["单位：元"]), title)
                self.assertEqual(statement_title(title + "（续）", ["单位：元"]), title)
                self.assertEqual(statement_title(title), title)
                self.assertIsNone(statement_title("参见" + title, ["单位：元"]))
                self.assertIsNone(statement_title(title + "相关项目", ["单位：元"]))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, (title, _, body) in enumerate(headings):
                    for offset, text in ((0, title), (25, "单位：元"), ('50', body)):
                        page.insert_text((30, '50' + index * 100 + offset), text, fontname="china-s", fontsize=10)
                doc.save(path)
            result = extract_report(path)
        for title, field, body in headings:
            with self.subTest(field=field):
                statement = getattr(result, field)
                self.assertIsNotNone(statement)
                self.assertEqual(statement.title, title)
                self.assertIn(body, statement.text)
                for _, other_field, other_body in headings:
                    if other_field != field:
                        self.assertNotIn(other_body, statement.text)

    def test_parenthesized_section_numbers(self):
        headings = (
            ("（一） 合并资产负债表", "balance_sheet", "合并资产负债表", "ASSETS"),
            ("（三） 合并利润表", "income_statement", "合并利润表", "PROFIT"),
            ("（五）合并现金流量表", "cash_flow_statement", "合并现金流量表", "CASH"),
        )
        for heading, _, title, _ in headings:
            with self.subTest(heading=heading):
                self.assertEqual(statement_title(heading, ["单位：元"]), title)
                self.assertEqual(statement_title(heading.replace("（", "(").replace("）", ")"), ["单位：元"]), title)
                self.assertEqual(statement_title(heading), title)
                self.assertIsNone(statement_title("参见" + heading, ["单位：元"]))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, (heading, _, _, body) in enumerate(headings):
                    for offset, text in ((0, heading), (25, "单位：元"), ('50', body)):
                        page.insert_text((30, '50' + index * 100 + offset), text, fontname="china-s", fontsize=10)
                doc.save(path)
            result = extract_report(path)
        for _, field, title, body in headings:
            with self.subTest(field=field):
                statement = getattr(result, field)
                self.assertIsNotNone(statement)
                self.assertEqual(statement.title, title)
                self.assertIn(body, statement.text)
                for _, other_field, _, other_body in headings:
                    if other_field != field:
                        self.assertNotIn(other_body, statement.text)

    def test_comparative_period_statement_headings(self):
        headings = (
            ("（一）截至 2024 年 9 月 30 日和 2023 年 12 月 31 日的合并资产负债表", "balance_sheet", "合并资产负债表", "ASSETS"),
            ("（二）2024 年 1-9 月和 2023 年 1-9 月的合并利润表 ", "income_statement", "合并利润表", "PROFIT"),
            ("（三）2024 年 1-9 月和 2023 年 1-9 月的合并现金流量表", "cash_flow_statement", "合并现金流量表", "CASH"),
        )
        for heading, _, title, _ in headings:
            with self.subTest(heading=heading):
                self.assertEqual(statement_title(heading), title)
                self.assertEqual(statement_title(heading.strip() + "（续）"), title)
                self.assertIsNone(statement_title("参见" + heading))
                self.assertIsNone(statement_title(heading + "相关项目"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, (heading, _, _, body) in enumerate(headings):
                    page.insert_text((30, '50' + index * 80), heading, fontname="china-s", fontsize=8)
                    page.insert_text((30, 80 + index * 80), body)
                doc.save(path)
            result = extract_report(path)
        for _, field, title, body in headings:
            with self.subTest(field=field):
                statement = getattr(result, field)
                self.assertIsNotNone(statement)
                self.assertEqual(statement.title, title)
                self.assertIn(body, statement.text)
                for _, other_field, _, other_body in headings:
                    if other_field != field:
                        self.assertNotIn(other_body, statement.text)
        self.assertEqual(result.reporting_date, "2024-09-30")

    def test_date_range_period_combined_parent_company_headings(self):
        prefix = "2024 年 1 月 1 日至 6 月 30 日止期间"
        headings = (
            ("合并及母公司利润表", "income_statement", "PROFIT"),
            ("合并及母公司现金流量表", "cash_flow_statement", "CASH"),
        )
        for title, _, _ in headings:
            with self.subTest(title=title):
                self.assertEqual(statement_title(prefix + title), title)
                self.assertEqual(statement_title(prefix + title + "（续）"), title)
                self.assertIsNone(statement_title("参见" + prefix + title))
                self.assertIsNone(statement_title(prefix + title + "相关项目"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, (title, _, body) in enumerate(headings):
                    page.insert_text((30, '50' + index * 80), prefix + title, fontname="china-s", fontsize=8)
                    page.insert_text((30, 80 + index * 80), body)
                doc.save(path)
            result = extract_report(path)
        for title, field, body in headings:
            with self.subTest(field=field):
                statement = getattr(result, field)
                self.assertIsNotNone(statement)
                self.assertEqual(statement.title, title)
                self.assertIn(body, statement.text)
                for _, other_field, other_body in headings:
                    if other_field != field:
                        self.assertNotIn(other_body, statement.text)

    def test_metadata_lookahead_excludes_blank_and_short_unicode_lines(self):
        ignored = ["", "   ", "注", "123", "中文短", " a ", "................................", "  ....  "]
        title = "合并资产负债表"
        self.assertTrue(heading_evidence(title, ignored * 2 + ["单位：元"]).metadata)
        self.assertTrue(heading_evidence(title, ignored + ["其他文字"] * 4 + ["单位：元"]).metadata)
        self.assertFalse(heading_evidence(title, ignored + ["其他文字"] * 5 + ["单位：元"]).metadata)
        self.assertFalse(heading_evidence(title, ignored).metadata)
        self.assertFalse(heading_evidence(title, ["....文字"] * 5 + ["单位：元"]).metadata)

    def test_extraction_skips_short_lines_in_metadata_lookahead_across_pages(self):
        for cross_page in (False, True):
            with self.subTest(cross_page=cross_page), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.pdf"
                with pymupdf.open() as doc:
                    page = doc.new_page()
                    page.insert_text((30, '50'), "合并资产负债表", fontname="china-s")
                    if cross_page:
                        page.insert_text((30, 80), "注", fontname="china-s")
                        page = doc.new_page()
                    for index, text in enumerate(("注", "12", "abc", "中文短", "1", "二", "................................", "....", "单位：元", "ASSETS")):
                        page.insert_text((30, 100 + index * 25), text, fontname="china-s")
                    doc.save(path)
                result = extract_report(path)
                self.assertIsNotNone(result.balance_sheet)
                self.assertIn("ASSETS", result.balance_sheet.text)
                self.assertIn(2 if cross_page else 1, result.balance_sheet.pages)

    def test_headings_require_metadata_within_five_following_lines(self):
        for title, metadata in (
            ("合并利润表", "2026 年 1—6 月"),
            ("合并现金流量表", "2026年1-6月"),
            ("合并年初到报告期末利润表", "2026年1月至6月"),
            ("合并年初到报告期末现金流量表", "2026年1月至6月"),
            ("合并年初至报告期末利润表", "2026年1月至6月"),
            ("合并年初至报告期末现金流量表", "2026年1月至6月"),
            ("合并及公司资产负债表", "2018年12月31日"),
            ("合并及公司利润表", "2026年1月至6月"),
            ("合并及公司现金流量表", "2026年1月至6月"),
            ("合并及母公司资产负债表", "2018年12月31日"),
            ("合并及母公司利润表", "2026年1月至6月"),
            ("合并及母公司现金流量表", "2026年1月至6月"),
            ("合并利润表", "2026年1月至6月"),
            ("合并资产负债表", "2018年12月31日"),
            ("合并资产负债表", "2018-12-31"),
            ("中期合并资产负债表", "2018年12月31日"),
            ("中期合并利润表", "2026年1月至6月"),
            ("中期合并现金流量表", "2026年1月至6月"),
            ("资产负债表", "2018年12月31日"),
            ("利润表", "2026年1月至6月"),
            ("现金流量表", "2026年1月至6月"),
            ("合并资产负债表", "单位（千元）"),
            ("合并利润表", "单位：万元"),
            ("合并现金流量表", "单位：人民币元"),
            ("合并利润表", "币种：人民币"),
            ("合并资产负债表", "编制单位：测试股份有限公司"),
        ):
            with self.subTest(title=title, metadata=metadata):
                for offset in range(5):
                    self.assertTrue(heading_evidence(title, ["其他文字"] * offset + [metadata]).metadata)
                self.assertFalse(heading_evidence(title, ["其他文字"] * 5 + [metadata]).metadata)
                self.assertFalse(heading_evidence(title, ["其他文字"] * 5).metadata)
                self.assertFalse(heading_evidence(title).metadata)
        self.assertFalse(heading_evidence("合并资产负债表", ["2026年1—6月"]).metadata)
        self.assertFalse(heading_evidence("合并利润表", ["2018-12-31"]).metadata)

    def test_heading_metadata_can_continue_on_next_page_within_five_lines(self):
        for title, field in (("合并资产负债表", "balance_sheet"),
                             ("合并利润表", "income_statement"),
                             ("合并现金流量表", "cash_flow_statement")):
            for offset in range(6):
                with self.subTest(title=title, offset=offset), tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "report.pdf"
                    with pymupdf.open() as doc:
                        page = doc.new_page()
                        page.insert_text((50, 780), title, fontname="china-s")
                        page = doc.new_page()
                        for index, text in enumerate(["OTHER"] * offset + ["单位：元", "STATEMENT_BODY"]):
                            page.insert_text((50, 50 + index * 30), text, fontname="china-s")
                        doc.save(path)
                    statement = getattr(extract_report(path), field)
                    self.assertIsNotNone(statement)
                    self.assertIn("STATEMENT_BODY", statement.text)
                    self.assertIn(2, statement.pages)

    def test_heading_does_not_borrow_metadata_from_next_statement(self):
        self.assertFalse(heading_evidence("合并资产负债表", ["合并利润表", "单位：元"]).metadata)

    def test_heading_ranking_keeps_best_candidate_even_without_strict_evidence(self):
        cases = (
            ((["合并资产负债表", "ONLY"],), 1, "ONLY"),
            ((["合并资产负债表", "FIRST"], ["合并资产负债表", "SECOND"]), 1, "FIRST"),
            ((["合并资产负债表", "FIRST"], ["合并资产负债表", "单位：元", "SECOND"]), 2, "SECOND"),
            ((["合并资产负债表", "FIRST"], ["合并资产负债表", "货币资金 100 90", "应收票据 20 20"]), 2, "应收票据"),
            ((["合并资产负债表", "FIRST"], ["合并资产负债表", "单位：元",
               "项目 2020年12月31日 2021年1月1日 调整数", "ADJUSTMENT"]), 1, "FIRST"),
            ((["合并资产负债表", "单位：元", "项目 2020年12月31日 2021年1月1日 调整数", "ONLY"],), 1, "ONLY"),
        )
        for pages, winner_page, body in cases:
            with self.subTest(pages=pages), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.pdf"
                with pymupdf.open() as doc:
                    for lines in pages:
                        page = doc.new_page()
                        for index, line in enumerate(lines):
                            page.insert_text((50, 50 + index * 25), line, fontname="china-s")
                    doc.save(path)
                statement = extract_report(path).balance_sheet
                self.assertEqual(statement.pages, [winner_page])
                self.assertIn(body, statement.text)
                for other_page, lines in enumerate(pages, 1):
                    if other_page != winner_page:
                        self.assertNotIn(lines[-1], statement.text)

    def test_heading_ranking_verbose_explains_source_lines_and_winner(self):
        title = "合并资产负债表"
        adjustment = "项目 2020年12月31日 2021年1月1日 调整数"
        columns = "项目 附注 期末余额 期初余额"
        regular = [title, "单位：元", columns, "货币资金 100 90", "应收票据 20 10"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                for lines in ([title, adjustment], regular, regular):
                    page = doc.new_page()
                    for index, line in enumerate(lines):
                        page.insert_text((50, 50 + index * 25), line, fontname="china-s")
                doc.save(path)
            with redirect_stdout(StringIO()) as quiet:
                normal = extract_report(path)
            with redirect_stdout(StringIO()) as output:
                verbose = extract_report(path, verbose=True)

        self.assertEqual(verbose, normal)
        self.assertNotIn("Statement heading ranking", quiet.getvalue())
        trace = output.getvalue()
        self.assertIn(f"first-adoption adjustment caption lowers rank: {adjustment!r}", trace)
        self.assertIn(f"comparative columns raise rank: {columns!r}", trace)
        self.assertIn("matched row 1; anchor '货币资金' (1 distinct): '货币资金 100 90'", trace)
        self.assertIn("metadata raises rank (issuer, currency or unit): '单位：元'", trace)
        self.assertIn("takes the lead: not a note table=1 vs 0", trace)
        self.assertIn("equal score; earlier candidate stays ahead", trace)
        self.assertIn(f"Statement heading winners:\n  balance_sheet: page 2, text line 1: {title!r}", trace)

    def test_heading_ranking_keeps_continuation_but_stops_at_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                for lines in (
                    ["合并资产负债表", "ASSETS"],
                    ["合并资产负债表（续）", "LIABILITIES", "母公司资产负债表", "PARENT"],
                ):
                    page = doc.new_page()
                    for index, line in enumerate(lines):
                        page.insert_text((50, 50 + index * 25), line, fontname="china-s")
                doc.save(path)
            statement = extract_report(path).balance_sheet
        self.assertEqual(statement.pages, [1, 2])
        self.assertIn("ASSETS", statement.text)
        self.assertIn("LIABILITIES", statement.text)
        self.assertNotIn("PARENT", statement.text)

    def test_extraction_prefers_heading_with_nearby_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, text in enumerate(("合并利润表", "FALSE_POSITIVE", "NOT_METADATA", "MORE_TEXT")):
                    page.insert_text((50, 50 + index * 30), text, fontname="china-s")
                page = doc.new_page()
                for index, text in enumerate(("合并利润表", "2026年1-6月", "ACTUAL_PROFIT")):
                    page.insert_text((50, 50 + index * 30), text, fontname="china-s")
                doc.save(path)
            result = extract_report(path)
            self.assertEqual(result.income_statement.pages, [2])
            self.assertIn("ACTUAL_PROFIT", result.income_statement.text)
            self.assertNotIn("FALSE_POSITIVE", result.income_statement.text)

        for metadata in ("2026 年 1 - 6 月", "2026年1月至6月"):
            self.assertEqual(statement_title("合并利润表", [metadata]), "合并利润表")

    def test_alternative_statement_titles(self):
        for income_title in ("合并年初到报告期末利润表",):
            with self.subTest(income_title=income_title), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.pdf"
                with pymupdf.open() as document:
                    for heading, body in ((income_title, "PROFIT"),
                                          (income_title + "（续）", "CONTINUED"),
                                          ("合并年初到报告期末现金流量表", "CASH")):
                        page = document.new_page()
                        page.insert_text(('50', '50'), heading, fontname="china-s")
                        page.insert_text(('50', 70), "单位：元", fontname="china-s")
                        page.insert_text(('50', 90), body)
                    document.save(path)
                result = extract_report(path)
                self.assertEqual(result.income_statement.title, income_title)
                self.assertIn("CONTINUED", result.income_statement.text)
                self.assertNotIn("CASH", result.income_statement.text)
                self.assertIn("CASH", result.cash_flow_statement.text)

    def test_different_profit_periods_are_not_combined(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as document:
                page = document.new_page()
                for index, text in enumerate(("合并利润表", "单位：元", "CURRENT", "合并年初到报告期末利润表", "单位：元", "YEAR_TO_DATE")):
                    page.insert_text(('50', '50' + index * 30), text, fontname="china-s")
                document.save(path)
            result = extract_report(path)
            self.assertIn("CURRENT", result.income_statement.text)
            self.assertNotIn("YEAR_TO_DATE", result.income_statement.text)

    def test_empty_columns_keep_missing_amounts(self):
        self.assertEqual(clean_rows([["", "项目", "", "金额"],
                                     [None, "现金", None, None]]),
                         [["项目", "金额"], ["现金", ""]])
        self.assertEqual(clean_rows([["项目", "", "本期", "上期"],
                                     ["现金", "", "1", "2"]],
                                    table_width=4),
                         [["项目", "", "本期", "上期"], ["现金", "", "1", "2"]])
        self.assertEqual(clean_rows([]), [])

    def test_continuation_rows_merge_before_digestion(self):
        cases = (
            ("balance_sheet", "负债和所有者权益（或股东权", "益）总计", ["1", "2"]),
            ("income_statement", "手续费及佣", "金收入", ["1", "2", "3", "4"]),
            ("cash_flow_statement", "销售商品、提供劳", "务收到的现金", ["1", "2"]),
        )
        for statement, first, second, amounts in cases:
            with self.subTest(statement=statement):
                rows = clean_rows([[first, *amounts], [second, *([""] * len(amounts))]],
                                  statement=statement)
                self.assertEqual(rows, [[first + second, *amounts]])

    def test_accounting_signoffs_end_statement_before_parent_content(self):
        for signoff in ("主管会计工作负责人：张三", " 会计机构负责人：李四"):
            with self.subTest(signoff=signoff), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.pdf"
                with pymupdf.open() as doc:
                    pages = [
                        ["合并利润表", "单位：元", "CONSOLIDATED", signoff,
                         "6 、母公司年初至报告期末利润表", "单位：元", "PARENT"],
                        ["PARENT_CONTINUED"],
                        ["合并现金流量表", "单位：元", "CASH"],
                    ]
                    for lines in pages:
                        page = doc.new_page()
                        for index, text in enumerate(lines):
                            page.insert_text(('50', '50' + index * 30), text, fontname="china-s")
                    doc.save(path)
                result = extract_report(path)
                self.assertIn("CONSOLIDATED", result.income_statement.text)
                self.assertNotIn("PARENT", result.income_statement.text)
                self.assertNotIn("负责人", result.income_statement.text)
                self.assertNotIn("母公司", result.income_statement.text)
                self.assertEqual(result.income_statement.pages, [1])
                self.assertIn("CASH", result.cash_flow_statement.text)

    def test_parent_year_to_date_heading_is_a_boundary_without_signoff(self):
        self.assertEqual(statement_title("6 、母公司年初至报告期末利润表", ["单位：元"]),
                         "母公司年初至报告期末利润表")

    def test_income_ending_requires_both_markers_in_either_order(self):
        first_box, second_box = (0, 10, 100, 20), (0, 30, 100, 40)
        for first, second in (("稀释每股收益", "综合收益总额"), ("综合收益总额", "稀释每股（亏损）/收益")):
            with self.subTest(first=first):
                active = Statement("合并利润表")
                self.assertIsNone(_income_statement_ending(active, [(first_box, first)], 0, 100, []))
                self.assertEqual(_income_statement_ending(
                    active, [(first_box, first), (second_box, second)], 0, 100, [],
                ), 40)
                active.text = first + "\n"
                self.assertEqual(_income_statement_ending(active, [(second_box, second)], 0, 100, []), 40)

    def test_income_collection_closes_after_row_121_without_end_markers(self):
        active = Statement("合并利润表", rows=[["项目", "本期", "上期"]])
        report = ReportExtraction("report.pdf", income_statement=active)
        with pymupdf.open() as document:
            page = document.new_page()
            for first, stop in ((1, 120), (120, 123)):
                rows = [[f"自定义项目{index}", "100", "90"] for index in range(first, stop)]
                boxes = [SimpleNamespace(bbox=(20, y, 500, y + 3)) for y in range(10, 10 + 5 * len(rows), 5)]
                table = SimpleNamespace(bbox=(20, 10, 500, 700), rows=boxes)
                with patch("extract._find_statement_tables", return_value=[(table, rows)]), \
                        patch.object(page, "get_text", return_value="statement text"):
                    remaining = _collect_statement_region(page, 1 if first == 1 else 2, [], active, report, 0, 700)
                if stop == 120:
                    self.assertIs(remaining, active)
                    self.assertEqual(len(active.rows), 120)
                else:
                    self.assertIsNone(remaining)
                    self.assertEqual(len(active.rows), 121)
                    self.assertEqual(active.rows[-1][0], "自定义项目120")
                    self.assertEqual(active.source_rows[-1]["cells"], active.rows[-1])

    def test_income_collection_stops_at_second_marker_without_minority_total(self):
        total = ["本期综合收益总额", "100", "90"]
        diluted = ["稀释每股收益", "1.23", "1.12"]
        following = ["本期发生同一控制下企业合并的，被合并方在合并前实现的净利润为：元。", "", ""]
        for previous, final in ((total, diluted), (diluted, total)):
            with self.subTest(final=final[0]), pymupdf.open() as document:
                active = Statement("合并利润表", rows=[["项目", "本期", "上期"], previous])
                report = ReportExtraction("report.pdf", income_statement=active)
                page = document.new_page()
                boxes = [(10, 10, 220, 20), (10, 30, 220, 40)]
                lines = [(bbox, " ".join(cells)) for bbox, cells in zip(boxes, [final, following])]
                table = SimpleNamespace(bbox=(10, 10, 220, 40), rows=[SimpleNamespace(bbox=box) for box in boxes])
                with patch("extract._find_statement_tables", return_value=[(table, [final, following])]), \
                        patch.object(page, "get_text", return_value=lines[0][1]) as get_text:
                    self.assertIsNone(_collect_statement_region(page, 2, lines, active, report, 0, 100))
                self.assertEqual(get_text.call_args.kwargs["clip"].y1, 20)
                self.assertEqual(active.rows[-1], final)
                self.assertEqual(active.source_rows[-1]["cells"], final)
                self.assertNotIn(following[0], active.markdown())

    def test_statement_endings_keep_final_table_row_and_exclude_following_content(self):
        for heading, field, ending_label in (
            ("合并现金流量表", "cash_flow_statement", "六、期末现金及现金等价物余额"),
            ("合并资产负债表", "balance_sheet", "负债和所有者权益总计"),
            ("合并资产负债表", "balance_sheet", "负债和股东权益总计"),
            ("合并资产负债表", "balance_sheet", "负债及所有者权益总计"),
            ("合并资产负债表", "balance_sheet", "负债及股东权益总计"),
            ("合并资产负债表", "balance_sheet", "负债和所有者权益（或股东权益）总计"),
            ("合并资产负债表", "balance_sheet", "负债及所有者权益（或股东权益）总计"),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.pdf"
                with pymupdf.open() as doc:
                    page = doc.new_page()
                    page.insert_text(('50', '50'), heading, fontname="china-s")
                    page.insert_text(('50', 70), "单位：元", fontname="china-s", fontsize=10)
                    for x in ('50', 340, 430, 520):
                        page.draw_line((x, 80), (x, 200))
                    for y in (80, 120, 160, 200):
                        page.draw_line(('50', y), (520, y))
                    for y, cells in (
                        (105, ("项目", "本期", "上期")),
                        (145, (ending_label, "123.45", "678.90")),
                        (185, ("UNRELATED", "999.00", "888.00")),
                    ):
                        for x, text in zip(('55', 345, 435), cells):
                            page.insert_text((x, y), text, fontname="china-s", fontsize=10)
                    page = doc.new_page()
                    page.insert_text(('50', '50'), "FOLLOWING_PAGE")
                    doc.save(path)
                result = extract_report(path)
                statement = getattr(result, field)
                self.assertIn(ending_label, statement.text)
                self.assertIn("123.45", statement.text)
                self.assertIn("678.90", statement.text)
                self.assertNotIn("UNRELATED", statement.text)
                self.assertNotIn("FOLLOWING_PAGE", statement.text)
                self.assertEqual(statement.pages, [1])
                self.assertEqual(statement.rows[-1], [ending_label, "123.45", "678.90"])
                self.assertEqual(len(statement.rows), 2)

    def test_income_text_ending_keeps_values_and_allows_next_statement(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, text in enumerate((
                    "合并利润表", "单位：元", "营业收入 100 90", "净利润 40 30",
                    "综合收益总额 50 45", "归属于少数股东的综合收益总额 5 4",
                    "（二）稀释每股收益 0.0123 0.1847", "UNRELATED",
                    "合并现金流量表", "单位：元", "经营活动产生的现金流量净额 100 90",
                    "投资活动产生的现金流量净额 50 40", "筹资活动产生的现金流量净额 30 20",
                    "CASH_CONTINUED",
                )):
                    page.insert_text((50, 50 + index * 30), text, fontname="china-s")
                doc.save(path)
            result = extract_report(path)
            self.assertIn("稀释每股收益", result.income_statement.text)
            self.assertIn("0.0123", result.income_statement.text)
            self.assertIn("0.1847", result.income_statement.text)
            self.assertNotIn("UNRELATED", result.income_statement.text)
            self.assertIn("CASH_CONTINUED", result.cash_flow_statement.text)

    def test_balance_sheet_ending_accepts_he_and_ji(self):
        for conjunction in ("和", "及"):
            with self.subTest(conjunction=conjunction), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.pdf"
                ending = f"负债{conjunction}所有者权益总计"
                with pymupdf.open() as doc:
                    page = doc.new_page()
                    for index, text in enumerate(("合并资产负债表", "单位：元", ending, "UNRELATED")):
                        page.insert_text(('50', '50' + index * 30), text, fontname="china-s")
                    doc.save(path)
                statement = extract_report(path).balance_sheet
                self.assertIsNotNone(statement)
                self.assertIn(ending, statement.text)
                self.assertNotIn("UNRELATED", statement.text)

    def test_balance_sheet_text_ending_skips_subtotals_and_allows_next_statement(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, text in enumerate((
                    "合并资产负债表", "单位：元", "负债合计 111.00", "所有者权益合计 222.00",
                    "负债和所有者权益总计 333.00 444.00", "UNRELATED",
                    "合并利润表", "单位：元", "PROFIT",
                )):
                    page.insert_text(('50', '50' + index * 30), text, fontname="china-s")
                doc.save(path)
            result = extract_report(path)
            self.assertIn("负债合计", result.balance_sheet.text)
            self.assertIn("所有者权益合计", result.balance_sheet.text)
            self.assertIn("333.00", result.balance_sheet.text)
            self.assertIn("444.00", result.balance_sheet.text)
            self.assertNotIn("UNRELATED", result.balance_sheet.text)
            self.assertIn("PROFIT", result.income_statement.text)

    def test_cash_flow_text_ending_only_stops_cash_flow(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                for index, text in enumerate((
                    "合并利润表", "单位：元", "期末现金及现金等价物余额", "PROFIT_CONTINUED",
                    "合并现金流量表", "单位：元", "期末现金及现金等价物余额 123.45 678.90", "UNRELATED",
                )):
                    page.insert_text(('50', '50' + index * 30), text, fontname="china-s")
                doc.save(path)
            result = extract_report(path)
            self.assertIn("PROFIT_CONTINUED", result.income_statement.text)
            self.assertIn("123.45", result.cash_flow_statement.text)
            self.assertNotIn("UNRELATED", result.cash_flow_statement.text)

    def test_continuations_and_same_page_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                doc.set_metadata({"creationDate": "D:20260313165727+08'00'"})
                pages = [
                    ["股票代码：000408", "1、合并资产负债表", "2025年12月31日", "ASSET"],
                    ["1、合并资产负债表（续）", "单位：元", "LIABILITY", "2、母公司资产负债表", "单位：元", "PARENT"],
                    ["PARENT_CONTINUED", "3、合并利润表", "单位：元", "PROFIT", "4、母公司利润表", "单位：元", "PARENT_PROFIT"],
                    ["5、合并现金流量表", "单位：元", "CASH", "6、母公司现金流量表", "单位：元", "PARENT_CASH"],
                ]
                for lines in pages:
                    page = doc.new_page()
                    for index, text in enumerate(lines):
                        page.insert_text(('50', '50' + index * 30), text, fontname="china-s")
                doc.save(path)
            result = extract_report(path)
        self.assertEqual(result.stock_code, "000408")
        self.assertEqual(result.reporting_date, "2025-12-31")
        self.assertEqual(result.balance_sheet.pages, [1, 2])
        self.assertIn("LIABILITY", result.balance_sheet.text)
        self.assertNotIn("PARENT", result.balance_sheet.text)
        self.assertIn("PROFIT", result.income_statement.text)
        self.assertNotIn("PARENT", result.income_statement.text)
        self.assertNotIn("PARENT", result.cash_flow_statement.text)

    def test_missing_statements(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.pdf"
            with pymupdf.open() as doc:
                doc.new_page()
                doc.save(path)
            result = extract_report(path)
            expected_hash = hashlib.md5(path.read_bytes()).hexdigest()
        self.assertIsNone(result.balance_sheet)
        self.assertEqual(result.reporting_date, "")
        self.assertEqual(result.pdf_hash, expected_hash)
        self.assertEqual(asdict(result)["pdf_hash"], expected_hash)

    def test_reporting_date_title_patterns_provide_fallback(self):
        for title, expected in (
            ("**2023 **年半年度报告", "2023-06-30"),
            ("2024 年第一季度报告", "2024-03-31"),
            ("2024年一季度报告.pdf", "2024-03-31"),
            ("2024年一季报.pdf", "2024-03-31"),
            ("2017 年年度报告", "2017-12-31"),
            ("2019 年第三季度报告", "2019-09-30"),
            ("2024三季报.pdf", "2024-09-30"),
            ("2024年报.pdf", "2024-12-31"),
        ):
            with self.subTest(title=title), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.pdf"
                with pymupdf.open() as doc:
                    page = doc.new_page()
                    page.insert_text(('50', '50'), title, fontname="china-s")
                    page = doc.new_page()
                    page.insert_text(('50', '50'), "合并资产负债表", fontname="china-s")
                    page.insert_text(('50', 70), "单位：元", fontname="china-s")
                    page.insert_text(('50', 90), "ASSETS")
                    doc.save(path)
                result = extract_report(path)
                self.assertEqual(result.reporting_date, expected)
                self.assertEqual(result.title_reporting_date, expected)
                self.assertEqual(result.balance_sheet_reporting_date, "")
                self.assertIsNone(result.reporting_dates_match)

    def test_reporting_date_sources_compare_and_balance_sheet_takes_priority(self):
        for year, matches in ((2024, True), (2023, False)):
            with self.subTest(year=year), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.pdf"
                with pymupdf.open() as doc:
                    doc.new_page()
                    doc.new_page()
                    page = doc.new_page()
                    page.insert_text(('50', '50'), "2024 年年度报告", fontname="china-s")
                    page = doc.new_page()
                    page.insert_text(('50', '50'), "合并资产负债表", fontname="china-s")
                    page.insert_text(('50', 90), f"{year}年12月31日", fontname="china-s")
                    doc.save(path)
                result = extract_report(path)
                self.assertEqual(result.reporting_date, f"{year}-12-31")
                self.assertEqual(result.balance_sheet_reporting_date, f"{year}-12-31")
                self.assertEqual(result.title_reporting_date, "2024-12-31")
                self.assertIs(result.reporting_dates_match, matches)

    def test_reporting_date_title_scan_stops_after_three_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                for _ in range(3):
                    doc.new_page()
                page = doc.new_page()
                page.insert_text(('50', '50'), "2024 年年度报告", fontname="china-s")
                doc.save(path)
            result = extract_report(path)
            self.assertEqual(result.reporting_date, "")
            self.assertEqual(result.title_reporting_date, "")
            self.assertIsNone(result.reporting_dates_match)

    def test_stock_code_path_fallback_preserves_pdf_priority(self):
        for relative_path, pdf_code, expected in (
            ("000702/report.pdf", "", "000702"),
            ("000702/600519_2025年年度报告.pdf", "", "600519"),
            ("300750/report.pdf", "", "300750"),
            ("688001/report.pdf", "", "688001"),
            ("000702/report_123456.pdf", "", "000702"),
            ("123456/report_202501.pdf", "", ""),
            ("000702/report.pdf", "000408", "000408"),
            ("000702/report.pdf", "600519", "600519"),
            ("20250101/report_1234567.pdf", "", ""),
        ):
            with self.subTest(path=relative_path, pdf_code=pdf_code), \
                    tempfile.TemporaryDirectory(prefix="stock-code-test-") as directory:
                path = Path(directory) / relative_path
                path.parent.mkdir(parents=True)
                with pymupdf.open() as doc:
                    doc.new_page()
                    # A code on a later page must still take priority over the path.
                    page = doc.new_page()
                    if pdf_code:
                        page.insert_text(('50', '50'), f"股票代码：{pdf_code}", fontname="china-s")
                    doc.save(path)
                self.assertEqual(extract_report(path).stock_code, expected)

    def test_stock_code_joins_issuer_metadata_cells_after_foreign_ticker(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                page.insert_text((50, 50), "股票代码005930.KS", fontname="china-s")
                page = doc.new_page()
                page.insert_text((50, 50), "股票代码", fontname="china-s")
                page.insert_text((160, 50), "301308", fontname="china-s")
                doc.save(path)
            self.assertEqual(extract_report(path).stock_code, "301308")

    def test_sample_reports_when_available(self):
        reports = Path(__file__).resolve().parents[1] / "reports"
        samples = [
            ("藏格矿业2025", "000408", "2025-12-31"),
            ("宁德时代2025", "300750", "2025-12-31"),
            ("泸州老窖2026q2", "000568", "2026-06-30"),
        ]
        if not all((reports / f"{name}.pdf").exists() for name, *_ in samples):
            self.skipTest("Local sample PDFs are not available")
        for name, code, date in samples:
            with self.subTest(report=name):
                result = extract_report(reports / f"{name}.pdf")
                self.assertEqual(result.stock_code, code)
                self.assertEqual(result.reporting_date, date)
                for field in STATEMENTS.values():
                    statement = getattr(result, field)
                    self.assertIsNotNone(statement)
                    self.assertGreater(len(statement.rows), 30)
                    self.assertTrue(all(len(row) == 3 for row in statement.rows))


if __name__ == "__main__":
    unittest.main()
