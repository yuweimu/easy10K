"""Context-aware income and cash-flow item resolution."""

import re
from statement_item_matching import _find_statement_item
from statement_parsing import normalize_statement_label
from digest_cli import is_banking_company, is_insurance_company
from line_item_chart import LineItem
from statement_report_rules import SOURCE_CASH_FLOW_ROWS, SOURCE_INCOME_ROWS
from statement_resolution_context import AccountingSections, ambiguity_message
from item_id_utils import is_item_descendant, item_id_child


def _dynamic_other_item(chart, parent_id):
    """Resolve the context-specific ``其他`` child for a statement parent."""
    item_id = item_id_child(parent_id, "99")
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
        self.sections = AccountingSections(chart)
        self.presentation = None
        self.last_ambiguity = None
        self.financing_instrument = None
        self.active_income_parent_id = None
        self.oci_group = None
        self.in_operating_costs = False
        self.in_comprehensive_income_section = False
        self.in_cash_reconciliation = False
        self.in_cash_reconciliation_totals = False
        self.in_operating_cash_outflows = False
        self.in_investing_cash_flow_section = False
        self.in_financing_cash_flow_section = False

    def find(self, label):
        overrides = (SOURCE_INCOME_ROWS if self.statement_type == "income_statement"
                     else SOURCE_CASH_FLOW_ROWS).get(self.pdf_hash, {})
        if label in overrides:
            item = self.chart._items_by_id.get(overrides[label])
            return item if item and self.sections.scope([item]) else None
        item, _, _ = _find_statement_item(
            label, self.chart, self.statement_type, self.names,
            pdf_hash=self.pdf_hash, oci_group=self.oci_group,
            source_rows=SOURCE_CASH_FLOW_ROWS.get(self.pdf_hash, {}),
        )
        candidates = self.chart.get_candidates(label, self.statement_type)
        if len(candidates) < 2:
            return item if item and self.sections.scope([item]) else None
        selected = self._context_candidates(self.sections.scope(list(candidates)))
        return selected[0] if len(selected) == 1 else None

    def _context_candidates(self, candidates):
        if self.statement_type == "cash_flow_statement":
            if self.financing_instrument == "debt" and any(item.item_id == 'cf.financing.Inflow.04' for item in candidates):
                return [item for item in candidates if item.item_id == 'cf.financing.Inflow.04']
            return self.sections.scope(candidates)
        # Detail sections take precedence over the broad statement presentation.
        parent = self.oci_group or self.active_income_parent_id
        if parent is not None:
            scoped = [candidate for candidate in candidates
                      if is_item_descendant(candidate.item_id, parent)]
            if scoped:
                return scoped
        # These are alternative accounting presentations, not interchangeable
        # aliases. Infer the presentation from independently identified captions.
        alternatives = (
            ('is.TotalRevenue.11', 'is.44'), ('is.TotalRevenue.11.01', 'is.44.01'), ('is.TotalRevenue.15', 'is.47'), ('is.TotalRevenue.17', 'is.45'),
            ('is.TotalRevenue.21', 'is.50'), ('is.TotalCosts.29', 'is.48'), ('is.TotalRevenue.07.04', 'is.TotalCosts.05'), ('is.TotalRevenue.03.03', 'is.TotalCosts.03'),
        )
        ids = {candidate.item_id for candidate in candidates}
        for banking, general in alternatives:
            if {banking, general} <= ids and self.presentation is not None:
                wanted = banking if self.presentation == "banking" else general
                return [candidate for candidate in candidates if candidate.item_id == wanted]
        if {'is.TotalCosts.27', 'is.49'} <= ids and self.presentation is not None:
            wanted = 'is.TotalCosts.27' if self.in_operating_costs or self.presentation == "banking" else 'is.49'
            return [candidate for candidate in candidates if candidate.item_id == wanted]
        if {'is.TotalRevenue.03', 'is.TotalRevenue.03.01', 'is.TotalCosts.25.03'} <= ids and self.presentation is not None:
            return [candidate for candidate in candidates if candidate.item_id == 'is.TotalRevenue.03']
        return candidates

    def _update_income_section(self, item_id, label):
        if item_id is None:
            return
        candidates = self.chart.get_candidates(label, self.statement_type)
        self.sections.observe(item_id, can_open=len(candidates) <= 1)
        self.active_income_parent_id = next(
            (parent for parent in reversed(self.sections.stack) if len(str(parent)) > 2), None)
        if len(candidates) <= 1:
            if "银行" in label and "非银行" not in label:
                self.presentation = "banking"
            elif label in {"营业总收入", "营业总成本", "营业收入", "营业成本"} or "非银行" in label:
                self.presentation = "general"

    def observe_sections(self, normalized_label_name):
        if self.statement_type == "income_statement":
            heading = normalized_label_name.rstrip(":")
            if heading in {"银行业务", "银行业务收入", "非银行业务", "非银行业务收入"}:
                self.presentation = "general" if heading.startswith("非银行") else "banking"
                self.sections.stack.clear()
                self.active_income_parent_id = None
                self.oci_group = None
        if self.statement_type == "cash_flow_statement":
            for caption, parent in (("经营活动", 'cf.operating'), ("投资活动", 'cf.investing'), ("筹资活动", 'cf.financing')):
                if re.search(caption + r"(?:产生|使用)的现金流量", normalized_label_name):
                    self.sections.observe(parent)
                    self.financing_instrument = None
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
        self.observe_sections(normalized_label_name)
        self.last_ambiguity = None
        item = self.find(normalized_label_name)
        item_id = self._match_item_id(normalized_label_name, item)
        # Apply the same gate after report-specific and heuristic remapping.
        # Overrides may choose an ID, but cannot open its parent implicitly.
        if item_id is not None:
            resolved = chart._items_by_id.get(item_id)
            if resolved is None or not self.sections.scope([resolved]):
                item_id = None
        candidates = chart.get_candidates(normalized_label_name, self.statement_type)
        if len(candidates) > 1 and item_id is None:
            self.last_ambiguity = ambiguity_message(normalized_label_name, candidates, {
                "sections": self.sections.stack, "presentation": self.presentation,
                "oci": self.oci_group,
            })
        if self.statement_type == "income_statement":
            source_override = normalized_label_name in SOURCE_INCOME_ROWS.get(self.pdf_hash, {})
            if (not source_override and item_id is not None
                    and normalized_label_name == "资产减值损失" and self.in_operating_costs):
                item_id = 'is.TotalCosts.27'
            if normalized_label_name.lstrip("－-–—−") == "其他" and self.oci_group in ('is.OCI.01.01',
                                                    'is.OCI.01.03'):
                item_id = _dynamic_other_item(chart, self.oci_group)
                if not self.sections.scope([chart._items_by_id[item_id]]):
                    item_id = None
            normalized_oci_heading = normalize_statement_label(normalized_label_name)
            if "不能重分类进损益的其他综合收益" in normalized_oci_heading:
                # Some OCR/manual tables join an OCI subsection heading to
                # the first detail row; retain that subsection for following
                # context-sensitive disclosures such as shadow accounting.
                self.oci_group = 'is.OCI.01.01'
            elif "将重分类进损益的其他综合收益" in normalized_oci_heading:
                self.oci_group = 'is.OCI.01.03'
            elif item_id in ('is.OCI.01.01',
                             'is.OCI.01.03'):
                self.oci_group = item_id
            elif (self.oci_group is not None and item_id is not None
                  and not is_item_descendant(item_id, self.oci_group)):
                self.oci_group = None
            self.in_operating_costs = item_id is not None and (
                item_id == 'is.TotalCosts' or is_item_descendant(item_id, 'is.TotalCosts')
            )
            if item_id is not None and not self.sections.scope([chart._items_by_id[item_id]]):
                item_id = None
            self._update_income_section(item_id, normalized_label_name)
        elif item_id is not None:
            self.sections.observe(item_id, can_open=len(candidates) <= 1)
            if len(candidates) <= 1:
                self.financing_instrument = "debt" if item_id == 'cf.financing.Inflow.04' else None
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
            item_id = 'cf.financing.Inflow.01'
            self.in_financing_cash_flow_section = True
        if self.statement_type == "cash_flow_statement":
            if item_id == 'cf.operating.Inflow':
                self.in_operating_cash_outflows = True
            elif (item_id in ('cf.operating', 'cf.operating.Outflow')
                  or self.in_investing_cash_flow_section
                  or self.in_financing_cash_flow_section):
                self.in_operating_cash_outflows = False
            if self.in_operating_cash_outflows and item_id == 'cf.operating.Inflow.03':
                # Some reports retain a net-increase deposit caption in the
                # outflow section. Preserve its signed amount in that subtotal.
                item_id = 'cf.operating.Outflow.21'
        if (self.statement_type == "cash_flow_statement"
                and self.in_investing_cash_flow_section
                and not is_insurance_company(str(self.stock_code or ""))
                and not is_banking_company(str(self.stock_code or ""))
                and label not in SOURCE_CASH_FLOW_ROWS.get(self.pdf_hash, {})
                and not re.search(r"联营|合营", label)
                and not re.search(r"部分少数股权", label)
                and re.search(r"(?:收购|购买|取得).{0,12}支付的现金", label)):
            item_id = 'cf.investing.Outflow.07'
        if (self.statement_type == "cash_flow_statement"
                and self.in_financing_cash_flow_section
                and 'cf.financing.Outflow.03' in chart._items_by_id
                and re.search(r"分配.{0,16}股利.{0,12}支付的现金", label)):
            item_id = 'cf.financing.Outflow.03'
        if item_id == 'is.TCI':
            self.in_comprehensive_income_section = True
        elif (self.in_comprehensive_income_section
              and label not in {"归属于母公司股东", "归属于少数股东"}
              and item_id not in {'is.TCI.01',
                                  'is.TCI.03'}):
            self.in_comprehensive_income_section = False
        if self.in_comprehensive_income_section:
            if label == "归属于母公司股东":
                item_id = 'is.TCI.01'
            elif label == "归属于少数股东":
                item_id = 'is.TCI.03'
        if (self.statement_type == "cash_flow_statement"
                and label == "子公司发行永续债收到的现金"):
            # This disclosure is included in 83.01.01 in some reports, rather
            # than being separate bond proceeds (83.01.04).
            item_id = None
        overrides = (SOURCE_INCOME_ROWS if self.statement_type == "income_statement"
                     else SOURCE_CASH_FLOW_ROWS).get(self.pdf_hash, {})
        return overrides.get(label, item_id)
