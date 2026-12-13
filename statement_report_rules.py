"""Verified report-specific statement mappings, signs, and ignored disclosures."""


# Exact-source treatment of separately disclosed deposit cash flows. Keep the
# report's rows intact and aggregate only these verified components for digestion.
SOURCE_CASH_FLOW_ROWS = {
    # Guolian Securities 2020 annual report presents capital contributions
    # as net receipts; map the source caption to the existing contribution item.
    "9bfa0743a727e749b49fba7f890ff71b": {
        "吸收投资收到的现金净额": 'cf.financing.Inflow.01',
    },
    # Guolian Securities 2024 annual report reports the brokerage net cash
    # increase among operating inflows; classify it as the chart's existing
    # brokerage cash receipt item while preserving the source caption.
    "94aade2f4d6ec33419aaf9e934f72c82": {
        "代理买卖证券增加的现金净额": 'cf.operating.Inflow.21',
    },
    # Guolian Securities 2021 annual report presents capital contributions
    # as net receipts; map the source caption to the existing contribution item.
    "158e061f149a1dcb4a7a6f5e6f397c13": {
        "吸收投资收到的现金净额": 'cf.financing.Inflow.01',
    },
    # ICBC Q1 2023 splits customer/interbank deposit movements and presents
    # certificates and trading-liability movements in operating outflows.
    # The parenthesized section tags in the manual export disambiguate rows
    # whose source captions repeat across inflow and outflow sections.
    "15a9e5f0ec1085002db5cc0c251c9d70": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额(经营活动现金流入)": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额(经营活动现金流出)": 'cf.operating.Outflow.21',
        "存款证净额(经营活动现金流出)": 'cf.operating.Outflow.61',
        "以公允价值计量且其变动计入当期损益的金融负债净额(经营活动现金流入)": 'cf.operating.Inflow.43',
        "以公允价值计量且其变动计入当期损益的金融负债净额(经营活动现金流出)": 'cf.operating.Outflow.63',
        "以公允价值计量且其变动计入当期损益的金融资产净额(经营活动现金流出)": 'cf.operating.Outflow.27',
        "存放中央银行款项净额(经营活动现金流出)": 'cf.operating.Outflow.05',
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "购建固定资产、无形资产和其他长期资产支付的现金": 'cf.investing.Outflow.01',
        "支付债务证券利息": 'cf.financing.Outflow.03',
        "支付给其他权益工具持有者的股利或利息": 'cf.financing.Outflow.03',
    },
    # CITIC Securities 2022 H1 places the trading-asset and funds-lent net
    # movements in operating inflows, and borrowed-funds net movement in
    # operating outflows. Its perpetual-bond receipt is included in capital
    # contributions. Preserve the source captions and classify these exact
    # rows by their statement section and subtotal treatment.
    "a7ec8f36b50d490c7bc693e57bcc5386": {
        "为交易目的而持有的金融资产净变动额": 'cf.operating.Inflow.33',
        "融出资金净变动额": 'cf.operating.Inflow.04',
        "拆入资金净变动额": 'cf.operating.Outflow.31',
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # CITIC Securities 2023 H1 places these two net-change captions under
    # operating cash outflows: funds lent are 81.02.45 and interbank funds
    # borrowed are the decrease-in-borrowings item 81.02.31. The generic label
    # matcher otherwise assigns the latter to operating inflows.
    "1ff17a7d5aecad634323026c33aa30da": {
        "融出资金净变动额": 'cf.operating.Outflow.45',
        "拆入资金净变动额": 'cf.operating.Outflow.31',
    },
    # CITIC Securities 2021 Q3 includes perpetual-bond proceeds in the
    # capital-contribution amount; retain the included detail without adding
    # it again to financing cash inflows.
    "fb18485fa8b13fd9b0c4da235ab49b47": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # CITIC Securities 2022 annual statement reports perpetual-bond proceeds
    # as a detail included in its capital-contribution cash inflow.
    "7963a5db56319675ae9f5f74afc632e1": {
        "其中：发行永续债收到的现金": 'cf.financing.Inflow.01.02',
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # CITIC Securities 2022 Q1 reports perpetual-debt proceeds as included
    # detail of the capital-contribution inflow.
    "9847ef5c95a2942d520c1cde99bbfccb": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # ICBC 2024 Q1: separate deposits from other financial institutions in
    # inflows; classify the contextualized counterpart under deposit outflows.
    # Keep the report's CIP payment and other-equity distribution distinct.
    "de6d39993d3e3388fd33262b456eeabc": {
        "经营活动现金流入：同业及其他金融机构存放款项净额": 'cf.operating.Inflow.39',
        "经营活动现金流出：同业及其他金融机构存放款项净额": 'cf.operating.Outflow.21',
        "经营活动现金流出：存放中央银行款项净额": 'cf.operating.Outflow.05',
        "经营活动现金流出：以公允价值计量且其变动计入当期损益的金融资产净额": 'cf.operating.Outflow.27',
        "支付给其他权益工具持有者的股利或利息": 'cf.financing.Outflow.18',
    },
    # CITIC Securities 2022 Q3 includes perpetual-bond proceeds in the
    # capital-contribution amount; retain the included detail without adding
    # it again to financing cash inflows.
    "e6e6f9997b7489d9d1d47cbdfaac331d": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # CITIC Securities 2021 Q1 places the repurchase-funds net decrease among
    # operating inflows. Retain the source label and classify by that placement.
    "6636dd29e93ffc65dc7e8dee4c2e0a76": {
        "回购业务资金净减少额": 'cf.operating.Inflow.19',
    },
    # CITIC Securities 2020 Q3 prints the subsidiary-acquisition cash line
    # within investing cash inflows (and includes it in that subtotal), despite
    # the caption saying "paid". Classify by the verified statement placement.
    "e0dbc3e66f1cec60d400cef498349150": {
        "购买子公司及其他经营单位支付的现金净额": 'cf.investing.Inflow.09',
    },
    # CITIC Securities 2018 annual report places the broker net cash line in
    # operating outflows; classify it in that section while retaining its
    # source wording in the manual statement.
    "166f155a6b08ed8955d8d897d02a0a2a": {
        "代理买卖证券收到的现金净额": 'cf.operating.Outflow.51',
    },
    # CITIC Securities 2018 Q3 reports disposal of trading financial assets
    # as a net operating cash-flow movement. Keep the exact source caption
    # and aggregate it with the trading-financial-assets cash-flow item.
    "0f278d59c0c01ec5dc78bd7313591fe7": {
        "处置交易性金融资产净额": 'cf.operating.Outflow.27',
    },
    # CITIC Securities 2017 annual report presents proceeds from disposing of
    # trading financial assets in operating cash inflows; use the matching
    # financial-asset decrease item rather than the generic increase item.
    "8e9749516914805199d429bce8e37002": {
        "处置以公允价值计量且其变动计入当期损益的金融资产净额": 'cf.operating.Inflow.33',
    },
    # CITIC Securities 2017 Q3 places the trading-instrument cash movement
    # within operating inflows and available-for-sale proceeds within
    # investing inflows; map by those printed sections.
    "2d3902465e1dcdf1e4e6c08f624d2b83": {
        "以公允价值计量且其变动计入当期损益的金融工具净增加额": 'cf.operating.Inflow.33',
        "可供出售金融资产净增加额": 'cf.investing.Inflow.09',
    },
    # CITIC Securities 2017 Q1 lists trading-asset and funds-lent movements
    # among operating outflows and available-for-sale-asset proceeds among
    # investing inflows. Resolve the signed disclosures by their statement
    # placement while retaining the source captions in the export.
    "d0e2ca212e10f45c2735327322ddba4f": {
        "以公允价值计量且其变动计入当期损益的金融工具净增加额": 'cf.operating.Outflow.27',
        "拆出资金净流出额": 'cf.operating.Outflow.09',
        "可供出售金融资产净增加额": 'cf.investing.Inflow.09',
    },
    # CITIC Securities 2026 Q1 reports perpetual-bond proceeds as a detail
    # included in capital contributions; retain the detail item instead of
    # counting it again as bond issuance proceeds.
    "95be1ce039c19d215d931753c285af96": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # CITIC Securities 2025 Q1 presents perpetual-bond proceeds as a detail
    # included in capital contributions, and other-equity distributions as
    # included in dividend and interest payments.
    "2ecf33359fc0c049d66e0131fb389a74": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
        "其中：发行永续债收到的现金": 'cf.financing.Inflow.01.02',
        "其中：子公司支付给少数股东的股利、利润": 'cf.financing.Outflow.03.01',
        "对其他权益工具持有者的分配所支付的现金": 'cf.financing.Outflow.18',
    },
    # CITIC Securities 2024 H1 reports signed net movements in trading assets,
    # funds lent, and funds borrowed across operating inflow/outflow sections;
    # it also lists perpetual-bond proceeds as included detail in capital
    # contributions. Keep the source rows and resolve them by their placement.
    "361943fe584e2f3332f7bc9e056b11d0": {
        "为交易目的而持有的金融资产净变动额": 'cf.operating.Inflow.33',
        "融出资金净变动额": 'cf.operating.Inflow.04',
        "拆入资金净变动额": 'cf.operating.Outflow.31',
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # CITIC Securities 2024 Q3 reports perpetual-bond proceeds and a
    # distribution to other equity holders as included details of their parents.
    "d9ec8639ba7865ce965e2bd5ae017751": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
        "对其他权益工具持有者的分配支付的现金": 'cf.financing.Outflow.18',
    },
    # CITIC Securities 2026 interim report shows perpetual-bond proceeds as a
    # detail included in capital contributions; avoid counting it as separate debt proceeds.
    "14af6fe70512a85cb4eb8492d6607719": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # CITIC Securities 2024 annual statement reports trading-purpose financial
    # asset movements as a net operating cash-flow row and perpetual-bond
    # proceeds as detail included in capital contributions. Preserve captions
    # while mapping the former to its dedicated chart item and the latter to
    # included-detail item 83.01.01.02.
    "9c474e5e7f4c7889ba1c29ce52ec4a42": {
        "为交易目的而持有的金融资产现金净额": 'cf.operating.Outflow.27',
        "其中：发行永续债收到的现金": 'cf.financing.Inflow.01.02',
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # CITIC Securities 2018 interim cash-flow statement labels two
    # operating outflow components in wording that otherwise remains unmapped.
    "40b709ba4f75026bbbf3a2cbe2f8e9e2": {
        "处置交易性金融资产净额": 'cf.operating.Outflow.27',
        "拆入资金净减少额": 'cf.operating.Outflow.31',
    },
    # CITIC Securities 2019 interim report places this trading-asset net
    # disposal row in operating outflows; keep its subtotal classification.
    "0c5204edc047987cf21e504664f4092b": {
        "处置交易性金融资产净额": 'cf.operating.Outflow.27',
    },
    # CITIC Securities 2021 annual report shows perpetual-bond proceeds as a
    # detail included in contributions, not as a second bond-proceeds row.
    "8030fe9797b4fdb8d12a1f463e46a930": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
        "其中：发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # CITIC Securities 2025 annual report presents net changes in trading
    # assets within operating inflows; route the source row to the inflow item.
    # Perpetual-bond proceeds are a detail of capital contributions, not a
    # second financing receipt. Keep both source captions unchanged.
    "4094d19f97de6eac9ad1558070f3a11f": {
        "为交易目的而持有的金融资产净变动额": 'cf.operating.Inflow.33',
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
        "其中：发行永续债收到的现金": 'cf.financing.Inflow.01.02',
    },
    # Conch Cement 2017 presents payment to acquire a subsidiary's minority
    # interest in financing outflows. Keep the source caption and classify it
    # under the financing cash-flow item rather than the similarly named
    # investing item.
    "4b07102583eeac174515e0c0d0dc8869": {
        "购买子公司少数股权支付的现金净额": 'cf.financing.Outflow.16',
    },
    # CITIC Securities 2025 Q3 separately displays a perpetual-bond detail
    # within capital contributions and a distribution to other equity holders
    # within dividend/interest payments. Retain both source captions while
    # classifying the first as included detail and the second as item 83.02.18.
    "1705e1f016a90f0fff043f1ebb5ad311": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
        "对其他权益工具持有者的分配支付的现金": 'cf.financing.Outflow.18',
    },
    # Conch Cement 2023 annual report separately reports the net cash paid
    # to acquire non-controlling interests in financing outflows. Preserve
    # the source caption and map it to the dedicated chart item.
    "18d4f7542d9d3ab9a6303e2d80dba85f": {
        "购买少数股东权益支付的现金净额": 'cf.financing.Outflow.16',
    },
    # CITIC Securities 2026 Q3 reports perpetual-bond proceeds as an included
    # detail of capital contributions and other-equity distributions as an
    # included detail of its dividend/interest payment line.
    "0f544ec30d918594b4871618fb836398": {
        "发行永续债收到的现金": 'cf.financing.Inflow.01.02',
        "对其他权益工具持有者分配支付的现金": 'cf.financing.Outflow.18',
    },
    # SF Holding 2019 annual report uses expanded captions for customer-bank
    # deposit movements and full-width slash forms in cash-flow subtotals.
    # Keep those exact labels in the export while classifying their amounts.
    "f90f3f9b172350d0806aab2c8d6e1150": {
        "吸收存款和同业及其他金融机构存放款项净增加额": 'cf.operating.Inflow.03',
        "吸收存款和同业及其他金融机构存放款项净减少额": 'cf.operating.Outflow.21',
        "经营活动产生/(使用)的现金流量净额": 'cf.operating',
        "投资活动(使用)/产生的现金流量净额": 'cf.investing',
        "现金及现金等价物净增加/额": 'cf.CashEquivalentsNetIncrease',
    },
    # SF Holding's 2020 interim statement uses the longer caption for deposit
    # movements; preserve it and classify increases/decreases under the chart's
    # operating cash-flow deposit items.
    "0adfb2980b4254f4f6b85175de81c12c": {
        "吸收存款和同业及其他金融机构存放款项净增加额": 'cf.operating.Inflow.03',
        "吸收存款和同业及其他金融机构存放款项净减少额": 'cf.operating.Outflow.21',
    },
    # SF Holding 2020 annual report uses a fuller caption for its deposit
    # outflow; classify it with the chart's operating deposit-decrease item.
    "a46cf80d130d74f3c0ae93bd578a5207": {
        "吸收存款和同业及其他金融机构存放款项净减少额": 'cf.operating.Outflow.21',
    },
    # SF Holding 2021 interim report presents absorbed deposits as a separate
    # operating cash inflow. Map the exact source caption to the chart's
    # customer-deposit movement item while retaining the reported label.
    "1a2939e8dfd41910931d3c9abe678823": {
        "吸收存款净增加额": 'cf.operating.Inflow.03',
    },
    # China Shenhua 2021 annual report separately presents term deposits and
    # restricted-use funds within investing outflows; preserve both captions
    # in the export and aggregate them into chart item 82.02.09 for digestion.
    "aa1af251e2cc640a0ad4cc7feb889f33": {
        "存放于金融机构的定期存款": 'cf.investing.Outflow.09',
        "存放于金融机构的限制用途资金": 'cf.investing.Outflow.09',
    },
    # China Shenhua 2022 annual report separately presents term deposits and
    # restricted-use funds within investing outflows, and subsidiary
    # non-controlling-interest acquisition within financing outflows. Preserve
    # the source captions while aggregating to the chart's corresponding items.
    "ea1e918777d5362ab63ff05563ed0d4a": {
        "存放于金融机构的定期存款": 'cf.investing.Outflow.09',
        "存放于金融机构的限制用途资金": 'cf.investing.Outflow.09',
        "收购子公司少数股东股权支付的现金": 'cf.financing.Outflow.16',
    },
    # China Shenhua 2024 annual report separately presents restricted-use
    # deposits alongside other investing cash payments and term deposits.
    # The caption is the same restricted-funds disclosure as the chart's
    # existing 82.02.09 synonym (omitting only "净额"); aggregate these source
    # rows for digestion while preserving each row in the exported statement.
    "bd4df7fc72dbf66da7d26ab0745010ba": {
        "存放于金融机构的限制用途资金": 'cf.investing.Outflow.09',
    },
    # China Shenhua 2023 annual report uses the same restricted-deposit
    # caption under investing cash outflows; aggregate the separately shown
    # amount with term deposits without changing the exported source row.
    "014ecde9ed13e336d9d68a9dcf206cd7": {
        "存放于金融机构的限制用途资金": 'cf.investing.Outflow.09',
    },
    # Shanghai Silicon 2021 separately reports cash paid to acquire minority
    # interests in subsidiaries in financing activities; preserve it as the
    # dedicated purchase-of-non-controlling-interests item.
    "8b1992fc42da8606389e4ba0b9f65eed": {
        "购买少数股东股权支付的现金": 'cf.financing.Outflow.16',
    },
    # Shanghai Silicon 2024 Q1 separately reports a third-party loan payment
    # alongside its general investing payment.
    "fe85f1f53e362305035ac397a7065c35": {
        "向第三方贷款支付的现金": 'cf.investing.Outflow.03',
    },
    # Shanghai Silicon reports shareholder loans and bond proceeds as
    # separate financing receipts. Keep the captions and map each to its
    # appropriate financing item; shareholder loans aggregate with borrowings.
    "f8aa8b1a647dd27c38f2498789492a09": {
        "取得股东借款收到的现金": 'cf.financing.Inflow.03',
        "取得发行债券收到的现金": 'cf.financing.Inflow.04',
    },
    "37d982f91ab164a2c4594246a0a80cac": {
        "取得股东借款收到的现金": 'cf.financing.Inflow.03',
        "发行债券收到的现金": 'cf.financing.Inflow.04',
    },
    "84b7db5e17b151dc3b1ac406fb4ecf32": {
        "取得股东借款收到的现金": 'cf.financing.Inflow.03',
        "发行债券收到的现金": 'cf.financing.Inflow.04',
    },
    # The 2024 interim report separately presents a third-party loan payment
    # within investing activities, alongside the general investment payment.
    "8809746b5de3116440da40406b1ff3b4": {
        "向第三方提供借款支付的现金": 'cf.investing.Outflow.03',
    },
    # Shanghai Silicon 2019 separately reports loans to related parties as
    # investing outflows; classify this source-specific investment payment
    # under cash paid for investments while retaining the reported caption.
    "efd09373f33b0e5e9f3b9c212b7638b2": {
        "向关联方贷款支付的现金": 'cf.investing.Outflow.03',
    },
    # Ping An 2020 Q1 and 2019 Q1 report valid bank cash-flow captions that
    # need exact source mappings; 2019 Q1 separates subsidiary disposal cash.
    "af7af8d2a0d8daca4d94492ab5b0e348": {
        "保险业务拆入资金净变动额": 'cf.financing.Inflow.07',
    },
    "75139aabfb4003a16eb6a08f619a9ab6": {
        "收购子公司收到的现金净额": 'cf.investing.Inflow.13',
    },
    "a91abdfb50609f4a72b0448352d23d7b": {
        "为交易目的而持有的金融资产的净增加额": 'cf.operating.Outflow.27',
        "处置子公司减少的现金净额": 'cf.investing.Outflow.15',
    },
    # Ping An Bank 2017 Q3 splits dividend/bond-interest payments and reports
    # repayment of previously issued other equity instruments separately.
    "9431cab1e1cc5c35c4a36fd6fff2200f": {
        "偿付债券利息支付的现金": 'cf.financing.Outflow.03',
        "分配股利支付的现金": 'cf.financing.Outflow.03',
        "为已发行其他权益工具支付的现金": 'cf.financing.Outflow.13',
    },
    # Ping An 2019 presents the minority-interest acquisition payment as a
    # separate investing cash-flow component under its acquisition subtotal.
    "5ee42414804ed0fc723d71b8d7794678": {
        "购买子公司部分少数股权支付的现金净额": 'cf.investing.Outflow.07',
        "收购子公司支付的现金净额": 'cf.investing.Outflow.07',
    },
    # Ping An 2020 reports several valid bank/insurance cash-flow captions
    # that have no generic exact-name match; map only these source rows.
    "0d01e862ae857acbc9cbb38217e9f07e": {
        "银行业务及证券业务拆借资金净增加额": 'cf.operating.Inflow.07',
        "再保业务产生的现金净额": 'cf.operating.Outflow.04',
        "保户质押贷款净增加额": 'cf.investing.Outflow.05',
        "保险业务拆入资金净变动额": 'cf.financing.Inflow.07',
        "回购股份支付的现金": 'cf.financing.Outflow.05',
        "支付的其他与筹资活动有关的现金": 'cf.financing.Outflow.05',
    },
    # Ping An 2020 Q3 uses the same separately disclosed insurance borrowing
    # inflow as its annual report; include it in financing cash inflows.
    "d7e2bec26009576a9cb3e9d0349a8970": {
        "保险业务拆入资金净变动额": 'cf.financing.Inflow.07',
    },
    # Ping An 2018 uses bank-specific deposit/borrowing captions; its
    # borrowing inflow is the standard net increase in funds borrowed. The
    # minority-stake purchase is a general investment payment in this source.
    "bbe3abfde36c1f098c58ab22becfd663": {
        "银行业务及证券业务拆借资金净增加额": 'cf.operating.Inflow.07',
        "购买子公司部分少数股权支付的现金": 'cf.investing.Outflow.07',
        "收购子公司支付的现金净额": 'cf.investing.Outflow.07',
    },
    # Ping An 2016 reports a banking-business borrowing inflow and two
    # subsidiary acquisition/disposal rows under investing activities.
    "c2cec08565f4f592e650949a71dd9f0c": {
        "银行业务及证券业务拆借资金净增加额": 'cf.operating.Inflow.07',
        "购买子公司部分少数股权支付的现金净额": 'cf.investing.Outflow.07',
        "收购和处置子公司支付的现金净额": 'cf.investing.Outflow.07',
    },
    # Ping An quarterly cash-flow tables separately disclose policyholder
    # pledge-loan increases and bank loan advances; combine them under the
    # chart's single loans-and-advances outflow item for these reports.
    "8ecbc67e849d7ecb8e66a92d1c7e2dbd": {
        "保单质押贷款净增加额": 'cf.operating.Outflow.03',
        "发放贷款及垫款净增加额": 'cf.operating.Outflow.03',
    },
    "1ba2ea70215692efaa7f93dd5d8dd872": {
        "保单质押贷款净增加额": 'cf.operating.Outflow.03',
        "发放贷款及垫款净增加额": 'cf.operating.Outflow.03',
    },
    "fb302691645f5bc03f7d8feebab45cb3": {
        "保单质押贷款净增加额": 'cf.operating.Outflow.03',
        "发放贷款及垫款净增加额": 'cf.operating.Outflow.03',
    },
    "5472dc792394bcc760e8d48020e87c6e": {
        "客户存款和银行同业存放款项净减少额": 'cf.operating.Outflow.21',
        "购买子公司部分少数股权支付的现金净额": 'cf.investing.Outflow.13',
        "收购和处置子公司支付的现金净额": 'cf.investing.Outflow.07',
    },
    "81eb477336b6d18972c3ebd6be09758e": {
        "收购子公司收到的现金净额": 'cf.investing.Inflow.07',
        "处置子公司收到的现金净额": 'cf.investing.Inflow.07',
    },
    "ae396d3d1197c7e4d72c89c49921e36a": {
        "购买子公司部分少数股权支付的现金净额": 'cf.investing.Outflow.13',
        "收购和处置子公司支付的现金净额": 'cf.investing.Outflow.07',
        "保险业务卖出回购资金净增加额": 'cf.financing.Inflow.09',
    },
    "5e35e38302b85f17ca3a9db0277ec564": {
        "购买子公司部分少数股权支付的现金净额": 'cf.investing.Outflow.13',
        "收购和处置子公司支付的现金净额": 'cf.investing.Outflow.07',
    },
    "38c6f0bc56cd5f9193a4e3aee43c109e": {
        "购买子公司部分少数股权支付的现金净额": 'cf.investing.Outflow.13',
        "收购和处置子公司支付的现金净额": 'cf.investing.Outflow.07',
        "客户存款和银行同业存放款项净减少额": 'cf.operating.Outflow.21',
        "保险业务卖出回购资金净减少额": 'cf.financing.Outflow.19',
    },
    "c68f6bb2df03fe97f755140de007d56a": {
        "收购子公司支付的现金净额": 'cf.investing.Outflow.07',
        "处置子公司支付的现金净额": 'cf.investing.Outflow.07',
        "保险业务拆入资金净变动额": 'cf.financing.Inflow.07',
    },
    "32122b26f5bcde29ca6cb161af08eb95": {
        "投资活动(使用)/产生的现金流量净额": 'cf.investing',
        "收购子公司支付的现金净额": 'cf.investing.Outflow.07',
    },
    "8a1a6132c56308e3f42e07288f290b20": {
        "投资活动产生/(使用)的现金流量净额": 'cf.investing',
        "筹资活动(使用)/产生的现金流量净额": 'cf.financing',
    },
    # Postal Savings Bank 2022 Q3 discloses three separate financing costs
    # for issuing shares, bonds, and perpetual debt. Retain the rows in the
    # manual statement and aggregate the first two under other financing
    # payments, whose chart item has no finer split.
    "74d74c636b9fea39f719ab4d02ccbd5a": {
        "为发行股票所支付的现金": 'cf.financing.Outflow.05',
        "为发行债券所支付的现金": 'cf.financing.Outflow.05',
        "为发行股票支付的现金": 'cf.financing.Outflow.05',
        "为发行债券支付的现金": 'cf.financing.Outflow.05',
    },
    # Guolian Minsheng's 2025 consolidated cash-flow statement describes the
    # net increase in brokerage client funds as cash received from brokerage.
    "1d4f40c8caee1052a5c4bf95ccbdeef5": {
        "代理买卖证券收到的现金净额": 'cf.operating.Inflow.21',
    },
    # Ping An's 2017 annual report uses the separate finance-leasing
    # outflow item; keep it distinct from the bank's account receivable flow.
    # Ping An reports finance-leasing borrowing repayments as an operating
    # outflow; aggregate this with the other borrowing decrease disclosed in
    # the same subtotal.
    "3a87a95a7e237de65566625acba97628": {
        "银行业务及证券业务拆借资金净减少额": 'cf.operating.Outflow.31',
        "融资租赁业务借款净减少额": 'cf.operating.Outflow.31',
    },
    "088bc20d0fd9f3f9e7ee06a9aa3550a7": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "a98b7f154a3d84feda05d3213ae113be": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    # China MCC's financing totals include perpetual bond receipts in the
    # capital-contribution total for these legacy reports.
    "e064b3689356256bfaf77c6756203bbd": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "041f7f05b40ca75fddef4f4a23e466e1": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "b7e43124459bd8f9688dc7c307f90d3d": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    # China MCC's 2017 financing subtotal includes perpetual-bond proceeds
    # within capital contributions; keep this detail out of debt proceeds.
    "05c5fc1b597f9ebeedc67a11d307f6f7": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "86e8689f9de05bb2884f2e96bea04c1f": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "ccde272bfd97fd64fcfaabbd414ac7d4": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    # China MCC's consolidated reports include perpetual-bond receipts in
    # "吸收投资收到的现金"; the separate detail is already contained in that
    # amount, not an additional 8301 subtotal component.
    "5f55e6365fb98cb5b6aaee87e02fae43": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "644a7a1da6766058adba62e54cc17543": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "34b8d8da2aa37b070d6ce627f7b62d4a": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "2d6d2e4cdbc19943a3b2480891919a5a": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "1aed4bc4b697420a1778df495877dd90": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "c4aa450f3cd95947c2b8e5a628088176": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "635503961b0f75f62791b281e71bda54": {"发行永续债收到的现金": 'cf.financing.Inflow.01.02'},
    "2ef5e91c44dafdb484e8cc0211483116": {
        "投资支付的现金": 'cf.investing.Outflow.03',
        "取得联营及合营企业支付的现金": 'cf.investing.Outflow.03',
        "为发行债务证券支付的现金": 'cf.financing.Outflow.05',
        "为发行和赎回其他权益工具支付的现金": 'cf.financing.Outflow.05',
        "购买子公司少数股东权益支付的现金": 'cf.financing.Outflow.05',
    },
    # ICBC's 2025 annual report uses bank-specific net-cash captions. These
    # labels identify rows whose amounts are components of the same chart
    # item and may therefore be safely aggregated during digestion.
    "721cf2bf3ebc5dbff53650dd00b98e48": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.03',
        "存放同业及其他金融机构款项净额": 'cf.operating.Outflow.05',
        "投资联营及合营企业支付的现金": 'cf.investing.Outflow.03',
        "投资支付的现金": 'cf.investing.Outflow.03',
        "购建固定资产、无形资产和其他长期资产支付的现金": 'cf.investing.Outflow.01',
        "购建固定资产、无形资产和其他 长期资产支付的现金": 'cf.investing.Outflow.01',
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "偿还债务证券支付的现金": 'cf.financing.Outflow.01',
        "支付的利息、手续费及佣金的现金": 'cf.operating.Outflow.11',
        "支付债务证券利息": 'cf.financing.Outflow.03',
        "分配普通股股利所支付的现金": 'cf.financing.Outflow.03',
        "支付给其他权益工具持有者的股利或利息": 'cf.financing.Outflow.03',
        "支付给少数股东的股利": 'cf.financing.Outflow.03',
    },
    # ICBC's 2026 Q1 cash-flow statement splits customer deposits from
    # interbank deposits, shows certificate-of-deposit movements in both
    # operating sections, and separately lists the components of investment
    # and financing cash flows. Aggregate only these source-verified rows
    # into the chart's corresponding statement items.
    "eebd969017e800e968cd64b7d5927725": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.03',
        "存款证净额": 'cf.operating.Inflow.45',
        "收回投资收到的现金": 'cf.investing.Inflow.01',
        "取得投资收益收到的现金": 'cf.investing.Inflow.03',
        "处置固定资产、无形资产和其他长期资产(不含抵债资产)收回的现金": 'cf.investing.Inflow.05',
        "投资支付的现金": 'cf.investing.Outflow.03',
        "投资联营及合营企业所支付的现金": 'cf.investing.Outflow.03',
        "购建固定资产、无形资产和其他长期资产支付的现金": 'cf.investing.Outflow.01',
        "购建固定资产、无形资产和其他 长期资产支付的现金": 'cf.investing.Outflow.01',
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "增加在建工程所支付的现金": 'cf.investing.Outflow.01',
        "支付债务证券利息": 'cf.financing.Outflow.03',
        "分配普通股股利所支付的现金": 'cf.financing.Outflow.03',
        "支付给其他权益工具持有者的股利或利息": 'cf.financing.Outflow.03',
        "支付给少数股东的股利": 'cf.financing.Outflow.03',
    },
    "3cffaaf7631b67b1464fec2f7b6c9fcb": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.03',
        "存放同业及其他金融机构款项净额": 'cf.operating.Inflow.29',
        "存放中央银行款项净额": 'cf.operating.Inflow.29',
        "投资联营及合营企业支付的现金": 'cf.investing.Outflow.03',
        "投资支付的现金": 'cf.investing.Outflow.03',
        "支付债务证券利息": 'cf.financing.Outflow.03',
        "分配普通股股利支付的现金": 'cf.financing.Outflow.03',
        "支付给其他权益工具持有者的股利或利息": 'cf.financing.Outflow.03',
        "支付给少数股东的股利": 'cf.financing.Outflow.03',
    },
    "281d5699d7de61e8474f0af8680dbf47": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.03',
        "投资联营及合营企业支付的现金": 'cf.investing.Outflow.03',
        "投资支付的现金": 'cf.investing.Outflow.03',
        "支付债务证券利息": 'cf.financing.Outflow.03',
        "分配普通股股利所支付的现金": 'cf.financing.Outflow.03',
        "支付给其他权益工具持有者的股利或利息": 'cf.financing.Outflow.03',
        "支付给少数股东的股利": 'cf.financing.Outflow.03',
    },
    "3973ff210ca6ac009b3df710f5b89afd": {
        "收到已到期于金融机构的定期存款": 'cf.investing.Inflow.09',
        "收回于金融机构的限制用途资金的净额": 'cf.investing.Inflow.09',
        "存放于金融机构的定期存款": 'cf.investing.Outflow.09',
        "存放于金融机构的限制用途资金的净额": 'cf.investing.Outflow.09',
    },
    # This source presents acquisition and disposal cash flows for subsidiaries
    # as separate rows, both of which belong to the chart's combined item 82.02.07.
    "b237481e52e63b8d1c54d221972f0e1c": {
        "购买子公司及其他经营单位支付的现金净额": 'cf.investing.Outflow.07',
        "处置子公司及其他经营单位支付的现金净额": 'cf.investing.Outflow.07',
    },
    # This report prints the subsidiary disposal cash item with a "收到"
    # caption inside the investing outflow section; its amount reconciles as
    # an outflow (82.02.07), not as disposal proceeds (82.01.07).
    "e1d0ce810c02976624968ad2e808ed35": {
        "处置子公司收到的现金净额": 'cf.investing.Outflow.07',
    },
    # SAIC 2016 separately presents cash paid to acquire and dispose of
    # subsidiaries; both detail rows reconcile to the combined investing item.
    "37a853a5c9a2ba57c52ec7b005cc2640": {
        "取得子公司支付的现金净额": 'cf.investing.Outflow.07',
        "处置子公司支付的现金净额": 'cf.investing.Outflow.07',
    },
    # Ping An 2017 presents a minority-interest purchase and the net cash
    # from subsidiary acquisitions/disposals as separate details of 82.02.07.
    "25adfef7f624057fb755889a67f86ac2": {
        "购买子公司部分少数股权支付的现金净额": 'cf.investing.Outflow.07',
    },
    # Guotai Junan Capital reports securities-investment movements in
    # operating cash flows; preserve the source's separate asset categories.
    "05b640b1774a03e7285bfc4d12688bf8": {
        "债权投资净减少额": 'cf.operating.Inflow.49',
        "其他债权投资净增加额": 'cf.operating.Outflow.39',
        "其他权益工具净增加额": 'cf.operating.Outflow.43',
        "返售业务净增加额": 'cf.operating.Outflow.23',
    },
    "264e5fece516306185779b9d1be59d77": {
        "债权投资净增加额": 'cf.operating.Outflow.37',
        "其他债权投资净增加额": 'cf.operating.Outflow.39',
        "其他权益工具净增加额": 'cf.operating.Outflow.43',
        "融出资金净增加额": 'cf.operating.Outflow.45',
        "返售业务净增加额": 'cf.operating.Outflow.23',
    },
    "430c247d061eff1a79e7af375f0b6b2c": {
        "债权投资净减少额": 'cf.operating.Inflow.49',
        "返售业务净增加额": 'cf.operating.Inflow.41',
        "其他债券投资净增加额": 'cf.operating.Outflow.41',
        "融出资金净增加额": 'cf.operating.Outflow.45',
        "回购业务资金净减少额": 'cf.operating.Outflow.25',
        "其他权益工具净增加额": 'cf.operating.Outflow.43',
    },
    # China Railway Rolling Stock classifies the subsidiary minority-interest
    # acquisition payment within financing outflows in these annual reports.
    "868e9605b06b975572af4661da816a0b": {
        "购买子公司少数股东权益支付的现金": 'cf.financing.Outflow.05',
    },
    "f3780df764a49249639762e9f86ab9c0": {
        "购买子公司少数股东权益支付的现金": 'cf.financing.Outflow.05',
        "同一控制下收购子公司支付的现金": 'cf.financing.Outflow.05',
    },
    # China Railway Rolling Stock 2018 statements separately disclose
    # subsidiary minority-interest purchase payments within financing outflows.
    "ab184eda0c6f6ef4e2379c81fdaa17d5": {
        "购买子公司少数股东权益支付的现金": 'cf.financing.Outflow.05',
    },
    "e9d5799e4d801e8715e1b7d30bc26aca": {
        "购买子公司少数股东权益支付的现金": 'cf.financing.Outflow.05',
        "同一控制下收购子公司": 'cf.financing.Outflow.05',
    },
    # China Railway Rolling Stock 2019 H1 separately reports a purchase of
    # subsidiary non-controlling interests within financing outflows.
    "316f0cb0630d434f65e96b6a285e0d3b": {
        "购买子公司少数股东权益支付的现金": 'cf.financing.Outflow.16',
    },
    # The 2019 Q1 PDF places this positive loan movement in operating inflows,
    # despite the caption saying "net increase". Preserve the row and classify
    # it by its reported cash-inflow section as customer-loan cash received.
    "e9a18038b660f40e14f65d1a9a404831": {
        "客户贷款及垫款净增加额": 'cf.operating.Inflow.27',
    },
    # ICBC 2025 Q3: aggregate separately disclosed deposits into the chart's
    # combined bank-deposit item; classify the paired reserve/trading-asset
    # outflows and detailed construction/debt-interest/dividend rows by section.
    "2244f5d22959a543d08692e503bdb4fc": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.03',
        "存放同业及其他金融机构款项净额": 'cf.operating.Inflow.29',
        "存放中央银行款项净额": 'cf.operating.Inflow.29',
        "存放中央银行款项净额(经营活动现金流出)": 'cf.operating.Outflow.05',
        "以公允价值计量且其变动计入当期损益的金融资产净额(经营活动现金流出)": 'cf.operating.Outflow.27',
        "投资支付的现金": 'cf.investing.Outflow.03',
        "投资联营及合营企业所支付的现金": 'cf.investing.Outflow.03',
        "购建固定资产、无形资产和其他长期资产支付的现金": 'cf.investing.Outflow.01',
        "增加在建工程所支付的现金": 'cf.investing.Outflow.01',
        "支付债务证券利息": 'cf.financing.Outflow.03',
        "支付给其他权益工具持有者的股利或利息": 'cf.financing.Outflow.03',
        "支付给少数股东的股利": 'cf.financing.Outflow.03',
    },
    # ICBC 2025 Q1 separates deposit receipts, reserve deposits and trading
    # financial-asset outflows, and presents certificates of deposit in the
    # operating outflow subtotal. Map by the printed section and aggregate
    # the separately reported pieces only where the chart has a combined item.
    "339b1e2903dab478cd89dc84e69b6126": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.03',
        "存放中央银行款项净额": 'cf.operating.Outflow.05',
        "存款证净额": 'cf.operating.Outflow.21',
        "以公允价值计量且其变动计入当期损益的金融资产净额": 'cf.operating.Outflow.27',
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "支付债务证券利息": 'cf.financing.Outflow.03',
        "支付给其他权益工具持有者的股利或利息": 'cf.financing.Outflow.03',
        "支付给少数股东的股利": 'cf.financing.Outflow.03',
    },
    # ICBC 2025 H1 separately presents customer and interbank deposits,
    # trading-asset movements under operating outflows, and construction-in-
    # progress spending alongside fixed-asset acquisition. Preserve and
    # aggregate only those source-verified components into their chart items.
    "23ca8b0f223600a89f1908195e029986": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.03',
        "以公允价值计量且其变动计入当期损益的金融资产净额": 'cf.operating.Outflow.27',
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
    },
    # ICBC 2024 annual statement separately reports customer and interbank
    # deposit inflows, reserve deposit decreases, trading-asset outflows,
    # and construction-in-progress spending. Aggregate the equivalent rows
    # while using section context for the repeated financial-liability label.
    "7f03343ca3efe71dc5e8a43dd29ed0b0": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.03',
        "存放同业及其他金融机构款项净额": 'cf.operating.Inflow.29',
        "存放中央银行款项净额": 'cf.operating.Inflow.29',
        "以公允价值计量且其变动计入当期损益的金融资产净额": 'cf.operating.Outflow.27',
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "增加在建工程所支付的现金": 'cf.investing.Outflow.01',
    },
    # ICBC 2024 H1 separates deposit, reserve and certificate movements
    # across operating inflows/outflows; it also presents trading-asset and
    # construction-in-progress outflows plus dividend details separately.
    "1dc200f30e090a018619fb0c03157edb": {
        "客户存款净额": 'cf.operating.Inflow.03',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.03',
        "存放同业及其他金融机构款项净额": 'cf.operating.Inflow.29',
        "以公允价值计量且其变动计入当期损益的金融资产净额": 'cf.operating.Outflow.27',
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "支付债务证券利息": 'cf.financing.Outflow.03',
        "支付给其他权益工具持有者的股利或利息": 'cf.financing.Outflow.03',
        "支付给少数股东的股利": 'cf.financing.Outflow.03',
    },
    # ICBC 2024 Q3/2023 Q3 use expanded wording for construction-in-progress
    # payments. These are included in the fixed-asset acquisition subtotal.
    "00d06c439d8eba1313214bf8a73a8b7d": {
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.39',
        "存放同业及其他金融机构款项净额": 'cf.operating.Inflow.29',
        "存放中央银行款项净额": 'cf.operating.Inflow.29',
    },
    "d278b3a3cf31ad41f9e1e8e12e24c25c": {
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "同业及其他金融机构存放款项净额(经营流出)": 'cf.operating.Outflow.21',
        "以公允价值计量且其变动计入当期损益的金融资产净额(经营流入)": 'cf.operating.Inflow.34',
        "存放中央银行款项净额": 'cf.operating.Outflow.05',
    },
    "3a572f178a1796103c316817dd5240d5": {
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "同业及其他金融机构存放款项净额": 'cf.operating.Inflow.39',
        "存放中央银行款项净额": 'cf.operating.Outflow.05',
        "经营活动产生的现金流量净额(附注四、44)": 'cf.operating',
        "年末现金及现金等价物余额(附注四、43)": 'cf.EndingCashEquivalents',
    },
    "f6c8521d7431f387de79df7185f8720f": {
        "增加在建工程支付的现金": 'cf.investing.Outflow.01',
        "同业及其他金融机构存放款项净额": 'cf.operating.Outflow.21',
    },
}

