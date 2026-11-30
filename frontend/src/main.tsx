import { Fragment, StrictMode, useEffect, useMemo, useRef, useState, type FormEvent, type PointerEvent as ReactPointerEvent } from "react";
import { createRoot } from "react-dom/client";
import { trendDateLabelIndices } from "./trend-date-labels";
import { SourcePreview, type SourceSelection } from "./SourcePreview";
import "./styles.css";

type LineItem = {
  item_id: number;
  label: string;
  parent: string | null;
};

type LineItemChartResponse =
  | Array<{ item_id: number; name_en?: string; name_cn?: string }>
  | Record<string, LineItem>;

type BalanceSheetItem = {
  reporting_date: string;
  item_id: number;
  amount: number | string | null;
  report_creation_time: string;
  amount_unit?: "元" | "元/股";
};

type StockReportCount = {
  stock_code: string;
  stock_name: string | null;
  report_count: number;
  enrollment: "InProgress" | "Error" | "Done" | null;
  has_missing_reporting_dates: boolean;
};

type ReportItem = BalanceSheetItem & {
  labelCn: string;
  labelEn: string;
  indentLevel: number;
};

type GroupedReportItem = {
  item_id: number;
  label: string;
  indentLevel: number;
  amountUnit: "元" | "元/股";
  amountsByDate: Map<string, BalanceSheetItem["amount"]>;
  sourceVersionsByDate: Map<string, string>;
};

type ChartItem = {
  item_id: number;
  label: string;
  labelCn: string;
  labelEn: string;
  parent_item_id: number | null;
};

const AMOUNT_UNITS = {
  元: 1,
  千元: 1_000,
  万元: 10_000,
  百万元: 1_000_000,
  亿元: 100_000_000,
} as const;

type AmountUnit = keyof typeof AMOUNT_UNITS;
type DisplayUnit = AmountUnit | "元/股";
const REPORT_TABS = ["Balance Sheet", "Income Statement", "Cash Flow Statement"] as const;
const STATEMENT_ENDPOINTS = {
  "Balance Sheet": "/balance_sheet_items",
  "Income Statement": "/income_statement_items",
  "Cash Flow Statement": "/cash_flow_statement_items",
} as const;
const PERIOD_FILTERS = [
  { label: "全部", ending: "" },
  { label: "年报", ending: "12-31" },
  { label: "半年报", ending: "06-30" },
  { label: "一季报", ending: "03-31" },
  { label: "三季报", ending: "09-30" },
] as const;
type PeriodEnding = typeof PERIOD_FILTERS[number]["ending"];
const AMOUNT_UNIT_PREFERENCE_KEY = "easy10k.amountUnit";
const SHOW_DECIMALS_PREFERENCE_KEY = "easy10k.showDecimals";
const PERIOD_ENDING_PREFERENCE_KEY = "easy10k.periodEnding";
const TAB_LABELS = {
  en: {
    "Balance Sheet": "Balance Sheet",
    "Income Statement": "Income Statement",
    "Cash Flow Statement": "Cash Flow Statement",
  },
  zh: {
    "Balance Sheet": "资产负债表",
    "Income Statement": "利润表",
    "Cash Flow Statement": "现金流量表",
  },
} as const;
type Language = "en" | "zh";

// Legacy income statements classify asset impairment loss under operating
// costs as item 4227. Keep that storage identity for digestion, but render it
// under the established item 49 in the dashboard.
const DISPLAY_ITEM_ID_ALIASES: Record<number, number> = { 4227: 49 };
const HIDDEN_DISPLAY_ITEM_IDS = new Set([5201, 5301, 110108, 110110, 210108]);

function displayItemId(itemId: number): number {
  return DISPLAY_ITEM_ID_ALIASES[itemId] ?? itemId;
}

const UI_TEXT = {
  en: {
    financialReport: "Financial report",
    subtitle: "Search a company and explore its financial statements.",
    stockCode: "Stock code",
    loadReport: "Load report",
    loading: "Loading…",
    amountUnit: "Amount unit",
    showDecimals: "Show decimals",
    financialStatements: "Financial statements",
    companyReport: "Company report",
    enterStockCode: "Enter a stock code to load its report.",
    financialItem: "Financial item",
    recentSearches: "Recent searches",
    availableStocks: "Stocks with data",
    totalReports: "Total reports",
    reports: "reports",
    noAvailableStocks: "No stocks have data for this statement yet.",
    stockCodesFailed: "Unable to load stock codes.",
    closeChart: "Close chart",
    selectColumn: "Select a column to see its date and amount.",
    showChildren: "Show",
    hideChildren: "Hide",
    childrenOf: "children of",
    showTrend: "Show amount trend",
    hideTrend: "Hide amount trend",
    amountTrendFor: "amount trend for",
    unknownItem: "Unknown item",
    loadFailed: "Unable to load the financial report",
    language: "Language",
    english: "English",
    chinese: "中文",
  },
  zh: {
    financialReport: "财务报告",
    subtitle: "搜索公司并查看其财务报表。",
    stockCode: "股票代码",
    loadReport: "加载报告",
    loading: "加载中…",
    amountUnit: "金额单位",
    showDecimals: "显示小数",
    financialStatements: "财务报表",
    companyReport: "公司报告",
    enterStockCode: "请输入股票代码以加载报告。",
    financialItem: "项目",
    recentSearches: "最近搜索",
    availableStocks: "已有数据的股票",
    totalReports: "报告总数",
    reports: "份报告",
    noAvailableStocks: "暂无股票的该类报表数据。",
    stockCodesFailed: "无法加载股票代码。",
    closeChart: "关闭图表",
    selectColumn: "选择一列以查看日期和金额。",
    showChildren: "显示",
    hideChildren: "隐藏",
    childrenOf: "的子项目",
    showTrend: "显示金额趋势",
    hideTrend: "隐藏金额趋势",
    amountTrendFor: "的金额趋势",
    unknownItem: "未知项目",
    loadFailed: "无法加载财务报告",
    language: "语言",
    english: "English",
    chinese: "中文",
  },
} as const;

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "/api";
const RECENT_SEARCHES_KEY = "easy10k.recent-searches";

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`);
  if (!response.ok) {
    throw new Error(`Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

