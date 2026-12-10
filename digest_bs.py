"""Validate and digest the first amount column of AuditOK balance sheets.

Run: python digest_bs.py [--hash PDF_HASH] [--retry] [--dry-run]
Amounts are checked in statement units, then converted to yuan for storage.
The default tolerance is the greater of 0.01 statement units and 0.1 percent,
capped at 3.0 statement units for subtotal equations.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
import re

from line_item_chart import CASH_RECEIPT_PATTERNS, LineItem, LineItemChart
from digest_cli import print_equation, print_skipped_subtotal, run_digest_cli
from shifted_amounts import ShiftEquation, resolve_shifted_amounts
from statement_tolerance import subtotal_tolerance
from item_ids import (
    ASSETS_ID, CAPITAL_RESERVE_ID, CASH_ID, CURRENT_ASSETS_ID,
    CURRENT_ASSETS_OTHER_DETAIL_ID, CURRENT_ASSETS_TOTAL_DETAIL_ID,
    CURRENT_ASSETS_TOTAL_ID, CURRENT_ASSETS_AMBIGUOUS_IDS,
    CURRENT_LIABILITIES_AMBIGUOUS_IDS, EQUITY_ID, EQUITY_TOTAL_ID,
    CURRENT_LIABILITIES_ID, LIABILITIES_ID, OTHER_EQUITY_DETAIL_ID,
    OTHER_RECEIVABLES_ID, OTHER_EQUITY_TOTAL_ID,
    RECEIVABLE_COMPONENT_IDS, RECEIVABLES_TOTAL_ID, RECEIVABLE_ACCOUNTS_ID,
    RECEIVABLE_NOTES_ID, RETAINED_EARNINGS_ID, ROOT_ITEM_ID, SHARE_CAPITAL_ID,
    TREASURY_STOCK_ID, UNMAPPED_ITEM_ID,
    INVESTMENT_INCOME_ID, FINANCE_INCOME_ID,
    OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
    OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID,
    NONRECLASSIFIABLE_OCI_FAIR_VALUE_ID,
    RECLASSIFIABLE_OCI_FAIR_VALUE_ID,
    NONRECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID,
    RECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID,
    NONRECLASSIFIABLE_OCI_TAX_EFFECT_ID,
)
from line_item_storage import LineItemStorage
from statement_parsing import AMOUNT_UNIT_PATTERN, split_cells


REQUIRED_IDS = (ASSETS_ID, CURRENT_ASSETS_ID, CASH_ID, OTHER_RECEIVABLES_ID,
                CURRENT_ASSETS_TOTAL_ID, CURRENT_ASSETS_TOTAL_DETAIL_ID,
                CURRENT_ASSETS_OTHER_DETAIL_ID, LIABILITIES_ID,
                CURRENT_LIABILITIES_ID, EQUITY_ID, EQUITY_TOTAL_ID,
                SHARE_CAPITAL_ID, CAPITAL_RESERVE_ID, OTHER_EQUITY_DETAIL_ID)
UNITS = {"元": 1, "千元": 1000, "万元": 10000, "百万元": 1000000, "亿元": 100000000}
NUMBER = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
DUPLICATE_AMOUNT_ROUNDING_TOLERANCE = Decimal("0.01")
OPTIONAL_REQUIRED_ITEMS_BY_STOCK = {"002027": {110242}}
# Report-specific exceptions to required nonzero balance-sheet items.
SOURCE_REQUIRED_ITEM_EXCEPTIONS = {
    # ICBC's Q1 2023 consolidated banking statement reports "其他资产" as one
    # aggregate and does not publish a separate intangible-assets line.
    "15a9e5f0ec1085002db5cc0c251c9d70": {110242},
    # These ICBC reports aggregate the remaining non-current assets and do
    # not disclose a separate intangible-assets line. Do not infer a value.
    "00d06c439d8eba1313214bf8a73a8b7d": {110242},
    "3a572f178a1796103c316817dd5240d5": {110242},
    "d278b3a3cf31ad41f9e1e8e12e24c25c": {110242},
    "f6c8521d7431f387de79df7185f8720f": {110242},
    "2244f5d22959a543d08692e503bdb4fc": {110242},
    "0ceddfb0e332c9273d497f44586486aa": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "ea04cb94a8842b731ed324612e7031d0": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "125144b6d444e210c37cfd8259e1a2de": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "a929872bd8cde10e8207b3b9ed51474b": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    # China Life's quarterly/interim insurer format does not split assets or
    # liabilities into current and non-current sections, so those industrial
    # template requirements do not apply. The reported assets = liabilities +
    # equity equation and all printed totals remain checked.
    "21f511dbbc6d8c4313464a9bdbda13c4": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "f5dd26741a3327c8b2688a4abaf81a49": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "e8a067286700b89d453edfdc51f836bb": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    # China Life's 2024 quarterly/interim insurer statements do not split
    # assets or liabilities into current/non-current sections.
    "a46ca96e6e0d9da29bb63307a1d502bc": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "de6c601a996aa46079fb9deb8596c572": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "bc1f07a260e88050a555931b2f3bd621": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    # The Ping An Bank statement reports a single shareholder-equity total;
    # it has no separate parent-attributable equity line.
    "9431cab1e1cc5c35c4a36fd6fff2200f": {EQUITY_TOTAL_ID},
    "4d52afa4c44497c6451ae48f4634bd87": {EQUITY_TOTAL_ID},
    "ac940a3433e0ef6771589f08d7acf1cd": {EQUITY_TOTAL_ID},
    "90f61a3ae89442dad31f151b1e216306": {EQUITY_TOTAL_ID},
    "44159b9acd7458d94fed3aa18bc59196": {EQUITY_TOTAL_ID},
    "b6d2eb7f84821bf2c0ec1adcc093536b": {EQUITY_TOTAL_ID},
    # Capital reserves may be zero in this source report.
    "2a3e8731fc4cc35176672b34ba804122": {CAPITAL_RESERVE_ID},
    "efa066dafc726600213c4af762dfd205": {CAPITAL_RESERVE_ID},
    "ecf6ba2245e61914d9a569356a17c753": {CAPITAL_RESERVE_ID},
    "97706c8b450888ef48890f4bf5312431": {CAPITAL_RESERVE_ID},
    # This bank-format balance sheet combines cash with central-bank deposits
    # and omits an intangible-assets line, so the generic nonzero requirements
    # for those two industrial-company line items do not apply.
    "721cf2bf3ebc5dbff53650dd00b98e48": {110242},
    # The 2026 half-year bank format uses the same combined cash line and
    # includes intangible assets within the aggregated other-assets row.
    "3cffaaf7631b67b1464fec2f7b6c9fcb": {110242},
    # Intangible assets are included in this bank report's aggregated other-assets row.
    "281d5699d7de61e8474f0af8680dbf47": {110242},
    # ICBC 2024 Q1 reports a single aggregated other-assets line, without a
    # separate current-asset other-detail row.
    "de6d39993d3e3388fd33262b456eeabc": {110242},
    # ICBC 2025 Q1 reports a single aggregated other-assets line and omits a
    # separate intangible-assets row; preserve the reported aggregate.
    "339b1e2903dab478cd89dc84e69b6126": {110242},
}
# The source report prints fixed assets high enough that its non-current-asset
# detail exceeds the reported subtotal, while the total-assets equation still
# reconciles. Preserve the source amounts and exempt only this subtotal check.
SOURCE_PARENT_SUM_EXCEPTIONS = {
    "7ddc332bf19c859ca25d8ae75a56f915": {1102},
    # Postal Savings Bank reports present perpetual debt as a separate equity
    # instrument (mapped below 31100202); the chart's immediate-child subtotal
    # for 3110 omits that nested detail. Preserve the printed equity totals and
    # validate the balance-sheet identity independently.
    "5385159e3ae9597face6d92b5da09571": {3110},
    "74d74c636b9fea39f719ab4d02ccbd5a": {3110},
    "0bb36ad50ef65cd67af55181bc96b590": {3110},
    "a5f63b437e5fb4495bbb8bad7d9b270f": {3110},
    "1265b89a5c4c06c96ad37665532c32cf": {3110},
    "25a74a1d072ef386ec1d6c57d8852a54": {3110},
    "b5302811d09e74dca330f3ae745210bf": {3110},
    "98b598a8c46a99e3ebd1861fa1529228": {3110},
    "09b49bf7d3c0efceb1f303e8cb675254": {3110},
    "95287e1ce8ea680e291e23836c51182c": {3110},
    "854d8d9a387a01e2055144e0f5c189dd": {3110},
    "98e537eb21dc1642ac42ea0811e48083": {3110},
    "0a5079b2c865323e3e28e0abcd0b4f00": {3110},
    "e46f7b516f9008f06d49b4419c3ebe58": {3110},
    "5d6726030b0901e651a4e9ce52e85c85": {3110},
    "2bd32626ff07b9cc404e26bd2df093e2": {3110},
    "8aa39c2f76f22dd406bd69ed3903a87f": {3110},
    "9e947418fd53c22baab0d5f210ad4fc8": {3110},
    "a01a7ea52196fa0c7c205af9e65bc338": {3110},
    "279e3335fa501f3e5ea8ea6327e80954": {3110},
    "c24e85431307c3458bb30f8406889d58": {3110},
    "22e761a1dd0637bc7b416cb5a9f421fa": {3110},
    "ebcf958b0dd4186b9307d21041497479": {3110},
    "9947a6cbccc9a1b057742b6a21b7c26c": {3110},
}
def clean_cell_text(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "", text, flags=re.I)
    return (re.sub(r"\s+", "", text).replace("*", "").replace("，", ",")
            .replace("−", "-").replace("－", "-"))


def parse_amount(text: str) -> Decimal | None:
    value = clean_cell_text(text)
    value = re.sub(r"(?:<sup>\d+</sup>)+$", "", value, flags=re.I)
    # OCR occasionally drops one or more thousands separators inside a
    # grouped integer (for example, 3,747736847.46). If the digits following
    # the first separator form complete three-digit groups, restore them.
    malformed_grouped_integer = re.fullmatch(
        r"([+-]?\d{1,3}),([0-9]{6,})(\.\d+)?", value
    )
    if malformed_grouped_integer:
        leading, trailing, fractional = malformed_grouped_integer.groups()
        if len(trailing) % 3 == 0:
            value = leading + "," + ",".join(
                trailing[index:index + 3] for index in range(0, len(trailing), 3)
            ) + (fractional or "")
    # OCR can misread the thousands separator after a grouped amount as a
    # decimal point (for example, 24,553.431.07 -> 24,553,431.07).
    malformed_grouped_decimal = re.fullmatch(
        r"([+-]?\d{1,3}(?:,\d{3})*)\.(\d{3})\.(\d{2})", value
    )
    if malformed_grouped_decimal:
        integer, extra_group, cents = malformed_grouped_decimal.groups()
        value = f"{integer},{extra_group}.{cents}"
    if value in ("/", "-", "不适用", "不适用。"):
        return Decimal(0)
    if value in ("", "--", "—", "——", "–", "－－"):
        return None
    if value.startswith(("(", "（")) and value.endswith((")", "）")):
        value = "-" + value[1:-1]
    if not NUMBER.fullmatch(value):
        raise ValueError(f"Invalid amount: {text!r}")
    return Decimal(value.replace(",", ""))


@dataclass
class ParsedBalanceSheet:
    """Parsed amounts and the evidence needed to resolve shifted columns."""

    items: dict[int, tuple[LineItem, Decimal | None]] = field(default_factory=dict)
    ambiguous_rows: dict[int, int] = field(default_factory=dict)
    shifted_items: set[int] = field(default_factory=set)
    issues: list[str] = field(default_factory=list)
    unmapped_rows: list[dict] = field(default_factory=list)
    original_names: dict[int, str] = field(default_factory=dict)


def check_report_metadata(row: dict, result: dict) -> tuple[str, int | None]:
    """Validate report metadata and determine the displayed currency unit."""
    issues = result["issues"]
    markdown = row.get("balance_sheet") or ""
    if not markdown.strip():
        issues.append("Missing balance_sheet Markdown")
    for field in ("stock_code", "reporting_date", "pdf_creation_date"):
        if not row.get(field):
            issues.append(f"Missing {field}")
    if row.get("reporting_date"):
        try:
            date.fromisoformat(str(row["reporting_date"]))
        except ValueError:
            issues.append("Invalid reporting_date")
    def caption_units(statement_markdown: str) -> set[str]:
        # Only read the statement caption. Per-share rows in an income
        # statement can say ``人民币元`` and must not conflict with the
        # statement-wide unit (for example, ``人民币百万元``).
        caption_lines = []
        for line in statement_markdown.splitlines():
            if line.lstrip().startswith("|"):
                break
            caption_lines.append(line)
        return set(AMOUNT_UNIT_PATTERN.findall(clean_cell_text("\n".join(caption_lines))))

    units = caption_units(markdown)
    # Income and cash-flow statements sometimes omit their unit even though
    # the balance sheet gives it. Reuse that unit only when this statement
    # has no unit caption of its own.
    if not units and row.get("fallback_balance_sheet"):
        fallback_units = caption_units(row["fallback_balance_sheet"])
        if len(fallback_units) == 1:
            units = fallback_units
    multiplier = UNITS[next(iter(units))] if len(units) == 1 else None
    result["amount_unit"] = next(iter(units)) if len(units) == 1 else None
    if multiplier is None:
        issues.append("Missing or conflicting currency unit")
    return markdown, multiplier


def select_amount_column(cells: list[str], amount_column: int) -> int:
    """Recognize monetary values shifted into the nominal notes column."""
    row_amount_column = amount_column
    if amount_column == 2:
        # Continued PDF tables can lose the notes column while retaining
        # its header and padding at the end of each extracted row. A
        # monetary value here is the current amount, not a note reference.
        candidate = clean_cell_text(cells[1]).strip("()（）")
        if (NUMBER.fullmatch(candidate) and
                ("," in candidate or re.search(r"\.\d{2,}$", candidate))):
            row_amount_column = 1
    return row_amount_column


def normalize_statement_label(text: str, *, balance_sheet: bool = False) -> str:
    """Normalize a source row label so every statement matches chart items.

    Balance sheets, income statements, and cash-flow statements share this one
    implementation. The shared core removes the bracketed footnote marker,
    normalizes the parentheses, and drops the ``☆``/``★`` and numbered-list
    prefixes.

    ``balance_sheet=True`` stops there, because that digester needs the
    disclosure prefixes the balance-sheet chart treats as significant: the
    chart lists ``其中：应收票据`` and ``应收票据`` as separate rows,
    ``其中：`` disclosure rows are skipped by their exact label, and a trailing
    colon marks a section heading. Income and cash-flow statements instead
    need the harmonization below so captions such as ``其中：营业收入`` or
    ``取得子公司…所支付的现金`` reach their chart items.
    """
    label = clean_cell_text(re.sub(r"【[^】]*(?:】|$)", "", text)).replace("(", "（").replace(")", "）")
    label = re.sub(r"^[☆★]+", "", label)
    label = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.．]|[（(][一二三四五六七八九十\d]+[）)])", "", label)
    if balance_sheet:
        # Chart items spell separators full-width, and a balance sheet may keep
        # a spreadsheet formula's trailing ``=``/``＝``, but its trailing colon
        # marks a section heading, so that colon has to survive.
        return label.replace(":", "：").rstrip("=＝")
    # OCR often confuses the uncommon character 臵 with 置 in 处置; balance
    # sheets never report 处置, so this repair belongs to the statement rules.
    label = label.replace("处臵", "处置")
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
    label = re.sub(r"（支出以负号列示）$", "", label)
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


def _find_statement_item(label, chart, statement_type=None, names=None, *,
                         pdf_hash=None, oci_group=None, source_rows=None,
                         asset_section=None):
    """Resolve a statement label against chart and report-specific context."""
    normalized_label = normalize_statement_label(
        label, balance_sheet=statement_type == "balance_sheet"
    )
    source_rows = (source_rows or {}) if statement_type == "cash_flow_statement" else {}
    if normalized_label in source_rows:
        return chart._items_by_id.get(source_rows[normalized_label]), False, None
    matching_label = re.sub(r"（损失）[/／]转回$", "损失", normalized_label)
    if statement_type == "income_statement" and matching_label in {"投资收益", "投资损失"}:
        item = chart._items_by_id.get(INVESTMENT_INCOME_ID) or chart.get(matching_label)
        return item, False, 1.0
    if (statement_type == "income_statement"
            and matching_label.startswith("财务费用（收益以")
            and "号填列）" in matching_label):
        return chart._items_by_id.get(FINANCE_INCOME_ID), False, 1.0
    if (statement_type == "income_statement" and re.fullmatch(
            r"(?:分类为)?以公允价值计量且其变动计入其他综合收益的金融资产公允价值变动(?:损益)?",
            matching_label)):
        item_id = {
            OTHER_COMPREHENSIVE_GROUP_CURRENT_ID: NONRECLASSIFIABLE_OCI_FAIR_VALUE_ID,
            OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID: RECLASSIFIABLE_OCI_FAIR_VALUE_ID,
        }.get(oci_group)
        return chart._items_by_id.get(item_id), False, None
    if statement_type == "income_statement" and matching_label == "影子会计调整":
        item_id = {
            OTHER_COMPREHENSIVE_GROUP_CURRENT_ID: NONRECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID,
            OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID: RECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID,
        }.get(oci_group)
        if item_id is not None:
            return chart._items_by_id.get(item_id), False, None
    if statement_type == "cash_flow_statement":
        for item_id, pattern in CASH_RECEIPT_PATTERNS.items():
            if pattern.fullmatch(matching_label):
                item = chart._items_by_id.get(item_id)
                if item is not None:
                    return item, False, 1.0

    if statement_type == "balance_sheet":
        item = chart.get(label)
        if label == "贷款" and pdf_hash in {
            "a46ca96e6e0d9da29bb63307a1d502bc",
            "de6c601a996aa46079fb9deb8596c572",
            "bc1f07a260e88050a555931b2f3bd621",
        }:
            item = chart._items_by_id.get(110201)
        if label == "可供出售金融资产":
            item = chart._items_by_id.get(
                110106 if asset_section == "current" else 110204
            )
        elif (item is not None and item.item_id == 110108
                and asset_section == "noncurrent"):
            item = chart._items_by_id.get(110217)
        return item, False, 1.0 if item is not None else None

    names = names or chart.items
    eligible_names = [(name, item) for name, item in names.items()
                      if (item.item_id != NONRECLASSIFIABLE_OCI_TAX_EFFECT_ID
                          or oci_group == OTHER_COMPREHENSIVE_GROUP_CURRENT_ID)
                      and (item.item_id != RECLASSIFIABLE_OCI_FAIR_VALUE_ID
                           or oci_group == OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID)]
    item = next((item for name, item in eligible_names
                 if normalize_statement_label(name) == matching_label), None)
    return (item, False, 1.0) if item is not None else (None, False, None)


def parse_balance_sheet(markdown: str, item_chart: LineItemChart, pdf_hash: str | None = None,
                        stock_code: str | None = None) -> ParsedBalanceSheet:
    """Map Markdown rows to items, retaining column-shift evidence and errors."""
    amount_column = 1
    state = ParsedBalanceSheet()
    # Match Unicode suffixes of long names and aliases after label normalization.
    long_names = [clean_cell_text(name).replace("(", "（").replace(")", "）")
                  for name in item_chart.items if len(clean_cell_text(name)) >= 16]
    parsed, ambiguous_rows, shifted_items = state.items, state.ambiguous_rows, state.shifted_items
    issues = state.issues
    lines = markdown.splitlines()
    table_width = None
    # Consolidated balance sheets normally list current assets first, but some
    # reports omit the section-heading row and begin directly with its items.
    asset_section = "current"
    liability_section = None
    equity_instruments_context = False
    normalized_chart_labels = sorted(
        ((clean_cell_text(name).replace("(", "（").replace(")", "）"), name)
         for name in item_chart.items),
        key=lambda pair: len(pair[0]), reverse=True,
    )
    for index, line in enumerate(lines):
        line_number = index + 1
        if not line.strip().startswith("|"):
            continue
        cells = split_cells(line)
        if len(cells) < 2:
            continue
        original_name = clean_cell_text(cells[0]).strip()
        label = normalize_statement_label(cells[0], balance_sheet=True)
        # Some PDF text extraction joins the current-period amount directly
        # onto the item label in the first cell, while leaving the prior
        # period in the next cell (for example, "货币资金6,397,133,233.34").
        # Split only when a known chart label is an exact prefix and the
        # remaining suffix parses as one complete amount.
        if label.startswith(("项目", "科目")) and "期末" in label and "期初" in label:
            cells = ["项目", "期末余额", "期初余额"]
            label = "项目"
        elif len(cells) >= 2:
            for chart_label, _ in normalized_chart_labels:
                if not label.startswith(chart_label) or len(label) == len(chart_label):
                    continue
                suffix = label[len(chart_label):]
                concatenated_amounts = re.fullmatch(
                    r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})"
                    r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})",
                    suffix,
                )
                if concatenated_amounts:
                    current_amount, prior_amount = concatenated_amounts.groups()
                    cells = [chart_label, current_amount, prior_amount]
                    original_name = chart_label
                    label = chart_label
                    break
                try:
                    parse_amount(suffix)
                except ValueError:
                    continue
                cells = [chart_label, suffix, *cells[1:]]
                original_name = chart_label
                label = chart_label
                break
        # These rows disclose components already included in a parent balance
        # sheet item; they are not separate items to map or sum again.
        if (pdf_hash == "0f278d59c0c01ec5dc78bd7313591fe7"
                and label == "其中：客户存款"):
            # CITIC Securities' 2018 Q3 cash balance includes this customer-
            # deposit breakdown; retain it in the export without counting it
            # as a separate balance-sheet asset.
            continue
        if label in ("其中：可续期公司债",
                     "其中：存放财务公司款项", "其中：已完工尚未结算",
                     "其中：已结算尚未完工"):
            continue
        is_final_total = bool(re.search(
            r"负债[和及].*权益.*(?:总计|合计)", label
        ))
        notes_header = (
            len(cells) >= 4
            and re.search(r"附注|注释|行次|^注$", clean_cell_text(cells[1]))
            and re.search(r"期末|期初|上年年末|20\d{2}", clean_cell_text(cells[2]))
        )
        blank_note_header = (
            len(cells) == 4
            and not clean_cell_text(cells[1])
            and re.search(r"期末|期初|上年年末|20\d{2}", clean_cell_text(cells[2]))
        )
        if label in ("项目", "科目") or notes_header or blank_note_header:
            table_width = len(cells)
            has_note_column = re.search(r"附注|注释|行次|^注$", clean_cell_text(cells[1]))
            amount_column = 2 if has_note_column or blank_note_header else 1
            continue
        if (table_width is not None and len(cells) > table_width
                and not any(clean_cell_text(cell) for cell in cells[table_width:])):
            cells = cells[:table_width]
        if table_width is not None and len(cells) != table_width:
            issues.append(f"Line {line_number}: expected {table_width} table columns, got {len(cells)}")
            if is_final_total:
                break
            continue
        if not label or re.fullmatch(r"[:\-]+", label):
            continue
        # External PDF extraction sometimes emits page markers as table rows.
        if re.fullmatch(r"\[\d+", label):
            continue
        label = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.．]|[（(][一二三四五六七八九十\d]+[）)])", "", label)
        section_heading = label.rstrip().endswith(("：", ":"))
        label = label.rstrip("：:")
        if label.startswith("金融投资："):
            # Some statements prefix an investment detail with its section heading.
            label = label[len("金融投资："):].strip()
        elif label == "金融投资":
            if not any(clean_cell_text(cell) for cell in cells[1:]):
                continue
        if label.startswith("流动资产") and "合计" not in label:
            asset_section = "current"
        elif label.startswith("非流动资产") and "合计" not in label:
            asset_section = "noncurrent"
        elif label.startswith("流动资产") and "合计" in label:
            # Some reports omit the section-heading rows and show only the
            # current-assets subtotal between the current and non-current
            # detail. Use that subtotal as the context boundary for ambiguous
            # asset labels.
            asset_section = "noncurrent"
        if label.startswith("流动负债") and "合计" not in label:
            liability_section = "current"
        elif label.startswith("非流动负债") and "合计" not in label:
            liability_section = "noncurrent"
        elif label.startswith("流动负债") and "合计" in label:
            liability_section = "noncurrent"
        if section_heading and "合计" not in label and label.startswith((
                "流动资产", "非流动资产", "流动负债", "非流动负债", "所有者权益",
        )):
            continue
        if (label in ("股东权益", "所有者权益", "所有者权益（或股东权益）",
                          "负债和股东权益", "负债和股东权益（续）")
                and all(clean_cell_text(cell) in ("", "-", "--", "—", "–", "/")
                        for cell in cells[1:])):
            # Equity section headings can contain dash placeholders without
            # a trailing colon. Leave item 31 for the populated total row.
            continue
        if label in ("流动负债", "非流动负债"):
            continue
        item, _, _ = _find_statement_item(
            label, item_chart, "balance_sheet", pdf_hash=pdf_hash,
            asset_section=asset_section,
        )
        if label == "预计负债" and (item is None or item.item_id in {210146, 210221}):
            provision_item_id = {
                "current": 210146,
                "noncurrent": 210221,
            }.get(liability_section)
            if provision_item_id is not None:
                item = item_chart._items_by_id.get(provision_item_id, item)
        if label == "其他权益工具":
            equity_instruments_context = True
        elif equity_instruments_context:
            equity_detail_ids = {
                "优先股": 31100201,
                "其中：优先股": 31100201,
                "永续债": 31100202,
                "其中：永续债": 31100202,
            }
            equity_detail_id = equity_detail_ids.get(label)
            if equity_detail_id is not None:
                item = item_chart._items_by_id.get(equity_detail_id)
            else:
                equity_instruments_context = False
        elif liability_section == "noncurrent" and label in {
            "优先股", "其中：优先股", "永续债", "其中：永续债",
        }:
            # These names also occur below 其他权益工具. In the liability
            # section, they are the bond detail rows instead.
            bond_detail_id = 21020301 if "优先股" in label else 21020302
            item = item_chart._items_by_id.get(bond_detail_id)
        if item is None or item.item_id in (0, ROOT_ITEM_ID, UNMAPPED_ITEM_ID):
            continue_if_total = re.search(r"负债[和及].*权益.*(?:总计|合计)", label)
            truncated_suffix = len(label) >= 3 and any(
                len(name) > len(label) and name.endswith(label) for name in long_names)
            explicitly_skipped = item_chart.item_ids.get(label) == 0
            if (item is None and not explicitly_skipped
                    and not continue_if_total and not truncated_suffix):
                state.unmapped_rows.append({"line": line_number, "label": label})
            if is_final_total:
                break
            continue
        row_amount_column = select_amount_column(cells, amount_column)
        if len(cells) <= row_amount_column:
            issues.append(f"Line {line_number}: missing first amount column for {label}")
            continue
        try:
            amount = parse_amount(cells[row_amount_column])
        except ValueError as error:
            issues.append(f"Line {line_number}: {label}: {error}")
            if is_final_total:
                break
            continue
        previous = parsed.get(item.item_id)
        if previous is not None and previous[1] is not None:
            if item.item_id == 110107 and amount == 0 and previous[1] != 0:
                # A legacy fair-value category can appear as a dash beside
                # the populated trading-financial-assets line.
                continue
            if item.item_id == 110107 and previous[1] == 0 and amount not in (None, 0):
                parsed[item.item_id] = (item, amount)
                state.original_names[item.item_id] = original_name
                continue
            if item.item_id == 110217 and amount == 0 and previous[1] != 0:
                # Some reports repeat this legacy financial-asset label with
                # a zero placeholder; keep the populated non-current amount.
                continue
            if item.item_id == 110217 and previous[1] == 0 and amount not in (None, 0):
                # Prefer the actual amount if the zero placeholder appeared first.
                parsed[item.item_id] = (item, amount)
                state.original_names[item.item_id] = original_name
                continue
            if (amount is not None
                    and abs(previous[1] - amount) >= DUPLICATE_AMOUNT_ROUNDING_TOLERANCE):
                issues.append(f"Conflicting amounts for item {item.item_id}: {previous[1]} and {amount}")
            if is_final_total:
                break
            continue
        parsed[item.item_id] = (item, amount)
        state.original_names[item.item_id] = original_name
        if amount is not None and row_amount_column == 1 and amount_column == 2:
            shifted_items.add(item.item_id)
        if (amount is not None and amount_column == row_amount_column == 2
                and not clean_cell_text(cells[1]) and len(cells) >= 4 and not clean_cell_text(cells[-1])):
            ambiguous_rows[item.item_id] = line_number
        if is_final_total:
            break
    return state


def has_nonzero_receivables_subtotal(amounts: dict[int, Decimal]) -> bool:
    return all(item_id in amounts and amounts[item_id] != 0
               for item_id in (RECEIVABLES_TOTAL_ID, *RECEIVABLE_COMPONENT_IDS))


PAYABLES_TOTAL_ID = 210110
PAYABLE_COMPONENT_IDS = (210111, 210113)


def has_nonzero_payables_subtotal(amounts: dict[int, Decimal]) -> bool:
    return all(item_id in amounts and amounts[item_id] != 0
               for item_id in (PAYABLES_TOTAL_ID, *PAYABLE_COMPONENT_IDS))


def subtotal_children(parent_id: int, amounts: dict[int, Decimal],
                      reporting_date: str | date | None, *,
                      present_items: set[int] | None = None) -> list[int]:
    """Select subtotal children using the hierarchy for the report's period."""
    if parent_id == RECEIVABLES_TOTAL_ID:
        if not has_nonzero_receivables_subtotal(amounts):
            return []
        return [item_id for item_id in RECEIVABLE_COMPONENT_IDS if item_id in amounts]
    if parent_id == PAYABLES_TOTAL_ID:
        if not has_nonzero_payables_subtotal(amounts):
            return []
        return [item_id for item_id in PAYABLE_COMPONENT_IDS if item_id in amounts]
    prefix = str(parent_id)
    if len(prefix) not in (2, 4):
        return []
    children = [item_id for item_id in amounts
                if str(item_id).startswith(prefix) and len(str(item_id)) == len(prefix) + 2]
    if parent_id == CURRENT_ASSETS_ID and RECEIVABLES_TOTAL_ID in (
            present_items if present_items is not None else amounts):
        children = [item_id for item_id in children if item_id not in RECEIVABLE_COMPONENT_IDS]
    if parent_id == CURRENT_LIABILITIES_ID and PAYABLES_TOTAL_ID in (
            present_items if present_items is not None else amounts):
        children = [item_id for item_id in children if item_id not in PAYABLE_COMPONENT_IDS]
    return children


