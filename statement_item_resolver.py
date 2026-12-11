"""Context-aware income and cash-flow item resolution."""

import re
from statement_item_matching import _find_statement_item
from statement_parsing import normalize_statement_label
from digest_cli import is_banking_company, is_insurance_company
from item_ids import (
    ASSET_IMPAIRMENT_LOSS_ID, OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
    OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID, OPERATING_COST_ID,
    COMPREHENSIVE_INCOME_OWNERS_ID, COMPREHENSIVE_INCOME_NONCONTROLLING_ID, INTEREST_INCOME_ID,
    FINANCE_INCOME_ID, FINANCE_INCOME_DETAIL_ID, COMPREHENSIVE_INCOME_ID,
)
from line_item_chart import LineItem
from statement_report_rules import SOURCE_CASH_FLOW_ROWS, SOURCE_INCOME_ROWS


def _dynamic_other_item(chart, parent_id):
    """Resolve the context-specific ``其他`` child for a statement parent."""
    item_id = parent_id * 100 + 99
    item = chart._items_by_id.get(item_id)
    if item is None:
        item = LineItem("其他", item_id, "Other")
        chart._items_by_id[item_id] = item
    chart.items.setdefault("其他", item)
    chart.item_ids.setdefault("其他", item_id)
    return item_id


