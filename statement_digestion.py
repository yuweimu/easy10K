"""Shared parsing, signed accounting equations, and CLI for statement digestion."""

from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
import re

from digest_bs import check_report_metadata, clean_cell, parse_amount, select_amount_column
from digest_cli import print_equation, run_digest_cli
from item_ids import (
    ASSET_DISPOSAL_INCOME_ID, ASSET_IMPAIRMENT_LOSS_ID, CREDIT_IMPAIRMENT_ID,
    FAIR_VALUE_CHANGE_ID, INVESTMENT_INCOME_ID, OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
    OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID, OTHER_COMPREHENSIVE_INCOME_ID,
    OTHER_COMPREHENSIVE_INCOME_NONCONTROLLING_ID, OTHER_COMPREHENSIVE_TOTAL_ID,
    NONRECLASSIFIABLE_OCI_TAX_EFFECT_ID,
    NONRECLASSIFIABLE_OCI_FAIR_VALUE_ID, RECLASSIFIABLE_OCI_FAIR_VALUE_ID,
    NET_PROFIT_OWNERSHIP_CURRENT_ID, OPERATING_COST_ID,
    COMPREHENSIVE_INCOME_OWNERS_ID, COMPREHENSIVE_INCOME_NONCONTROLLING_ID,
    INTEREST_INCOME_ID, FINANCE_INCOME_ID,
    FINANCE_INCOME_DETAIL_ID, ASSET_DISPOSAL_LOSS_ID,
    OTHER_OPERATING_INCOME_ID,
    EPS_ID, EPS_DILUTED_ID, PER_SHARE_ITEMS_ID,
    OPERATING_REVENUE_ID, COMPREHENSIVE_INCOME_ID, OPERATING_PROFIT_ID,
    OPERATING_REVENUE_DETAIL_ID, CASH_FLOW_NET_PARENTS, CLOSING_CASH_ID,
    INVESTING_CASH_FLOW_ID, FINANCING_CASH_FLOW_ID, OPENING_CASH_ID,
    NET_CASH_INCREASE_ID, NET_PROFIT_OPERATIONS_ID, NET_PROFIT_OWNERSHIP_ID,
)
from line_item_chart import CASH_RECEIPT_PATTERNS, LineItem, LineItemChart
from line_item_storage import LineItemStorage
from statement_parsing import split_cells
from statement_tolerance import subtotal_tolerance


@dataclass
class ParsedStatement:
    amounts: dict[int, Decimal | None] = field(default_factory=dict)
    labels: dict[int, str] = field(default_factory=dict)
    fuzzy_rows: dict[int, dict] = field(default_factory=dict)
    ambiguous_rows: dict[int, int] = field(default_factory=dict)
    shifted_items: set[int] = field(default_factory=set)
    derived_items: set[int] = field(default_factory=set)
    signs: dict[int, int] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    unmapped_rows: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class Equation:
    name: str
    target: int
    terms: tuple[tuple[int, int], ...]
    required_terms: tuple[int, ...] = ()


def normalize_label(text):
    label = clean_cell(re.sub(r"【[^】]*(?:】|$)", "", text)).replace("(", "（").replace(")", "）")
    # OCR often confuses the uncommon character 臵 with 置 in 处置.
    label = label.replace("处臵", "处置")
    label = re.sub(r"^[☆★]+", "", label)
    label = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.．]|[（(][一二三四五六七八九十\d]+[）)])", "", label)
    # Some PDF table extractors retain the punctuation from a numbered row
    # while dropping its numeral (for example ``.持续经营净利润``).
    label = re.sub(r"^[=.．、]+", "", label)
    label = re.sub(r"^(?:其中|加|减)[：:]", "", label)
    label = re.sub(r"（减少）", "", label)
    label = re.sub(r"（[^）]*(?:净亏损|亏损总额|亏损|损失)[^）]*）$", "", label)
    label = re.sub(r"（[^）]*(?:净亏损|亏损总额|亏损|损失)[^）]*$", "", label)
    label = re.sub(r"[/／]?[（(](?:亏|损)$", "", label)
    label = re.sub(r"[/／]+$", "", label)
    label = re.sub(r"[/／]+(?=额)", "", label)
    label = re.sub(r"（损失）[/／]收益$", "收益", label)
    label = re.sub(r"（(?:人民币)?元(?:[/／╱]股)?）", "", label)
    label = re.sub(r"(现金流入小计|现金流出小计).*$", r"\1", label)
    label = (label.replace("其它", "其他").replace("国定资产", "固定资产")
             .replace("设定收益计划", "设定受益计划")
             .replace("其他综合亏损", "其他综合收益的税后净额")
             .replace("其他综合（亏损）/收益", "其他综合收益")
             .replace("其他综合（亏损）／收益", "其他综合收益"))
    label = re.sub(r"归属于母公司股东的其他综合收益(?:的税后净额)?",
                   "归属母公司所有者的其他综合收益的税后净额", label)
    synonyms = {
        "其他": ["其它", "其他的", "其它的"],
        "支付的": ["所支付的", "而支付的"],
        "收到的": ["所收到的", "而收回的", "而收到的"],
        "经营单位": ["营业单位"],
        "购买子公司": ["取得子公司"],
        "与投资活动有关的": ["与投资有关的"],
    }
    for canonical, variants in synonyms.items():
        for variant in variants:
            label = label.replace(variant, canonical)

    return label.rstrip("：:")


# Exact-source treatment of separately disclosed deposit cash flows. Keep the
# report's rows intact and aggregate only these verified components for digestion.
SOURCE_CASH_FLOW_ROWS = {
    "3973ff210ca6ac009b3df710f5b89afd": {
        "收到已到期于金融机构的定期存款": 820109,
        "收回于金融机构的限制用途资金的净额": 820109,
        "存放于金融机构的定期存款": 820209,
        "存放于金融机构的限制用途资金的净额": 820209,
    },
}