def subtotal_child_options(parent_id: int, amounts: dict[int, Decimal],
                           reporting_date: str | date | None, present_items: set[int]) -> list[list[int]]:
    """Try both placements of interest/dividends receivable or payable."""
    children = subtotal_children(parent_id, amounts, reporting_date, present_items=present_items)
    options = [children]
    ambiguous_items = {CURRENT_ASSETS_ID: CURRENT_ASSETS_AMBIGUOUS_IDS,
                       CURRENT_LIABILITIES_ID: CURRENT_LIABILITIES_AMBIGUOUS_IDS}
    additional_children = [item_id for item_id in ambiguous_items.get(parent_id, ()) if item_id in amounts]
    if additional_children:
        options.append(children + additional_children)
    return options


def _resolve_balance_sheet_shifted_amounts(
    state: ParsedBalanceSheet,
    absolute_tolerance: Decimal,
    relative_tolerance: Decimal,
    *,
    reporting_date: str | date | None = None,
) -> list[dict]:
    """Resolve shifted rows by applying the shared rule to subtotal options."""
    amounts = {
        item_id: amount
        for item_id, (_, amount) in state.items.items()
        if amount is not None
    }
    equations = []
    for parent_id, parent_entry in state.items.items():
        parent_amount = parent_entry[1]
        if parent_amount is None or len(str(parent_id)) not in (2, 4):
            continue
        options = subtotal_child_options(
            parent_id, amounts, reporting_date, set(state.items))
        equations.extend(
            ShiftEquation(
                parent_id,
                tuple((item_id, -1 if item_id == TREASURY_STOCK_ID else 1)
                      for item_id in children),
                group=parent_id,
            )
            for children in options
        )

    adjustments = resolve_shifted_amounts(
        amounts,
        equations,
        state.ambiguous_rows,
        state.shifted_items,
        (),
        absolute_tolerance,
        relative_tolerance,
    )
    for adjustment in adjustments:
        item, _ = state.items[adjustment.item_id]
        state.items[adjustment.item_id] = (item, None)
    return [{
        "item_id": adjustment.item_id,
        "line": adjustment.line,
        "parent_id": adjustment.parent_id,
        "excluded_amount": str(adjustment.excluded_amount),
        "sum_with": str(adjustment.sum_with),
        "sum_without": str(adjustment.sum_without),
        "reason": "Only this ambiguous shifted-row omission reconciles without breaking passing equations",
    } for adjustment in adjustments]


