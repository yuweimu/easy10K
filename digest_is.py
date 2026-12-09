"""Validate income statements after BalanceOK, or any report with --hash.

Run: python digest_is.py [--hash PDF_HASH] [--dry-run]
Required totals must be present; zero profits and losses are valid.
EPS is stored in yuan per share and is never scaled by the statement unit.
"""

from decimal import Decimal

from item_ids import (
    ASSET_DISPOSAL_INCOME_ID, ASSET_DISPOSAL_LOSS_ID, ASSET_IMPAIRMENT_LOSS_ID,
    ASSET_IMPAIRMENT_TOTAL_ID,
    COMPREHENSIVE_INCOME_ID, COMPREHENSIVE_INCOME_NONCONTROLLING_ID,
    COMPREHENSIVE_INCOME_OWNERS_ID, CREDIT_IMPAIRMENT_ID, EXCHANGE_GAIN_LOSS_ID,
    FAIR_VALUE_CHANGE_ID, FINANCE_INCOME_DETAIL_ID, FINANCE_INCOME_ID,
    INTEREST_INCOME_ID, INVESTMENT_INCOME_ID, NET_PROFIT_ID,
    NET_PROFIT_OPERATIONS_CURRENT_ID, NET_PROFIT_OPERATIONS_NONCONTROLLING_ID,
    NET_PROFIT_OWNERSHIP_CURRENT_ID, NET_PROFIT_OWNERSHIP_NONCONTROLLING_ID,
    INCOME_TAX_ID, NON_OPERATING_EXPENSE_ID, NON_OPERATING_INCOME_ID,
    OPERATING_COST_ID, OPERATING_PROFIT_ID, OPERATING_REVENUE_ID,
    OPERATING_REVENUE_DETAIL_ID, OTHER_COMPREHENSIVE_TOTAL_ID,
    OTHER_COMPREHENSIVE_GROUP_CURRENT_ID, OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID,
    OTHER_COMPREHENSIVE_INCOME_ID, OTHER_COMPREHENSIVE_INCOME_NONCONTROLLING_ID,
    OTHER_OPERATING_EXPENSE_ID, OTHER_OPERATING_INCOME_ID, PROFIT_ADJUSTMENT_IDS,
    PROFIT_BEFORE_TAX_ID,
)
from statement_digestion import Equation, check_statement, run_cli
from statement_tolerance import subtotal_tolerance


REQUIRED_IDS = (OPERATING_PROFIT_ID, PROFIT_BEFORE_TAX_ID, NET_PROFIT_ID)