def parse_statement(markdown, chart, statement, reporting_date=None, *, pdf_hash=None):
    state = ParsedStatement()
    cash_receipt_labels = {item_id: set() for item_id in CASH_RECEIPT_PATTERNS}
    allowed = lambda item_id: (int(str(OPERATING_REVENUE_ID)[:2])
                               <= int(str(item_id)[:2]) <= int(str(PER_SHARE_ITEMS_ID)[:2])
                               if statement == "income_statement" else
                               int(str(CASH_FLOW_NET_PARENTS[0])[:2])
                               <= int(str(item_id)[:2]) <= int(str(CLOSING_CASH_ID)[:2]))
    names = {name: item for name, item in chart.items.items() if allowed(item.item_id)}

    def find_item(label, fuzzy=True):
        normalized_label = normalize_label(label)
        source_rows = SOURCE_CASH_FLOW_ROWS.get(pdf_hash, {}) if statement == "cash_flow_statement" else {}
        if normalized_label in source_rows:
            return chart._items_by_id.get(source_rows[normalized_label]), False, None
        matching_label = re.sub(r"（损失）[/／]转回$", "损失", normalized_label)
        if (statement == "income_statement" and re.fullmatch(
                r"(?:分类为)?以公允价值计量且其变动计入其他综合收益的金融资产公允价值变动(?:损益)?",
                matching_label)):
            # The generic FVOCI caption appears in either OCI group. It can
            # also be disclosed separately from other debt investments, so
            # retain its own reclassifiable component when that is its section.
            item_id = {
                OTHER_COMPREHENSIVE_GROUP_CURRENT_ID: NONRECLASSIFIABLE_OCI_FAIR_VALUE_ID,
                OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID: RECLASSIFIABLE_OCI_FAIR_VALUE_ID,
            }.get(oci_group)
            return chart._items_by_id.get(item_id), False, None
        if statement == "cash_flow_statement":
            for item_id, pattern in CASH_RECEIPT_PATTERNS.items():
                if pattern.fullmatch(matching_label):
                    item = chart._items_by_id.get(item_id)
                    if item is not None:
                        return item, False, 1.0
        # Tax effects and generic reclassifiable FVOCI disclosures require
        # their OCI parent on every matching path, including fuzzy matching.
        eligible_names = [(name, item) for name, item in names.items()
                          if (item.item_id != NONRECLASSIFIABLE_OCI_TAX_EFFECT_ID
                              or oci_group == OTHER_COMPREHENSIVE_GROUP_CURRENT_ID)
                          and (item.item_id != RECLASSIFIABLE_OCI_FAIR_VALUE_ID
                               or oci_group == OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID)]
        item = next((item for name, item in eligible_names
                     if normalize_label(name) == matching_label), None)
        if item is not None:
            return item, False, 1.0
        if item is None and len(label) >= 8:
            item = next((item for name, item in eligible_names
                         if normalize_label(name).startswith(matching_label)), None)
        if item is not None:
            return item, False, 1.0
        if fuzzy and len(matching_label) >= 4:
            scores = {}
            candidates = list(eligible_names)
            candidates.extend(
                (alias, chart._items_by_id[item_id])
                for alias, item_id in aliases.items()
                if item_id in chart._items_by_id and allowed(item_id)
            )
            for name, candidate in candidates:
                normalized_name = normalize_label(name)
                if len(normalized_name) < 4:
                    continue
                score = SequenceMatcher(None, matching_label, normalized_name).ratio()
                previous = scores.get(candidate.item_id)
                if previous is None or score > previous[0]:
                    scores[candidate.item_id] = (score, candidate)
            ranked = sorted(scores.values(), key=lambda match: match[0], reverse=True)
            if (ranked and ranked[0][0] >= 0.70
                    and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.12)):
                return ranked[0][1], True, ranked[0][0]
        return None, False, None

    aliases = {"归属于母公司所有者的净利润": NET_PROFIT_OWNERSHIP_CURRENT_ID,
               "营业税金及附加": 4217,
               "财务净收益": 4225,
               "提取保险责任合同准备金净额": 4211,
               "归属于母公司所有者的其他综合收益的税后净额": OTHER_COMPREHENSIVE_INCOME_ID,
               "归属于母公司股东的其他综合收益的税后净额": OTHER_COMPREHENSIVE_INCOME_ID,
               "归属母公司股东的其他综合收益的税后净额": OTHER_COMPREHENSIVE_INCOME_ID,
               "归属于母公司股东的综合收益总额": COMPREHENSIVE_INCOME_OWNERS_ID,
               "重新计算设定受益计划的变动额": 57010101,
               "现金流量套期有效部分": 57010309,
               "套期成本-远期要素": 57010313,
               # This shorter income-statement heading is also an equity
               # label (311005) in the balance-sheet chart.
               "其他综合收益": OTHER_COMPREHENSIVE_TOTAL_ID,
               "其他综合收益的税后净额小计": OTHER_COMPREHENSIVE_TOTAL_ID,
               "资产处置（损失）/收益": ASSET_DISPOSAL_INCOME_ID,
               "对联营及合营公司投资收益": 4401,
               "以摊余成本计量的金融资产终止确认产生的收益": 4403,
               "公允价值变动损益": FAIR_VALUE_CHANGE_ID,
               "信用减值转回": CREDIT_IMPAIRMENT_ID,
               # Reversal of asset impairment is reported in the same
               # operating-profit adjustment row as asset impairment loss.
               "资产减值转回": 49,
               "投资活动使用的现金流量净额": INVESTING_CASH_FLOW_ID,
               "经营活动产生/（使用）的现金流量净额": 81,
               "经营活动产生/使用的现金流量净额": 81,
               "经营活动产生（使用）的现金流量净额": 81,
               "投资活动产生/（使用）的现金流量净额": INVESTING_CASH_FLOW_ID,
               "投资活动产生/使用的现金流量净额": INVESTING_CASH_FLOW_ID,
               "投资活动产生（使用）的现金流量净额": INVESTING_CASH_FLOW_ID,
               "筹资活动（使用）/产生的现金流量净额": FINANCING_CASH_FLOW_ID,
               "筹资活动产生/（使用）的现金流量净额": FINANCING_CASH_FLOW_ID,
               "筹资活动产生/(使用)的现金流量净额": FINANCING_CASH_FLOW_ID,
               "筹资活动使用的现金流量净额": FINANCING_CASH_FLOW_ID,
               "筹资活动使用现金流量净额": FINANCING_CASH_FLOW_ID,
               "收到已到期于金融机构的定期存款": 820109,
               "存放于金融机构的定期存款": 820209,
               "存放于金融机构的限制用途资金的净额": 820209,
               "黄金租赁业务收到的现金": 830106,
               "收回投资所收到的现金": 820101,
               "取得投资收益所收到的现金": 820103,
               "处置固定资产、无形资产和其他长期资产收到的现金净额": 820105,
               "处置固定资产、无形资产和其他长期资产而收回的现金净额": 820105,
               "取得子公司及其他经营单位收到的现金净额": 820107,
               "取得子公司及其他营业单位收到的现金净额": 820107,
               "处置子公司及其他经营单位收到的现金净额": 820107,
               "购买子公司收到的现金净额": 820107,
               "非同一控制下企业合并收到的现金": 820107,
               "收到的其他与投资有关的现金": 820109,
               "收到的其他与投资活动有关的现金": 820109,
               # This report concatenates the tail of the preceding
               # subsidiary-acquisition label with the current cash-receipt
               # label; the amount belongs to 820109.
               "购买子公司收到的现金收到其他与投资活动有关的现金": 820109,
               "投资所支付的现金": 820203,
               "取得子公司及其他经营单位支付的现金": 820207,
               "取得子公司及其他经营单位支付的现金净额": 820207,
               "取得子公司及其他营业单位支付的现金净额": 820207,
               "处置子公司及其他经营单位支付的现金净额": 820207,
               "支付的其他与投资活动有关的现金": 820209,
               "收到的其他与经营活动有关现金": 810125,
               "收到的其他与经营活动有关的现金": 810125,
               "收到的政府补助": 810135,
               "支付的其他与经营活动有关现金": 810219,
               "支付的其他与经营活动有关的现金": 810219,
               "支付的其它与经营活动有关现金": 810219,
               "吸收投资所收到的现金": 830101,
               "借款所收到的现金": 830103,
               "收到的其他与筹资活动有关的现金": 830105,
               "偿还债务所支付的现金": 830201,
               "偿付利息支付的现金": 830203,
               "分配股利、利润和偿付利息所支付的现金": 830203,
               "支付的其他与筹资活动有关的现金": 830205,
               "发行债券和短期融资券收到的现金": 830104,
               "发行债券所收到的现金": 830104,
               "发行可续期债收到的现金": 830104,
               "发行短期融资券收到的现金": 830104,
               "发行可转换债券收到的现金": 830104,
               "收到再保险业务现金净额": 810111,
               "偿还债券支付的现金": 830210,
               "偿还超短期融资券支付的现金": 830210,
               "偿还黄金租赁业务支付的现金": 830208,
               "偿还债券和超短期融资券支付的现金": 830210,
               "年初现金及现金等价物余额": OPENING_CASH_ID,
               "年末现金及现金等价物余额": CLOSING_CASH_ID,
               "现金及现金等价物净/增加额": NET_CASH_INCREASE_ID,
               "现金及现金等价物净减少额": NET_CASH_INCREASE_ID,
               "投资损失": INVESTMENT_INCOME_ID, "公允价值变动损失": FAIR_VALUE_CHANGE_ID,
               "资产处置损失": ASSET_DISPOSAL_INCOME_ID}
    amount_column, finance_details, oci_group = 1, False, None
    in_operating_costs = False
    in_comprehensive_income_section = False
    previous_label = previous_full_name = ""
    pending_label = ""
    pending_amount_cells = None
    table_width = None
    in_cash_reconciliation = False
    in_cash_reconciliation_totals = False
    in_operating_cash_outflows = False
    in_investing_cash_flow_section = False
    in_financing_cash_flow_section = False
    third_quarter_report = (
        statement == "income_statement"
        and str(reporting_date or "").endswith("-09-30")
    )
    bank_income_statement = (
        statement == "income_statement"
        and "利息净收入" in clean_cell(markdown)
        and "手续费及佣金净收入" in clean_cell(markdown)
    )
    bank_cash_flow_statement = (
        statement == "cash_flow_statement"
        and any(label in clean_cell(markdown) for label in (
            "客户存款和同业存放款项净增加额",
            "发放贷款及垫款净增加额",
            "发放贷款和垫款净增加额",
            "存放中央银行款项净增加额",
            "吸收存款和同业存放款项净减少额",
        ))
    )

    def statement_amount_column(cells):
        return select_amount_column(cells, amount_column)

    def statement_amount_text(cells, column, label):
        text = cells[column]
        if (statement == "cash_flow_statement"
                and label in ("筹资活动现金流入小计", "筹资活动现金流出小计")):
            number = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
            match = re.fullmatch(rf"\s*({number})\s{{2,}}({number})\s*", text)
            if match:
                return match.group(1)
        return text

    def dynamic_other_item(parent_id):
        """Resolve the context-specific ``其他`` child for a statement parent."""
        item_id = parent_id * 100 + 99
        item = chart._items_by_id.get(item_id)
        if item is None:
            item = LineItem("其他", item_id, "Other")
            chart._items_by_id[item_id] = item
        # The display name is shared by several IDs. Keep label resolution
        # anchored to the current OCI parent rather than a global name lookup.
        chart.items.setdefault("其他", item)
        chart.item_ids.setdefault("其他", item_id)
        return item_id

    lines = markdown.splitlines()

    def continues_after_project_header(line_index, label):
        """Check whether a label fragment resumes after a repeated 项目 header."""
        header_index = line_index + 1
        while header_index < len(lines):
            candidate = lines[header_index]
            if not candidate.strip().startswith("|"):
                header_index += 1
                continue
            header_cells = split_cells(candidate)
            if header_cells and normalize_label(header_cells[0]) == "项目":
                break
            return False
        else:
            return False

        continuation_index = header_index + 1
        while continuation_index < len(lines):
            candidate = lines[continuation_index]
            if not candidate.strip().startswith("|"):
                continuation_index += 1
                continue
            continuation_cells = split_cells(candidate)
            if not continuation_cells:
                continuation_index += 1
                continue
            if all(re.fullmatch(r":?-{3,}:?", clean_cell(cell))
                   for cell in continuation_cells if clean_cell(cell)):
                continuation_index += 1
                continue
            continuation = normalize_label(continuation_cells[0])
            return any(
                normalize_label(name) == label + continuation
                for name in names
            )
        return False

    def continues_in_next_row(line_index, label):
        """Check whether a valued label fragment completes on the next row."""
        for candidate in lines[line_index + 1:]:
            if not candidate.strip().startswith("|"):
                continue
            continuation_cells = split_cells(candidate)
            if not continuation_cells:
                continue
            continuation = normalize_label(continuation_cells[0])
            if not continuation or continuation in ("项目", "科目"):
                continue
            if any(clean_cell(cell) for cell in continuation_cells[1:]):
                return False
            combined = label + continuation
            return any(normalize_label(name) == combined for name in names) or any(
                normalize_label(alias) == combined for alias in aliases
            )
        return False

    for index, line in enumerate(lines):
        number = index + 1
        if not line.strip().startswith("|"):
            continue
        cells = split_cells(line)
        if len(cells) < 2:
            continue
        if (statement in {"income_statement", "cash_flow_statement"} and len(cells) > 1
                and not any(clean_cell(cell) for cell in cells[1:])):
            packed_cell = cells[0].strip()
            if re.match(r"^项目\s*20\d{2}\s*年", packed_cell):
                # Some PDF-to-Markdown output collapses the header and each
                # data row into the first cell while leaving the other cells
                # empty. The first packed value is the current reporting
                # period; recognize the same layout in income and cash-flow
                # statements.
                amount_column = 1
                table_width = len(cells)
                continue
            packed_amount = re.compile(
                r"(?<!\S)(\(?[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)"
                r"(?:\.\d+)?\)?|[—–−-])(?=\s|$)"
            )
            matches = list(packed_amount.finditer(packed_cell))
            if matches and not packed_cell[matches[-1].end():].strip():
                value_matches = matches[-2:]
                label_part = packed_cell[:value_matches[0].start()].rstrip()
                if label_part:
                    packed_values = [match.group(1) for match in value_matches]
                    cells = [label_part, *packed_values]
                    amount_column = 1
        # Some statement Markdown starts at its first data row and has no
        # repeated ``项目`` header.  September income statements with five
        # columns still use the year-to-date column (index 3) in that layout.
        if third_quarter_report and len(cells) == 5:
            amount_column = 3
        raw = clean_cell(cells[0])
        label = normalize_label(cells[0])
        blank_first_cell_header = (
            not label and len(cells) >= 4
            and re.search(r"附注|注释|行次|^注$", clean_cell(cells[1]))
            and any(re.search(r"20\d{2}|期末|期初|上年年末", clean_cell(cell))
                    for cell in cells[2:])
        )
        # A repeated 项目 caption can split a wrapped item name. Skip the
        # caption while keeping the fragment and its amounts for the next row.
        if label in ("项目", "科目") or blank_first_cell_header:
            if not (pending_label and label == "项目"):
                pending_label = ""
                pending_amount_cells = None
            table_width = len(cells)
            has_note_column = re.search(r"附注|注释|行次|^注$", clean_cell(cells[1]))
            has_blank_note_placeholder = (statement in {"income_statement", "cash_flow_statement"}
                                           and len(cells) == 4
                                           and not clean_cell(cells[1]))
            amount_column = (
                3 if third_quarter_report and len(cells) == 5 else
                2 if has_note_column or has_blank_note_placeholder else 1
            )
            continue
        # Preserve a pending wrapped label across the Markdown separator row.
        if not label or re.fullmatch(r"[:\-]+", label):
            continue
        if pending_label:
            if (pending_amount_cells is not None
                    and not any(clean_cell(cell) for cell in cells[1:])):
                cells = [cells[0], *pending_amount_cells]
            label = normalize_label(pending_label + label)
            raw = pending_label + raw
            pending_label = ""
            pending_amount_cells = None

        if statement == "cash_flow_statement":
            if "投资活动产生的现金流量" in label:
                in_investing_cash_flow_section = True
            elif any(section in label for section in (
                    "经营活动产生的现金流量", "筹资活动产生的现金流量",
                    "汇率变动对现金及现金等价物的影响")):
                in_investing_cash_flow_section = False
            if "筹资活动产生的现金流量" in label:
                in_financing_cash_flow_section = True
            elif any(section in label for section in (
                    "经营活动产生的现金流量", "投资活动产生的现金流量",
                    "汇率变动对现金及现金等价物的影响")):
                in_financing_cash_flow_section = False

        if table_width is not None and len(cells) != table_width:
            # use strict check temperatorily. Disable it if too strict. 
            state.issues.append(
                f"Line {number}: expected {table_width} table columns, got {len(cells)}"
            )
            continue
        if not label or re.fullmatch(r"[:\-]+", label):
            continue
        if (label not in aliases
                and not any(normalize_label(name) == label for name in names)
                and continues_after_project_header(index, label)):
            pending_label = raw
            pending_amount_cells = cells[1:]
            continue
        # Some Markdown extractors wrap a label after its first fragment but
        # leave the amount on that first row. Join it to a following empty
        # continuation row before fuzzy matching, which could otherwise map a
        # short prefix to a different item (for example 归属于母公司所有).
        if (label not in aliases
                and not any(normalize_label(name) == label for name in names)
                and any(clean_cell(cell) for cell in cells[1:])
                and continues_in_next_row(index, label)):
            pending_label = raw
            pending_amount_cells = cells[1:]
            continue
        if statement == "income_statement" and label == "按所有权属分类":
            continue
        if (statement == "cash_flow_statement"
                and "将净利润调节为经营活动的现金流量" in label):
            in_cash_reconciliation = True
            in_cash_reconciliation_totals = False
            continue
        if (statement == "cash_flow_statement" and in_cash_reconciliation
                and "现金及现金等价物净增加情况" in label):
            in_cash_reconciliation_totals = True
            continue
        if statement == "cash_flow_statement" and in_cash_reconciliation:
            if not in_cash_reconciliation_totals:
                continue
            if not any(token in label for token in (
                    "期初现金及现金等价物余额",
                    "现金及现金等价物净增加",
                    "期末现金及现金等价物余额")):
                continue
        if (re.search(r"[/／]?[（(](?:亏|损)$", raw)
                and not any(clean_cell(cell) for cell in cells[1:])):
            pending_label = raw
            continue
        if (statement == "cash_flow_statement"
                and not any(clean_cell(cell) for cell in cells[1:])
                and any(normalize_label(alias).startswith(label)
                        and len(normalize_label(alias)) > len(label)
                        for alias in aliases)):
            pending_label = raw
            continue
        if (len(label) >= 8 and not label.endswith("产生的现金流量")
                and not any(clean_cell(cell) for cell in cells[1:])
                and label not in aliases
                and not any(normalize_label(name) == label for name in names)
                and any(normalize_label(name).startswith(label)
                        and len(normalize_label(name)) > len(label)
                        for name in names)):
            pending_label = raw
            continue
        if (statement == "cash_flow_statement"
                and not label.endswith("产生的现金流量")
                and not any(clean_cell(cell) for cell in cells[1:])
                and any(normalize_label(name).startswith(label)
                        and len(normalize_label(name)) > len(label)
                        for name in names)):
            pending_label = label
            continue
        # Section headings such as "投资活动产生的现金流量：" are prefixes
        # of the corresponding "...现金流量净额" item, but are not rows with
        # an amount. Do not let prefix matching turn their placeholder into 0.
        item, fuzzy_match, fuzzy_score = ((None, False, None)
                                          if label.endswith("产生的现金流量")
                                          else find_item(label, fuzzy=label not in aliases))
        item_id = item.item_id if item else aliases.get(label)
        if (statement == "cash_flow_statement"
                and "筹资活动" in label
                and "吸收投资收到的现金" in label):
            # A malformed Markdown row can concatenate the financing section
            # caption with its first cash inflow item.
            item_id = 830101
            in_financing_cash_flow_section = True
        if bank_income_statement and label in {
            # These brokerage commission lines are a breakdown of the
            # aggregated "手续费及佣金净收入" row, not additional revenue.
            "经纪业务手续费净收入",
            "投资银行业务手续费净收入",
            "资产管理业务手续费净收入",
        }:
            continue
        if statement == "cash_flow_statement":
            if item_id == 8101:
                in_operating_cash_outflows = True
            elif (item_id in (81, 8102) or in_investing_cash_flow_section
                  or in_financing_cash_flow_section):
                in_operating_cash_outflows = False
            if in_operating_cash_outflows and item_id == 810103:
                # Some reports retain a net-increase deposit caption in the
                # outflow section. Preserve its signed amount in that subtotal.
                item_id = 810221
        if (statement == "cash_flow_statement"
                and in_investing_cash_flow_section
                and re.search(r"(?:收购|购买|取得).{0,12}支付的现金", label)):
            item_id = 820207
            fuzzy_match = False
        if (statement == "cash_flow_statement"
                and in_financing_cash_flow_section
                and re.search(r"分配.{0,16}股利.{0,12}支付的现金", label)):
            item_id = 830203
            fuzzy_match = False
        if bank_cash_flow_statement:
            # Bank statements distinguish cash inflows/outflows using paired
            # "净增加/净减少" captions. Several resemble standard labels, so
            # resolve them by the row's section and direction before using a
            # fuzzy chart-name match.
            bank_cash_flow_items = {
                "发放贷款和垫款净增加额": 810203,
                "发放贷款及垫款净增加额": 810203,
                "存放中央银行款项净增加额": 810205,
                "吸收存款和同业存放款项净减少额": 810221,
                "向中央银行借款净增加额": 810105,
                "向中央银行借款净减少额": 810229,
                "向其他金融机构拆入资金净减少额": 810231,
                # OCR occasionally confuses 项 with 型 in this bank row.
                "存放中央银行和同业款型净减少额": 810129,
                "卖出回购金融资产款净增加额": 810119,
                "为交易目的而持有的金融资产净减少额": 810133,
                "卖出回购金融资产款净减少额": 810225,
                "为交易目的而持有的金融资产净增加额": 810227,
                "偿还租赁负债支付的现金": 830207,
            }
            if label in bank_cash_flow_items:
                item_id = bank_cash_flow_items[label]
                fuzzy_match = False
        if bank_income_statement:
            # Banks report net interest/fee income and total operating
            # revenue/expense as nested sections. Resolve identical labels by
            # their section context rather than the standard industrial chart.
            bank_items = {
                "营业收入": 41,
                # Broker statements may label the total operating expense
                # section this way. Keep it on the expense subtotal instead
                # of allowing the fuzzy matcher to confuse it with
                # non-operating expenses (53).
                "营业总支出": 42,
                "利息净收入": 4103,
                "利息收入": 410301,
                "息收入": 410301,
                "利息支出": 410303,
                "手续费及佣金净收入": 4107,
                "手续费及佣金收入": 410701,
                "手续费及佣金支出": 410703,
                "投资收益": 4111,
                "其他收益": 4113,
                "公允价值变动损益": 4115,
                "汇兑损益": 4117,
                "其他业务收入": 4119,
                "资产处置收益": 4121,
                "营业支出": 42,
                "业务及管理费": 4221,
                "信用减值损失": 4229,
                "其他资产减值损失": 4227,
                "其他业务成本": 4201,
            }
            if label in bank_items:
                item_id = bank_items[label]
        if item_id == COMPREHENSIVE_INCOME_ID:
            in_comprehensive_income_section = True
        elif (in_comprehensive_income_section
              and label not in {"归属于母公司股东", "归属于少数股东"}
              and item_id not in {COMPREHENSIVE_INCOME_OWNERS_ID,
                                  COMPREHENSIVE_INCOME_NONCONTROLLING_ID}):
            in_comprehensive_income_section = False
        if in_comprehensive_income_section:
            if label == "归属于母公司股东":
                item_id = COMPREHENSIVE_INCOME_OWNERS_ID
            elif label == "归属于少数股东":
                item_id = COMPREHENSIVE_INCOME_NONCONTROLLING_ID
        if (statement == "cash_flow_statement"
                and label == "子公司发行永续债收到的现金"):
            # This disclosure is included in 830101 in some reports, rather
            # than being separate bond proceeds (830104).
            item_id = None
        if statement == "income_statement":
            if label == "资产减值损失" and in_operating_costs:
                item_id = ASSET_IMPAIRMENT_LOSS_ID
            if label in ("利息收入", "息收入"):
                if bank_income_statement:
                    item_id = 410301
                else:
                    item_id = INTEREST_INCOME_ID if finance_details else 4103
            elif label == "其他" and oci_group in (OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
                                                    OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID):
                item_id = dynamic_other_item(oci_group)
            if item_id in (FINANCE_INCOME_ID, FINANCE_INCOME_DETAIL_ID, INTEREST_INCOME_ID):
                finance_details = True
            elif item_id is not None:
                finance_details = False
            if item_id in (OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
                           OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID):
                oci_group = item_id
            elif (oci_group is not None and item_id is not None
                  and not str(item_id).startswith(str(oci_group))):
                oci_group = None
            in_operating_costs = item_id is not None and (
                item_id == OPERATING_COST_ID or str(item_id).startswith(str(OPERATING_COST_ID))
            )
        if item_id is None:
            # Some reports disclose perpetual bonds issued by subsidiaries as
            # a component of capital contributions received (830101), rather
            # than as bond proceeds (830104). It is already included in that
            # parent amount and must not be counted again in the 8301 subtotal.
            if (statement == "cash_flow_statement"
                    and label == "子公司发行永续债收到的现金"):
                continue
            continuation = (previous_full_name.startswith(previous_label + label)
                            and not any(clean_cell(cell) for cell in cells[1:]))
            suffix = len(label) >= 3 and any(len(name) >= 16 and len(name) > len(label) and name.endswith(label) for name in names)
            if not continuation and not suffix:
                column = statement_amount_column(cells)
                amount_text = clean_cell(cells[column]) if len(cells) > column else ""
                if not amount_text:
                    continue
                try:
                    amount = parse_amount(amount_text)
                except ValueError:
                    amount = None
                    amount_is_valid = False
                else:
                    amount_is_valid = True
                if amount_is_valid and (amount is None or amount == 0):
                    continue
                state.unmapped_rows.append({"line": number, "label": label})
            continue
        previous_label, previous_full_name = label, normalize_label(chart._items_by_id[item_id].name)
        column = statement_amount_column(cells)
        if len(cells) <= column:
            state.issues.append(f"Line {number}: missing current amount for {label}")
            continue
        current_amount_text = statement_amount_text(cells, column, label)
        if (item_id == 57010303
                and label == "可供出售金融资产公允价值变动损益"
                and clean_cell(current_amount_text) in {"不适用", "不适用。"}):
            # This legacy OCI row can coexist with the current-schema
            # "其他债权投资公允价值变动" row, both of which map to 57010303.
            # When the legacy row is explicitly not applicable, it must not
            # override or conflict with the current-schema amount.
            continue
        try:
            amount = parse_amount(current_amount_text)
        except ValueError as error:
            if item_id in (EPS_ID, EPS_DILUTED_ID) and clean_cell(cells[column]) in {"不适用", "不适用。"}:
                amount = None
            else:
                state.issues.append(f"Line {number}: {label}: {error}")
                continue
        if item_id in state.amounts and state.amounts[item_id] is not None:
            if item_id == 820202 and amount is not None:
                development_label = "购建开发支出支付的现金"
                previous_label = state.labels.get(item_id, "")
                if ((label == development_label and development_label not in previous_label)
                        or (previous_label == development_label and label != development_label)):
                    # Capitalized development payments can be reported
                    # separately from other long-term asset acquisitions.
                    # Add both rows even when their amounts are equal.
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{previous_label}、{label}"
                    continue
            # Distinct rows matching a cash-receipt pattern share one item,
            # even when their amounts are equal. Track whole labels because
            # a label can itself contain the separator used in state.labels.
            receipt_pattern = CASH_RECEIPT_PATTERNS.get(item_id)
            separate_receipt = (
                receipt_pattern is not None and label not in cash_receipt_labels[item_id]
                and receipt_pattern.fullmatch(label) is not None
                and bool(cash_receipt_labels[item_id])
                and all(receipt_pattern.fullmatch(previous)
                        for previous in cash_receipt_labels[item_id])
            )
            if amount is not None and (amount != state.amounts[item_id] or separate_receipt):
                dividend_payment_pattern = r"分配.{0,16}股利.{0,12}支付的现金"
                if (item_id == 830203
                        and in_financing_cash_flow_section
                        and label != state.labels.get(item_id)
                        and (re.search(dividend_payment_pattern, label)
                             or re.search(dividend_payment_pattern,
                                          state.labels.get(item_id, "")))):
                    # Some reports split the 830203 total across the
                    # standard aggregate row and a separately captioned
                    # shareholder-dividend payment row.
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                    continue
                # Reports may show the same cash-flow receipt/payment under
                # two labels, with one presentation explicitly zero. Keep
                # the reported non-zero amount instead of treating zero as
                # a conflicting duplicate.
                if item_id in (820107, 820207, 830104) and amount == 0:
                    continue
                if item_id in (820107, 820207, 830104) and state.amounts[item_id] == 0:
                    state.amounts[item_id], state.labels[item_id] = amount, label
                    if item_id in cash_receipt_labels:
                        cash_receipt_labels[item_id] = {label}
                    continue
                if separate_receipt:
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                    cash_receipt_labels[item_id].add(label)
                    continue
                if item_id == 57010105 and amount == 0:
                    # This OCI component can appear twice in a report, with
                    # one row serving as a zero placeholder. Keep its value.
                    continue
                if item_id == 57010105 and state.amounts[item_id] == 0:
                    state.amounts[item_id], state.labels[item_id] = amount, label
                    continue
                aggregate_rows = {
                    830210: {
                        "偿还债券支付的现金",
                        "偿还超短期融资券支付的现金",
                        "偿还债券和超短期融资券支付的现金",
                    },
                    820209: {
                        "存放于金融机构的定期存款",
                        "存放于金融机构的限制用途资金的净额",
                        "三个月以上到期的未做抵押/质押且未被限制使用的定期存款的增加",
                        "支付其他与投资活动有关的现金",
                    },
                    820207: {
                        "处置子公司及其他业务单位支付的现金净额",
                        "购买子公司及其他经营单位支付的现金净额",
                    },
                    820109: {
                        "收到已到期于金融机构的定期存款",
                        "三个月以上到期的未做抵押/质押且未被限制使用的定期存款的减少",
                        "收到其他与投资活动有关的现金",
                    },
                }
                allowed_aggregate_labels = aggregate_rows.get(item_id, set()).copy()
                if statement == "cash_flow_statement":
                    allowed_aggregate_labels.update(
                        name for name, mapped_id in SOURCE_CASH_FLOW_ROWS.get(pdf_hash, {}).items()
                        if mapped_id == item_id
                    )
                previous_aggregate_labels = set(state.labels.get(item_id, "").split("、"))
                if (label in allowed_aggregate_labels
                        and previous_aggregate_labels
                        and previous_aggregate_labels <= allowed_aggregate_labels):
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                    continue
                state.issues.append(f"Conflicting amounts for item {item_id}: {state.amounts[item_id]} and {amount}")
            continue
        state.amounts[item_id], state.labels[item_id] = amount, label
        if item_id in cash_receipt_labels:
            cash_receipt_labels[item_id] = {label}
        if fuzzy_match:
            state.fuzzy_rows[item_id] = {"line": number, "label": label,
                                         "amount": amount, "score": fuzzy_score}
        if item_id in range(OTHER_OPERATING_INCOME_ID, ASSET_DISPOSAL_INCOME_ID + 1):
            state.signs[item_id] = (-1 if item_id == CREDIT_IMPAIRMENT_ID
                                    and raw.startswith(("减：", "减:")) else
                                    1 if item_id == CREDIT_IMPAIRMENT_ID else
                                    1 if raw.startswith(("加：", "加:")) else
                                    -1 if raw.startswith(("减：", "减:")) else
                                    (1 if amount is not None and amount < 0 else -1)
                                    if "损失" in label and "损失以" not in raw else 1)
        if amount is not None and amount_column == 2 and column == 1:
            state.shifted_items.add(item_id)
        if (amount is not None and amount_column == column == 2 and len(cells) >= 4
                and not clean_cell(cells[1]) and not clean_cell(cells[-1])):
            state.ambiguous_rows[item_id] = number
    return state