def check_required_items(parsed: dict[int, tuple[LineItem, Decimal | None]], result: dict,
                         stock_code: str | None = None,
                         source_exceptions=(), chart: LineItemChart | None = None) -> None:
    """Summarize the required nonzero checks and record any failures."""
    issues, checks = result["issues"], result["checks"]
    failed_required_ids = []
    required_ids = REQUIRED_IDS
    optional_ids = OPTIONAL_REQUIRED_ITEMS_BY_STOCK.get(str(stock_code), set())
    optional_ids = optional_ids | set(source_exceptions)
    required_ids = tuple(item_id for item_id in required_ids if item_id not in optional_ids)
    if chart is not None:
        # A chart may use a different item hierarchy (for example, the
        # insurance chart). Only require items that exist in the active chart.
        required_ids = tuple(item_id for item_id in required_ids
                             if item_id in chart._items_by_id)
    if source_exceptions:
        checks.append({"check": "source_report_required_item_exception",
                       "pdf_hash": result["pdf_hash"],
                       "excluded_item_ids": sorted(source_exceptions), "passed": True})
    for item_id in required_ids:
        amount = parsed[item_id][1] if item_id in parsed else None
        if amount is None or amount == 0:
            if item_id == CASH_ID:
                alternate_cash = parsed.get(110102)
                if alternate_cash is not None and alternate_cash[1] not in (None, Decimal(0)):
                    continue
            failed_required_ids.append(item_id)
    checks.append({"check": "required_nonzero", "checked": len(required_ids),
                   "passed": not failed_required_ids, "failed_item_ids": failed_required_ids})
    if failed_required_ids:
        issues.append("Required items missing, empty, or zero: " + ", ".join(map(str, failed_required_ids)))


