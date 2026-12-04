"""Extract identifiers and consolidated financial statements from text PDFs.

Usage: python extract.py --output-dir extracted/pdf
Processes registered reports at the FileOK stage using their local_path.
Without --output-dir, prints extraction progress and a statement summary per PDF.
Amounts remain strings so their original precision and units are preserved.
"""

import argparse
from contextlib import redirect_stdout
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace

import pymupdf

from report_metadata import (
    match_dates, match_reporting_dates, match_stock_code, match_title_reporting_date,
)
from line_item_chart import LineItemChart
from line_item_storage import LineItemStorage
from exported_markdown import has_exported_markdown, markdown_source
from report_sources import normalized_bbox, warm_statement_previews
from statement_digestion import normalize_label
from statement_parsing import AMOUNT_UNIT_PATTERN


STATEMENTS = {
    "合并资产负债表": "balance_sheet",
    "合并利润表": "income_statement",
    "利润表": "income_statement",
    "合并现金流量表": "cash_flow_statement",
    "合并年初到报告期末利润表": "income_statement",
    "合并年初到报告期末现金流量表": "cash_flow_statement",
    "合并年初至报告期末利润表": "income_statement",
    "合并年初至报告期末现金流量表": "cash_flow_statement",
    "合并及公司资产负债表": "balance_sheet",
    # Company-only statements can follow the consolidated statement. Keeping
    # their heading recognizable lets extraction stop the consolidated table
    # instead of appending company-only rows as a continuation.
    "公司资产负债表": "balance_sheet",
    "合并及公司利润表": "income_statement",
    "合并及公司现金流量表": "cash_flow_statement",
    "合并及母公司资产负债表": "balance_sheet",
    "合并及银行资产负债表": "balance_sheet",
    "合并及银行现金流量表": "cash_flow_statement",
    "合并及母公司利润表": "income_statement",
    "合并及母公司现金流量表": "cash_flow_statement",
    "资产负债表": "balance_sheet",
    "现金流量表": "cash_flow_statement",
    "中期合并资产负债表": "balance_sheet",
    "中期合并利润表": "income_statement",
    "中期合并现金流量表": "cash_flow_statement",
}
STATEMENT_FIELDS = tuple(dict.fromkeys(STATEMENTS.values()))
# This report's balance-sheet table date detector picks up the audit/sign-off
# date (2017-03-16) instead of the reporting period (2016-12-31).
REPORTING_DATE_OVERRIDES = {
    "c65b86440a39365c0f991ab3632f1d4b": "2016-12-31",
}
STOCK_CODE_OVERRIDES = {
    "a7dbe0881d204c5d480add84c35dcdd5": "002179",
}
# Page 62 of this report is a scanned image, so its consolidated liabilities
# and equity are absent from the PDF text layer. These rows were transcribed
# from the rendered source page; pages 63-64 contain the separate company-only
# statement and must not be used as a continuation of the consolidated one.
MANUAL_BALANCE_SHEET_CONTINUATIONS = {
    "a52c70c40f6fef399dd80e608c770588": (62, [
        ["流动负债", "", "", ""],
        ["短期借款", "(六)20", "1,369,538,625.00", "12,799,966,582.00"],
        ["应付票据", "(六)21", "7,445,585,943.06", "4,205,233,491.00"],
        ["应付账款", "(六)22", "16,591,354,270.89", "25,196,407,749.32"],
        ["合同负债", "(六)23", "2,990,342,473.92", "3,433,904,092.43"],
        ["应付职工薪酬", "(六)24", "404,105,699.93", "2,060,853,914.65"],
        ["应交税费", "(六)25", "604,644,510.13", "2,551,412,583.25"],
        ["其他应付款", "(六)26", "2,562,529,001.18", "2,916,697,689.61"],
        ["一年内到期的非流动负债", "(六)27", "72,504,625.27", "-"],
        ["其他流动负债", "(六)28", "2,931,463,591.49", "1,214,941,169.33"],
        ["流动负债合计", "", "34,972,068,740.87", "54,379,417,271.59"],
        ["非流动负债", "", "", ""],
        ["长期借款", "(六)20", "3,198,591,372.80", "2,157,805,500.00"],
        ["租赁负债", "(六)29", "63,570,634.64", ""],
        ["递延收益", "(六)30", "2,609,782,412.88", "2,321,651,768.28"],
        ["递延所得税负债", "(六)19", "513,114,581.64", "252,949,267.07"],
        ["非流动负债合计", "", "6,385,059,001.96", "4,732,406,535.35"],
        ["负债合计", "", "41,357,127,742.83", "59,111,823,806.94"],
        ["股东权益", "", "", ""],
        ["股本", "(六)31", "9,127,269,000.00", "9,127,269,000.00"],
        ["资本公积", "(六)32", "1,411,231,014.42", "1,411,231,014.42"],
        ["其他综合收益", "(六)52", "(180,488,886.10)", "(262,321,113.07)"],
        ["盈余公积", "(六)33", "5,557,197,193.12", "5,628,946,670.54"],
        ["未分配利润", "(六)34", "35,561,697,381.48", "36,619,705,509.19"],
        ["归属于本公司股东权益合计", "", "51,476,905,702.92", "52,524,831,081.08"],
        ["少数股东权益", "", "-", "163,756,409.79"],
        ["股东权益合计", "", "51,476,905,702.92", "52,688,587,490.87"],
        ["负债和股东权益总计", "", "92,834,033,445.75", "111,800,411,297.81"],
    ]),
}

# China Shenhua's 2025 consolidated balance sheet spans five pages whose PDF
# text layer is flattened into prose and yields no table rows. These rows were
# transcribed from a visual review of physical pages 147–151. Amounts are in
# RMB millions; the source's "*" marker means less than RMB 0.5 million and is
# preserved as printed. The comparative 2024 column is marked as restated.
MANUAL_BALANCE_SHEET_TRANSCRIPTIONS = {
    "e4dba343dd80233849f751418215d718": (147, 151, [
        ["项目", "附注", "2025年12月31日", "2024年12月31日（已重述）"],
        ["流动资产", "", "", ""],
        ["货币资金", "五、1", "96,772", "143,845"],
        ["其中：存放财务公司款项", "", "41,247", "76,258"],
        ["交易性金融资产", "五、2", "-*", "17,302"],
        ["应收票据", "五、3", "5,618", "3,036"],
        ["应收账款", "五、4", "13,225", "12,569"],
        ["应收款项融资", "", "1,495", "1,174"],
        ["预付款项", "五、5", "6,509", "6,544"],
        ["其他应收款", "五、6", "2,910", "2,302"],
        ["存货", "五、7", "11,850", "12,666"],
        ["其他流动资产", "五、8", "8,590", "7,701"],
        ["流动资产合计", "", "146,969", "207,139"],
        ["非流动资产", "", "", ""],
        ["长期股权投资", "五、9", "62,044", "59,842"],
        ["其他权益工具投资", "五、10", "3,175", "2,787"],
        ["其他非流动金融资产", "", "113", "60"],
        ["固定资产", "五、11", "272,172", "261,820"],
        ["在建工程", "五、12", "33,262", "28,721"],
        ["使用权资产", "五、13", "1,548", "1,566"],
        ["无形资产", "五、14", "69,857", "66,663"],
        ["长期待摊费用", "", "5,849", "4,175"],
        ["递延所得税资产", "五、15", "6,696", "6,367"],
        ["其他非流动资产", "五、16", "26,076", "28,882"],
        ["非流动资产合计", "", "480,792", "460,883"],
        ["资产总计", "", "627,761", "668,022"],
        ["流动负债", "", "", ""],
        ["短期借款", "五、17", "409", "4,812"],
        ["应付票据", "五、18", "337", "146"],
        ["应付账款", "五、19", "41,176", "38,815"],
        ["预收款项", "", "28", "75"],
        ["合同负债", "五、20", "3,810", "4,001"],
        ["应付职工薪酬", "五、21", "8,199", "8,253"],
        ["应交税费", "五、22", "9,145", "9,125"],
        ["其他应付款", "五、23", "12,948", "17,219"],
        ["一年内到期的非流动负债", "五、24", "9,364", "18,519"],
        ["其他流动负债", "五、25", "3,846", "4,151"],
        ["流动负债合计", "", "89,262", "105,116"],
        ["非流动负债", "", "", ""],
        ["长期借款", "五、26", "28,268", "31,682"],
        ["租赁负债", "五、13", "971", "1,133"],
        ["长期应付款", "五、27", "14,250", "20,420"],
        ["预计负债", "五、28", "9,960", "10,323"],
        ["递延所得税负债", "五、15", "1,760", "1,348"],
        ["其他非流动负债", "五、20", "1,839", "1,355"],
        ["非流动负债合计", "", "57,048", "66,261"],
        ["负债合计", "", "146,310", "171,377"],
        ["股东权益", "", "", ""],
        ["股本", "五、29", "19,869", "19,869"],
        ["资本公积", "五、30", "81,319", "81,276"],
        ["其他综合收益", "五、31", "1,677", "1,583"],
        ["专项储备", "五、32", "24,828", "23,892"],
        ["盈余公积", "五、33", "11,433", "11,433"],
        ["未分配利润", "五、34", "269,981", "281,506"],
        ["归属于母公司股东权益合计", "", "409,107", "419,559"],
        ["少数股东权益", "", "72,344", "77,086"],
        ["股东权益合计", "", "481,451", "496,645"],
        ["负债和股东权益总计", "", "627,761", "668,022"],
    ]),
}

