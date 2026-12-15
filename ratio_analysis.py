"""Financial ratios derived from normalized CNY statement amounts."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html import escape
from typing import Callable


@dataclass(frozen=True)
class Metric:
    name: tuple[str, str]
    formula: tuple[str, str]
    unit: str
    calculate: Callable
    annual: bool = False


class Period:
    def __init__(self, values, date):
        self.values = values
        self.date = date
        self.prior = f"{int(date[:4]) - 1}{date[4:]}"

    def __call__(self, item):
        return self.values[self.date, item]

    def average(self, item):
        return (self(item) + self.values[self.prior, item]) / 2

    def growth(self, item):
        previous = self.values[self.prior, item]
        return self(item) - previous, previous


def gross_profit(p):
    """Return revenue less cost, respecting whether the source negates costs."""
    revenue, cost = p('is.TotalRevenue.OperatingRevenue'), p('is.TotalCosts.CostOfRevenue')
    return (revenue + cost if cost < 0 else revenue - cost), revenue


_EQUATION_ITEMS = {
    'is.OperatingProfit': ("营业利润", "Operating profit"),
    'is.NetProfit': ("净利润", "Net profit"),
    'cf.operating': ("经营活动产生的现金流量净额", "Net cash from operating activities"),
    'bs.Asset.Current': ("流动资产", "Current assets"),
    'bs.Asset.Current.Inventories': ("存货", "Inventories"),
    'bs.Asset.Current.AccountsReceivable': ("应收账款", "Accounts receivable"),
    'bs.Liability.Current': ("流动负债", "Current liabilities"),
    'bs.Liability': ("负债总额", "Total liabilities"),
    'bs.Equity': ("所有者权益", "Total equity"),
    'is.TotalRevenue.OperatingRevenue': ("营业收入", "Revenue"),
    'is.TotalCosts.CostOfRevenue': ("营业成本", "Cost of revenue"),
    'cf.investing.Outflow.LongTermAssetsPurchase': ("购建长期资产支付的现金", "Cash paid for long-term assets"),
    'bs.Equity.ParentOwnersEquity': ("归属于母公司股东权益合计", "bs.Equity attributable to owners"),
    'bs.Asset': ("资产总额", "Total assets"),
    'is.NetProfit.Ownership.ParentOwners': ("归属于母公司股东的净利润", "Profit attributable to owners"),
    'is.TotalProfit': ("利润总额", "Profit before tax"),
}


_SIMPLE_EQUATION_ITEMS = {
    "Operating margin": ('is.OperatingProfit', 'is.TotalRevenue.OperatingRevenue'),
    "Net margin": ('is.NetProfit', 'is.TotalRevenue.OperatingRevenue'),
    "Return on equity": ('is.NetProfit.Ownership.ParentOwners', ("average", 'bs.Equity.ParentOwnersEquity')),
    "Return on assets": ('is.NetProfit', ("average", 'bs.Asset')),
    "Current ratio": ('bs.Asset.Current', 'bs.Liability.Current'),
    "Liabilities to assets": ('bs.Liability', 'bs.Asset'),
    "Liabilities to equity": ('bs.Liability', 'bs.Equity'),
    "bs.Asset turnover": ('is.TotalRevenue.OperatingRevenue', ("average", 'bs.Asset')),
    "Receivable days": (("average", 'bs.Asset.Current.AccountsReceivable'), 'is.TotalRevenue.OperatingRevenue'),
    "Cash conversion of profit": ('cf.operating', 'is.NetProfit'),
}


def _equation_value(value, amount_scale, amount_unit, lang):
    shown = f"{value / Decimal(str(amount_scale)):,.2f}"
    unit = amount_unit if lang == 0 else f"{amount_unit} CNY"
    return f"{shown}{unit}"


def _equation_item(p, item, amount_scale, amount_unit, lang):
    is_average = isinstance(item, tuple)
    item_id = item[1] if is_average else item
    value = p.average(item_id) if is_average else p(item_id)
    label = _EQUATION_ITEMS[item_id][lang]
    if is_average:
        label = ("平均" + label, "Average " + label)[lang]
    return f"{label}{_equation_value(value, amount_scale, amount_unit, lang)}"


def _ratio_equation(metric, p, numerator, denominator, result, amount_scale, amount_unit, lang):
    name = metric.name[lang]
    shown_result = f"{result:,.2f}{metric.unit}"
    if metric.name[1] == "Gross margin":
        revenue, cost = p('is.TotalRevenue.OperatingRevenue'), abs(p('is.TotalCosts.CostOfRevenue'))
        left = _equation_item(p, 'is.TotalRevenue.OperatingRevenue', amount_scale, amount_unit, lang)
        cost_label = _EQUATION_ITEMS['is.TotalCosts.CostOfRevenue'][lang]
        cost_term = f"{cost_label}{_equation_value(cost, amount_scale, amount_unit, lang)}"
        if lang == 0:
            expression = f"（{left} − {cost_term}）÷ {left} × 100%"
        else:
            expression = f"({left} − {cost_term}) ÷ {left} × 100%"
    elif metric.name[1] == "Quick ratio (simplified)":
        current = _equation_item(p, 'bs.Asset.Current', amount_scale, amount_unit, lang)
        inventory = _equation_item(p, 'bs.Asset.Current.Inventories', amount_scale, amount_unit, lang)
        liabilities = _equation_item(p, 'bs.Liability.Current', amount_scale, amount_unit, lang)
        expression = f"（{current} − {inventory}）÷ {liabilities}" if lang == 0 else f"({current} − {inventory}) ÷ {liabilities}"
    elif metric.name[1] == "Inventory days":
        average_inventory = _equation_item(p, ("average", 'bs.Asset.Current.Inventories'), amount_scale, amount_unit, lang)
        cost = _equation_value(abs(p('is.TotalCosts.CostOfRevenue')), amount_scale, amount_unit, lang)
        cost_label = _EQUATION_ITEMS['is.TotalCosts.CostOfRevenue'][lang]
        expression = f"{average_inventory} × 365 ÷ {cost_label}{cost}" if lang == 0 else f"{average_inventory} × 365 ÷ {cost_label} {cost}"
    elif metric.name[1] == "Free cash flow margin":
        operating_cash = _equation_item(p, 'cf.operating', amount_scale, amount_unit, lang)
        reported_payment = p('cf.investing.Outflow.LongTermAssetsPurchase')
        long_term_assets = _equation_value(reported_payment, amount_scale, amount_unit, lang)
        asset_label = _EQUATION_ITEMS['cf.investing.Outflow.LongTermAssetsPurchase'][lang]
        revenue = _equation_item(p, 'is.TotalRevenue.OperatingRevenue', amount_scale, amount_unit, lang)
        payment_term = f"{asset_label}{long_term_assets}" if lang == 0 else f"{asset_label} {long_term_assets}"
        payment_expression = f"− {payment_term}" if reported_payment >= 0 else f"−（{payment_term}）" if lang == 0 else f"− ({payment_term})"
        expression = (f"（{operating_cash} {payment_expression}）÷ {revenue} × 100%"
                      if lang == 0 else f"({operating_cash} {payment_expression}) ÷ {revenue} × 100%")
    elif metric.name[1].endswith(" growth"):
        item_id = {"Revenue growth": 'is.TotalRevenue.OperatingRevenue', "Operating profit growth": 'is.OperatingProfit', "Net profit growth": 'is.NetProfit'}[metric.name[1]]
        current = _equation_item(p, item_id, amount_scale, amount_unit, lang)
        prior = _equation_value(p.values[p.prior, item_id], amount_scale, amount_unit, lang)
        label = _EQUATION_ITEMS[item_id][lang]
        prior_label = ("上年" + label, "Prior-year " + label)[lang]
        expression = f"（{current} − {prior_label}{prior}）÷ {prior_label}{prior} × 100%" if lang == 0 else f"({current} − {prior_label} {prior}) ÷ {prior_label} {prior} × 100%"
    else:
        pair = _SIMPLE_EQUATION_ITEMS.get(metric.name[1])
        if pair:
            top = _equation_item(p, pair[0], amount_scale, amount_unit, lang)
            bottom = _equation_item(p, pair[1], amount_scale, amount_unit, lang)
        else:
            top = _equation_value(numerator, amount_scale, amount_unit, lang)
            bottom = _equation_value(denominator, amount_scale, amount_unit, lang)
        expression = f"{top} ÷ {bottom}" + (" × 100%" if metric.unit == "%" else "")
    return f"{name} {shown_result} = {expression}"


GROUPS = (
    (("盈利能力", "Profitability"), (
        Metric(("毛利率", "Gross margin"), ("（营业收入 − 营业成本）÷ 营业收入；营业成本为负数时相加", "(Revenue − cost of revenue) ÷ revenue; add cost when reported as negative"), "%", gross_profit),
        Metric(("营业利润率", "Operating margin"), ("营业利润 ÷ 营业收入", "Operating profit ÷ revenue"), "%", lambda p: (p('is.OperatingProfit'), p('is.TotalRevenue.OperatingRevenue'))),
        Metric(("净利率", "Net margin"), ("净利润 ÷ 营业收入", "Net profit ÷ revenue"), "%", lambda p: (p('is.NetProfit'), p('is.TotalRevenue.OperatingRevenue'))),
        Metric(("净资产收益率", "Return on equity"), ("归母净利润 ÷ 平均归母权益", "Profit attributable to owners ÷ average equity attributable to owners"), "%", lambda p: (p('is.NetProfit.Ownership.ParentOwners'), p.average('bs.Equity.ParentOwnersEquity')), True),
        Metric(("总资产收益率", "Return on assets"), ("净利润 ÷ 平均总资产", "Net profit ÷ average total assets"), "%", lambda p: (p('is.NetProfit'), p.average('bs.Asset')), True),
    )),
    (("流动性", "Liquidity"), (
        Metric(("流动比率", "Current ratio"), ("流动资产 ÷ 流动负债", "Current assets ÷ current liabilities"), "×", lambda p: (p('bs.Asset.Current'), p('bs.Liability.Current'))),
        Metric(("速动比率（简式）", "Quick ratio (simplified)"), ("（流动资产 − 存货）÷ 流动负债", "(Current assets − inventories) ÷ current liabilities"), "×", lambda p: (p('bs.Asset.Current') - p('bs.Asset.Current.Inventories'), p('bs.Liability.Current'))),
    )),
    (("资本结构", "Leverage"), (
        Metric(("资产负债率", "Liabilities to assets"), ("总负债 ÷ 总资产", "Total liabilities ÷ total assets"), "%", lambda p: (p('bs.Liability'), p('bs.Asset'))),
        Metric(("负债权益比", "Liabilities to equity"), ("总负债 ÷ 所有者权益", "Total liabilities ÷ total equity"), "×", lambda p: (p('bs.Liability'), p('bs.Equity'))),
    )),
    (("营运效率", "Efficiency"), (
        Metric(("总资产周转率", "bs.Asset turnover"), ("营业收入 ÷ 平均总资产", "Revenue ÷ average total assets"), "×", lambda p: (p('is.TotalRevenue.OperatingRevenue'), p.average('bs.Asset')), True),
        Metric(("存货周转天数", "Inventory days"), ("平均存货 × 365 ÷ 营业成本", "Average inventories × 365 ÷ cost of revenue"), "d", lambda p: (p.average('bs.Asset.Current.Inventories') * 365, p('is.TotalCosts.CostOfRevenue')), True),
        Metric(("应收账款周转天数", "Receivable days"), ("平均应收账款 × 365 ÷ 营业收入", "Average receivables × 365 ÷ revenue"), "d", lambda p: (p.average('bs.Asset.Current.AccountsReceivable') * 365, p('is.TotalRevenue.OperatingRevenue')), True),
    )),
    (("现金流", "Cash flow"), (
        Metric(("净利润现金比率", "Cash conversion of profit"), ("经营现金流量净额 ÷ 净利润", "Operating cash flow ÷ net profit"), "×", lambda p: (p('cf.operating'), p('is.NetProfit')), True),
        Metric(("自由现金流率", "Free cash flow margin"), ("（经营现金流量净额 − 购建长期资产支付的现金）÷ 营业收入", "(Operating cash flow − cash paid to acquire long-term assets) ÷ revenue"), "%", lambda p: (p('cf.operating') - p('cf.investing.Outflow.LongTermAssetsPurchase'), p('is.TotalRevenue.OperatingRevenue')), True),
    )),
    (("增长", "Growth"), tuple(
        Metric((zh + "同比增长率", en + " growth"), ("（本年 − 上年）÷ 上年" + zh, "Annual change ÷ prior-year " + en.lower()), "%", lambda p, item=item: p.growth(item), True)
        for item, zh, en in (('is.TotalRevenue.OperatingRevenue', "营业收入", "Revenue"), ('is.OperatingProfit', "营业利润", "Operating profit"), ('is.NetProfit', "净利润", "Net profit"))
    )),
)


def ratio_rows(items, dates, language, stock_label="", amount_unit="亿元", amount_scale=100_000_000):
    lang = int(language == "en")
    # Storage returns successive revisions in creation order. IDs are unique
    # across the three statement charts.
    values = {}
    for row in items:
        key = str(row["reporting_date"]), row["item_id"]
        try:
            amount = Decimal(str(row["amount"]))
            if amount.is_finite():
                values[key] = amount
                continue
        except InvalidOperation:
            pass
        values.pop(key, None)

    rows = []
    metric_index = 0
    for group, metrics in GROUPS:
        rows.append(f'<tr class="ratio-section"><th scope="row">{group[lang]}</th>'
                    + ''.join(f'<td data-reporting-date="{escape(date)}"></td>' for date in dates) + '</tr>')
        for metric in metrics:
            trend_id = f"ratio-{metric_index}"
            metric_index += 1
            basis = ("仅年报", "Annual only")[lang] if metric.annual else ("报告期", "Reported period")[lang]
            trend_unit = ("天" if lang == 0 else "d") if metric.unit == "d" else metric.unit
            trend_toggle = (
                f'<button type="button" class="trend-toggle" data-trend-toggle="{trend_id}" '
                f'title="{"查看趋势" if lang == 0 else "Show trend"}" '
                f'aria-label="{"查看" if lang == 0 else "Show "}{escape(metric.name[lang], quote=True)}'
                f'{"趋势" if lang == 0 else " trend"}" aria-expanded="false" aria-controls="trend-{trend_id}">'
                '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">'
                '<path d="M2 2v12h12" stroke="currentColor" stroke-width="1.2"/>'
                '<path d="M5 11V8m4 3V5m4 6V3" stroke="currentColor" stroke-width="2"/>'
                '</svg></button>'
            )
            rows.append(
                f'<tr class="item-row ratio-row" data-item-id="{trend_id}">'
                f'<th scope="row" class="item-name"><div class="item-name-inner"><span class="item-toggle-placeholder" aria-hidden="true"></span>'
                f'<details><summary>{metric.name[lang]}</summary><small>{basis} · {escape(metric.formula[lang])}</small></details>'
                f'{trend_toggle}</div></th>'
            )
            for date in dates:
                reason = ""
                result = None
                numerator = denominator = None
                if metric.annual and not date.endswith("-12-31"):
                    reason = ("仅按年度计算", "Annual filings only")[lang]
                else:
                    try:
                        period = Period(values, date)
                        numerator, denominator = metric.calculate(period)
                        if denominator <= 0:
                            reason = ("分母为零或负数", "Zero or negative denominator")[lang]
                        else:
                            result = numerator / denominator * (100 if metric.unit == "%" else 1)
                    except KeyError:
                        reason = ("缺少所需报表项目或上年数据", "Required statement item or prior-year figure unavailable")[lang]
                if reason:
                    content = f'<abbr title="{reason}" aria-label="{reason}">—</abbr>'
                    equation_attribute = ""
                else:
                    suffix = (" 天", " d")[lang] if metric.unit == "d" else metric.unit
                    content = f'{result:,.2f}{suffix}'
                    equation = _ratio_equation(
                        metric, period, numerator, denominator, result,
                        amount_scale, amount_unit, lang,
                    )
                    equation_attribute = f' data-ratio-equation="{escape(equation, quote=True)}"'
                    content = (
                        f'<button type="button" class="ratio-equation-trigger" '
                        f'aria-label="{"查看计算过程" if lang == 0 else "Show calculation"}">{content}</button>'
                    )
                raw_value = "" if reason else str(result)
                rows.append(
                    f'<td class="amount-column" data-reporting-date="{escape(date, quote=True)}" '
                    f'data-amount="{escape(raw_value, quote=True)}" data-ratio="true"{equation_attribute}>{content}</td>'
                )
            rows.append(
                f'</tr><tr class="trend-detail-row" id="trend-{trend_id}" '
                f'data-trend-item-id="{trend_id}" hidden><td colspan="{len(dates) + 1}">'
                f'<div class="trend-detail" data-trend-detail="{trend_id}"><div class="trend-chart-scroll">'
                f'<div class="trend-chart-wrap"><svg class="trend-chart" data-trend-chart="{trend_id}" '
                f'data-trend-label="{escape(metric.name[lang], quote=True)}" '
                f'data-trend-stock="{escape(stock_label, quote=True)}" '
                f'data-trend-unit="{escape(trend_unit, quote=True)}" data-trend-ratio="true" '
                f'data-trend-annual-only="{"true" if metric.annual else "false"}" '
                f'viewBox="0 0 1075 320" role="img" aria-label="{escape(metric.name[lang], quote=True)}"></svg>'
                '</div></div></td></tr>'
            )
    return rows