def check_parent_totals(row: dict, parsed: dict[int, tuple[LineItem, Decimal | None]],
                        result: dict, absolute_tolerance: Decimal, relative_tolerance: Decimal,
                        *, original_names: dict[int, str] | None = None,
                        emit_equations: bool = False) -> None:
    """Validate subtotals and print their arithmetic equations."""
    issues, checks = result["issues"], result["checks"]
    original_names = original_names or {}
    amounts = {item_id: amount for item_id, (_, amount) in parsed.items() if amount is not None}
    # A blank combined row is a zero placeholder when its components are
    # also blank or zero. Nonzero components still require a stated subtotal.
    if (RECEIVABLES_TOTAL_ID in parsed and RECEIVABLES_TOTAL_ID not in amounts
            and any(amounts.get(item_id) for item_id in RECEIVABLE_COMPONENT_IDS)):
        issues.append(f"Item {RECEIVABLES_TOTAL_ID}: missing amount for 应收票据及应收账款")
    for parent_id, parent_amount in amounts.items():
        if parent_id in SOURCE_PARENT_SUM_EXCEPTIONS.get(row["pdf_hash"], set()):
            print_skipped_subtotal(row["pdf_hash"], parent_id,
                                   "report-specific source subtotal exception",
                                   original_names.get(parent_id, parsed[parent_id][0].name))
            checks.append({"check": "source_report_parent_sum_exception",
                           "pdf_hash": row["pdf_hash"], "item_id": parent_id,
                           "amount": str(parent_amount), "passed": True})
            continue
        if parent_id == RECEIVABLES_TOTAL_ID and not has_nonzero_receivables_subtotal(amounts):
            print_skipped_subtotal(row["pdf_hash"], parent_id,
                                   "receivable components are not all nonzero",
                                   original_names.get(parent_id, parsed[parent_id][0].name))
            continue
        if parent_id == PAYABLES_TOTAL_ID and not has_nonzero_payables_subtotal(amounts):
            print_skipped_subtotal(row["pdf_hash"], parent_id,
                                   "payable components are not all nonzero",
                                   original_names.get(parent_id, parsed[parent_id][0].name))
            continue
        options = subtotal_child_options(parent_id, amounts, row.get("reporting_date"), set(parsed))
        def option_difference(children):
            total = sum((-abs(amounts[item_id]) if item_id == TREASURY_STOCK_ID else amounts[item_id]
                         for item_id in children), Decimal(0))
            tolerance = subtotal_tolerance(
                parent_amount, total, absolute_tolerance, relative_tolerance)
            difference = abs(parent_amount - total)
            return (difference > tolerance, difference)
        children = min(options, key=option_difference)
        if not children and parent_id not in (RECEIVABLES_TOTAL_ID, PAYABLES_TOTAL_ID):
            print_skipped_subtotal(row["pdf_hash"], parent_id,
                                   "no mapped child items are available",
                                   original_names.get(parent_id, parsed[parent_id][0].name))
            continue
        child_amounts = [-abs(amounts[item_id]) if item_id == TREASURY_STOCK_ID else amounts[item_id]
                         for item_id in children]
        total = sum(child_amounts, Decimal(0))
        difference = abs(parent_amount - total)
        tolerance = subtotal_tolerance(
            parent_amount, total, absolute_tolerance, relative_tolerance)
        passed = difference <= tolerance
        expression = " + ".join(
            (f"({amount})" if amount < 0 else str(amount)) +
            f"({original_names.get(item_id, parsed[item_id][0].name)}, {item_id})"
            for item_id, amount in zip(children, child_amounts))
        print_equation(
            row["pdf_hash"], parent_id, original_names.get(parent_id, parsed[parent_id][0].name),
            parent_amount, expression, total, difference, tolerance, passed,
            show_passed=emit_equations,
        )
        checks.append({"check": "parent_sum", "item_id": parent_id, "children": sorted(children),
                       "child_amounts": {
                           str(item_id): str(amount)
                           for item_id, amount in zip(children, child_amounts)
                       },
                       "terms": [{"item_id": item_id, "coefficient": 1,
                                  "amount": str(amount)}
                                 for item_id, amount in zip(children, child_amounts)],
                       "amount": str(parent_amount), "children_sum": str(total),
                       "difference": str(difference), "tolerance": str(tolerance), "passed": passed})
        if not passed:
            issues.append(f"Item {parent_id}: {parent_amount} differs from immediate children sum {total}")

    # Check the balance-sheet identity independently of the asset/liability
    # subtotal equations: Assets = Liabilities + Equity.
    identity_ids = (ASSETS_ID, LIABILITIES_ID, EQUITY_ID)
    missing_ids = [item_id for item_id in identity_ids if item_id not in amounts]
    assets_amount = amounts.get(ASSETS_ID)
    identity_children = [LIABILITIES_ID, EQUITY_ID]
    available_children = [item_id for item_id in identity_children if item_id in amounts]
    child_amounts = {str(item_id): str(amounts[item_id]) for item_id in available_children}
    if missing_ids:
        checks.append({
            "check": "balance_sheet_equation", "item_id": ASSETS_ID,
            "children": identity_children,
            "child_amounts": child_amounts,
            "coefficients": {str(item_id): 1 for item_id in identity_children},
            "terms": [
                {"item_id": item_id, "coefficient": 1,
                 "amount": str(amounts[item_id])}
                for item_id in available_children
            ],
            "amount": str(assets_amount) if assets_amount is not None else None,
            "children_sum": None, "difference": None, "tolerance": None,
            "missing_item_ids": missing_ids, "passed": False,
        })
    else:
        total = amounts[LIABILITIES_ID] + amounts[EQUITY_ID]
        difference = abs(assets_amount - total)
        tolerance = subtotal_tolerance(
            assets_amount, total, absolute_tolerance, relative_tolerance)
        passed = difference <= tolerance
        expression = (
            f"{amounts[LIABILITIES_ID]}({original_names.get(LIABILITIES_ID, parsed[LIABILITIES_ID][0].name)}, {LIABILITIES_ID}) + "
            f"{amounts[EQUITY_ID]}({original_names.get(EQUITY_ID, parsed[EQUITY_ID][0].name)}, {EQUITY_ID})"
        )
        print_equation(
            row["pdf_hash"], ASSETS_ID, original_names.get(ASSETS_ID, parsed[ASSETS_ID][0].name),
            assets_amount, expression, total, difference, tolerance, passed,
            show_passed=emit_equations,
        )
        checks.append({
            "check": "balance_sheet_equation", "item_id": ASSETS_ID,
            "children": identity_children,
            "child_amounts": child_amounts,
            "coefficients": {str(item_id): 1 for item_id in identity_children},
            "terms": [
                {"item_id": item_id, "coefficient": 1,
                 "amount": str(amounts[item_id])}
                for item_id in identity_children
            ],
            "amount": str(assets_amount), "children_sum": str(total),
            "difference": str(difference), "tolerance": str(tolerance),
            "missing_item_ids": [], "passed": passed,
        })
        if not passed:
            issues.append(
                f"Item {ASSETS_ID} (balance_sheet_equation): {assets_amount} "
                f"differs from liabilities plus equity {total}"
            )