MANUAL_INCOME_STATEMENT_TRANSCRIPTIONS = {
    "e4dba343dd80233849f751418215d718": (155, 157, [23, 16, 5], [
        ["项目", "附注", "2025年度", "2024年度（已重述）"],
        ["一、营业收入", "五、35", "294,916", "339,788"],
        ["减：营业成本", "五、35", "191,465", "223,923"],
        ["税金及附加", "五、36", "16,978", "18,217"],
        ["销售费用", "五、37", "527", "574"],
        ["管理费用", "五、38", "11,380", "10,924"],
        ["研发费用", "六、1", "2,854", "2,740"],
        ["财务费用", "五、39", "445", "382"],
        ["其中：利息费用", "", "2,385", "2,953"],
        ["利息收入", "", "2,270", "2,755"],
        ["加：其他收益", "五、40", "297", "336"],
        ["投资收益（损失以“-”号填列）", "五、41", "4,155", "4,872"],
        ["其中：对联营企业的投资收益", "", "3,762", "4,345"],
        ["公允价值变动损益（损失以“-”号填列）", "", "1", "2"],
        ["信用减值损失（损失以“-”号填列）", "五、42", "(4)", "(131)"],
        ["资产减值损失（损失以“-”号填列）", "五、43", "(191)", "(1,132)"],
        ["资产处置收益（损失以“-”号填列）", "", "7", "107"],
        ["二、营业利润", "", "75,532", "87,082"],
        ["加：营业外收入", "五、44", "685", "833"],
        ["减：营业外支出", "五、45", "(3,122)", "4,987"],
        ["三、利润总额", "", "79,339", "82,928"],
        ["减：所得税费用", "五、46", "16,556", "16,929"],
        ["四、净利润", "", "62,783", "65,999"],
        ["（一）按经营持续性分类", "", "", ""],
        ["1、持续经营净利润", "", "62,783", "65,999"],
        ["2、终止经营净利润", "", "-", "-"],
        ["（二）按所有权归属分类", "", "", ""],
        ["1、归属于母公司股东的净利润", "", "52,849", "55,805"],
        ["2、少数股东损益", "", "9,934", "10,194"],
        ["五、其他综合收益的税后净额", "五、31", "", ""],
        ["归属于母公司股东的其他综合收益的税后净额", "", "", ""],
        ["（一）不能重分类进损益的其他综合收益", "", "", ""],
        ["1、权益法下不能转损益的其他综合收益", "", "121", "(13)"],
        ["2、其他权益工具投资公允价值变动", "", "294", "225"],
        ["（二）将重分类进损益的其他综合收益", "", "", ""],
        ["1、权益法下可转损益的其他综合收益", "", "(123)", "219"],
        ["2、外币财务报表折算差额", "", "(198)", "126"],
        ["归属于母公司股东的其他综合收益的税后净额合计", "", "94", "557"],
        ["归属于少数股东的其他综合收益的税后净额", "", "(78)", "63"],
        ["六、综合收益总额", "", "62,799", "66,619"],
        ["归属于母公司股东的综合收益总额", "", "52,943", "56,362"],
        ["归属于少数股东的综合收益总额", "", "9,856", "10,257"],
        ["七、每股收益", "", "", ""],
        ["基本及稀释每股收益（人民币元）", "", "2.660", "2.809"],
    ]),
}

MANUAL_CASH_FLOW_STATEMENT_TRANSCRIPTIONS = {
    "e4dba343dd80233849f751418215d718": (160, 163, [12, 15, 12, 4], [
        ["项目", "附注", "2025年度", "2024年度（已重述）"],
        ["一、经营活动产生的现金流量", "", "", ""],
        ["销售商品、提供劳务收到的现金", "", "296,161", "356,763"],
        ["收到的税费返还", "", "358", "536"],
        ["收到其他与经营活动有关的现金", "", "14,325", "15,155"],
        ["经营活动现金流入小计", "", "310,844", "372,454"],
        ["购买商品、接受劳务支付的现金", "", "(132,813)", "(173,077)"],
        ["支付给职工以及为职工支付的现金", "", "(51,500)", "(49,205)"],
        ["支付的各项税费", "", "(37,637)", "(40,297)"],
        ["支付其他与经营活动有关的现金", "", "(13,835)", "(18,789)"],
        ["经营活动现金流出小计", "", "(235,785)", "(281,368)"],
        ["经营活动产生的现金流量净额", "五、47(1)", "75,059", "91,086"],
        ["二、投资活动产生的现金流量", "", "", ""],
        ["收回投资收到的现金", "", "48,339", "410"],
        ["取得投资收益收到的现金", "", "4,487", "3,488"],
        ["处置固定资产、无形资产和其他长期资产收回的现金净额", "", "2,398", "1,242"],
        ["收到已到期于金融机构的定期存款", "", "22,564", "24,619"],
        ["收到其他与投资活动有关的现金", "", "-", "161"],
        ["投资活动现金流入小计", "", "77,788", "29,920"],
        ["购建固定资产、无形资产和其他长期资产支付的现金", "", "(48,398)", "(37,708)"],
        ["投资支付的现金", "", "(31,529)", "(18,085)"],
        ["收购子公司支付的现金", "", "(853)", "-"],
        ["存放于金融机构的定期存款", "", "(15,259)", "(53,257)"],
        ["存放于金融机构的限制用途资金的净额", "", "(3,357)", "(6,951)"],
        ["支付其他与投资活动有关的现金", "", "(186)", "(14)"],
        ["投资活动现金流出小计", "", "(99,582)", "(116,015)"],
        ["投资活动产生的现金流量净额", "", "(21,794)", "(86,095)"],
        ["三、筹资活动产生的现金流量", "", "", ""],
        ["吸收投资收到的现金", "", "2,630", "1,015"],
        ["其中：子公司吸收少数股东投资收到的现金", "", "2,630", "1,015"],
        ["取得借款收到的现金", "", "9,697", "15,363"],
        ["收到的其他与筹资活动有关的现金", "", "2,152", "2,821"],
        ["筹资活动现金流入小计", "", "14,479", "19,199"],
        ["偿还债务支付的现金", "", "(22,913)", "(13,138)"],
        ["分配股利、利润或偿付利息支付的现金", "", "(87,204)", "(53,980)"],
        ["其中：子公司支付给少数股东的股利、利润", "", "(20,588)", "(6,809)"],
        ["支付的其他与筹资活动有关的现金", "", "(604)", "(671)"],
        ["筹资活动现金流出小计", "", "(110,721)", "(67,789)"],
        ["筹资活动产生的现金流量净额", "", "(96,242)", "(48,590)"],
        ["四、汇率变动对现金及现金等价物的影响", "", "(148)", "84"],
        ["五、现金及现金等价物净减少额", "五、47(1)", "(43,125)", "(43,515)"],
        ["加：年初现金及现金等价物余额", "", "66,413", "109,928"],
        ["六、年末现金及现金等价物余额", "五、47(2)", "23,288", "66,413"],
    ]),
}


class DuplicateDateError(ValueError):
    """Raised when another registered PDF has the same stock and report date."""
