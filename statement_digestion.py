"""Shared parsing, signed accounting equations, and CLI for statement digestion."""

from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
import re

from digest_bs import check_report_metadata, clean_cell, parse_amount, select_amount_column
from digest_cli import is_insurance_company, print_equation, run_digest_cli
from item_ids import (
    ASSET_DISPOSAL_INCOME_ID, ASSET_IMPAIRMENT_LOSS_ID, CREDIT_IMPAIRMENT_ID,
    FAIR_VALUE_CHANGE_ID, INVESTMENT_INCOME_ID, OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
    OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID, OTHER_COMPREHENSIVE_INCOME_ID,
    OTHER_COMPREHENSIVE_INCOME_NONCONTROLLING_ID, OTHER_COMPREHENSIVE_TOTAL_ID,
    NONRECLASSIFIABLE_OCI_TAX_EFFECT_ID,
    NONRECLASSIFIABLE_OCI_FAIR_VALUE_ID, NONRECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID,
    RECLASSIFIABLE_OCI_FAIR_VALUE_ID, RECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID,
    NET_PROFIT_OWNERSHIP_CURRENT_ID, OPERATING_COST_ID,
    COMPREHENSIVE_INCOME_OWNERS_ID, COMPREHENSIVE_INCOME_NONCONTROLLING_ID,
    INTEREST_INCOME_ID, FINANCE_INCOME_ID,
    FINANCE_INCOME_DETAIL_ID, ASSET_DISPOSAL_LOSS_ID,
    OTHER_OPERATING_INCOME_ID,
    EPS_ID, EPS_DILUTED_ID, PER_SHARE_ITEMS_ID,
    OPERATING_REVENUE_ID, COMPREHENSIVE_INCOME_ID, OPERATING_PROFIT_ID,
    OPERATING_REVENUE_DETAIL_ID, CASH_FLOW_NET_PARENTS, CLOSING_CASH_ID,
    INVESTING_CASH_FLOW_ID, FINANCING_CASH_FLOW_ID, OPENING_CASH_ID,
    NET_CASH_INCREASE_ID, NET_PROFIT_OPERATIONS_ID, NET_PROFIT_OWNERSHIP_ID,
)
from line_item_chart import CASH_RECEIPT_PATTERNS, LineItem, LineItemChart
from line_item_storage import LineItemStorage
from statement_parsing import split_cells
from statement_tolerance import subtotal_tolerance


@dataclass
class ParsedStatement:
    amounts: dict[int, Decimal | None] = field(default_factory=dict)
    labels: dict[int, str] = field(default_factory=dict)
    original_names: dict[int, str] = field(default_factory=dict)
    fuzzy_rows: dict[int, dict] = field(default_factory=dict)
    ambiguous_rows: dict[int, int] = field(default_factory=dict)
    shifted_items: set[int] = field(default_factory=set)
    derived_items: set[int] = field(default_factory=set)
    signs: dict[int, int] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    unmapped_rows: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class Equation:
    name: str
    target: int
    terms: tuple[tuple[int, int], ...]
    required_terms: tuple[int, ...] = ()


def normalize_label(text):
    label = clean_cell(re.sub(r"【[^】]*(?:】|$)", "", text)).replace("(", "（").replace(")", "）")
    # OCR often confuses the uncommon character 臵 with 置 in 处置.
    label = label.replace("处臵", "处置")
    label = re.sub(r"^[☆★]+", "", label)
    label = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.．]|[（(][一二三四五六七八九十\d]+[）)])", "", label)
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


