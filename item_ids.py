"""Named line-item IDs shared by statement extraction and digestion."""

from item_id_utils import canonical_item_id


def stringify_item_ids(value, key=None):
    """Normalize historical item IDs at JSON boundaries, not amounts."""
    id_fields = {"item_id", "parent_id", "target", "k"}
    id_lists = {"children", "failed_item_ids", "missing_item_ids", "excluded_item_ids",
                "required_terms", "excluded_ids", "derived_items", "shifted_items"}
    if key in id_fields and value is not None:
        return canonical_item_id(value)
    if isinstance(value, dict):
        normalized = {}
        for name, child in value.items():
            normalized_name = name
            if isinstance(name, str):
                try:
                    normalized_name = canonical_item_id(name)
                except ValueError:
                    pass
            normalized[normalized_name] = stringify_item_ids(child, name)
        return normalized
    if isinstance(value, (list, tuple)):
        if key in id_lists:
            return [canonical_item_id(child) for child in value]
        return [stringify_item_ids(child) for child in value]
    return value

ROOT_ITEM_ID = "0"
UNMAPPED_ITEM_ID = '99.00.00.01'

# Balance sheet
ASSETS_ID = 'bs.Asset'
CURRENT_ASSETS_ID = 'bs.Asset.01'
CASH_ID = 'bs.Asset.01.01'
CURRENT_ASSETS_LOANS_ID = 'bs.Asset.01.39'
NONCURRENT_ASSETS_LOANS_ID = 'bs.Asset.02.01'

OTHER_RECEIVABLES_ITEM = ('bs.Asset.01.37', "其他应收款")
CURRENT_ASSETS_OTHER_RECEIVABLES_ID = OTHER_RECEIVABLES_ITEM[0]

CURRENT_ASSETS_TOTAL_ID = 'bs.Asset.02'
CURRENT_ASSETS_TOTAL_DETAIL_ID = 'bs.Asset.02.31'
CURRENT_ASSETS_OTHER_DETAIL_ID = 'bs.Asset.02.42'
LIABILITIES_ID = 'bs.Liability'
CURRENT_LIABILITIES_ID = 'bs.Liability.01'
CURRENT_LIABILITIES_LEASE_ID = 'bs.Liability.01.48'
NONCURRENT_LIABILITIES_LEASE_ID = 'bs.Liability.02.05'
EQUITY_ID = 'bs.Equity'
EQUITY_TOTAL_ID = 'bs.Equity.10'
SHARE_CAPITAL_ID = 'bs.Equity.10.01'
TREASURY_STOCK_ID = 'bs.Equity.10.03'
CAPITAL_RESERVE_ID = 'bs.Equity.10.04'
RETAINED_EARNINGS_ID = 'bs.Equity.10.07'
OTHER_EQUITY_DETAIL_ID = 'bs.Equity.10.08'
OTHER_EQUITY_TOTAL_ID = 'bs.Equity.10.09'
RECEIVABLES_TOTAL_ID = 'bs.Asset.01.16'
RECEIVABLE_NOTES_ID = 'bs.Asset.01.17'
RECEIVABLE_ACCOUNTS_ID = 'bs.Asset.01.18'
RECEIVABLE_COMPONENT_IDS = (RECEIVABLE_NOTES_ID, RECEIVABLE_ACCOUNTS_ID)
CURRENT_ASSETS_AMBIGUOUS_IDS = ('bs.Asset.01.28.01', 'bs.Asset.01.28.02')
CURRENT_LIABILITIES_AMBIGUOUS_IDS = ('bs.Liability.01.35.01', 'bs.Liability.01.35.02')