function formatAmount(
  amount: BalanceSheetItem["amount"],
  unit: DisplayUnit,
  showDecimals: boolean,
): string {
  if (amount === null || amount === "") return "—";
  const numericAmount = Number(amount) / (unit === "元/股" ? 1 : AMOUNT_UNITS[unit]);
  return Number.isFinite(numericAmount)
    ? numericAmount.toLocaleString(undefined, {
        minimumFractionDigits: showDecimals ? 2 : 0,
        maximumFractionDigits: unit === "元/股" ? 4 : showDecimals ? 2 : 0,
      })
    : String(amount);
}

function formatReportingDate(date: string, language: Language): string {
  const match = /^(\d{4})-(03|06|09|12)-(30|31)$/.exec(date);
  if (!match) return date;
  const [, year, month] = match;
  const labels = language === "zh"
    ? { "03": "一季报", "06": "半年报", "09": "三季报", "12": "年报" }
    : { "03": "Q1", "06": "Semiannual", "09": "Q3", "12": "Annual" };
  return language === "zh" ? `${year}年${labels[month as keyof typeof labels]}` : `${labels[month as keyof typeof labels]} ${year}`;
}

function getIndentLevel(itemId: number, chartById: Map<number, ChartItem>): number {
  let level = 0;
  let parentId = chartById.get(itemId)?.parent_item_id ?? null;

  while (parentId !== null && parentId > 0 && chartById.has(parentId)) {
    level += 1;
    parentId = chartById.get(parentId)?.parent_item_id ?? null;
  }

  return level;
}

function makeYAxisTicks(min: number, max: number, maxLabels = 6): number[] {
  const span = max - min || 1;
  const rawStep = span / (maxLabels - 1);
  let magnitude = 10 ** Math.floor(Math.log10(rawStep));
  const normalizedStep = rawStep / magnitude;
  let step = (normalizedStep <= 1 ? 1 : normalizedStep <= 2 ? 2 : normalizedStep <= 5 ? 5 : 10) * magnitude;

  let low = Math.floor(min / step) * step;
  let high = Math.ceil(max / step) * step;
  while ((high - low) / step + 1 > maxLabels) {
    const normalized = step / magnitude;
    step = (normalized < 2 ? 2 : normalized < 5 ? 5 : 10) * magnitude;
    if (step / magnitude >= 10) magnitude *= 10;
    low = Math.floor(min / step) * step;
    high = Math.ceil(max / step) * step;
  }
  const count = Math.round((high - low) / step) + 1;
  return Array.from({ length: count }, (_, index) => Number((low + index * step).toPrecision(12)));
}

function AmountTrend({ item, dates, unit, showDecimals, language, expanded = false, onClose }: {
  item: GroupedReportItem;
  dates: string[];
  unit: DisplayUnit;
  showDecimals: boolean;
  language: Language;
  expanded?: boolean;
  onClose?: () => void;
}) {
  const text = UI_TEXT[language];
  const chartRef = useRef<SVGSVGElement>(null);
  const [chartSize, setChartSize] = useState({ width: 1075, height: 504 });
  useEffect(() => {
    if (!expanded || !chartRef.current) return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) setChartSize({ width, height });
    });
    observer.observe(chartRef.current);
    return () => observer.disconnect();
  }, [expanded, item]);
  const width = expanded ? chartSize.width : 96;
  const height = expanded ? chartSize.height : 24;
  const padding = expanded ? 32 : 3;
  const plotTop = expanded ? 40 : padding;
  const bottom = expanded ? height - 52 : height - padding;
  const axisTop = plotTop;
  const axisRight = width - 12;
  const values = dates.map((date) => {
    const raw = item.amountsByDate.get(date);
    return raw == null || String(raw).trim() === "" || !Number.isFinite(Number(raw))
      ? null : Number(raw);
  });
  const valid = values.filter((value): value is number => value !== null);
  if (!valid.length) return <span className="trend-empty">—</span>;
  const min = Math.min(...valid);
  const max = Math.max(...valid);
  const axisTicks = makeYAxisTicks(Math.min(0, min), Math.max(0, max));
  const axisMin = axisTicks[0];
  const axisMax = axisTicks[axisTicks.length - 1];
  const range = axisMax - axisMin || 1;
  const plotBottom = expanded && min < 0 ? bottom - 28 : bottom;
  const yFor = (value: number) => plotBottom - ((value - axisMin) / range) * (plotBottom - plotTop);
  const columnSpacing = (width - padding * 2) / dates.length;
  const columnWidth = Math.min(expanded ? 32 : 4, columnSpacing * 0.6) * (expanded ? 0.32 : 0.4);
  const dateLabelIndices = trendDateLabelIndices(dates, columnSpacing);
  const points = values.map((value, index) => value === null ? null : ({
    x: padding + (index + 0.5) * columnSpacing,
    y: yFor(value),
  }));
  return (<>
    <span className={expanded ? "trend-plot" : undefined}>
    <svg ref={chartRef} className={expanded ? "trend-chart" : "sparkline"} viewBox={`0 0 ${width} ${height}`}
      role="img" aria-label={`${item.label} ${language === "zh" ? "金额趋势" : "amount trend"}, ${dates[0]} ${language === "zh" ? "至" : "to"} ${dates[dates.length - 1]}`}>
      {expanded && <>
        <text x={padding + 8} y={20} fontWeight="700">单位：{unit}</text>
        <line className="trend-axis" x1={padding} x2={padding} y1={axisTop} y2={bottom} />
        {axisTicks.map((tick) => (
          <g key={tick}>
            <line className="trend-axis" x1={padding} x2={axisRight} y1={yFor(tick)} y2={yFor(tick)} />
            <text x={padding - 10} y={yFor(tick) + 4} textAnchor="end">
              {new Intl.NumberFormat(language === "zh" ? "zh-CN" : "en-US", { maximumFractionDigits: 3 }).format(tick)}
            </text>
          </g>
        ))}
        {dates.map((date, index) => dateLabelIndices.has(index) && (
          <text key={date} x={padding + (index + 0.5) * columnSpacing}
            y={bottom + 16} textAnchor="middle">
            <title>{date}</title>{date.slice(2).replaceAll("-", "/")}
          </text>
        ))}
      </>}
      {points.map((point, index) => point && (
        <g key={dates[index]}>
        {expanded && <text className="trend-point-label" x={point.x}
          y={Math.min(point.y, yFor(0)) - 10}
          textAnchor="middle">
          {formatAmount(values[index], unit, false)}
        </text>}
        <rect className="trend-bar" x={point.x - columnWidth / 2}
          y={Math.min(point.y, yFor(0))} width={columnWidth}
          height={Math.max(Math.abs(point.y - yFor(0)), 1)}
          fill="currentColor" tabIndex={expanded ? 0 : undefined}
          aria-label={`${dates[index]}: ${formatAmount(values[index], unit, showDecimals)} ${unit}`}>
          <title>{dates[index]}: {formatAmount(values[index], unit, showDecimals)} {unit}</title>
        </rect>
        </g>
      ))}
    </svg>
    {expanded && onClose && <button type="button" className="trend-close"
      aria-label={text.closeChart} title={text.closeChart} onClick={onClose}>×</button>}
    </span>
    </>
  );
}

