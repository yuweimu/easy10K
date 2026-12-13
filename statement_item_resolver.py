"""Context-aware income and cash-flow item resolution."""

import re
from statement_item_matching import _find_statement_item
from digest_cli import is_banking_company, is_insurance_company
from line_item_chart import LineItem
from statement_parsing import normalize_statement_label
from statement_report_rules import SOURCE_CASH_FLOW_ROWS, SOURCE_INCOME_ROWS
from statement_resolution_context import AccountingSections, ambiguity_message
from item_id_utils import item_id_child


def _dynamic_other_item(chart, parent_id):
    """Resolve the context-specific ``其他`` child for a statement parent."""
    item_id = item_id_child(parent_id, "Other")
    item = chart._items_by_id.get(item_id)
    if item is None:
        item = LineItem("其他", item_id)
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
        prefix = {"income_statement": "is", "cash_flow_statement": "cf"}[statement_type]
        self.sections = AccountingSections(chart, prefix)
        self.last_ambiguity = None
        self.in_cash_reconciliation = False
        self.in_cash_reconciliation_totals = False

    @property
    def active_path(self):
        return ".".join(self.sections.stack)

    def _within(self, parent):
        return self.active_path == parent or self.active_path.startswith(parent + ".")

    @property
    def oci_group(self):
        for parent in ("is.OCI.ParentOwners.NotClassify", "is.OCI.ParentOwners.WillClassify"):
            if self._within(parent):
                return parent
        return None

    @property
    def in_operating_cash_outflows(self):
        return self._within("cf.operating.Outflow")

    @property
    def in_investing_cash_flow_section(self):
        return self._within("cf.investing")

    @property
    def in_financing_cash_flow_section(self):
        return self._within("cf.financing")

    @property
    def in_comprehensive_income_section(self):
        return self._within("is.TCI")

    def find(self, label):
        """Resolve a normalized label by chart hierarchy, then apply fallbacks."""
        label = normalize_statement_label(label)
        if self.chart.ignored_item(label, statement_type=self.statement_type) is not None:
            return None
        candidates = self.chart.get_candidates(label, self.statement_type)
        if candidates:
            selected = self.sections.scope(list(candidates))
            return selected[0] if len(selected) == 1 else None
        overrides = (SOURCE_INCOME_ROWS if self.statement_type == "income_statement"
                     else SOURCE_CASH_FLOW_ROWS).get(self.pdf_hash, {})
        if label in overrides:
            return self.chart._items_by_id.get(overrides[label])
        item, _, _ = _find_statement_item(
            label, self.chart, self.statement_type, self.names,
            pdf_hash=self.pdf_hash, oci_group=self.oci_group,
            source_rows=SOURCE_CASH_FLOW_ROWS.get(self.pdf_hash, {}),
        )
        return item

    def observe_sections(self, label):
        """Resolve a consumed heading just like any other statement row."""
        return self.resolve_item_id(label)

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
        normalized_label_name = normalize_statement_label(normalized_label_name)
        self.last_ambiguity = None
        if self.chart.ignored_item(normalized_label_name, statement_type=self.statement_type) is not None:
            return None
        candidates = self.chart.get_candidates(normalized_label_name, self.statement_type)
        item = self.find(normalized_label_name)
        if candidates:
            # Resolve candidates sharing a normalized key by hierarchy only.
            item_id = item.item_id if item else None
        else:
            item_id = self._match_item_id(normalized_label_name, item)
            if normalized_label_name.lstrip("－-–—−") == "其他" and self.oci_group:
                item_id = _dynamic_other_item(self.chart, self.oci_group)
        if len(candidates) > 1 and item_id is None:
            self.last_ambiguity = ambiguity_message(
                normalized_label_name, self.sections.scope(list(candidates)), self.sections.stack,
            )
        self.sections.observe(item_id)
        return item_id

    def _match_item_id(self, label, item):
        """Resolve a matched statement row to its final context-aware item ID."""
        chart = self.chart
        item_id = item.item_id if item else None
        source_income_item_id = SOURCE_INCOME_ROWS.get(self.pdf_hash, {}).get(label)
        if source_income_item_id is not None:
            item_id = source_income_item_id
        if (self.statement_type == "cash_flow_statement"
                and "筹资活动" in label
                and "吸收投资收到的现金" in label):
            # A malformed Markdown row can concatenate the financing section
            # caption with its first cash inflow item.
            item_id = 'cf.financing.Inflow.EquityContributions'
        if (self.statement_type == "cash_flow_statement"
                and self.in_investing_cash_flow_section
                and not is_insurance_company(str(self.stock_code or ""))
                and not is_banking_company(str(self.stock_code or ""))
                and label not in SOURCE_CASH_FLOW_ROWS.get(self.pdf_hash, {})
                and not re.search(r"联营|合营", label)
                and not re.search(r"部分少数股权", label)
                and re.search(r"(?:收购|购买|取得).{0,12}支付的现金", label)):
            item_id = 'cf.investing.Outflow.SubsidiariesAcquisition'
        if (self.statement_type == "cash_flow_statement"
                and self.in_financing_cash_flow_section
                and 'cf.financing.Outflow.03' in chart._items_by_id
                and re.search(r"分配.{0,16}股利.{0,12}支付的现金", label)):
            item_id = 'cf.financing.Outflow.03'
        if self.in_comprehensive_income_section:
            if label == "归属于母公司股东":
                item_id = 'is.TCI.ParentOwners'
            elif label == "归属于少数股东":
                item_id = 'is.TCI.MinorityInterests'
        if (self.statement_type == "cash_flow_statement"
                and label == "子公司发行永续债收到的现金"):
            # This disclosure is included in 83.01.01 in some reports, rather
            # than being separate bond proceeds (83.01.04).
            item_id = None
        overrides = (SOURCE_INCOME_ROWS if self.statement_type == "income_statement"
                     else SOURCE_CASH_FLOW_ROWS).get(self.pdf_hash, {})
        return overrides.get(label, item_id)