# Exact-source treatment of separately disclosed deposit cash flows. Keep the
# report's rows intact and aggregate only these verified components for digestion.
SOURCE_CASH_FLOW_ROWS = {
    # Guolian Securities 2020 annual report presents capital contributions
    # as net receipts; map the source caption to the existing contribution item.
    "9bfa0743a727e749b49fba7f890ff71b": {
        "吸收投资收到的现金净额": 830101,
    },
    # Guolian Securities 2024 annual report reports the brokerage net cash
    # increase among operating inflows; classify it as the chart's existing
    # brokerage cash receipt item while preserving the source caption.
    "94aade2f4d6ec33419aaf9e934f72c82": {
        "代理买卖证券增加的现金净额": 810121,
    },
    # Guolian Securities 2021 annual report presents capital contributions
    # as net receipts; map the source caption to the existing contribution item.
    "158e061f149a1dcb4a7a6f5e6f397c13": {
        "吸收投资收到的现金净额": 830101,
    },
    # ICBC Q1 2023 splits customer/interbank deposit movements and presents
    # certificates and trading-liability movements in operating outflows.
    # The parenthesized section tags in the manual export disambiguate rows
    # whose source captions repeat across inflow and outflow sections.
    "15a9e5f0ec1085002db5cc0c251c9d70": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额（经营活动现金流入）": 810103,
        "同业及其他金融机构存放款项净额（经营活动现金流出）": 810221,
        "存款证净额（经营活动现金流出）": 810261,
        "以公允价值计量且其变动计入当期损益的金融负债净额（经营活动现金流入）": 810143,
        "以公允价值计量且其变动计入当期损益的金融负债净额（经营活动现金流出）": 810263,
        "以公允价值计量且其变动计入当期损益的金融资产净额（经营活动现金流出）": 810227,
        "存放中央银行款项净额（经营活动现金流出）": 810205,
        "增加在建工程支付的现金": 820201,
        "购建固定资产、无形资产和其他长期资产支付的现金": 820201,
        "支付债务证券利息": 830203,
        "支付给其他权益工具持有者的股利或利息": 830203,
    },
    # CITIC Securities 2022 H1 places the trading-asset and funds-lent net
    # movements in operating inflows, and borrowed-funds net movement in
    # operating outflows. Its perpetual-bond receipt is included in capital
    # contributions. Preserve the source captions and classify these exact
    # rows by their statement section and subtotal treatment.
    "a7ec8f36b50d490c7bc693e57bcc5386": {
        "为交易目的而持有的金融资产净变动额": 810133,
        "融出资金净变动额": 810104,
        "拆入资金净变动额": 810231,
        "发行永续债收到的现金": 83010102,
    },
    # CITIC Securities 2023 H1 places these two net-change captions under
    # operating cash outflows: funds lent are 810245 and interbank funds
    # borrowed are the decrease-in-borrowings item 810231. The generic label
    # matcher otherwise assigns the latter to operating inflows.
    "1ff17a7d5aecad634323026c33aa30da": {
        "融出资金净变动额": 810245,
        "拆入资金净变动额": 810231,
    },
    # CITIC Securities 2021 Q3 includes perpetual-bond proceeds in the
    # capital-contribution amount; retain the included detail without adding
    # it again to financing cash inflows.
    "fb18485fa8b13fd9b0c4da235ab49b47": {
        "发行永续债收到的现金": 83010102,
    },
    # CITIC Securities 2022 annual statement reports perpetual-bond proceeds
    # as a detail included in its capital-contribution cash inflow.
    "7963a5db56319675ae9f5f74afc632e1": {
        "其中：发行永续债收到的现金": 83010102,
        "发行永续债收到的现金": 83010102,
    },
    # CITIC Securities 2022 Q1 reports perpetual-debt proceeds as included
    # detail of the capital-contribution inflow.
    "9847ef5c95a2942d520c1cde99bbfccb": {
        "发行永续债收到的现金": 83010102,
    },
    # ICBC 2024 Q1: separate deposits from other financial institutions in
    # inflows; classify the contextualized counterpart under deposit outflows.
    # Keep the report's CIP payment and other-equity distribution distinct.
    "de6d39993d3e3388fd33262b456eeabc": {
        "经营活动现金流入：同业及其他金融机构存放款项净额": 810139,
        "经营活动现金流出：同业及其他金融机构存放款项净额": 810221,
        "经营活动现金流出：存放中央银行款项净额": 810205,
        "经营活动现金流出：以公允价值计量且其变动计入当期损益的金融资产净额": 810227,
        "支付给其他权益工具持有者的股利或利息": 830218,
    },
    # CITIC Securities 2022 Q3 includes perpetual-bond proceeds in the
    # capital-contribution amount; retain the included detail without adding
    # it again to financing cash inflows.
    "e6e6f9997b7489d9d1d47cbdfaac331d": {
        "发行永续债收到的现金": 83010102,
    },
    # CITIC Securities 2021 Q1 places the repurchase-funds net decrease among
    # operating inflows. Retain the source label and classify by that placement.
    "6636dd29e93ffc65dc7e8dee4c2e0a76": {
        "回购业务资金净减少额": 810119,
    },
    # CITIC Securities 2020 Q3 prints the subsidiary-acquisition cash line
    # within investing cash inflows (and includes it in that subtotal), despite
    # the caption saying "paid". Classify by the verified statement placement.
    "e0dbc3e66f1cec60d400cef498349150": {
        "购买子公司及其他经营单位支付的现金净额": 820109,
    },
    # CITIC Securities 2018 annual report places the broker net cash line in
    # operating outflows; classify it in that section while retaining its
    # source wording in the manual statement.
    "166f155a6b08ed8955d8d897d02a0a2a": {
        "代理买卖证券收到的现金净额": 810251,
    },
    # CITIC Securities 2018 Q3 reports disposal of trading financial assets
    # as a net operating cash-flow movement. Keep the exact source caption
    # and aggregate it with the trading-financial-assets cash-flow item.
    "0f278d59c0c01ec5dc78bd7313591fe7": {
        "处置交易性金融资产净额": 810227,
    },
    # CITIC Securities 2017 annual report presents proceeds from disposing of
    # trading financial assets in operating cash inflows; use the matching
    # financial-asset decrease item rather than the generic increase item.
    "8e9749516914805199d429bce8e37002": {
        "处置以公允价值计量且其变动计入当期损益的金融资产净额": 810133,
    },
    # CITIC Securities 2017 Q3 places the trading-instrument cash movement
    # within operating inflows and available-for-sale proceeds within
    # investing inflows; map by those printed sections.
    "2d3902465e1dcdf1e4e6c08f624d2b83": {
        "以公允价值计量且其变动计入当期损益的金融工具净增加额": 810133,
        "可供出售金融资产净增加额": 820109,
    },
    # CITIC Securities 2017 Q1 lists trading-asset and funds-lent movements
    # among operating outflows and available-for-sale-asset proceeds among
    # investing inflows. Resolve the signed disclosures by their statement
    # placement while retaining the source captions in the export.
    "d0e2ca212e10f45c2735327322ddba4f": {
        "以公允价值计量且其变动计入当期损益的金融工具净增加额": 810227,
        "拆出资金净流出额": 810209,
        "可供出售金融资产净增加额": 820109,
    },
    # CITIC Securities 2026 Q1 reports perpetual-bond proceeds as a detail
    # included in capital contributions; retain the detail item instead of
    # counting it again as bond issuance proceeds.
    "95be1ce039c19d215d931753c285af96": {
        "发行永续债收到的现金": 83010102,
    },
    # CITIC Securities 2025 Q1 presents perpetual-bond proceeds as a detail
    # included in capital contributions, and other-equity distributions as
    # included in dividend and interest payments.
    "2ecf33359fc0c049d66e0131fb389a74": {
        "发行永续债收到的现金": 83010102,
        "其中：发行永续债收到的现金": 83010102,
        "其中：子公司支付给少数股东的股利、利润": 83020301,
        "对其他权益工具持有者的分配所支付的现金": 830218,
    },
    # CITIC Securities 2024 H1 reports signed net movements in trading assets,
    # funds lent, and funds borrowed across operating inflow/outflow sections;
    # it also lists perpetual-bond proceeds as included detail in capital
    # contributions. Keep the source rows and resolve them by their placement.
    "361943fe584e2f3332f7bc9e056b11d0": {
        "为交易目的而持有的金融资产净变动额": 810133,
        "融出资金净变动额": 810104,
        "拆入资金净变动额": 810231,
        "发行永续债收到的现金": 83010102,
    },
    # CITIC Securities 2024 Q3 reports perpetual-bond proceeds and a
    # distribution to other equity holders as included details of their parents.
    "d9ec8639ba7865ce965e2bd5ae017751": {
        "发行永续债收到的现金": 83010102,
        "对其他权益工具持有者的分配支付的现金": 830218,
    },
    # CITIC Securities 2026 interim report shows perpetual-bond proceeds as a
    # detail included in capital contributions; avoid counting it as separate debt proceeds.
    "14af6fe70512a85cb4eb8492d6607719": {
        "发行永续债收到的现金": 83010102,
    },
    # CITIC Securities 2024 annual statement reports trading-purpose financial
    # asset movements as a net operating cash-flow row and perpetual-bond
    # proceeds as detail included in capital contributions. Preserve captions
    # while mapping the former to its dedicated chart item and the latter to
    # included-detail item 83010102.
    "9c474e5e7f4c7889ba1c29ce52ec4a42": {
        "为交易目的而持有的金融资产现金净额": 810227,
        "其中：发行永续债收到的现金": 83010102,
        "发行永续债收到的现金": 83010102,
    },
    # CITIC Securities 2018 interim cash-flow statement labels two
    # operating outflow components in wording that otherwise remains unmapped.
    "40b709ba4f75026bbbf3a2cbe2f8e9e2": {
        "处置交易性金融资产净额": 810227,
        "拆入资金净减少额": 810231,
    },
    # CITIC Securities 2019 interim report places this trading-asset net
    # disposal row in operating outflows; keep its subtotal classification.
    "0c5204edc047987cf21e504664f4092b": {
        "处置交易性金融资产净额": 810227,
    },
    # CITIC Securities 2021 annual report shows perpetual-bond proceeds as a
    # detail included in contributions, not as a second bond-proceeds row.
    "8030fe9797b4fdb8d12a1f463e46a930": {
        "发行永续债收到的现金": 83010102,
        "其中：发行永续债收到的现金": 83010102,
    },
    # CITIC Securities 2025 annual report presents net changes in trading
    # assets within operating inflows; route the source row to the inflow item.
    # Perpetual-bond proceeds are a detail of capital contributions, not a
    # second financing receipt. Keep both source captions unchanged.
    "4094d19f97de6eac9ad1558070f3a11f": {
        "为交易目的而持有的金融资产净变动额": 810133,
        "发行永续债收到的现金": 83010102,
        "其中：发行永续债收到的现金": 83010102,
    },
    # Conch Cement 2017 presents payment to acquire a subsidiary's minority
    # interest in financing outflows. Keep the source caption and classify it
    # under the financing cash-flow item rather than the similarly named
    # investing item.
    "4b07102583eeac174515e0c0d0dc8869": {
        "购买子公司少数股权支付的现金净额": 830216,
    },
    # CITIC Securities 2025 Q3 separately displays a perpetual-bond detail
    # within capital contributions and a distribution to other equity holders
    # within dividend/interest payments. Retain both source captions while
    # classifying the first as included detail and the second as item 830218.
    "1705e1f016a90f0fff043f1ebb5ad311": {
        "发行永续债收到的现金": 83010102,
        "对其他权益工具持有者的分配支付的现金": 830218,
    },
    # Conch Cement 2023 annual report separately reports the net cash paid
    # to acquire non-controlling interests in financing outflows. Preserve
    # the source caption and map it to the dedicated chart item.
    "18d4f7542d9d3ab9a6303e2d80dba85f": {
        "购买少数股东权益支付的现金净额": 830216,
    },
    # Ningbo Bank 2023 annual statement places the asset-disposal cash row
    # under investing inflows but prints the caption with “支付”; preserve
    # that exact source label and classify the positive receipt as disposal cash.
    "a2b02ea306e969664a6de87b56858c32": {
        "处置固定资产、无形资产和其他长期资产支付的现金": 820105,
    },
    # CITIC Securities 2026 Q3 reports perpetual-bond proceeds as an included
    # detail of capital contributions and other-equity distributions as an
    # included detail of its dividend/interest payment line.
    "0f544ec30d918594b4871618fb836398": {
        "发行永续债收到的现金": 83010102,
        "对其他权益工具持有者分配支付的现金": 830218,
    },
    # SF Holding 2019 annual report uses expanded captions for customer-bank
    # deposit movements and full-width slash forms in cash-flow subtotals.
    # Keep those exact labels in the export while classifying their amounts.
    "f90f3f9b172350d0806aab2c8d6e1150": {
        "吸收存款和同业及其他金融机构存放款项净增加额": 810103,
        "吸收存款和同业及其他金融机构存放款项净减少额": 810221,
        "经营活动产生╱（使用）的现金流量净额": 81,
        "投资活动（使用）╱产生的现金流量净额": 82,
        "现金及现金等价物净增加╱额": 85,
    },
    # SF Holding's 2020 interim statement uses the longer caption for deposit
    # movements; preserve it and classify increases/decreases under the chart's
    # operating cash-flow deposit items.
    "0adfb2980b4254f4f6b85175de81c12c": {
        "吸收存款和同业及其他金融机构存放款项净增加额": 810103,
        "吸收存款和同业及其他金融机构存放款项净减少额": 810221,
    },
    # SF Holding 2020 annual report uses a fuller caption for its deposit
    # outflow; classify it with the chart's operating deposit-decrease item.
    "a46cf80d130d74f3c0ae93bd578a5207": {
        "吸收存款和同业及其他金融机构存放款项净减少额": 810221,
    },
    # SF Holding 2021 interim report presents absorbed deposits as a separate
    # operating cash inflow. Map the exact source caption to the chart's
    # customer-deposit movement item while retaining the reported label.
    "1a2939e8dfd41910931d3c9abe678823": {
        "吸收存款净增加额": 810103,
    },
    # China Shenhua 2021 annual report separately presents term deposits and
    # restricted-use funds within investing outflows; preserve both captions
    # in the export and aggregate them into chart item 820209 for digestion.
    "aa1af251e2cc640a0ad4cc7feb889f33": {
        "存放于金融机构的定期存款": 820209,
        "存放于金融机构的限制用途资金": 820209,
    },
    # China Shenhua 2022 annual report separately presents term deposits and
    # restricted-use funds within investing outflows, and subsidiary
    # non-controlling-interest acquisition within financing outflows. Preserve
    # the source captions while aggregating to the chart's corresponding items.
    "ea1e918777d5362ab63ff05563ed0d4a": {
        "存放于金融机构的定期存款": 820209,
        "存放于金融机构的限制用途资金": 820209,
        "收购子公司少数股东股权支付的现金": 830216,
    },
    # China Shenhua 2024 annual report separately presents restricted-use
    # deposits alongside other investing cash payments and term deposits.
    # The caption is the same restricted-funds disclosure as the chart's
    # existing 820209 synonym (omitting only "净额"); aggregate these source
    # rows for digestion while preserving each row in the exported statement.
    "bd4df7fc72dbf66da7d26ab0745010ba": {
        "存放于金融机构的限制用途资金": 820209,
    },
    # China Shenhua 2023 annual report uses the same restricted-deposit
    # caption under investing cash outflows; aggregate the separately shown
    # amount with term deposits without changing the exported source row.
    "014ecde9ed13e336d9d68a9dcf206cd7": {
        "存放于金融机构的限制用途资金": 820209,
    },
    # Shanghai Silicon 2021 separately reports cash paid to acquire minority
    # interests in subsidiaries in financing activities; preserve it as the
    # dedicated purchase-of-non-controlling-interests item.
    "8b1992fc42da8606389e4ba0b9f65eed": {
        "购买少数股东股权支付的现金": 830216,
    },
    # Shanghai Silicon 2024 Q1 separately reports a third-party loan payment
    # alongside its general investing payment.
    "fe85f1f53e362305035ac397a7065c35": {
        "向第三方贷款支付的现金": 820203,
    },
    # Shanghai Silicon reports shareholder loans and bond proceeds as
    # separate financing receipts. Keep the captions and map each to its
    # appropriate financing item; shareholder loans aggregate with borrowings.
    "f8aa8b1a647dd27c38f2498789492a09": {
        "取得股东借款收到的现金": 830103,
        "取得发行债券收到的现金": 830104,
    },
    "37d982f91ab164a2c4594246a0a80cac": {
        "取得股东借款收到的现金": 830103,
        "发行债券收到的现金": 830104,
    },
    "84b7db5e17b151dc3b1ac406fb4ecf32": {
        "取得股东借款收到的现金": 830103,
        "发行债券收到的现金": 830104,
    },
    # The 2024 interim report separately presents a third-party loan payment
    # within investing activities, alongside the general investment payment.
    "8809746b5de3116440da40406b1ff3b4": {
        "向第三方提供借款支付的现金": 820203,
    },
    # Shanghai Silicon 2019 separately reports loans to related parties as
    # investing outflows; classify this source-specific investment payment
    # under cash paid for investments while retaining the reported caption.
    "efd09373f33b0e5e9f3b9c212b7638b2": {
        "向关联方贷款支付的现金": 820203,
    },
    # Ping An 2020 Q1 and 2019 Q1 report valid bank cash-flow captions that
    # need exact source mappings; 2019 Q1 separates subsidiary disposal cash.
    "af7af8d2a0d8daca4d94492ab5b0e348": {
        "保险业务拆入资金净变动额": 830107,
    },
    "75139aabfb4003a16eb6a08f619a9ab6": {
        "收购子公司收到的现金净额": 820113,
    },
    "a91abdfb50609f4a72b0448352d23d7b": {
        "为交易目的而持有的金融资产的净增加额": 810227,
        "处置子公司减少的现金净额": 820215,
    },
    # Ping An Bank 2017 Q3 splits dividend/bond-interest payments and reports
    # repayment of previously issued other equity instruments separately.
    "9431cab1e1cc5c35c4a36fd6fff2200f": {
        "偿付债券利息支付的现金": 830203,
        "分配股利支付的现金": 830203,
        "为已发行其他权益工具支付的现金": 830213,
    },
    # Ping An 2019 presents the minority-interest acquisition payment as a
    # separate investing cash-flow component under its acquisition subtotal.
    "5ee42414804ed0fc723d71b8d7794678": {
        "购买子公司部分少数股权支付的现金净额": 820207,
        "收购子公司支付的现金净额": 820207,
    },
    # Ping An 2020 reports several valid bank/insurance cash-flow captions
    # that have no generic exact-name match; map only these source rows.
    "0d01e862ae857acbc9cbb38217e9f07e": {
        "银行业务及证券业务拆借资金净增加额": 810107,
        "再保业务产生的现金净额": 810204,
        "保户质押贷款净增加额": 820205,
        "保险业务拆入资金净变动额": 830107,
        "回购股份支付的现金": 830205,
        "支付的其他与筹资活动有关的现金": 830205,
    },
    # Ping An 2020 Q3 uses the same separately disclosed insurance borrowing
    # inflow as its annual report; include it in financing cash inflows.
    "d7e2bec26009576a9cb3e9d0349a8970": {
        "保险业务拆入资金净变动额": 830107,
    },
    # Ping An 2018 uses bank-specific deposit/borrowing captions; its
    # borrowing inflow is the standard net increase in funds borrowed. The
    # minority-stake purchase is a general investment payment in this source.
    "bbe3abfde36c1f098c58ab22becfd663": {
        "银行业务及证券业务拆借资金净增加额": 810107,
        "购买子公司部分少数股权支付的现金": 820207,
        "收购子公司支付的现金净额": 820207,
    },
    # Ping An 2016 reports a banking-business borrowing inflow and two
    # subsidiary acquisition/disposal rows under investing activities.
    "c2cec08565f4f592e650949a71dd9f0c": {
        "银行业务及证券业务拆借资金净增加额": 810107,
        "购买子公司部分少数股权支付的现金净额": 820207,
        "收购和处置子公司支付的现金净额": 820207,
    },
    # Ping An quarterly cash-flow tables separately disclose policyholder
    # pledge-loan increases and bank loan advances; combine them under the
    # chart's single loans-and-advances outflow item for these reports.
    "8ecbc67e849d7ecb8e66a92d1c7e2dbd": {
        "保单质押贷款净增加额": 810203,
        "发放贷款及垫款净增加额": 810203,
    },
    "1ba2ea70215692efaa7f93dd5d8dd872": {
        "保单质押贷款净增加额": 810203,
        "发放贷款及垫款净增加额": 810203,
    },
    "fb302691645f5bc03f7d8feebab45cb3": {
        "保单质押贷款净增加额": 810203,
        "发放贷款及垫款净增加额": 810203,
    },
    "5472dc792394bcc760e8d48020e87c6e": {
        "客户存款和银行同业存放款项净减少额": 810221,
        "购买子公司部分少数股权支付的现金净额": 820213,
        "收购和处置子公司支付的现金净额": 820207,
    },
    "81eb477336b6d18972c3ebd6be09758e": {
        "收购子公司收到的现金净额": 820107,
        "处置子公司收到的现金净额": 820107,
    },
    "ae396d3d1197c7e4d72c89c49921e36a": {
        "购买子公司部分少数股权支付的现金净额": 820213,
        "收购和处置子公司支付的现金净额": 820207,
        "保险业务卖出回购资金净增加额": 830109,
    },
    "5e35e38302b85f17ca3a9db0277ec564": {
        "购买子公司部分少数股权支付的现金净额": 820213,
        "收购和处置子公司支付的现金净额": 820207,
    },
    "38c6f0bc56cd5f9193a4e3aee43c109e": {
        "购买子公司部分少数股权支付的现金净额": 820213,
        "收购和处置子公司支付的现金净额": 820207,
        "客户存款和银行同业存放款项净减少额": 810221,
        "保险业务卖出回购资金净减少额": 830219,
    },
    "c68f6bb2df03fe97f755140de007d56a": {
        "收购子公司支付的现金净额": 820207,
        "处置子公司支付的现金净额": 820207,
        "保险业务拆入资金净变动额": 830107,
    },
    "32122b26f5bcde29ca6cb161af08eb95": {
        "投资活动（使用）╱产生的现金流量净额": 82,
        "收购子公司支付的现金净额": 820207,
    },
    "8a1a6132c56308e3f42e07288f290b20": {
        "投资活动产生╱（使用）的现金流量净额": 82,
        "筹资活动（使用）╱产生的现金流量净额": 83,
    },
    # Postal Savings Bank 2022 Q3 discloses three separate financing costs
    # for issuing shares, bonds, and perpetual debt. Retain the rows in the
    # manual statement and aggregate the first two under other financing
    # payments, whose chart item has no finer split.
    "74d74c636b9fea39f719ab4d02ccbd5a": {
        "为发行股票所支付的现金": 830205,
        "为发行债券所支付的现金": 830205,
        "为发行股票支付的现金": 830205,
        "为发行债券支付的现金": 830205,
    },
    # Guolian Minsheng's 2025 consolidated cash-flow statement describes the
    # net increase in brokerage client funds as cash received from brokerage.
    "1d4f40c8caee1052a5c4bf95ccbdeef5": {
        "代理买卖证券收到的现金净额": 810121,
    },
    # Ping An's 2017 annual report uses the separate finance-leasing
    # outflow item; keep it distinct from the bank's account receivable flow.
    # Ping An reports finance-leasing borrowing repayments as an operating
    # outflow; aggregate this with the other borrowing decrease disclosed in
    # the same subtotal.
    "3a87a95a7e237de65566625acba97628": {
        "银行业务及证券业务拆借资金净减少额": 810231,
        "融资租赁业务借款净减少额": 810231,
    },
    "088bc20d0fd9f3f9e7ee06a9aa3550a7": {"发行永续债收到的现金": 83010102},
    "a98b7f154a3d84feda05d3213ae113be": {"发行永续债收到的现金": 83010102},
    # China MCC's financing totals include perpetual bond receipts in the
    # capital-contribution total for these legacy reports.
    "e064b3689356256bfaf77c6756203bbd": {"发行永续债收到的现金": 83010102},
    "041f7f05b40ca75fddef4f4a23e466e1": {"发行永续债收到的现金": 83010102},
    "b7e43124459bd8f9688dc7c307f90d3d": {"发行永续债收到的现金": 83010102},
    # China MCC's 2017 financing subtotal includes perpetual-bond proceeds
    # within capital contributions; keep this detail out of debt proceeds.
    "05c5fc1b597f9ebeedc67a11d307f6f7": {"发行永续债收到的现金": 83010102},
    "86e8689f9de05bb2884f2e96bea04c1f": {"发行永续债收到的现金": 83010102},
    "ccde272bfd97fd64fcfaabbd414ac7d4": {"发行永续债收到的现金": 83010102},
    # China MCC's consolidated reports include perpetual-bond receipts in
    # "吸收投资收到的现金"; the separate detail is already contained in that
    # amount, not an additional 8301 subtotal component.
    "5f55e6365fb98cb5b6aaee87e02fae43": {"发行永续债收到的现金": 83010102},
    "644a7a1da6766058adba62e54cc17543": {"发行永续债收到的现金": 83010102},
    "34b8d8da2aa37b070d6ce627f7b62d4a": {"发行永续债收到的现金": 83010102},
    "2d6d2e4cdbc19943a3b2480891919a5a": {"发行永续债收到的现金": 83010102},
    "1aed4bc4b697420a1778df495877dd90": {"发行永续债收到的现金": 83010102},
    "c4aa450f3cd95947c2b8e5a628088176": {"发行永续债收到的现金": 83010102},
    "635503961b0f75f62791b281e71bda54": {"发行永续债收到的现金": 83010102},
    "2ef5e91c44dafdb484e8cc0211483116": {
        "投资支付的现金": 820203,
        "取得联营及合营企业支付的现金": 820203,
        "为发行债务证券支付的现金": 830205,
        "为发行和赎回其他权益工具支付的现金": 830205,
        "购买子公司少数股东权益支付的现金": 830205,
    },
    # ICBC's 2025 annual report uses bank-specific net-cash captions. These
    # labels identify rows whose amounts are components of the same chart
    # item and may therefore be safely aggregated during digestion.
    "721cf2bf3ebc5dbff53650dd00b98e48": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额": 810103,
        "存放同业及其他金融机构款项净额": 810205,
        "投资联营及合营企业支付的现金": 820203,
        "投资支付的现金": 820203,
        "购建固定资产、无形资产和其他长期资产支付的现金": 820201,
        "购建固定资产、无形资产和其他 长期资产支付的现金": 820201,
        "增加在建工程支付的现金": 820201,
        "偿还债务证券支付的现金": 830201,
        "支付的利息、手续费及佣金的现金": 810211,
        "支付债务证券利息": 830203,
        "分配普通股股利所支付的现金": 830203,
        "支付给其他权益工具持有者的股利或利息": 830203,
        "支付给少数股东的股利": 830203,
    },
    # ICBC's 2026 Q1 cash-flow statement splits customer deposits from
    # interbank deposits, shows certificate-of-deposit movements in both
    # operating sections, and separately lists the components of investment
    # and financing cash flows. Aggregate only these source-verified rows
    # into the chart's corresponding statement items.
    "eebd969017e800e968cd64b7d5927725": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额": 810103,
        "存款证净额": 810145,
        "收回投资收到的现金": 820101,
        "取得投资收益收到的现金": 820103,
        "处置固定资产、无形资产和其他长期资产（不含抵债资产）收回的现金": 820105,
        "投资支付的现金": 820203,
        "投资联营及合营企业所支付的现金": 820203,
        "购建固定资产、无形资产和其他长期资产支付的现金": 820201,
        "购建固定资产、无形资产和其他 长期资产支付的现金": 820201,
        "增加在建工程支付的现金": 820201,
        "增加在建工程所支付的现金": 820201,
        "支付债务证券利息": 830203,
        "分配普通股股利所支付的现金": 830203,
        "支付给其他权益工具持有者的股利或利息": 830203,
        "支付给少数股东的股利": 830203,
    },
    "3cffaaf7631b67b1464fec2f7b6c9fcb": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额": 810103,
        "存放同业及其他金融机构款项净额": 810129,
        "存放中央银行款项净额": 810129,
        "投资联营及合营企业支付的现金": 820203,
        "投资支付的现金": 820203,
        "支付债务证券利息": 830203,
        "分配普通股股利支付的现金": 830203,
        "支付给其他权益工具持有者的股利或利息": 830203,
        "支付给少数股东的股利": 830203,
    },
    "281d5699d7de61e8474f0af8680dbf47": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额": 810103,
        "投资联营及合营企业支付的现金": 820203,
        "投资支付的现金": 820203,
        "支付债务证券利息": 830203,
        "分配普通股股利所支付的现金": 830203,
        "支付给其他权益工具持有者的股利或利息": 830203,
        "支付给少数股东的股利": 830203,
    },
    "3973ff210ca6ac009b3df710f5b89afd": {
        "收到已到期于金融机构的定期存款": 820109,
        "收回于金融机构的限制用途资金的净额": 820109,
        "存放于金融机构的定期存款": 820209,
        "存放于金融机构的限制用途资金的净额": 820209,
    },
    # This source presents acquisition and disposal cash flows for subsidiaries
    # as separate rows, both of which belong to the chart's combined item 820207.
    "b237481e52e63b8d1c54d221972f0e1c": {
        "购买子公司及其他经营单位支付的现金净额": 820207,
        "处置子公司及其他经营单位支付的现金净额": 820207,
    },
    # This report prints the subsidiary disposal cash item with a "收到"
    # caption inside the investing outflow section; its amount reconciles as
    # an outflow (820207), not as disposal proceeds (820107).
    "e1d0ce810c02976624968ad2e808ed35": {
        "处置子公司收到的现金净额": 820207,
    },
    # SAIC 2016 separately presents cash paid to acquire and dispose of
    # subsidiaries; both detail rows reconcile to the combined investing item.
    "37a853a5c9a2ba57c52ec7b005cc2640": {
        "取得子公司支付的现金净额": 820207,
        "处置子公司支付的现金净额": 820207,
    },
    # Ping An 2017 presents a minority-interest purchase and the net cash
    # from subsidiary acquisitions/disposals as separate details of 820207.
    "25adfef7f624057fb755889a67f86ac2": {
        "购买子公司部分少数股权支付的现金净额": 820207,
    },
    # Guotai Junan Capital reports securities-investment movements in
    # operating cash flows; preserve the source's separate asset categories.
    "05b640b1774a03e7285bfc4d12688bf8": {
        "债权投资净减少额": 810149,
        "其他债权投资净增加额": 810239,
        "其他权益工具净增加额": 810243,
        "返售业务净增加额": 810223,
    },
    "264e5fece516306185779b9d1be59d77": {
        "债权投资净增加额": 810237,
        "其他债权投资净增加额": 810239,
        "其他权益工具净增加额": 810243,
        "融出资金净增加额": 810245,
        "返售业务净增加额": 810223,
    },
    "430c247d061eff1a79e7af375f0b6b2c": {
        "债权投资净减少额": 810149,
        "返售业务净增加额": 810141,
        "其他债券投资净增加额": 810241,
        "融出资金净增加额": 810245,
        "回购业务资金净减少额": 810225,
        "其他权益工具净增加额": 810243,
    },
    # China Railway Rolling Stock classifies the subsidiary minority-interest
    # acquisition payment within financing outflows in these annual reports.
    "868e9605b06b975572af4661da816a0b": {
        "购买子公司少数股东权益支付的现金": 830205,
    },
    "f3780df764a49249639762e9f86ab9c0": {
        "购买子公司少数股东权益支付的现金": 830205,
        "同一控制下收购子公司支付的现金": 830205,
    },
    # China Railway Rolling Stock 2018 statements separately disclose
    # subsidiary minority-interest purchase payments within financing outflows.
    "ab184eda0c6f6ef4e2379c81fdaa17d5": {
        "购买子公司少数股东权益支付的现金": 830205,
    },
    "e9d5799e4d801e8715e1b7d30bc26aca": {
        "购买子公司少数股东权益支付的现金": 830205,
        "同一控制下收购子公司": 830205,
    },
    # China Railway Rolling Stock 2019 H1 separately reports a purchase of
    # subsidiary non-controlling interests within financing outflows.
    "316f0cb0630d434f65e96b6a285e0d3b": {
        "购买子公司少数股东权益支付的现金": 830216,
    },
    # The 2019 Q1 PDF places this positive loan movement in operating inflows,
    # despite the caption saying "net increase". Preserve the row and classify
    # it by its reported cash-inflow section as customer-loan cash received.
    "e9a18038b660f40e14f65d1a9a404831": {
        "客户贷款及垫款净增加额": 810127,
    },
    # ICBC 2025 Q3: aggregate separately disclosed deposits into the chart's
    # combined bank-deposit item; classify the paired reserve/trading-asset
    # outflows and detailed construction/debt-interest/dividend rows by section.
    "2244f5d22959a543d08692e503bdb4fc": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额": 810103,
        "存放同业及其他金融机构款项净额": 810129,
        "存放中央银行款项净额": 810129,
        "存放中央银行款项净额（经营活动现金流出）": 810205,
        "以公允价值计量且其变动计入当期损益的金融资产净额（经营活动现金流出）": 810227,
        "投资支付的现金": 820203,
        "投资联营及合营企业所支付的现金": 820203,
        "购建固定资产、无形资产和其他长期资产支付的现金": 820201,
        "增加在建工程所支付的现金": 820201,
        "支付债务证券利息": 830203,
        "支付给其他权益工具持有者的股利或利息": 830203,
        "支付给少数股东的股利": 830203,
    },
    # ICBC 2025 Q1 separates deposit receipts, reserve deposits and trading
    # financial-asset outflows, and presents certificates of deposit in the
    # operating outflow subtotal. Map by the printed section and aggregate
    # the separately reported pieces only where the chart has a combined item.
    "339b1e2903dab478cd89dc84e69b6126": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额": 810103,
        "存放中央银行款项净额": 810205,
        "存款证净额": 810221,
        "以公允价值计量且其变动计入当期损益的金融资产净额": 810227,
        "增加在建工程支付的现金": 820201,
        "支付债务证券利息": 830203,
        "支付给其他权益工具持有者的股利或利息": 830203,
        "支付给少数股东的股利": 830203,
    },
    # ICBC 2025 H1 separately presents customer and interbank deposits,
    # trading-asset movements under operating outflows, and construction-in-
    # progress spending alongside fixed-asset acquisition. Preserve and
    # aggregate only those source-verified components into their chart items.
    "23ca8b0f223600a89f1908195e029986": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额": 810103,
        "以公允价值计量且其变动计入当期损益的金融资产净额": 810227,
        "增加在建工程支付的现金": 820201,
    },
    # ICBC 2024 annual statement separately reports customer and interbank
    # deposit inflows, reserve deposit decreases, trading-asset outflows,
    # and construction-in-progress spending. Aggregate the equivalent rows
    # while using section context for the repeated financial-liability label.
    "7f03343ca3efe71dc5e8a43dd29ed0b0": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额": 810103,
        "存放同业及其他金融机构款项净额": 810129,
        "存放中央银行款项净额": 810129,
        "以公允价值计量且其变动计入当期损益的金融资产净额": 810227,
        "增加在建工程支付的现金": 820201,
        "增加在建工程所支付的现金": 820201,
    },
    # ICBC 2024 H1 separates deposit, reserve and certificate movements
    # across operating inflows/outflows; it also presents trading-asset and
    # construction-in-progress outflows plus dividend details separately.
    "1dc200f30e090a018619fb0c03157edb": {
        "客户存款净额": 810103,
        "同业及其他金融机构存放款项净额": 810103,
        "存放同业及其他金融机构款项净额": 810129,
        "以公允价值计量且其变动计入当期损益的金融资产净额": 810227,
        "增加在建工程支付的现金": 820201,
        "支付债务证券利息": 830203,
        "支付给其他权益工具持有者的股利或利息": 830203,
        "支付给少数股东的股利": 830203,
    },
    # ICBC 2024 Q3/2023 Q3 use expanded wording for construction-in-progress
    # payments. These are included in the fixed-asset acquisition subtotal.
    "00d06c439d8eba1313214bf8a73a8b7d": {
        "增加在建工程支付的现金": 820201,
        "同业及其他金融机构存放款项净额": 810139,
        "存放同业及其他金融机构款项净额": 810129,
        "存放中央银行款项净额": 810129,
    },
    "d278b3a3cf31ad41f9e1e8e12e24c25c": {
        "增加在建工程支付的现金": 820201,
        "同业及其他金融机构存放款项净额（经营流出）": 810221,
        "以公允价值计量且其变动计入当期损益的金融资产净额（经营流入）": 810134,
        "存放中央银行款项净额": 810205,
    },
    "3a572f178a1796103c316817dd5240d5": {
        "增加在建工程支付的现金": 820201,
        "同业及其他金融机构存放款项净额": 810139,
        "存放中央银行款项净额": 810205,
        "经营活动产生的现金流量净额（附注四、44）": 81,
        "年末现金及现金等价物余额（附注四、43）": 87,
    },
    "f6c8521d7431f387de79df7185f8720f": {
        "增加在建工程支付的现金": 820201,
        "同业及其他金融机构存放款项净额": 810221,
    },
}

