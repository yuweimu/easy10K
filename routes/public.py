# main.py
import logging
import json
import re
from random import choice
from html import escape
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel
from item_id_utils import canonical_item_id, item_id_parent, item_id_sort_key
from line_item_chart import LineItemChart
from digest_cli import is_banking_company, is_insurance_company, is_security_company
from line_item_storage import LineItemStorage
from ratio_analysis import ratio_rows
from report_sources import locate_source, render_page
from suggest.stock_suggest import SearchEngine as StockSearchEngine

router = APIRouter(tags=["public"])
logger = logging.getLogger(__name__)
PROJECT_DIR = Path(__file__).resolve().parents[1]
line_item_chart = LineItemChart()
insurance_line_item_chart = LineItemChart(PROJECT_DIR / "item-charts" / "insurance.txt",
                                         fallback=line_item_chart)
banking_line_item_chart = LineItemChart(PROJECT_DIR / "item-charts" / "banking.txt",
                                       fallback=line_item_chart)
securities_line_item_chart = LineItemChart(PROJECT_DIR / "item-charts" / "securities.txt",
                                          fallback=line_item_chart)
stock_search_engine = StockSearchEngine(
    PROJECT_DIR / "suggest" / "stock_list.txt",
    PROJECT_DIR / "suggest" / "pinyin_dict.txt",
)
VALUEPAPER_MARK = (PROJECT_DIR / "report_view" / "valuepaper.svg").read_text(encoding="utf-8").strip()
VALUEPAPER_FAVICON = "data:image/svg+xml," + quote(VALUEPAPER_MARK, safe="")
PUBLIC_STYLES = (PROJECT_DIR / "report_view" / "public.css").read_text(encoding="utf-8")
PUBLIC_SEARCH_SCRIPT = (PROJECT_DIR / "report_view" / "public-search.js").read_text(encoding="utf-8")
STATEMENT_STYLES = (PROJECT_DIR / "report_view" / "statement.css").read_text(encoding="utf-8")
HOME_STYLES = (PROJECT_DIR / "report_view" / "home.css").read_text(encoding="utf-8")
HOME_TREND_STYLES = (PROJECT_DIR / "report_view" / "home-trends.css").read_text(encoding="utf-8")
HOME_TREND_SCRIPT = (PROJECT_DIR / "report_view" / "home-trends.js").read_text(encoding="utf-8")
SOURCE_CACHE_DIR = PROJECT_DIR / "reports" / ".source-cache"
_storage_factory = LineItemStorage
_logger_provider = lambda: logger
_project_dir_provider = lambda: PROJECT_DIR
_source_cache_dir_provider = lambda: SOURCE_CACHE_DIR


def _line_item_chart_for_stock(stock_code: str) -> LineItemChart:
    if is_insurance_company(stock_code):
        return insurance_line_item_chart
    if is_banking_company(stock_code):
        return banking_line_item_chart
    if is_security_company(stock_code):
        return securities_line_item_chart
    return line_item_chart


def configure_runtime(*, storage_factory, logger_provider, project_dir_provider,
                      source_cache_dir_provider):
    """Inject application dependencies; public handlers remain easy to test in isolation."""
    global _storage_factory, _logger_provider, _project_dir_provider
    global _source_cache_dir_provider
    _storage_factory = storage_factory
    _logger_provider = logger_provider
    _project_dir_provider = project_dir_provider
    _source_cache_dir_provider = source_cache_dir_provider


def _logger():
    return _logger_provider()
PUBLIC_STATEMENTS = {
    "ratio-analysis": ("ratios", "Ratio Analysis", "财务比率分析"),
    "balance-sheet": ("balance_sheet", "Balance Sheet", "资产负债表"),
    "income-statement": ("income_statement", "Income Statement", "利润表"),
    "cash-flow": ("cash_flow_statement", "Cash Flow Statement", "现金流量表"),
    "cash-flow-statement": ("cash_flow_statement", "Cash Flow Statement", "现金流量表"),
}
PUBLIC_AMOUNT_UNITS = {"元": 1, "千元": 1_000, "万元": 10_000, "百万元": 1_000_000, "亿元": 100_000_000}
HIDDEN_BALANCE_SHEET_ITEM_IDS = {'bs.Asset.Current.08', 'bs.Asset.Current.10', 'bs.Liability.Current.08', 'bs.Liability.Current.10'}
CALCULATED_GROSS_PROFIT_ID = "is.60.00.00"
OTHER_PROFIT_LOSS_GROUP_ID = "is.60.00.01"
OTHER_PROFIT_LOSS_SOURCE_IDS = {f'is.{item_id}' for item_id in range(43, 51)} | {'is.TotalCosts.27'}

# 2. Define the structure of the data we expect (Pydantic Model)
class WordInput(BaseModel):
    """Defines the structure for the data we expect from the user."""
    word_input: str

# --- API Endpoints ---

@router.get("/stock-search")
def search_stocks(
    text: str = Query(default="", max_length=128),
    stock_type: str = Query(default="", alias="type"),
    count: int = Query(default=40, ge=1, le=500),
    recent: str = Query(default="", max_length=128),
) -> dict[str, list[dict[str, str]]]:
    """Search the checked-in stock directory, including Chinese pinyin aliases."""
    engine = stock_search_engine
    if not text.strip() and recent:
        recent_codes = tuple(
            code for code in recent.split(",")
            if re.fullmatch(r"\d{6}", code)
        )
        stocks = engine.recent(recent_codes, count)
    else:
        stock_types = tuple(sorted(set(filter(None, stock_type.split(",")))))
        stocks = engine.search(text, stock_types, count)
    return {"stocks": [stock.output() for stock in stocks]}