def evaluate_equation(equation, state, absolute_tolerance, relative_tolerance):
    values = state.amounts
    amount = values.get(equation.target) or Decimal(0)
    total = sum(((values.get(item_id) or Decimal(0)) * sign for item_id, sign in equation.terms), Decimal(0))
    missing = [item_id for item_id in equation.required_terms if item_id not in values]
    tolerance = subtotal_tolerance(amount, total, absolute_tolerance, relative_tolerance)
    return {"check": equation.name, "item_id": equation.target,
            "children": [item_id for item_id, _ in equation.terms],
            "coefficients": {str(item_id): sign for item_id, sign in equation.terms},
            "amount": str(amount), "children_sum": str(total),
            "difference": str(abs(amount - total)), "tolerance": str(tolerance),
            "missing_item_ids": missing, "passed": not missing and abs(amount - total) <= tolerance}


def resolve_shifted_amounts(state, equations, required_ids, absolute_tolerance, relative_tolerance):
    """Only drop an evidenced prior-period value when one omission reconciles safely."""
    adjustments = []
    for _ in range(len(state.ambiguous_rows)):
        before = [evaluate_equation(eq, state, absolute_tolerance, relative_tolerance) for eq in equations]
        chosen = None
        for equation, check in zip(equations, before):
            participants = {equation.target, *(item_id for item_id, _ in equation.terms)}
            if check["passed"] or check["missing_item_ids"] or not participants & state.shifted_items:
                continue
            candidates = []
            for item_id, _ in equation.terms:
                value = state.amounts.get(item_id)
                if item_id not in state.ambiguous_rows or item_id in required_ids or not value:
                    continue
                state.amounts[item_id] = None
                after = [evaluate_equation(eq, state, absolute_tolerance, relative_tolerance) for eq in equations]
                state.amounts[item_id] = value
                index = equations.index(equation)
                if after[index]["passed"] and all(not old["passed"] or new["passed"] for old, new in zip(before, after)):
                    candidates.append((item_id, value, after[index]["children_sum"]))
            if len(candidates) == 1:
                chosen = (equation, check, candidates[0])
                break
        if chosen is None:
            break
        equation, check, (item_id, value, total) = chosen
        state.amounts[item_id] = None
        adjustments.append({"item_id": item_id, "line": state.ambiguous_rows[item_id],
                            "parent_id": equation.target, "excluded_amount": str(value),
                            "sum_with": check["children_sum"], "sum_without": total,
                            "reason": "Only this ambiguous shifted-row omission reconciles without breaking passing equations"})
    return adjustments