# China New Industries' 2025 annual-report PDF text layer substitutes the
# character "三" for opening parentheses in several income-statement captions.
# Resolve only those exact source captions; the stored Markdown remains intact.
SOURCE_INCOME_ROWS = {
    "7c0752d4dc82f2a1e8de83e836fabfd3": {"母公司股东的综合收益": 5801},
    "0b3d644adb631dd54a6a451ffa229c1c": {"母公司股东的综合收益": 5801},
    "7c0752d4dc82f2a1e8de83e836fabfd3": {"母公司股东的综合收益": 5801},
    # Sinopec 2023 H1 uses the abbreviated parent comprehensive-income label.
    "64baee9cf803b80d202613931e3b7656": {
        "母公司股东的综合收益": 5801,
    },
    # Sinopec 2016 annual report abbreviates the parent comprehensive-income label.
    "7aaf8634253a41f636bde490915fbf13": {
        "母公司股东的综合收益": 5801,
    },
    # Sinopec 2017 H1 uses the abbreviated parent comprehensive-income label.
    "59399c4fbd4e02c4a468b814a8ab807f": {
        "母公司股东的综合收益": 5801,
    },
    # Guolian Securities 2024 annual report presents营业成本 as an aggregate
    # expense parent. Map it to the parent item so its separately disclosed
    # expense components are not double-counted in operating profit.
    "94aade2f4d6ec33419aaf9e934f72c82": {
        "营业成本": 42,
    },
    # Sinopec 2017 annual report uses the abbreviated parent comprehensive-income label.
    "13b23a5c80761069fd196c5debee81da": {
        "母公司股东的综合收益": 5801,
    },
    # Sinopec 2019 H1 uses the short parent comprehensive-income attribution label.
    "07070c91201103d7f55eac109da025ad": {
        "母公司股东的综合收益": 5801,
    },
    # Sinopec 2019 annual report uses the short parent comprehensive-income label.
    "a23f9bcd8b0de0cc10656152b9eca0ce": {
        "母公司股东的综合收益": 5801,
    },
    # Sinopec 2018 annual report uses a shortened parent comprehensive-income label.
    "e260c26fb81ef16d4d4de29886bfdf09": {
        "母公司股东的综合收益": 5801,
    },
    # Sinopec 2018 H1 uses the same shortened parent comprehensive-income label.
    "608a2af178df40756711ba3cd4a8770a": {
        "母公司股东的综合收益": 5801,
    },
    # Sinopec 2022 H1 abbreviates the parent comprehensive-income attribution.
    "8eadcde71aa4f8f7354d94a0316cf9f7": {
        "母公司股东的净利润": 560201,
        "母公司股东的综合收益": 5801,
    },
    # ICBC Q1 2023 prints minority and parent attribution rows beneath
    # separate net-profit and comprehensive-income headings.
    "15a9e5f0ec1085002db5cc0c251c9d70": {
        "净利润归属于：母公司股东": 560201,
        "净利润归属于：少数股东": 560203,
        "本期综合收益总额归属于：母公司股东": 5801,
        "本期综合收益总额归属于：少数股东": 5803,
    },
    # ICBC reports the residual OCI amounts in the corresponding "other"
    # subsections; preserve them as the existing OCI detail items.
    "d278b3a3cf31ad41f9e1e8e12e24c25c": {
        "其他（不可重分类）": 57010199,
        "其他（可重分类）": 57010399,
    },
    "f6c8521d7431f387de79df7185f8720f": {
        "其他（不可重分类）": 57010199,
        "其他（可重分类）": 57010399,
    },
    "3a572f178a1796103c316817dd5240d5": {
        "本年综合收益总额归属于：少数股东": 5803,
    },
    # CITIC Securities 2022 H1 shows the associate and joint-venture return
    # as a detail beneath total investment income. Retain it as the chart's
    # existing investment-income detail item.
    "a7ec8f36b50d490c7bc693e57bcc5386": {
        "对联营及合营公司的投资收益": 411101,
    },
    # Sinopec's 2020 annual report lists comprehensive-income ownership rows
    # beneath a separate "归属于：" heading.
    "d327f2a3123012ff905c38a9858e8b46": {
        "母公司股东的综合收益": 5801,
    },
    # Sinopec 2020 H1 captions use loss/profit wording variants for standard
    # income-statement items; map these exact source labels to existing items.
    "a9c5681027c8013b66700cc552647ee4": {
        "所得税（利得）/费用": 55,
        "净（亏损）/利润": 56,
        "持续经营净（亏损）/利润": 560101,
        "母公司股东的净（亏损）/利润": 560201,
        "综合（损失）/收益总额": 58,
        "母公司股东的综合收益": 5801,
    },
    # Sinopec 2022 annual report prints ownership-level comprehensive income
    # under shorter labels than the chart; retain the reported amounts under
    # the corresponding comprehensive-income items.
    "8fb1af89a92c5f13afcdd7c22b8df915": {
        "母公司股东的综合收益": 5801,
        "少数股东的综合收益": 5803,
    },
    # Sinopec 2025 H1 prints the comprehensive-income ownership rows below a
    # separate "归属于：" heading, so the owner captions stand alone.
    "bc91aadb28cdd5aca635e7590ff4ee12": {
        "母公司股东的综合收益": 5801,
        "少数股东的综合收益": 5803,
    },
    # Sinopec 2024 annual report shortens the parent-attributable comprehensive
    # income caption; it is the existing parent comprehensive-income item.
    "8fa12aa6f7a32f680ce65b89bd637df4": {
        "母公司股东的综合收益": 5801,
    },
    # CRRC 2025 H1 prefixes the two OCI subsection labels with plain Arabic
    # numerals; map those section totals to their existing chart items.
    "f3d20a8151e3e8861ad15c7a2676cd77": {
        "1不能重分类进损益的其他综合收益": 570101,
        "2将重分类进损益的其他综合收益": 570103,
    },
    # CITIC Securities 2018 Q3 discloses brokerage, investment-banking, and
    # asset-management net fee income with shorter captions than the chart.
    "0f278d59c0c01ec5dc78bd7313591fe7": {
        "经纪业务净收入": 410705,
        "投资银行业务净收入": 410706,
        "资产管理业务净收入": 410707,
    },
    # Conch Cement 2017 uses an impairment-loss caption with its reversal sign
    # convention and a variant of the equity-method OCI caption. Resolve both
    # to their existing income-statement items without changing source labels.
    "4b07102583eeac174515e0c0d0dc8869": {
        "资产减值损失（转回以“－”号填列）": 4227,
        "权益法下在被投资单位以后将重分类进损益的其他综合收益中享受的份额": 57010301,
    },
    # Ningbo Bank's 2023 annual report spells out the fair-value change in
    # equity instruments within OCI; retain the source caption and map to the
    # existing specific non-reclassifiable OCI item.
    "a2b02ea306e969664a6de87b56858c32": {
        "以公允价值计量且其变动计入其他综合收益的权益工具公允价值变动": 57010105,
    },
    # China Shenhua 2017 annual report uses the older combined "(损失)收益"
    # captions for OCI attribution and its reclassifiable subsection. Map the
    # source's four OCI rows to their existing chart items without altering
    # the separately reported amounts or ownership split.
    "2fb7e4bcb792a67062e306dfd482786f": {
        "权益法下在被投资单位以后将重分类进损益的其他综合（损失）收益中享有的份额": 57010301,
        "归属于少数股东的其他综合（损失）收益的税后净额": 5703,
        "归属于母公司所有者的其他综合（损失）收益的税后净额": 5701,
        "以后将重分类进损益的其他综合（损失）收益": 570103,
    },
    # China Shenhua 2016 annual report labels the non-reclassifiable OCI
    # subtotal as a loss heading; retain the amounts and map the subsection to
    # its non-reclassifiable OCI group.
    "99b5234b88948d9eaef13a368cdbf6df": {
        "以后不能重分类进损益的其他综合损失": 570101,
    },
    # SF Holding 2019 annual report uses full-width slash captions that do not
    # match the standard chart labels after normalization. Preserve each source
    # caption and map it only for this report.
    "f90f3f9b172350d0806aab2c8d6e1150": {
        "财务（费用）╱收入": 4225,
        "公允价值变动收益╱": 47,
        "营业利润╱": 51,
    },
    # China Shenhua 2023 interim labels the income-statement line as
    # impairment loss/reversal; map this report's exact caption to the
    # existing credit-impairment item while retaining the source wording.
    "4eee20a8172ce9d360141c3ab1a485a2": {
        "信用减值损失（转回以“-”号填列）": 48,
    },
    # China Life 2024 insurer OCI rows map to the specific reclassifiable
    # debt-investment components; keep their original source labels in exports.
    "a46ca96e6e0d9da29bb63307a1d502bc": {
        "减：前期计入其他综合收益当期转入损益的净额": 57010305,
        "前期计入其他综合收益当期转入损益的净额": 57010305,
        "其他债权投资信用损失准备": 57010307,
    },
    "de6c601a996aa46079fb9deb8596c572": {
        "减：前期计入其他综合收益当期转入损益的净额": 57010305,
        "前期计入其他综合收益当期转入损益的净额": 57010305,
        "其他债权投资信用损失准备": 57010307,
    },
    "bc1f07a260e88050a555931b2f3bd621": {
        "减：前期计入其他综合收益当期转入损益的净额": 57010305,
        "前期计入其他综合收益当期转入损益的净额": 57010305,
        "其他债权投资信用损失准备": 57010307,
    },
    "9431cab1e1cc5c35c4a36fd6fff2200f": {"所得税费用": 55},
    "af7af8d2a0d8daca4d94492ab5b0e348": {"所得税": 55},
    "75139aabfb4003a16eb6a08f619a9ab6": {"所得税": 55},
    "a91abdfb50609f4a72b0448352d23d7b": {
        "所得税": 55,
        "债权投资终止确认产生的损益": 411103,
    },
    "6b078f775e0653f85ba7733a7014821e": {"所得税": 55},
    "3a7aed6956e0caed348a0c0aaea81fff": {"所得税": 55},
    "b8bc6ba7d90573cd14f8988b7f0d6db5": {"所得税": 55},
    "46bfc8f840c81b94542922e5b3f4f3b6": {"所得税": 55},
    "d7e2bec26009576a9cb3e9d0349a8970": {"所得税": 55},
    # Ping An's 2017 statement presents income tax as a separate loss-side row.
    "25adfef7f624057fb755889a67f86ac2": {
        "所得税": 55,
    },
    "32122b26f5bcde29ca6cb161af08eb95": {
        "所得税": 55,
    },
    "8a1a6132c56308e3f42e07288f290b20": {
        "所得税": 55,
    },
    "fb302691645f5bc03f7d8feebab45cb3": {
        "所得税": 55,
    },
    "5472dc792394bcc760e8d48020e87c6e": {
        "所得税": 55,
    },
    "4283272c9f516dc260f967cf9f12efcd": {
        "所得税": 55,
        "以摊余成本计量的金融资产终止确认产生的（损失）／收益": 411103,
        "以公允价值计量且其变动计入其他综合收益的债务工具公允价值变动": 57010303,
        "以公允价值计量且其变动计入其他综合收益的债务工具信用损失准备": 57010307,
    },
    "81eb477336b6d18972c3ebd6be09758e": {
        "所得税": 55,
        "以摊余成本计量的金融资产终止确认产生的损失": 411103,
        "债务工具公允价值变动": 57010303,
        "债务工具信用损失准备": 57010307,
        "影子会计调整（将重分类进损益）": 57010325,
        "影子会计调整（不能重分类进损益）": 57010111,
    },
    "ae396d3d1197c7e4d72c89c49921e36a": {
        "所得税": 55,
        "债务工具公允价值变动": 57010303,
        "债务工具信用减值准备": 57010307,
        "其他综合收益中享有的份额": 57010301,
        "权益工具公允价值变动": 57010105,
        "以公允价值计量且其变动计入其他综合收益的权益工具公允价值变动": 57010105,
        "影子会计调整（将重分类进损益）": 57010325,
        "影子会计调整（不能重分类进损益）": 57010111,
    },
    "5e35e38302b85f17ca3a9db0277ec564": {
        "所得税": 55,
        "权益法下在被投资单位以后将重分类进损益的其他综合收益中享有的份额": 57010301,
        "以公允价值计量且其变动计入其他综合收益的债务工具的公允价值变动": 57010303,
        "可供出售金融资产变动": 57010323,
        "影子会计调整（将重分类进损益）": 57010325,
        "以公允价值计量且其变动计入其他综合收益的权益工具的公允价值变动": 57010105,
        "影子会计调整（不能重分类进损益）": 57010111,
    },
    "38c6f0bc56cd5f9193a4e3aee43c109e": {
        "所得税": 55,
    },
    "c68f6bb2df03fe97f755140de007d56a": {
        "所得税": 55,
        "收益╱": 411103,
        "以公允价值计量且其变动计入其他综合收益的债务工具公允价值变动": 57010303,
        "以公允价值计量且其变动计入其他综合收益的债务工具信用损失准备": 57010307,
    },
    "5ee42414804ed0fc723d71b8d7794678": {
        "所得税": 55,
    },
    # Ping An 2016 reports income tax separately and presents the shadow-
    # accounting adjustment within reclassifiable OCI.
    "c2cec08565f4f592e650949a71dd9f0c": {
        "退保金": 4207,
        "所得税": 55,
        "可供出售金融资产变动": 57010303,
        "影子会计调整": 57010325,
    },
    # Ping An 2018 has loss-side revenue captions and OCI rows whose
    # source hierarchy identifies the appropriate chart item.
    "bbe3abfde36c1f098c58ab22becfd663": {
        "汇兑损失": 4117,
        "资产处置损失": 4121,
        "所得税": 55,
        "2018年度三、营业利润": 51,
        "其他债权投资公允价值变动": 57010303,
        "可供出售金融资产变动": 57010323,
        "影子会计调整（将重分类进损益）": 57010325,
        "影子会计调整（不能重分类进损益）": 57010111,
        "其他权益工具投资公允价值变动": 57010105,
    },
    # Ping An's 2020 statement has explicit insurance and OCI captions which
    # need exact source-specific chart assignments.
    "0d01e862ae857acbc9cbb38217e9f07e": {
        "退保金": 4207,
        "所得税": 55,
        "以公允价值计量且其变动计入其他综合收益的债务工具公允价值变动": 57010303,
        "影子会计调整（将重分类进损益）": 57010325,
        "其他": 57010399,
        "影子会计调整（不能重分类进损益）": 57010111,
        "其他权益工具投资公允价值变动": 57010105,
    },
    # Ping An 2021 labels shadow-accounting OCI adjustments under the
    # reclassifiable/non-reclassifiable headings. Treat each as the
    # corresponding insurance-contract finance-change category within that OCI subsection.
    "4397eefe6134bc688c3dc4eda6580d57": {
        "营业收入合计": 41,
        "影子会计调整（将重分类进损益）": 57010325,
        "影子会计调整（不能重分类进损益）": 57010111,
    },
    # This securities company's statement reports gross revenue and expense
    # subtotals, while the line captions "营业收入" / "营业成本" are broader
    # totals than the standard industrial chart's corresponding leaf items.
    # Assign the aggregate revenue/cost captions and source-specific bank-style
    # revenue details to the source's hierarchy.
    "1d4f40c8caee1052a5c4bf95ccbdeef5": {
        "营业收入": 41,
        "手续费及佣金净收入": 4107,
        "投资收益": 4111,
        "其他收益": 4113,
        "公允价值变动收益": 4115,
        "汇兑收益": 4117,
        "其他业务收入": 4119,
        "资产处置收益": 4121,
        "营业成本": 42,
        "税金及附加": 4217,
        "业务及管理费": 4218,
        "其他业务成本": 4201,
        "营业利润": 51,
        "信用减值损失（收益以“-”号填列）": 4229,
    },
    "cb1db7f59a57e3f6390f137cd2a4701c": {
        "投资收益三损失以“－”号填列": 44,
        "汇兑收益三损失以“-”号填列": 45,
        "净敞口套期收益三损失以“－”号填列": 46,
        "公允价值变动收益三损失以“－”号填列": 47,
        "信用减值损失三损失以“-”号填列": 48,
        "资产减值损失三损失以“-”号填列": 49,
        "资产处置收益三损失以“-”号填列": 50,
        "营业利润三亏损以“－”号填列": 51,
        "利润总额三亏损总额以“－”号填列": 54,
        "净利润三净亏损以“－”号填列": 56,
        "持续经营净利润三净亏损以“－”号填列": 560101,
        "终止经营净利润三净亏损以“－”号填列": 560103,
        "三一不能重分类进损益的其他综合收益": 570101,
        "三二将重分类进损益的其他综合收益": 570103,
        "三一基本每股收益": 5901,
        "三二稀释每股收益": 5903,
    },
}
SOURCE_INCOME_SIGNS = {
    # China Shenhua's 2019 interim income statement presents the asset-
    # impairment reversal in parentheses under the deduction section. Its
    # negative source amount therefore offsets the expense in operating profit.
    "cdcc3054204cd8858c28df1f6f04ad0c": {
        "资产减值损失": -1,
    },
}
SOURCE_INCOME_IGNORED_ROWS = {
    "7c0752d4dc82f2a1e8de83e836fabfd3": {
        "同一控制下企业合并中被合并方在合并前实现的净（损失）/利润",
    },
    # These pre-merger profit/loss rows are supplementary detail already
    # included in consolidated net profit; retain them in the statement.
    "7c0752d4dc82f2a1e8de83e836fabfd3": {
        "同一控制下企业合并中被合并方在合并前实现的净（损失）/利润",
    },
    "0b3d644adb631dd54a6a451ffa229c1c": {
        "同一控制下企业合并中被合并方在合并前实现的净亏损",
    },
    # This report discloses consolidated OCI components without allocating
    # them between owners and non-controlling interests. Keep those source
    # rows in the manual statement and digest the reported consolidated OCI
    # total without assigning its components to an ownership category. The
    # pre-merger profit detail is included in net profit, not an extra item.
    "d327f2a3123012ff905c38a9858e8b46": {
        "同一控制下业务合并中被合并方在合并前实现的净利润",
        "其他权益工具投资公允价值变动",
        "权益法下可转损益的其他综合损失",
        "公允价值套期储备",
        "现金流量套期储备",
        "外币财务报表折算差额",
    },
    # The pre-merger loss is supplementary detail within net profit. Keep the
    # source row but do not count it as an additional profit component.
    "8fb1af89a92c5f13afcdd7c22b8df915": {
        "同一控制下企业合并中被合并方在合并前实现的净损失",
    },
    # The 2018 annual report marks the former impairment caption not applicable
    # after reporting its amount as other asset impairment loss. Preserve the
    # printed N/A row without parsing it as an additional zero amount.
    "166f155a6b08ed8955d8d897d02a0a2a": {"资产减值损失"},
    # Associate-company investment income is a disclosed component of
    # investment income, not a separate additive line in the income totals.
    "9c474e5e7f4c7889ba1c29ce52ec4a42": {
        "对联营公司和合营公司的投资收益",
    },
    # The pre-merger loss under common control is supplementary detail within
    # net profit, not an additional chart line; retain it in the export.
    "f90f3f9b172350d0806aab2c8d6e1150": {
        "同一控制下企业合并中被合并方在合并前实现的净亏损",
    },
    # SF Holding's 2020 interim statement discloses the acquiree's pre-merger
    # loss under common control as supplementary detail. Preserve it in the
    # export without treating it as another chart line in the profit total.
    "0adfb2980b4254f4f6b85175de81c12c": {
        "同一控制下企业合并中被合并方在合并前实现的净亏损",
    },
    # SF Holding's 2020 income statement separately discloses the acquiree's
    # pre-merger loss under common control. It is explanatory detail, not an
    # additional chart line; retain it in the export without double-counting it.
    "a46cf80d130d74f3c0ae93bd578a5207": {
        "同一控制下企业合并中被合并方在合并前实现的净亏损",
    },
    # SF Holding 2018 annual report discloses the acquiree's pre-merger
    # profit/loss under common control as supplementary detail within net
    # profit, not as an additional income-statement component.
    "4e05e7567d761ed5233910a408daf133": {
        "同一控制下企业合并中被合并方在合并前实现的净（亏损）/利润",
    },
    # Ping An Bank's pre-provision presentation reports operating expenses
    # and pre-provision profit before the impairment loss. They are intermediate
    # subtotals; the detail rows and final operating-profit row reconcile.
    "9431cab1e1cc5c35c4a36fd6fff2200f": {"营业支出", "准备前营业利润"},
    # This breakdown is disclosed within investment income and is not an
    # additional component of the revenue subtotal.
    "bbe3abfde36c1f098c58ab22becfd663": {"债权投资终止确认产生的收益"},
    # These details are included in the printed net subtotals above them.
    "1d4f40c8caee1052a5c4bf95ccbdeef5": {
        "经纪业务手续费净收入",
        "投资银行业务手续费净收入",
        "资产管理业务手续费净收入",
        "利息收入",
        "利息支出",
    },
    "cb1db7f59a57e3f6390f137cd2a4701c": {
        "三一按经营持续性分类",
        "三二按所有权归属分类",
    },
}