function App() {
  const [language, setLanguage] = useState<Language>(() =>
    localStorage.getItem("easy10k.language") === "zh" ? "zh" : "en",
  );
  const text = UI_TEXT[language];
  const [activeTab, setActiveTab] = useState<typeof REPORT_TABS[number]>("Balance Sheet");
  const statementEndpoint = STATEMENT_ENDPOINTS[activeTab];
  const requestedStock = useRef("");
  const reportRequest = useRef(0);
  const [stockCode, setStockCode] = useState("300750");
  const [availableStockCodes, setAvailableStockCodes] = useState<StockReportCount[]>([]);
  const totalReports = availableStockCodes.reduce((total, stock) => total + stock.report_count, 0);
  const [stockCodesStatus, setStockCodesStatus] = useState<"loading" | "ready" | "error">("loading");
  useEffect(() => {
    let cancelled = false;
    setAvailableStockCodes([]);
    setStockCodesStatus("loading");
    getJson<StockReportCount[]>(statementEndpoint).then((codes) => {
      if (cancelled) return;
      setAvailableStockCodes(codes.filter(({ enrollment }) => enrollment === "Done"));
      setStockCodesStatus("ready");
    }).catch(() => {
      if (!cancelled) setStockCodesStatus("error");
    });
    return () => { cancelled = true; };
  }, [statementEndpoint]);
  const [recentSearches, setRecentSearches] = useState<string[]>([]);
  const [searchFocused, setSearchFocused] = useState(false);
  const [report, setReport] = useState<ReportItem[]>([]);
  const [reportStockCode, setReportStockCode] = useState("");
  const [previewDate, setPreviewDate] = useState<string | null>(null);
  const [previewPosition, setPreviewPosition] = useState({ left: 0, top: 0 });
  const [previewSize, setPreviewSize] = useState({ width: 600, height: 500 });
  const [previewInteracting, setPreviewInteracting] = useState(false);
  const [previewMaximized, setPreviewMaximized] = useState(false);
  const previewMaximizedRef = useRef(false);
  const previewDetached = useRef(false);
  const previewGesture = useRef<{
    mode: "drag" | "resize"; direction: string; x: number; y: number;
    left: number; top: number; width: number; height: number;
  } | null>(null);

  function startPreviewGesture(event: ReactPointerEvent<HTMLElement>, mode: "drag" | "resize", direction = "se") {
    if (previewMaximized || event.button !== 0 || (event.target as HTMLElement).closest("button, a")) return;
    const panel = event.currentTarget.closest(".report-preview-panel");
    if (!panel) return;
    event.preventDefault();
    const bounds = panel.getBoundingClientRect();
    previewGesture.current = {
      mode, direction, x: event.clientX, y: event.clientY,
      left: bounds.left, top: bounds.top, width: bounds.width, height: bounds.height,
    };
    previewDetached.current = true;
    setPreviewInteracting(true);
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function movePreview(event: ReactPointerEvent<HTMLDivElement>) {
    const gesture = previewGesture.current;
    if (!gesture) return;
    const dx = event.clientX - gesture.x;
    const dy = event.clientY - gesture.y;
    if (gesture.mode === "drag") {
      setPreviewPosition({
        left: Math.max(window.innerWidth * 0.2, Math.min(window.innerWidth - gesture.width, gesture.left + dx)),
        top: Math.max(0, Math.min(window.innerHeight - 60, gesture.top + dy)),
      });
    } else {
      let { left, top, width, height } = gesture;
      const right = left + width;
      const bottom = top + height;
      if (gesture.direction.includes("e")) {
        width = Math.max(240, Math.min(window.innerWidth - left, width + dx));
      }
      if (gesture.direction.includes("s")) {
        height = Math.max(160, Math.min(window.innerHeight - top, height + dy));
      }
      if (gesture.direction.includes("w")) {
        left = Math.max(window.innerWidth * 0.2, Math.min(right - 240, left + dx));
        width = right - left;
      }
      if (gesture.direction.includes("n")) {
        top = Math.max(0, Math.min(bottom - 160, top + dy));
        height = bottom - top;
      }
      setPreviewPosition({ left, top });
      setPreviewSize({ width, height });
    }
  }

  function endPreviewGesture() {
    previewGesture.current = null;
    setPreviewInteracting(false);
  }
  useEffect(() => {
    if (!previewDate) return;
    previewDetached.current = false;
    const updatePosition = () => {
      if (previewDetached.current || previewMaximizedRef.current) return;
      const link = document.getElementById(`report-link-${previewDate}`);
      if (!link) return;
      const bounds = link.getBoundingClientRect();
      const firstRow = link.closest("table")?.querySelector("tbody tr");
      const header = document.querySelector(".report-preview-header");
      const contentTop = firstRow?.getBoundingClientRect().top ?? bounds.bottom;
      const headerHeight = header?.getBoundingClientRect().height ?? 0;
      const left = Math.max(window.innerWidth * 0.2, bounds.right + 8);
      setPreviewPosition({
        left,
        top: Math.max(8, contentTop - headerHeight),
      });
      setPreviewSize({
        width: Math.max(240, window.innerWidth - left - 20),
        height: Math.max(160, window.innerHeight - Math.max(8, contentTop - headerHeight) - 20),
      });
    };
    updatePosition();
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);
    return () => {
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [previewDate, language]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [amountUnit, setAmountUnit] = useState<AmountUnit>(() => {
    const stored = localStorage.getItem(AMOUNT_UNIT_PREFERENCE_KEY);
    return stored && Object.prototype.hasOwnProperty.call(AMOUNT_UNITS, stored)
      ? stored as AmountUnit
      : "百万元";
  });
  const [showDecimals, setShowDecimals] = useState(() => {
    const stored = localStorage.getItem(SHOW_DECIMALS_PREFERENCE_KEY);
    return stored === null ? true : stored === "true";
  });
  const [periodEnding, setPeriodEnding] = useState<PeriodEnding>(() => {
    const stored = localStorage.getItem(PERIOD_ENDING_PREFERENCE_KEY);
    return PERIOD_FILTERS.some(({ ending }) => ending === stored) ? stored as PeriodEnding : "";
  });
  const [expandedTrendId, setExpandedTrendId] = useState<number | null>(null);
  const [sourceSelection, setSourceSelection] = useState<SourceSelection | null>(null);
  const statementTableRef = useRef<HTMLTableElement>(null);
  useEffect(() => {
    try {
      const stored = JSON.parse(localStorage.getItem(RECENT_SEARCHES_KEY) || "null");
      if (Array.isArray(stored)) {
        setRecentSearches(stored.filter((value): value is string => typeof value === "string").slice(0, 3));
      }
    } catch {
      // Ignore malformed or unavailable local storage.
    }
  }, []);
  const searchSuggestions = useMemo(() => {
    const query = stockCode.trim();
    return recentSearches.filter((value) => !query || value.includes(query));
  }, [recentSearches, stockCode]);
  const [collapsedItemIds, setCollapsedItemIds] = useState<Set<number>>(
    () => new Set(activeTab === "Balance Sheet" ? [110128, 1102, 21, 31] : activeTab === "Income Statement" ? [56] : []),
  );
  const allReportingDates = useMemo(
    () => Array.from(new Set(report.map((item) => item.reporting_date))).sort().reverse(),
    [report],
  );
  const filteredReport = useMemo(
    () => report.filter((item) => item.reporting_date.endsWith(periodEnding)),
    [report, periodEnding],
  );
  const reportingDates = useMemo(
    () => allReportingDates.filter((date) => date.endsWith(periodEnding)),
    [allReportingDates, periodEnding],
  );
  const trendDates = useMemo(() => [...reportingDates].sort(), [reportingDates]);
  useEffect(() => {
    const table = statementTableRef.current;
    const wrapper = table?.parentElement;
    if (!table || !wrapper || reportingDates.length === 0) return;
    const minimumDateWidth = showDecimals && amountUnit === "元"
      ? 140
      : amountUnit === "百万元" || amountUnit === "亿元" ? 110 : 120;
    const resizeDateColumns = () => {
      const availableWidth = Math.max(wrapper.clientWidth, 260 + reportingDates.length * minimumDateWidth);
      const dateColumnWidth = (availableWidth - 260) / reportingDates.length;
      table.style.width = "100%";
      table.style.minWidth = `${availableWidth}px`;
      table.querySelectorAll<HTMLElement>("col.amount-column").forEach((column) => {
        column.style.width = `${dateColumnWidth}px`;
      });
    };
    resizeDateColumns();
    const observer = new ResizeObserver(resizeDateColumns);
    observer.observe(wrapper);
    return () => observer.disconnect();
  }, [amountUnit, reportingDates.length, showDecimals]);
  const groupedReport = useMemo(() => {
    const grouped = new Map<number, GroupedReportItem>();

    for (const item of filteredReport) {
      const existing = grouped.get(item.item_id);
      if (existing) {
        existing.amountsByDate.set(item.reporting_date, item.amount);
        existing.sourceVersionsByDate.set(item.reporting_date, item.report_creation_time);
      } else {
        grouped.set(item.item_id, {
          item_id: item.item_id,
          label: language === "zh" ? item.labelCn : item.labelEn,
          indentLevel: item.indentLevel,
          amountUnit: item.amount_unit || "元",
          amountsByDate: new Map([[item.reporting_date, item.amount]]),
          sourceVersionsByDate: new Map([[item.reporting_date, item.report_creation_time]]),
        });
      }
    }

    const items = Array.from(grouped.values());
    const itemsById = new Map(items.map((item) => [item.item_id, item]));
    const childrenByParent = new Map<number, GroupedReportItem[]>();
    const roots: GroupedReportItem[] = [];

    for (const item of items) {
      const parentId = Math.floor(item.item_id / 100);
      if (parentId > 0 && itemsById.has(parentId)) {
        const children = childrenByParent.get(parentId) ?? [];
        children.push(item);
        childrenByParent.set(parentId, children);
      } else {
        roots.push(item);
      }
    }

    const byItemId = (left: GroupedReportItem, right: GroupedReportItem) =>
      left.item_id - right.item_id;
    const ordered: GroupedReportItem[] = [];
    const appendWithChildren = (item: GroupedReportItem) => {
      ordered.push(item);
      const children = childrenByParent.get(item.item_id) ?? [];
      children.sort(byItemId).forEach(appendWithChildren);
    };

    roots.sort(byItemId).forEach(appendWithChildren);
    return ordered;
  }, [language, filteredReport]);
  const visibleReport = useMemo(() => {
    return groupedReport.filter((item) => {
      let parentId = Math.floor(item.item_id / 100);
      while (parentId > 0) {
        if (collapsedItemIds.has(parentId)) return false;
        parentId = Math.floor(parentId / 100);
      }
      return true;
    });
  }, [collapsedItemIds, groupedReport]);
  const itemIdsWithChildren = useMemo(
    () =>
      new Set(
        groupedReport
          .map((item) => Math.floor(item.item_id / 100))
          .filter((itemId) => itemId > 0),
      ),
    [groupedReport],
  );

  function toggleItem(itemId: number) {
    setCollapsedItemIds((current) => {
      const next = new Set(current);
      if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      return next;
    });
  }

  async function loadReport(selectedCode: string) {
    const code = selectedCode.trim();
    if (!code) return;
    requestedStock.current = code;
    const request = ++reportRequest.current;

    setRecentSearches((current) => {
      const next = [code, ...current.filter((value) => value !== code)].slice(0, 3);
      try {
        localStorage.setItem(RECENT_SEARCHES_KEY, JSON.stringify(next));
      } catch {
        // Recent searches are a convenience and do not block loading reports.
      }
      return next;
    });

    setLoading(true);
    setReport([]);
    setPreviewDate(null);
    setCollapsedItemIds(new Set(activeTab === "Balance Sheet" ? [110128, 1102, 21, 31] : activeTab === "Income Statement" ? [56] : []));
    setSourceSelection(null);
    setExpandedTrendId(null);
    setError(null);
    try {
      const [chart, statementItems] = await Promise.all([
        getJson<LineItemChartResponse>("/line-item-chart"),
        getJson<BalanceSheetItem[]>(
          `${statementEndpoint}/${encodeURIComponent(code)}`,
        ),
      ]);
      if (request !== reportRequest.current) return;

      const chartItems: ChartItem[] = Array.isArray(chart)
        ? chart.filter((item) => !HIDDEN_DISPLAY_ITEM_IDS.has(item.item_id)).map((item) => ({
            item_id: displayItemId(item.item_id),
            label: (language === "zh" ? item.name_cn ?? item.name_en : item.name_en ?? item.name_cn) ?? text.unknownItem,
            labelCn: item.name_cn ?? item.name_en ?? text.unknownItem,
            labelEn: item.name_en ?? item.name_cn ?? text.unknownItem,
            parent_item_id: Math.floor(item.item_id / 100) || null,
          }))
        : Object.values(chart).filter((item) => !HIDDEN_DISPLAY_ITEM_IDS.has(item.item_id)).map((item) => ({
            item_id: displayItemId(item.item_id),
            label: item.label,
            labelCn: item.label,
            labelEn: item.label,
            parent_item_id: Math.floor(item.item_id / 100) || null,
          }));
      const chartById = new Map(
        chartItems.map((item) => [item.item_id, item]),
      );

      setReportStockCode(code);
      setPreviewDate(null);
      setReport(
        statementItems.filter((item) => !HIDDEN_DISPLAY_ITEM_IDS.has(item.item_id)).map((item) => ({
          ...item,
          item_id: displayItemId(item.item_id),
          labelCn: chartById.get(item.item_id)?.labelCn ?? text.unknownItem,
          labelEn: chartById.get(item.item_id)?.labelEn ?? text.unknownItem,
          indentLevel: getIndentLevel(item.item_id, chartById),
        })),
      );
    } catch (requestError) {
      if (request !== reportRequest.current) return;
      setReport([]);
      setError(
        requestError instanceof Error
          ? requestError.message
          : text.loadFailed,
      );
    } finally {
      if (request === reportRequest.current) setLoading(false);
    }
  }

  useEffect(() => {
    if (requestedStock.current) void loadReport(requestedStock.current);
    return () => { reportRequest.current += 1; };
  }, [statementEndpoint]);

  useEffect(() => {
    const selectedStock = availableStockCodes.find(({ stock_code }) => stock_code === reportStockCode);
    const stockLabel = selectedStock?.stock_name
      ? `${selectedStock.stock_name} (${reportStockCode})`
      : reportStockCode;
    const statementLabel = TAB_LABELS[language][activeTab];
    const title = reportStockCode
      ? `${stockLabel} ${statementLabel} | Easy10K`
      : "Easy10K Financial Reports";
    const description = reportStockCode
      ? `${statementLabel} and reporting-period data for ${stockLabel}.`
      : "Explore balance sheets, income statements, and cash-flow statements for Chinese listed companies.";

    document.title = title;
    document.documentElement.lang = language === "zh" ? "zh-CN" : "en";
    for (const [property, content] of [
      ["og:title", title],
      ["og:description", description],
    ] as const) {
      let meta = document.head.querySelector<HTMLMetaElement>(`meta[property="${property}"]`);
      if (!meta) {
        meta = document.createElement("meta");
        meta.setAttribute("property", property);
        document.head.appendChild(meta);
      }
      meta.content = content;
    }
    let descriptionMeta = document.head.querySelector<HTMLMetaElement>('meta[name="description"]');
    if (!descriptionMeta) {
      descriptionMeta = document.createElement("meta");
      descriptionMeta.name = "description";
      document.head.appendChild(descriptionMeta);
    }
    descriptionMeta.content = description;
  }, [activeTab, availableStockCodes, language, reportStockCode]);

  return (
    <main className="page-shell">
      <header className="page-header">
        <div className="language-switcher">
          <div className="language-toggle" role="group" aria-label={text.language}>
            <button
              type="button"
              className={language === "en" ? "active" : ""}
              aria-pressed={language === "en"}
              onClick={() => {
                setLanguage("en");
                localStorage.setItem("easy10k.language", "en");
              }}
            >
              EN
            </button>
            <button
              type="button"
              className={language === "zh" ? "active" : ""}
              aria-pressed={language === "zh"}
              onClick={() => {
                setLanguage("zh");
                localStorage.setItem("easy10k.language", "zh");
              }}
            >
              中文
            </button>
          </div>
        </div>
        <div className="brand-lockup">
          <span className="brand-mark" aria-hidden="true">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
              <path d="M5 17V11M12 17V5M19 17V8" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
            </svg>
          </span>
          <span className="brand-name">EASY10K</span>
          <span className="brand-divider" />
          <span className="brand-description">{language === "zh" ? "财务研究工作台" : "Financial research workspace"}</span>
        </div>
        <h1>{text.financialReport}</h1>
        <p className="subtitle">
          {text.subtitle}
        </p>
      </header>

      <form className="search-bar" onSubmit={(event: FormEvent<HTMLFormElement>) => {
        event.preventDefault();
        void loadReport(stockCode);
      }}>
        <div className="search-controls">
          <label htmlFor="stock-code">{text.stockCode}</label>
          <div className="search-input-wrap">
            <svg className="search-icon" width="17" height="17" viewBox="0 0 20 20" fill="none" aria-hidden="true">
              <circle cx="8.5" cy="8.5" r="5.5" stroke="currentColor" strokeWidth="1.6" />
              <path d="m13 13 4 4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
            <input
              id="stock-code"
              value={stockCode}
              onChange={(event) => setStockCode(event.target.value)}
              onFocus={() => setSearchFocused(true)}
              onBlur={() => setSearchFocused(false)}
              placeholder={language === "zh" ? "例如 600519" : "e.g. 600519"}
              autoComplete="off"
              role="combobox"
              aria-autocomplete="list"
              aria-expanded={searchFocused && searchSuggestions.length > 0}
              aria-controls="recent-searches"
            />
            {searchFocused && searchSuggestions.length > 0 && (
              <div id="recent-searches" className="search-suggestions" role="listbox" aria-label={text.recentSearches}>
                {searchSuggestions.map((value) => (
                  <button
                    key={value}
                    type="button"
                    role="option"
                    aria-selected={value === stockCode.trim()}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => {
                      setStockCode(value);
                      setSearchFocused(false);
                    }}
                  >
                    {value}
                  </button>
                ))}
              </div>
            )}
          </div>
          <button className="load-report-button" type="submit" disabled={loading || stockCode.trim().length != 6}>
            {loading ? text.loading : text.loadReport}
            {!loading && <span aria-hidden="true">→</span>}
          </button>
        </div>
      </form>

      {error && <p className="error-message">{error}</p>}

      <div className={`report-layout${previewDate ? " report-layout-preview-open" : ""}`}>
      <section className="report-card" aria-live="polite" aria-busy={loading}>
        <div className="report-tabs" role="tablist" aria-label={text.financialStatements}>
          {REPORT_TABS.map((tab, index) => (
            <button key={tab} type="button" role="tab" id={`report-tab-${index}`}
              aria-selected={activeTab === tab} aria-controls="report-panel"
              tabIndex={activeTab === tab ? 0 : -1}
              onClick={() => setActiveTab(tab)}
              onKeyDown={(event) => {
                let nextIndex = index;
                if (event.key === "ArrowRight") nextIndex = (index + 1) % REPORT_TABS.length;
                else if (event.key === "ArrowLeft") nextIndex = (index + REPORT_TABS.length - 1) % REPORT_TABS.length;
                else if (event.key === "Home") nextIndex = 0;
                else if (event.key === "End") nextIndex = REPORT_TABS.length - 1;
                else return;
                event.preventDefault();
                setActiveTab(REPORT_TABS[nextIndex]);
                document.getElementById(`report-tab-${nextIndex}`)?.focus();
              }}>{TAB_LABELS[language][tab]}</button>
          ))}
        </div>
        <div id="report-panel" role="tabpanel" aria-labelledby={`report-tab-${REPORT_TABS.indexOf(activeTab)}`} tabIndex={0}>
        <div className="report-controls-row">
          <div className="report-heading">
            <div className="report-tools">
              <label className="amount-unit-control" htmlFor="amount-unit">
                <span>{text.amountUnit}</span>
                <select
                  id="amount-unit"
                  value={amountUnit}
                  onChange={(event) => {
                    const nextUnit = event.target.value as AmountUnit;
                    setAmountUnit(nextUnit);
                    localStorage.setItem(AMOUNT_UNIT_PREFERENCE_KEY, nextUnit);
                  }}
                >
                  {Object.keys(AMOUNT_UNITS).map((unit) => (
                    <option value={unit} key={unit}>{language === "zh" ? unit : `${unit} CNY`}</option>
                  ))}
                </select>
              </label>
              <label className="decimal-toggle">
                <input
                  type="checkbox"
                  checked={showDecimals}
                  onChange={(event) => {
                    const nextValue = event.target.checked;
                    setShowDecimals(nextValue);
                    localStorage.setItem(SHOW_DECIMALS_PREFERENCE_KEY, String(nextValue));
                  }}
                />
                {text.showDecimals}
              </label>
            </div>
          </div>

          {allReportingDates.length > 0 && (
            <div className="period-filters" role="group" aria-label={language === "zh" ? "报告期筛选" : "Reporting period filter"}>
              {PERIOD_FILTERS.map(({ label, ending }) => (
                <button type="button" key={label} aria-pressed={periodEnding === ending}
                  onClick={() => {
                    setPeriodEnding(ending);
                    localStorage.setItem(PERIOD_ENDING_PREFERENCE_KEY, ending);
                    setPreviewDate(null);
                  }}>{label}</button>
              ))}
            </div>
          )}
        </div>

        {groupedReport.length === 0 ? (
          <div className="empty-state">
            <span className={`empty-state-symbol${loading ? " is-loading" : ""}`} aria-hidden="true">
              <svg width="28" height="28" viewBox="0 0 24 24" fill="none">
                <path d="M14 3H5v18h14V8zM14 3v5h5M8 12h8M8 16h5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
            <h3>{loading ? text.loading : allReportingDates.length > 0
              ? (language === "zh" ? "暂无该报告期的数据" : "No reports for this period")
              : reportStockCode ? (language === "zh" ? "暂无该类报表数据" : "No data for this statement")
              : (language === "zh" ? "从一份报告开始" : "Start with a company report")}</h3>
            <p>{loading ? (language === "zh" ? "正在整理财务数据…" : "Preparing your financial data…")
              : allReportingDates.length > 0 ? (language === "zh" ? "请选择其他报告期。" : "Choose another reporting period.")
              : reportStockCode ? (language === "zh" ? "请先完成该报表的数据解析，或选择其他公司。" : "Digest this statement first, or choose another company.") : text.enterStockCode}</p>
          </div>
        ) : (
          <div className="table-wrap">
            <table ref={statementTableRef}>
              <colgroup>
                <col className="item-name-column" />
                {reportingDates.map((date) => <col className="amount-column" data-reporting-date={date} key={`column-${date}`} />)}
              </colgroup>
              <thead>
                <tr>
                  <th>{text.financialItem}</th>
                  {reportingDates.map((date) => (
                    <th className="amount-column" key={date}>
                      {formatReportingDate(date, language)}
                      <a className="report-link"
                        id={`report-link-${date}`}
                        href={`/api/reports/${encodeURIComponent(reportStockCode)}/${encodeURIComponent(date)}`}
                        onClick={(event) => {
                          event.preventDefault();
                          setPreviewDate((current) => current === date ? null : date);
                        }}
                        aria-expanded={previewDate === date}
                        aria-controls="report-preview"
                        title={language === "zh"
                          ? (previewDate === date ? "关闭报告原文" : "查看报告原文")
                          : (previewDate === date ? "Close original report" : "View original report")}
                        aria-label={language === "zh"
                          ? `${previewDate === date ? "关闭" : "查看"} ${date} 的报告原文`
                          : `${previewDate === date ? "Close" : "View"} original report for ${date}`}>
                        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                          {previewDate === date ? (
                            <path d="m4 4 8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                          ) : (
                            <g stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round">
                              <path d="M9 1.5H3v13h10v-9L9 1.5ZM9 1.5v4h4" />
                              <path d="M5.5 6h5M5.5 9h5" />
                            </g>
                          )}
                        </svg>
                      </a>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {visibleReport.map((item) => (
                  <Fragment key={item.item_id}>
                  <tr key={item.item_id}
                    className={`item-row${itemIdsWithChildren.has(item.item_id) ? " item-row-group" : ""}${expandedTrendId === item.item_id ? " item-row-expanded" : ""}`}
                    onDoubleClick={(event) => {
                    if ((event.target as HTMLElement).closest("button")) return;
                    setExpandedTrendId((current) => current === item.item_id ? null : item.item_id);
                  }}>
                    <td
                      className="item-name"
                      style={{ paddingLeft: `${24 + item.indentLevel * 24}px` }}
                    >
                      {itemIdsWithChildren.has(item.item_id) ? (
                        <button
                          type="button"
                          className="item-toggle"
                          onClick={() => toggleItem(item.item_id)}
                          aria-label={`${collapsedItemIds.has(item.item_id) ? text.showChildren : text.hideChildren} ${item.label} ${text.childrenOf}`}
                          aria-expanded={!collapsedItemIds.has(item.item_id)}
                        >
                        </button>
                      ) : (
                        <span className="item-toggle-placeholder" />
                      )}
                      {item.label}
                      {item.amountUnit === "元/股" && <small>（元/股）</small>}
                      <button type="button" className="trend-toggle"
                        title={expandedTrendId === item.item_id ? text.hideTrend : text.showTrend}
                        aria-label={`${expandedTrendId === item.item_id ? text.hideTrend : text.showTrend} ${item.label}${language === "zh" ? text.amountTrendFor : ` ${text.amountTrendFor}`}`}
                        aria-expanded={expandedTrendId === item.item_id}
                        aria-controls={`trend-${item.item_id}`}
                        onClick={() => setExpandedTrendId(expandedTrendId === item.item_id ? null : item.item_id)}>
                        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                          <path d="M2 2v12h12" stroke="currentColor" strokeWidth="1.2" />
                          <path d="M5 11V8m4 3V5m4 6V3" stroke="currentColor" strokeWidth="2" />
                        </svg>
                      </button>
                    </td>
                    {reportingDates.map((date) => (
                      <td className="amount-column" key={date}>
                        {item.amountsByDate.get(date) == null ? "—" : activeTab !== "Balance Sheet"
                          ? formatAmount(item.amountsByDate.get(date) ?? null, item.amountUnit === "元/股" ? "元/股" : amountUnit, item.amountUnit === "元/股" || showDecimals)
                          : <button type="button" className="amount-source-link"
                          title={language === "zh" ? "查看原始报表行" : "View the source statement row"}
                          onClick={() => setSourceSelection({ stockCode: reportStockCode, date,
                            itemId: item.item_id, label: item.label,
                            creationTime: item.sourceVersionsByDate.get(date) || "" })}>
                          {formatAmount(item.amountsByDate.get(date) ?? null, amountUnit, showDecimals)}
                        </button>}
                      </td>
                    ))}
                  </tr>
                  {expandedTrendId === item.item_id && (
                    <tr className="trend-detail-row" id={`trend-${item.item_id}`}>
                      <td colSpan={reportingDates.length + 1}>
                        <div className="trend-detail">
                          <div className="trend-chart-scroll">
                            <AmountTrend item={item} dates={trendDates} unit={item.amountUnit === "元/股" ? "元/股" : amountUnit} showDecimals={showDecimals} language={language} expanded onClose={() => setExpandedTrendId(null)} />
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
        </div>
      </section>
      {previewDate && (
        <div className={`report-preview-panel${previewMaximized ? " report-preview-maximized" : ""}`} style={previewMaximized ? {
          left: 0, top: 0, width: "100%", height: "100dvh",
        } : {
          left: previewPosition.left,
          top: previewPosition.top,
          width: previewSize.width,
          height: previewSize.height,
        }} onPointerMove={movePreview} onPointerUp={endPreviewGesture}
          onPointerCancel={endPreviewGesture} onLostPointerCapture={endPreviewGesture}>
        <div className="report-preview-header" onPointerDown={(event) => startPreviewGesture(event, "drag")}>
        <h3>{language === "zh" ? "报告原文" : "Original Report"} · {reportStockCode} · {previewDate}</h3>
        <div className="report-preview-actions">
        <a className="report-preview-close report-preview-open"
          href={`/api/reports/${encodeURIComponent(reportStockCode)}/${encodeURIComponent(previewDate)}`}
          target="_blank" rel="noopener noreferrer"
          aria-label={language === "zh" ? "在新标签页打开报告" : "Open report in a new tab"}
          title={language === "zh" ? "在新标签页打开报告" : "Open report in a new tab"}>
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path d="M9 2h5v5M14 2 7 9M7 3H3v10h10V9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </a>
        <button type="button" className="report-preview-close"
          aria-label={language === "zh" ? (previewMaximized ? "还原" : "最大化") : (previewMaximized ? "Restore" : "Maximize")}
          title={language === "zh" ? (previewMaximized ? "还原" : "最大化") : (previewMaximized ? "Restore" : "Maximize")}
          aria-pressed={previewMaximized}
          onClick={() => {
            previewDetached.current = true;
            previewMaximizedRef.current = !previewMaximized;
            setPreviewMaximized(!previewMaximized);
          }}>
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            {previewMaximized ? <path d="M5 5V2h9v9h-3M2 5h9v9H2z" stroke="currentColor" strokeWidth="1.3" />
              : <rect x="2" y="2" width="12" height="12" rx="1" stroke="currentColor" strokeWidth="1.3" />}
          </svg>
        </button>
        <button type="button" className="report-preview-close"
          aria-label={language === "zh" ? "关闭报告" : "Close report"}
          title={language === "zh" ? "关闭报告" : "Close report"}
          onClick={() => setPreviewDate(null)}>×</button>
        </div>
        </div>
        <iframe
          id="report-preview"
          className="report-preview"
          src={`/api/reports/${encodeURIComponent(reportStockCode)}/${encodeURIComponent(previewDate)}#combined-balance-sheet`}
          title={language === "zh" ? `${reportStockCode} ${previewDate} 财务报告` : `${reportStockCode} ${previewDate} financial report`}
        />
        {previewInteracting && <div className="report-preview-shield" />}
        {!previewMaximized && ["n", "s", "e", "w", "ne", "nw", "se", "sw"].map((direction) => (
          <div key={direction} className={`report-preview-resize report-preview-resize-${direction}`}
            title={language === "zh" ? "拖动调整大小" : "Drag to resize"}
            onPointerDown={(event) => startPreviewGesture(event, "resize", direction)} />
        ))}
        </div>
      )}
      </div>
      <section className="stock-directory" aria-labelledby="stock-directory-title" aria-busy={stockCodesStatus === "loading"}>
        <h2 id="stock-directory-title">{text.availableStocks}
          {stockCodesStatus === "ready" && <>
            <span className="item-count">{availableStockCodes.length}</span>
            <span className="stock-report-total">{text.totalReports}: {totalReports.toLocaleString()}</span>
          </>}
        </h2>
        {stockCodesStatus === "loading" && <p role="status">{text.loading}</p>}
        {stockCodesStatus === "error" && <p role="alert">{text.stockCodesFailed}</p>}
        {stockCodesStatus === "ready" && (availableStockCodes.length ? (
          <div className="stock-code-list">
            {availableStockCodes.map(({ stock_code: code, stock_name: name, report_count: count, has_missing_reporting_dates: missing }) => (
              <button type="button" key={code} disabled={loading} title={code}
                className={missing === false ? "stock-complete" : undefined}
                aria-pressed={reportStockCode === code}
                onClick={() => {
                  setStockCode(code);
                  void loadReport(code);
                }}>{code}{name && ` · ${name}`} <span className="stock-report-count">({count.toLocaleString()} {text.reports})</span></button>
            ))}
          </div>
        ) : <p>{text.noAvailableStocks}</p>)}
      </section>
      {sourceSelection && <SourcePreview selection={sourceSelection} apiBase={API_BASE_URL}
        language={language} onClose={() => setSourceSelection(null)} />}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