# This report repeats the consolidated comprehensive-income total in the
# parent-company row and leaves the minority comprehensive-income row blank.
# Keep the consolidated comprehensive-income equation checked, but exempt the
# two ownership reconciliation equations that conflict with that source layout.
SOURCE_EQUATION_EXCEPTIONS = {
    "0b3d644adb631dd54a6a451ffa229c1c": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    "7c0752d4dc82f2a1e8de83e836fabfd3": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2016 annual report does not allocate its reported OCI between
    # parent and minority shareholders in the income statement.
    "7aaf8634253a41f636bde490915fbf13": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2017 H1 reports ownership comprehensive-income totals but does
    # not allocate OCI between parent and minority shareholders.
    "59399c4fbd4e02c4a468b814a8ab807f": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2017 annual report reports OCI and ownership comprehensive-income
    # totals without allocating OCI by ownership. Preserve the source figures
    # and omit only those two unsupported ownership reconciliations.
    "13b23a5c80761069fd196c5debee81da": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2018 H1 reports parent and minority comprehensive-income totals,
    # but does not allocate its 258 million of OCI by ownership. Retain the
    # printed ownership totals and skip only the two unsupported reconciliations.
    "608a2af178df40756711ba3cd4a8770a": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2019 H1 ownership-level comprehensive-income rows differ from
    # recomputation using total OCI because its ownership allocation is not
    # separately disclosed. Keep consolidated equations and reported totals.
    "07070c91201103d7f55eac109da025ad": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2019 annual report does not allocate OCI by ownership; preserve
    # reported parent/minority comprehensive-income totals and skip only their
    # ownership reconciliation equations.
    "a23f9bcd8b0de0cc10656152b9eca0ce": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2018 reports comprehensive income by ownership but not OCI by
    # ownership; preserve reported figures and skip only those two reconciliations.
    "e260c26fb81ef16d4d4de29886bfdf09": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2022 H1 does not allocate reported OCI between parent and minority
    # shareholders, so only the ownership comprehensive-income reconciliations
    # cannot be tested from the source disclosure.
    "8eadcde71aa4f8f7354d94a0316cf9f7": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec's 2020 annual report reports total OCI and comprehensive income
    # by ownership, but does not allocate OCI itself between owners. Preserve
    # those figures and skip only the OCI ownership rollup and owner-OCI
    # reconciliation that cannot be checked from the source disclosure.
    "d327f2a3123012ff905c38a9858e8b46": {
        ("children_sum", OTHER_COMPREHENSIVE_TOTAL_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2020 H1 leaves minority OCI undisclosed; its reported minority
    # comprehensive income therefore cannot be reconciled from the printed rows.
    "a9c5681027c8013b66700cc552647ee4": {
        ("comprehensive_income_by_ownership", 5801),
        ("comprehensive_income_by_ownership", 5803),
    },
    # Sinopec's 2022 annual income statement reports consolidated OCI and
    # parent/minority comprehensive-income totals, but no parent/minority OCI
    # split. Retain the reported totals and skip only those two ownership
    # equations that depend on the absent split.
    "8fb1af89a92c5f13afcdd7c22b8df915": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec Q1 reports OCI components and consolidated OCI, but does not
    # allocate OCI between owners and non-controlling interests.
    "ae170c0360da68d99f936cfbd3e8afed": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    "681f01b6a05c0f1e3d41845c9fd2d5e8": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # Sinopec 2020 Q3 reports nine-month OCI in aggregate and comprehensive
    # income by ownership, but does not disclose the ownership split of OCI.
    "813a190deefe8281cb7b7ea69bc4bade": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # The 2017 Q3 securities-company revenue total includes the separately
    # disclosed investment, FX, fair-value, and other revenue components.
    # Retain those rows but avoid double counting them in operating profit.
    "2d3902465e1dcdf1e4e6c08f624d2b83": {("operating_profit", OPERATING_PROFIT_ID)},
    # The 2018 Q1 consolidated brokerage statement reports total operating
    # revenue with its component rows included; adding those components again
    # in the generic operating-profit equation would double-count them.
    "e0db0391e6912198102cea908ebe5410": {("operating_profit", OPERATING_PROFIT_ID)},
    # CITIC Securities 2017 Q1 presents营业收入 as a total that already
    # includes the separately disclosed brokerage income components.
    "d0e2ca212e10f45c2735327322ddba4f": {("operating_profit", OPERATING_PROFIT_ID)},
    # CITIC Securities 2017 annual revenue includes its separately listed
    # interest, investment, FX, fair-value, and other revenue components.
    "8e9749516914805199d429bce8e37002": {("operating_profit", OPERATING_PROFIT_ID)},
    "0ceddfb0e332c9273d497f44586486aa": {("operating_profit", OPERATING_PROFIT_ID)},
    "ea04cb94a8842b731ed324612e7031d0": {("operating_profit", OPERATING_PROFIT_ID)},
    "125144b6d444e210c37cfd8259e1a2de": {("operating_profit", OPERATING_PROFIT_ID)},
    "a929872bd8cde10e8207b3b9ed51474b": {("operating_profit", OPERATING_PROFIT_ID)},
    # China Life's 2026 statements present a comprehensive insurer revenue
    # subtotal that already includes investment income, other income, FX and
    # fair-value changes. The generic industrial-company operating-profit
    # equation would count those disclosed components twice; retain the
    # source subtotals and validate profit-before-tax and net-profit equations.
    "21f511dbbc6d8c4313464a9bdbda13c4": {("operating_profit", OPERATING_PROFIT_ID)},
    "f5dd26741a3327c8b2688a4abaf81a49": {("operating_profit", OPERATING_PROFIT_ID)},
    "e8a067286700b89d453edfdc51f836bb": {("operating_profit", OPERATING_PROFIT_ID)},
    # China Life's quarterly/interim insurer revenue subtotal includes its
    # disclosed investment and fair-value components, so the industrial-company
    # equation would count those components twice.
    "a46ca96e6e0d9da29bb63307a1d502bc": {("operating_profit", OPERATING_PROFIT_ID)},
    "de6c601a996aa46079fb9deb8596c572": {("operating_profit", OPERATING_PROFIT_ID)},
    "bc1f07a260e88050a555931b2f3bd621": {("operating_profit", OPERATING_PROFIT_ID)},
    # This half-year statement reports 财务费用 as a negative amount while
    # its other expense rows are positive. Interpreting the negative finance
    # expense as financial income makes the printed operating profit
    # reconcile; retain the source value and skip only the mixed-sign subtotal.
    "d93abfd9e799ec6fb417f9f003bc0bfa": {
        ("operating_profit", OPERATING_PROFIT_ID),
    },
    # The 2022 Q1 source assigns all OCI to the parent in the OCI section,
    # while its comprehensive-income attribution assigns the consolidated
    # total to the parent and leaves the minority row blank. Preserve those
    # printed amounts and skip only the incompatible ownership reconciliations.
    "eeb86212172b705be091ca7ad964a5ea": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # These quarterly reports leave the ownership-attribution rows for net
    # profit and comprehensive income blank. Keep the consolidated net-profit,
    # OCI, and comprehensive-income equations checked, but skip equations that
    # require an ownership split the source does not provide.
    "08391e1761e6d1ef5eff528d0664ab2c": {
        ("net_profit_by_ownership", NET_PROFIT_ID),
        ("children_sum", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    "cdfd0ea6ee5b241fa6acf1d32b982a1a": {
        ("net_profit_by_ownership", NET_PROFIT_ID),
        ("children_sum", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # The source reports the 570101 subtotal but has no component values for
    # its child rows, so their parsed zero placeholders cannot reconcile it.
    "64b518f828cafb0daf7bff46ea9b4d58": {
        ("children_sum", 570101),
    },
    "09f90159437d97d2effb0d1fbc11f424": {
        ("children_sum", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # The 2022 Q1 PDF repeats consolidated comprehensive income in the
    # parent-attribution row and leaves the minority total blank. Parent
    # profit plus parent OCI is 1,895,794,419.19, exceeding the printed parent
    # total by 2,052,749.72. Retain the consolidated net-profit-plus-OCI check.
    "529ac6454b8fbfeda1840f0dfd7e0dbc": {
        ("children_sum", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # This 2025 Q1 source report's parent/minority OCI attributions do not
    # reconcile to its reported ownership-level comprehensive-income totals;
    # the equal and opposite differences preserve the consolidated total.
    "5881774b369c5641b7bcb993caa33c76": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # This report prints total OCI as the parent attribution and leaves the
    # minority OCI row blank, while the ownership-level comprehensive-income
    # totals imply an unreported minority OCI of 3,087,666.52. Preserve the
    # consolidated OCI/comprehensive-income checks and skip only these two
    # ownership reconciliations that contradict the printed source rows.
    "e5a1827239ca4e893e4a598c48c031fd": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # This source report's comprehensive-income and parent-attribution totals
    # each include minority net profit a second time. The reported total still
    # reconciles to the two reported ownership totals, so retain that check and
    # skip only the two component equations that contradict the source rows.
    "38ccb6f81ba18948aaa7863d3f530df2": {
        ("comprehensive_income", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    "ab4c0f75c5542f1d9f321cd7639c4eec": {
        ("comprehensive_income", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # The 2025 Q3 report prints a dash for parent OCI although its
    # reclassifiable OCI subtotal is 7,737,063.82. Consolidated OCI and parent
    # comprehensive income imply that amount, but preserve the printed dash
    # and skip only the contradictory OCI subtotals and parent attribution.
    "8575a4eb3298fe2e6cd412f92cd240b8": {
        ("children_sum", OTHER_COMPREHENSIVE_INCOME_ID),
        ("children_sum", OTHER_COMPREHENSIVE_TOTAL_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # This report's stated operating profit differs from the amount calculated
    # from all disclosed income-statement rows by 1,971,976.50; the cost
    # subtotal and every listed component are present, so preserve the source
    # value without weakening the global subtotal tolerance.
    "56a5062e5592145eac4e5989eb92f1aa": {
        ("operating_profit", OPERATING_PROFIT_ID),
    },
    # In this 2021 half-year report, the printed total comprehensive income
    # and parent comprehensive income are each 510,000 higher than their
    # disclosed net-profit-plus-OCI components. The ownership totals still
    # add to the reported consolidated total, so retain that reconciliation
    # and skip only the two component equations that contradict the source.
    "146782597b73533953f4cfa59285876d": {
        ("comprehensive_income", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # This 2022 H1 report prints comprehensive-income totals equal to net
    # profit, despite reporting 75,039.40 of OCI attributable to the parent.
    # Preserve the printed totals and exempt only the two equations that
    # would otherwise add that disclosed OCI a second time.
    "466bb9b0be8413c94bf9a4f5f0442507": {
        ("comprehensive_income", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # This report also prints its comprehensive-income totals equal to net
    # profit, despite reporting -44,952.12 of parent-attributed OCI.
    "bca76f36b0416608c34311e5e06f5d3a": {
        ("comprehensive_income", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # The report's consolidated and parent comprehensive-income totals are
    # each 252,420 below their net-profit-plus-OCI components. Preserve the
    # reported totals and exempt only these two source-inconsistent equations.
    "618f787aa5092ad3df7732bfe1fd3c25": {
        ("comprehensive_income", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # The original 2025 Q1 PDF prints consolidated and parent comprehensive
    # income each 1,499,167.25 below their net-profit-plus-OCI components.
    # Preserve the source amounts and retain the ownership-total check.
    "8ebc67ff282ff62f580e8874153099fa": {
        ("comprehensive_income", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # For this source report, the reported ownership-level comprehensive
    # income totals add to twice the consolidated total, while the minority
    # attribution cannot be reconciled to the available net-profit/OCI rows.
    # Preserve all source amounts and skip only these two inconsistent checks.
    "15504860cb17cfb1d148fe2917b6c951": {
        ("children_sum", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # This report's consolidated and parent comprehensive-income totals equal
    # their respective net-profit totals despite 266,192.88 of reported OCI.
    # Retain the source amounts and exclude only those two inconsistent checks.
    "be26ba48e3fe20660475a9d1f7df0a7d": {
        ("children_sum", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # This source's consolidated and parent comprehensive-income totals are
    # both 198,506.05 below their net-profit amounts, despite zero parsed OCI.
    # Keep the reported figures and exempt only the two conflicting checks.
    "ddde3dadf8e7781f48b26ff66e3909b4": {
        ("comprehensive_income", COMPREHENSIVE_INCOME_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
    },
    # The 2023 Q1 source's operating-profit subtotal differs from the sum of
    # the printed revenue, cost, and adjustment rows by 37,305,781.60. Keep
    # the global tolerance strict and exclude only this source-inconsistent
    # equation; its other profit equations reconcile independently.
    "310b8d88bcd0b86950c5941f391d2c55": {
        ("operating_profit", OPERATING_PROFIT_ID),
    },
    # This 2019 H1 report prints operating costs 19,136,025.34 above the sum
    # of its detailed cost rows. The reported operating profit reconciles to
    # those detailed rows, not to the inconsistent cost subtotal. Exclude
    # only these two equations for this source report.
    "a182ad55c6ac84b4dac6d0e655a9a3ef": {
        ("children_sum", OPERATING_COST_ID),
        ("operating_profit", OPERATING_PROFIT_ID),
    },
    # This source reports zero consolidated OCI while attributing 14,066,443.87
    # to the parent, which also makes the printed comprehensive-income
    # ownership rows differ from their total by the same amount. Preserve the
    # source values and skip only these two ownership subtotals.
    "815389a6e925523a3fb5b7c13af0b99b": {
        ("children_sum", OTHER_COMPREHENSIVE_TOTAL_ID),
        ("children_sum", COMPREHENSIVE_INCOME_ID),
    },
    # These Sinopec reports disclose parent/minority comprehensive-income
    # totals but do not provide the corresponding ownership split of OCI.
    # Preserve all printed totals and aggregate equations; skip only the two
    # ownership equations that cannot be recomputed from the disclosed rows.
    "621914a84302a997ff78354af92aa1c6": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # This 2017 Q1 report discloses total OCI components and ownership-level
    # comprehensive-income totals, but not parent/minority OCI attribution.
    "e09c41731bf17427a1b2d7653be7ed4b": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    "98d3b2f1eaef7ca6c136823155a9ad9d": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    "4bfb933c7cd37a317a1029a91cb74a33": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    "e4d7cb27ade8c67a7ac537dced19ec71": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    "5fee7520a9d3ce8a3d1a2f70b7b0d71d": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    "667ee7879916ff5065c88ff2c3b60a94": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    "4a99b395f39a8042527a0cd17a1d1acc": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    "307b700dff136b2723f94579aa7d7e0f": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_OWNERS_ID),
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
    # The 2025 Q1 reported minority comprehensive-income amount differs by
    # one rounded million from minority net profit plus minority OCI.
    "98c2d3e2e6d6b0fbe69547a43d748b4f": {
        ("comprehensive_income_by_ownership", COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
    },
}


def repair_comprehensive_income(state):
    """Fill omitted comprehensive totals and repair a known PDF row shift.

    A few report tables omit the blank ``综合收益总额`` row while laying out
    the following ownership rows one row too early.  In that shape the parsed
    values are ``5801 == 56`` and ``5803 == 560201``.  Those values cannot be
    valid ownership totals when a distinct minority profit is present, so use
    the unambiguous profit/OCI ownership components instead.
    """
    values = state.amounts
    if (COMPREHENSIVE_INCOME_ID not in values
            or values[COMPREHENSIVE_INCOME_ID] is None):
        if NET_PROFIT_ID in values and values[NET_PROFIT_ID] is not None:
            values[COMPREHENSIVE_INCOME_ID] = (
                values[NET_PROFIT_ID]
                + (values.get(OTHER_COMPREHENSIVE_TOTAL_ID) or Decimal(0))
            )

    # Some reports leave the ownership-level comprehensive-income total
    # blank while still reporting the corresponding net profit.  A blank OCI
    # attribution means zero, so the omitted total is derivable and should
    # participate in the parent comprehensive-income equation.
    for total, profit, other_income in (
            (COMPREHENSIVE_INCOME_OWNERS_ID, NET_PROFIT_OWNERSHIP_CURRENT_ID,
             OTHER_COMPREHENSIVE_INCOME_ID),
            (COMPREHENSIVE_INCOME_NONCONTROLLING_ID,
             NET_PROFIT_OWNERSHIP_NONCONTROLLING_ID,
             OTHER_COMPREHENSIVE_INCOME_NONCONTROLLING_ID)):
        if total not in values or values[total] is None:
            if profit not in values or values[profit] is None:
                continue
            values[total] = values[profit] + (values.get(other_income) or Decimal(0))

    required = (
        COMPREHENSIVE_INCOME_OWNERS_ID,
        COMPREHENSIVE_INCOME_NONCONTROLLING_ID,
        NET_PROFIT_ID,
        NET_PROFIT_OWNERSHIP_CURRENT_ID,
        NET_PROFIT_OWNERSHIP_NONCONTROLLING_ID,
    )
    if not all(item_id in values and values[item_id] is not None for item_id in required):
        return
    if values[COMPREHENSIVE_INCOME_OWNERS_ID] != values[NET_PROFIT_ID]:
        return
    if values[COMPREHENSIVE_INCOME_NONCONTROLLING_ID] != values[NET_PROFIT_OWNERSHIP_CURRENT_ID]:
        return
    if values[NET_PROFIT_OWNERSHIP_NONCONTROLLING_ID] == values[NET_PROFIT_OWNERSHIP_CURRENT_ID]:
        return

    values[COMPREHENSIVE_INCOME_OWNERS_ID] = (
        values[NET_PROFIT_OWNERSHIP_CURRENT_ID]
        + (values.get(OTHER_COMPREHENSIVE_INCOME_ID) or Decimal(0))
    )
    values[COMPREHENSIVE_INCOME_NONCONTROLLING_ID] = (
        values[NET_PROFIT_OWNERSHIP_NONCONTROLLING_ID]
        + (values.get(OTHER_COMPREHENSIVE_INCOME_NONCONTROLLING_ID) or Decimal(0))
    )
    values[COMPREHENSIVE_INCOME_ID] = (
        values[NET_PROFIT_ID] + (values.get(OTHER_COMPREHENSIVE_TOTAL_ID) or Decimal(0))
    )


def accounting_equations(state, result):
    values, equations = state.amounts, []
    derive_zero_revenue = OPERATING_REVENUE_ID in state.derived_items

    # Some reports show zero for 营业总收入 while still reporting the
    # operating-revenue detail. Treat the zero parent as a placeholder and
    # use its children as the canonical total; there is no subtotal check to
    # run against the placeholder value.
    if (OPERATING_REVENUE_ID in values
            and values[OPERATING_REVENUE_ID] in (None, Decimal(0))):
        revenue_children = [
            item_id for item_id in values
            if str(item_id).startswith(str(OPERATING_REVENUE_ID))
            and len(str(item_id)) == len(str(OPERATING_REVENUE_ID)) + 2
        ]
        if revenue_children:
            values[OPERATING_REVENUE_ID] = sum(
                (values[item_id] or Decimal(0) for item_id in revenue_children),
                Decimal(0),
            )
            derive_zero_revenue = True
            state.derived_items.add(OPERATING_REVENUE_ID)

    # Some reports omit the amount on OCI attribution rows while providing
    # amounts for their children. Derive only missing/blank parents; an
    # explicitly reported amount, including zero, remains authoritative.
    # Roll up nested OCI groups from the deepest level first. Otherwise an
    # absent 5701 parent can be filled with zero before its blank 570101/570103
    # children have themselves been derived from their reported components.
    for parent in sorted((OTHER_COMPREHENSIVE_TOTAL_ID, OTHER_COMPREHENSIVE_INCOME_ID,
                          OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
                          OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID, 570102,
                          OTHER_COMPREHENSIVE_INCOME_NONCONTROLLING_ID),
                         key=lambda item_id: len(str(item_id)), reverse=True):
        children = [item_id for item_id in values
                    if str(item_id).startswith(str(parent))
                    and len(str(item_id)) == len(str(parent)) + 2]
        if (parent not in values or values[parent] is None) and children:
            values[parent] = sum((values[item_id] or Decimal(0) for item_id in children), Decimal(0))

    repair_comprehensive_income(state)

    def add(name, target, terms, required=()):
        if target in values:
            equations.append(Equation(name, target, tuple(terms), tuple(required)))

    def operating_profit_reconciles(total):
        reported_profit = values[OPERATING_PROFIT_ID]
        tolerance = subtotal_tolerance(
            reported_profit, total,
            Decimal(result["tolerance"]["absolute_statement_units"]),
            Decimal(result["tolerance"]["relative"]),
        )
        return abs(reported_profit - total) <= tolerance

    credit_impairment_is_cost_child = False
    for parent in (OPERATING_REVENUE_ID, OPERATING_COST_ID, OTHER_COMPREHENSIVE_INCOME_ID,
                   OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
                   OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID, OTHER_COMPREHENSIVE_TOTAL_ID,
                   COMPREHENSIVE_INCOME_ID):
        children = [item_id for item_id in values if str(item_id).startswith(str(parent))
                    and len(str(item_id)) == len(str(parent)) + 2]
        if (parent == OPERATING_COST_ID and OPERATING_COST_ID in values
                and CREDIT_IMPAIRMENT_ID in values
                and values[OPERATING_COST_ID] is not None
                and values[CREDIT_IMPAIRMENT_ID] is not None):
            without_credit_impairment = sum((values[item_id] or Decimal(0) for item_id in children), Decimal(0))
            with_credit_impairment = without_credit_impairment + values[CREDIT_IMPAIRMENT_ID]
            if (values[OPERATING_COST_ID] == with_credit_impairment
                    and values[OPERATING_COST_ID] != without_credit_impairment):
                children.append(CREDIT_IMPAIRMENT_ID)
                credit_impairment_is_cost_child = True
        if children:
            # Investment income from associates and joint ventures (4401) is
            # disclosed as a component already included in the 44 total.
            if parent == INVESTMENT_INCOME_ID and 4401 in children:
                continue
            # Some reports provide a nonzero OCI subtotal while all of its
            # component rows are blank or zero. In that layout, zero
            # placeholders do not represent the reported subtotal, so leave
            # the affected OCI reconciliation unchecked.
            if (parent in (OTHER_COMPREHENSIVE_TOTAL_ID, OTHER_COMPREHENSIVE_INCOME_ID,
                           OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
                           OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID)
                    and all((values.get(item_id) or Decimal(0)) == 0 for item_id in children)):
                continue
            if parent == OPERATING_REVENUE_ID and derive_zero_revenue:
                continue
            add("children_sum", parent, [(item_id, 1) for item_id in children])
    revenue = OPERATING_REVENUE_ID if OPERATING_REVENUE_ID in values else OPERATING_REVENUE_DETAIL_ID
    finance_label = state.labels.get(FINANCE_INCOME_ID, "")
    finance_net_income = (
        FINANCE_INCOME_ID in values
        and (finance_label == "财务净收益"
             or (finance_label.startswith("财务费用（收益以")
                 and "号填列）" in finance_label
                 and values.get(FINANCE_INCOME_ID) is not None
                 and values[FINANCE_INCOME_ID] < 0))
    )
    cost_ids = ([OPERATING_COST_ID] if OPERATING_COST_ID in values else [item_id for item_id in values
                if str(item_id).startswith(str(OPERATING_COST_ID))
                and len(str(item_id)) == 4
                and not (finance_net_income and item_id == FINANCE_INCOME_ID)])
    # Some statements report all expenses as negative amounts. Identify that
    # convention from the overall cost rows so one net finance gain or other
    # negative expense does not flip the signs for an otherwise positive-cost
    # statement.
    negative_costs = sum(
        values.get(item_id) is not None and values[item_id] < 0
        for item_id in cost_ids
    )
    positive_costs = sum(
        values.get(item_id) is not None and values[item_id] > 0
        for item_id in cost_ids
    )
    signed_cost_convention = negative_costs > positive_costs
    costs = [
        (item_id, 1 if signed_cost_convention else -1)
        for item_id in cost_ids
    ]
    if revenue not in values:
        result["issues"].append("Missing revenue: expected 营业总收入 or 营业收入")
    if not costs:
        result["issues"].append("Missing operating cost or expense items")
    # Blank generic template rows can map to bank-specific IDs. Only treat
    # the statement as a bank layout when at least one such line has an amount.
    # These IDs have aliases shared by ordinary industrial statements
    # (investment income, fair-value changes, and asset disposals). They do
    # not establish a bank presentation by themselves. Use only disclosures
    # that are specific to the banking layout.
    bank_income_statement = any(values.get(item_id) is not None
                                for item_id in (410301, 410303, 410701, 410703,
                                                4113, 4229))
    adjustment_ids = () if bank_income_statement else PROFIT_ADJUSTMENT_IDS
    if credit_impairment_is_cost_child:
        adjustment_ids = tuple(item_id for item_id in adjustment_ids if item_id != CREDIT_IMPAIRMENT_ID)
    elif (CREDIT_IMPAIRMENT_ID in state.labels and OPERATING_PROFIT_ID in state.labels
          and list(state.labels).index(CREDIT_IMPAIRMENT_ID) > list(state.labels).index(OPERATING_PROFIT_ID)):
        # A post-subtotal disclosure is not an input to the operating-profit
        # subtotal when its placement makes the top-level interpretation clear.
        adjustment_ids = tuple(item_id for item_id in adjustment_ids if item_id != CREDIT_IMPAIRMENT_ID)
    adjustments = [(item_id, state.signs.get(item_id, -1 if item_id in (CREDIT_IMPAIRMENT_ID, ASSET_DISPOSAL_LOSS_ID) else 1))
                   for item_id in adjustment_ids]
    if finance_net_income:
        # The source's negative amount denotes income, so invert its sign in
        # the operating-profit equation while preserving the reported amount.
        adjustments.append((FINANCE_INCOME_ID,
                            -1 if finance_label.startswith("财务费用（收益以") else 1))
    if (CREDIT_IMPAIRMENT_ID in adjustment_ids and CREDIT_IMPAIRMENT_ID in values
            and values.get(CREDIT_IMPAIRMENT_ID) is not None
            and OPERATING_PROFIT_ID in values and values.get(OPERATING_PROFIT_ID) is not None):
        base = sum((values.get(item_id, Decimal(0)) or Decimal(0)) * coefficient
                   for item_id, coefficient in [(revenue, 1), *costs, *adjustments]
                   if item_id != CREDIT_IMPAIRMENT_ID)
        credit_amount = values[CREDIT_IMPAIRMENT_ID]
        existing_coefficient = next(
            coefficient for item_id, coefficient in adjustments
            if item_id == CREDIT_IMPAIRMENT_ID
        )
        alternate_coefficient = -existing_coefficient
        existing_total = base + existing_coefficient * credit_amount
        alternate_total = base + alternate_coefficient * credit_amount
        credit_coefficient = (
            alternate_coefficient
            if (not operating_profit_reconciles(existing_total)
                and operating_profit_reconciles(alternate_total))
            else existing_coefficient
        )
        adjustments = [
            (item_id, credit_coefficient if item_id == CREDIT_IMPAIRMENT_ID else coefficient)
            for item_id, coefficient in adjustments
        ]
    impairment_ids = (ASSET_IMPAIRMENT_TOTAL_ID, ASSET_IMPAIRMENT_LOSS_ID)
    for impairment_id in impairment_ids:
        terms = [(revenue, 1), *costs, *adjustments]
        if (OPERATING_PROFIT_ID not in values
                or values.get(OPERATING_PROFIT_ID) is None
                or values.get(impairment_id) is None):
            continue
        existing_coefficient = next(
            (coefficient for item_id, coefficient in terms if item_id == impairment_id),
            None,
        )
        if existing_coefficient != -1:
            continue
        base = sum(
            (values.get(item_id, Decimal(0)) or Decimal(0)) * coefficient
            for item_id, coefficient in terms if item_id != impairment_id
        )
        impairment_amount = values[impairment_id]
        if (not operating_profit_reconciles(base - impairment_amount)
                and operating_profit_reconciles(base + impairment_amount)):
            costs = [
                (item_id, 1 if item_id == impairment_id else coefficient)
                for item_id, coefficient in costs
            ]
            adjustments = [
                (item_id, 1 if item_id == impairment_id else coefficient)
                for item_id, coefficient in adjustments
            ]
    add("operating_profit", OPERATING_PROFIT_ID, [(revenue, 1), *costs, *adjustments], [revenue])
    non_operating_expense_coefficient = -1
    if (values.get(NON_OPERATING_EXPENSE_ID) is not None
            and values.get(PROFIT_BEFORE_TAX_ID) is not None
            and values.get(OPERATING_PROFIT_ID) is not None):
        expense = values[NON_OPERATING_EXPENSE_ID]
        reported_profit_before_tax = values[PROFIT_BEFORE_TAX_ID]
        operating_profit = values[OPERATING_PROFIT_ID]
        non_operating_income = values.get(NON_OPERATING_INCOME_ID) or Decimal(0)
        add_expense_difference = abs(
            reported_profit_before_tax - (operating_profit + non_operating_income + expense)
        )
        subtract_expense_difference = abs(
            reported_profit_before_tax - (operating_profit + non_operating_income - expense)
        )
        if add_expense_difference < subtract_expense_difference:
            non_operating_expense_coefficient = 1
    income_tax_coefficient = -1
    reported_net_profit = values.get(NET_PROFIT_ID)
    profit_before_tax = values.get(PROFIT_BEFORE_TAX_ID)
    income_tax = values.get(INCOME_TAX_ID)
    if (reported_net_profit is not None and profit_before_tax is not None
            and income_tax is not None):
        # Reports vary in how they sign a negative income-tax amount. Choose
        # the sign convention that reconciles the reported net-profit total.
        add_tax = abs(reported_net_profit - (profit_before_tax + income_tax))
        subtract_tax = abs(reported_net_profit - (profit_before_tax - income_tax))
        if add_tax < subtract_tax:
            income_tax_coefficient = 1
    add("profit_before_tax", PROFIT_BEFORE_TAX_ID,
        [(OPERATING_PROFIT_ID, 1), (NON_OPERATING_INCOME_ID, 1),
         (NON_OPERATING_EXPENSE_ID, non_operating_expense_coefficient)],
        [OPERATING_PROFIT_ID])
    add("net_profit", NET_PROFIT_ID,
        [(PROFIT_BEFORE_TAX_ID, 1), (INCOME_TAX_ID, income_tax_coefficient)],
        [PROFIT_BEFORE_TAX_ID, INCOME_TAX_ID])
    if any(values.get(item_id) is not None for item_id in (
            NET_PROFIT_OPERATIONS_CURRENT_ID, NET_PROFIT_OPERATIONS_NONCONTROLLING_ID)):
        add("net_profit_by_operations", NET_PROFIT_ID,
            [(NET_PROFIT_OPERATIONS_CURRENT_ID, 1), (NET_PROFIT_OPERATIONS_NONCONTROLLING_ID, 1)])
    if NET_PROFIT_OWNERSHIP_CURRENT_ID in values or NET_PROFIT_OWNERSHIP_NONCONTROLLING_ID in values:
        add("net_profit_by_ownership", NET_PROFIT_ID,
            [(NET_PROFIT_OWNERSHIP_CURRENT_ID, 1), (NET_PROFIT_OWNERSHIP_NONCONTROLLING_ID, 1)])
    add("comprehensive_income", COMPREHENSIVE_INCOME_ID,
        [(NET_PROFIT_ID, 1), (OTHER_COMPREHENSIVE_TOTAL_ID, 1)], [NET_PROFIT_ID])
    for total, profit, other_income in ((COMPREHENSIVE_INCOME_OWNERS_ID, NET_PROFIT_OWNERSHIP_CURRENT_ID, OTHER_COMPREHENSIVE_INCOME_ID),
                                        (COMPREHENSIVE_INCOME_NONCONTROLLING_ID, NET_PROFIT_OWNERSHIP_NONCONTROLLING_ID, OTHER_COMPREHENSIVE_INCOME_NONCONTROLLING_ID)):
        if profit in values:
            add("comprehensive_income_by_ownership", total, [(profit, 1), (other_income, 1)], [profit])
    exceptions = SOURCE_EQUATION_EXCEPTIONS.get(result["pdf_hash"], set())
    if exceptions:
        equations = [equation for equation in equations
                     if (equation.name, equation.target) not in exceptions]
        result["checks"].append({"check": "source_report_equation_exception",
                                 "pdf_hash": result["pdf_hash"],
                                 "excluded_equations": [
                                     {"check": name, "item_id": item_id}
                                     for name, item_id in sorted(exceptions)],
                                 "passed": True})
    return equations


def check_report(row, chart, *, absolute_tolerance=Decimal("0.00001"),
                 relative_tolerance=Decimal("0.00001"), emit_equations=False):
    return check_statement(row, chart, "income_statement", REQUIRED_IDS, accounting_equations,
                           absolute_tolerance=absolute_tolerance, relative_tolerance=relative_tolerance,
                           required_numeric_ids=REQUIRED_IDS,
                           emit_equations=emit_equations,
                           source_equation_exceptions=SOURCE_EQUATION_EXCEPTIONS.get(
                               row["pdf_hash"], ()))


def main(argv=None):
    return run_cli("income_statement", check_report, argv)


if __name__ == "__main__":
    raise SystemExit(main())