def parse_statement(markdown, chart, statement, reporting_date=None, *, pdf_hash=None,
                    stock_code=None):
    state = ParsedStatement()
    cash_receipt_labels = {item_id: set() for item_id in CASH_RECEIPT_PATTERNS}
    allowed = lambda item_id: (int(str(OPERATING_REVENUE_ID)[:2])
                               <= int(str(item_id)[:2]) <= int(str(PER_SHARE_ITEMS_ID)[:2])
                               if statement == "income_statement" else
                               int(str(CASH_FLOW_NET_PARENTS[0])[:2])
                               <= int(str(item_id)[:2]) <= int(str(CLOSING_CASH_ID)[:2]))
    names = {name: item for name, item in chart.items.items() if allowed(item.item_id)}

    def find_item(label, fuzzy=True):
        normalized_label = normalize_label(label)
        source_rows = SOURCE_CASH_FLOW_ROWS.get(pdf_hash, {}) if statement == "cash_flow_statement" else {}
        if normalized_label in source_rows:
            return chart._items_by_id.get(source_rows[normalized_label]), False, None
        matching_label = re.sub(r"（损失）[/／]转回$", "损失", normalized_label)
        if (statement == "income_statement" and not bank_income_statement
                and matching_label in {"投资收益", "投资损失"}):
            # The chart repeats these captions under bank revenue item 4111.
            # In a standard income statement they belong to investment
            # income/loss item 44 instead.
            item = (chart._items_by_id.get(INVESTMENT_INCOME_ID)
                    or chart.get(matching_label))
            return item, False, 1.0
        if (statement == "income_statement"
                and matching_label.startswith("财务费用（收益以")
                and "号填列）" in matching_label):
            # Some reports disclose net finance income as a negative finance
            # expense. The chart has one canonical caption, but punctuation
            # and spacing vary across source reports.
            return chart._items_by_id.get(FINANCE_INCOME_ID), False, 1.0
        if (statement == "income_statement" and re.fullmatch(
                r"(?:分类为)?以公允价值计量且其变动计入其他综合收益的金融资产公允价值变动(?:损益)?",
                matching_label)):
            # The generic FVOCI caption appears in either OCI group. It can
            # also be disclosed separately from other debt investments, so
            # retain its own reclassifiable component when that is its section.
            item_id = {
                OTHER_COMPREHENSIVE_GROUP_CURRENT_ID: NONRECLASSIFIABLE_OCI_FAIR_VALUE_ID,
                OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID: RECLASSIFIABLE_OCI_FAIR_VALUE_ID,
            }.get(oci_group)
            return chart._items_by_id.get(item_id), False, None
        if statement == "income_statement" and matching_label == "影子会计调整":
            # Shadow-accounting adjustments inherit the reclassification
            # treatment of the OCI group in which the source discloses them.
            # The chart's insurance-contract finance-change items represent
            # the liability-side adjustment described by shadow accounting.
            item_id = {
                OTHER_COMPREHENSIVE_GROUP_CURRENT_ID: NONRECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID,
                OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID: RECLASSIFIABLE_OCI_INSURANCE_FINANCE_CHANGE_ID,
            }.get(oci_group)
            if item_id is not None:
                return chart._items_by_id.get(item_id), False, None
        if statement == "cash_flow_statement":
            for item_id, pattern in CASH_RECEIPT_PATTERNS.items():
                if pattern.fullmatch(matching_label):
                    item = chart._items_by_id.get(item_id)
                    if item is not None:
                        return item, False, 1.0
        # Tax effects and generic reclassifiable FVOCI disclosures require
        # their OCI parent on every matching path, including fuzzy matching.
        eligible_names = [(name, item) for name, item in names.items()
                          if (item.item_id != NONRECLASSIFIABLE_OCI_TAX_EFFECT_ID
                              or oci_group == OTHER_COMPREHENSIVE_GROUP_CURRENT_ID)
                          and (item.item_id != RECLASSIFIABLE_OCI_FAIR_VALUE_ID
                               or oci_group == OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID)]
        item = next((item for name, item in eligible_names
                     if normalize_label(name) == matching_label), None)
        if item is not None:
            return item, False, 1.0
        if item is None and len(label) >= 8:
            item = next((item for name, item in eligible_names
                         if normalize_label(name).startswith(matching_label)), None)
        if item is not None:
            return item, False, 1.0
        if fuzzy and len(matching_label) >= 4:
            scores = {}
            candidates = list(eligible_names)
            candidates.extend(
                (alias, chart._items_by_id[item_id])
                for alias, item_id in aliases.items()
                if item_id in chart._items_by_id and allowed(item_id)
            )
            for name, candidate in candidates:
                normalized_name = normalize_label(name)
                if len(normalized_name) < 4:
                    continue
                score = SequenceMatcher(None, matching_label, normalized_name).ratio()
                previous = scores.get(candidate.item_id)
                if previous is None or score > previous[0]:
                    scores[candidate.item_id] = (score, candidate)
            ranked = sorted(scores.values(), key=lambda match: match[0], reverse=True)
            if (ranked and ranked[0][0] >= 0.70
                    and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.12)):
                return ranked[0][1], True, ranked[0][0]
        return None, False, None

    aliases = {"归属于母公司所有者的净利润": NET_PROFIT_OWNERSHIP_CURRENT_ID,
               "营业税金及附加": 4217,
               "财务净收益": 4225,
               "提取保险责任合同准备金净额": 4211,
               "归属于母公司所有者的其他综合收益的税后净额": OTHER_COMPREHENSIVE_INCOME_ID,
               "归属于母公司股东的其他综合收益的税后净额": OTHER_COMPREHENSIVE_INCOME_ID,
               "归属母公司股东的其他综合收益的税后净额": OTHER_COMPREHENSIVE_INCOME_ID,
               "归属于母公司股东的综合收益总额": COMPREHENSIVE_INCOME_OWNERS_ID,
               "重新计算设定受益计划的变动额": 57010101,
               "现金流量套期有效部分": 57010309,
               "套期成本-远期要素": 57010313,
               # This shorter income-statement heading is also an equity
               # label (311005) in the balance-sheet chart.
               "其他综合收益": OTHER_COMPREHENSIVE_TOTAL_ID,
               "其他综合收益的税后净额小计": OTHER_COMPREHENSIVE_TOTAL_ID,
               "资产处置（损失）/收益": ASSET_DISPOSAL_INCOME_ID,
               "对联营及合营公司投资收益": 4401,
               "以摊余成本计量的金融资产终止确认产生的收益": 4403,
               "公允价值变动损益": FAIR_VALUE_CHANGE_ID,
               "信用减值转回": CREDIT_IMPAIRMENT_ID,
               # Reversal of asset impairment is reported in the same
               # operating-profit adjustment row as asset impairment loss.
               "资产减值转回": 49,
               "投资活动使用的现金流量净额": INVESTING_CASH_FLOW_ID,
               "经营活动产生/（使用）的现金流量净额": 81,
               "经营活动产生/使用的现金流量净额": 81,
               "经营活动产生（使用）的现金流量净额": 81,
               "投资活动产生/（使用）的现金流量净额": INVESTING_CASH_FLOW_ID,
               "投资活动产生/使用的现金流量净额": INVESTING_CASH_FLOW_ID,
               "投资活动产生（使用）的现金流量净额": INVESTING_CASH_FLOW_ID,
               "筹资活动（使用）/产生的现金流量净额": FINANCING_CASH_FLOW_ID,
               "筹资活动产生/（使用）的现金流量净额": FINANCING_CASH_FLOW_ID,
               "筹资活动产生/(使用)的现金流量净额": FINANCING_CASH_FLOW_ID,
               "筹资活动使用的现金流量净额": FINANCING_CASH_FLOW_ID,
               "筹资活动使用现金流量净额": FINANCING_CASH_FLOW_ID,
               "收到已到期于金融机构的定期存款": 820109,
               "存放于金融机构的定期存款": 820209,
               "存放于金融机构的限制用途资金的净额": 820209,
               "黄金租赁业务收到的现金": 830106,
               "收回投资所收到的现金": 820101,
               "取得投资收益所收到的现金": 820103,
               "处置固定资产、无形资产和其他长期资产收到的现金净额": 820105,
               "处置固定资产、无形资产和其他长期资产而收回的现金净额": 820105,
               "取得子公司及其他经营单位收到的现金净额": 820107,
               "取得子公司及其他营业单位收到的现金净额": 820107,
               "处置子公司及其他经营单位收到的现金净额": 820107,
               "购买子公司收到的现金净额": 820107,
               "非同一控制下企业合并收到的现金": 820107,
               "收到的其他与投资有关的现金": 820109,
               "收到的其他与投资活动有关的现金": 820109,
               # This report concatenates the tail of the preceding
               # subsidiary-acquisition label with the current cash-receipt
               # label; the amount belongs to 820109.
               "购买子公司收到的现金收到其他与投资活动有关的现金": 820109,
               "投资所支付的现金": 820203,
               "取得子公司及其他经营单位支付的现金": 820207,
               "取得子公司及其他经营单位支付的现金净额": 820207,
               "取得子公司及其他营业单位支付的现金净额": 820207,
               "处置子公司及其他经营单位支付的现金净额": 820207,
               "支付的其他与投资活动有关的现金": 820209,
               "收到的其他与经营活动有关现金": 810125,
               "收到的其他与经营活动有关的现金": 810125,
               "收到的政府补助": 810135,
               "支付的其他与经营活动有关现金": 810219,
               "支付的其他与经营活动有关的现金": 810219,
               "支付的其它与经营活动有关现金": 810219,
               "吸收投资所收到的现金": 830101,
               "借款所收到的现金": 830103,
               "收到的其他与筹资活动有关的现金": 830105,
               "偿还债务所支付的现金": 830201,
               "偿付利息支付的现金": 830203,
               "分配股利、利润和偿付利息所支付的现金": 830203,
               "支付的其他与筹资活动有关的现金": 830205,
               "发行债券和短期融资券收到的现金": 830104,
               "发行债券所收到的现金": 830104,
               "发行可续期债收到的现金": 830104,
               "发行短期融资券收到的现金": 830104,
               "发行可转换债券收到的现金": 830104,
               "收到再保险业务现金净额": 810111,
               "偿还债券支付的现金": 830210,
               "偿还超短期融资券支付的现金": 830210,
               "偿还黄金租赁业务支付的现金": 830208,
               "偿还债券和超短期融资券支付的现金": 830210,
               "年初现金及现金等价物余额": OPENING_CASH_ID,
               "年末现金及现金等价物余额": CLOSING_CASH_ID,
               "现金及现金等价物净/增加额": NET_CASH_INCREASE_ID,
               "现金及现金等价物净减少额": NET_CASH_INCREASE_ID,
               "投资损失": INVESTMENT_INCOME_ID, "公允价值变动损失": FAIR_VALUE_CHANGE_ID,
               "资产处置损失": ASSET_DISPOSAL_INCOME_ID}
    amount_column, finance_details, oci_group = 1, False, None
    in_operating_costs = False
    in_comprehensive_income_section = False
    previous_label = previous_full_name = ""
    pending_label = ""
    pending_amount_cells = None
    table_width = None
    in_cash_reconciliation = False
    in_cash_reconciliation_totals = False
    in_operating_cash_outflows = False
    in_investing_cash_flow_section = False
    in_financing_cash_flow_section = False
    third_quarter_report = (
        statement == "income_statement"
        and str(reporting_date or "").endswith("-09-30")
    )
    # Some Q3 reports put consolidated and parent-company periods side by
    # side (合并, 合并, 公司, 公司). In that layout the first amount column is
    # the consolidated year-to-date value; column 3 is only correct for the
    # separate quarter/YTD layout without these group labels.
    consolidated_company_columns = (
        statement == "income_statement"
        and any(
            len(cells) == 5
            and not clean_cell(cells[0])
            and [normalize_label(cell) for cell in cells[1:]] ==
                ["合并", "合并", "公司", "公司"]
            for line in markdown.splitlines()
            if (cells := split_cells(line))
        )
    )
    income_statement_text = clean_cell(markdown)
    bank_income_statement = (
        statement == "income_statement"
        and not is_insurance_company(str(stock_code or ""))
        and any(label in income_statement_text
                for label in ("利息净收入", "利息净支出"))
        and "手续费及佣金净收入" in income_statement_text
        # Brokers and other financial companies also report net interest and
        # commission income. The gross interest rows distinguish this layout
        # before applying section-specific mappings to generic captions such
        # as 投资收益, 其他收益, and 信用减值损失.
        and all(label in income_statement_text for label in (
            "利息收入", "利息支出",
        ))
    )
    bank_cash_flow_markers = {
        "客户存款净额",
        "客户存款和同业存放款项净增加额",
        "发放贷款及垫款净增加额",
        "发放贷款和垫款净增加额",
        "存放中央银行款项净增加额",
        "吸收存款和同业存放款项净减少额",
    }
    bank_cash_flow_statement = (
        statement == "cash_flow_statement"
        and not is_insurance_company(str(stock_code or ""))
        and any(
            normalize_label(cells[0]) in bank_cash_flow_markers
            and any(parse_amount(cell) is not None for cell in cells[1:])
            for line in markdown.splitlines()
            if (cells := split_cells(line))
        )
    )

    def statement_amount_column(cells):
        return select_amount_column(cells, amount_column)

    def statement_amount_text(cells, column, label):
        text = cells[column]
        if (statement == "cash_flow_statement"
                and label in ("筹资活动现金流入小计", "筹资活动现金流出小计")):
            number = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
            match = re.fullmatch(rf"\s*({number})\s{{2,}}({number})\s*", text)
            if match:
                return match.group(1)
        return text

    def dynamic_other_item(parent_id):
        """Resolve the context-specific ``其他`` child for a statement parent."""
        item_id = parent_id * 100 + 99
        item = chart._items_by_id.get(item_id)
        if item is None:
            item = LineItem("其他", item_id, "Other")
            chart._items_by_id[item_id] = item
        # The display name is shared by several IDs. Keep label resolution
        # anchored to the current OCI parent rather than a global name lookup.
        chart.items.setdefault("其他", item)
        chart.item_ids.setdefault("其他", item_id)
        return item_id

    lines = markdown.splitlines()

    def continues_after_project_header(line_index, label):
        """Check whether a label fragment resumes after a repeated 项目 header."""
        header_index = line_index + 1
        while header_index < len(lines):
            candidate = lines[header_index]
            if not candidate.strip().startswith("|"):
                header_index += 1
                continue
            header_cells = split_cells(candidate)
            if header_cells and normalize_label(header_cells[0]) == "项目":
                break
            return False
        else:
            return False

        continuation_index = header_index + 1
        while continuation_index < len(lines):
            candidate = lines[continuation_index]
            if not candidate.strip().startswith("|"):
                continuation_index += 1
                continue
            continuation_cells = split_cells(candidate)
            if not continuation_cells:
                continuation_index += 1
                continue
            if all(re.fullmatch(r":?-{3,}:?", clean_cell(cell))
                   for cell in continuation_cells if clean_cell(cell)):
                continuation_index += 1
                continue
            continuation = normalize_label(continuation_cells[0])
            return any(
                normalize_label(name) == label + continuation
                for name in names
            )
        return False

    def continues_in_next_row(line_index, label):
        """Check whether a valued label fragment completes on the next row."""
        for candidate in lines[line_index + 1:]:
            if not candidate.strip().startswith("|"):
                continue
            continuation_cells = split_cells(candidate)
            if not continuation_cells:
                continue
            continuation = normalize_label(continuation_cells[0])
            if not continuation or continuation in ("项目", "科目"):
                continue
            if any(clean_cell(cell) for cell in continuation_cells[1:]):
                return False
            combined = label + continuation
            return any(normalize_label(name) == combined for name in names) or any(
                normalize_label(alias) == combined for alias in aliases
            )
        return False

    for index, line in enumerate(lines):
        number = index + 1
        if not line.strip().startswith("|"):
            continue
        cells = split_cells(line)
        if len(cells) < 2:
            continue
        if (statement in {"income_statement", "cash_flow_statement"} and len(cells) > 1
                and not any(clean_cell(cell) for cell in cells[1:])):
            packed_cell = cells[0].strip()
            if re.match(r"^项目\s*20\d{2}\s*年", packed_cell):
                # Some PDF-to-Markdown output collapses the header and each
                # data row into the first cell while leaving the other cells
                # empty. The first packed value is the current reporting
                # period; recognize the same layout in income and cash-flow
                # statements.
                amount_column = 1
                table_width = len(cells)
                continue
            packed_amount = re.compile(
                r"(?<!\S)(\(?[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)"
                r"(?:\.\d+)?\)?|[—–−-])(?=\s|$)"
            )
            matches = list(packed_amount.finditer(packed_cell))
            if matches and not packed_cell[matches[-1].end():].strip():
                value_matches = matches[-2:]
                label_part = packed_cell[:value_matches[0].start()].rstrip()
                if label_part:
                    packed_values = [match.group(1) for match in value_matches]
                    cells = [label_part, *packed_values]
                    amount_column = 1
        # Some statement Markdown starts at its first data row and has no
        # repeated ``项目`` header.  September income statements with five
        # columns still use the year-to-date column (index 3) in that layout.
        if (third_quarter_report and len(cells) == 5
                and not consolidated_company_columns):
            amount_column = 3
        raw = clean_cell(cells[0])
        label = normalize_label(cells[0])
        if label in SOURCE_INCOME_IGNORED_ROWS.get(pdf_hash, set()):
            continue
        blank_first_cell_header = (
            not label and len(cells) >= 4
            and re.search(r"附注|注释|行次|^注$", clean_cell(cells[1]))
            and any(re.search(r"20\d{2}|期末|期初|上年年末", clean_cell(cell))
                    for cell in cells[2:])
        )
        # A repeated 项目 caption can split a wrapped item name. Skip the
        # caption while keeping the fragment and its amounts for the next row.
        if label in ("项目", "科目") or blank_first_cell_header:
            if not (pending_label and label == "项目"):
                pending_label = ""
                pending_amount_cells = None
            table_width = len(cells)
            has_note_column = re.search(r"附注|注释|行次|^注$", clean_cell(cells[1]))
            has_blank_note_placeholder = (statement in {"income_statement", "cash_flow_statement"}
                                           and len(cells) == 4
                                           and not clean_cell(cells[1]))
            amount_column = (
                3 if (third_quarter_report and len(cells) == 5
                      and not consolidated_company_columns) else
                2 if has_note_column or has_blank_note_placeholder else 1
            )
            continue
        # Preserve a pending wrapped label across the Markdown separator row.
        if not label or re.fullmatch(r"[:\-]+", label):
            continue
        if pending_label:
            # A blank preceding row can be an independent disclosure rather
            # than a wrapped prefix. If this row already matches on its own,
            # keep it as a separate item instead of concatenating captions.
            standalone_item, _, _ = find_item(label, fuzzy=False)
            if standalone_item is None and label not in aliases:
                if (pending_amount_cells is not None
                        and not any(clean_cell(cell) for cell in cells[1:])):
                    cells = [cells[0], *pending_amount_cells]
                label = normalize_label(pending_label + label)
                raw = pending_label + raw
            pending_label = ""
            pending_amount_cells = None

        if statement == "cash_flow_statement":
            if re.search(r"投资活动(?:产生|使用)的现金流量", label):
                in_investing_cash_flow_section = True
                in_financing_cash_flow_section = False
            elif any(section in label for section in (
                    "经营活动产生的现金流量", "筹资活动产生的现金流量",
                    "汇率变动对现金及现金等价物的影响")):
                in_investing_cash_flow_section = False
            if "筹资活动产生的现金流量" in label:
                in_financing_cash_flow_section = True
                in_investing_cash_flow_section = False
            elif ("经营活动产生的现金流量" in label
                  or re.search(r"投资活动(?:产生|使用)的现金流量", label)
                  or "汇率变动对现金及现金等价物的影响" in label):
                in_financing_cash_flow_section = False

        if table_width is not None and len(cells) != table_width:
            # use strict check temperatorily. Disable it if too strict. 
            state.issues.append(
                f"Line {number}: expected {table_width} table columns, got {len(cells)}"
            )
            continue
        if not label or re.fullmatch(r"[:\-]+", label):
            continue
        if (statement == "cash_flow_statement"
                and label.endswith(("产生的现金流量", "使用的现金流量"))
                and not any(clean_cell(cell) for cell in cells[1:])):
            # Section headings can be prefixes of a chart subtotal alias;
            # never carry them forward into the first detail row.
            continue
        if (label not in aliases
                and not any(normalize_label(name) == label for name in names)
                and continues_after_project_header(index, label)):
            pending_label = raw
            pending_amount_cells = cells[1:]
            continue
        # Some Markdown extractors wrap a label after its first fragment but
        # leave the amount on that first row. Join it to a following empty
        # continuation row before fuzzy matching, which could otherwise map a
        # short prefix to a different item (for example 归属于母公司所有).
        if (label not in aliases
                and not any(normalize_label(name) == label for name in names)
                and any(clean_cell(cell) for cell in cells[1:])
                and continues_in_next_row(index, label)):
            pending_label = raw
            pending_amount_cells = cells[1:]
            continue
        if statement == "income_statement" and label == "按所有权属分类":
            continue
        if (statement == "cash_flow_statement"
                and ("补充资料" in label
                     or re.search(r"将净利润调节为经营活动(?:的)?现金流量", label))):
            in_cash_reconciliation = True
            in_cash_reconciliation_totals = False
            continue
        if (statement == "cash_flow_statement" and in_cash_reconciliation
                and "现金及现金等价物净增加情况" in label):
            in_cash_reconciliation_totals = True
            continue
        if statement == "cash_flow_statement" and in_cash_reconciliation:
            if not in_cash_reconciliation_totals:
                continue
            if not any(token in label for token in (
                    "期初现金及现金等价物余额",
                    "现金及现金等价物净增加",
                    "期末现金及现金等价物余额")):
                continue
        if (re.search(r"[/／]?[（(](?:亏|损)$", raw)
                and not any(clean_cell(cell) for cell in cells[1:])):
            pending_label = raw
            continue
        if (statement == "cash_flow_statement"
                and not any(clean_cell(cell) for cell in cells[1:])
                and any(normalize_label(alias).startswith(label)
                        and len(normalize_label(alias)) > len(label)
                        for alias in aliases)):
            pending_label = raw
            continue
        if (len(label) >= 8 and not label.endswith("产生的现金流量")
                and not any(clean_cell(cell) for cell in cells[1:])
                and label not in aliases
                and not any(normalize_label(name) == label for name in names)
                and any(normalize_label(name).startswith(label)
                        and len(normalize_label(name)) > len(label)
                        for name in names)):
            pending_label = raw
            continue
        if (statement == "cash_flow_statement"
                and not label.endswith("产生的现金流量")
                and not any(clean_cell(cell) for cell in cells[1:])
                and any(normalize_label(name).startswith(label)
                        and len(normalize_label(name)) > len(label)
                        for name in names)):
            pending_label = label
            continue
        # Section headings such as "投资活动产生的现金流量：" are prefixes
        # of the corresponding "...现金流量净额" item, but are not rows with
        # an amount. Do not let prefix matching turn their placeholder into 0.
        item, fuzzy_match, fuzzy_score = ((None, False, None)
                                          if label.endswith(("产生的现金流量", "使用的现金流量"))
                                          else find_item(label, fuzzy=label not in aliases))
        if (statement == "cash_flow_statement"
                and is_insurance_company(str(stock_code or ""))):
            # Insurance charts carry their own cash-flow item IDs. Prefer an
            # exact chart caption over generic aliases shared with bank charts.
            item = chart.items.get(label) or item
            if item is not None and item.name == label:
                fuzzy_match = False
        item_id = item.item_id if item else aliases.get(label)
        source_income_item_id = SOURCE_INCOME_ROWS.get(pdf_hash, {}).get(label)
        if source_income_item_id is not None:
            item_id = source_income_item_id
            fuzzy_match = False
        if (statement == "cash_flow_statement"
                and "筹资活动" in label
                and "吸收投资收到的现金" in label):
            # A malformed Markdown row can concatenate the financing section
            # caption with its first cash inflow item.
            item_id = 830101
            in_financing_cash_flow_section = True
        if bank_income_statement and label in {
            # These brokerage commission lines are a breakdown of the
            # aggregated "手续费及佣金净收入" row, not additional revenue.
            "经纪业务手续费净收入",
            "投资银行业务手续费净收入",
            "资产管理业务手续费净收入",
        }:
            continue
        if statement == "cash_flow_statement":
            if item_id == 8101:
                in_operating_cash_outflows = True
            elif (item_id in (81, 8102) or in_investing_cash_flow_section
                  or in_financing_cash_flow_section):
                in_operating_cash_outflows = False
            if in_operating_cash_outflows and item_id == 810103:
                # Some reports retain a net-increase deposit caption in the
                # outflow section. Preserve its signed amount in that subtotal.
                item_id = 810221
        if (statement == "cash_flow_statement"
                and in_investing_cash_flow_section
                and not is_insurance_company(str(stock_code or ""))
                and label not in SOURCE_CASH_FLOW_ROWS.get(pdf_hash, {})
                and not re.search(r"联营|合营", label)
                and not re.search(r"部分少数股权", label)
                and re.search(r"(?:收购|购买|取得).{0,12}支付的现金", label)):
            item_id = 820207
            fuzzy_match = False
        if (statement == "cash_flow_statement"
                and in_financing_cash_flow_section
                and 830203 in chart._items_by_id
                and re.search(r"分配.{0,16}股利.{0,12}支付的现金", label)):
            item_id = 830203
            fuzzy_match = False
        if bank_cash_flow_statement:
            # Bank statements distinguish cash inflows/outflows using paired
            # "净增加/净减少" captions. Several resemble standard labels, so
            # resolve them by the row's section and direction before using a
            # fuzzy chart-name match.
            bank_cash_flow_items = {
                "发放贷款和垫款净增加额": 810203,
                "发放贷款及垫款净增加额": 810203,
                "存放中央银行款项净增加额": 810205,
                "吸收存款和同业存放款项净减少额": 810221,
                "向中央银行借款净增加额": 810105,
                "向中央银行借款净减少额": 810229,
                "向其他金融机构拆入资金净减少额": 810231,
                # OCR occasionally confuses 项 with 型 in this bank row.
                "存放中央银行和同业款型净减少额": 810129,
                "卖出回购金融资产款净增加额": 810119,
                "为交易目的而持有的金融资产净减少额": 810133,
                "卖出回购金融资产款净减少额": 810225,
                "为交易目的而持有的金融资产净增加额": 810227,
                "为交易目的而持有的金融资产净变动额": 810227,
                "偿还租赁负债支付的现金": 830207,
                "客户存款净额": 810103,
                "同业及其他金融机构存放款项净额": 810103,
                "向中央银行借款净额": 810105,
                "拆入资金净额": 810117,
                "拆入资金净变动额": 810117,
                "拆出资金净额": 810131,
                "买入返售款项净额": 810141,
                "卖出回购款项净额": 810119,
                "以公允价值计量且其变动计入当期损益的金融资产净额": 810133,
                "以公允价值计量且其变动计入当期损益的金融负债净额": 810143,
                "存款证净额": 810145,
                "收取的利息、手续费及佣金的现金": 810115,
                "支付的利息、手续费及佣金的现金": 810211,
                "处置抵债资产收到的现金": 810147,
                "客户贷款及垫款净额": 810203,
                "存放同业及其他金融机构款项净额": 810205,
                        "收到的其他与经营活动有关的现金": 810125,
                "增资子公司所支付的现金": 820207,
                "发行其他权益工具收到的现金": 830108,
                "发行债务证券所收到的现金": 830104,
                "发行永续债收到的现金": 830104,
                "其中：发行永续债收到的现金": 83010102,
                "其中：发行永续债收到的现金": 83010102,
                "偿还债务证券所支付的现金": 830201,
                "支付其他与筹资活动有关的现金": 830205,
            }
            source_cash_flow_rows = SOURCE_CASH_FLOW_ROWS.get(pdf_hash, {})
            if label in bank_cash_flow_items and label not in source_cash_flow_rows:
                item_id = bank_cash_flow_items[label]
                fuzzy_match = False
            if (pdf_hash == "7f03343ca3efe71dc5e8a43dd29ed0b0"
                    and in_operating_cash_outflows
                    and label == "以公允价值计量且其变动计入当期损益的金融负债净额"):
                # The same caption appears in both operating sections; in
                # outflows it is the decrease item, not the inflow item.
                item_id = 810263
                fuzzy_match = False
            if (pdf_hash == "1dc200f30e090a018619fb0c03157edb"
                    and in_operating_cash_outflows):
                h1_bank_outflow_items = {
                    "同业及其他金融机构存放款项净额": 810221,
                    "存放同业及其他金融机构款项净额": 810205,
                    "存放中央银行款项净额": 810205,
                    "存款证净额": 810261,
                    "以公允价值计量且其变动计入当期损益的金融负债净额": 810263,
                }
                if label in h1_bank_outflow_items:
                    item_id = h1_bank_outflow_items[label]
                    fuzzy_match = False
            if in_operating_cash_outflows:
                bank_outflow_items = {
                    "向中央银行借款净额": 810229,
                    "拆入资金净额": 810231,
                    "拆出资金净额": 810209,
                    "买入返售款项净额": 810223,
                            }
                if label in bank_outflow_items and label not in source_cash_flow_rows:
                    item_id = bank_outflow_items[label]
                    fuzzy_match = False
            elif label in {"存放同业及其他金融机构款项净额",
                           "存放中央银行款项净额"}:
                # The neutral "net amount" caption appears in both
                # operating sections. Inflow rows are deposit decreases;
                # outflow rows are deposit increases.
                item_id = 810129
                fuzzy_match = False
        if bank_income_statement:
            # Banks report net interest/fee income and total operating
            # revenue/expense as nested sections. Resolve identical labels by
            # their section context rather than the standard industrial chart.
            bank_items = {
                "营业收入": 41,
                "营业总收入": 41,
                # Broker statements may label the total operating expense
                # section this way. Keep it on the expense subtotal instead
                # of allowing the fuzzy matcher to confuse it with
                # non-operating expenses (53).
                "营业总支出": 42,
                "利息净收入": 4103,
                "利息净支出": 4103,
                "利息净收入／（支出）": 4103,
                "利息净收入/（支出）": 4103,
                "利息收入": 410301,
                "息收入": 410301,
                "利息支出": 410303,
                "手续费及佣金净收入": 4107,
                "手续费及佣金收入": 410701,
                "手续费及佣金支出": 410703,
                "投资收益": 4111,
                "对联营企业和合营企业投资收益": 411101,
                "其他收益": 4113,
                "公允价值变动损益": 4115,
                "公允价值变动收益": 4115,
                "汇兑损益": 4117,
                "汇兑收益": 4117,
                "其他业务收入": 4119,
                "资产处置收益": 4121,
                "营业支出": 42,
                "业务及管理费": 4221,
                "信用减值损失": 4229,
                "信用减值损失 (转回以负号列示)": 4229,
                "信用减值（转回）／损失": 4229,
                "资产减值损失": 4227,
                "其他资产减值损失": 4227,
                "其他资产减值损失 (转回以负号列示)": 4227,
                "其他业务成本": 4201,
            }
            if label in bank_items:
                item_id = bank_items[label]
        if item_id == COMPREHENSIVE_INCOME_ID:
            in_comprehensive_income_section = True
        elif (in_comprehensive_income_section
              and label not in {"归属于母公司股东", "归属于少数股东"}
              and item_id not in {COMPREHENSIVE_INCOME_OWNERS_ID,
                                  COMPREHENSIVE_INCOME_NONCONTROLLING_ID}):
            in_comprehensive_income_section = False
        if in_comprehensive_income_section:
            if label == "归属于母公司股东":
                item_id = COMPREHENSIVE_INCOME_OWNERS_ID
            elif label == "归属于少数股东":
                item_id = COMPREHENSIVE_INCOME_NONCONTROLLING_ID
        if (statement == "cash_flow_statement"
                and label == "子公司发行永续债收到的现金"):
            # This disclosure is included in 830101 in some reports, rather
            # than being separate bond proceeds (830104).
            item_id = None
        if statement == "income_statement":
            if label == "资产减值损失" and in_operating_costs:
                item_id = 4227 if bank_income_statement else ASSET_IMPAIRMENT_LOSS_ID
            if label in ("利息收入", "息收入"):
                if bank_income_statement:
                    item_id = 410301
                elif is_insurance_company(str(stock_code or "")):
                    chart_item = chart.items.get(label) or chart.items.get("利息收入")
                    if chart_item is not None:
                        item_id = chart_item.item_id
                else:
                    item_id = INTEREST_INCOME_ID if finance_details else 4103
            elif label.lstrip("－-–—−") == "其他" and oci_group in (OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
                                                    OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID):
                item_id = dynamic_other_item(oci_group)
            if item_id in (FINANCE_INCOME_ID, FINANCE_INCOME_DETAIL_ID, INTEREST_INCOME_ID):
                finance_details = True
            elif item_id is not None:
                finance_details = False
            normalized_oci_heading = normalize_label(label)
            if "不能重分类进损益的其他综合收益" in normalized_oci_heading:
                # Some OCR/manual tables join an OCI subsection heading to
                # the first detail row; retain that subsection for following
                # context-sensitive disclosures such as shadow accounting.
                oci_group = OTHER_COMPREHENSIVE_GROUP_CURRENT_ID
            elif "将重分类进损益的其他综合收益" in normalized_oci_heading:
                oci_group = OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID
            elif item_id in (OTHER_COMPREHENSIVE_GROUP_CURRENT_ID,
                             OTHER_COMPREHENSIVE_GROUP_NONCONTROLLING_ID):
                oci_group = item_id
            elif (oci_group is not None and item_id is not None
                  and not str(item_id).startswith(str(oci_group))):
                oci_group = None
            in_operating_costs = item_id is not None and (
                item_id == OPERATING_COST_ID or str(item_id).startswith(str(OPERATING_COST_ID))
            )
        if item_id is None:
            # Some reports disclose perpetual bonds issued by subsidiaries as
            # a component of capital contributions received (830101), rather
            # than as bond proceeds (830104). It is already included in that
            # parent amount and must not be counted again in the 8301 subtotal.
            if (statement == "cash_flow_statement"
                    and label == "子公司发行永续债收到的现金"):
                continue
            continuation = (previous_full_name.startswith(previous_label + label)
                            and not any(clean_cell(cell) for cell in cells[1:]))
            suffix = len(label) >= 3 and any(len(name) >= 16 and len(name) > len(label) and name.endswith(label) for name in names)
            if not continuation and not suffix:
                column = statement_amount_column(cells)
                amount_text = clean_cell(cells[column]) if len(cells) > column else ""
                if not amount_text:
                    continue
                try:
                    amount = parse_amount(amount_text)
                except ValueError:
                    amount = None
                    amount_is_valid = False
                else:
                    amount_is_valid = True
                if amount_is_valid and (amount is None or amount == 0):
                    continue
                state.unmapped_rows.append({"line": number, "label": label})
            continue
        previous_label, previous_full_name = label, normalize_label(chart._items_by_id[item_id].name)
        column = statement_amount_column(cells)
        if len(cells) <= column:
            state.issues.append(f"Line {number}: missing current amount for {label}")
            continue
        current_amount_text = statement_amount_text(cells, column, label)
        if (item_id == 57010303
                and label in {"可供出售金融资产公允价值变动损益",
                              "可供出售金融资产公允价值变动"}
                and clean_cell(current_amount_text) in {"不适用", "不适用。"}):
            # This legacy OCI row can coexist with the current-schema
            # "其他债权投资公允价值变动" row, both of which map to 57010303.
            # When the legacy row is explicitly not applicable, it must not
            # override or conflict with the current-schema amount.
            continue
        if (item_id == 57010305
                and pdf_hash in {"a46ca96e6e0d9da29bb63307a1d502bc",
                                 "de6c601a996aa46079fb9deb8596c572",
                                 "bc1f07a260e88050a555931b2f3bd621"}
                and clean_cell(current_amount_text) in {"不适用", "不适用。"}):
            # The source repeats a reclassification row for the legacy
            # comparative presentation; retain it in Markdown but do not
            # treat its non-applicable current-period cell as a duplicate zero.
            continue
        if (item_id == 4227 and pdf_hash == "bc1f07a260e88050a555931b2f3bd621"
                and label == "资产减值损失"
                and clean_cell(current_amount_text) in {"不适用", "不适用。"}):
            # The 2023 comparative uses the former aggregate impairment row;
            # the 2024 value is disclosed on the separate other-asset row.
            continue
        try:
            amount = parse_amount(current_amount_text)
        except ValueError as error:
            if item_id in (EPS_ID, EPS_DILUTED_ID) and clean_cell(cells[column]) in {"不适用", "不适用。"}:
                amount = None
            else:
                state.issues.append(f"Line {number}: {label}: {error}")
                continue
        if (pdf_hash == "1dc200f30e090a018619fb0c03157edb"
                and item_id == 810129
                and label == "存放同业及其他金融机构款项净额"
                and amount == 0
                and not in_operating_cash_outflows):
            # The inflow-section dash is a zero comparative placeholder for
            # a net-decrease item that has a nonzero reserve-deposit amount.
            continue
        if item_id in state.amounts and state.amounts[item_id] is not None:
            if (pdf_hash == "0d01e862ae857acbc9cbb38217e9f07e"
                    and item_id == 57010399
                    and label in {"影子会计调整（将重分类进损益）", "其他"}
                    and all(previous in {"影子会计调整（将重分类进损益）", "其他"}
                            for previous in state.labels.get(item_id, "").split("、"))):
                state.amounts[item_id] += amount
                state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
                continue
            if item_id == 820202 and amount is not None:
                development_label = "购建开发支出支付的现金"
                previous_label = state.labels.get(item_id, "")
                if ((label == development_label and development_label not in previous_label)
                        or (previous_label == development_label and label != development_label)):
                    # Capitalized development payments can be reported
                    # separately from other long-term asset acquisitions.
                    # Add both rows even when their amounts are equal.
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{previous_label}、{label}"
                    state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
                    continue
            # Distinct rows matching a cash-receipt pattern share one item,
            # even when their amounts are equal. Track whole labels because
            # a label can itself contain the separator used in state.labels.
            receipt_pattern = CASH_RECEIPT_PATTERNS.get(item_id)
            separate_receipt = (
                receipt_pattern is not None and label not in cash_receipt_labels[item_id]
                and receipt_pattern.fullmatch(label) is not None
                and bool(cash_receipt_labels[item_id])
                and all(receipt_pattern.fullmatch(previous)
                        for previous in cash_receipt_labels[item_id])
            )
            if amount is not None and (amount != state.amounts[item_id] or separate_receipt):
                dividend_payment_pattern = r"分配.{0,16}股利.{0,12}支付的现金"
                if (item_id == 830203
                        and in_financing_cash_flow_section
                        and label != state.labels.get(item_id)
                        and (re.search(dividend_payment_pattern, label)
                             or re.search(dividend_payment_pattern,
                                          state.labels.get(item_id, "")))):
                    # Some reports split the 830203 total across the
                    # standard aggregate row and a separately captioned
                    # shareholder-dividend payment row.
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                    state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
                    continue
                # Reports may show the same cash-flow receipt/payment under
                # two labels, with one presentation explicitly zero. Keep
                # the reported non-zero amount instead of treating zero as
                # a conflicting duplicate.
                if (pdf_hash == "e9a18038b660f40e14f65d1a9a404831"
                        and item_id == 810127 and amount == 0):
                    continue
                if (pdf_hash == "e9a18038b660f40e14f65d1a9a404831"
                        and item_id == 810127 and state.amounts[item_id] == 0):
                    state.amounts[item_id], state.labels[item_id] = amount, label
                    state.original_names[item_id] = raw
                    continue
                # A dash/blank duplicate presentation is zero, not a competing
                # amount. Ignore it if the same mapped item already has value.
                if (pdf_hash in {
                        "00d06c439d8eba1313214bf8a73a8b7d",
                        "3a572f178a1796103c316817dd5240d5",
                        "d278b3a3cf31ad41f9e1e8e12e24c25c",
                        "f6c8521d7431f387de79df7185f8720f",
                } and amount == 0 and state.amounts[item_id] != 0):
                    continue
                if (pdf_hash in {
                        "00d06c439d8eba1313214bf8a73a8b7d",
                        "3a572f178a1796103c316817dd5240d5",
                        "d278b3a3cf31ad41f9e1e8e12e24c25c",
                        "f6c8521d7431f387de79df7185f8720f",
                } and state.amounts[item_id] == 0 and amount != 0):
                    state.amounts[item_id], state.labels[item_id] = amount, label
                    state.original_names[item_id] = raw
                    continue
                if (pdf_hash == "e9d5799e4d801e8715e1b7d30bc26aca"
                        and item_id == 110107 and amount == 0):
                    # The comparative fair-value category is shown as a dash
                    # beside the current-year trading-financial-assets row.
                    continue
                if item_id in (820107, 820207, 830104) and amount == 0:
                    continue
                if item_id in (820107, 820207, 830104) and state.amounts[item_id] == 0:
                    state.amounts[item_id], state.labels[item_id] = amount, label
                    state.original_names[item_id] = raw
                    if item_id in cash_receipt_labels:
                        cash_receipt_labels[item_id] = {label}
                    continue
                if separate_receipt:
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                    state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
                    cash_receipt_labels[item_id].add(label)
                    continue
                if item_id == 57010105 and amount == 0:
                    # This OCI component can appear twice in a report, with
                    # one row serving as a zero placeholder. Keep its value.
                    continue
                if item_id == 57010105 and state.amounts[item_id] == 0:
                    state.amounts[item_id], state.labels[item_id] = amount, label
                    state.original_names[item_id] = raw
                    continue
                if (pdf_hash == "721cf2bf3ebc5dbff53650dd00b98e48"
                        and item_id == 820201 and "在建工程" in label):
                    # ICBC separately reports construction-in-progress spend
                    # alongside its fixed-asset construction payments.
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                    state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
                    continue
                if (pdf_hash == "37a853a5c9a2ba57c52ec7b005cc2640"
                        and item_id == 820207
                        and label != state.labels.get(item_id)):
                    # SAIC 2016 reports acquisition and disposal as separate
                    # subsidiary cash-payment details under combined item 820207.
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                    state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
                    continue
                if (pdf_hash == "25adfef7f624057fb755889a67f86ac2"
                        and item_id == 820207
                        and label != state.labels.get(item_id)):
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                    state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
                    continue
                aggregate_rows = {
                    830210: {
                        "偿还债券支付的现金",
                        "偿还超短期融资券支付的现金",
                        "偿还债券和超短期融资券支付的现金",
                    },
                    820209: {
                        "存放于金融机构的定期存款",
                        "存放于金融机构的限制用途资金",
                        "存放于金融机构的限制用途资金的净额",
                        "三个月以上到期的未做抵押/质押且未被限制使用的定期存款的增加",
                        "支付其他与投资活动有关的现金",
                        "支付的其他与投资活动有关的现金",
                    },
                    820207: {
                        "取得子公司及其他营业单位支付的现金净额",
                        "处置子公司及其他业务单位支付的现金净额",
                        "处置子公司支付的现金净额",
                        "取得子公司支付的现金净额",
                        "购买子公司及其他经营单位支付的现金净额",
                    },
                    820201: {
                        "购建固定资产、无形资产和其他长期资产支付的现金",
                        "增加在建工程支付的现金",
                        "增加在建工程所支付的现金",
                    },
                    810205: {
                        "存放同业及其他金融机构款项净额",
                        "存放中央银行款项净额",
                    },
                    820109: {
                        "收到已到期于金融机构的定期存款",
                        "三个月以上到期的未做抵押/质押且未被限制使用的定期存款的减少",
                        "收到其他与投资活动有关的现金",
                    },
                }
                allowed_aggregate_labels = aggregate_rows.get(item_id, set()).copy()
                if statement == "cash_flow_statement":
                    allowed_aggregate_labels.update(
                        name for name, mapped_id in SOURCE_CASH_FLOW_ROWS.get(pdf_hash, {}).items()
                        if mapped_id == item_id
                    )
                    if item_id == 830103 and pdf_hash in {
                        "f8aa8b1a647dd27c38f2498789492a09",
                        "37d982f91ab164a2c4594246a0a80cac",
                        "84b7db5e17b151dc3b1ac406fb4ecf32",
                    }:
                        allowed_aggregate_labels.add("取得借款收到的现金")
                    if (item_id == 820203
                            and pdf_hash == "8809746b5de3116440da40406b1ff3b4"):
                        allowed_aggregate_labels.add("投资支付的现金")
                    if (item_id == 820203
                            and pdf_hash == "fe85f1f53e362305035ac397a7065c35"):
                        allowed_aggregate_labels.add("投资支付的现金")
                    if (item_id == 830205
                            and pdf_hash == "8b1992fc42da8606389e4ba0b9f65eed"):
                        allowed_aggregate_labels.add("支付其他与筹资活动有关的现金")
                    if (item_id == 830205 and pdf_hash in {
                            "868e9605b06b975572af4661da816a0b",
                            "f3780df764a49249639762e9f86ab9c0",
                            "ab184eda0c6f6ef4e2379c81fdaa17d5",
                            "e9d5799e4d801e8715e1b7d30bc26aca",
                    }):
                        allowed_aggregate_labels.add("支付其他与筹资活动有关的现金")
                previous_aggregate_labels = set(state.labels.get(item_id, "").split("、"))
                icbc_fixed_asset_aggregation = (
                    statement == "cash_flow_statement"
                    and pdf_hash in {"15a9e5f0ec1085002db5cc0c251c9d70",
                                     "00d06c439d8eba1313214bf8a73a8b7d",
                                     "d278b3a3cf31ad41f9e1e8e12e24c25c",
                                     "3a572f178a1796103c316817dd5240d5",
                                     "f6c8521d7431f387de79df7185f8720f",
                                     "7f03343ca3efe71dc5e8a43dd29ed0b0",
                                     "1dc200f30e090a018619fb0c03157edb",
                                     "23ca8b0f223600a89f1908195e029986",
                                     "eebd969017e800e968cd64b7d5927725",
                                     "2244f5d22959a543d08692e503bdb4fc",
                                     "339b1e2903dab478cd89dc84e69b6126"}
                    and item_id == 820201
                    and label in {"增加在建工程支付的现金", "增加在建工程所支付的现金"}
                    and state.labels[item_id] == "购建固定资产、无形资产和其他长期资产支付的现金"
                )
                if ((label in allowed_aggregate_labels
                     and previous_aggregate_labels
                     and previous_aggregate_labels <= allowed_aggregate_labels)
                        or icbc_fixed_asset_aggregation):
                    state.amounts[item_id] += amount
                    state.labels[item_id] = f"{state.labels[item_id]}、{label}"
                    state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
                    continue
                state.issues.append(f"Conflicting amounts for item {item_id}: {state.amounts[item_id]} and {amount}")
            continue
        state.amounts[item_id], state.labels[item_id] = amount, label
        state.original_names[item_id] = raw
        if item_id in cash_receipt_labels:
            cash_receipt_labels[item_id] = {label}
        if fuzzy_match:
            state.fuzzy_rows[item_id] = {"line": number, "label": label,
                                         "amount": amount, "score": fuzzy_score}
        if item_id in range(OTHER_OPERATING_INCOME_ID, ASSET_DISPOSAL_INCOME_ID + 1):
            state.signs[item_id] = (-1 if item_id == CREDIT_IMPAIRMENT_ID
                                    and raw.startswith(("减：", "减:")) else
                                    1 if item_id == CREDIT_IMPAIRMENT_ID else
                                    1 if raw.startswith(("加：", "加:")) else
                                    -1 if raw.startswith(("减：", "减:")) else
                                    (1 if amount is not None and amount < 0 else -1)
                                    if "损失" in label and "损失以" not in raw else 1)
            source_sign = SOURCE_INCOME_SIGNS.get(pdf_hash, {}).get(label)
            if source_sign is not None:
                state.signs[item_id] = source_sign
            # China MCC's 2025 annual statement presents this row under "加"
            # and reports a positive amount; the word "损失" alone must not
            # invert it as it does in the generic loss-caption convention.
            if pdf_hash == "635503961b0f75f62791b281e71bda54" and label == "投资损失":
                state.signs[item_id] = 1
            # A mixed gain/loss caption reports the direction in the amount
            # itself (positive for gain, negative for loss), unlike a pure
            # "损失" caption whose sign is presentation-dependent.
            if item_id == FAIR_VALUE_CHANGE_ID and label == "公允价值变动收益/损失":
                state.signs[item_id] = 1
        if amount is not None and amount_column == 2 and column == 1:
            state.shifted_items.add(item_id)
        if (amount is not None and amount_column == column == 2 and len(cells) >= 4
                and not clean_cell(cells[1]) and not clean_cell(cells[-1])):
            state.ambiguous_rows[item_id] = number
    return state