# Income statement
OPERATING_REVENUE_ID = 'is.TotalRevenue'
OPERATING_REVENUE_DETAIL_ID = 'is.TotalRevenue.01'
OPERATING_COST_ID = 'is.42'
OPERATING_COST_DETAIL_ID = 'is.42.01'
INVESTMENT_INCOME_ID = 'is.44'
FAIR_VALUE_CHANGE_ID = 'is.47'
CREDIT_IMPAIRMENT_ID = 'is.48'
ASSET_IMPAIRMENT_TOTAL_ID = 'is.49'
ASSET_DISPOSAL_INCOME_ID = 'is.50'
OPERATING_PROFIT_ID = 'is.51'
NON_OPERATING_INCOME_ID = 'is.52'
NON_OPERATING_EXPENSE_ID = 'is.53'
PROFIT_BEFORE_TAX_ID = 'is.54'
INCOME_TAX_ID = 'is.55'
NET_PROFIT_ID = 'is.56'
OTHER_COMPREHENSIVE_TOTAL_ID = 'is.57'
COMPREHENSIVE_INCOME_ID = 'is.58'
NET_PROFIT_OPERATIONS_CURRENT_ID = 'is.56.01.01'
NET_PROFIT_OPERATIONS_NONCONTROLLING_ID = 'is.56.01.03'
NET_PROFIT_OPERATIONS_ID = 'is.56.01'
NET_PROFIT_OWNERSHIP_CURRENT_ID = 'is.56.02.01'
NET_PROFIT_OWNERSHIP_NONCONTROLLING_ID = 'is.56.02.03'
NET_PROFIT_OWNERSHIP_ID = 'is.56.02'
OTHER_COMPREHENSIVE_INCOME_ID = 'is.57.01'
OTHER_COMPREHENSIVE_INCOME_NONCONTROLLING_ID = 'is.57.03'
OTHER_COMPREHENSIVE_GROUP_CURRENT_ID = 'is.57.01.01'
OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID = 'is.57.01.03'
NONRECLASSIFIABLE_OCI_FAIR_VALUE_ID = 'is.57.01.01.05'
NONRECLASSIFIABLE_OCI_TAX_EFFECT_ID = 'is.57.01.01.09'
NONRECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID = 'is.57.01.01.11'
RECLASSIFIABLE_OCI_FAIR_VALUE_ID = 'is.57.01.03.23'
RECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID = 'is.57.01.03.25'
COMPREHENSIVE_INCOME_OWNERS_ID = 'is.58.01'
COMPREHENSIVE_INCOME_NONCONTROLLING_ID = 'is.58.03'
FINANCE_INCOME_ID = 'is.42.25'
FINANCE_INCOME_DETAIL_ID = 'is.42.25.01'
INTEREST_INCOME_ID = 'is.42.25.03'
ASSET_IMPAIRMENT_LOSS_ID = 'is.42.27'
OTHER_OPERATING_INCOME_ID = 'is.43'
OTHER_OPERATING_EXPENSE_ID = 'is.45'
EXCHANGE_GAIN_LOSS_ID = 'is.46'
ASSET_DISPOSAL_LOSS_ID = 'is.49'
PROFIT_ADJUSTMENT_IDS = tuple(f'is.{item_id}' for item_id in range(43, 51))
EPS_ID = 'is.59.01'
EPS_DILUTED_ID = 'is.59.03'
PER_SHARE_ITEMS_ID = 'is.59'

# Cash flow statement
OPERATING_CASH_FLOW_ID = 'cf.81'
INVESTING_CASH_FLOW_ID = 'cf.82'
FINANCING_CASH_FLOW_ID = 'cf.83'
OTHER_CASH_FLOW_ID = 'cf.84'
NET_CASH_INCREASE_ID = 'cf.85'
OPENING_CASH_ID = 'cf.86'
CLOSING_CASH_ID = 'cf.87'
HELD_FOR_SALE_CASH_ADJUSTMENT_ID = 'cf.87.01'
CASH_FLOW_DETAIL_PARENTS = ('cf.81.01', 'cf.81.02', 'cf.82.01', 'cf.82.02', 'cf.83.01', 'cf.83.02')
CASH_FLOW_NET_PARENTS = (OPERATING_CASH_FLOW_ID, INVESTING_CASH_FLOW_ID, FINANCING_CASH_FLOW_ID)
MINORITY_INTEREST_OPERATING_ID = 'cf.83.01.01.01'
MINORITY_INTEREST_OPERATING_PARENT_ID = 'cf.83.01.01'
MINORITY_INTEREST_FINANCING_ID = 'cf.83.02.03.01'
MINORITY_INTEREST_FINANCING_PARENT_ID = 'cf.83.02.03'