STATEMENT_LOOKAHEAD_LINES = 64
BALANCE_SHEET_TITLE_ANCHORS = {
    "货币资金", "结算备付金", "拆出资金", "交易性金融资产",
    "衍生金融资产", "应收票据", "应收账款", "存放同业款项",
    # 2018 financial statements combine these standard balance-sheet rows.
    "以公允价值计量且其变动计入当期损益的金融资产",
    "应收票据及应收账款",
}
PERIOD_END = r"截至20\d{2}年\d{1,2}月\d{1,2}日止(?:\d{1,2}|[一二三四五六七八九十两]{1,3})个月期间"
QUARTER_PERIOD = r"20\d{2}年第?[一二三四1-4]季度"
DATE_RANGE_PERIOD = r"20\d{2}年\d{1,2}月\d{1,2}日[至到](?:20\d{2}年)?\d{1,2}月\d{1,2}日止期间"
MONTH_RANGE_PERIOD = r"20\d{2}年\d{1,2}(?:月)?[—–－\-~～至到]\d{1,2}月"
COMPARATIVE_PERIOD = (
    r"(?:截至20\d{2}年\d{1,2}月\d{1,2}日[和及]20\d{2}年\d{1,2}月\d{1,2}日|"
    r"20\d{2}年\d{1,2}[—–－\-~～至到]\d{1,2}月[和及]20\d{2}年\d{1,2}[—–－\-~～至到]\d{1,2}月)的"
)
HEADING = re.compile(
    r"^(?:[\d一二三四五六七八九十]+(?:-[\d一二三四五六七八九十]+)*[、.．]|"
    r"[（(][\d一二三四五六七八九十]+[）)])?"
    rf"(?:{COMPARATIVE_PERIOD}|{PERIOD_END}|{DATE_RANGE_PERIOD}|20\d{{2}}年\d{{1,2}}月\d{{1,2}}日|20\d{{2}}年度|{QUARTER_PERIOD})?"
    r"(?:未经审计)?"
    r"((?:合并及银行(?:资产负债表|现金流量表)|"
    r"(?:(?:中期)?合并(?:及(?:母公司|公司))?|合共及公司|母公司|公司)"
    r"(?:资产负债表|(?:年初[到至]报告期末)?利润表|"
    r"(?:年初[到至]报告期末)?现金流量表|所有者权益变动表|股东权益变动表)|"
    r"资产负债表|利润表|现金流量表))"
    r"(?:[（(]资产[）)])?(?:[（(]未经审计[）)])?(?:[（(]续[）)]|[-－—–]续)?$"
)


def is_metadata_context_line(line: str) -> bool:
    """Ignore short, blank, and dot-only lines in the metadata lookahead."""
    text = line.strip()
    return len(text) >= 4 and bool(text.strip("."))


def is_statement_lookahead_line(line: str) -> bool:
    """Keep short wrapped label fragments for statement-title detection."""
    text = line.strip()
    return bool(text) and bool(text.strip("."))


def _statement_item_names(title: str) -> list[str]:
    is_balance_sheet = title == "balance_sheet" or "资产负债表" in title
    if is_balance_sheet:
        prefixes = range(11, 32)
    elif title == "income_statement" or "利润表" in title:
        prefixes = range(41, 60)
    elif title == "cash_flow_statement" or "现金流量表" in title:
        prefixes = range(81, 88)
    else:
        return []
    chart = LineItemChart()
    # Keep every item ID's canonical name for labels shared across contexts,
    # and also include aliases that share an ID. Extraction retains section
    # rows so digestion can resolve context-dependent names later.
    names = [item.name for item in chart._items_by_id.values()
             if int(str(item.item_id)[:2]) in prefixes]
    names.extend(name for name, item in chart.items.items()
                 if int(str(item.item_id)[:2]) in prefixes)
    if is_balance_sheet:
        # Grand totals use item 0 for digestion, but their full names are
        # still needed to recognize wrapped labels during extraction.
        names.extend(name for name, item in chart.items.items()
                     if item.item_id == 0
                     and re.fullmatch(r"负债[和及].*权益.*(?:总计|合计)", name))
    return list(dict.fromkeys(names))


def normalize_item_name(label):
    # return normalize_label(label)
    label = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.．])", "", label)
    label = re.sub(r"^(?:其中|加|减)[：:]", "", label)
    label = re.sub(r"（减少）", "", label)
    label = re.sub(r"（[^）]*(?:净亏损|亏损总额|亏损|损失)[^）]*）$", "", label)
    return label.rstrip("：:")


def _combine_split_item_names(
    blocks: list[str] | tuple[str, ...], title: str,
) -> list[str]:
    """Join PDF text fragments when they form one chart item name.

    Some PDF tables place the numeric cells between two text fragments of the
    same label. Those numeric separators must not prevent us from recognizing
    the label as one chart item.
    """
    names = _statement_item_names(title)
    numeric_block = re.compile(r"[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?:\s+[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+))*")
    empty_amount = re.compile(r"^[-—–]+$")
    other_block = re.compile(r"^[一二三四五六七八九十\d、.．()（）\[\]【】\-－—–\s]+$")
    repeated_page_header = re.compile(r"(?:报告(?:全文)?|股份有限公司|集团有限公司)$")
    amount_suffix = re.compile(
        r"\s+[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)"
        r"(?:\s+[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+))*\s*$"
    )
    note_suffix = re.compile(
        r"\s+[一二三四五六七八九十]+[、.．]\s*\d+"
        r"(?:[（(]\s*\d+\s*[）)])*\s*$"
    )

    def label_part(block: str) -> str:
        label = amount_suffix.sub("", block).strip()
        # Merged visual lines can place a note reference (七、78（1）)
        # between a wrapped label fragment and its numeric columns.
        return note_suffix.sub("", label).strip()

    def is_separator(block: str) -> bool:
        compact = re.sub(r"\s+", "", block)
        return (not block or numeric_block.fullmatch(block)
                or empty_amount.fullmatch(block) or other_block.fullmatch(block)
                or repeated_page_header.search(compact) is not None)

    combined = []
    index = 0
    while index < len(blocks):
        current = blocks[index].strip()
        candidate = re.sub(r"\s+", "", normalize_item_name(label_part(current)))
        if (candidate and candidate not in names
                and any(name.startswith(candidate) for name in names)):
            current = label_part(current)
            last_consumed = index
            for end in range(index + 1, min(index + 9, len(blocks))):
                fragment = blocks[end].strip()
                if is_separator(fragment):
                    continue
                joined = current + label_part(fragment)
                normalized = re.sub(r"\s+", "", normalize_item_name(joined))
                completed_name = next(
                    (name for name in names if normalized.startswith(name)), None
                )
                if (completed_name is None
                        and not any(name.startswith(normalized) for name in names)):
                    break
                current = joined
                last_consumed = end
                if completed_name is not None or normalized in names:
                    break
            index = last_consumed
        combined.append(current)
        index += 1
    return combined


def _combine_continuation_rows(rows: list[list[str]], statement: str) -> list[list[str]]:
    """Merge nonnumeric label fragments when they form a chart item."""
    item_names = _statement_item_names(statement)
    compact_label = lambda value: re.sub(r"\s+", "", normalize_label(value))
    names = {compact_label(name) for name in item_names}
    canonical_names = {}
    for name in item_names:
        canonical_names.setdefault(compact_label(name), name)
    numeric_value = re.compile(
        r"(?<![\w.])[-+−]?\(?\d[\d,]*(?:\.\d+)?\)?(?![\w.])"
    )

    def can_be_item_name(label: str) -> bool:
        normalized = compact_label(label)
        return (normalized in names
                or any(name.startswith(normalized) for name in names)
                or statement == "balance_sheet"
                and re.fullmatch(r"负债.{0,6}权益.{0,8}总计", normalized) is not None)

    def is_nonnumeric_row(row: list[str]) -> bool:
        if not row or not row[0]:
            return False
        return not any(numeric_value.search(cell or "") for cell in row[1:])

    combined = []
    index = 0
    while index < len(rows):
        current = list(rows[index])
        if current and current[0]:
            label = current[0]
            normalized = compact_label(label)
            if normalized in canonical_names:
                label = current[0] = canonical_names[normalized]
            end = index + 1
            # Wrapped labels can split into fragments longer than a few
            # characters (e.g. ``4.现金流量套期`` + ``损益的有效部分``).
            # Only join a nonnumeric following row when both the existing and
            # combined labels remain prefixes of known chart items.
            while (end < len(rows) and can_be_item_name(label)
                   and is_nonnumeric_row(rows[end])):
                continuation = rows[end]
                merged_label = label + continuation[0]
                if not can_be_item_name(merged_label):
                    break
                normalized = compact_label(merged_label)
                label = canonical_names.get(normalized, merged_label)
                current[0] = label
                index = end
                end += 1
        combined.append(current)
        index += 1
    return combined