def evaluate_equation(equation, state, absolute_tolerance, relative_tolerance):
    values = state.amounts
    amount = values.get(equation.target) or Decimal(0)
    total = sum(((values.get(item_id) or Decimal(0)) * sign for item_id, sign in equation.terms), Decimal(0))
    missing = [item_id for item_id in equation.required_terms if item_id not in values]
    tolerance = subtotal_tolerance(amount, total, absolute_tolerance, relative_tolerance)
    return {"check": equation.name, "item_id": equation.target,
            "children": [item_id for item_id, _ in equation.terms],
            "child_amounts": {
                str(item_id): str(values.get(item_id) or Decimal(0))
                for item_id, _ in equation.terms
            },
            "coefficients": {str(item_id): sign for item_id, sign in equation.terms},
            "terms": [{"item_id": item_id, "coefficient": sign,
                       "amount": str(values.get(item_id) or Decimal(0))}
                      for item_id, sign in equation.terms],
            "amount": str(amount), "children_sum": str(total),
            "difference": str(abs(amount - total)), "tolerance": str(tolerance),
            "missing_item_ids": missing, "passed": not missing and abs(amount - total) <= tolerance}


def resolve_shifted_amounts(state, equations, required_ids, absolute_tolerance, relative_tolerance):
    """Only drop an evidenced prior-period value when one omission reconciles safely."""
    adjustments = []
    for _ in range(len(state.ambiguous_rows)):
        before = [evaluate_equation(eq, state, absolute_tolerance, relative_tolerance) for eq in equations]
        chosen = None
        for equation, check in zip(equations, before):
            participants = {equation.target, *(item_id for item_id, _ in equation.terms)}
            if check["passed"] or check["missing_item_ids"] or not participants & state.shifted_items:
                continue
            candidates = []
            for item_id, _ in equation.terms:
                value = state.amounts.get(item_id)
                if item_id not in state.ambiguous_rows or item_id in required_ids or not value:
                    continue
                state.amounts[item_id] = None
                after = [evaluate_equation(eq, state, absolute_tolerance, relative_tolerance) for eq in equations]
                state.amounts[item_id] = value
                index = equations.index(equation)
                if after[index]["passed"] and all(not old["passed"] or new["passed"] for old, new in zip(before, after)):
                    candidates.append((item_id, value, after[index]["children_sum"]))
            if len(candidates) == 1:
                chosen = (equation, check, candidates[0])
                break
        if chosen is None:
            break
        equation, check, (item_id, value, total) = chosen
        state.amounts[item_id] = None
        adjustments.append({"item_id": item_id, "line": state.ambiguous_rows[item_id],
                            "parent_id": equation.target, "excluded_amount": str(value),
                            "sum_with": check["children_sum"], "sum_without": total,
                            "reason": "Only this ambiguous shifted-row omission reconciles without breaking passing equations"})
    return adjustments


