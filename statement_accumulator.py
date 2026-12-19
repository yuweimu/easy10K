"""Statement amount accumulation, duplicate policies, and presentation signs."""

import re
from decimal import Decimal
from line_item_chart import CASH_RECEIPT_PATTERNS
from statement_report_rules import SOURCE_CASH_FLOW_ROWS, SOURCE_INCOME_SIGNS


def _resolve_duplicate_item(
        item_id, amount, label, raw, state, cash_receipt_labels,
        pdf_hash, statement, in_financing_cash_flow_section, item_name, markdown_source):
    """Resolve repeated mapped rows and report-specific amount conflicts."""
    if item_id not in state.amounts or state.amounts[item_id] is None:
        return False
    if (pdf_hash == "0d01e862ae857acbc9cbb38217e9f07e"
            and item_id == 'is.OCI.ParentOwners.WillClassify.Other'
            and label in {"影子会计调整(将重分类进损益)", "其他"}
            and all(previous in {"影子会计调整(将重分类进损益)", "其他"}
                    for previous in state.labels.get(item_id, "").split("、"))):
        state.amounts[item_id] += amount
        state.labels[item_id] = f"{state.labels[item_id]}、{label}"
        state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
        return True
    if item_id == 'cf.investing.Outflow.DevelopmentExpenditure' and amount is not None:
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
            return True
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
        if (item_id == 'cf.financing.Outflow.03'
                and in_financing_cash_flow_section
                and label != state.labels.get(item_id)
                and (re.search(dividend_payment_pattern, label)
                     or re.search(dividend_payment_pattern,
                                  state.labels.get(item_id, "")))):
            # Some reports split the 83.02.03 total across the
            # standard aggregate row and a separately captioned
            # shareholder-dividend payment row.
            state.amounts[item_id] += amount
            state.labels[item_id] = f"{state.labels[item_id]}、{label}"
            state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
            return True
        # Reports may show the same cash-flow receipt/payment under
        # two labels, with one presentation explicitly zero. Keep
        # the reported non-zero amount instead of treating zero as
        # a conflicting duplicate.
        if (pdf_hash == "e9a18038b660f40e14f65d1a9a404831"
                and item_id == 'cf.operating.Inflow.LoansAndAdvances' and amount == 0):
            return True
        if (pdf_hash == "e9a18038b660f40e14f65d1a9a404831"
                and item_id == 'cf.operating.Inflow.LoansAndAdvances' and state.amounts[item_id] == 0):
            state.amounts[item_id], state.labels[item_id] = amount, label
            state.original_names[item_id] = raw
            state.markdown_sources[item_id] = markdown_source
            return True
        # A dash/blank duplicate presentation is zero, not a competing
        # amount. Ignore it if the same mapped item already has value.
        if (pdf_hash in {
                "00d06c439d8eba1313214bf8a73a8b7d",
                "3a572f178a1796103c316817dd5240d5",
                "d278b3a3cf31ad41f9e1e8e12e24c25c",
                "f6c8521d7431f387de79df7185f8720f",
        } and amount == 0 and state.amounts[item_id] != 0):
            return True
        if (pdf_hash in {
                "00d06c439d8eba1313214bf8a73a8b7d",
                "3a572f178a1796103c316817dd5240d5",
                "d278b3a3cf31ad41f9e1e8e12e24c25c",
                "f6c8521d7431f387de79df7185f8720f",
        } and state.amounts[item_id] == 0 and amount != 0):
            state.amounts[item_id], state.labels[item_id] = amount, label
            state.original_names[item_id] = raw
            state.markdown_sources[item_id] = markdown_source
            return True
        if (pdf_hash == "e9d5799e4d801e8715e1b7d30bc26aca"
                and item_id == 'bs.Asset.Current.07' and amount == 0):
            # The comparative fair-value category is shown as a dash
            # beside the current-year trading-financial-assets row.
            return True
        if item_id in ('cf.investing.Inflow.07', 'cf.investing.Outflow.SubsidiariesAcquisition', 'cf.financing.Inflow.ShareIssuanceProceeds') and amount == 0:
            return True
        if item_id in ('cf.investing.Inflow.07', 'cf.investing.Outflow.SubsidiariesAcquisition', 'cf.financing.Inflow.ShareIssuanceProceeds') and state.amounts[item_id] == 0:
            state.amounts[item_id], state.labels[item_id] = amount, label
            state.original_names[item_id] = raw
            state.markdown_sources[item_id] = markdown_source
            if item_id in cash_receipt_labels:
                cash_receipt_labels[item_id] = {label}
            return True
        if separate_receipt:
            state.amounts[item_id] += amount
            state.labels[item_id] = f"{state.labels[item_id]}、{label}"
            state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
            cash_receipt_labels[item_id].add(label)
            return True
        if item_id == 'is.OCI.ParentOwners.NotClassify.EquityFairValueChanges' and amount == 0:
            # This OCI component can appear twice in a report, with
            # one row serving as a zero placeholder. Keep its value.
            return True
        if item_id == 'is.OCI.ParentOwners.NotClassify.EquityFairValueChanges' and state.amounts[item_id] == 0:
            state.amounts[item_id], state.labels[item_id] = amount, label
            state.original_names[item_id] = raw
            state.markdown_sources[item_id] = markdown_source
            return True
        if (pdf_hash == "721cf2bf3ebc5dbff53650dd00b98e48"
                and item_id == 'cf.investing.Outflow.LongTermAssetsPurchase' and "在建工程" in label):
            # ICBC separately reports construction-in-progress spend
            # alongside its fixed-asset construction payments.
            state.amounts[item_id] += amount
            state.labels[item_id] = f"{state.labels[item_id]}、{label}"
            state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
            return True
        if (pdf_hash == "37a853a5c9a2ba57c52ec7b005cc2640"
                and item_id == 'cf.investing.Outflow.SubsidiariesAcquisition'
                and label != state.labels.get(item_id)):
            # SAIC 2016 reports acquisition and disposal as separate
            # subsidiary cash-payment details under combined item 82.02.07.
            state.amounts[item_id] += amount
            state.labels[item_id] = f"{state.labels[item_id]}、{label}"
            state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
            return True
        if (pdf_hash == "25adfef7f624057fb755889a67f86ac2"
                and item_id == 'cf.investing.Outflow.SubsidiariesAcquisition'
                and label != state.labels.get(item_id)):
            state.amounts[item_id] += amount
            state.labels[item_id] = f"{state.labels[item_id]}、{label}"
            state.original_names[item_id] = f"{state.original_names.get(item_id, raw)}、{raw}"
            return True
        aggregate_rows = {
            'cf.financing.Outflow.10': {
                "偿还债券支付的现金",
                "偿还超短期融资券支付的现金",
                "偿还债券和超短期融资券支付的现金",
            },
            'cf.investing.Outflow.DepositsAndOtherPayments': {
                "存放于金融机构的定期存款",
                "存放于金融机构的限制用途资金",
                "存放于金融机构的限制用途资金的净额",
                "三个月以上到期的未做抵押/质押且未被限制使用的定期存款的增加",
                "支付其他与投资活动有关的现金",
                "支付的其他与投资活动有关的现金",
            },
            'cf.investing.Outflow.SubsidiariesAcquisition': {
                "取得子公司及其他营业单位支付的现金净额",
                "处置子公司及其他业务单位支付的现金净额",
                "处置子公司支付的现金净额",
                "取得子公司支付的现金净额",
                "购买子公司及其他经营单位支付的现金净额",
            },
            'cf.investing.Outflow.LongTermAssetsPurchase': {
                "购建固定资产、无形资产和其他长期资产支付的现金",
                "增加在建工程支付的现金",
                "增加在建工程所支付的现金",
            },
            'cf.operating.Outflow.CentralBankInterbankDeposits': {
                "存放同业及其他金融机构款项净额",
                "存放中央银行款项净额",
            },
            'cf.investing.Inflow.09': {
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
            if item_id == 'cf.financing.Inflow.03' and pdf_hash in {
                "f8aa8b1a647dd27c38f2498789492a09",
                "37d982f91ab164a2c4594246a0a80cac",
                "84b7db5e17b151dc3b1ac406fb4ecf32",
            }:
                allowed_aggregate_labels.add("取得借款收到的现金")
            if (item_id == 'cf.investing.Outflow.InvestmentPayments'
                    and pdf_hash == "8809746b5de3116440da40406b1ff3b4"):
                allowed_aggregate_labels.add("投资支付的现金")
            if (item_id == 'cf.investing.Outflow.InvestmentPayments'
                    and pdf_hash == "fe85f1f53e362305035ac397a7065c35"):
                allowed_aggregate_labels.add("投资支付的现金")
            if (item_id == 'cf.financing.Outflow.05'
                    and pdf_hash == "8b1992fc42da8606389e4ba0b9f65eed"):
                allowed_aggregate_labels.add("支付其他与筹资活动有关的现金")
            if (item_id == 'cf.financing.Outflow.05' and pdf_hash in {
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
            and item_id == 'cf.investing.Outflow.LongTermAssetsPurchase'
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
            return True
        state.issues.append(f"Conflicting amounts for item {item_id}({item_name}): {state.amounts[item_id]} and {amount}")
    return True


class StatementAccumulator:
    """Store statement rows, applying duplicate, aggregation, and sign policies."""

    def __init__(self, state, statement_type, *, pdf_hash=None, chart=None):
        self.state = state
        self.statement_type = statement_type
        self.pdf_hash = pdf_hash
        self.chart = chart
        self.cash_receipt_labels = {item_id: set() for item_id in CASH_RECEIPT_PATTERNS}

    def add(self, item_id, amount, label, raw, *, in_financing_cash_flow_section=False,
            markdown_source=(0, None)):
        """Return whether a new row was stored rather than handled as a duplicate."""
        item = self.chart._items_by_id.get(item_id) if self.chart is not None else None
        item_name = item.name if item is not None else label
        if _resolve_duplicate_item(
                item_id, amount, label, raw, self.state, self.cash_receipt_labels,
                self.pdf_hash, self.statement_type, in_financing_cash_flow_section, item_name,
                markdown_source):
            return False
        self.state.amounts[item_id], self.state.labels[item_id] = amount, label
        self.state.original_names[item_id] = raw
        if amount is not None:
            self.state.markdown_sources[item_id] = markdown_source
        if item_id in self.cash_receipt_labels:
            self.cash_receipt_labels[item_id] = {label}
        if item_id in {
            'is.OtherIncome', 'is.InvestmentIncome', 'is.ExchangeGains', 'is.NetExposureHedgingGains',
            'is.FairValueChangeGains', 'is.CreditImpairmentLosses', 'is.AssetImpairmentLosses',
            'is.OtherAssetImpairmentLosses', 'is.AssetDisposalGains',
        }:
            self.state.signs[item_id] = (-1 if item_id == 'is.CreditImpairmentLosses'
                                    and raw.startswith(("减：", "减:")) else
                                    1 if item_id == 'is.CreditImpairmentLosses' else
                                    1 if raw.startswith(("加：", "加:")) else
                                    -1 if raw.startswith(("减：", "减:")) else
                                    (1 if amount is not None and amount < 0 else -1)
                                    if "损失" in label and "损失以" not in raw else 1)
            source_sign = SOURCE_INCOME_SIGNS.get(self.pdf_hash, {}).get(label)
            if source_sign is not None:
                self.state.signs[item_id] = source_sign
            # China MCC's 2025 annual statement presents this row under "加"
            # and reports a positive amount; the word "损失" alone must not
            # invert it as it does in the generic loss-caption convention.
            if self.pdf_hash == "635503961b0f75f62791b281e71bda54" and label == "投资损失":
                self.state.signs[item_id] = 1
            # A mixed gain/loss caption reports the direction in the amount
            # itself (positive for gain, negative for loss), unlike a pure
            # "损失" caption whose sign is presentation-dependent.
            if item_id == 'is.FairValueChangeGains' and label == "公允价值变动收益/损失":
                self.state.signs[item_id] = 1
        return True


BALANCE_SHEET_DUPLICATE_AMOUNT_TOLERANCE = Decimal("0.01")


class BalanceSheetAccumulator:
    """Keep balance-sheet duplicates separate from additive cash-flow rows."""

    def __init__(self, state, chart):
        self.state = state
        self.chart = chart

    def add(self, item_id, amount, label, raw, *, markdown_source=(0, None)):
        previous = self.state.amounts.get(item_id)
        if previous is not None:
            if item_id in ('bs.Asset.Current.07', 'bs.Asset.NonCurrent.OtherNoncurrentFinancialAssets'):
                # Legacy asset captions may repeat a populated row with a zero placeholder.
                if amount == 0 and previous != 0:
                    return False
                if previous == 0 and amount not in (None, 0):
                    self.state.amounts[item_id] = amount
                    self.state.original_names[item_id] = raw
                    self.state.markdown_sources[item_id] = markdown_source
                    return False
            if (amount is not None
                    and abs(previous - amount) >= BALANCE_SHEET_DUPLICATE_AMOUNT_TOLERANCE):
                item_name = self.chart._items_by_id[item_id].name
                self.state.issues.append(f"Conflicting amounts for item {item_id}({item_name}): {previous} and {amount}")
            return False
        self.state.amounts[item_id] = amount
        self.state.labels[item_id] = self.chart._items_by_id[item_id].name
        self.state.original_names[item_id] = raw
        if amount is not None:
            self.state.markdown_sources[item_id] = markdown_source
        return True