def _has_ordered_statement_rows(blocks: list[str] | tuple[str, ...], title: str) -> bool:
    names = _statement_item_names(title)
    if not names:
        return False
    blocks = _combine_split_item_names(blocks, title)
    name_order = {name: index for index, name in enumerate(names)}
    numeric = r"[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)"
    numeric_block = re.compile(rf"{numeric}(?:\s+{numeric})*")
    empty_amount = re.compile(r"^[-—–]+$")
    page_marker = re.compile(r"^\d+/\d+$")
    other_block = re.compile(r"^[一二三四五六七八九十\d、.．()（）\[\]【】\-－—–\s]+$")
    item_count = 0
    non_item_count = 0
    previous_order = -1
    balance_sheet_anchor_items = set()
    income_statement_multi_period = (
        "利润表" in title
        and any("本期金额" in block for block in blocks)
        and any("上期金额" in block for block in blocks)
        and any("7-9" in block or "7—9" in block for block in blocks)
        and any("1-9" in block or "1—9" in block for block in blocks)
    )
    minimum_item_count = 3 if income_statement_multi_period else 5
    for raw_block in blocks:
        block = raw_block.strip()
        compact_block = re.sub(r"\s+", "", block)
        layout_line = (
            compact_block == "项目"
            or "编制单位" in compact_block
            or compact_block.startswith("单位")
            or "报告期末" in compact_block
            or re.fullmatch(r"20\d{2}年.*(?:季度|月)", compact_block) is not None
            or re.fullmatch(r"[（(]1[-—]9月[）)]", compact_block) is not None
        )
        if ("报告" in compact_block or page_marker.fullmatch(compact_block)
                or layout_line):
            continue
        item_block = normalize_item_name(block)
        matching_names = [name for name in names if item_block.startswith(name)]
        if not matching_names:
            matching_names = [name for name in names if name.startswith(item_block)]
            matching_names = [
                name for name in matching_names
                if name_order[name] >= previous_order
            ]

        if matching_names:
            row_order = max(name_order[name] for name in matching_names)
            if "资产负债表" in title:
                anchor = next((name for name in BALANCE_SHEET_TITLE_ANCHORS
                               if item_block.startswith(name)), None)
                if anchor:
                    balance_sheet_anchor_items.add(anchor)
            if row_order < previous_order:
                # Some financial institutions present an optional chart item
                # earlier than its usual position. Keep the matches already
                # found, but resume ordering from the current item so the
                # following standard rows can still validate the title.
                previous_order = row_order
                continue
            item_count += 1
            non_item_count = 0
            previous_order = row_order
            if (item_count >= minimum_item_count
                    and ("资产负债表" not in title
                         or len(balance_sheet_anchor_items) >= 3)):
                return True
            continue

        if (not block or numeric_block.fullmatch(block)
                or empty_amount.fullmatch(block) or other_block.fullmatch(block)):
            if item_count:
                non_item_count += 1
                if non_item_count <= 6:
                    continue

        item_count = 0
        non_item_count = 0
        previous_order = -1
        balance_sheet_anchor_items.clear()
    return False


def _has_bank_statement_rows(blocks: list[str] | tuple[str, ...]) -> bool:
    """Recognize bank statement tables whose specialized rows are not in the chart.

    Bank reports use labels such as ``存放同业款项`` and ``贵金属`` that do not
    occur in the standard balance-sheet chart.  For this specific title, use
    the report's characteristic multi-column numeric rows as the table signal.
    """
    numeric = re.compile(r"^[（(]?[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)[）)]?$")
    label_lines = 0
    numeric_lines = 0
    for raw_block in blocks:
        block = raw_block.strip()
        compact = re.sub(r"\s+", "", block)
        if not compact or compact == "项目" or "编制单位" in compact:
            continue
        if re.search(r"[\u3400-\u9fff]", compact):
            label_lines += 1
        elif numeric.fullmatch(compact) or compact in {"—", "–", "-", "－"}:
            numeric_lines += 1
        if label_lines >= 5 and numeric_lines >= 10:
            return True
    return False


def _bank_statement_text_rows(lines, top: float, bottom: float) -> list[list[str]]:
    """Recover bank statement rows from aligned text when PDF rules are absent."""
    grouped: list[list[tuple[float, float, str]]] = []
    for bbox, text in lines:
        if bbox[1] < top or bbox[1] >= bottom or not text.strip():
            continue
        y = (bbox[1] + bbox[3]) / 2
        if not grouped or abs(y - grouped[-1][0][0]) > 3.5:
            grouped.append([(y, bbox[0], text.strip())])
        else:
            grouped[-1].append((y, bbox[0], text.strip()))

    numeric = re.compile(r"^[（(]?[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)[）)]?$")
    rows = []
    for group in grouped:
        cells = [text for _, _, text in sorted(group, key=lambda cell: cell[1])]
        label_cells = [cell for cell in cells if re.search(r"[\u3400-\u9fff]", cell)]
        amounts = [cell for cell in cells if numeric.fullmatch(re.sub(r"\s+", "", cell))
                   or re.sub(r"\s+", "", cell) in {"—", "–", "-", "－"}]
        if not label_cells or len(amounts) < 2:
            continue
        label = "".join(label_cells)
        if any(marker in label for marker in ("项目", "年度", "月", "编制单位", "审计")):
            continue
        rows.append([label, *amounts])
    return rows


def detect_statement_title(text: str, following_lines: list[str] | tuple[str, ...] = ()) -> str | None:
    """Require a standalone heading with metadata and ordered statement rows."""
    lines = text.strip().splitlines()
    if len(lines) == 0:
        return None;
    if len(lines) > 1:
        return None

    heading = re.sub(r"[\s*#]", "", text)
    match = HEADING.fullmatch(heading)
    if not match:
        return None
    title = match.group(1)
    if not any(marker in title for marker in ("资产负债表", "利润表", "现金流量表")):
        return None
    has_statement_rows = _has_ordered_statement_rows(following_lines, title)
    bank_statement_context = any("宁波银行" in line for line in following_lines[:8])
    if (not has_statement_rows and bank_statement_context
            and title in {"合并利润表", "利润表", "合并现金流量表",
                          "合并及银行资产负债表", "合并及银行现金流量表"}):
        has_statement_rows = _has_bank_statement_rows(following_lines)
    if not has_statement_rows:
        return None
    context_lines = [line for line in following_lines if is_metadata_context_line(line)][:5]
    metadata_lines = []
    for line in context_lines:
        # Metadata after another heading belongs to that statement.
        if HEADING.fullmatch(re.sub(r"[\s*#]", "", line)):
            break
        metadata_lines.append(line)
    context = heading[:match.start(1)] + re.sub(r"[\s*#]", "", "".join(metadata_lines))
    if re.search(COMPARATIVE_PERIOD, context):
        return title
    if re.search(r"(?:编制单位[：:]?.+|币种[：:（(]?人民币|(?<!编制)单位[：:（(]?(?:人民币)?[十百千万亿]*元)", context):
        return title
    # 单位均为人民币百万元
    if re.search(r"单位.{0,3}(?:人民币)?[\s千百万]{0,3}元", context):
        return title
    if re.search(r"人民币[\s千百万]{0,3}元", context):
        return title
    if re.search(r"截至.*期间", context):
        return title
    if re.search("审计", context):
        return title
    if re.search(r"\d{1,2}月\d{1,2}日", context) and len(context) < 16:
        return title
    if "资产负债表" in title:
        period = r"(?<!\d)20\d{2}(?:年\d{1,2}月\d{1,2}日|-\d{1,2}-\d{1,2})(?!\d)"
    elif "利润表" in title or "现金流量表" in title:
        if (re.search(PERIOD_END, context) or re.search(r"(?<!\d)20\d{2}年度", context)
                or re.search(MONTH_RANGE_PERIOD, context)):
            return title
        if re.search(QUARTER_PERIOD, context):
            return title
        period = r"(?<!\d)20\d{2}年\d{1,2}月(?:\d{1,2}日)?\s*[—–－\-~～至到]\s*(?:\d{1,2}月)?(?:\d{1,2}日)?"
    else:
        return None
    return title if re.search(period, context) else None