def validate_fuzzy_matches(state, validation_context, equation_builder,
                           absolute_tolerance, relative_tolerance):
    """Keep fuzzy mappings only when their amount reconciles in a subtotal equation."""
    while True:
        validation_result = {**validation_context, "checks": [], "issues": []}
        equations = equation_builder(state, validation_result)
        rejected = []
        accepted = []
        for item_id, row in state.fuzzy_rows.items():
            participating = [equation for equation in equations
                             if equation.target == item_id
                             or any(child_id == item_id for child_id, _ in equation.terms)]
            checks = [evaluate_equation(equation, state, absolute_tolerance, relative_tolerance)
                      for equation in participating]
            if row["amount"] is None or not checks or any(not check["passed"] for check in checks):
                rejected.append((item_id, row))
                continue
            accepted.append({"item_id": item_id, "line": row["line"], "label": row["label"],
                             "similarity": round(row["score"], 3),
                             "validated_by": [equation.name for equation in participating]})
        if not rejected:
            return accepted
        for item_id, row in rejected:
            state.amounts.pop(item_id, None)
            state.labels.pop(item_id, None)
            state.signs.pop(item_id, None)
            state.unmapped_rows.append({"line": row["line"], "label": row["label"]})
            state.fuzzy_rows.pop(item_id, None)