def validate_fuzzy_matches(state, validation_context, equation_builder,
                           absolute_tolerance, relative_tolerance):
    """Keep fuzzy mappings only when their amount reconciles in a subtotal equation."""
    while True:
        validation_result = {**validation_context, "checks": [], "issues": []}
        equations = equation_builder(state, validation_result)
        rejected = []
        accepted = []
        for item_id, row in state.fuzzy_rows.items():
            participating = [equation for equation in equations
                             if equation.target == item_id
                             or any(child_id == item_id for child_id, _ in equation.terms)]
            checks = [evaluate_equation(equation, state, absolute_tolerance, relative_tolerance)
                      for equation in participating]
            if row["amount"] is None or not checks or any(not check["passed"] for check in checks):
                rejected.append((item_id, row))
                continue
            accepted.append({"item_id": item_id, "line": row["line"], "label": row["label"],
                             "similarity": round(row["score"], 3),
                             "validated_by": [equation.name for equation in participating]})
        if not rejected:
            return accepted
        for item_id, row in rejected:
            state.amounts.pop(item_id, None)
            state.labels.pop(item_id, None)
            state.signs.pop(item_id, None)
            state.unmapped_rows.append({"line": row["line"], "label": row["label"]})
            state.fuzzy_rows.pop(item_id, None)