def clean_rows(rows: list[list[str | None]], *, statement: str | None = None,
               reporting_date: str | None = None,
               table_width: int | None = None) -> list[list[str]]:
    """Clean rows while preserving the statement table's caption width.

    ``find_tables`` may return a continuation fragment whose note column is
    entirely empty.  Once the first table establishes its caption width, keep
    all columns at that width instead of deleting that empty note column.
    Without an established width, retain the historical cleanup of detector-
    created empty columns.
    """
    if not rows:
        return []
    width = max(map(len, rows))
    def clean_cell(cell: str | None) -> str:
        text = re.sub(r"\s+", " ", cell or "").strip()
        # Some PDFs glue a footnote marker such as ``1-001`` to the end of
        # the preceding two-decimal amount (for example ``719.811-001``).
        # Keep the amount and discard only that trailing marker.
        return re.sub(
            r"(?P<amount>[+-]?(?:\d[\d,]*)?\.\d{2})\d-\d{3}$",
            r"\g<amount>",
            text,
        )

    cleaned = [
        [clean_cell(cell) for cell in row]
        + [""] * (width - len(row))
        for row in rows
    ]
    if table_width is None:
        caption = next((row for row in cleaned
                        if row and row[0] in ("项目", "科目")), None)
        if caption is not None:
            table_width = len(caption)
    if table_width is not None and width == table_width:
        columns = list(range(width))
    else:
        columns = [i for i in range(width) if any(row[i] for row in cleaned)]
    result = [[row[i] for i in columns] for row in cleaned if any(row)]
    if statement:
        result = _combine_continuation_rows(result, statement)
    return result


@dataclass
class Statement:
    title: str
    pages: list[int] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    text: str = ""
    source_rows: list[dict] = field(default_factory=list)

    def markdown(self) -> str:
        """Include the caption (notably currency units) and extracted tables."""
        heading_dates = match_reporting_dates(self.text.splitlines()[0]) if self.text else []
        self.text = re.sub(r"\s+", "", self.text)
        # PDF text extraction can concatenate the caption and the whole table
        # into one line. Keep only caption values, never that complete line.
        # A dated statement heading is more reliable than flattened column
        # headers, which can join one column's year to another column's month.
        captions = heading_dates or match_reporting_dates(self.text)
        # Later statement rows may contain their own units, such as
        # ``人民币元`` in an EPS label. The first unit caption belongs to
        # the statement header; adding every match makes the digesters see a
        # false conflict with the statement-wide unit.
        amount_unit = AMOUNT_UNIT_PATTERN.search(self.text)
        if amount_unit:
            captions.append(amount_unit.group(0))
        caption = "\n".join(dict.fromkeys(captions))
        parts = [f"# {self.title}", caption if self.rows else self.text.strip()]
        if self.rows:
            width = max(map(len, self.rows))
            rows = [row + [""] * (width - len(row)) for row in self.rows]
            def format_row(row: list[str]) -> str:
                return "| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |"
            parts.extend([format_row(rows[0]), format_row(["---"] * width)])
            parts.extend(format_row(row) for row in rows[1:])
        return "\n\n".join(parts[:2]) + "\n\n" + "\n".join(parts[2:]) + "\n"


@dataclass
class ReportExtraction:
    pdf_file: str
    pdf_hash: str = ""
    stock_code: str = ""
    reporting_date: str = ""
    balance_sheet: Statement | None = None
    income_statement: Statement | None = None
    cash_flow_statement: Statement | None = None
    title_reporting_date: str = ""
    balance_sheet_reporting_date: str = ""
    balance_sheet_table_reporting_date: str = ""
    reporting_dates_match: bool | None = None
    warnings: list[str] = field(default_factory=list)


def _reconcile_income_tax_benefit(statement: Statement | None) -> None:
    """Make a printed tax benefit negative when statement totals prove it."""
    if statement is None or "利润表" not in statement.title:
        return

    def compact_label(row: list[str]) -> str:
        return normalize_label(re.sub(r"\s+", "", row[0])) if row else ""

    def find_row(prefix: str) -> list[str] | None:
        return next((row for row in statement.rows
                     if compact_label(row).startswith(prefix)), None)

    pretax = find_row("利润总额")
    tax = find_row("所得税费用")
    net = find_row("净利润")
    if not pretax or not tax or not net:
        return

    def parse(value: str) -> Decimal | None:
        value = re.sub(r"\s+", "", value).replace(",", "")
        if not value:
            return None
        parenthesized = value.startswith(("(", "（")) and value.endswith((")", "）"))
        if parenthesized:
            value = value[1:-1]
        value = value.replace("−", "-").replace("－", "-")
        try:
            amount = Decimal(value)
        except InvalidOperation:
            return None
        return -amount if parenthesized else amount

    for column in range(1, min(len(pretax), len(tax), len(net))):
        pretax_value = parse(pretax[column])
        tax_value = parse(tax[column])
        net_value = parse(net[column])
        if (pretax_value is None or tax_value is None or net_value is None
                or tax_value <= 0):
            continue
        if net_value == pretax_value + tax_value:
            tax[column] = "-" + tax[column].strip()


def page_text_lines(page: pymupdf.Page) -> list[tuple[tuple[float, float, float, float], str]]:
    """Read text lines in the same visual order on each page."""
    lines = []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"])
            lines.append((line["bbox"], text))
    return sorted(lines, key=lambda item: (item[0][1], item[0][0]))


def _merge_visual_lines(lines) -> list[str]:
    """Join table-cell text fragments that share a visual baseline.

    Some PDFs expose each cell as a separate PyMuPDF text line.  Treating
    those fragments as independent lookahead rows makes statement-title
    validation stop before it has seen enough item labels.
    """
    grouped: list[list[tuple[float, float, str]]] = []
    for bbox, text in sorted(lines, key=lambda item: (item[0][1], item[0][0])):
        if not text.strip():
            continue
        y = (bbox[1] + bbox[3]) / 2
        if not grouped or abs(y - grouped[-1][0][0]) > 3.5:
            grouped.append([(y, bbox[0], text.strip())])
        else:
            grouped[-1].append((y, bbox[0], text.strip()))
    return [" ".join(text for _, _, text in sorted(group, key=lambda part: part[1]))
            for group in grouped]


def _read_pdf_hash(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "md5").hexdigest()


def _find_page_boundaries(document, page_number: int, lines, result: ReportExtraction,
                          next_page_lines):
    boundaries = []
    statement_end_patterns = {
        "balance_sheet": re.compile(r"负债[和及].{0,12}权益.{0,12}总计"),
        "income_statement": re.compile(r"(?:基本|稀释)?每股收益"),
        "cash_flow_statement": re.compile(r"[期年]末现金及现金等价物余额"),
    }
    current_statement = next(
        (name for name in ("cash_flow_statement", "income_statement", "balance_sheet")
         if getattr(result, name) is not None),
        None,
    )
    previous_statement_text = (
        getattr(result, current_statement).text if current_statement else ""
    )
    statement_end_seen = bool(
        current_statement
        and statement_end_patterns[current_statement].search(
            re.sub(r"\s+", "", previous_statement_text)
        )
    )
    for index, (bbox, text) in enumerate(lines):
        following_lines = [line for line in _merge_visual_lines(lines[index + 1:])
                           if is_statement_lookahead_line(line)][:STATEMENT_LOOKAHEAD_LINES]
        if len(following_lines) < STATEMENT_LOOKAHEAD_LINES and page_number < len(document):
            if next_page_lines is None:
                next_page_lines = page_text_lines(document[page_number])
            following_lines.extend(
                [line for line in _merge_visual_lines(next_page_lines)
                 if is_statement_lookahead_line(line)
                 ][:STATEMENT_LOOKAHEAD_LINES - len(following_lines)])
        compact = re.sub(r"\s+", "", text)
        title = None
        if current_statement and statement_end_patterns[current_statement].search(compact):
            statement_end_seen = True
        markers_found = any(marker in compact for marker in (
            "法定代表人", "公司负责人", "会计工作负责人", "会计机构负责人"))
        if markers_found and current_statement and statement_end_seen:
            boundaries.append((bbox, None))
        else:
            title = detect_statement_title(text, following_lines)
        if title is not None:
            boundaries.append((bbox, title))
            current_statement = STATEMENTS.get(title)
            statement_end_seen = False
    return boundaries, next_page_lines


def _statement_ending(marker: str | None, lines, top: float, bottom: float, table_data):
    if not marker:
        return None
    ending = min((bbox[3] for bbox, line in lines
                  if top <= bbox[1] and bbox[3] <= bottom
                  and re.search(marker, re.sub(r"\s+", "", line))), default=None)
    for table, extracted in table_data:
        for row, cells in zip(table.rows, extracted):
            if re.search(marker, re.sub(r"\s+", "", "".join(cell or "" for cell in cells))):
                if ending is None or row.bbox[1] <= ending <= row.bbox[3]:
                    ending = row.bbox[3]
    return ending


def _balance_sheet_caption_date(table_data) -> str | None:
    """Return the current-period date from a balance-sheet table header row."""
    for _, rows in table_data:
        for cells in rows[:8]:
            if not cells:
                continue
            first_cell = re.sub(r"\s+", "", cells[0] or "")
            if "项目" not in first_cell and "报表项目" not in first_cell:
                continue
            for cell in cells:
                dates = match_reporting_dates(cell or "")
                if dates:
                    return dates[0]
    return None