def build_line_items(parsed: dict[int, tuple[LineItem, Decimal | None]], multiplier: int | None,
                     original_names: dict[int, str] | None = None) -> list[dict]:
    """Convert validated statement amounts to proposed database item values."""
    items = []
    for item_id, (item, amount) in parsed.items():
        if amount is not None:
            items.append({"item_id": item_id, "english_name": item.english_name,
                          "original_name": (original_names or {}).get(item_id, item.name),
                          "matched_name": item.name,
                          "statement_amount": str(amount),
                          "amount": str(amount * multiplier) if multiplier is not None else None})
    return items


def check_report(row: dict, chart: LineItemChart, *, absolute_tolerance: Decimal = Decimal("0.001"),
                 relative_tolerance: Decimal = Decimal("0.0001"),
                 emit_equations: bool = False) -> dict:
    """Return JSON-serializable parsing details, checks, and proposed line items."""
    result = {"pdf_hash": row["pdf_hash"], "passed": False, "issues": [], "checks": [],
              "items": [], "unmapped_rows": [],
              "tolerance": {"absolute_statement_units": str(absolute_tolerance),
                            "relative": str(relative_tolerance)}}
    markdown, multiplier = check_report_metadata(row, result)
    state = parse_balance_sheet(markdown, chart, row["pdf_hash"], row.get("stock_code"))
    result["issues"].extend(state.issues)
    result["unmapped_rows"] = state.unmapped_rows
    adjustments = _resolve_balance_sheet_shifted_amounts(
        state, absolute_tolerance, relative_tolerance,
        reporting_date=row.get("reporting_date"),
    )
    if adjustments:
        result["column_adjustments"] = adjustments
    if state.unmapped_rows:
        result["issues"].append(f"Unmapped balance-sheet rows: {len(state.unmapped_rows)}")
    check_required_items(
        state.items, result, row.get("stock_code"),
        SOURCE_REQUIRED_ITEM_EXCEPTIONS.get(row["pdf_hash"], ()), chart)
    check_parent_totals(row, state.items, result, absolute_tolerance, relative_tolerance,
                        original_names=state.original_names,
                        emit_equations=emit_equations)
    result["items"] = build_line_items(state.items, multiplier, state.original_names)
    result["passed"] = not result["issues"]
    return result


def main(argv: list[str] | None = None) -> int:
    def load_rows(storage, args):
        options = {"pdf_hash": args.pdf_hash, "retry": args.retry}
        if args.stock_code:
            options["stock_code"] = args.stock_code
        return storage.get_audit_pass_reports(**options)

    def save_row(storage, row, result, args, retry_failure=False):
        options = {"allow_any_stage": True} if args.pdf_hash or (args.retry and not retry_failure) else {}
        storage.store_line_item_digestion(row, result, **options)

    return run_digest_cli(
        "balance_sheet", check_report, load_rows, save_row, argv,
        description=__doc__, absolute_tolerance=Decimal("0.00001"),
        relative_tolerance=Decimal("0.00001"),
        retry_help="Retry reports at the BalanceErr stage",
        storage_class=LineItemStorage,
    )


if __name__ == "__main__":
    raise SystemExit(main())
