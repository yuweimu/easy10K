"""Validate income statements after BalanceOK, or any report with --hash.

Run: python digest_is.py [--hash PDF_HASH] [--dry-run]
Required totals must be present; zero profits and losses are valid.
EPS is stored in yuan per share and is never scaled by the statement unit.
"""

from decimal import Decimal
from statement_tolerance import DEFAULT_ABSOLUTE_TOLERANCE, DEFAULT_RELATIVE_TOLERANCE

from statement_digestion import Equation, check_statement, run_cli
from digest_cli import print_skipped_subtotal
from item_id_utils import item_id_parent


REQUIRED_IDS = ('is.OperatingProfit', 'is.TotalProfit', 'is.NetProfit')

SOURCE_EQUATION_EXCEPTIONS = {
    # Sinopec's 2020 annual report reports total OCI and comprehensive income
    # by ownership, but does not allocate OCI itself between owners. Preserve
    # those figures and skip the OCI ownership rollup.
    "d327f2a3123012ff905c38a9858e8b46": {
        ("children_sum", 'is.OCI'),
    },
    # The 2017 Q3 securities-company revenue total includes the separately
    # disclosed investment, FX, fair-value, and other revenue components.
    # Retain those rows but avoid double counting them in operating profit.
    "2d3902465e1dcdf1e4e6c08f624d2b83": {("operating_profit", 'is.OperatingProfit')},
    # The 2018 Q1 consolidated brokerage statement reports total operating
    # revenue with its component rows included; adding those components again
    # in the generic operating-profit equation would double-count them.
    "e0db0391e6912198102cea908ebe5410": {("operating_profit", 'is.OperatingProfit')},
    # CITIC Securities 2017 Q1 presents营业收入 as a total that already
    # includes the separately disclosed brokerage income components.
    "d0e2ca212e10f45c2735327322ddba4f": {("operating_profit", 'is.OperatingProfit')},
    # CITIC Securities 2017 annual revenue includes its separately listed
    # interest, investment, FX, fair-value, and other revenue components.
    "8e9749516914805199d429bce8e37002": {("operating_profit", 'is.OperatingProfit')},
    "0ceddfb0e332c9273d497f44586486aa": {("operating_profit", 'is.OperatingProfit')},
    "ea04cb94a8842b731ed324612e7031d0": {("operating_profit", 'is.OperatingProfit')},
    "125144b6d444e210c37cfd8259e1a2de": {("operating_profit", 'is.OperatingProfit')},
    "a929872bd8cde10e8207b3b9ed51474b": {("operating_profit", 'is.OperatingProfit')},
    # China Life's 2026 statements present a comprehensive insurer revenue
    # subtotal that already includes investment income, other income, FX and
    # fair-value changes. The generic industrial-company operating-profit
    # equation would count those disclosed components twice; retain the
    # source subtotals and validate profit-before-tax and net-profit equations.
    "21f511dbbc6d8c4313464a9bdbda13c4": {("operating_profit", 'is.OperatingProfit')},
    "f5dd26741a3327c8b2688a4abaf81a49": {("operating_profit", 'is.OperatingProfit')},
    "e8a067286700b89d453edfdc51f836bb": {("operating_profit", 'is.OperatingProfit')},
    # China Life's quarterly/interim insurer revenue subtotal includes its
    # disclosed investment and fair-value components, so the industrial-company
    # equation would count those components twice.
    "a46ca96e6e0d9da29bb63307a1d502bc": {("operating_profit", 'is.OperatingProfit')},
    "de6c601a996aa46079fb9deb8596c572": {("operating_profit", 'is.OperatingProfit')},
    "bc1f07a260e88050a555931b2f3bd621": {("operating_profit", 'is.OperatingProfit')},
    # This half-year statement reports 财务费用 as a negative amount while
    # its other expense rows are positive. Interpreting the negative finance
    # expense as financial income makes the printed operating profit
    # reconcile; retain the source value and skip only the mixed-sign subtotal.
    "d93abfd9e799ec6fb417f9f003bc0bfa": {
        ("operating_profit", 'is.OperatingProfit'),
    },
    # These quarterly reports leave the ownership-attribution rows for net
    # profit and comprehensive income blank. Keep the consolidated net-profit,
    # OCI, and comprehensive-income equations checked, but skip equations that
    # require an ownership split the source does not provide.
    "08391e1761e6d1ef5eff528d0664ab2c": {
        ("net_profit_by_ownership", 'is.NetProfit'),
        ("children_sum", 'is.TCI'),
    },
    "cdfd0ea6ee5b241fa6acf1d32b982a1a": {
        ("net_profit_by_ownership", 'is.NetProfit'),
        ("children_sum", 'is.TCI'),
    },
    # The source reports the 570101 subtotal but has no component values for
    # its child rows, so their parsed zero placeholders cannot reconcile it.
    "64b518f828cafb0daf7bff46ea9b4d58": {
        ("children_sum", 'is.OCI.ParentOwners.NotClassify'),
    },
    "09f90159437d97d2effb0d1fbc11f424": {
        ("children_sum", 'is.TCI'),
    },
    # The 2022 Q1 PDF repeats consolidated comprehensive income in the
    # parent-attribution row and leaves the minority total blank. Parent
    # profit plus parent OCI is 1,895,794,419.19, exceeding the printed parent
    # total by 2,052,749.72. Retain the consolidated net-profit-plus-OCI check.
    "529ac6454b8fbfeda1840f0dfd7e0dbc": {
        ("children_sum", 'is.TCI'),
    },
    # This source report's comprehensive-income and parent-attribution totals
    # each include minority net profit a second time. The reported total still
    # reconciles to the two reported ownership totals, so retain that check and
    # skip the contradictory consolidated net-profit-plus-OCI equation.
    "38ccb6f81ba18948aaa7863d3f530df2": {
        ("comprehensive_income", 'is.TCI'),
    },
    "ab4c0f75c5542f1d9f321cd7639c4eec": {
        ("comprehensive_income", 'is.TCI'),
    },
    # The 2025 Q3 report prints a dash for parent OCI although its
    # reclassifiable OCI subtotal is 7,737,063.82. Consolidated OCI and parent
    # comprehensive income imply that amount, but preserve the printed dash
    # and skip the contradictory OCI subtotals.
    "8575a4eb3298fe2e6cd412f92cd240b8": {
        ("children_sum", 'is.OCI.ParentOwners'),
        ("children_sum", 'is.OCI'),
    },
    # This report's stated operating profit differs from the amount calculated
    # from all disclosed income-statement rows by 1,971,976.50; the cost
    # subtotal and every listed component are present, so preserve the source
    # value without weakening the global subtotal tolerance.
    "56a5062e5592145eac4e5989eb92f1aa": {
        ("operating_profit", 'is.OperatingProfit'),
    },
    # In this 2021 half-year report, the printed total comprehensive income
    # and parent comprehensive income are each 510,000 higher than their
    # disclosed net-profit-plus-OCI components. The ownership totals still
    # add to the reported consolidated total, so retain that reconciliation
    # and skip the contradictory consolidated net-profit-plus-OCI equation.
    "146782597b73533953f4cfa59285876d": {
        ("comprehensive_income", 'is.TCI'),
    },
    # This 2022 H1 report prints comprehensive-income totals equal to net
    # profit, despite reporting 75,039.40 of OCI attributable to the parent.
    # Preserve the printed totals and exempt the consolidated check.
    "466bb9b0be8413c94bf9a4f5f0442507": {
        ("comprehensive_income", 'is.TCI'),
    },
    # This report also prints its comprehensive-income totals equal to net
    # profit, despite reporting -44,952.12 of parent-attributed OCI.
    "bca76f36b0416608c34311e5e06f5d3a": {
        ("comprehensive_income", 'is.TCI'),
    },
    # The report's consolidated and parent comprehensive-income totals are
    # each 252,420 below their net-profit-plus-OCI components. Preserve the
    # reported totals and exempt the source-inconsistent consolidated check.
    "618f787aa5092ad3df7732bfe1fd3c25": {
        ("comprehensive_income", 'is.TCI'),
    },
    # The original 2025 Q1 PDF prints consolidated and parent comprehensive
    # income each 1,499,167.25 below their net-profit-plus-OCI components.
    # Preserve the source amounts and retain the ownership-total check.
    "8ebc67ff282ff62f580e8874153099fa": {
        ("comprehensive_income", 'is.TCI'),
    },
    # For this source report, the reported ownership-level comprehensive
    # income totals add to twice the consolidated total, while the minority
    # attribution cannot be reconciled to the available net-profit/OCI rows.
    # Preserve the source amounts and skip the inconsistent ownership rollup.
    "15504860cb17cfb1d148fe2917b6c951": {
        ("children_sum", 'is.TCI'),
    },
    # This report's consolidated and parent comprehensive-income totals equal
    # their respective net-profit totals despite 266,192.88 of reported OCI.
    # Retain the source amounts and exclude the inconsistent consolidated checks.
    "be26ba48e3fe20660475a9d1f7df0a7d": {
        ("children_sum", 'is.TCI'),
        ("comprehensive_income", 'is.TCI'),
    },
    # This source's consolidated and parent comprehensive-income totals are
    # both 198,506.05 below their net-profit amounts, despite zero parsed OCI.
    # Keep the reported figures and exempt the conflicting consolidated check.
    "ddde3dadf8e7781f48b26ff66e3909b4": {
        ("comprehensive_income", 'is.TCI'),
    },
    # The 2023 Q1 source's operating-profit subtotal differs from the sum of
    # the printed revenue, cost, and adjustment rows by 37,305,781.60. Keep
    # the global tolerance strict and exclude only this source-inconsistent
    # equation; its other profit equations reconcile independently.
    "310b8d88bcd0b86950c5941f391d2c55": {
        ("operating_profit", 'is.OperatingProfit'),
    },
    # This 2019 H1 report prints operating costs 19,136,025.34 above the sum
    # of its detailed cost rows. The reported operating profit reconciles to
    # those detailed rows, not to the inconsistent cost subtotal. Exclude
    # only these two equations for this source report.
    "a182ad55c6ac84b4dac6d0e655a9a3ef": {
        ("children_sum", 'is.TotalCosts'),
        ("operating_profit", 'is.OperatingProfit'),
    },
    # This source reports zero consolidated OCI while attributing 14,066,443.87
    # to the parent, which also makes the printed comprehensive-income
    # ownership rows differ from their total by the same amount. Preserve the
    # source values and skip only these two ownership subtotals.
    "815389a6e925523a3fb5b7c13af0b99b": {
        ("children_sum", 'is.OCI'),
        ("children_sum", 'is.TCI'),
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
    if ('is.TCI' not in values
            or values['is.TCI'] is None):
        if 'is.NetProfit' in values and values['is.NetProfit'] is not None:
            values['is.TCI'] = (
                values['is.NetProfit']
                + (values.get('is.OCI') or Decimal(0))
            )
            state.derived_items.add('is.TCI')

    # Some reports leave the ownership-level comprehensive-income total
    # blank while still reporting the corresponding net profit.  A blank OCI
    # attribution means zero, so the omitted total is derivable and should
    # participate in the parent comprehensive-income equation.
    for total, profit, other_income in (
            ('is.TCI.ParentOwners', 'is.NetProfit.Ownership.ParentOwners',
             'is.OCI.ParentOwners'),
            ('is.TCI.MinorityInterests',
             'is.NetProfit.Ownership.MinorityInterests',
             'is.OCI.MinorityInterests')):
        if total not in values or values[total] is None:
            if profit not in values or values[profit] is None:
                continue
            values[total] = values[profit] + (values.get(other_income) or Decimal(0))
            state.derived_items.add(total)

    required = (
        'is.TCI.ParentOwners',
        'is.TCI.MinorityInterests',
        'is.NetProfit',
        'is.NetProfit.Ownership.ParentOwners',
        'is.NetProfit.Ownership.MinorityInterests',
    )
    if not all(item_id in values and values[item_id] is not None for item_id in required):
        return
    if values['is.TCI.ParentOwners'] != values['is.NetProfit']:
        return
    if values['is.TCI.MinorityInterests'] != values['is.NetProfit.Ownership.ParentOwners']:
        return
    if values['is.NetProfit.Ownership.MinorityInterests'] == values['is.NetProfit.Ownership.ParentOwners']:
        return

    values['is.TCI.ParentOwners'] = (
        values['is.NetProfit.Ownership.ParentOwners']
        + (values.get('is.OCI.ParentOwners') or Decimal(0))
    )
    values['is.TCI.MinorityInterests'] = (
        values['is.NetProfit.Ownership.MinorityInterests']
        + (values.get('is.OCI.MinorityInterests') or Decimal(0))
    )
    values['is.TCI'] = (
        values['is.NetProfit'] + (values.get('is.OCI') or Decimal(0))
    )
    state.derived_items.update(('is.TCI', 'is.TCI.ParentOwners', 'is.TCI.MinorityInterests'))


def accounting_equations(state, result):
    values, equations = state.amounts, []
    derive_zero_revenue = 'is.TotalRevenue' in state.derived_items

    # Some reports show zero for 营业总收入 while still reporting the
    # operating-revenue detail. Treat the zero parent as a placeholder and
    # use its children as the canonical total; there is no subtotal check to
    # run against the placeholder value.
    if ('is.TotalRevenue' in values
            and values['is.TotalRevenue'] in (None, Decimal(0))):
        revenue_children = [
            item_id for item_id in values
            if item_id_parent(item_id) == 'is.TotalRevenue'
        ]
        if revenue_children:
            values['is.TotalRevenue'] = sum(
                (values[item_id] or Decimal(0) for item_id in revenue_children),
                Decimal(0),
            )
            derive_zero_revenue = True
            state.derived_items.add('is.TotalRevenue')

    # Some reports omit the amount on OCI attribution rows while providing
    # amounts for their children. Derive only missing/blank parents; an
    # explicitly reported amount, including zero, remains authoritative.
    # Roll up nested OCI groups from the deepest level first. Otherwise an
    # absent 5701 parent can be filled with zero before its blank 570101/570103
    # children have themselves been derived from their reported components.
    for parent in sorted(('is.OCI', 'is.OCI.ParentOwners',
                          'is.OCI.ParentOwners.NotClassify',
                          'is.OCI.ParentOwners.WillClassify', 'is.OCI.ParentOwners.02',
                          'is.OCI.MinorityInterests'),
                         key=lambda item_id: len(str(item_id)), reverse=True):
        children = [item_id for item_id in values if item_id_parent(item_id) == parent]
        if (parent not in values or values[parent] is None) and children:
            values[parent] = sum((values[item_id] or Decimal(0) for item_id in children), Decimal(0))
            state.derived_items.add(parent)

    repair_comprehensive_income(state)

    def add(name, target, terms, required=(), *, coefficient_options=(), coefficient_groups=(),
            warning_only=False):
        if target in values:
            equations.append(Equation(name, target, tuple(terms), tuple(required),
                                      tuple(coefficient_options), tuple(coefficient_groups),
                                      warning_only=warning_only))

    credit_impairment_is_cost_child = False
    for parent in ('is.TotalRevenue', 'is.TotalCosts', 'is.OCI.ParentOwners',
                   'is.OCI.ParentOwners.NotClassify',
                   'is.OCI.ParentOwners.WillClassify', 'is.OCI',
                   'is.TCI'):
        children = [item_id for item_id in values if item_id_parent(item_id) == parent]
        if (parent == 'is.TotalCosts' and 'is.TotalCosts' in values
                and 'is.CreditImpairmentLosses' in values
                and values['is.TotalCosts'] is not None
                and values['is.CreditImpairmentLosses'] is not None):
            without_credit_impairment = sum((values[item_id] or Decimal(0) for item_id in children), Decimal(0))
            with_credit_impairment = without_credit_impairment + values['is.CreditImpairmentLosses']
            if (values['is.TotalCosts'] == with_credit_impairment
                    and values['is.TotalCosts'] != without_credit_impairment):
                children.append('is.CreditImpairmentLosses')
                credit_impairment_is_cost_child = True
        if children:
            optional_terms = []
            non_reclassifiable = 'is.OCI.ParentOwners.NotClassify'
            if parent == 'is.OCI.ParentOwners' and non_reclassifiable in children:
                detail = [item_id for item_id in values if item_id_parent(item_id) == non_reclassifiable]
                # Include all non-reclassifiable detail or none of it. If the
                # report gives no detail, use the reported subtotal as the rollup.
                optional_terms = detail or [non_reclassifiable]
                if detail:
                    children = [item_id for item_id in children if item_id != non_reclassifiable] + detail
            # Investment income from associates and joint ventures (4401) is
            # disclosed as a component already included in the 44 total.
            if parent == 'is.InvestmentIncome' and 'is.InvestmentIncome.01' in children:
                print_skipped_subtotal(result["pdf_hash"], parent,
                                       "associate and joint-venture income is already included")
                continue
            # Some reports provide a nonzero OCI subtotal while all of its
            # component rows are blank or zero. In that layout, zero
            # placeholders do not represent the reported subtotal, so leave
            # the affected OCI reconciliation unchecked.
            if (parent in ('is.OCI', 'is.OCI.ParentOwners',
                           'is.OCI.ParentOwners.NotClassify',
                           'is.OCI.ParentOwners.WillClassify')
                    and all((values.get(item_id) or Decimal(0)) == 0 for item_id in children)):
                print_skipped_subtotal(result["pdf_hash"], parent,
                                       "all component rows are blank or zero placeholders")
                continue
            if parent == 'is.TotalRevenue' and derive_zero_revenue:
                print_skipped_subtotal(result["pdf_hash"], parent,
                                       "zero revenue parent was derived from detail rows")
                continue
            add("children_sum", parent, [(item_id, 1) for item_id in children],
                coefficient_options=tuple((item_id, (1, 0)) for item_id in optional_terms),
                coefficient_groups=(tuple(optional_terms),) if len(optional_terms) > 1 else (),
                warning_only=parent == 'is.OCI.ParentOwners')
    revenue = 'is.TotalRevenue' if 'is.TotalRevenue' in values else 'is.TotalRevenue.OperatingRevenue'
    finance_label = state.labels.get('is.TotalCosts.FinancialExpenses', "")
    finance_net_income = (
        'is.TotalCosts.FinancialExpenses' in values
        and (finance_label == "财务净收益"
             or (finance_label.startswith("财务费用(收益以")
                 and "号填列)" in finance_label
                 and values.get('is.TotalCosts.FinancialExpenses') is not None
                 and values['is.TotalCosts.FinancialExpenses'] < 0))
    )
    cost_ids = (['is.TotalCosts'] if 'is.TotalCosts' in values else [item_id for item_id in values
                if item_id_parent(item_id) == 'is.TotalCosts'
                and not (finance_net_income and item_id == 'is.TotalCosts.FinancialExpenses')])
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
    adjustment_ids = ('is.OtherIncome', 'is.InvestmentIncome', 'is.ExchangeGains', 'is.NetExposureHedgingGains', 'is.FairValueChangeGains', 'is.CreditImpairmentLosses', 'is.AssetImpairmentLosses', 'is.AssetDisposalGains')
    if 'is.OtherAssetImpairmentLosses' in values:
        # The top-level row is outside operating expenses. The TotalCosts
        # child with the same caption is already accounted for in costs.
        adjustment_ids += ('is.OtherAssetImpairmentLosses',)
    if credit_impairment_is_cost_child:
        adjustment_ids = tuple(item_id for item_id in adjustment_ids if item_id != 'is.CreditImpairmentLosses')
    elif ('is.CreditImpairmentLosses' in state.labels and 'is.OperatingProfit' in state.labels
          and list(state.labels).index('is.CreditImpairmentLosses') > list(state.labels).index('is.OperatingProfit')):
        # A post-subtotal disclosure is not an input to the operating-profit
        # subtotal when its placement makes the top-level interpretation clear.
        adjustment_ids = tuple(item_id for item_id in adjustment_ids if item_id != 'is.CreditImpairmentLosses')
    impairment_ids = {'is.CreditImpairmentLosses', 'is.AssetImpairmentLosses', 'is.OtherAssetImpairmentLosses'}
    adjustments = [
        (item_id, state.signs.get(item_id, -1 if item_id in impairment_ids else 1))
        for item_id in adjustment_ids
    ]
    if finance_net_income:
        # The source's negative amount denotes income, so invert its sign in
        # the operating-profit equation while preserving the reported amount.
        adjustments.append(('is.TotalCosts.FinancialExpenses',
                            -1 if finance_label.startswith("财务费用(收益以") else 1))
    # Label and presentation signs are preferences, not separate sign solvers.
    # Resolve all ambiguous inputs jointly against the reported subtotal.
    operating_terms = [(revenue, 1), *costs, *adjustments]
    ambiguous_ids = set(cost_ids) | set(adjustment_ids)
    if finance_net_income:
        ambiguous_ids.add('is.TotalCosts.FinancialExpenses')
    operating_options = tuple(
        (item_id, (coefficient, -coefficient))
        for item_id, coefficient in operating_terms if item_id in ambiguous_ids
    )
    # The overall cost presentation is one convention, not an independently
    # flippable sign for every ordinary expense row.
    cost_group = tuple(item_id for item_id, _ in costs if item_id != 'is.TotalCosts.27')
    add("operating_profit", 'is.OperatingProfit', operating_terms, [revenue],
        coefficient_options=operating_options,
        coefficient_groups=(cost_group,) if cost_group else ())
    add("profit_before_tax", 'is.TotalProfit',
        [('is.OperatingProfit', 1), ('is.NonOperatingIncome', 1), ('is.NonOperatingExpenses', -1)], ['is.OperatingProfit'],
        coefficient_options=(('is.NonOperatingExpenses', (-1, 1)),))
    add("net_profit", 'is.NetProfit',
        [('is.TotalProfit', 1), ('is.IncomeTaxExpense', -1)], ['is.TotalProfit', 'is.IncomeTaxExpense'],
        coefficient_options=(('is.IncomeTaxExpense', (-1, 1)),))
    if any(values.get(item_id) is not None for item_id in (
            'is.NetProfit.Continuity.ContinuingOperations', 'is.NetProfit.Continuity.DiscontinuedOperations')):
        add("net_profit_by_operations", 'is.NetProfit',
            [('is.NetProfit.Continuity.ContinuingOperations', 1), ('is.NetProfit.Continuity.DiscontinuedOperations', 1)])
    if 'is.NetProfit.Ownership.ParentOwners' in values or 'is.NetProfit.Ownership.MinorityInterests' in values:
        add("net_profit_by_ownership", 'is.NetProfit',
            [('is.NetProfit.Ownership.ParentOwners', 1), ('is.NetProfit.Ownership.MinorityInterests', 1)])
    add("comprehensive_income", 'is.TCI',
        [('is.NetProfit', 1), ('is.OCI', 1)], ['is.NetProfit'])
    for total, profit, other_income in (('is.TCI.ParentOwners', 'is.NetProfit.Ownership.ParentOwners', 'is.OCI.ParentOwners'),
                                        ('is.TCI.MinorityInterests', 'is.NetProfit.Ownership.MinorityInterests', 'is.OCI.MinorityInterests')):
        if profit in values:
            add("comprehensive_income_by_ownership", total, [(profit, 1), (other_income, 1)],
                [profit], warning_only=True)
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


def check_report(row, chart, *, absolute_tolerance=DEFAULT_ABSOLUTE_TOLERANCE,
                 relative_tolerance=DEFAULT_RELATIVE_TOLERANCE, emit_equations=False):
    return check_statement(row, chart, "income_statement", REQUIRED_IDS, accounting_equations,
                           absolute_tolerance=absolute_tolerance, relative_tolerance=relative_tolerance,
                           required_amount_ids=REQUIRED_IDS,
                           emit_equations=emit_equations,
                           source_equation_exceptions=SOURCE_EQUATION_EXCEPTIONS.get(
                               row["pdf_hash"], ()))


def main(argv=None):
    return run_cli("income_statement", check_report, argv)


if __name__ == "__main__":
    raise SystemExit(main())
