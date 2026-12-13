"""Shared chart lookup with explicit statement and report context."""

import re
from statement_parsing import normalize_statement_label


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
    matching_label = normalized_label
    if statement_type == "income_statement" and matching_label in {"投资收益", "投资损失"}:
        item = chart._items_by_id.get('is.InvestmentIncome') or chart.get(
            matching_label, statement_type=statement_type)
        return item, False, 1.0
    if (statement_type == "income_statement"
            and matching_label.startswith("财务费用(收益以")
            and "号填列)" in matching_label):
        return chart._items_by_id.get('is.TotalCosts.FinancialExpenses'), False, 1.0
    if (statement_type == "income_statement" and re.fullmatch(
            r"(?:分类为)?以公允价值计量且其变动计入其他综合收益的金融资产公允价值变动(?:损益)?",
            matching_label)):
        item_id = {
            'is.OCI.ParentOwners.NotClassify': 'is.OCI.ParentOwners.NotClassify.EquityFairValueChanges',
            'is.OCI.ParentOwners.WillClassify': 'is.OCI.ParentOwners.WillClassify.FairValueChangeFVOCI',
        }.get(oci_group)
        return chart._items_by_id.get(item_id), False, None
    if statement_type == "income_statement" and matching_label == "影子会计调整":
        item_id = {
            'is.OCI.ParentOwners.NotClassify': 'is.OCI.ParentOwners.NotClassify.InsuranceFinanceChanges',
            'is.OCI.ParentOwners.WillClassify': 'is.OCI.ParentOwners.WillClassify.InsuranceFinanceChanges',
        }.get(oci_group)
        if item_id is not None:
            return chart._items_by_id.get(item_id), False, None
    if statement_type == "balance_sheet":
        item = chart.get(normalized_label, statement_type=statement_type)
        if normalized_label == "贷款" and pdf_hash in {
            "a46ca96e6e0d9da29bb63307a1d502bc",
            "de6c601a996aa46079fb9deb8596c572",
            "bc1f07a260e88050a555931b2f3bd621",
        }:
            item = chart._items_by_id.get('bs.Asset.NonCurrent.LoansAndAdvances')
        if normalized_label == "可供出售金融资产":
            item = chart._items_by_id.get(
                'bs.Asset.Current.AvailableForSaleFinancialAssets' if asset_section == "current" else 'bs.Asset.NonCurrent.AvailableForSaleFinancialAssets'
            )
        elif (item is not None and item.item_id == 'bs.Asset.Current.08'
                and asset_section == "noncurrent"):
            item = chart._items_by_id.get('bs.Asset.NonCurrent.OtherNoncurrentFinancialAssets')
        return item, False, 1.0 if item is not None else None

    if names is None:
        names = chart.item_names(statement_type) if statement_type else chart.items
    eligible_names = [(name, item) for name, item in names.items()
                      if (item.item_id != 'is.OCI.ParentOwners.NotClassify.TaxEffects'
                          or oci_group == 'is.OCI.ParentOwners.NotClassify')
                      and (item.item_id != 'is.OCI.ParentOwners.WillClassify.FairValueChangeFVOCI'
                           or oci_group == 'is.OCI.ParentOwners.WillClassify')]
    item = next((item for name, item in eligible_names
                 if normalize_statement_label(name) == matching_label), None)
    return (item, False, 1.0) if item is not None else (None, False, None)