# China New Industries' 2025 annual-report PDF text layer substitutes the
# character "三" for opening parentheses in several income-statement captions.
# Resolve only those exact source captions; the stored Markdown remains intact.
SOURCE_INCOME_ROWS = {
    "7c0752d4dc82f2a1e8de83e836fabfd3": {"母公司股东的综合收益": 'is.TCI.01'},
    "0b3d644adb631dd54a6a451ffa229c1c": {"母公司股东的综合收益": 'is.TCI.01'},
    "7c0752d4dc82f2a1e8de83e836fabfd3": {"母公司股东的综合收益": 'is.TCI.01'},
    # Sinopec 2023 H1 uses the abbreviated parent comprehensive-income label.
    "64baee9cf803b80d202613931e3b7656": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Sinopec 2016 annual report abbreviates the parent comprehensive-income label.
    "7aaf8634253a41f636bde490915fbf13": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Sinopec 2017 H1 uses the abbreviated parent comprehensive-income label.
    "59399c4fbd4e02c4a468b814a8ab807f": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Guolian Securities 2024 annual report presents营业成本 as an aggregate
    # expense parent. Map it to the parent item so its separately disclosed
    # expense components are not double-counted in operating profit.
    "94aade2f4d6ec33419aaf9e934f72c82": {
        "营业成本": 'is.TotalCosts',
    },
    # Sinopec 2017 annual report uses the abbreviated parent comprehensive-income label.
    "13b23a5c80761069fd196c5debee81da": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Sinopec 2019 H1 uses the short parent comprehensive-income attribution label.
    "07070c91201103d7f55eac109da025ad": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Sinopec 2019 annual report uses the short parent comprehensive-income label.
    "a23f9bcd8b0de0cc10656152b9eca0ce": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Sinopec 2018 annual report uses a shortened parent comprehensive-income label.
    "e260c26fb81ef16d4d4de29886bfdf09": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Sinopec 2018 H1 uses the same shortened parent comprehensive-income label.
    "608a2af178df40756711ba3cd4a8770a": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Sinopec 2022 H1 abbreviates the parent comprehensive-income attribution.
    "8eadcde71aa4f8f7354d94a0316cf9f7": {
        "母公司股东的净利润": 'is.NetProfit.02.01',
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # ICBC Q1 2023 prints minority and parent attribution rows beneath
    # separate net-profit and comprehensive-income headings.
    "15a9e5f0ec1085002db5cc0c251c9d70": {
        "净利润归属于：母公司股东": 'is.NetProfit.02.01',
        "净利润归属于：少数股东": 'is.NetProfit.02.03',
        "本期综合收益总额归属于：母公司股东": 'is.TCI.01',
        "本期综合收益总额归属于：少数股东": 'is.TCI.03',
    },
    # ICBC reports the residual OCI amounts in the corresponding "other"
    # subsections; preserve them as the existing OCI detail items.
    "d278b3a3cf31ad41f9e1e8e12e24c25c": {
        "其他(不可重分类)": 'is.OCI.ParentOwners.01.99',
        "其他(可重分类)": 'is.OCI.ParentOwners.03.99',
    },
    "f6c8521d7431f387de79df7185f8720f": {
        "其他(不可重分类)": 'is.OCI.ParentOwners.01.99',
        "其他(可重分类)": 'is.OCI.ParentOwners.03.99',
    },
    "3a572f178a1796103c316817dd5240d5": {
        "本年综合收益总额归属于：少数股东": 'is.TCI.03',
    },
    # CITIC Securities 2022 H1 shows the associate and joint-venture return
    # as a detail beneath total investment income. Retain it as the chart's
    # existing investment-income detail item.
    "a7ec8f36b50d490c7bc693e57bcc5386": {
        "对联营及合营公司的投资收益": 'is.TotalRevenue.11.01',
    },
    # Sinopec's 2020 annual report lists comprehensive-income ownership rows
    # beneath a separate "归属于：" heading.
    "d327f2a3123012ff905c38a9858e8b46": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Sinopec 2020 H1 captions use loss/profit wording variants for standard
    # income-statement items; map these exact source labels to existing items.
    "a9c5681027c8013b66700cc552647ee4": {
        "所得税(利得)/费用": 'is.55',
        "净(亏损)/利润": 'is.NetProfit',
        "持续经营净(亏损)/利润": 'is.NetProfit.01.01',
        "母公司股东的净(亏损)/利润": 'is.NetProfit.02.01',
        "综合(损失)/收益总额": 'is.TCI',
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # Sinopec 2022 annual report prints ownership-level comprehensive income
    # under shorter labels than the chart; retain the reported amounts under
    # the corresponding comprehensive-income items.
    "8fb1af89a92c5f13afcdd7c22b8df915": {
        "母公司股东的综合收益": 'is.TCI.01',
        "少数股东的综合收益": 'is.TCI.03',
    },
    # Sinopec 2025 H1 prints the comprehensive-income ownership rows below a
    # separate "归属于：" heading, so the owner captions stand alone.
    "bc91aadb28cdd5aca635e7590ff4ee12": {
        "母公司股东的综合收益": 'is.TCI.01',
        "少数股东的综合收益": 'is.TCI.03',
    },
    # Sinopec 2024 annual report shortens the parent-attributable comprehensive
    # income caption; it is the existing parent comprehensive-income item.
    "8fa12aa6f7a32f680ce65b89bd637df4": {
        "母公司股东的综合收益": 'is.TCI.01',
    },
    # CRRC 2025 H1 prefixes the two OCI subsection labels with plain Arabic
    # numerals; map those section totals to their existing chart items.
    "f3d20a8151e3e8861ad15c7a2676cd77": {
        "1不能重分类进损益的其他综合收益": 'is.OCI.ParentOwners.01',
        "2将重分类进损益的其他综合收益": 'is.OCI.ParentOwners.03',
    },
    # CITIC Securities 2018 Q3 discloses brokerage, investment-banking, and
    # asset-management net fee income with shorter captions than the chart.
    "0f278d59c0c01ec5dc78bd7313591fe7": {
        "经纪业务净收入": 'is.TotalRevenue.07.05',
        "投资银行业务净收入": 'is.TotalRevenue.07.06',
        "资产管理业务净收入": 'is.TotalRevenue.07.07',
    },
    # Conch Cement 2017 uses an impairment-loss caption with its reversal sign
    # convention and a variant of the equity-method OCI caption. Resolve both
    # to their existing income-statement items without changing source labels.
    "4b07102583eeac174515e0c0d0dc8869": {
        "资产减值损失(转回以“－”号填列)": 'is.TotalCosts.27',
        "权益法下在被投资单位以后将重分类进损益的其他综合收益中享受的份额": 'is.OCI.ParentOwners.03.01',
    },
    # China Shenhua 2017 annual report uses the older combined "(损失)收益"
    # captions for OCI attribution and its reclassifiable subsection. Map the
    # source's four OCI rows to their existing chart items without altering
    # the separately reported amounts or ownership split.
    "2fb7e4bcb792a67062e306dfd482786f": {
        "权益法下在被投资单位以后将重分类进损益的其他综合(损失)收益中享有的份额": 'is.OCI.ParentOwners.03.01',
        "归属于少数股东的其他综合(损失)收益的税后净额": 'is.OCI.MinorityInterests',
        "归属于母公司所有者的其他综合(损失)收益的税后净额": 'is.OCI.ParentOwners',
        "以后将重分类进损益的其他综合(损失)收益": 'is.OCI.ParentOwners.03',
    },
    # China Shenhua 2016 annual report labels the non-reclassifiable OCI
    # subtotal as a loss heading; retain the amounts and map the subsection to
    # its non-reclassifiable OCI group.
    "99b5234b88948d9eaef13a368cdbf6df": {
        "以后不能重分类进损益的其他综合损失": 'is.OCI.ParentOwners.01',
    },
    # SF Holding 2019 annual report uses full-width slash captions that do not
    # match the standard chart labels after normalization. Preserve each source
    # caption and map it only for this report.
    "f90f3f9b172350d0806aab2c8d6e1150": {
        "财务(费用)/收入": 'is.TotalCosts.25',
        "公允价值变动收益/": 'is.FairValueChangeGains',
        "营业利润/": 'is.51',
    },
    # China Shenhua 2023 interim labels the income-statement line as
    # impairment loss/reversal; map this report's exact caption to the
    # existing credit-impairment item while retaining the source wording.
    "4eee20a8172ce9d360141c3ab1a485a2": {
        "信用减值损失(转回以“-”号填列)": 'is.CreditImpairmentLosses',
    },
    # China Life 2024 insurer OCI rows map to the specific reclassifiable
    # debt-investment components; keep their original source labels in exports.
    "a46ca96e6e0d9da29bb63307a1d502bc": {
        "减：前期计入其他综合收益当期转入损益的净额": 'is.OCI.ParentOwners.03.05',
        "前期计入其他综合收益当期转入损益的净额": 'is.OCI.ParentOwners.03.05',
        "其他债权投资信用损失准备": 'is.OCI.ParentOwners.03.07',
    },
    "de6c601a996aa46079fb9deb8596c572": {
        "减：前期计入其他综合收益当期转入损益的净额": 'is.OCI.ParentOwners.03.05',
        "前期计入其他综合收益当期转入损益的净额": 'is.OCI.ParentOwners.03.05',
        "其他债权投资信用损失准备": 'is.OCI.ParentOwners.03.07',
    },
    "bc1f07a260e88050a555931b2f3bd621": {
        "减：前期计入其他综合收益当期转入损益的净额": 'is.OCI.ParentOwners.03.05',
        "前期计入其他综合收益当期转入损益的净额": 'is.OCI.ParentOwners.03.05',
        "其他债权投资信用损失准备": 'is.OCI.ParentOwners.03.07',
    },
    "9431cab1e1cc5c35c4a36fd6fff2200f": {"所得税费用": 'is.55'},
    "af7af8d2a0d8daca4d94492ab5b0e348": {"所得税": 'is.55'},
    "75139aabfb4003a16eb6a08f619a9ab6": {"所得税": 'is.55'},
    "a91abdfb50609f4a72b0448352d23d7b": {
        "所得税": 'is.55',
        "债权投资终止确认产生的损益": 'is.TotalRevenue.11.03',
    },
    "6b078f775e0653f85ba7733a7014821e": {"所得税": 'is.55'},
    "3a7aed6956e0caed348a0c0aaea81fff": {"所得税": 'is.55'},
    "b8bc6ba7d90573cd14f8988b7f0d6db5": {"所得税": 'is.55'},
    "46bfc8f840c81b94542922e5b3f4f3b6": {"所得税": 'is.55'},
    "d7e2bec26009576a9cb3e9d0349a8970": {"所得税": 'is.55'},
    # Ping An's 2017 statement presents income tax as a separate loss-side row.
    "25adfef7f624057fb755889a67f86ac2": {
        "所得税": 'is.55',
    },
    "32122b26f5bcde29ca6cb161af08eb95": {
        "所得税": 'is.55',
    },
    "8a1a6132c56308e3f42e07288f290b20": {
        "所得税": 'is.55',
    },
    "fb302691645f5bc03f7d8feebab45cb3": {
        "所得税": 'is.55',
    },
    "5472dc792394bcc760e8d48020e87c6e": {
        "所得税": 'is.55',
    },
    "4283272c9f516dc260f967cf9f12efcd": {
        "所得税": 'is.55',
        "以摊余成本计量的金融资产终止确认产生的(损失)/收益": 'is.TotalRevenue.11.03',
        "以公允价值计量且其变动计入其他综合收益的债务工具公允价值变动": 'is.OCI.ParentOwners.03.03',
        "以公允价值计量且其变动计入其他综合收益的债务工具信用损失准备": 'is.OCI.ParentOwners.03.07',
    },
    "81eb477336b6d18972c3ebd6be09758e": {
        "所得税": 'is.55',
        "以摊余成本计量的金融资产终止确认产生的损失": 'is.TotalRevenue.11.03',
        "债务工具公允价值变动": 'is.OCI.ParentOwners.03.03',
        "债务工具信用损失准备": 'is.OCI.ParentOwners.03.07',
        "影子会计调整(将重分类进损益)": 'is.OCI.ParentOwners.03.25',
        "影子会计调整(不能重分类进损益)": 'is.OCI.ParentOwners.01.11',
    },
    "ae396d3d1197c7e4d72c89c49921e36a": {
        "所得税": 'is.55',
        "债务工具公允价值变动": 'is.OCI.ParentOwners.03.03',
        "债务工具信用减值准备": 'is.OCI.ParentOwners.03.07',
        "其他综合收益中享有的份额": 'is.OCI.ParentOwners.03.01',
        "权益工具公允价值变动": 'is.OCI.ParentOwners.01.05',
        "以公允价值计量且其变动计入其他综合收益的权益工具公允价值变动": 'is.OCI.ParentOwners.01.05',
        "影子会计调整(将重分类进损益)": 'is.OCI.ParentOwners.03.25',
        "影子会计调整(不能重分类进损益)": 'is.OCI.ParentOwners.01.11',
    },
    "5e35e38302b85f17ca3a9db0277ec564": {
        "所得税": 'is.55',
        "权益法下在被投资单位以后将重分类进损益的其他综合收益中享有的份额": 'is.OCI.ParentOwners.03.01',
        "以公允价值计量且其变动计入其他综合收益的债务工具的公允价值变动": 'is.OCI.ParentOwners.03.03',
        "可供出售金融资产变动": 'is.OCI.ParentOwners.03.23',
        "影子会计调整(将重分类进损益)": 'is.OCI.ParentOwners.03.25',
        "以公允价值计量且其变动计入其他综合收益的权益工具的公允价值变动": 'is.OCI.ParentOwners.01.05',
        "影子会计调整(不能重分类进损益)": 'is.OCI.ParentOwners.01.11',
    },
    "38c6f0bc56cd5f9193a4e3aee43c109e": {
        "所得税": 'is.55',
    },
    "c68f6bb2df03fe97f755140de007d56a": {
        "所得税": 'is.55',
        "收益/": 'is.TotalRevenue.11.03',
        "以公允价值计量且其变动计入其他综合收益的债务工具公允价值变动": 'is.OCI.ParentOwners.03.03',
        "以公允价值计量且其变动计入其他综合收益的债务工具信用损失准备": 'is.OCI.ParentOwners.03.07',
    },
    "5ee42414804ed0fc723d71b8d7794678": {
        "所得税": 'is.55',
    },
    # Ping An 2016 reports income tax separately and presents the shadow-
    # accounting adjustment within reclassifiable OCI.
    "c2cec08565f4f592e650949a71dd9f0c": {
        "退保金": 'is.TotalCosts.07',
        "所得税": 'is.55',
        "可供出售金融资产变动": 'is.OCI.ParentOwners.03.03',
        "影子会计调整": 'is.OCI.ParentOwners.03.25',
    },
    # Ping An 2018 has loss-side revenue captions and OCI rows whose
    # source hierarchy identifies the appropriate chart item.
    "bbe3abfde36c1f098c58ab22becfd663": {
        "汇兑损失": 'is.TotalRevenue.17',
        "资产处置损失": 'is.TotalRevenue.21',
        "所得税": 'is.55',
        "2018年度三、营业利润": 'is.51',
        "其他债权投资公允价值变动": 'is.OCI.ParentOwners.03.03',
        "可供出售金融资产变动": 'is.OCI.ParentOwners.03.23',
        "影子会计调整(将重分类进损益)": 'is.OCI.ParentOwners.03.25',
        "影子会计调整(不能重分类进损益)": 'is.OCI.ParentOwners.01.11',
        "其他权益工具投资公允价值变动": 'is.OCI.ParentOwners.01.05',
    },
    # Ping An's 2020 statement has explicit insurance and OCI captions which
    # need exact source-specific chart assignments.
    "0d01e862ae857acbc9cbb38217e9f07e": {
        "退保金": 'is.TotalCosts.07',
        "所得税": 'is.55',
        "以公允价值计量且其变动计入其他综合收益的债务工具公允价值变动": 'is.OCI.ParentOwners.03.03',
        "影子会计调整(将重分类进损益)": 'is.OCI.ParentOwners.03.25',
        "其他": 'is.OCI.ParentOwners.03.99',
        "影子会计调整(不能重分类进损益)": 'is.OCI.ParentOwners.01.11',
        "其他权益工具投资公允价值变动": 'is.OCI.ParentOwners.01.05',
    },
    # Ping An 2021 labels shadow-accounting OCI adjustments under the
    # reclassifiable/non-reclassifiable headings. Treat each as the
    # corresponding insurance-contract finance-change category within that OCI subsection.
    "4397eefe6134bc688c3dc4eda6580d57": {
        "营业收入合计": 'is.TotalRevenue',
        "影子会计调整(将重分类进损益)": 'is.OCI.ParentOwners.03.25',
        "影子会计调整(不能重分类进损益)": 'is.OCI.ParentOwners.01.11',
    },
    # This securities company's statement reports gross revenue and expense
    # subtotals, while the line captions "营业收入" / "营业成本" are broader
    # totals than the standard industrial chart's corresponding leaf items.
    # Assign the aggregate revenue/cost captions and source-specific bank-style
    # revenue details to the source's hierarchy.
    "1d4f40c8caee1052a5c4bf95ccbdeef5": {
        "营业收入": 'is.TotalRevenue',
        "手续费及佣金净收入": 'is.TotalRevenue.07',
        "投资收益": 'is.TotalRevenue.11',
        "其他收益": 'is.TotalRevenue.13',
        "公允价值变动收益": 'is.TotalRevenue.15',
        "汇兑收益": 'is.TotalRevenue.17',
        "其他业务收入": 'is.TotalRevenue.19',
        "资产处置收益": 'is.TotalRevenue.21',
        "营业成本": 'is.TotalCosts',
        "税金及附加": 'is.TotalCosts.17',
        "业务及管理费": 'is.TotalCosts.18',
        "其他业务成本": 'is.TotalCosts.01',
        "营业利润": 'is.51',
        "信用减值损失(收益以“-”号填列)": 'is.TotalCosts.29',
    },
    "cb1db7f59a57e3f6390f137cd2a4701c": {
        "投资收益三损失以“－”号填列": 'is.InvestmentIncome',
        "汇兑收益三损失以“-”号填列": 'is.ExchangeGains',
        "净敞口套期收益三损失以“－”号填列": 'is.NetExposureHedgingGains',
        "公允价值变动收益三损失以“－”号填列": 'is.FairValueChangeGains',
        "信用减值损失三损失以“-”号填列": 'is.CreditImpairmentLosses',
        "资产减值损失三损失以“-”号填列": 'is.AssetImpairmentLosses',
        "资产处置收益三损失以“-”号填列": 'is.AssetDisposalGains',
        "营业利润三亏损以“－”号填列": 'is.51',
        "利润总额三亏损总额以“－”号填列": 'is.54',
        "净利润三净亏损以“－”号填列": 'is.NetProfit',
        "持续经营净利润三净亏损以“－”号填列": 'is.NetProfit.01.01',
        "终止经营净利润三净亏损以“－”号填列": 'is.NetProfit.01.03',
        "三一不能重分类进损益的其他综合收益": 'is.OCI.ParentOwners.01',
        "三二将重分类进损益的其他综合收益": 'is.OCI.ParentOwners.03',
        "三一基本每股收益": 'is.EPS.Basic',
        "三二稀释每股收益": 'is.EPS.Diluted',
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
        "同一控制下企业合并中被合并方在合并前实现的净(损失)/利润",
    },
    # These pre-merger profit/loss rows are supplementary detail already
    # included in consolidated net profit; retain them in the statement.
    "7c0752d4dc82f2a1e8de83e836fabfd3": {
        "同一控制下企业合并中被合并方在合并前实现的净(损失)/利润",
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
        "同一控制下企业合并中被合并方在合并前实现的净(亏损)/利润",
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