def _recover_blank_table_rows(statement: str, strict_data, relaxed_data):
    """Recover numeric cells missed by ``lines_strict`` table detection.

    A few PDFs have a row whose label is detected but whose horizontal or
    vertical rules are slightly different from the rest of the table.  The
    strict extractor then returns ``[label, "", ""]`` even though the text is
    visibly present.  The relaxed line strategy can recover those cells; only
    blank strict rows with the same label and overlapping row bounds are
    replaced.
    """
    names = [re.sub(r"\s+", "", name) for name in _statement_item_names(statement)]

    def is_known_label(label: str) -> bool:
        compact = re.sub(r"\s+", "", label or "")
        return bool(compact) and any(name.startswith(compact) or compact.startswith(name)
                                    for name in names)

    recovered = []
    for strict_table, strict_rows in strict_data:
        relaxed_rows = []
        for relaxed_table, candidate_rows in relaxed_data:
            if not (strict_table.bbox[1] < relaxed_table.bbox[3]
                    and relaxed_table.bbox[3] > strict_table.bbox[1]):
                continue
            relaxed_rows.extend(zip(relaxed_table.rows, candidate_rows))
        merged_rows = []
        for strict_row, strict_cells in zip(strict_table.rows, strict_rows):
            cells = list(strict_cells)
            if (len(cells) > 1 and cells[0] and not any(cells[1:])
                    and is_known_label(cells[0])):
                for relaxed_row, relaxed_cells in relaxed_rows:
                    same_row = (strict_row.bbox[1] < relaxed_row.bbox[3]
                                and relaxed_row.bbox[1] < strict_row.bbox[3])
                    same_label = (relaxed_cells and relaxed_cells[0]
                                  and re.sub(r"\s+", "", relaxed_cells[0])
                                  == re.sub(r"\s+", "", cells[0]))
                    if same_row and same_label and any(relaxed_cells[1:]):
                        cells = list(relaxed_cells)
                        break
            merged_rows.append(cells)
        recovered.append((strict_table, merged_rows))
    return recovered


def _collect_statement_region(page, page_number: int, lines, active: Statement | None,
                              result: ReportExtraction, top: float, bottom: float) -> Statement | None:
    if active is None or bottom <= top:
        return active
    clip = pymupdf.Rect(0, top, page.rect.width, bottom)
    # A statement can continue at the very top of a page.  If the clip starts
    # exactly on the first row's upper border, PyMuPDF may keep that row label
    # but lose its numeric cells during table extraction.  Keep the text clip
    # unchanged, but give table detection a small amount of context above it.
    # Table extraction needs to see the complete grid.  A continuation table
    # may extend below this statement region; clipping it at ``bottom`` can
    # make PyMuPDF return blank cells for rows near the top of that grid.
    table_clip = pymupdf.Rect(0, max(0, top - 2), page.rect.width, page.rect.height)
    with redirect_stdout(sys.stderr):
        tables = page.find_tables(clip=table_clip, strategy="lines_strict")
        table_data = [(table, table.extract()) for table in tables.tables]
        blank_item_row = any(
            len(cells) > 1 and cells[0] and not any(cells[1:])
            and any(re.sub(r"\s+", "", name).startswith(re.sub(r"\s+", "", cells[0]))
                    or re.sub(r"\s+", "", cells[0]).startswith(re.sub(r"\s+", "", name))
                    for name in _statement_item_names(STATEMENTS[active.title]))
            for _, extracted in table_data for cells in extracted
        )
        if blank_item_row:
            relaxed_tables = page.find_tables(clip=table_clip, strategy="lines")
            relaxed_data = [(table, table.extract()) for table in relaxed_tables.tables]
            table_data = _recover_blank_table_rows(
                STATEMENTS[active.title], table_data, relaxed_data)
        if (STATEMENTS[active.title] in ("income_statement", "cash_flow_statement")
                and sum(len(rows) for _, rows in table_data) <= 4):
            # Unruled combined/company statements still have aligned text
            # columns. A 项目 header identifies where the label columns end;
            # indentation can otherwise split one label across several cells.
            names = {normalize_label(name)
                     for name in _statement_item_names(STATEMENTS[active.title])}
            text_tables = page.find_tables(clip=table_clip, strategy="text")
            text_data = []
            for candidate in text_tables.tables:
                extracted = candidate.extract()
                label_column = next(
                    (index for cells in extracted[:8] for index, cell in enumerate(cells)
                     if re.sub(r"\s+", "", cell or "") in ("项目", "科目")),
                    None,
                )
                if label_column is None:
                    continue
                rows = [["".join(cell or "" for cell in cells[:label_column + 1]),
                         *cells[label_column + 1:]] for cells in extracted]
                if sum(normalize_label(cells[0]) in names for cells in rows) >= 5:
                    text_data.append((candidate, rows))
            if text_data:
                table_data = text_data
        # Some older reports split the balance sheet into separate asset and
        # liability/equity pages, with only vertical rules between columns. The
        # strict line detector sees each page as two giant rows; recover actual
        # data rows from text positions while keeping the strict table's header.
        if (STATEMENTS[active.title] == "balance_sheet"
                and sum(len(rows) for _, rows in table_data) <= 4):
            item_names = {
                re.sub(r"\s+", "", name)
                for name in _statement_item_names("balance_sheet")
            }
            text_tables = page.find_tables(clip=table_clip, strategy="text")
            candidates = []
            for candidate in text_tables.tables:
                extracted = candidate.extract()
                item_rows = []
                for source_row, cells in zip(candidate.rows, extracted):
                    if not (top <= source_row.bbox[1] < bottom):
                        continue
                    label = re.sub(r"\s+", "", (cells[0] or "")) if cells else ""
                    is_header = any("附注" in cell for cell in cells[1:]) or any(
                        re.search(r"20\d{2}年", cell) for cell in cells[1:]
                    )
                    if label and label in item_names and not is_header:
                        item_rows.append((source_row, cells))
                if len(item_rows) >= 10:
                    candidates.append((candidate, item_rows))
            if candidates:
                text_table, item_rows = max(candidates, key=lambda entry: len(entry[1]))
                header_row = next(
                    ((table.rows[0], rows[0]) for table, rows in table_data
                     if rows and table.rows),
                    None,
                )
                if header_row is None:
                    header_row = next(
                        ((row, cells) for row, cells in zip(text_table.rows, text_table.extract())
                         if any(re.fullmatch(r"附注|注释|行次|注", re.sub(r"\s+", "", cell or ""))
                                for cell in cells[1:])),
                        None,
                    )
                recovered_rows = ([header_row] if header_row else []) + item_rows
                table_data = [(
                    SimpleNamespace(
                        rows=[row for row, _ in recovered_rows],
                        bbox=text_table.bbox,
                    ),
                    [cells for _, cells in recovered_rows],
                )]
    marker = {
        "cash_flow_statement": r"[期年]末现金及现金等价物余额",
        "income_statement": "稀释每股收益",
        "balance_sheet": r"负债[和及].{0,12}权益.{0,12}总计",
    }.get(STATEMENTS[active.title])
    region_table_data = []
    for table, extracted in table_data:
        pairs = [(row, cells) for row, cells in zip(table.rows, extracted)
                 if top <= row.bbox[1] < bottom]
        if pairs:
            region_table_data.append((
                SimpleNamespace(rows=[row for row, _ in pairs], bbox=table.bbox),
                [cells for _, cells in pairs],
            ))
    ending = _statement_ending(marker, lines, top, bottom, region_table_data)
    if ending is not None:
        clip.y1 = ending
    text = page.get_text(clip=clip, sort=True).strip()
    if not text:
        return active
    if page_number not in active.pages:
        active.pages.append(page_number)
    active.text += text + "\n"
    if STATEMENTS[active.title] == "balance_sheet" and not result.balance_sheet_reporting_date:
        dates = match_reporting_dates(text)
        if dates:
            result.balance_sheet_reporting_date = dates[0]
    if (STATEMENTS[active.title] == "balance_sheet"
            and not result.balance_sheet_table_reporting_date):
        result.balance_sheet_table_reporting_date = _balance_sheet_caption_date(region_table_data) or ""
    for table, extracted in table_data:
        for source_row, cells in zip(table.rows, extracted):
            if (top <= source_row.bbox[1] < bottom
                    and (ending is None or source_row.bbox[1] < ending)):
                active.source_rows.append({"page_number": page_number,
                    "bbox": normalized_bbox(page, source_row.bbox),
                    "cells": [cell or "" for cell in cells]})
        retained = [cells for row, cells in zip(table.rows, extracted)
                    if top <= row.bbox[1] < bottom
                    and (ending is None or row.bbox[1] < ending)]
        statement_width = len(active.rows[0]) if active.rows else None
        active.rows.extend(clean_rows(
            retained,
            statement=STATEMENTS[active.title],
            reporting_date=result.reporting_date or result.title_reporting_date,
            table_width=statement_width,
        ))
    bank_report = any("宁波银行" in line for _, line in lines)
    bank_statement_title = active.title in {
        "合并利润表", "利润表", "合并现金流量表",
        "合并及银行资产负债表", "合并及银行现金流量表",
    }
    if bank_report and bank_statement_title and not region_table_data:
        active.rows.extend(_bank_statement_text_rows(lines, top, bottom))
    active.rows = _combine_continuation_rows(active.rows, STATEMENTS[active.title])
    return None if ending is not None else active


