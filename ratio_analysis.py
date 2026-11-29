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


GROUPS = (
    (("盈利能力", "Profitability"), (
        Metric(("毛利率", "Gross margin"), ("（营业收入 − 营业成本）÷ 营业收入", "(Revenue − cost of revenue) ÷ revenue"), "%", lambda p: (p(4101) - p(4201), p(4101))),
        Metric(("营业利润率", "Operating margin"), ("营业利润 ÷ 营业收入", "Operating profit ÷ revenue"), "%", lambda p: (p(51), p(4101))),
        Metric(("净利率", "Net margin"), ("净利润 ÷ 营业收入", "Net profit ÷ revenue"), "%", lambda p: (p(56), p(4101))),
        Metric(("净资产收益率", "Return on equity"), ("归母净利润 ÷ 平均归母权益", "Profit attributable to owners ÷ average equity attributable to owners"), "%", lambda p: (p(560201), p.average(3110)), True),
        Metric(("总资产收益率", "Return on assets"), ("净利润 ÷ 平均总资产", "Net profit ÷ average total assets"), "%", lambda p: (p(56), p.average(11)), True),
    )),
    (("流动性", "Liquidity"), (
        Metric(("流动比率", "Current ratio"), ("流动资产 ÷ 流动负债", "Current assets ÷ current liabilities"), "×", lambda p: (p(1101), p(2101))),
        Metric(("速动比率（简式）", "Quick ratio (simplified)"), ("（流动资产 − 存货）÷ 流动负债", "(Current assets − inventories) ÷ current liabilities"), "×", lambda p: (p(1101) - p(110132), p(2101))),
    )),
    (("资本结构", "Leverage"), (
        Metric(("资产负债率", "Liabilities to assets"), ("总负债 ÷ 总资产", "Total liabilities ÷ total assets"), "%", lambda p: (p(21), p(11))),
        Metric(("负债权益比", "Liabilities to equity"), ("总负债 ÷ 所有者权益", "Total liabilities ÷ total equity"), "×", lambda p: (p(21), p(31))),
    )),
    (("营运效率", "Efficiency"), (
        Metric(("总资产周转率", "Asset turnover"), ("营业收入 ÷ 平均总资产", "Revenue ÷ average total assets"), "×", lambda p: (p(4101), p.average(11)), True),
        Metric(("存货周转天数", "Inventory days"), ("平均存货 × 365 ÷ 营业成本", "Average inventories × 365 ÷ cost of revenue"), "d", lambda p: (p.average(110132) * 365, p(4201)), True),
        Metric(("应收账款周转天数", "Receivable days"), ("平均应收账款 × 365 ÷ 营业收入", "Average receivables × 365 ÷ revenue"), "d", lambda p: (p.average(110113) * 365, p(4101)), True),
    )),
    (("现金流", "Cash flow"), (
        Metric(("净利润现金比率", "Cash conversion of profit"), ("经营现金流量净额 ÷ 净利润", "Operating cash flow ÷ net profit"), "×", lambda p: (p(81), p(56)), True),
        Metric(("自由现金流率", "Free cash flow margin"), ("（经营现金流量净额 − 购建长期资产支付的现金）÷ 营业收入", "(Operating cash flow − cash paid to acquire long-term assets) ÷ revenue"), "%", lambda p: (p(81) - p(820201), p(4101)), True),
    )),
    (("增长", "Growth"), tuple(
        Metric((zh + "同比增长率", en + " growth"), ("（本年 − 上年）÷ 上年" + zh, "Annual change ÷ prior-year " + en.lower()), "%", lambda p, item=item: p.growth(item), True)
        for item, zh, en in ((4101, "营业收入", "Revenue"), (51, "营业利润", "Operating profit"), (56, "净利润", "Net profit"))
    )),
)


def ratio_rows(items, dates, language):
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
    for group, metrics in GROUPS:
        rows.append(f'<tr class="ratio-section"><th scope="row">{group[lang]}</th>'
                    + ''.join(f'<td data-reporting-date="{escape(date)}"></td>' for date in dates) + '</tr>')
        for metric in metrics:
            basis = ("仅年报", "Annual only")[lang] if metric.annual else ("报告期", "Reported period")[lang]
            rows.append(f'<tr class="item-row ratio-row"><th scope="row" class="item-name"><details>'
                        f'<summary>{metric.name[lang]}</summary><small>{basis} · {escape(metric.formula[lang])}</small></details></th>')
            for date in dates:
                reason = ""
                if metric.annual and not date.endswith("-12-31"):
                    reason = ("仅按年度计算", "Annual filings only")[lang]
                else:
                    try:
                        numerator, denominator = metric.calculate(Period(values, date))
                        if denominator <= 0:
                            reason = ("分母为零或负数", "Zero or negative denominator")[lang]
                        else:
                            result = numerator / denominator * (100 if metric.unit == "%" else 1)
                    except KeyError:
                        reason = ("缺少所需报表项目或上年数据", "Required statement item or prior-year figure unavailable")[lang]
                if reason:
                    content = f'<abbr title="{reason}" aria-label="{reason}">—</abbr>'
                else:
                    suffix = (" 天", " d")[lang] if metric.unit == "d" else metric.unit
                    content = f'{result:,.2f}{suffix}'
                rows.append(f'<td data-reporting-date="{escape(date)}">{content}</td>')
            rows.append('</tr>')
    return rows