class StatementItemResolver:
    """Own accounting context for one report; never share between parses."""

    def __init__(self, chart, statement_type, *, pdf_hash=None, stock_code=None):
        self.chart = chart
        self.statement_type = statement_type
        self.pdf_hash = pdf_hash
        self.stock_code = stock_code
        self.names = chart.item_names(statement_type)
        self.finance_details = False
        self.oci_group = None
        self.in_operating_costs = False
        self.in_comprehensive_income_section = False
        self.in_cash_reconciliation = False
        self.in_cash_reconciliation_totals = False
        self.in_operating_cash_outflows = False
        self.in_investing_cash_flow_section = False
        self.in_financing_cash_flow_section = False

    def find(self, label):
        item, _, _ = _find_statement_item(
            label, self.chart, self.statement_type, self.names,
            pdf_hash=self.pdf_hash, oci_group=self.oci_group,
            source_rows=SOURCE_CASH_FLOW_ROWS.get(self.pdf_hash, {}),
        )
        return item

    def observe_sections(self, normalized_label_name):
        if self.statement_type == "cash_flow_statement":
            if re.search(r"投资活动(?:产生|使用)的现金流量", normalized_label_name):
                self.in_investing_cash_flow_section = True
                self.in_financing_cash_flow_section = False
            elif any(section in normalized_label_name for section in (
                    "经营活动产生的现金流量", "筹资活动产生的现金流量",
                    "汇率变动对现金及现金等价物的影响")):
                self.in_investing_cash_flow_section = False
            if "筹资活动产生的现金流量" in normalized_label_name:
                self.in_financing_cash_flow_section = True
                self.in_investing_cash_flow_section = False
            elif ("经营活动产生的现金流量" in normalized_label_name
                  or re.search(r"投资活动(?:产生|使用)的现金流量", normalized_label_name)
                  or "汇率变动对现金及现金等价物的影响" in normalized_label_name):
                self.in_financing_cash_flow_section = False


    def should_skip(self, normalized_label_name):
        if self.statement_type == "income_statement" and normalized_label_name == "按所有权属分类":
            return True
        if (self.statement_type == "cash_flow_statement"
                and ("补充资料" in normalized_label_name
                     or re.search(r"将净利润调节为经营活动(?:的)?现金流量", normalized_label_name))):
            self.in_cash_reconciliation = True
            self.in_cash_reconciliation_totals = False
            return True
        if (self.statement_type == "cash_flow_statement" and self.in_cash_reconciliation
                and "现金及现金等价物净增加情况" in normalized_label_name):
            self.in_cash_reconciliation_totals = True
            return True
        if self.statement_type == "cash_flow_statement" and self.in_cash_reconciliation:
            if not self.in_cash_reconciliation_totals:
                return True
            if not any(token in normalized_label_name for token in (
                    "期初现金及现金等价物余额",
                    "现金及现金等价物净增加",
                    "期末现金及现金等价物余额")):
                return True
        return False

    def resolve_item_id(self, normalized_label_name):
        chart = self.chart
        item = (None if normalized_label_name.endswith(("产生的现金流量", "使用的现金流量"))
                else self.find(normalized_label_name))
        item_id = self._match_item_id(normalized_label_name, item)
        if self.statement_type == "income_statement":
            if normalized_label_name == "资产减值损失" and self.in_operating_costs:
                item_id = ASSET_IMPAIRMENT_LOSS_ID
            if normalized_label_name in ("利息收入", "息收入") and item_id is None:
                chart_item = chart.items.get(normalized_label_name) or chart.items.get("利息收入")
                if chart_item is not None:
                    item_id = chart_item.item_id
                else:
                    item_id = INTEREST_INCOME_ID if self.finance_details else 4103
            elif normalized_label_name.lstrip("－-–—−") == "其他" and self.oci_group in (OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
                                                    OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID):
                item_id = _dynamic_other_item(chart, self.oci_group)
            if item_id in (FINANCE_INCOME_ID, FINANCE_INCOME_DETAIL_ID, INTEREST_INCOME_ID):
                self.finance_details = True
            elif item_id is not None:
                self.finance_details = False
            normalized_oci_heading = normalize_statement_label(normalized_label_name)
            if "不能重分类进损益的其他综合收益" in normalized_oci_heading:
                # Some OCR/manual tables join an OCI subsection heading to
                # the first detail row; retain that subsection for following
                # context-sensitive disclosures such as shadow accounting.
                self.oci_group = OTHER_COMPREHENSIVE_GROUP_CURRENT_ID
            elif "将重分类进损益的其他综合收益" in normalized_oci_heading:
                self.oci_group = OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID
            elif item_id in (OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
                             OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID):
                self.oci_group = item_id
            elif (self.oci_group is not None and item_id is not None
                  and not str(item_id).startswith(str(self.oci_group))):
                self.oci_group = None
            self.in_operating_costs = item_id is not None and (
                item_id == OPERATING_COST_ID or str(item_id).startswith(str(OPERATING_COST_ID))
            )
        return item_id

    def _match_item_id(self, label, item):
        """Resolve a matched statement row to its final context-aware item ID."""
        chart = self.chart
        if (self.statement_type == "cash_flow_statement"
                and is_insurance_company(str(self.stock_code or ""))):
            # Insurance charts carry their own cash-flow item IDs; prefer an
            # exact chart-caption match.
            item = chart.items.get(label) or item
        item_id = item.item_id if item else None
        source_income_item_id = SOURCE_INCOME_ROWS.get(self.pdf_hash, {}).get(label)
        if source_income_item_id is not None:
            item_id = source_income_item_id
        if (self.statement_type == "cash_flow_statement"
                and "筹资活动" in label
                and "吸收投资收到的现金" in label):
            # A malformed Markdown row can concatenate the financing section
            # caption with its first cash inflow item.
            item_id = 830101
            self.in_financing_cash_flow_section = True
        if self.statement_type == "cash_flow_statement":
            if item_id == 8101:
                self.in_operating_cash_outflows = True
            elif (item_id in (81, 8102)
                  or self.in_investing_cash_flow_section
                  or self.in_financing_cash_flow_section):
                self.in_operating_cash_outflows = False
            if self.in_operating_cash_outflows and item_id == 810103:
                # Some reports retain a net-increase deposit caption in the
                # outflow section. Preserve its signed amount in that subtotal.
                item_id = 810221
        if (self.statement_type == "cash_flow_statement"
                and self.in_investing_cash_flow_section
                and not is_insurance_company(str(self.stock_code or ""))
                and not is_banking_company(str(self.stock_code or ""))
                and label not in SOURCE_CASH_FLOW_ROWS.get(self.pdf_hash, {})
                and not re.search(r"联营|合营", label)
                and not re.search(r"部分少数股权", label)
                and re.search(r"(?:收购|购买|取得).{0,12}支付的现金", label)):
            item_id = 820207
        if (self.statement_type == "cash_flow_statement"
                and self.in_financing_cash_flow_section
                and 830203 in chart._items_by_id
                and re.search(r"分配.{0,16}股利.{0,12}支付的现金", label)):
            item_id = 830203
        if item_id == COMPREHENSIVE_INCOME_ID:
            self.in_comprehensive_income_section = True
        elif (self.in_comprehensive_income_section
              and label not in {"归属于母公司股东", "归属于少数股东"}
              and item_id not in {COMPREHENSIVE_INCOME_OWNERS_ID,
                                  COMPREHENSIVE_INCOME_NONCONTROLLING_ID}):
            self.in_comprehensive_income_section = False
        if self.in_comprehensive_income_section:
            if label == "归属于母公司股东":
                item_id = COMPREHENSIVE_INCOME_OWNERS_ID
            elif label == "归属于少数股东":
                item_id = COMPREHENSIVE_INCOME_NONCONTROLLING_ID
        if (self.statement_type == "cash_flow_statement"
                and label == "子公司发行永续债收到的现金"):
            # This disclosure is included in 830101 in some reports, rather
            # than being separate bond proceeds (830104).
            item_id = None
        return item_id
