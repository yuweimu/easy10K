import unittest

from statement_parsing import normalize_statement_label


class NormalizeStatementLabelTests(unittest.TestCase):
    def test_basic(self):
        cases = (
            ("筹资活动产生的现金流量净额", "筹资活动产生的现金流量"),
            ("发放贷款及垫款(一年内)", "发放贷款和垫款(一年内)"),
            ("发放垫款和垫款(一年内)", "发放贷款和垫款(一年内)"),
            ("发放贷款及垫款(1年内)", "发放贷款和垫款(一年内)"),
            ("发放贷款和垫款(1年内)", "发放贷款和垫款(一年内)"),
            ("发放垫款和贷款(1年内)", "发放贷款和垫款(一年内)"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source), expected)


    def test_common_statement_labels(self):
        cases = (
            ("", ""),
            (" ☆（一）1. 其中：营业收入【附注六】 ", "营业收入"),
            ("投资收益（损失以“-”号填列）", "投资收益"),
            ("基本每股收益（人民币元／股）", "基本每股收益"),
            ("处臵国定资产所收到的现金净额", "处置固定资产收到的现金"),
            ("取得子公司及其他营业单位所支付的现金净额", "购买子公司支付的现金"),
            ("经营活动现金流入小计：", "经营活动现金流入小计"),
            ("投资收益／损失╱转回", "投资收益/损失/转回"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source), expected)

    def test_balance_sheet_preserves_disclosure_and_section_markers(self):
        cases = (
            ("☆（一）1. 其中：应收票据【附注】", "其中:应收票据"),
            (" 流动资产： ", "流动资产:"),
            ("负债及所有者权益（或股东权益）总计", "负债及所有者权益(或股东权益)总计"),
            ("元／股╱份", "元/股/份"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source, balance_sheet=True), expected)


    def test_synonum(self):
        cases = (
            ("处置子公司及其他经营单位减少的现金净额", "处置子公司减少的现金"),
            ("处置子公司所支付的现金", "处置子公司支付的现金"),
            ("筹资活动(所用)/产生的现金流量净额", "筹资活动产生的现金流量"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source), expected)

if __name__ == "__main__":
    unittest.main()