def check_statement(row, chart, statement, required_ids, equation_builder, *,
                    absolute_tolerance=Decimal("0.01"), relative_tolerance=Decimal("0.0001"),
                    required_numeric_ids=(), required_item_exceptions=(),
                    source_equation_exceptions=(), emit_equations=False):
    result = {"pdf_hash": row["pdf_hash"], "statement": statement, "passed": False, "issues": [],
              "checks": [], "unmapped_rows": [], "items": [],
              "tolerance": {"absolute_statement_units": str(absolute_tolerance), "relative": str(relative_tolerance)},
              "_stock_code": row.get("stock_code")}
    metadata_row = {**row, "balance_sheet": row.get(statement)}
    if statement != "balance_sheet":
        metadata_row["fallback_balance_sheet"] = (
            row.get("fallback_balance_sheet") or row.get("balance_sheet")
        )
    markdown, multiplier = check_report_metadata(metadata_row, result)
    result["issues"] = [issue.replace("balance_sheet", statement) for issue in result["issues"]]
    if row.get("stock_code") and not re.fullmatch(r"\d{6}", str(row["stock_code"])):
        result["issues"].append("Invalid stock_code")
    state = parse_statement(markdown, chart, statement, row.get("reporting_date"), pdf_hash=row["pdf_hash"])
    result["issues"].extend(state.issues)
    if (statement == "income_statement"
            and OPERATING_REVENUE_ID in state.amounts
            and state.amounts[OPERATING_REVENUE_ID] in (None, Decimal(0))):
        revenue_children = [
            item_id for item_id in state.amounts
            if str(item_id).startswith(str(OPERATING_REVENUE_ID))
            and len(str(item_id)) == len(str(OPERATING_REVENUE_ID)) + 2
        ]
        if revenue_children:
            state.amounts[OPERATING_REVENUE_ID] = sum(
                (state.amounts[item_id] or Decimal(0) for item_id in revenue_children),
                Decimal(0),
            )
            state.derived_items.add(OPERATING_REVENUE_ID)
    fuzzy_matches = validate_fuzzy_matches(
        state, result, equation_builder, absolute_tolerance, relative_tolerance)
    equations = equation_builder(state, result)
    excluded_equations = set(source_equation_exceptions)
    if excluded_equations:
        equations = [equation for equation in equations
                     if (equation.name, equation.target) not in excluded_equations]
        result["checks"].append({"check": "source_report_equation_exception",
                                 "pdf_hash": row["pdf_hash"],
                                 "excluded_equations": [
                                     {"check": name, "item_id": item_id}
                                     for name, item_id in sorted(excluded_equations)],
                                 "passed": True})
    if fuzzy_matches:
        result["fuzzy_matches"] = fuzzy_matches
    result["unmapped_rows"] = state.unmapped_rows
    if state.unmapped_rows:
        result["issues"].append(f"Unmapped {statement} rows: {len(state.unmapped_rows)}")
    if not any(amount is not None for amount in state.amounts.values()):
        result["issues"].append("No numeric statement amounts")
    stock_code = str(row.get("stock_code"))
    missing = [item_id for item_id in required_ids
               if (stock_code, item_id) not in required_item_exceptions
               and (item_id not in state.amounts
                    or item_id in required_numeric_ids and state.amounts[item_id] is None)]
    result["checks"].append({"check": "required_items", "checked": len(required_ids),
                             "passed": not missing, "failed_item_ids": missing})
    if missing:
        result["issues"].append("Required items missing or blank: " + ", ".join(map(str, missing)))
    adjustments = resolve_shifted_amounts(state, equations, required_ids, absolute_tolerance, relative_tolerance)
    if adjustments:
        result["column_adjustments"] = adjustments
    for equation in equations:
        check = evaluate_equation(equation, state, absolute_tolerance, relative_tolerance)
        result["checks"].append(check)
        if not check["passed"] or emit_equations:
            expression = " + ".join(f"{sign} × {state.amounts.get(item_id) or 0}({chart._items_by_id[item_id].name}, {item_id})"
                                    for item_id, sign in equation.terms)
            print_equation(
                row["pdf_hash"], equation.target,
                chart._items_by_id[equation.target].name,
                check["amount"], expression, check["children_sum"],
                check["difference"], check["tolerance"], check["passed"],
                show_passed=emit_equations,
            )
        if not check["passed"]:
            result["issues"].append(f"Item {equation.target} ({equation.name}): {check['amount']} differs from {check['children_sum']}"
                                     + (f"; missing {check['missing_item_ids']}" if check["missing_item_ids"] else ""))
    per_share_ids = {EPS_ID, EPS_DILUTED_ID} if statement == "income_statement" else set()
    for item_id, amount in state.amounts.items():
        if amount is not None and item_id not in {NET_PROFIT_OPERATIONS_ID,
                                                   NET_PROFIT_OWNERSHIP_ID,
                                                   PER_SHARE_ITEMS_ID}:
            result["items"].append({"item_id": item_id, "english_name": chart._items_by_id[item_id].english_name,
                                    "statement_amount": str(amount), "amount_unit": "元/股" if item_id in per_share_ids else "元",
                                    "amount": str(amount if item_id in per_share_ids else amount * multiplier) if multiplier else None})
    result["passed"] = not result["issues"]
    result.pop("_stock_code", None)
    return result


def run_cli(statement, check_report, argv=None):
    def load_rows(storage, args):
        options = {"pdf_hash": args.pdf_hash, "retry": args.retry}
        if args.ex:
            options["ex"] = True
        if args.stock_code:
            options["stock_code"] = args.stock_code
        return storage.get_statement_reports(statement, **options)

    def save_row(storage, row, result, args, retry_failure=False):
        options = {"allow_any_stage": True} if args.pdf_hash or (args.retry and not retry_failure) else {}
        if args.ex:
            options["ex"] = True
        storage.store_statement_digestion(statement, row, result, **options)

    return run_digest_cli(
        statement, check_report, load_rows, save_row, argv,
        description=f"Validate and digest {statement} reports",
        absolute_tolerance=Decimal("0.01"), relative_tolerance=Decimal("0.0001"),
        retry_help=f"Retry reports at the {statement.replace('_', '-')} error stage",
        storage_class=LineItemStorage,
    )