def check_statement(row, chart, statement, required_ids, equation_builder, *,
                    absolute_tolerance=Decimal("0.01"), relative_tolerance=Decimal("0.0001"),
                    required_numeric_ids=(), required_item_exceptions=(),
                    source_equation_exceptions=(), emit_equations=False):
    result = {"pdf_hash": row["pdf_hash"], "statement": statement, "passed": False, "issues": [],
              "checks": [], "unmapped_rows": [], "items": [],
              "tolerance": {"absolute_statement_units": str(absolute_tolerance), "relative": str(relative_tolerance)},
              "_stock_code": row.get("stock_code")}
    metadata_row = {**row, "balance_sheet": row.get(statement)}
    if statement != "balance_sheet":
        metadata_row["fallback_balance_sheet"] = (
            row.get("fallback_balance_sheet") or row.get("balance_sheet")
        )
    markdown, multiplier = check_report_metadata(metadata_row, result)
    result["issues"] = [issue.replace("balance_sheet", statement) for issue in result["issues"]]
    if row.get("stock_code") and not re.fullmatch(r"\d{6}", str(row["stock_code"])):
        result["issues"].append("Invalid stock_code")
    state = parse_statement(markdown, chart, statement, row.get("reporting_date"),
                            pdf_hash=row["pdf_hash"], stock_code=row.get("stock_code"))
    result["issues"].extend(state.issues)
    if (statement == "income_statement"
            and OPERATING_REVENUE_ID in state.amounts
            and state.amounts[OPERATING_REVENUE_ID] in (None, Decimal(0))):
        revenue_children = [
            item_id for item_id in state.amounts
            if str(item_id).startswith(str(OPERATING_REVENUE_ID))
            and len(str(item_id)) == len(str(OPERATING_REVENUE_ID)) + 2
        ]
        if revenue_children:
            state.amounts[OPERATING_REVENUE_ID] = sum(
                (state.amounts[item_id] or Decimal(0) for item_id in revenue_children),
                Decimal(0),
            )
            state.derived_items.add(OPERATING_REVENUE_ID)
    fuzzy_matches = validate_fuzzy_matches(
        state, result, equation_builder, absolute_tolerance, relative_tolerance)
    equations = equation_builder(state, result)
    excluded_equations = set(source_equation_exceptions)
    if excluded_equations:
        equations = [equation for equation in equations
                     if (equation.name, equation.target) not in excluded_equations]
        result["checks"].append({"check": "source_report_equation_exception",
                                 "pdf_hash": row["pdf_hash"],
                                 "excluded_equations": [
                                     {"check": name, "item_id": item_id}
                                     for name, item_id in sorted(excluded_equations)],
                                 "passed": True})
    if fuzzy_matches:
        result["fuzzy_matches"] = fuzzy_matches
    result["unmapped_rows"] = state.unmapped_rows
    if state.unmapped_rows:
        result["issues"].append(f"Unmapped {statement} rows: {len(state.unmapped_rows)}")
    if not any(amount is not None for amount in state.amounts.values()):
        result["issues"].append("No numeric statement amounts")
    stock_code = str(row.get("stock_code"))
    missing = [item_id for item_id in required_ids
               if (stock_code, item_id) not in required_item_exceptions
               and (item_id not in state.amounts
                    or item_id in required_numeric_ids and state.amounts[item_id] is None)]
    result["checks"].append({"check": "required_items", "checked": len(required_ids),
                             "passed": not missing, "failed_item_ids": missing})
    if missing:
        result["issues"].append("Required items missing or blank: " + ", ".join(map(str, missing)))
    adjustments = resolve_shifted_amounts(state, equations, required_ids, absolute_tolerance, relative_tolerance)
    if adjustments:
        result["column_adjustments"] = adjustments
    def item_name(item_id):
        item = chart._items_by_id.get(item_id)
        return state.original_names.get(item_id) or (item.name if item else str(item_id))

    for equation in equations:
        check = evaluate_equation(equation, state, absolute_tolerance, relative_tolerance)
        result["checks"].append(check)
        if not check["passed"] or emit_equations:
            expression = " + ".join(f"{sign} × {state.amounts.get(item_id) or 0}({item_name(item_id)}, {item_id})"
                                    for item_id, sign in equation.terms)
            print_equation(
                row["pdf_hash"], equation.target,
                item_name(equation.target),
                check["amount"], expression, check["children_sum"],
                check["difference"], check["tolerance"], check["passed"],
                show_passed=emit_equations,
            )
        if not check["passed"]:
            result["issues"].append(f"Item {equation.target} ({equation.name}): {check['amount']} differs from {check['children_sum']}"
                                     + (f"; missing {check['missing_item_ids']}" if check["missing_item_ids"] else ""))
    per_share_ids = {EPS_ID, EPS_DILUTED_ID} if statement == "income_statement" else set()
    for item_id, amount in state.amounts.items():
        if amount is not None and item_id not in {NET_PROFIT_OPERATIONS_ID,
                                                   NET_PROFIT_OWNERSHIP_ID,
                                                   PER_SHARE_ITEMS_ID}:
            result["items"].append({"item_id": item_id, "english_name": chart._items_by_id[item_id].english_name,
                                    "original_name": state.original_names.get(item_id, chart._items_by_id[item_id].name),
                                    "matched_name": chart._items_by_id[item_id].name,
                                    "statement_amount": str(amount), "amount_unit": "元/股" if item_id in per_share_ids else "元",
                                    "amount": str(amount if item_id in per_share_ids else amount * multiplier) if multiplier else None})
    result["passed"] = not result["issues"]
    result.pop("_stock_code", None)
    return result


def run_cli(statement, check_report, argv=None):
    def load_rows(storage, args):
        options = {"pdf_hash": args.pdf_hash, "retry": args.retry}
        if args.stock_code:
            options["stock_code"] = args.stock_code
        return storage.get_statement_reports(statement, **options)

    def save_row(storage, row, result, args, retry_failure=False):
        options = {"allow_any_stage": True} if args.pdf_hash or (args.retry and not retry_failure) else {}
        storage.store_statement_digestion(statement, row, result, **options)

    return run_digest_cli(
        statement, check_report, load_rows, save_row, argv,
        description=f"Validate and digest {statement} reports",
        absolute_tolerance=Decimal("0.01"), relative_tolerance=Decimal("0.0001"),
        retry_help=f"Retry reports at the {statement.replace('_', '-')} error stage",
        storage_class=LineItemStorage,
    )