def _statement_title_priority(title: str) -> int:
    """Rank specific consolidated statement titles above generic captions."""
    if title.startswith(("合并及", "合共及")):
        return 1
    if "合并" in title or title.startswith("合共"):
        return 2
    return 0


def _start_statement(result: ReportExtraction, active: Statement | None, title: str | None) -> Statement | None:
    if title not in STATEMENTS:
        return None
    name = STATEMENTS[title]
    existing = getattr(result, name)
    if existing is None:
        statement = Statement(title)
        setattr(result, name, statement)
        return statement
    if active is existing and existing.title == title:
        return active
    if _statement_title_priority(title) > _statement_title_priority(existing.title):
        # A generic statement caption can occur in an earlier note table.
        # If the actual consolidated statement appears later, discard that
        # earlier capture and use the consolidated table and its date instead.
        statement = Statement(title)
        setattr(result, name, statement)
        if name == "balance_sheet":
            result.balance_sheet_reporting_date = ""
            result.balance_sheet_table_reporting_date = ""
        return statement
    return None


def extract_report(pdf_path: str | Path) -> ReportExtraction:
    """Extract the first set of consolidated statements, including continuations."""
    path = Path(pdf_path).resolve()
    result = ReportExtraction(pdf_file=str(path), pdf_hash=_read_pdf_hash(path))
    active: Statement | None = None
    with pymupdf.open(path) as document:
        next_page_lines = None
        for page_number, page in enumerate(document, 1):
            if page_number <= 3 and not result.title_reporting_date:
                result.title_reporting_date = match_title_reporting_date(page.get_text(sort=True)) or ""
            lines = next_page_lines if next_page_lines is not None else page_text_lines(page)
            next_page_lines = None
            if not result.stock_code:
                for text in page.get_text(sort=True).splitlines():
                    result.stock_code = match_stock_code(text) or ""
                    if result.stock_code:
                        break
            boundaries, next_page_lines = _find_page_boundaries(
                document, page_number, lines, result, next_page_lines)
            top = 0.0
            for bbox, title in boundaries:
                active = _collect_statement_region(page, page_number, lines, active, result, top, bbox[1])
                active = _start_statement(result, active, title)
                if active is not None and not active.text:
                    heading_text = next((text for line_bbox, text in lines if line_bbox == bbox), "")
                    heading_dates = match_reporting_dates(heading_text)
                    if heading_dates:
                        # The region below starts after this heading. Retain
                        # its explicit date before reading split table headers.
                        active.text = heading_text + "\n"
                        if STATEMENTS[active.title] == "balance_sheet":
                            result.balance_sheet_reporting_date = heading_dates[0]
                top = bbox[3]
            active = _collect_statement_region(page, page_number, lines, active, result, top, page.rect.height)
    manual_continuation = MANUAL_BALANCE_SHEET_CONTINUATIONS.get(result.pdf_hash)
    if manual_continuation:
        page_number, rows = manual_continuation
        statement = result.balance_sheet
        asset_total = next((row for row in statement.rows
                            if row and normalize_label(row[0]) == "资产总计"), None) if statement else None
        if (statement is not None and statement.title == "合并资产负债表"
                and asset_total is not None
                and len(asset_total) >= 4
                and asset_total[2:4] == ["92,834,033,445.75", "111,800,411,297.81"]):
            statement.rows.extend([row[:] for row in rows])
            statement.pages = sorted({page for page in statement.pages
                                      if page < page_number} | {page_number})
            statement.source_rows.extend(
                {"page_number": page_number, "bbox": None, "cells": row[:],
                 "extraction_method": "manual_visual_transcription"}
                for row in rows
            )
            result.warnings.append(
                f"page {page_number}: manually transcribed scanned continuation "
                "of the consolidated balance sheet; company-only statement excluded"
            )
        else:
            result.warnings.append(
                f"page {page_number}: scanned balance-sheet continuation override "
                "did not match expected consolidated asset total"
            )
    manual_transcription = MANUAL_BALANCE_SHEET_TRANSCRIPTIONS.get(result.pdf_hash)
    if manual_transcription:
        first_page, last_page, rows = manual_transcription
        statement = result.balance_sheet
        if statement is not None and statement.title == "合并资产负债表":
            statement.rows = [row[:] for row in rows]
            statement.pages = list(range(first_page, last_page + 1))
            statement.source_rows = [
                source_row for source_row in statement.source_rows
                if source_row.get("page_number") not in range(first_page, last_page + 1)
            ]
            statement.source_rows.extend(
                {"page_number": page_number, "bbox": None, "cells": row[:],
                 "extraction_method": "manual_visual_transcription"}
                for page_number, row in zip(
                    [first_page] * 13 + [first_page + 1] * 13
                    + [first_page + 2] * 12 + [first_page + 3] * 9
                    + [last_page] * 11,
                    rows,
                )
            )
            if not statement.text or not AMOUNT_UNIT_PATTERN.search(statement.text):
                statement.text = (
                    "合并资产负债表\n2025年12月31日\n"
                    "2024年12月31日（已重述）\n（金额单位：人民币百万元）"
                )
            result.warnings.append(
                f"pages {first_page}-{last_page}: balance sheet rows manually "
                "transcribed from the consolidated report; 2024 comparative is restated"
            )
        else:
            result.warnings.append(
                f"pages {first_page}-{last_page}: manual balance-sheet transcription "
                "was not applied because the consolidated statement title was not detected"
            )
    for statement_name, transcriptions, expected_title in (
        ("income_statement", MANUAL_INCOME_STATEMENT_TRANSCRIPTIONS, "合并利润表"),
        ("cash_flow_statement", MANUAL_CASH_FLOW_STATEMENT_TRANSCRIPTIONS, "合并现金流量表"),
    ):
        manual_rows = transcriptions.get(result.pdf_hash)
        if not manual_rows:
            continue
        first_page, last_page, page_row_counts, rows = manual_rows
        page_numbers = [
            page_number
            for page_number, count in zip(range(first_page, last_page + 1), page_row_counts)
            for _ in range(count)
        ]
        statement = getattr(result, statement_name)
        if statement is not None and statement.title == expected_title and len(page_numbers) == len(rows):
            statement.rows = [row[:] for row in rows]
            statement.pages = list(range(first_page, last_page + 1))
            statement.source_rows = [
                source_row for source_row in statement.source_rows
                if source_row.get("page_number") not in range(first_page, last_page + 1)
            ]
            statement.source_rows.extend(
                {"page_number": page_number, "bbox": None, "cells": row[:],
                 "extraction_method": "manual_visual_transcription"}
                for page_number, row in zip(page_numbers, rows)
            )
            if not statement.text or not AMOUNT_UNIT_PATTERN.search(statement.text):
                statement.text = (
                    f"{expected_title}\n2025年度\n2024年度（已重述）\n"
                    "（金额单位：人民币百万元）"
                )
            result.warnings.append(
                f"pages {first_page}-{last_page}: {expected_title} rows manually "
                "transcribed from the consolidated report; parent-company statement excluded"
            )
        else:
            result.warnings.append(
                f"pages {first_page}-{last_page}: manual {statement_name} transcription "
                "was not applied because its expected title or row/page count did not match"
            )
    # Some reports omit the currency unit from the income statement or cash
    # flow statement even though it is stated on the balance sheet. Inherit
    # it only when that statement has no unit of its own.
    balance_sheet = result.balance_sheet
    balance_sheet_unit = (
        AMOUNT_UNIT_PATTERN.search(balance_sheet.text)
        if balance_sheet is not None else None
    )
    if balance_sheet_unit:
        for statement_name in ("income_statement", "cash_flow_statement"):
            statement = getattr(result, statement_name)
            if statement is not None and not AMOUNT_UNIT_PATTERN.search(statement.text):
                statement.text += "\n" + balance_sheet_unit.group(0)
    _reconcile_income_tax_benefit(result.income_statement)
    result.balance_sheet_reporting_date = (
        result.balance_sheet_table_reporting_date or result.balance_sheet_reporting_date
    )
    result.reporting_date = result.balance_sheet_reporting_date or result.title_reporting_date
    if result.balance_sheet_reporting_date and result.title_reporting_date:
        result.reporting_dates_match = result.balance_sheet_reporting_date == result.title_reporting_date
    override = REPORTING_DATE_OVERRIDES.get(result.pdf_hash)
    if override:
        result.reporting_date = override
        result.balance_sheet_reporting_date = override
        result.reporting_dates_match = (
            result.title_reporting_date == override if result.title_reporting_date else None
        )
        result.warnings.append(
            f"reporting_date overridden to {override} for known incorrect PDF date"
        )
    if not result.stock_code:
        for component in reversed(path.parts):
            code = re.search(r"(?<!\d)((?:00|60|30|68)\d{4})(?!\d)", component)
            if code:
                result.stock_code = code.group(1)
                break
    stock_code_override = STOCK_CODE_OVERRIDES.get(result.pdf_hash)
    if stock_code_override:
        result.stock_code = stock_code_override
        result.warnings.append(
            f"stock_code overridden to {stock_code_override} for known incorrect PDF code"
        )
    return result