@router.get("/statement-equations/{stock_code}/{statement_slug}")
def get_statement_equations(
    stock_code: str,
    statement_slug: str,
    reporting_date: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$"),
    language: Literal["zh", "en"] = Query(default="zh", alias="lang"),
) -> dict[str, object]:
    """Return the exact saved digestion checks for one statement and report period."""
    if not re.fullmatch(r"\d{6}", stock_code):
        raise HTTPException(status_code=404, detail="Stock not found")
    statement_info = PUBLIC_STATEMENTS.get(statement_slug)
    if statement_info is None or statement_info[0] not in {"balance_sheet", "income_statement", "cash_flow_statement"}:
        raise HTTPException(status_code=404, detail="Statement equations not found")
    statement = statement_info[0]
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            saved = storage.get_statement_equation_report(statement, stock_code, reporting_date)
        except Exception as exc:
            _logger().warning("Unable to fetch saved statement equations", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch statement equations") from exc
    if saved is None:
        return {"statement": statement, "reporting_date": reporting_date,
                "amount_unit": None, "equations": []}

    report = saved["report"]
    source_unit = report.get("amount_unit")
    amount_unit = source_unit or ("未知单位" if language == "zh" else "Unknown unit")
    source_multiplier = PUBLIC_AMOUNT_UNITS.get(source_unit)
    display_multiplier = source_multiplier or 1

    def equation_number(value: object) -> str:
        if value is None:
            return "—"
        try:
            number = Decimal(str(value))
            if source_multiplier is not None:
                number = number * Decimal(source_multiplier)
            number /= Decimal(display_multiplier)
            return f"{number:,.2f}"
        except (InvalidOperation, ValueError):
            return str(value)

    equations = []
    for check in report.get("checks", []):
        if not isinstance(check, dict) or "amount" not in check or "children_sum" not in check:
            continue
        item_id = check.get("item_id")
        chart = _line_item_chart_for_stock(stock_code)
        item = chart._items_by_id.get(item_id)
        label = item.name if item else (f"项目 {item_id}" if language == "zh" else f"Item {item_id}")
        terms = check.get("terms")
        child_amounts = check.get("child_amounts")
        children = check.get("children", [])
        if isinstance(children, dict):
            child_amounts = children
            children = list(children)
        if not terms and isinstance(child_amounts, dict):
            coefficients = check.get("coefficients", {})
            terms = [
                {"item_id": str(child_id), "coefficient": coefficients.get(str(child_id), 1),
                 "amount": amount}
                for child_id, amount in child_amounts.items()
            ]
        if terms:
            expression_parts = []
            for term in terms:
                try:
                    term_amount = Decimal(str(term.get("amount", "0")))
                    coefficient = int(term.get("coefficient", 1))
                    effective_amount = term_amount * coefficient
                    if effective_amount == 0:
                        continue
                except (InvalidOperation, ValueError):
                    continue
                child_id = term.get("item_id")
                child = chart._items_by_id.get(child_id)
                child_label = child.name if child else str(child_id)
                sign = "-" if effective_amount < 0 else "+"
                separator = ("-" if sign == "-" else "") if not expression_parts else f" {sign} "
                coefficient_prefix = f"{abs(coefficient)} × " if abs(coefficient) != 1 else ""
                expression_parts.append(
                    f"{separator}{coefficient_prefix}{equation_number(abs(term_amount))} ({child_label})"
                )
            expression = " ".join(expression_parts) or equation_number(check.get("children_sum"))
        else:
            child_ids = children
            child_names = [
                (line_item_chart._items_by_id.get(child_id).name
                 if line_item_chart._items_by_id.get(child_id)
                 else str(child_id))
                for child_id in child_ids
            ]
            expression = (
                f"sum({', '.join(child_names)})" if child_names
                else ("小计" if language == "zh" else "subtotal")
            )
        missing_ids = check.get("missing_item_ids", [])
        if missing_ids:
            missing_label = "缺少项目" if language == "zh" else "Missing items"
            formula = f"{equation_number(check.get('amount'))} ≈ {expression} · {missing_label}: {', '.join(map(str, missing_ids))}"
        else:
            formula = f"{equation_number(check['amount'])} ≈ {expression} = {equation_number(check['children_sum'])}"
        equations.append({
            "label": label,
            "formula": formula,
            "difference": equation_number(check.get("difference")),
            "tolerance": equation_number(check.get("tolerance")),
            "passed": check.get("passed"),
        })
    return {
        "statement": statement,
        "reporting_date": reporting_date,
        "pdf_hash": saved["pdf_hash"],
        "amount_unit": amount_unit,
        "equations": equations,
    }


def _statement_content(items, dates, statement, stock_code, stock_name, language, default_amount_unit):
    latest_items: dict[tuple[str, str], dict] = {}
    for item in items:
        latest_items[(str(item["reporting_date"]), str(item["item_id"]))] = item
    if statement == "balance_sheet":
        # Older chart items bs.Asset.Current.08 and bs.Liability.Current.08 describe the same display rows
        # as bs.Asset.Current.07 and bs.Liability.Current.TradingFinancialLiabilities. Use them only when the current item is absent,
        # blank, or zero, and always hide the legacy item IDs in the response.
        for date in dates:
            for display_id, legacy_id in (('bs.Asset.Current.07', 'bs.Asset.Current.08'), ('bs.Liability.Current.TradingFinancialLiabilities', 'bs.Liability.Current.08')):
                legacy_item = latest_items.pop((date, legacy_id), None)
                if legacy_item is None:
                    continue
                current_item = latest_items.get((date, display_id))
                current_amount = current_item.get("amount") if current_item else None
                use_legacy = current_amount is None or str(current_amount).strip() == ""
                if not use_legacy:
                    try:
                        use_legacy = Decimal(str(current_amount)) == 0
                    except (InvalidOperation, TypeError, ValueError):
                        use_legacy = False
                legacy_amount = legacy_item.get("amount")
                if use_legacy and legacy_amount is not None and str(legacy_amount).strip() != "":
                    latest_items[(date, display_id)] = {**legacy_item, "item_id": display_id}
    if statement == "income_statement":
        # Older extracted reports may use is.TotalCosts.27 for the standalone asset
        # impairment line now represented by is.AssetImpairmentLosses. Normalize only when the
        # same reporting period does not already contain item 49.
        for date in dates:
            legacy_item = latest_items.pop((date, 'is.TotalCosts.27'), None)
            if legacy_item is not None and (date, 'is.AssetImpairmentLosses') not in latest_items:
                legacy_item = {**legacy_item, "item_id": 'is.AssetImpairmentLosses'}
                latest_items[(date, 'is.AssetImpairmentLosses')] = legacy_item
            elif legacy_item is not None:
                latest_items[(date, 'is.TotalCosts.27')] = legacy_item
        # Keep the classification headings and earnings-per-share group
        # visible even when extraction omitted them; these rows are display-only.
        for date in dates:
            for item_id in ('is.NetProfit.Continuity', 'is.NetProfit.Ownership', 'is.EPS'):
                latest_items[(date, item_id)] = {
                    "amount": None,
                    "item_id": item_id,
                    "reporting_date": date,
                }
            latest_items.setdefault((date, 'is.NetProfit.Continuity.DiscontinuedOperations'), {
                "amount": None,
                "item_id": 'is.NetProfit.Continuity.DiscontinuedOperations',
                "reporting_date": date,
            })
    calculated_item_labels: dict[str, str] = {}
    if statement == "income_statement":
        calculated_item_labels[CALCULATED_GROSS_PROFIT_ID] = "毛利润"
        for date in dates:
            revenue_item = latest_items.get((date, 'is.TotalRevenue.OperatingRevenue'))
            cost_item = latest_items.get((date, 'is.TotalCosts.CostOfRevenue'))
            if not revenue_item or not cost_item:
                continue
            try:
                revenue = Decimal(str(revenue_item.get("amount")))
                cost = Decimal(str(cost_item.get("amount")))
            except (InvalidOperation, TypeError, ValueError):
                continue
            latest_items[(date, CALCULATED_GROSS_PROFIT_ID)] = {
                "amount": revenue - cost,
                "item_id": CALCULATED_GROSS_PROFIT_ID,
                "reporting_date": date,
            }
    hidden_item_ids = HIDDEN_BALANCE_SHEET_ITEM_IDS if statement == "balance_sheet" else set()
    item_ids = sorted({item_id for _, item_id in latest_items if item_id not in hidden_item_ids},
                      key=item_id_sort_key)
    available_item_ids = set(item_ids)
    children_by_parent: dict[str, list[str]] = {}
    root_item_ids: list[str] = []
    for item_id in item_ids:
        parent_id = item_id_parent(item_id) or ""
        if parent_id and parent_id in available_item_ids:
            children_by_parent.setdefault(parent_id, []).append(item_id)
        else:
            root_item_ids.append(item_id)
    root_item_ids = [item_id for item_id in root_item_ids if item_id != CALCULATED_GROSS_PROFIT_ID]
    ordered_item_ids: list[str] = []
    indent_levels: dict[str, int] = {}
    has_calculated_gross_profit = any(
        (date, CALCULATED_GROSS_PROFIT_ID) in latest_items for date in dates
    )

    def append_item(item_id: str, indent_level: int) -> None:
        ordered_item_ids.append(item_id)
        indent_levels[item_id] = indent_level
        for child_id in sorted(children_by_parent.get(item_id, []), key=item_id_sort_key):
            append_item(child_id, indent_level + 1)
            if (
                statement == "income_statement"
                and item_id == 'is.TotalCosts'
                and child_id == 'is.TotalCosts.CostOfRevenue'
                and has_calculated_gross_profit
            ):
                ordered_item_ids.append(CALCULATED_GROSS_PROFIT_ID)
                indent_levels[CALCULATED_GROSS_PROFIT_ID] = indent_level + 1

    for root_id in root_item_ids:
        append_item(root_id, 0)
    other_profit_loss_group_enabled = False
    other_profit_loss_detail_ids: set[str] = set()
    if statement == "income_statement":
        source_roots = [
            item_id for item_id in ordered_item_ids
            if item_id in OTHER_PROFIT_LOSS_SOURCE_IDS
            and (item_id_parent(item_id) or "") not in OTHER_PROFIT_LOSS_SOURCE_IDS
        ]
        for source_id in source_roots:
            source_index = ordered_item_ids.index(source_id)
            source_indent = indent_levels[source_id]
            for candidate_id in ordered_item_ids[source_index:]:
                if candidate_id != source_id and indent_levels[candidate_id] <= source_indent:
                    break
                other_profit_loss_detail_ids.add(candidate_id)
        if other_profit_loss_detail_ids:
            for date in dates:
                values = []
                for source_id in source_roots:
                    value = latest_items.get((date, source_id), {}).get("amount")
                    if value is None or str(value).strip() == "":
                        continue
                    try:
                        values.append(Decimal(str(value)))
                    except (InvalidOperation, TypeError, ValueError):
                        continue
                if values:
                    latest_items[(date, OTHER_PROFIT_LOSS_GROUP_ID)] = {
                        "amount": sum(values, Decimal(0)),
                        "item_id": OTHER_PROFIT_LOSS_GROUP_ID,
                        "reporting_date": date,
                    }
            group_position = min(
                index for index, item_id in enumerate(ordered_item_ids)
                if item_id in other_profit_loss_detail_ids
            )
            details_in_order = [
                item_id for item_id in ordered_item_ids
                if item_id in other_profit_loss_detail_ids
            ]
            filtered_item_ids = [
                item_id for item_id in ordered_item_ids
                if item_id not in other_profit_loss_detail_ids
            ]
            filtered_position = sum(
                item_id not in other_profit_loss_detail_ids
                for item_id in ordered_item_ids[:group_position]
            )
            ordered_item_ids = (
                filtered_item_ids[:filtered_position]
                + [OTHER_PROFIT_LOSS_GROUP_ID]
                + details_in_order
                + filtered_item_ids[filtered_position:]
            )
            indent_levels[OTHER_PROFIT_LOSS_GROUP_ID] = 0
            for item_id in details_in_order:
                indent_levels[item_id] += 1
            calculated_item_labels[OTHER_PROFIT_LOSS_GROUP_ID] = "\u00a0加：其他非主营业务损益"
            other_profit_loss_group_enabled = True
    chart = _line_item_chart_for_stock(stock_code)
    chart_items = {item.item_id: item for item in chart._items_by_id.values()}

    def amount_text(value: object, *, per_share: bool) -> str:
        if value is None or str(value).strip() == "":
            return "—"
        try:
            number = Decimal(str(value))
            if not per_share:
                number /= Decimal(PUBLIC_AMOUNT_UNITS["百万元"])
            if number == 0:
                return "—"
            formatted = f"{number:,.4f}" if per_share else f"{number:,.2f}"
            if per_share:
                integer, _, fraction = formatted.partition(".")
                fraction = fraction.rstrip("0")
                fraction += "0" * max(0, 2 - len(fraction))
                formatted = f"{integer}.{fraction}"
            return escape(formatted)
        except (InvalidOperation, ValueError):
            return escape(str(value))

    cash_flow_label_overrides = {
        'cf.operating': "一、经营活动产生的现金流量",
        'cf.investing': "二、投资活动产生的现金流量",
        'cf.financing': "三、筹资活动产生的现金流量",
        'cf.ExchangeRateOnCashEquivalents': "四、汇率变动对现金及现金等价物的影响",
        'cf.CashEquivalentsNetIncrease': "五、现金及现金等价物净增加额",
        'cf.BeginingCashEquivalents': "\u00a0\u00a0加：期初现金及现金等价物余额",
        'cf.EndingCashEquivalents': "六、期末现金及现金等价物余额",
    }
    income_statement_label_overrides = {
        'is.TotalRevenue': "一、营业总收入",
        'is.TotalCosts': "二、营业总成本",
        'is.OperatingProfit': "三、营业利润",
        'is.NonOperatingIncome': "\u00a0加：营业外收入",
        'is.NonOperatingExpenses': "\u00a0减：营业外支出",
        'is.TotalProfit': "四、利润总额",
        'is.IncomeTaxExpense': "\u00a0减：所得税费用",
        'is.NetProfit': "五、净利润",
        'is.NetProfit.Continuity': "(一)按经营持续性分类",
        'is.NetProfit.Ownership': "(二)按所有权归属分类",
        'is.OCI': "六、其他综合收益的税后净额",
        'is.TCI': "七、综合收益总额",
        'is.EPS': "八、每股收益",
        'is.EPS.Basic': "(一)基本每股收益(元/股)",
	    'is.EPS.Diluted': "(二)稀释每股收益(元/股)",
    }
    rows = []
    for item_id in ordered_item_ids:
        raw_values = [latest_items.get((date, item_id), {}).get("amount") for date in dates]
        numeric_values: list[Decimal] = []
        has_unparseable_value = False
        for value in raw_values:
            if value is None or str(value).strip() == "":
                continue
            try:
                numeric_values.append(Decimal(str(value)))
            except (InvalidOperation, ValueError):
                has_unparseable_value = True
                break
        if (item_id not in {OTHER_PROFIT_LOSS_GROUP_ID, 'is.NetProfit.Continuity.DiscontinuedOperations'} and numeric_values
                and not has_unparseable_value and all(value == 0 for value in numeric_values)):
            continue
        if item_id in calculated_item_labels:
            label_cn = calculated_item_labels[item_id]
        else:
            chart_item = chart_items.get(item_id)
            label_cn = chart_item.name if chart_item else f"项目 {item_id}"
        trend_label = label_cn
        if statement == "cash_flow_statement":
            label_cn = cash_flow_label_overrides.get(item_id, label_cn)
        elif statement == "income_statement":
            label_cn = income_statement_label_overrides.get(item_id, label_cn)
        item_label = label_cn
        item_name_markup = escape(item_label) + (
            "<sup>(1)</sup>" if item_id == CALCULATED_GROSS_PROFIT_ID
            else "<sup>(2)</sup>" if item_id == OTHER_PROFIT_LOSS_GROUP_ID
            else ""
        )
        item_language = "zh-CN"
        per_share = statement == "income_statement" and item_id in {'is.EPS.Basic', 'is.EPS.Diluted'}
        is_income_statement_blank_item = statement == "income_statement" and item_id in {'is.NetProfit.Continuity', 'is.NetProfit.Ownership', 'is.EPS'}
        is_income_classification_heading = statement == "income_statement" and item_id in {'is.NetProfit.Continuity', 'is.NetProfit.Ownership'}
        gross_margin_values: dict[str, str] = {}
        if item_id in {CALCULATED_GROSS_PROFIT_ID, 'is.OperatingProfit', 'is.NetProfit'}:
            for date in dates:
                gross_profit = latest_items.get((date, item_id), {}).get("amount")
                revenue_item = latest_items.get((date, 'is.TotalRevenue.OperatingRevenue'))
                if revenue_item is None:
                    revenue_item = latest_items.get((date, 'is.TotalRevenue'))
                revenue = revenue_item.get("amount") if revenue_item else None
                try:
                    if revenue is not None and Decimal(str(revenue)) != 0:
                        gross_margin_values[date] = f"{Decimal(str(gross_profit)) / Decimal(str(revenue)) * 100:.4f}"
                except (InvalidOperation, TypeError, ValueError):
                    continue
        def reported_amount(date: str) -> object:
            return latest_items.get((date, item_id), {}).get("amount")

        def standalone_amount(date: str, previous_date: str | None) -> str:
            current = reported_amount(date)
            previous = reported_amount(previous_date) if previous_date else None
            if current is None or str(current).strip() == "":
                return ""
            if previous is None or str(previous).strip() == "":
                return ""
            try:
                return str(Decimal(str(current)) - Decimal(str(previous)))
            except (InvalidOperation, TypeError, ValueError):
                return ""

        cells_list = []
        for date in dates:
            raw_amount = reported_amount(date)
            month = date[5:7]
            year = date[:4]
            quarter_previous = {
                "06": f"{year}-03-31",
                "09": f"{year}-06-30",
                "12": f"{year}-09-30",
            }.get(month)
            half_year_previous = f"{year}-06-30" if month == "12" else None
            quarterly_amount = (
                standalone_amount(date, quarter_previous)
                if statement in {"income_statement", "cash_flow_statement"} and quarter_previous
                else "" if raw_amount is None else str(raw_amount)
            )
            half_year_amount = (
                standalone_amount(date, half_year_previous)
                if statement in {"income_statement", "cash_flow_statement"} and half_year_previous
                else "" if raw_amount is None else str(raw_amount)
            )
            cells_list.append(
                f"<td class=\"amount-column\" data-reporting-date=\"{escape(date, quote=True)}\" "
                f"data-amount=\"{escape('' if raw_amount is None else str(raw_amount), quote=True)}\" "
                f"data-reported-amount=\"{escape('' if raw_amount is None else str(raw_amount), quote=True)}\" "
                f"data-quarterly-amount=\"{escape(quarterly_amount, quote=True)}\" "
                f"data-half-year-amount=\"{escape(half_year_amount, quote=True)}\" "
                f"data-per-share=\"{'true' if per_share else 'false'}\" "
                f"data-zero-display=\"{'blank' if is_income_statement_blank_item else ''}\" "
                f"data-gross-margin=\"{gross_margin_values.get(date, '')}\">"
                f"{' ' if is_income_statement_blank_item else amount_text(raw_amount, per_share=per_share)}</td>"
            )
        cells = "".join(cells_list)
        is_other_profit_loss_group = item_id == OTHER_PROFIT_LOSS_GROUP_ID
        is_other_profit_loss_detail = item_id in other_profit_loss_detail_ids
        initially_collapsed = (
            (statement == "cash_flow_statement" and item_id in {'cf.investing', 'cf.financing'})
            or (statement == "income_statement" and item_id in {'is.InvestmentIncome', 'is.NetProfit', 'is.OCI', 'is.TCI', 'is.TotalCosts.FinancialExpenses'})
            or (statement == "balance_sheet" and item_id in {'bs.Asset.Current.28', 'bs.Asset.NonCurrent', 'bs.Liability', 'bs.Equity'})
        )
        toggle = (
            f'<button type="button" class="item-toggle" data-other-profit-loss-toggle '
            f'aria-label="{escape("展开" if language == "zh" else "Show", quote=True)} {escape(item_label, quote=True)}" '
            f'aria-expanded="false"></button>'
            if is_other_profit_loss_group
            else (
            f'<button type="button" class="item-toggle" data-item-toggle="{item_id}" '
            f'aria-label="{escape(("展开" if language == "zh" else "Show") + " " + item_label)}" '
            f'aria-expanded="{"false" if initially_collapsed else "true"}"></button>'
            if item_id in children_by_parent
            else '<span class="item-toggle-placeholder" aria-hidden="true"></span>'
            )
        )
        trend_toggle = "" if is_income_statement_blank_item else (
            f'<button type="button" class="trend-toggle" data-trend-toggle="{item_id}" '
            f'title="{escape("查看趋势" if language == "zh" else "Show trend", quote=True)}" '
            f'aria-label="{escape(("查看" if language == "zh" else "Show") + " " + item_label + ("金额趋势" if language == "zh" else " amount trend"), quote=True)}" '
            f'aria-expanded="false" aria-controls="trend-{item_id}">'
            '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">'
            '<path d="M2 2v12h12" stroke="currentColor" stroke-width="1.2"/>'
            '<path d="M5 11V8m4 3V5m4 6V3" stroke="currentColor" stroke-width="2"/>'
            '</svg></button>'
        )
        is_first_level_parent = item_id in children_by_parent and indent_levels[item_id] == 0
        is_highlighted_statement_row = (
            not is_other_profit_loss_group
            and (
                is_first_level_parent
                or (statement == "income_statement" and item_id in {'is.OperatingProfit', 'is.TotalProfit'})
            )
        )
        group_class = " item-row-group" if is_highlighted_statement_row else ""
        classification_class = " income-classification-row" if is_income_classification_heading else ""
        detail_class = " other-profit-loss-detail" if is_other_profit_loss_detail else ""
        other_profit_loss_group_class = " other-profit-loss-group" if is_other_profit_loss_group else ""
        gross_profit_class = " gross-profit-row" if item_id == CALCULATED_GROSS_PROFIT_ID else ""
        hidden_attribute = " hidden" if is_other_profit_loss_detail else ""
        parent_attribute = (
            ' data-parent-id="is.TotalCosts"'
            if item_id == CALCULATED_GROSS_PROFIT_ID else ""
        )
        row_html = (
            f'<tr class="item-row{group_class}{classification_class}{detail_class}{other_profit_loss_group_class}{gross_profit_class}" data-item-id="{item_id}"{parent_attribute}{hidden_attribute}><th scope="row" class="item-name" title="{escape(item_label, quote=True)}" style="padding-left: {10 + indent_levels[item_id] * 18:g}px"><div class="item-name-inner">{toggle}'
            f"<span lang=\"{item_language}\">{item_name_markup}</span>"
            f"{trend_toggle}</div></th>{cells}</tr>"
        )
        trend_row = (
            f'<tr class="trend-detail-row{detail_class}" id="trend-{item_id}" data-trend-item-id="{item_id}" hidden>'
            f'<td colspan="{len(dates) + 1}"><div class="trend-detail" data-trend-detail="{item_id}"><div class="trend-chart-scroll">'
            f'<div class="trend-chart-wrap"><svg class="trend-chart" data-trend-chart="{item_id}" data-trend-label="{escape(trend_label, quote=True)}" data-trend-stock="{escape(f"{stock_name} ({stock_code})", quote=True)}" viewBox="0 0 1075 320" role="img" aria-label="{escape(trend_label, quote=True)}"></svg></div>'
            '</div></div></td></tr>'
        )
        rows.append(row_html + trend_row)

    table_notes = []
    if statement == "income_statement" and any(
        (date, CALCULATED_GROSS_PROFIT_ID) in latest_items for date in dates
    ):
        table_notes.append(
            "(1) “毛利润”并非财务报表中正式列示的项目，本表格为便于阅读而引入，由营业收入减营业成本计算得出。"
            if language == "zh"
            else "(1) Gross profit is shown as a convenience calculation (operating revenue minus operating costs); it is not usually presented as a separate line item in the statement."
        )
    if statement == "income_statement" and other_profit_loss_group_enabled:
        table_notes.append(
            "(2) “其他非主营业务损益”并非财务报表中正式列示的项目，本表格引入该项目以合并展示非主营业务损益、投资及减值相关损益，从而突出经营性科目、改善表格阅读体验。"
            if language == "zh"
            else "(2) Other profit and loss items are not a formal statement line item; this group is included to improve the clarity and readability of the table as a whole."
        )
    table_notes_markup = "".join(f"<p>{escape(note)}</p>" for note in table_notes)

    def equation_number(value: object) -> str | None:
        """Format a reported amount using the unit shown by the page."""
        if value is None or str(value).strip() == "":
            return None
        try:
            number = Decimal(str(value)) / Decimal(PUBLIC_AMOUNT_UNITS[default_amount_unit])
            return f"{number:,.2f}"
        except (InvalidOperation, ValueError, KeyError):
            return None

    def item_label(item_id: str) -> tuple[str, str]:
        if item_id in calculated_item_labels:
            label = calculated_item_labels[item_id]
            return label, label
        chart_item = chart_items.get(item_id)
        return (
            chart_item.name if chart_item else f"项目 {item_id}",
            chart_item.name if chart_item else f"项目 {item_id}",
        )

    # Build examples from the newest report rather than showing only abstract
    # formulas.  Direct hierarchy children are the same relationships used by
    # the table digestion checks, so the displayed values are auditable in the
    # table above.  Keep the list short enough to remain useful as a disclaimer.
    latest_date = dates[0]
    actual_equations: list[tuple[str, str, str, str]] = []
    for parent_id in ordered_item_ids:
        child_ids = children_by_parent.get(parent_id, [])
        parent_value = equation_number(latest_items.get((latest_date, parent_id), {}).get("amount"))
        valued_children = [
            (child_id, equation_number(latest_items.get((latest_date, child_id), {}).get("amount")))
            for child_id in child_ids
        ]
        valued_children = [(child_id, value) for child_id, value in valued_children if value is not None]
        if parent_value is None or len(valued_children) < 2:
            continue
        parent_cn, parent_en = item_label(parent_id)
        terms_cn: list[str] = []
        terms_en: list[str] = []
        for index, (child_id, child_value) in enumerate(valued_children):
            child_cn, child_en = item_label(child_id)
            separator = " + "
            if statement == "cash_flow_statement" and index > 0 and "流出" in child_cn:
                separator = " - "
            terms_cn.append(f"{separator if index else ''}{child_cn} {child_value}")
            terms_en.append(f"{separator if index else ''}{child_en} {child_value}")
        result_with_unit = f"{parent_value}({default_amount_unit})"
        actual_equations.append((parent_cn, parent_en, f"{result_with_unit} =" + "".join(terms_cn), f"{result_with_unit} =" + "".join(terms_en)))

    if statement == "income_statement":
        net_profit_value = equation_number(latest_items.get((latest_date, 'is.NetProfit'), {}).get("amount"))
        net_profit_cn, net_profit_en = item_label('is.NetProfit')
        for child_ids in (('is.NetProfit.Continuity.ContinuingOperations', 'is.NetProfit.Continuity.DiscontinuedOperations'), ('is.NetProfit.Ownership.ParentOwners', 'is.NetProfit.Ownership.MinorityInterests')):
            child_values = [
                equation_number(latest_items.get((latest_date, child_id), {}).get("amount"))
                for child_id in child_ids
            ]
            if net_profit_value is None or any(value is None for value in child_values):
                continue
            children_cn = [item_label(child_id)[0] for child_id in child_ids]
            children_en = [item_label(child_id)[1] for child_id in child_ids]
            result_with_unit = f"{net_profit_value}({default_amount_unit}) = "
            formula_cn = result_with_unit + " + ".join(
                f"{label} {value}" for label, value in zip(children_cn, child_values)
            )
            formula_en = result_with_unit + " + ".join(
                f"{label} {value}" for label, value in zip(children_en, child_values)
            )
            actual_equations.append((net_profit_cn, net_profit_en, formula_cn, formula_en))

    actual_equations.sort(
        key=lambda equation: (
            0 if any(marker in equation[2] for marker in ("持续经营净利润", "归属于母公司股东的净利润"))
            else 1 if any(marker in equation[0] for marker in ("合计", "总计", "净额", "余额", "净利润"))
            else 2
        )
    )
    actual_equations = actual_equations[:10]
    equation_disclaimer_title = "数字可靠性校验" if language == "zh" else "Reliability checks"
    equation_disclaimer_intro = (
        f"在财报消化阶段，我们对以下关系进行了额外校验，尽力让展示数字更可靠。以下示例取最新报告期 {latest_date}，单位：{default_amount_unit}；由于不同报告的列位、披露范围和会计列报可能不同，校验结果仅供辅助参考。"
        if language == "zh" else
        f"During digestion, we apply the following checks to make the displayed numbers more reliable. Examples use the latest reporting date, {latest_date}, in {default_amount_unit}. Report layouts, disclosure scope, and accounting presentation can vary, so these checks are supporting evidence rather than an accounting guarantee."
    )
    equation_lines = {
        "balance_sheet": (
            ("流动资产合计", "流动资产各明细项目之和"),
            ("非流动资产合计", "非流动资产各明细项目之和"),
            ("资产总计", "流动资产合计 + 非流动资产合计"),
            ("负债合计", "流动负债合计 + 非流动负债合计"),
            ("所有者权益合计", "归属于母公司所有者权益合计 + 少数股东权益"),
            ("负债和所有者权益总计", "负债合计 + 所有者权益合计"),
        ),
        "income_statement": (
            ("营业利润", "营业收入 - 营业成本 - 期间费用 + 其他经营调整项"),
            ("利润总额", "营业利润 + 营业外收入 - 营业外支出"),
            ("净利润", "利润总额 - 所得税费用"),
            ("综合收益总额", "净利润 + 其他综合收益"),
            ("归属母公司综合收益总额", "归属母公司净利润 + 归属母公司其他综合收益"),
        ),
        "cash_flow_statement": (
            ("经营活动现金流量净额", "经营活动现金流入小计 - 经营活动现金流出小计"),
            ("投资活动现金流量净额", "投资活动现金流入小计 - 投资活动现金流出小计"),
            ("筹资活动现金流量净额", "筹资活动现金流入小计 - 筹资活动现金流出小计"),
            ("现金及现金等价物净增加额", "经营、投资、筹资活动现金流量净额 + 汇率变动影响"),
            ("期末现金及现金等价物余额", "期初现金及现金等价物余额 + 净增加额"),
        ),
    }[statement]
    equation_labels_en = {
        "流动资产合计": "Total current assets",
        "非流动资产合计": "Total non-current assets",
        "资产总计": "Total assets",
        "负债合计": "Total liabilities",
        "所有者权益合计": "Total equity",
        "负债和所有者权益总计": "Total liabilities and equity",
        "营业利润": "Operating profit",
        "利润总额": "Profit before tax",
        "净利润": "Net profit",
        "综合收益总额": "Total comprehensive income",
        "归属母公司综合收益总额": "Comprehensive income attributable to owners",
        "经营活动现金流量净额": "Net cash flow from operating activities",
        "投资活动现金流量净额": "Net cash flow from investing activities",
        "筹资活动现金流量净额": "Net cash flow from financing activities",
        "现金及现金等价物净增加额": "Net increase in cash and cash equivalents",
        "期末现金及现金等价物余额": "Closing cash and cash equivalents",
    }
    equation_formulas_en = {
        "流动资产合计": "sum of current-asset detail items",
        "非流动资产合计": "sum of non-current-asset detail items",
        "资产总计": "total current assets + total non-current assets",
        "负债合计": "total current liabilities + total non-current liabilities",
        "所有者权益合计": "equity attributable to owners + non-controlling interests",
        "负债和所有者权益总计": "total liabilities + total equity",
        "营业利润": "revenue - operating costs - period expenses + other operating adjustments",
        "利润总额": "operating profit + non-operating income - non-operating expenses",
        "净利润": "profit before tax - income tax expense",
        "综合收益总额": "net profit + other comprehensive income",
        "归属母公司综合收益总额": "net profit attributable to owners + related other comprehensive income",
        "经营活动现金流量净额": "operating cash inflows - operating cash outflows",
        "投资活动现金流量净额": "investing cash inflows - investing cash outflows",
        "筹资活动现金流量净额": "financing cash inflows - financing cash outflows",
        "现金及现金等价物净增加额": "operating + investing + financing cash flows + exchange-rate effects",
        "期末现金及现金等价物余额": "opening cash and cash equivalents + net increase",
    }
    if actual_equations:
        equation_markup = "".join(
            f'<li><span>{escape(parent_cn if language == "zh" else parent_en)}</span><code>{escape(formula_cn if language == "zh" else formula_en)}</code></li>'
            for parent_cn, parent_en, formula_cn, formula_en in actual_equations
        )
    else:
        equation_markup = "".join(
            f'<li><span>{escape(label if language == "zh" else equation_labels_en[label])}</span><code>{escape(formula if language == "zh" else equation_formulas_en[label])}</code></li>'
            for label, formula in equation_lines
        )
    notes = (f'<section class="table-note"><h2>{"说明" if language == "zh" else "Note"}</h2>{table_notes_markup}</section>'
             if table_notes else '')
    checks = f"""  <details class="equation-disclaimer" id="equation-disclaimer">
    <summary>{escape(equation_disclaimer_title)}</summary>
    <p>{escape(equation_disclaimer_intro)}</p>
    <ul>{equation_markup}</ul>
  </details>
"""
    return rows, notes, checks


def _add_missing_balance_sheet_subtotals(items: list[dict], stock_code: str = "") -> list[dict]:
    """Calculate missing current/non-current asset subtotals for display."""
    items_by_date: dict[str, dict[str, dict]] = {}
    for item in items:
        items_by_date.setdefault(str(item["reporting_date"]), {})[str(item["item_id"])] = item

    calculated = list(items)
    for reporting_date, period_items in items_by_date.items():
        for parent_id in ('bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Liability.Current', 'bs.Liability.NonCurrent'):
            if parent_id in period_items:
                continue
            child_ids = [
                item_id for item_id in period_items
                if item_id_parent(item_id) == parent_id
            ]
            # bs.Asset.Current.10 is a legacy aggregate for notes and accounts receivable;
            # do not count its component rows again when both forms exist.
            if parent_id == 'bs.Asset.Current' and 'bs.Asset.Current.10' in child_ids:
                child_ids = [item_id for item_id in child_ids if item_id not in {'bs.Asset.Current.11', 'bs.Asset.Current.13'}]
            if parent_id == 'bs.Liability.Current' and 'bs.Liability.Current.08' in child_ids and 'bs.Liability.Current.TradingFinancialLiabilities' in child_ids:
                child_ids.remove('bs.Liability.Current.08')
            amounts = []
            for item_id in child_ids:
                amount = period_items[item_id].get("amount")
                if amount is None or str(amount).strip() == "":
                    continue
                try:
                    amounts.append(Decimal(str(amount)))
                except (InvalidOperation, TypeError, ValueError):
                    continue
            if not amounts:
                continue
            calculated.append({
                **period_items[child_ids[0]],
                "item_id": parent_id,
                "amount": sum(amounts, Decimal(0)),
                "reporting_date": reporting_date,
            })
    return calculated


def _public_search_form(language: str) -> str:
    def t(zh: str, en: str) -> str:
        return en if language == "en" else zh

    search_label = t("股票代码或公司名称", "Stock code or company name")
    return f"""<form class="stock-search" id="stock-search" role="search">
      <input type="search" role="combobox" aria-autocomplete="list" aria-label="{search_label}" placeholder="{search_label}"
             aria-controls="stock-search-suggestions" aria-expanded="false" autocomplete="off" required>
      <button type="submit" aria-label="{t('搜索', 'Search')}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10" cy="10" r="6.5"/><path d="m15 15 5 5" stroke-linecap="round"/></svg></button>
      <div class="stock-suggestions" id="stock-search-suggestions" role="listbox" aria-label="{t('公司', 'Companies')}" hidden></div>
    </form>"""


def _public_header(language: str, page_url: str, *, include_search: bool = True,
                   include_home_link: bool = True) -> str:
    def t(zh: str, en: str) -> str:
        return en if language == "en" else zh

    home = f"/?lang={language}"
    search = _public_search_form(language) if include_search else ""
    home_link = (f'<a class="site-home-link" href="{home}">{t("主页", "Home")}</a>'
                 if not include_search and include_home_link else "")
    header_class = (
        "site-header-inner site-header-inner-no-search"
        + (" site-header-inner-no-home-link" if not include_home_link else "")
        if not include_search else "site-header-inner"
    )
    search_script = f"<script>{PUBLIC_SEARCH_SCRIPT}</script>" if include_search else ""
    return f"""<header class="site-header"><div class="{header_class}">
      <a class="site-brand" href="{home}" aria-label="{t('ValuePaper 首页', 'ValuePaper home')}">{VALUEPAPER_MARK}ValuePaper</a>
      {search}
      {home_link}
      <nav class="site-languages" aria-label="{t('语言', 'Language')}">
        <a href="{page_url}?lang=en" lang="en" aria-current="{'page' if language == 'en' else 'false'}">EN</a>
        <a href="{page_url}?lang=zh" lang="zh-CN" aria-current="{'page' if language == 'zh' else 'false'}">中文</a>
      </nav>
    </div></header>
    {search_script}"""


def _public_data_disclaimer(language: str) -> str:
    if language == "en":
        message = (
            "We make efforts to validate the data and normalize financial statement item names, "
            "but cannot guarantee correctness. Please use with care and consult the original "
            "report as the authoritative source if you find omissions or discrepancies."
        )
    else:
        message = (
            "我们对所展示数据进行了尽力的校验，并因数据校验与页面展示需要而调整了某些特有的财务报告项目名称，但我们不能完全保证数据与调整的准确无误，不能完全避免引入差异和谬误。请您谨慎使用我们所展示的数据；"
            "如发现任何遗漏、差异或谬误，请您以公司官方网站原始报告为准。"
        )
    return f'<footer class="data-disclaimer" role="note">{escape(message)}</footer>'


@router.get("/stocks/{stock_code}/{statement_slug}", response_class=HTMLResponse)
def get_public_statement_page(
    stock_code: str,
    statement_slug: str,
    language: Literal["zh", "en"] = Query(default="zh", alias="lang"),
) -> HTMLResponse:
    """Render an indexable HTML statement page for one stock and statement."""
    # When called directly in tests, FastAPI's Query default is not resolved.
    if language not in ("zh", "en"):
        language = "zh"
    public_styles = (PROJECT_DIR / "report_view" / "public.css").read_text(encoding="utf-8")
    statement_styles = (PROJECT_DIR / "report_view" / "statement.css").read_text(encoding="utf-8")
    if not re.fullmatch(r"\d{6}", stock_code):
        raise HTTPException(status_code=404, detail="Stock not found")
    statement_info = PUBLIC_STATEMENTS.get(statement_slug)
    if statement_info is None:
        raise HTTPException(status_code=404, detail="Statement not found")

    statement, title_en, title_zh = statement_info
    is_ratio = statement == "ratios"
    item_name_column_width = 272 if statement == "cash_flow_statement" else 250
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            sources = ("balance_sheet", "income_statement", "cash_flow_statement") if is_ratio else (statement,)
            items = []
            for source in sources:
                source_items = storage.get_statement_items(source, stock_code)
                if source == "balance_sheet":
                    source_items = _add_missing_balance_sheet_subtotals(source_items, stock_code)
                items.extend(source_items)
            directory = {entry["stock_code"]: entry for source in sources for entry in storage.get_statement_stock_codes(source)}
            if not items:
                # Recent visits may include companies which have data for a
                # different statement than the one currently being viewed.
                for source in ("balance_sheet", "income_statement", "cash_flow_statement"):
                    directory.update({entry["stock_code"]: entry
                                      for entry in storage.get_statement_stock_codes(source)})
            available_stocks = list(directory.values())
            stock = next(
                (entry for entry in available_stocks
                 if entry["stock_code"] == stock_code),
                None,
            )
        except Exception as exc:
            _logger().warning("Unable to render public statement page", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to render statement") from exc

    stock_name = ((stock or {}).get("stock_name")
                  or (stock_search_engine.by_code.get(stock_code).name
                      if stock_search_engine.by_code.get(stock_code) else None)
                  or stock_code)
    dates = sorted({str(item["reporting_date"]) for item in items}, reverse=True)
    page_url = f"/stocks/{stock_code}/{statement_slug}"
    localized_title = title_zh if language == "zh" else title_en
    localized_description = (
        f"{title_zh}及{stock_name}（{stock_code}）各报告期数据。"
        if language == "zh" else
        f"{title_en} and reporting-period data for {stock_name} ({stock_code})."
    )
    title = f"{stock_name} ({stock_code}) {localized_title} | ValuePaper"
    description = localized_description
    table_item_label = "项目" if language == "zh" else "Financial item"
    amount_unit_label = "单位 :" if language == "zh" else "Amount unit"
    show_decimals_label = "显示小数" if language == "zh" else "Show decimals"
    stock_directory = {
        str(entry.get("stock_code")): str(entry.get("stock_name") or entry.get("stock_code"))
        for entry in available_stocks
        if re.fullmatch(r"\d{6}", str(entry.get("stock_code") or ""))
    }
    stock_directory.setdefault(stock_code, stock_name)
    stock_directory_json = json.dumps(stock_directory, ensure_ascii=False).replace("<", "\\u003c")
    stock_codes = sorted(stock_directory)
    previous_stock_code = next((code for code in reversed(stock_codes) if code < stock_code), None)
    next_stock_code = next((code for code in stock_codes if code > stock_code), None)
    adjacent_stock_links = []
    for neighbor_code, relation, arrow in (
        (previous_stock_code, "prev", "←"),
        (next_stock_code, "next", "→"),
    ):
        if neighbor_code is None:
            continue
        neighbor_name = stock_directory[neighbor_code]
        neighbor_label = (("上一家公司" if relation == "prev" else "下一家公司")
                          if language == "zh" else
                          ("Previous company" if relation == "prev" else "Next company"))
        arrow_markup = f'<span class="stock-neighbor-arrow" aria-hidden="true">{arrow}</span>'
        link_text = (f'<span class="stock-neighbor-name">{escape(neighbor_name)}</span>'
                     f'<span class="stock-neighbor-code">{escape(neighbor_code)}</span>')
        adjacent_stock_links.append(
            f'<a class="stock-neighbor stock-neighbor-{relation}" rel="{relation}" '
            f'href="/stocks/{escape(neighbor_code)}/{escape(statement_slug)}?lang={language}" '
            f'aria-label="{escape(f"{neighbor_label}: {neighbor_name} ({neighbor_code})", quote=True)}">'
            f'{arrow_markup if relation == "prev" else ""}{link_text}'
            f'{arrow_markup if relation == "next" else ""}</a>'
        )
    stock_navigation_label = "按股票代码浏览公司" if language == "zh" else "Companies by stock code"
    stock_navigation = (
        f'<nav class="stock-navigation" aria-label="{stock_navigation_label}">'
        f'{"".join(adjacent_stock_links)}</nav>' if adjacent_stock_links else ""
    )
    default_amount_unit = "亿元" if language == "zh" else "百万元"
    if not items:
        empty_message = ("该股票尚未录入报表数据。" if language == "zh"
                         else "This stock has not been enrolled yet.")
        empty_state = (
            f'<section class="empty-statement" aria-live="polite">'
            f'<p>{escape(empty_message)}</p>'
            f'<nav class="recent-companies" aria-label="{("最近浏览的股票" if language == "zh" else "Recently visited stocks")}" hidden>'
            f'<strong>{("最近浏览：" if language == "zh" else "Recently visited:")}</strong>'
            f'<div class="recent-links"></div></nav></section>'
        )
        notes = ""
        checks = ""
    elif is_ratio:
        empty_state = ""
        rows = ratio_rows(items, dates, language, f"{stock_name} ({stock_code})",
                          default_amount_unit, PUBLIC_AMOUNT_UNITS[default_amount_unit])
        table_item_label = "财务指标" if language == "zh" else "Financial ratio"
        notes = ('点击指标名称查看公式。平均余额取相邻两个年末的算术平均值。破折号表示数据不足、分母非正或该指标仅按年度计算。'
                 if language == "zh" else 'Select a ratio to see its formula. Average balances use consecutive year ends. A dash indicates missing inputs, a nonpositive denominator, or an annual-only measure.')
        notes = f'<p class="table-note">{notes}</p>'
        checks = ''
    else:
        empty_state = ""
        rows, notes, checks = _statement_content(items, dates, statement, stock_code, stock_name, language, default_amount_unit)
    equation_popup = "" if is_ratio or not items else f'''<dialog class="equation-popup" id="equation-popup" aria-labelledby="equation-popup-title">
    <div class="equation-popup-heading">
      <div><h2 id="equation-popup-title"></h2><p id="equation-popup-period"></p></div>
      <button type="button" class="equation-popup-close" aria-label="{"关闭" if language == "zh" else "Close"}">×</button>
    </div>
    <p class="equation-popup-status" id="equation-popup-status" role="status"></p>
    <ul id="equation-popup-list"></ul>
  </dialog>'''
    period_caption_labels = (
        {"03": "一季报", "06": "半年报", "09": "三季报", "12": "年报"}
        if language == "zh" else
        {"03": "Q1", "06": "Semiannual", "09": "Q3", "12": "Annual"}
    )

    def reporting_date_caption(date: str) -> str:
        match = re.fullmatch(r"(\d{4})-(03|06|09|12)-(30|31)", date)
        if not match:
            return date
        year, month, _day = match.groups()
        label = period_caption_labels[month]
        return f"{year}{label}" if language == "zh" else f"{label} {year}"

    amount_unit_options = "".join(
        f"<option value=\"{unit}\"{' selected' if unit == default_amount_unit else ''}>{unit if language == 'zh' else unit + ' CNY'}</option>"
        for unit in PUBLIC_AMOUNT_UNITS
    )
    statement_tabs = (
        ("balance-sheet", "资产负债表", "Balance Sheet"),
        ("income-statement", "利润表", "Income Statement"),
        ("cash-flow-statement", "现金流量表", "Cash Flow Statement"),
        ("ratio-analysis", "财务比率分析", "Ratio Analysis"),
    )
    period_filters = (
        ("", "全部", "All"),
        ("12-31", "年报", "Annual"),
        ("06-30", "半年报", "Semiannual"),
        ("03-31", "一季报", "Q1"),
        ("09-30", "三季报", "Q3"),
    ) + (() if statement not in {"income_statement", "cash_flow_statement"} else (
        ("quarterly", "每季度", "Quarterly"),
        ("half-year", "每半年", "Half-year"),
    ))
    statement_tabs_label = "财务报表" if language == "zh" else "Financial statements"
    period_filters_label = "报告期筛选" if language == "zh" else "Reporting period filter"
    statement_tab_links = "".join(
        f'<a class="{"active" if current_slug == statement_slug else ""}" href="/stocks/{escape(stock_code)}/{current_slug}?lang={language}" aria-current="{"page" if current_slug == statement_slug else "false"}">{escape(label_zh if language == "zh" else label_en)}</a>'
        for current_slug, label_zh, label_en in statement_tabs
    )
    period_filter_buttons = "".join(
        f'<button type="button" class="{"active" if ending == "" else ""}" data-period-ending="{ending}" aria-pressed="{"true" if ending == "" else "false"}">{escape(label_zh if language == "zh" else label_en)}</button>'
        for ending, label_zh, label_en in period_filters
    )
    structured_dataset = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": title,
        "description": description,
        "url": page_url,
    }
    if dates:
        structured_dataset["temporalCoverage"] = f"{dates[-1]}/{dates[0]}"
    structured_data = json.dumps(structured_dataset, ensure_ascii=False).replace("<", "\\u003c")
    html = f"""<!doctype html>
<html lang="{'zh-CN' if language == 'zh' else 'en'}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)}</title>
  <link rel="icon" type="image/svg+xml" href="{VALUEPAPER_FAVICON}">
  <meta name="description" content="{escape(description)}">
  <link rel="canonical" href="{page_url}">
  <script type="application/ld+json">{structured_data}</script>
  <style>
    :root {{ --label-width: {item_name_column_width}px; }}
    {public_styles}
    {statement_styles}
  </style>
</head>
<body>
  {_public_header(language, page_url, include_search=False)}
  <main>
    {stock_navigation}
    <header class="report-heading">
      <div>
        <h1>{escape(stock_name)} <span class="heading-stock-code">({escape(stock_code)})</span> {escape(localized_title)}</h1>
      </div>
      {_public_search_form(language)}
      <script>{PUBLIC_SEARCH_SCRIPT}</script>
    </header>
  <div class="statement-navigation">
    <nav class="statement-tabs" aria-label="{escape(statement_tabs_label)}">{statement_tab_links}</nav>
    <div class="statement-period-controls">
      <div class="period-filters" role="group" aria-label="{escape(period_filters_label)}">{period_filter_buttons}</div>
      <div class="report-tools" {'hidden' if is_ratio else ''}>
        <label class="amount-unit-control" for="amount-unit"><span>{escape(amount_unit_label)}</span>
          <select id="amount-unit">{amount_unit_options}</select>
        </label>
        <label class="decimal-toggle"><input id="show-decimals" type="checkbox" checked> {escape(show_decimals_label)}</label>
      </div>
    </div>
  </div>
  {empty_state if not items else f'''<div class="table-wrap" role="region" tabindex="0" aria-label="{escape(localized_title)}"><table data-date-count="{len(dates)}" style="--date-column-count: {len(dates)}; --date-column-min-width: 110px">
    <colgroup><col class="item-name-column">{''.join(f'<col class="amount-column" data-reporting-date="{escape(date, quote=True)}">' for date in dates)}</colgroup>
    <thead><tr><th scope="col" class="table-caption-cell"><span>{table_item_label}</span><button type="button" class="hierarchy-toggle-all" data-hierarchy-toggle-all {'hidden' if is_ratio or not items else ''} aria-label="{escape('全部展开' if language == 'zh' else 'Expand all', quote=True)}" title="{escape('全部展开' if language == 'zh' else 'Expand all', quote=True)}" aria-expanded="false"><svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m6 5 6 6 6-6M6 12l6 6 6-6"/></svg></button></th>{''.join(f'<th scope="col" data-reporting-date="{escape(date)}">{escape(reporting_date_caption(date))}</th>' for date in dates)}</tr></thead>
    <tbody id="statement-table-body">{''.join(rows)}</tbody>
  </table></div>'''}
  {notes}
  <div class="trend-modal" id="trend-modal" hidden aria-hidden="true">
    <div class="trend-modal-backdrop" data-trend-modal-close></div>
    <div class="trend-modal-dialog" role="dialog" aria-modal="true" aria-label="{escape('趋势图' if language == 'zh' else 'Trend chart', quote=True)}">
      <button type="button" class="trend-modal-close" data-trend-modal-close aria-label="{escape('关闭趋势图' if language == 'zh' else 'Close trend chart', quote=True)}" title="{escape('关闭趋势图' if language == 'zh' else 'Close trend chart', quote=True)}">×</button>
      <div id="trend-modal-chart-host"></div>
    </div>
  </div>
  {equation_popup}
</main>
{_public_data_disclaimer(language)}
<script>
  const units = {json.dumps(PUBLIC_AMOUNT_UNITS, ensure_ascii=False)};
  const unitSelect = document.getElementById('amount-unit');
  const decimalsToggle = document.getElementById('show-decimals');
  const periodButtons = document.querySelectorAll('.period-filters button');
  let activePeriodEnding = '';
  const standaloneFlowPeriods = {str(statement in {'income_statement', 'cash_flow_statement'}).lower()};
  const dateHeaders = Array.from(document.querySelectorAll('thead th[data-reporting-date]'));
  dateHeaders.forEach((header) => {{ header.dataset.originalLabel = header.textContent; }});
  const itemRows = document.querySelectorAll('[data-item-id]');
  const itemToggles = document.querySelectorAll('[data-item-toggle]');
  const hierarchyToggleAll = document.querySelector('[data-hierarchy-toggle-all]');
  const equationPopup = document.getElementById('equation-popup');
  if (equationPopup) {{
    const equationPopupTitle = document.getElementById('equation-popup-title');
    const equationPopupPeriod = document.getElementById('equation-popup-period');
    const equationPopupStatus = document.getElementById('equation-popup-status');
    const equationPopupList = document.getElementById('equation-popup-list');
    const equationPopupClose = equationPopup.querySelector('.equation-popup-close');
    const equationStockName = {json.dumps(stock_name, ensure_ascii=False).replace("<", "\\u003c")};
    const equationPeriodLabels = {json.dumps(period_caption_labels, ensure_ascii=False)};
    function equationPeriodTitle(reportingDate) {{
      const [year, month] = reportingDate.split('-');
      const label = equationPeriodLabels[month];
      if (!label) return reportingDate;
      return '{language}' === 'zh' ? `${{year}}年${{label}}` : `${{label}} ${{year}}`;
    }}
    let equationRequestId = 0;
    equationPopupClose.addEventListener('click', () => equationPopup.close());
    equationPopup.addEventListener('click', (event) => {{
      if (event.target !== equationPopup) return;
      const bounds = equationPopup.getBoundingClientRect();
      const clickedOutsideDialog = event.clientX < bounds.left || event.clientX > bounds.right
        || event.clientY < bounds.top || event.clientY > bounds.bottom;
      if (clickedOutsideDialog) equationPopup.close();
    }});
    document.querySelectorAll('thead th[data-reporting-date]').forEach((header) => {{
      header.tabIndex = 0;
      header.setAttribute('aria-haspopup', 'dialog');
      header.setAttribute('aria-controls', 'equation-popup');
      const revealEquations = async () => {{
        const reportingDate = header.dataset.reportingDate;
        if (!reportingDate) return;
        const currentRequest = ++equationRequestId;
        equationPopupTitle.textContent = '{language}' === 'zh'
          ? `数据校验(${{equationStockName}}${{equationPeriodTitle(reportingDate)}})`
          : `${{equationStockName}} ${{equationPeriodTitle(reportingDate)}} Number validation`;
        equationPopupPeriod.textContent = '';
        equationPopupStatus.textContent = {json.dumps("正在加载校验关系…" if language == "zh" else "Loading subtotal validations…", ensure_ascii=False)};
        equationPopupList.replaceChildren();
        if (!equationPopup.open) equationPopup.showModal();
        try {{
          const params = new URLSearchParams({{ reporting_date: reportingDate, lang: '{language}' }});
          const response = await fetch(`/api/statement-equations/{stock_code}/{statement_slug}?${{params.toString()}}`, {{
            headers: {{ Accept: 'application/json' }},
          }});
          if (!response.ok) throw new Error();
          const payload = await response.json();
          if (currentRequest !== equationRequestId) return;
          equationPopupPeriod.textContent = `${{{json.dumps("单位" if language == "zh" else "Unit", ensure_ascii=False)}}}: ${{payload.amount_unit || ''}}`;
          const equations = Array.isArray(payload.equations) ? payload.equations : [];
          for (const equation of equations) {{
            const row = document.createElement('li');
            const label = document.createElement('strong');
            const formula = document.createElement('code');
            label.textContent = equation.label;
            const equationText = equation.formula;
            const numberPattern = /[+-]?\\d[\\d,]*(?:\\.\\d+)?/g;
            let textOffset = 0;
            for (const match of equationText.matchAll(numberPattern)) {{
              formula.append(document.createTextNode(equationText.slice(textOffset, match.index)));
              const number = document.createElement('strong');
              number.className = 'equation-number';
              number.textContent = match[0];
              formula.append(number);
              textOffset = match.index + match[0].length;
            }}
            formula.append(document.createTextNode(equationText.slice(textOffset)));
            const result = document.createElement('span');
            result.className = equation.passed ? 'equation-result equation-passed' : 'equation-result equation-failed';
            result.textContent = equation.passed
              ? {json.dumps("通过" if language == "zh" else "PASS", ensure_ascii=False)}
              : {json.dumps("未通过" if language == "zh" else "FAIL", ensure_ascii=False)};
            const tolerance = document.createElement('small');
            tolerance.textContent = {json.dumps("差额" if language == "zh" else "Difference", ensure_ascii=False)} + `: ${{equation.difference ?? '—'}} · ` + {json.dumps("容差" if language == "zh" else "Tolerance", ensure_ascii=False)} + `: ${{equation.tolerance ?? '—'}}`;
            row.append(label, formula, result, tolerance);
            equationPopupList.append(row);
          }}
          equationPopupStatus.textContent = equations.length ? '' : {json.dumps("该报告期暂无可显示的计算关系。" if language == "zh" else "No equations are available for this reporting period.", ensure_ascii=False)};
        }} catch (_) {{
          if (currentRequest === equationRequestId) equationPopupStatus.textContent = {json.dumps("计算关系加载失败，请重试。" if language == "zh" else "Unable to load equations. Please try again.", ensure_ascii=False)};
        }}
      }};
      header.addEventListener('click', revealEquations);
      header.addEventListener('keydown', (event) => {{
        if (event.key !== 'Enter' && event.key !== ' ') return;
        event.preventDefault();
        revealEquations();
      }});
    }});
  }}
  const expandAllLabel = {json.dumps("全部展开" if language == "zh" else "Expand all", ensure_ascii=False)};
  const collapseAllLabel = {json.dumps("全部收起" if language == "zh" else "Collapse all", ensure_ascii=False)};
  const amountUnitPreferenceKey = 'easy10k.amountUnit';
  const showDecimalsPreferenceKey = 'easy10k.showDecimals';
  const periodEndingPreferenceKey = 'easy10k.periodEnding';
  const statementScrollPreferenceKey = 'easy10k.statementScrollY';
  const recentStocksPreferenceKey = 'easy10k.recentStocks';
  const stockDirectory = {stock_directory_json};
  const currentStockCode = '{escape(stock_code, quote=True)}';
  function loadRecentStocks() {{
    try {{
      const stored = JSON.parse(localStorage.getItem(recentStocksPreferenceKey) || '[]');
      return Array.isArray(stored) ? stored.filter((code) => Object.prototype.hasOwnProperty.call(stockDirectory, code)) : [];
    }} catch (_) {{
      return [];
    }}
  }}
  function renderRecentStocks(grid, stocks) {{
    grid.replaceChildren();
    stocks.slice(0, 12).forEach((code) => {{
      const link = document.createElement('a');
      link.className = 'company-link';
      link.href = `/stocks/${{encodeURIComponent(code)}}/{statement_slug}?lang={language}`;
      link.title = code;
      link.setAttribute('aria-label', `${{stockDirectory[code]}} (${{code}})`);
      const nameLabel = document.createElement('strong');
      nameLabel.textContent = stockDirectory[code];
      link.append(nameLabel);
      grid.append(link);
    }});
  }}
  const recentStocks = loadRecentStocks().filter((code) => code !== currentStockCode);
  recentStocks.unshift(currentStockCode);
  localStorage.setItem(recentStocksPreferenceKey, JSON.stringify(recentStocks.slice(0, 10)));
  const recentCompanies = document.querySelector('.recent-companies');
  if (recentCompanies) {{
    renderRecentStocks(recentCompanies.querySelector('.recent-links'), recentStocks.slice(1));
    recentCompanies.hidden = recentStocks.length <= 1;
  }}
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
  function resizeDateColumns() {{
    const table = document.querySelector('.table-wrap table');
    if (!table) return;
    const count = table.querySelectorAll('col.amount-column:not([hidden])').length;
    if (!count) return;
    const minimumWidth = Number.parseFloat(getComputedStyle(table).getPropertyValue('--date-column-min-width')) || 120;
    const labelWidth = table.querySelector('thead th').getBoundingClientRect().width;
    const availableWidth = Math.max(table.parentElement.clientWidth, labelWidth + count * minimumWidth);
    const dateColumnWidth = (availableWidth - labelWidth) / count;
    table.style.width = '100%';
    table.style.minWidth = `${{availableWidth}}px`;
    table.querySelectorAll('col.amount-column').forEach((column) => {{
      column.style.width = `${{dateColumnWidth}}px`;
    }});
  }}
  function renderPeriods(ending) {{
    activePeriodEnding = ending;
    const syntheticMode = ending === 'quarterly' || ending === 'half-year';
    document.querySelectorAll('td.amount-column').forEach((cell) => {{
      if (syntheticMode && standaloneFlowPeriods) {{
        cell.dataset.amount = ending === 'quarterly'
          ? cell.dataset.quarterlyAmount : cell.dataset.halfYearAmount;
      }} else {{
        cell.dataset.amount = cell.dataset.reportedAmount ?? '';
      }}
    }});
    const visibleMonths = ending === 'quarterly' ? ['03', '06', '09', '12']
      : ending === 'half-year' ? ['06', '12'] : null;
    document.querySelectorAll('col.amount-column, thead th[data-reporting-date], td.amount-column').forEach((cell) => {{
      const date = cell.dataset.reportingDate;
      if (!date) return;
      const month = date.slice(5, 7);
      cell.hidden = syntheticMode
        ? !visibleMonths.includes(month)
        : Boolean(ending) && !date.endsWith(ending);
      if (cell.matches('thead th')) {{
        const year = date.slice(0, 4);
        const q = {{'03': 'Q1', '06': 'Q2', '09': 'Q3', '12': 'Q4'}}[month];
        const h = month === '06' ? 'H1' : 'H2';
        cell.textContent = syntheticMode
          ? ('{language}' === 'zh' ? `${{year}}年${{ending === 'quarterly' ? q : h}}` : `${{year}} ${{ending === 'quarterly' ? q : h}}`)
          : cell.dataset.originalLabel;
      }}
    }});
    renderItemHierarchy();
    periodButtons.forEach((button) => {{
      const active = button.dataset.periodEnding === ending;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', String(active));
    }});
    resizeDateColumns();
    renderExpandedTrendCharts();
  }}
  function renderItemHierarchy() {{
    itemRows.forEach((row) => {{
      if (row.classList.contains('ratio-row')) {{
        row.hidden = false;
        return;
      }}
      const visibleAmountCells = Array.from(row.querySelectorAll('td.amount-column'))
        .filter((cell) => !cell.hidden);
      const allVisibleAmountsEmpty = visibleAmountCells.length > 0
        && visibleAmountCells.every((cell) => {{
          const amount = cell.dataset.amount.trim();
          return amount === '' || Number(amount) === 0;
        }});
      if (row.classList.contains('other-profit-loss-detail')) {{
        let parentId = (row.dataset.parentId || row.dataset.itemId.slice(0, -2));
        let hidden = allVisibleAmountsEmpty || !otherProfitLossExpanded;
        while (!hidden && parentId !== '') {{
          if (collapsedItems.has(parentId)) {{
            hidden = true;
            break;
          }}
          parentId = parentId.slice(0, -2);
        }}
        row.hidden = hidden;
        return;
      }}
      let parentId = (row.dataset.parentId || row.dataset.itemId.slice(0, -2));
      const alwaysVisible = row.dataset.itemId === 'is.EPS';
      let hidden = allVisibleAmountsEmpty && !alwaysVisible;
      while (parentId !== '') {{
        if (collapsedItems.has(parentId)) {{
          hidden = true;
          break;
        }}
        parentId = parentId.slice(0, -2);
      }}
      row.hidden = hidden;
    }});
    itemToggles.forEach((toggle) => {{
      const itemId = toggle.dataset.itemToggle;
      const collapsed = collapsedItems.has(itemId);
      toggle.setAttribute('aria-expanded', String(!collapsed));
    }});
    const allExpanded = Array.from(itemToggles).every((toggle) =>
      !collapsedItems.has(toggle.dataset.itemToggle)
    ) && (!otherProfitLossToggle || otherProfitLossExpanded);
    if (hierarchyToggleAll) {{
      const label = allExpanded ? collapseAllLabel : expandAllLabel;
      hierarchyToggleAll.setAttribute('aria-label', label);
      hierarchyToggleAll.title = label;
      hierarchyToggleAll.setAttribute('aria-expanded', String(allExpanded));
    }}
  }}
  const collapsedItems = new Set({json.dumps(['cf.investing', 'cf.financing'] if statement == "cash_flow_statement" else ['is.InvestmentIncome', 'is.NetProfit', 'is.OCI', 'is.TCI', 'is.TotalCosts.FinancialExpenses'] if statement == "income_statement" else ['bs.Asset.Current.28', 'bs.Asset.NonCurrent', 'bs.Liability', 'bs.Equity'] if statement == "balance_sheet" else [])});
  let otherProfitLossExpanded = false;
  const otherProfitLossToggle = document.querySelector('[data-other-profit-loss-toggle]');
  hierarchyToggleAll?.addEventListener('click', () => {{
    const allExpanded = Array.from(itemToggles).every((toggle) =>
      !collapsedItems.has(toggle.dataset.itemToggle)
    ) && (!otherProfitLossToggle || otherProfitLossExpanded);
    if (allExpanded) {{
      itemToggles.forEach((toggle) => collapsedItems.add(toggle.dataset.itemToggle));
      otherProfitLossExpanded = false;
    }} else {{
      collapsedItems.clear();
      otherProfitLossExpanded = true;
    }}
    if (otherProfitLossToggle) {{
      otherProfitLossToggle.setAttribute('aria-expanded', String(otherProfitLossExpanded));
    }}
    renderItemHierarchy();
  }});
  otherProfitLossToggle?.addEventListener('click', () => {{
    otherProfitLossExpanded = !otherProfitLossExpanded;
    otherProfitLossToggle.setAttribute('aria-expanded', String(otherProfitLossExpanded));
    renderItemHierarchy();
  }});
  itemToggles.forEach((toggle) => {{
    toggle.addEventListener('click', () => {{
      const itemId = toggle.dataset.itemToggle;
      if (collapsedItems.has(itemId)) collapsedItems.delete(itemId);
      else collapsedItems.add(itemId);
      renderItemHierarchy();
    }});
  }});
  const trendToggles = document.querySelectorAll('[data-trend-toggle]');
  const trendModal = document.getElementById('trend-modal');
  const trendModalChartHost = document.getElementById('trend-modal-chart-host');
  const trendModalCloseButtons = document.querySelectorAll('[data-trend-modal-close]');
  let activeTrendItemId = null;
  const originalTrendParents = new Map();
  const svgNamespace = 'http://www.w3.org/2000/svg';
  const ratioEquationTooltip = document.createElement('div');
  ratioEquationTooltip.className = 'ratio-equation-tooltip';
  ratioEquationTooltip.setAttribute('role', 'dialog');
  ratioEquationTooltip.setAttribute('aria-label', '{escape("比率计算公式" if language == "zh" else "Ratio calculation equation", quote=True)}');
  ratioEquationTooltip.hidden = true;
  const ratioEquationTooltipCopy = document.createElement('button');
  ratioEquationTooltipCopy.type = 'button';
  ratioEquationTooltipCopy.className = 'ratio-equation-tooltip-copy';
  ratioEquationTooltipCopy.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><rect x="6.5" y="6.5" width="9" height="10" rx="1.8"></rect><path d="M12.5 6.5V4.8A1.8 1.8 0 0 0 10.7 3H5.3a1.8 1.8 0 0 0-1.8 1.8v7.4A1.8 1.8 0 0 0 5.3 14h1.2"></path></svg>';
  ratioEquationTooltipCopy.setAttribute('aria-label', '{escape("复制计算公式" if language == "zh" else "Copy calculation equation", quote=True)}');
  const ratioEquationTooltipText = document.createElement('span');
  ratioEquationTooltipText.className = 'ratio-equation-tooltip-text';
  const ratioEquationCopyNotice = document.createElement('span');
  ratioEquationCopyNotice.className = 'ratio-equation-copy-notice';
  ratioEquationCopyNotice.setAttribute('role', 'status');
  ratioEquationCopyNotice.setAttribute('aria-live', 'polite');
  ratioEquationTooltip.append(ratioEquationTooltipText, ratioEquationTooltipCopy, ratioEquationCopyNotice);
  document.body.append(ratioEquationTooltip);
  let ratioEquationCopyNoticeTimer;
  ratioEquationTooltipCopy.addEventListener('click', async (event) => {{
    event.stopPropagation();
    try {{
      await navigator.clipboard.writeText(ratioEquationTooltipText.textContent || '');
      ratioEquationCopyNotice.textContent = '已复制';
      ratioEquationCopyNotice.classList.add('is-visible');
      window.clearTimeout(ratioEquationCopyNoticeTimer);
      ratioEquationCopyNoticeTimer = window.setTimeout(() => ratioEquationCopyNotice.classList.remove('is-visible'), 1600);
    }} catch {{
      ratioEquationCopyNotice.textContent = '{escape("复制失败" if language == "zh" else "Copy failed", quote=True)}';
      ratioEquationCopyNotice.classList.add('is-visible');
      window.clearTimeout(ratioEquationCopyNoticeTimer);
      ratioEquationCopyNoticeTimer = window.setTimeout(() => ratioEquationCopyNotice.classList.remove('is-visible'), 1600);
    }}
  }});
  let ratioEquationTooltipHideTimer;
  ratioEquationTooltip.addEventListener('mouseenter', () => window.clearTimeout(ratioEquationTooltipHideTimer));
  ratioEquationTooltip.addEventListener('mouseleave', () => {{
    ratioEquationTooltipHideTimer = window.setTimeout(() => {{ ratioEquationTooltip.hidden = true; }}, 600);
  }});
  document.querySelectorAll('.ratio-equation-trigger').forEach((button) => button.addEventListener('click', (event) => {{
    event.stopPropagation();
    const cell = button.closest('[data-ratio-equation]');
    if (!cell) return;
    const anchor = cell.closest('tr').dataset.itemId + ':' + cell.dataset.reportingDate;
    if (!ratioEquationTooltip.hidden && ratioEquationTooltip.dataset.anchor === anchor) {{
      ratioEquationTooltip.hidden = true;
      return;
    }}
    ratioEquationTooltipText.textContent = cell.dataset.ratioEquation || '';
    ratioEquationTooltip.dataset.anchor = anchor;
    ratioEquationTooltip.hidden = false;
    const bounds = button.getBoundingClientRect();
    const tooltipWidth = ratioEquationTooltip.offsetWidth;
    const left = Math.max(12, Math.min(window.innerWidth - tooltipWidth - 12, bounds.left + bounds.width / 2 - tooltipWidth / 2));
    const top = bounds.bottom + ratioEquationTooltip.offsetHeight + 12 <= window.innerHeight
      ? bounds.bottom + 8
      : Math.max(12, bounds.top - ratioEquationTooltip.offsetHeight - 8);
    ratioEquationTooltip.style.left = left + 'px';
    ratioEquationTooltip.style.top = top + 'px';
  }}));
  document.addEventListener('click', (event) => {{
    const target = event.target instanceof Element ? event.target : null;
    if (!target?.closest('.ratio-equation-trigger, .ratio-equation-tooltip')) ratioEquationTooltip.hidden = true;
  }});
  document.addEventListener('keydown', (event) => {{
    if (event.key === 'Escape') ratioEquationTooltip.hidden = true;
  }});
  function appendSvgElement(svg, tagName, attributes, textContent) {{
    const element = document.createElementNS(svgNamespace, tagName);
    Object.entries(attributes).forEach(([name, value]) => element.setAttribute(name, String(value)));
    if (textContent !== undefined) element.textContent = textContent;
    svg.append(element);
    return element;
  }}
  function renderTrendChart(itemId) {{
    const row = document.querySelector('tr[data-item-id="' + itemId + '"]');
    const svg = document.querySelector('[data-trend-chart="' + itemId + '"]');
    if (!row || !svg) return;
    const cells = Array.from(row.querySelectorAll('td.amount-column'))
      .filter((cell) => !cell.hidden
        && (svg.dataset.trendAnnualOnly !== 'true' || (cell.dataset.reportingDate || '').endsWith('-12-31')))
      .reverse();
    const dates = cells.map((cell) => cell.dataset.reportingDate || '');
    const formatPeriodLabel = (date) => (activePeriodEnding === '12-31' || svg.dataset.trendAnnualOnly === 'true')
      ? date.slice(0, 4)
      : date.slice(2).replaceAll('-', '/');
    const values = cells.map((cell) => {{
      const raw = Number(cell.dataset.amount);
      return Number.isFinite(raw) && cell.dataset.amount !== '' ? raw : null;
    }});
    const grossMargins = cells.map((cell) => {{
      const raw = Number(cell.dataset.grossMargin);
      return Number.isFinite(raw) && cell.dataset.grossMargin !== '' ? raw : null;
    }});
    const valid = values.filter((value) => value !== null);
    svg.replaceChildren();
    if (!valid.length) {{
      appendSvgElement(svg, 'text', {{ x: 32, y: 32 }}, '—');
      if (dates.length) appendSvgElement(svg, 'text', {{ x: 537.5, y: 286, 'text-anchor': 'middle' }}, formatPeriodLabel(dates[dates.length - 1]));
      return;
    }}
    const perShare = cells.some((cell) => cell.dataset.perShare === 'true');
    const isRatioChart = svg.dataset.trendRatio === 'true';
    const unit = isRatioChart ? (svg.dataset.trendUnit || '') : perShare ? '元/股' : unitSelect.value;
    const showDecimals = decimalsToggle.checked;
    const isGrossProfit = itemId === '{CALCULATED_GROSS_PROFIT_ID}';
    const isNetProfit = itemId === 'is.NetProfit';
    const isOperatingProfit = itemId === 'is.OperatingProfit';
    const hasMarginSeries = isGrossProfit || isNetProfit || isOperatingProfit;
    const width = 1075;
    const height = 320;
    const padding = 42;
    const plotTop = 58;
    const bottom = height - 56;
    const axisRight = width - 24;
    const scaleFactor = perShare || isRatioChart ? 1 : units[unit];
    const dataMin = Math.min(0, ...valid) / scaleFactor;
    const dataMax = Math.max(0, ...valid) / scaleFactor;
    const dataRange = dataMax - dataMin || 1;
    const rawTickStep = dataRange / 5;
    const tickMagnitude = 10 ** Math.floor(Math.log10(rawTickStep));
    const normalizedTickStep = rawTickStep / tickMagnitude;
    const niceTickMultiplier = normalizedTickStep <= 1 ? 1 : normalizedTickStep <= 2 ? 2 : normalizedTickStep <= 2.5 ? 2.5 : normalizedTickStep <= 5 ? 5 : 10;
    let tickStep = niceTickMultiplier * tickMagnitude;
    let axisMinDisplay = Math.floor(dataMin / tickStep) * tickStep;
    let axisMaxDisplay = Math.ceil(dataMax / tickStep - 1e-12) * tickStep;
    while (Math.round((axisMaxDisplay - axisMinDisplay) / tickStep) + 1 > 6) {{
      const stepMagnitude = 10 ** Math.floor(Math.log10(tickStep));
      const normalizedStep = tickStep / stepMagnitude;
      tickStep = (normalizedStep < 1.5 ? 2 : normalizedStep < 3.5 ? 5 : 10) * stepMagnitude;
      axisMinDisplay = Math.floor(dataMin / tickStep) * tickStep;
      axisMaxDisplay = Math.ceil(dataMax / tickStep - 1e-12) * tickStep;
    }}
    const axisMin = axisMinDisplay * scaleFactor;
    const axisMax = axisMaxDisplay * scaleFactor;
    const range = axisMax - axisMin || scaleFactor;
    const yFor = (value) => bottom - ((value - axisMin) / range) * (bottom - plotTop);
    const spacing = (width - padding * 2) / Math.max(values.length, 1);
    const zeroY = yFor(0);
    const formatValue = (value) => {{
      const displayValue = value / (perShare || isRatioChart ? 1 : units[unit]);
      return displayValue.toLocaleString(undefined, {{
        minimumFractionDigits: isRatioChart || perShare || showDecimals ? 2 : 0,
        maximumFractionDigits: perShare ? 4 : isRatioChart || showDecimals ? 2 : 0,
      }});
    }};
    const chartWrap = svg.closest('.trend-chart-wrap');
    chartWrap?.querySelector('.trend-hover-tooltip')?.remove();
    const tooltip = document.createElement('div');
    tooltip.className = 'trend-hover-tooltip';
    tooltip.setAttribute('role', 'tooltip');
    const tooltipValue = document.createElement('span');
    tooltipValue.className = 'trend-hover-tooltip-value';
    const tooltipDate = document.createElement('span');
    tooltipDate.className = 'trend-hover-tooltip-date';
    const tooltipMargin = document.createElement('span');
    tooltipMargin.className = 'trend-hover-tooltip-margin';
    if (hasMarginSeries) tooltip.append(tooltipValue, tooltipDate, tooltipMargin);
    else tooltip.append(tooltipValue, tooltipDate);
    chartWrap?.append(tooltip);
    const hideTrendTooltip = () => tooltip.classList.remove('visible');
    const showTrendTooltip = (pointElement, value, date, marginOnly = false) => {{
      if (!chartWrap) return;
      tooltipValue.textContent = marginOnly ? value.toFixed(2) + '%' : formatValue(value) + ' ' + unit;
      tooltipDate.textContent = date;
      const pointIndex = dates.indexOf(date);
      if (!marginOnly && hasMarginSeries && grossMargins[pointIndex] !== null) {{
        tooltipMargin.textContent = grossMargins[pointIndex].toFixed(2) + '%';
        tooltipValue.append(' ', tooltipMargin);
      }}
      tooltip.classList.add('visible');
      const pointBox = pointElement.getBoundingClientRect();
      const wrapBox = chartWrap.getBoundingClientRect();
      const halfWidth = tooltip.offsetWidth / 2;
      const centerX = pointBox.left - wrapBox.left + pointBox.width / 2;
      tooltip.style.left = Math.max(halfWidth + 8, Math.min(wrapBox.width - halfWidth - 8, centerX)) + 'px';
      tooltip.style.top = (pointBox.top - wrapBox.top) + 'px';
    }};
    const trendStockLabel = svg.dataset.trendStock || '';
    appendSvgElement(svg, 'text', {{ class: 'trend-chart-title', x: padding, y: 24 }}, trendStockLabel + ' · ' + (svg.dataset.trendLabel || ''));
    appendSvgElement(svg, 'text', {{ class: 'trend-chart-unit', x: padding, y: 43, 'text-anchor': 'start' }}, '单位：' + unit);
    appendSvgElement(svg, 'line', {{ class: 'trend-axis', x1: padding, x2: padding, y1: plotTop, y2: bottom }});
    appendSvgElement(svg, 'line', {{ class: 'trend-axis', x1: padding, x2: axisRight, y1: zeroY, y2: zeroY }});
    const tickCount = Math.round((axisMaxDisplay - axisMinDisplay) / tickStep) + 1;
    for (let tickIndex = 0; tickIndex < tickCount; tickIndex += 1) {{
      const tickValue = axisMinDisplay + tickIndex * tickStep;
      const gridValue = tickValue * scaleFactor;
      const gridY = yFor(gridValue);
      if (Math.abs(gridY - zeroY) > 1) appendSvgElement(svg, 'line', {{ class: 'trend-grid', x1: padding, x2: axisRight, y1: gridY, y2: gridY }});
      appendSvgElement(svg, 'text', {{ x: padding - 10, y: gridY + 4, 'text-anchor': 'end' }}, tickValue.toLocaleString(undefined, {{ maximumFractionDigits: tickStep < 1 ? 2 : 0 }}));
    }}
    const points = values.map((value, index) => value === null ? null : ({{ x: padding + (index + 0.5) * spacing, y: yFor(value) }}));
    const linePoints = points.filter((point) => point !== null);
    if (linePoints.length > 1) {{
      const linePath = linePoints.map((point, index) => (index === 0 ? 'M' : 'L') + ' ' + point.x + ' ' + point.y).join(' ');
      const areaPath = linePath + ' L ' + linePoints[linePoints.length - 1].x + ' ' + zeroY + ' L ' + linePoints[0].x + ' ' + zeroY + ' Z';
      const defs = appendSvgElement(svg, 'defs', {{}});
      const gradient = appendSvgElement(defs, 'linearGradient', {{ id: 'trend-gradient-' + itemId, x1: '0', x2: '0', y1: '0', y2: '1' }});
      appendSvgElement(gradient, 'stop', {{ offset: '0%', 'stop-color': 'var(--accent)', 'stop-opacity': '.24' }});
      appendSvgElement(gradient, 'stop', {{ offset: '100%', 'stop-color': 'var(--accent)', 'stop-opacity': '.03' }});
      appendSvgElement(svg, 'path', {{ class: 'trend-area', d: areaPath, fill: 'url(#trend-gradient-' + itemId + ')' }});
      appendSvgElement(svg, 'path', {{ class: 'trend-line', d: linePath }});
    }}
    let marginPoints = [];
    if (hasMarginSeries) {{
      const validGrossMargins = grossMargins.filter((margin) => margin !== null);
      const observedMarginMax = validGrossMargins.length ? Math.max(...validGrossMargins) : 0;
      const observedMarginMin = validGrossMargins.length ? Math.min(...validGrossMargins) : 0;
      const marginAxisMax = Math.max(20, Math.ceil(observedMarginMax / 5) * 5);
      const marginAxisMin = Math.min(0, Math.floor(observedMarginMin / 5) * 5);
      const marginYFor = (margin) => margin >= 0
        ? zeroY - (Math.min(marginAxisMax, margin) / marginAxisMax) * (zeroY - plotTop)
        : zeroY + (Math.max(marginAxisMin, margin) / marginAxisMin) * (bottom - zeroY);
      appendSvgElement(svg, 'line', {{ class: 'trend-margin-axis', x1: axisRight, x2: axisRight, y1: plotTop, y2: bottom }});
      [0, marginAxisMax / 2, marginAxisMax].forEach((margin) => appendSvgElement(svg, 'text', {{ class: 'trend-margin-label', x: axisRight + 10, y: marginYFor(margin) + 4, 'text-anchor': 'start' }}, margin + '%'));
      const marginLabel = isNetProfit
        ? '{escape("净利率" if language == "zh" else "Net margin")}'
        : isOperatingProfit
          ? '{escape("营业利润率" if language == "zh" else "Operating margin")}'
          : '{escape("毛利率" if language == "zh" else "Gross margin")}';
      appendSvgElement(svg, 'text', {{ class: 'trend-margin-label', x: axisRight, y: 43, 'text-anchor': 'end' }}, marginLabel);
      marginPoints = grossMargins.map((margin, index) => margin === null ? null : ({{ x: padding + (index + 0.5) * spacing, y: marginYFor(margin) }}));
      const marginLinePoints = marginPoints.filter((point) => point !== null);
      if (marginLinePoints.length > 1) {{
        const marginLinePath = marginLinePoints.map((point, index) => (index === 0 ? 'M' : 'L') + ' ' + point.x + ' ' + point.y).join(' ');
        appendSvgElement(svg, 'path', {{ class: 'trend-margin-line', d: marginLinePath }});
      }}
      marginPoints.forEach((point, index) => {{
        if (point === null) return;
        const marginPointElement = appendSvgElement(svg, 'circle', {{ class: 'trend-margin-point', cx: point.x, cy: point.y, r: 3, tabindex: '0', 'aria-label': dates[index] + ': ' + grossMargins[index].toFixed(2) + '%' }});
        marginPointElement.addEventListener('mouseenter', () => showTrendTooltip(marginPointElement, values[index], dates[index]));
        marginPointElement.addEventListener('mouseleave', hideTrendTooltip);
        marginPointElement.addEventListener('focus', () => showTrendTooltip(marginPointElement, values[index], dates[index]));
        marginPointElement.addEventListener('blur', hideTrendTooltip);
      }});
    }}
    let latestIndex = -1;
    values.forEach((value, index) => {{ if (value !== null) latestIndex = index; }});
    const visiblePointLabelIndices = new Set();
    const visibleDateLabelIndices = new Set();
    if (dates.length) {{
      visibleDateLabelIndices.add(0);
      visibleDateLabelIndices.add(dates.length - 1);
    }}
    const validPointCount = values.filter((value) => value !== null).length;
    if (validPointCount <= 12) {{
      values.forEach((value, index) => {{
        visibleDateLabelIndices.add(index);
        if (value !== null) visiblePointLabelIndices.add(index);
      }});
    }} else {{
      let pointsFromLatest = 0;
      for (let index = latestIndex; index >= 0; index -= 1) {{
        if (values[index] === null) continue;
        if (pointsFromLatest % 4 === 0) {{
          visiblePointLabelIndices.add(index);
          visibleDateLabelIndices.add(index);
        }}
        pointsFromLatest += 1;
      }}
    }}
    const pointLabelBounds = [];
    const amountLabelsByIndex = new Map();
    values.forEach((value, index) => {{
      const point = points[index];
      if (visibleDateLabelIndices.has(index)) appendSvgElement(svg, 'text', {{ x: padding + (index + 0.5) * spacing, y: bottom + 22, 'text-anchor': 'middle' }}, formatPeriodLabel(dates[index]));
      if (value === null) return;
      const pointElement = appendSvgElement(svg, 'circle', {{ class: 'trend-point', cx: point.x, cy: point.y, r: 3.5, tabindex: '0', 'aria-label': dates[index] + ': ' + formatValue(value) + ' ' + unit }});
      pointElement.addEventListener('mouseenter', () => showTrendTooltip(pointElement, value, dates[index]));
      pointElement.addEventListener('mouseleave', hideTrendTooltip);
      pointElement.addEventListener('focus', () => showTrendTooltip(pointElement, value, dates[index]));
      pointElement.addEventListener('blur', hideTrendTooltip);
      if (visiblePointLabelIndices.has(index)) {{
        const valueLabel = appendSvgElement(svg, 'text', {{ class: 'trend-point-label', x: point.x, y: point.y - 14, 'text-anchor': 'middle' }}, formatValue(value) + (unit === '%' ? '%' : ''));
        amountLabelsByIndex.set(index, {{ element: valueLabel, boundsIndex: pointLabelBounds.length }});
        pointLabelBounds.push(valueLabel.getBBox());
      }}
    }});
    if (hasMarginSeries) {{
      const occupiedLabelBounds = [...pointLabelBounds];
      const marginLabelsBelowPoint = new Set();
      const overlapsLabel = (candidate) => occupiedLabelBounds.some((occupied) =>
        candidate.x < occupied.x + occupied.width + 3
        && candidate.x + candidate.width + 3 > occupied.x
        && candidate.y < occupied.y + occupied.height + 3
        && candidate.y + candidate.height + 3 > occupied.y
      );
      grossMargins.forEach((margin, index) => {{
        const point = marginPoints[index];
        if (margin === null || point === null || !visiblePointLabelIndices.has(index)) return;
        const label = appendSvgElement(svg, 'text', {{ class: 'trend-margin-label', x: point.x, y: point.y - 8, 'text-anchor': 'middle' }}, margin.toFixed(2) + '%');
        const amountLabelEntry = amountLabelsByIndex.get(index);
        const amountLabel = amountLabelEntry?.element;
        const amountPoint = points[index];
        if (amountLabel && amountPoint) {{
          const marginLabelBounds = label.getBBox();
          const amountLabelBounds = amountLabel.getBBox();
          const labelsOverlap = marginLabelBounds.x < amountLabelBounds.x + amountLabelBounds.width + 3
            && marginLabelBounds.x + marginLabelBounds.width + 3 > amountLabelBounds.x
            && marginLabelBounds.y < amountLabelBounds.y + amountLabelBounds.height + 3
            && marginLabelBounds.y + marginLabelBounds.height + 3 > amountLabelBounds.y;
          const pointsClose = Math.abs(point.x - amountPoint.x) < 32 && Math.abs(point.y - amountPoint.y) < 36;
          if ((labelsOverlap || pointsClose) && point.y > amountPoint.y) {{
            marginLabelsBelowPoint.add(index);
          }} else if (labelsOverlap || pointsClose) {{
            amountLabel.setAttribute('y', amountPoint.y + 18);
            const updatedBounds = amountLabel.getBBox();
            pointLabelBounds[amountLabelEntry.boundsIndex] = updatedBounds;
            occupiedLabelBounds[amountLabelEntry.boundsIndex] = updatedBounds;
          }}
        }}
        if (marginLabelsBelowPoint.has(index)) {{
          label.setAttribute('y', point.y + 18);
          occupiedLabelBounds.push(label.getBBox());
          return;
        }}
        let placed = false;
        const horizontalOffsets = [0, -10, 10, -20, 20];
        for (let lift = 0; lift <= 56 && !placed; lift += 14) {{
          for (const offset of horizontalOffsets) {{
            const x = point.x + offset;
            const y = point.y - 8 - lift;
            label.setAttribute('x', x);
            label.setAttribute('y', y);
            const bounds = label.getBBox();
            const insidePlot = bounds.x >= padding - 2 && bounds.x + bounds.width <= axisRight + 2;
            if (insidePlot && bounds.y >= plotTop - 2 && !overlapsLabel(bounds)) {{
              occupiedLabelBounds.push(bounds);
              placed = true;
              break;
            }}
          }}
        }}
        if (!placed) {{
          label.setAttribute('x', point.x);
          label.setAttribute('y', point.y - 8);
        }}
      }});
    }}
  }}
  function renderExpandedTrendCharts() {{
    if (activeTrendItemId !== null) renderTrendChart(activeTrendItemId);
  }}
  function setTrendExpanded(itemId, expanded) {{
    const toggle = document.querySelector('[data-trend-toggle="' + itemId + '"]');
    const detail = document.querySelector('[data-trend-item-id="' + itemId + '"]');
    const detailContainer = document.querySelector('[data-trend-detail="' + itemId + '"]');
    if (!toggle || !detail || !detailContainer || !trendModal || !trendModalChartHost) return;
    if (expanded) {{
      if (activeTrendItemId !== null && activeTrendItemId !== itemId) setTrendExpanded(activeTrendItemId, false);
      originalTrendParents.set(itemId, detailContainer.parentElement);
      trendModalChartHost.append(detailContainer);
      detail.hidden = true;
      trendModal.hidden = false;
      trendModal.setAttribute('aria-hidden', 'false');
      activeTrendItemId = itemId;
    }} else {{
      const originalParent = originalTrendParents.get(itemId);
      if (originalParent) originalParent.append(detailContainer);
      detail.hidden = true;
      if (activeTrendItemId === itemId) activeTrendItemId = null;
      trendModal.hidden = true;
      trendModal.setAttribute('aria-hidden', 'true');
    }}
    toggle.setAttribute('aria-expanded', String(expanded));
    toggle.title = expanded ? '{escape("隐藏趋势" if language == "zh" else "Hide trend")}' : '{escape("查看趋势" if language == "zh" else "Show trend")}';
    toggle.classList.toggle('active', expanded);
    if (expanded) renderTrendChart(itemId);
  }}
  trendToggles.forEach((toggle) => toggle.addEventListener('click', () => {{
    const itemId = toggle.dataset.trendToggle;
    setTrendExpanded(itemId, toggle.getAttribute('aria-expanded') !== 'true');
  }}));
  trendModalCloseButtons.forEach((button) => button.addEventListener('click', () => {{
    if (activeTrendItemId !== null) setTrendExpanded(activeTrendItemId, false);
  }}));
  document.addEventListener('keydown', (event) => {{
    if (event.key === 'Escape' && activeTrendItemId !== null) setTrendExpanded(activeTrendItemId, false);
  }});
  document.addEventListener('click', (event) => {{
    const target = event.target instanceof Element ? event.target : null;
    if (target && (target.closest('.trend-modal-dialog') || target.closest('.trend-chart-wrap') || target.closest('[data-trend-toggle]'))) return;
    if (activeTrendItemId !== null) setTrendExpanded(activeTrendItemId, false);
  }});
  function renderAmounts() {{
    const unit = unitSelect.value;
    const showDecimals = decimalsToggle.checked;
    const dateColumnWidth = Math.max({110 if language == 'zh' else 136}, showDecimals && unit === '元' ? 140 : (unit === '百万元' || unit === '亿元' ? 110 : 120));
    const table = document.querySelector('.table-wrap table');
    if (table) table.style.setProperty('--date-column-min-width', `${{dateColumnWidth}}px`);
    resizeDateColumns();
    document.querySelectorAll('[data-amount]').forEach((cell) => {{
      if (cell.dataset.ratio === 'true') return;
      const raw = Number(cell.dataset.amount);
      if (!Number.isFinite(raw)) return;
      if (raw === 0) {{
        cell.textContent = cell.dataset.zeroDisplay === 'blank' ? '\u00a0' : '—';
        return;
      }}
      const perShare = cell.dataset.perShare === 'true';
      const value = raw / (perShare ? 1 : units[unit]);
      cell.textContent = value.toLocaleString(undefined, {{
        minimumFractionDigits: showDecimals ? 2 : 0,
        maximumFractionDigits: perShare ? 4 : showDecimals ? 2 : 0,
      }});
    }});
    renderExpandedTrendCharts();
  }}
  periodButtons.forEach((button) => {{
    button.addEventListener('click', () => {{
      const ending = button.dataset.periodEnding;
      localStorage.setItem(periodEndingPreferenceKey, ending);
      renderPeriods(ending);
    }});
  }});
  document.querySelectorAll('.statement-tabs a').forEach((link) => {{
    link.addEventListener('click', () => {{
      sessionStorage.setItem(statementScrollPreferenceKey, String(window.scrollY));
    }});
    link.addEventListener('pointerenter', () => {{
      if (navigator.connection && navigator.connection.saveData) return;
      if (link.dataset.prefetched) return;
      link.dataset.prefetched = 'true';
      const prefetch = document.createElement('link');
      prefetch.rel = 'prefetch';
      prefetch.href = link.href;
      document.head.appendChild(prefetch);
    }}, {{ once: true }});
  }});
  function restoreStatementScroll() {{
    const storedScroll = sessionStorage.getItem(statementScrollPreferenceKey);
    if (storedScroll === null) return;
    const scrollY = Number(storedScroll);
    sessionStorage.removeItem(statementScrollPreferenceKey);
    if (!Number.isFinite(scrollY)) return;
    requestAnimationFrame(() => requestAnimationFrame(() => window.scrollTo(0, scrollY)));
  }}
  window.addEventListener('pageshow', restoreStatementScroll);
  restoreStatementScroll();
  unitSelect.addEventListener('change', () => {{
    localStorage.setItem(amountUnitPreferenceKey, unitSelect.value);
    renderAmounts();
  }});
  decimalsToggle.addEventListener('change', () => {{
    localStorage.setItem(showDecimalsPreferenceKey, String(decimalsToggle.checked));
    renderAmounts();
  }});
  const storedUnit = localStorage.getItem(amountUnitPreferenceKey);
  if (storedUnit && Object.prototype.hasOwnProperty.call(units, storedUnit)) {{
    unitSelect.value = storedUnit;
  }}
  const storedDecimals = localStorage.getItem(showDecimalsPreferenceKey);
  if (storedDecimals === 'true' || storedDecimals === 'false') {{
    decimalsToggle.checked = storedDecimals === 'true';
  }}
  const storedEnding = localStorage.getItem(periodEndingPreferenceKey);
  const validEnding = Array.from(periodButtons).some((button) => button.dataset.periodEnding === storedEnding);
  renderPeriods(validEnding ? storedEnding : '');
  renderItemHierarchy();
  renderAmounts();
  window.addEventListener('resize', () => {{
    resizeDateColumns();
  }});
</script>
</body></html>"""
    return HTMLResponse(html, headers={"X-Content-Type-Options": "nosniff"})

@router.get("/line-item-chart")
def get_line_item_chart(stock_code: str | None = Query(default=None, pattern=r"^\d{6}$")) -> list[dict[str, str | None]]:
    """Return the financial statement line-item chart as JSON."""
    chart = _line_item_chart_for_stock(stock_code or "")
    return [
        {
            "item_id": item.item_id,
            "name_cn": item.name,
        }

        for item in chart._items_by_id.values()
    ]

@router.get("/balance_sheet_items")
def get_balance_sheet_stock_codes() -> list[dict]:
    """List stocks that have stored balance-sheet items and their report counts."""
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            return storage.get_balance_sheet_stock_codes()
        except Exception as exc:
            _logger().warning("Unable to fetch balance-sheet stock codes", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch stock codes") from exc


@router.get("/balance_sheet_items/{stock_code}")
def get_balance_sheet_items(stock_code: str) -> list[dict]:
    """Return all balance-sheet items stored for a stock code."""
    storage = _storage_factory()
    if not storage.database_url:
        _logger().warning(f"DATABASE_URL is not configured")
        raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")

    _logger().info(f"get_balance_sheet_items {stock_code}")
    try:
        with storage:
            return _add_missing_balance_sheet_subtotals(
                storage.get_balance_sheet_items(stock_code), stock_code
            )
    except Exception as exc:
        _logger().warning(f"database connect error:{exc}")
        raise HTTPException(
            status_code=503,
            detail="Unable to fetch balance-sheet items",
        ) from exc

@router.get("/income_statement_items")
def get_income_statement_stock_codes() -> list[dict]:
    return get_statement_stock_codes("income_statement")


@router.get("/cash_flow_statement_items")
def get_cash_flow_statement_stock_codes() -> list[dict]:
    return get_statement_stock_codes("cash_flow_statement")


def get_statement_stock_codes(statement: str) -> list[dict]:
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            return storage.get_statement_stock_codes(statement)
        except Exception as exc:
            _logger().warning("Unable to fetch statement stock codes", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch stock codes") from exc


@router.get("/income_statement_items/{stock_code}")
def get_income_statement_items(stock_code: str) -> list[dict]:
    return get_statement_items("income_statement", stock_code)


@router.get("/cash_flow_statement_items/{stock_code}")
def get_cash_flow_statement_items(stock_code: str) -> list[dict]:
    return get_statement_items("cash_flow_statement", stock_code)


def get_statement_items(statement: str, stock_code: str) -> list[dict]:
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            items = storage.get_statement_items(statement, stock_code)
            if statement == "balance_sheet":
                return _add_missing_balance_sheet_subtotals(items, stock_code)
            return items
        except Exception as exc:
            _logger().warning("Unable to fetch statement items", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch statement items") from exc


def source_pdf_path(local_path):
    if not local_path:
        raise HTTPException(status_code=404, detail="Source PDF is unavailable")
    path = (_project_dir_provider() / local_path).resolve()
    if not path.is_relative_to((_project_dir_provider() / "reports").resolve()):
        raise HTTPException(status_code=403, detail="Source is outside report directories")
    if path.suffix.lower() != ".pdf" or not path.is_file():
        raise HTTPException(status_code=404, detail="Source PDF is unavailable")
    return path


@router.get("/balance_sheet_items/{stock_code}/{reporting_date}/{item_id}/source")
def get_item_source(stock_code: str, reporting_date: str, item_id: str):
    item_id = canonical_item_id(item_id)
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            record = storage.get_balance_sheet_source(stock_code, reporting_date, item_id)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except Exception as error:
            _logger().warning("Unable to resolve source report", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to resolve source report") from error
    if not record:
        raise HTTPException(status_code=404, detail="No source PDF registered for this report version")
    download_url = record.get("download_url")
    parsed_url = urlsplit(download_url or "")
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        download_url = None
    fallback = {"pdf_hash": record["pdf_hash"], "download_url": download_url}
    try:
        path = source_pdf_path(record["local_path"])
        source = locate_source(record, item_id, path, _source_cache_dir_provider())
    except HTTPException as error:
        raise HTTPException(status_code=error.status_code, detail={"message": error.detail, **fallback}) from error
    except (OSError, ValueError, RuntimeError) as error:
        raise HTTPException(status_code=409, detail={"message": str(error), **fallback}) from error
    page_url = f"/report-source/{source['pdf_hash']}/page/{source['page_number']}.png"
    source["page_image_url"] = page_url
    source["image_url"] = f"{page_url}?top={source['excerpt_top']}&bottom={source['excerpt_bottom']}"
    source["download_url"] = download_url
    return source


@router.get("/report-source/{pdf_hash}/page/{page_number}.png")
def get_source_image(pdf_hash: str, page_number: int,
                     width: int = Query(default=960, ge=960, le=1600),
                     top: float = Query(default=0, ge=0, le=1),
                     bottom: float = Query(default=1, ge=0, le=1)):
    if not re.fullmatch(r"[a-f0-9]{32}", pdf_hash) or page_number < 1 or top >= bottom or width not in (960, 1600):
        raise HTTPException(status_code=422, detail="Invalid source image parameters")
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            local_path = storage.get_digestion_pdf_path(pdf_hash)
        except Exception as error:
            _logger().warning("Unable to fetch source PDF path", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to load source image") from error
    path = source_pdf_path(local_path)
    try:
        image_path = render_page(path, pdf_hash, page_number, _source_cache_dir_provider(),
                                 width=width, top=top, bottom=bottom)
    except (OSError, ValueError, RuntimeError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return FileResponse(image_path, media_type="image/png", headers={
        "Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/submit/")
def submit_word(data: WordInput):
    """
    API endpoint to receive a word and process it.
    This simulates receiving data from a client (like a web form).
    """
    # The data is automatically validated by Pydantic before this line runs.
    word = data.word_input
    
    _logger().info("Server received the word: %s", word)

    # Simulate successful processing
    return {
        "status": "success",
        "message": f"The word '{word}' was successfully received and processed!"
    }

RECOMMENDED_STOCK_LISTS = (
    {
        "file": "high-cash-flow-companies", "title": "高自由现金流", "category": "现金创造",
        "selection": "2025 年前 10 名 + 2024 年前 5 名，合并去重",
        "formula": "自由现金流率 =（经营现金流净额 − 长期资产购建支出）÷ 营业收入 × 100%",
        "details": "长期资产购建支出指购建固定资产、无形资产和其他长期资产支付的现金，沿用报表中的金额符号。三个输入均须完整，营业收入须大于零，按比率从高到低选取。",
        "metric": "free_cash_flow_ratio_pct",
        "title_en": "High free cash flow", "category_en": "Cash generation",
        "selection_en": "Top 10 in 2025 + top 5 in 2024, combined without duplicates",
        "formula_en": "Free cash flow margin = (operating cash flow − long-term asset purchases) ÷ revenue × 100%",
        "details_en": "Long-term asset purchases are cash paid for property, plant, equipment, intangible assets and other long-term assets, using the stored sign. All three inputs must be available and revenue must be positive. Select the highest margins.",
    },
    {
        "file": "high-net-margin-companies", "title": "高净利率", "category": "盈利能力",
        "selection": "2025 年前 10 名 + 2024 年前 5 名，合并去重",
        "formula": "净利率 = 净利润 ÷ 营业收入 × 100%",
        "details": "采用合并利润表中的净利润和营业收入。两个输入均须完整，营业收入须大于零，按净利率从高到低选取。",
        "metric": "net_margin_ratio_pct",
        "title_en": "High net margin", "category_en": "Profitability",
        "selection_en": "Top 10 in 2025 + top 5 in 2024, combined without duplicates",
        "formula_en": "Net margin = net profit ÷ revenue × 100%",
        "details_en": "Use net profit and revenue from consolidated income statements. Both inputs must be available and revenue must be positive. Select the highest net margins.",
    },
    {
        "file": "high-earnings-growth-companies", "title": "高利润增长", "category": "利润成长",
        "selection": "两年平均增速前 10 名，2023–2025 年净利润均超过 1 亿元",
        "formula": "平均增速 =（2024 年净利润同比增速 + 2025 年净利润同比增速）÷ 2",
        "details": "同比增速 =（当年净利润 − 上年净利润）÷ 上年净利润 × 100%。要求三年数据完整，且每年净利润严格大于 100,000,000 元，按两年增速的算术平均值从高到低选取。",
        "metric": "average_earnings_growth_pct",
        "title_en": "High earnings growth", "category_en": "Earnings growth",
        "selection_en": "Top 10 by average growth; annual net profit above CNY 100 million in each of 2023–2025",
        "formula_en": "Average growth = (2024 net profit growth + 2025 net profit growth) ÷ 2",
        "details_en": "YoY growth = (current-year net profit − prior-year net profit) ÷ prior-year net profit × 100%. All three years must be available, with net profit strictly above CNY 100,000,000 in each year. Rank the arithmetic mean of the two growth rates, highest first.",
    },
    {
        "file": "high-revenue-growth-companies", "title": "高营收增长", "category": "营收成长",
        "selection": "两年平均增速前 10 名，2023–2025 年营业收入均超过 1 亿元",
        "formula": "平均增速 =（2024 年营收同比增速 + 2025 年营收同比增速）÷ 2",
        "details": "同比增速 =（当年营业收入 − 上年营业收入）÷ 上年营业收入 × 100%。要求三年数据完整，且每年营业收入严格大于 100,000,000 元，按两年增速的算术平均值从高到低选取。",
        "metric": "average_revenue_growth_pct",
        "title_en": "High revenue growth", "category_en": "Revenue growth",
        "selection_en": "Top 10 by average growth; annual revenue above CNY 100 million in each of 2023–2025",
        "formula_en": "Average growth = (2024 revenue growth + 2025 revenue growth) ÷ 2",
        "details_en": "YoY growth = (current-year revenue − prior-year revenue) ÷ prior-year revenue × 100%. All three years must be available, with revenue strictly above CNY 100,000,000 in each year. Rank the arithmetic mean of the two growth rates, highest first.",
    },
    {
        "file": "high-roe-companies", "title": "高净资产收益率", "category": "资本回报",
        "selection": "2025 年前 10 名 + 2024 年前 5 名，合并去重",
        "formula": "ROE = 归母净利润 ÷ 平均归母权益 × 100%",
        "details": "平均归母权益 =（上年末归母权益 + 当年末归母权益）÷ 2。2024 年使用 2023、2024 年末权益，2025 年使用 2024、2025 年末权益。要求输入完整且平均权益大于零，按 ROE 从高到低选取。",
        "metric": "roe_pct",
        "title_en": "High return on equity", "category_en": "Return on equity",
        "selection_en": "Top 10 in 2025 + top 5 in 2024, combined without duplicates",
        "formula_en": "ROE = profit attributable to owners ÷ average equity attributable to owners × 100%",
        "details_en": "Average equity = (prior year-end equity + current year-end equity) ÷ 2, using equity attributable to owners. The 2024 ratio uses 2023/2024 equity; 2025 uses 2024/2025 equity. All inputs must be available and average equity must be positive. Select the highest ROE.",
    },
    {
        "file": "low-debt-companies", "title": "低资产负债率", "category": "财务稳健",
        "selection": "2025 年最低 10 名 + 2024 年最低 5 名，合并去重",
        "formula": "资产负债率 = 负债合计 ÷ 资产总计 × 100%",
        "details": "采用合并资产负债表中的负债合计和资产总计。两个输入均须完整，资产总计须大于零，按资产负债率从低到高选取。",
        "metric": "debt_ratio_pct",
        "title_en": "Low debt ratio", "category_en": "Financial strength",
        "selection_en": "Lowest 10 in 2025 + lowest 5 in 2024, combined without duplicates",
        "formula_en": "Debt ratio = total liabilities ÷ total assets × 100%",
        "details_en": "Use total liabilities and total assets from consolidated balance sheets. Both inputs must be available and total assets must be positive. Select the lowest liabilities-to-assets ratios.",
    },
)


def _read_stock_snapshot(path: Path) -> list[dict[str, str]]:
    """Read saved psql-style results, retaining every stock/report row."""
    columns = []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if "stock_code" in cells:
            columns = cells
        elif columns and len(cells) == len(columns):
            record = dict(zip(columns, cells))
            code = record["stock_code"]
            if re.fullmatch(r"\d{6}", code):
                records.append(record)
    if not columns:
        raise ValueError(f"Missing stock_code column in {path.name}")
    return records


def _read_recommended_stocks(path: Path) -> list[dict[str, str]]:
    """Return one saved recommendation per stock, preserving file order."""
    return list({record["stock_code"]: record for record in _read_stock_snapshot(path)}.values())


def _load_public_stock_directory() -> dict[str, str]:
    """Read searchable stock names from disk, with no database fallback."""
    snapshot = _project_dir_provider() / "top-list" / "homepage-stock-directory.txt"
    try:
        records = _read_recommended_stocks(snapshot)
    except (OSError, ValueError):
        _logger().warning("Unable to load home page stock directory snapshot", exc_info=True)
        records = []
    if records:
        return {record["stock_code"]: record.get("stock_name") or record["stock_code"] for record in records}

    directory = {}
    fallback_files = ["homepage-trends", *(screen["file"] for screen in RECOMMENDED_STOCK_LISTS)]
    for name in fallback_files:
        try:
            records = _read_recommended_stocks(_project_dir_provider() / "top-list" / f"{name}.txt")
        except (OSError, ValueError):
            continue
        directory.update({record["stock_code"]: record.get("stock_name") or record["stock_code"] for record in records})
    return dict(sorted(directory.items()))


def _load_home_trend_stocks() -> list[dict]:
    """Load annual chart values and names entirely from the exported snapshot."""
    try:
        records = _read_stock_snapshot(_project_dir_provider() / "top-list" / "homepage-trends.txt")
    except (OSError, ValueError):
        _logger().warning("Unable to load home page trend snapshot", exc_info=True)
        return []
    companies = {}
    fields = (
        "revenue", "net_profit", "operating_cash_flow", "long_term_asset_payments",
        "free_cash_flow", "revenue_growth_pct", "net_profit_growth_pct",
        "operating_cash_flow_growth_pct", "free_cash_flow_growth_pct",
    )
    for record in records:
        reporting_date = record.get("reporting_date", "")
        if not re.fullmatch(r"\d{4}-12-31", reporting_date):
            continue
        code = record["stock_code"]
        company = companies.setdefault(code, {
            "stock_code": code, "stock_name": record.get("stock_name") or code, "reports": {},
        })
        company["reports"][reporting_date] = {
            "reporting_date": reporting_date,
            **{field: record.get(field) or None for field in fields},
        }
    return [
        {**company, "reports": [report for _, report in sorted(company["reports"].items())][-10:]}
        for company in companies.values()
    ]


def _home_trend_payload(stocks: list[dict], exclude: str | None = None) -> dict:
    """Send only one randomly selected company from the local snapshot."""
    candidates = [stock for stock in stocks if stock["stock_code"] != exclude]
    return {
        "company": choice(candidates) if candidates else None,
        "can_switch": len(stocks) > 1,
    }


@router.get("/home-trends/random")
def get_random_home_trend(
    exclude: str | None = Query(default=None, pattern=r"^\d{6}$"),
) -> JSONResponse:
    """Return another company's annual trends without querying the database."""
    if not isinstance(exclude, str):
        exclude = None
    payload = _home_trend_payload(_load_home_trend_stocks(), exclude)
    if payload["company"] is None:
        raise HTTPException(status_code=404, detail="No other annual trend snapshot is available")
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


def _render_recommended_stocks(language: str = "zh") -> str:
    """Render saved stock codes, names, and metrics without database lookups."""
    blocks = []
    for screen in RECOMMENDED_STOCK_LISTS:
        copy = {field: screen[field + "_en"] if language == "en" else screen[field]
                for field in ("title", "category", "selection", "formula", "details")}
        try:
            records = _read_recommended_stocks(_project_dir_provider() / "top-list" / f'{screen["file"]}.txt')
            empty_message = "No saved results available" if language == "en" else "暂无已保存的筛选结果"
        except (OSError, ValueError):
            _logger().warning("Unable to read recommendation list %s", screen["file"], exc_info=True)
            records = []
            empty_message = "This list is temporarily unavailable" if language == "en" else "推荐名单暂时无法加载"
        is_growth = screen["metric"].startswith("average_")
        metric_columns = (
            ((("Avg. growth" if language == "en" else "平均增速"), screen["metric"]),) if is_growth else
            ((("2025" if language == "en" else "2025 年"), f'{screen["metric"]}_2025'),
             (("2024" if language == "en" else "2024 年"), f'{screen["metric"]}_2024'))
        )
        metric_heading = "".join(f"<span>{label}</span>" for label, _ in metric_columns)
        links = []
        for record in records:
            code = record["stock_code"]
            name = record.get("stock_name") or code
            metrics = "".join(
                f'<span>{escape(record.get(column, ""))}%</span>' if record.get(column) else
                '<span class="recommendation-missing">—</span>'
                for _, column in metric_columns
            )
            links.append(
                f'<a class="recommended-stock" href="/stocks/{code}/ratio-analysis?lang={language}">'
                f'<span class="recommended-stock-name"><strong>{escape(name)}</strong><small>{code}</small></span>'
                f'<span class="recommendation-metrics">{metrics}</span></a>'
            )
        stock_links = "".join(links) or f'<p class="recommendation-empty">{empty_message}</p>'
        blocks.append(
            f'<article class="recommendation-card{" recommendation-growth" if is_growth else ""}" '
            f'aria-labelledby="{screen["file"]}-title">'
            f'<div class="recommendation-category">{copy["category"]}<span>{len(records)} {"companies" if language == "en" else "家企业"}</span></div>'
            f'<h3 id="{screen["file"]}-title">{copy["title"]}</h3>'
            f'<p class="recommendation-selection">{copy["selection"]}</p>'
            f'<div class="recommendation-list-heading"><span>{"Company / code" if language == "en" else "企业 / 代码"}</span>'
            f'<span class="recommendation-metrics">{metric_heading}</span></div>'
            f'<div class="recommendation-stock-list">{stock_links}</div>'
            f'<details class="recommendation-method"><summary>{"Calculation details" if language == "en" else "查看计算口径"}</summary>'
            f'<p>{copy["formula"]}</p><p>{copy["details"]}</p></details></article>'
        )
    return "".join(blocks)


@router.get("/", response_class=HTMLResponse)
def read_root(language: Literal["zh", "en"] = Query(default="zh", alias="lang")) -> HTMLResponse:
    """Render the public home page entirely from local snapshot files."""
    if language not in ("zh", "en"):
        language = "zh"

    # Read these assets for each response so local edits are visible on page
    # refresh even when the development server does not watch report_view files.
    home_trend_styles = (PROJECT_DIR / "report_view" / "home-trends.css").read_text(encoding="utf-8")
    home_trend_script = (PROJECT_DIR / "report_view" / "home-trends.js").read_text(encoding="utf-8")
    public_styles = (PROJECT_DIR / "report_view" / "public.css").read_text(encoding="utf-8")
    home_styles = (PROJECT_DIR / "report_view" / "home.css").read_text(encoding="utf-8")

    def t(zh: str, en: str) -> str:
        return en if language == "en" else zh

    stock_directory = _load_public_stock_directory()
    recommendation_blocks = _render_recommended_stocks(language)
    trend_stocks = _load_home_trend_stocks()
    home_trend_stocks_json = json.dumps(_home_trend_payload(trend_stocks), ensure_ascii=False).replace("<", "\\u003c")
    coverage = t(
        f'可检索 <b>{len(stock_directory):,}</b> 家企业 · 年度趋势样本 <b>{len(trend_stocks):,}</b> 家',
        f'<b>{len(stock_directory):,}</b> searchable companies · <b>{len(trend_stocks):,}</b> companies with annual trends',
    )
    calculation_notes = t(
        "营业收入、净利润及经营现金流均取自合并年度报表。自由现金流 = 经营活动现金流量净额 − 购建固定资产、无形资产和其他长期资产支付的现金，支出沿用报表中的金额符号。同比 =（本年金额 − 上年金额）÷ 上年金额 × 100%；上年金额为零或缺少连续年度数据时不计算同比。金额截取两位小数，缺失值以「—」表示。",
        "Revenue, net profit and operating cash flow come from consolidated annual statements. Free cash flow = net operating cash flow − cash paid for property, plant, equipment, intangible assets and other long-term assets, using the stored sign. YoY growth = (current year − prior year) ÷ prior year × 100%. Growth is unavailable if the prior-year amount is zero or consecutive annual data is missing. Amounts are truncated to two decimals; a dash indicates missing data.",
    )
    annual_table_headers = "".join(
        f'<th scope="col">{t(zh, en)}</th>' for zh, en in (
            ("年度", "Year"), ("营业收入", "Revenue"), ("净利润", "Net profit"),
            ("经营现金流", "Operating cash flow"), ("长期资产购建支出", "Long-term asset purchases"),
            ("自由现金流", "Free cash flow"),
        )
    )

    return HTMLResponse(f"""<!doctype html>
<html lang="{t('zh-CN', 'en')}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ValuePaper · {t('上市公司财报助手', 'Financial Statement Research')}</title>
  <link rel="icon" type="image/svg+xml" href="{VALUEPAPER_FAVICON}">
  <meta name="description" content="{t('快速查看上市公司的资产负债表、利润表和现金流量表，发现更值得研究的企业。', 'Explore company financial statements, annual trends and financial screens with transparent calculations.')}">
  <link rel="alternate" hreflang="en" href="/?lang=en">
  <link rel="alternate" hreflang="zh-CN" href="/?lang=zh">
  <style>
    {public_styles}
    {home_trend_styles}
    {home_styles}
  </style>
</head>
<body>
  {_public_header(language, "/", include_search=False, include_home_link=False)}
  <main class="home-shell">
    <section class="lookup" aria-labelledby="desk-title">
      <div><h1 id="desk-title">{t('企业财报研究台', 'Company financial research')}</h1>
        <p>{coverage}</p>
      </div>
      {_public_search_form(language)}
    </section>
    <script>{PUBLIC_SEARCH_SCRIPT}</script>
    <div class="research-grid">
    <section class="home-trends" id="home-trends" data-random-url="/home-trends/random" aria-label="{t('企业年度财务趋势', 'Annual company financial trends')}">
      <div class="home-trend-heading">
        <div>
          <p class="home-trend-eyebrow">{t('企业年度趋势', 'Annual company trends')}</p>
          <h2 aria-live="polite" aria-atomic="true"><a id="home-trend-stock">{t('年度财务趋势', 'Annual financial trends')}</a><span class="home-trend-code" id="home-trend-code"></span></h2>
          <p class="home-trend-period" id="home-trend-period">{t('最近十期年报', 'Latest ten annual reports')}</p>
        </div>
        <button class="home-trend-shuffle" id="home-trend-shuffle" type="button" aria-label="{t('换一家企业查看年度财务趋势', 'Show annual trends for another company')}" disabled>
          <svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M20 7v5h-5M4 17v-5h5M6.1 7a7 7 0 0 1 11.7-1L20 9M4 15l2.2 3A7 7 0 0 0 17.9 17" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg><span data-shuffle-label>{t('切换企业', 'Another company')}</span>
        </button>
      </div>
      <p class="home-trend-status" id="home-trend-status" role="status" aria-live="polite" hidden></p>
      <div class="home-trend-grid" hidden>
        <article class="home-trend-card" data-trend-card="revenue">
          <a class="home-trend-card-heading"><span>{t('营业收入', 'Revenue')}</span><span aria-hidden="true">↗</span></a>
          <p class="home-trend-latest-label" data-latest-label></p>
          <div class="home-trend-latest-value" data-latest-value>—</div>
          <p class="home-trend-change" data-trend-change></p>
          <div class="home-trend-legend"><span><i style="--series-color: var(--accent)"></i>{t('营业收入', 'Revenue')}</span></div>
          <svg class="home-trend-chart" role="img" aria-label="{t('营业收入年度趋势', 'Annual revenue trend')}"></svg>
        </article>
        <article class="home-trend-card" data-trend-card="net_profit">
          <a class="home-trend-card-heading"><span>{t('净利润', 'Net profit')}</span><span aria-hidden="true">↗</span></a>
          <p class="home-trend-latest-label" data-latest-label></p>
          <div class="home-trend-latest-value" data-latest-value>—</div>
          <p class="home-trend-change" data-trend-change></p>
          <div class="home-trend-legend"><span><i style="--series-color: var(--accent)"></i>{t('净利润', 'Net profit')}</span></div>
          <svg class="home-trend-chart" role="img" aria-label="{t('净利润年度趋势', 'Annual net profit trend')}"></svg>
        </article>
        <article class="home-trend-card" data-trend-card="free_cash_flow">
          <a class="home-trend-card-heading"><span>{t('经营与自由现金流', 'Operating & free cash flow')}</span><span aria-hidden="true">↗</span></a>
          <p class="home-trend-latest-label" data-latest-label></p>
          <div class="home-trend-latest-value" data-latest-value>—</div>
          <p class="home-trend-change" data-trend-change></p>
          <div class="home-trend-legend"><span><i style="--series-color: var(--chart-operating)"></i>{t('经营现金流', 'Operating cash flow')}</span><span><i style="--series-color: var(--accent)"></i>{t('自由现金流', 'Free cash flow')}</span></div>
          <svg class="home-trend-chart" role="img" aria-label="{t('经营与自由现金流年度趋势', 'Annual operating and free cash flow trends')}"></svg>
        </article>
      </div>
      <p class="home-trend-empty">{t('暂时没有可展示的年度趋势数据。', 'Annual trend data is currently unavailable.')}</p>
      <details class="home-trend-data" hidden>
        <summary>{t('年度数据与计算口径', 'Annual data and calculations')}</summary>
        <p>{calculation_notes}</p>
        <div class="home-trend-table-wrap">
          <table><caption>{t('年度数据 · 单位：元', 'Annual data · CNY')}</caption><thead><tr>{annual_table_headers}</tr></thead><tbody></tbody></table>
        </div>
      </details>
      <script id="home-trend-data" type="application/json">{home_trend_stocks_json}</script>
      <noscript><p>{t('启用 JavaScript 后可查看年度趋势图并切换企业。', 'Enable JavaScript to view annual charts and switch companies.')}</p></noscript>
    </section>

    <section id="screens" aria-labelledby="recommended-stocks-title">
      <div class="screen-heading"><h2 id="recommended-stocks-title">{t('财务筛选', 'Financial screens')}</h2></div>
      <div class="recommendation-grid">{recommendation_blocks}</div>
      <p class="recommendation-note">{t('根据 2024–2025 年报筛选，按已保存名单排序。「—」表示缺少数据。', 'Selected from 2024–2025 annual reports, preserving the saved list order. A dash indicates missing data.')}</p>
    </section>
    </div>
  </main>
  {_public_data_disclaimer(language)}
  <script>{home_trend_script}</script>
</body>
</html>""")

@router.get("/health")
def health():
    return {"status": "healthy"}