def compare_metadata(registered: dict, extracted: ReportExtraction) -> list[str]:
    """Return metadata conflicts, using a registered date if the PDF omits it."""
    mismatches = []
    for field in ("stock_code", "reporting_date"):
        registered_value = registered.get(field)
        if not registered_value:
            continue
        registered_text = registered_value.isoformat() if hasattr(registered_value, "isoformat") else str(registered_value)
        extracted_text = getattr(extracted, field)
        if field == "reporting_date" and not extracted_text:
            setattr(extracted, field, registered_text)
            warning = f"reporting_date unavailable in PDF; using database value {registered_text}"
            extracted.warnings.append(warning)
            continue
        if registered_text != extracted_text:
            mismatches.append(f"{field}: database={registered_text!r}, PDF={extracted_text!r}")
    return mismatches


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", "-o", type=Path,
                        help="Write JSON and Markdown; preserve relative folders for multiple PDFs")
    parser.add_argument("--hash", dest="pdf_hash",
                        help="Extract one registered PDF by its hash, regardless of current stage")
    parser.add_argument("--stock_code", help="Extract only reports for this stock code")
    parser.add_argument("--retry", action="store_true",
                        help="Retry reports currently at the ExtractErr stage")
    return parser.parse_args()


def _load_reports(storage: LineItemStorage, pdf_hash: str | None,
                  stock_code: str | None, retry: bool = False) -> list[dict]:
    if pdf_hash:
        report = storage.get_report_by_hash(pdf_hash)
        return [report] if report and (not stock_code or report.get("stock_code") == stock_code) else []
    if retry:
        return storage.get_reports_at_FileOK(stock_code=stock_code, retry=True)
    return (storage.get_reports_at_FileOK(stock_code=stock_code)
            if stock_code else storage.get_reports_at_FileOK())


def _reports_root(reports: list[dict]) -> Path:
    paths = [Path(report["local_path"]).resolve() for report in reports if report["local_path"]]
    return Path(os.path.commonpath([path.parent for path in paths])) if paths else Path.cwd()


def _write_extraction_outputs(output_dir: Path, path: Path, root: Path,
                              payload: str, markdown: dict[str, str | None]) -> Path:
    destination = output_dir / path.relative_to(root).with_suffix("")
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "extraction_report.json").write_text(payload + "\n", encoding="utf-8")
    for name in STATEMENT_FIELDS:
        if markdown[name] is not None:
            (destination / f"{name}.md").write_text(markdown[name], encoding="utf-8")
    return destination


def _print_extraction_summary(result: ReportExtraction) -> None:
    for label, name in zip(("BS", "IS", "CF"), STATEMENT_FIELDS):
        statement = getattr(result, name)
        if statement is None:
            print(f"\t{label} not extracted")
        else:
            print(f"\t{label} {statement.title}\t@ {statement.pages}")


def     _extract_one_report(storage: LineItemStorage, report: dict, output_dir: Path | None, root: Path) -> None:
    pdf_hash = report["pdf_hash"]
    path_value = report["local_path"]
    if not path_value:
        raise ValueError(f"Report {pdf_hash} has no local PDF path")
    path = Path(path_value).resolve()
    print(f"Extracting {path}({pdf_hash})")
    result = extract_report(path)
    if result.pdf_hash != pdf_hash:
        raise ValueError(f"PDF hash mismatch: expected {pdf_hash}, got {result.pdf_hash}")
    mismatches = compare_metadata(report, result)
    for warning in result.warnings:
        print(f"Warning: {path}: {warning}", flush=True)
    if mismatches:
        raise ValueError(f"PDF metadata mismatch: {'; '.join(mismatches)}")
    payload = json.dumps(asdict(result), ensure_ascii=False, indent=2)
    markdown = {
        name: statement.markdown() if (statement := getattr(result, name)) is not None else None
        for name in STATEMENT_FIELDS
    }
    destination = _write_extraction_outputs(output_dir, path, root, payload, markdown) if output_dir else None
    storage.store_extracted_report(
        pdf_hash, payload, markdown["balance_sheet"], markdown["income_statement"],
        markdown["cash_flow_statement"], local_path=result.pdf_file,
        stock_code=result.stock_code, reporting_date=result.reporting_date,
    )
    duplicate_groups = (
        storage.find_duplicate_date_reports(result.stock_code)
        if result.stock_code and result.reporting_date else []
    )
    if not isinstance(duplicate_groups, list):
        duplicate_groups = []
    conflict = next((group for group in duplicate_groups if pdf_hash in group["pdf_hashes"]), None)
    if conflict:
        involved = ", ".join(
            f"{path or duplicate_hash} ({duplicate_hash})"
            for path, duplicate_hash in zip(conflict["local_paths"], conflict["pdf_hashes"])
        )
        raise DuplicateDateError(
            f"Duplicate stock_code/reporting_date {result.stock_code}/"
            f"{result.reporting_date}: {involved}"
        )
    warm_statement_previews(result)
    missing = [name for name, text in markdown.items() if not text or not text.strip()]
    if missing:
        raise ValueError(f"Empty extracted statements: {', '.join(missing)}")
    if destination:
        print(destination)
    _print_extraction_summary(result)


def _mark_extraction_error(storage: LineItemStorage, pdf_hash: str, path: object) -> None:
    # A failed database write must not poison the next report's transaction.
    storage.close()
    if not storage.database_url:
        return
    try:
        storage.update_report_digestion_stage(pdf_hash, "ExtractErr")
    except Exception as stage_error:
        print(f"{path}: unable to save ExtractErr: {stage_error}", file=sys.stderr)
        storage.close()


def main() -> int:
    args = _parse_args()
    failed = False
    succeeded = 0
    failures = 0
    with LineItemStorage() as storage:
        if not storage.database_url:
            print("DATABASE_URL is not configured", file=sys.stderr)
            return 1
        try:
            reports = _load_reports(storage, args.pdf_hash, args.stock_code, args.retry)
        except Exception as error:
            print(f"Unable to load reports: {error}", file=sys.stderr)
            return 1
        if not reports:
            if args.pdf_hash:
                print(f"No report found for hash {args.pdf_hash}.", file=sys.stderr)
                return 1
            stage = "ExtractErr" if args.retry else "FileOK"
            print(f"No reports at {stage} stage.")
            return 0
        root = _reports_root(reports)
        for report in reports:
            pdf_hash = report["pdf_hash"]
            path = report["local_path"]
            try:
                print(f"{pdf_hash}: Markdown source: {markdown_source(report)}", flush=True)
                if has_exported_markdown(report):
                    storage.update_report_digestion_stage(pdf_hash, "ExtractOK")
                    print(f"{pdf_hash}: exported Markdown found; skipping extraction and setting ExtractOK",
                          flush=True)
                    succeeded += 1
                    continue
                _extract_one_report(storage, report, args.output_dir, root)
                succeeded += 1
            except Exception as error:
                failed = True
                failures += 1
                print(f"{path}: {error}", file=sys.stderr)
                if not isinstance(error, DuplicateDateError):
                    _mark_extraction_error(storage, pdf_hash, path)
    print(f"Summary: {succeeded} succeeded, {failures} failed", flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
