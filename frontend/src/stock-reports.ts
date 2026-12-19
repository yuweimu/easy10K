import "./stock-reports.css";

type Stock = {
  stock_code: string;
  stock_name: string | null;
  report_count: number;
  enrollment: string | null;
  has_missing_reporting_dates: boolean;
};

type Report = {
  pdf_hash: string;
  stock_code: string | null;
  reporting_date: string | null;
  pdf_creation_date: string | null;
  local_path: string | null;
  digestion_stage: string;
  md_exported?: string | null;
  md_exported_by_statement?: Record<string, boolean>;
};

type ReportPage = { items: Report[]; total: number; total_pages: number };
type Statement = "all" | "balance_sheet" | "income_statement" | "cash_flow_statement";
type StatementItem = { reporting_date: string };
const REPORT_STAGES = [
  "FileOK", "FileErr", "FileOCR", "ExtractOK", "ExtractErr", "DuplicateDate",
  "AuditOK", "AuditErr", "Deprecated", "BalanceOK", "BalanceErr",
  "IncomeOK", "IncomeErr", "CashFlowOK", "CashFlowErr",
];
const STATEMENT_ENDPOINTS: Record<Exclude<Statement, "all">, string> = {
  balance_sheet: "/api/balance_sheet_items",
  income_statement: "/api/income_statement_items",
  cash_flow_statement: "/api/cash_flow_statement_items",
};
const ERROR_STAGES: Record<Exclude<Statement, "all">, string> = {
  balance_sheet: "BalanceErr",
  income_statement: "IncomeErr",
  cash_flow_statement: "CashFlowErr",
};
const ERROR_STAGE_CHIP_CLASSES: Record<string, string> = {
  BalanceErr: "stage-balance-err",
  IncomeErr: "stage-income-err",
  CashFlowErr: "stage-cash-flow-err",
  ExtractErr: "stage-extract-err",
  AuditErr: "stage-audit-err",
};
const CASH_FLOW_OK_STAGES = new Set(["CashFlowOK"]);

const refresh = document.querySelector<HTMLButtonElement>("#refresh")!;
const stockCodeInput = document.querySelector<HTMLInputElement>("#stock-code-input")!;
const stockCodeSuggestions = document.querySelector<HTMLDivElement>("#stock-code-suggestions")!;
const stocksElement = document.querySelector<HTMLDivElement>("#stocks")!;
const stockCount = document.querySelector<HTMLElement>("#stock-count")!;
const showDoneStocksToggle = document.querySelector<HTMLInputElement>("#show-done-stocks")!;
const reportTotal = document.querySelector<HTMLElement>("#report-total")!;
const selectedTitle = document.querySelector<HTMLElement>("#selected-stock-title")!;
const selectedStatusEditor = document.querySelector<HTMLElement>("#selected-stock-status-editor")!;
const selectedSummary = document.querySelector<HTMLElement>("#selected-summary")!;
const reportDates = document.querySelector<HTMLElement>("#report-dates")!;
const dateChips = document.querySelector<HTMLDivElement>("#date-chips")!;
const rows = document.querySelector<HTMLTableSectionElement>("#reports")!;
const error = document.querySelector<HTMLElement>("#error")!;
const card = document.querySelector<HTMLElement>(".stock-report-card")!;
const statementCounts = Array.from(document.querySelectorAll<HTMLElement>("#statement-counts [data-count-for]"));
const basePageTitle = document.title;

let stocks: Stock[] = [];
const stockCodeFromUrl = (() => {
  const params = new URLSearchParams(window.location.search);
  const queryStock = params.get("stock")?.trim();
  const hashStock = window.location.hash.slice(1).trim();
  const requestedStock = queryStock || hashStock;
  return requestedStock && /^\d{6}$/.test(requestedStock) ? requestedStock : "";
})();
let selectedCode = stockCodeFromUrl;
let suggestionRequestId = 0;
let suggestionTimer = 0;
let suggestionMatches: Stock[] = [];
let highlightedSuggestion = -1;
const enrollmentEditorOpen = new Set<string>();
let requestId = 0;
const SHOW_DONE_STOCKS_KEY = "easy10k.stock-reports.show-done-stocks";
let showDoneStocks = localStorage.getItem(SHOW_DONE_STOCKS_KEY) === "true";
let selectedReports: Report[] = [];
let statementDates: Record<Statement, Set<string>> = {
  all: new Set(), balance_sheet: new Set(), income_statement: new Set(), cash_flow_statement: new Set(),
};
const REPORTING_DATE_END = "2026-09-30";

function fileName(path: string | null): string {
  if (!path) return "—";
  return path.split(/[\\/]/).pop() || path;
}

function fullPath(path: string | null): string | null {
  if (!path) return null;
  if (path.startsWith("/")) return path;
  const projectDirectory = import.meta.env.VITE_PROJECT_DIR as string;
  return `${projectDirectory}${path.replace(/^\.?[\\/]*/, "")}`;
}

function stageClass(stage: string): string {
  if (stage.endsWith("Err") || stage === "AuditErr") return "stage-error";
  if (stage.endsWith("OK") || stage === "AuditOK") return "stage-done";
  return "stage-pending";
}

function copyButton(value: string | null, label: string, compactLabel?: "F" | "H"): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = compactLabel ? "copy-button chip-copy-button" : "copy-button";
  button.textContent = compactLabel || "Copy";
  if (compactLabel) button.setAttribute("aria-label", `Copy ${label}`);
  button.title = value ? `${label}: ${value}` : `No ${label.toLowerCase()} available`;
  button.disabled = !value;
  button.addEventListener("click", async () => {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      button.textContent = compactLabel ? `${compactLabel}✓` : "Copied";
      window.setTimeout(() => { button.textContent = compactLabel || "Copy"; }, 1500);
    } catch {
      button.textContent = compactLabel ? `${compactLabel}!` : "Copy failed";
      window.setTimeout(() => { button.textContent = compactLabel || "Copy"; }, 1500);
    }
  });
  return button;
}

function quarterEndsFrom(start: string, end: string): string[] {
  const [startYear, startMonth] = start.split("-").map(Number);
  const [endYear, endMonth] = end.split("-").map(Number);
  const dates: string[] = [];
  for (let year = startYear; year <= endYear; year += 1) {
    for (const [month, day] of [[3, 31], [6, 30], [9, 30], [12, 31]]) {
      if ((year === startYear && month < startMonth) ||
          (year === endYear && month > endMonth)) continue;
      dates.push(`${year}-${String(month).padStart(2, "0")}-${day}`);
    }
  }
  return dates;
}

function createEnrollmentEditor(stock: Stock, selected = false): HTMLDivElement {
  const editor = document.createElement("div");
  editor.className = selected ? "enrollment-editor selected-stock-status-editor" : "enrollment-editor";
  if (selected) {
    const label = document.createElement("span");
    label.className = "selected-stock-status-label";
    label.textContent = "Status:";
    editor.append(label);
  }
  const select = document.createElement("select");
  select.setAttribute("aria-label", `Status for ${stock.stock_code}`);
  const currentEnrollment = stock.enrollment || "Pending";
  for (const status of ["Pending", "InProgress", "Error", "Done"]) {
    select.add(new Option(status, status));
  }
  select.value = currentEnrollment;
  const save = document.createElement("button");
  save.type = "button";
  save.className = "enrollment-save";
  save.textContent = "Save";
  save.disabled = true;
  const feedback = document.createElement("small");
  feedback.className = "enrollment-feedback";
  feedback.setAttribute("role", "status");
  select.addEventListener("change", () => {
    save.disabled = select.value === (stock.enrollment || "Pending");
    feedback.textContent = "";
  });
  save.addEventListener("click", async () => {
    select.disabled = save.disabled = true;
    feedback.textContent = "Saving…";
    try {
      const response = await fetch(`/api/stock-metadata/${encodeURIComponent(stock.stock_code)}/enrollment`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enrollment: select.value }),
      });
      if (!response.ok) throw new Error(`Unable to save status (HTTP ${response.status}).`);
      const updated: Pick<Stock, "enrollment" | "stock_name"> = await response.json();
      stock.enrollment = updated.enrollment;
      stock.stock_name = updated.stock_name;
      if (selectedCode === stock.stock_code) {
        selectedTitle.textContent = `${stock.stock_code} · ${stock.stock_name || "Unnamed"}`;
        renderSelectedStatusEditor();
      }
      renderStocks();
    } catch (reason) {
      feedback.textContent = reason instanceof Error ? reason.message : "Unable to save status.";
    } finally {
      select.disabled = false;
      save.disabled = select.value === (stock.enrollment || "Pending");
    }
  });
  editor.append(select, save, feedback);
  return editor;
}

function renderSelectedStatusEditor(): void {
  selectedStatusEditor.replaceChildren();
  const activeStock = stocks.find(stock => stock.stock_code === selectedCode);
  if (activeStock) selectedStatusEditor.append(createEnrollmentEditor(activeStock, true));
}

function renderStocks(): void {
  stocksElement.replaceChildren();
  const visibleStocks = stocks.filter(stock => showDoneStocks || stock.enrollment !== "Done");
  for (const stock of visibleStocks) {
    const item = document.createElement("div");
    item.className = [
      "stock-chip",
      enrollmentEditorOpen.has(stock.stock_code) ? "enrollment-editor-open" : "",
      stock.stock_code === selectedCode ? "stock-selected" : "",
      stock.has_missing_reporting_dates ? "" : "stock-complete",
      stock.enrollment === "Done" && stock.has_missing_reporting_dates ? "stock-missing-dates" : "",
      `enrollment-${(stock.enrollment || "Unknown").toLowerCase()}`,
    ].filter(Boolean).join(" ");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "stock-select";
    button.setAttribute("aria-pressed", String(stock.stock_code === selectedCode));
    button.setAttribute("aria-expanded", String(enrollmentEditorOpen.has(stock.stock_code)));
    const label = document.createElement("span");
    label.textContent = `${stock.stock_code} · ${stock.stock_name || "Unnamed"} (${stock.report_count})`;
    button.addEventListener("click", () => {
      if (enrollmentEditorOpen.has(stock.stock_code)) {
        enrollmentEditorOpen.clear();
      } else {
        enrollmentEditorOpen.clear();
        enrollmentEditorOpen.add(stock.stock_code);
      }
      void selectStock(stock.stock_code);
    });
    button.append(label);

    const editor = createEnrollmentEditor(stock);
    item.append(button, editor);
    stocksElement.append(item);
  }
  stockCount.textContent = String(visibleStocks.length);
  reportTotal.textContent = `Total reports: ${stocks.reduce((sum, stock) => sum + stock.report_count, 0).toLocaleString()}`;
}

function renderStockCodeSuggestions(matches: Stock[]): void {
  suggestionMatches = matches;
  highlightedSuggestion = -1;
  stockCodeSuggestions.replaceChildren(...matches.map((stock, index) => {
    const option = document.createElement("button");
    option.type = "button";
    option.className = "stock-code-suggestion";
    option.id = `stock-code-suggestion-${stock.stock_code}`;
    option.setAttribute("role", "option");
    option.setAttribute("aria-selected", "false");
    const code = document.createElement("strong");
    code.textContent = stock.stock_code;
    const name = document.createElement("span");
    name.textContent = stock.stock_name || "Unnamed";
    option.append(code, name);
    option.addEventListener("mousedown", event => event.preventDefault());
    option.addEventListener("click", () => chooseStockSuggestion(index));
    return option;
  }));
  const shouldShow = matches.length > 0 && document.activeElement === stockCodeInput;
  stockCodeSuggestions.hidden = !shouldShow;
  stockCodeInput.setAttribute("aria-expanded", String(shouldShow));
  stockCodeInput.removeAttribute("aria-activedescendant");
}

function chooseStockSuggestion(index: number): void {
  const stock = suggestionMatches[index];
  if (!stock) return;
  window.clearTimeout(suggestionTimer);
  suggestionRequestId += 1;
  stockCodeInput.value = stock.stock_code;
  stockCodeSuggestions.hidden = true;
  stockCodeInput.setAttribute("aria-expanded", "false");
  stockCodeInput.setCustomValidity("");
  if (stock.stock_code !== selectedCode) void selectStock(stock.stock_code);
}

function highlightStockSuggestion(index: number): void {
  if (!suggestionMatches.length) return;
  highlightedSuggestion = (index + suggestionMatches.length) % suggestionMatches.length;
  const options = stockCodeSuggestions.querySelectorAll<HTMLButtonElement>(".stock-code-suggestion");
  options.forEach((option, optionIndex) => {
    option.setAttribute("aria-selected", String(optionIndex === highlightedSuggestion));
  });
  const active = options[highlightedSuggestion];
  stockCodeInput.setAttribute("aria-activedescendant", active.id);
  active.scrollIntoView({ block: "nearest" });
}

function updateStockCodeSuggestions(): void {
  window.clearTimeout(suggestionTimer);
  const query = stockCodeInput.value.trim();
  if (!query) {
    renderStockCodeSuggestions(stocks);
    return;
  }

  const currentRequest = ++suggestionRequestId;
  suggestionTimer = window.setTimeout(async () => {
    try {
      // The shared stock-search endpoint understands Chinese names, full
      // pinyin, and pinyin initials. Keep suggestions scoped to this page's
      // available report stocks.
      const response = await fetch(`/api/stock-search?text=${encodeURIComponent(query)}&count=100`);
      if (!response.ok) throw new Error(`Stock search failed (HTTP ${response.status}).`);
      const data: { stocks: Array<{ code: string }> } = await response.json();
      if (currentRequest !== suggestionRequestId) return;
      const availableCodes = new Set(data.stocks.map(stock => stock.code));
      renderStockCodeSuggestions(stocks.filter(stock => availableCodes.has(stock.stock_code)));
    } catch {
      if (currentRequest !== suggestionRequestId) return;
      const normalizedQuery = query.toLocaleLowerCase();
      renderStockCodeSuggestions(stocks.filter(stock =>
        stock.stock_code.includes(query) || (stock.stock_name || "").toLocaleLowerCase().includes(normalizedQuery),
      ));
    }
  }, 120);
}

function applyStockCodeInput(): void {
  const requestedCode = stockCodeInput.value.trim();
  const stock = stocks.find(item => item.stock_code === requestedCode);
  if (!stock) {
    stockCodeInput.setCustomValidity("Choose a stock code from the suggestions.");
    stockCodeInput.reportValidity();
    return;
  }
  stockCodeInput.setCustomValidity("");
  stockCodeInput.value = stock.stock_code;
  if (stock.stock_code !== selectedCode) void selectStock(stock.stock_code);
}

function renderReports(reports: Report[]): void {
  const actualDates = statementDates.all;
  const sortedActualDates = [...actualDates].sort();
  const dates = sortedActualDates.length
    ? quarterEndsFrom(sortedActualDates[0], REPORTING_DATE_END)
    : [];
  reportDates.hidden = dates.length === 0;
  dateChips.replaceChildren();
  for (const date of dates) {
    const reportsForDate = reports.filter(report => report.reporting_date === date);
    const deprecatedOnly = reportsForDate.length > 0
      && reportsForDate.every(report => report.digestion_stage === "Deprecated");
    const hasNonCashFlowOkReport = reportsForDate.some(report =>
      report.digestion_stage !== "Deprecated" && !CASH_FLOW_OK_STAGES.has(report.digestion_stage));
    const hasCashFlowOk = reportsForDate.some(report => report.digestion_stage === "CashFlowOK");
    const chip = document.createElement("span");
    const missing = !actualDates.has(date);
    const stages = [...new Set(reportsForDate
      .filter(report => report.digestion_stage !== "Deprecated" && report.digestion_stage !== "CashFlowOK")
      .map(report => report.digestion_stage))];
    chip.textContent = missing
      ? `${date} · Missing`
      : deprecatedOnly ? `${date} · Deprecated`
        : stages.length ? `${date} · ${stages.join(", ")}` : date;
    chip.className = missing ? "missing-date" : "";
    if (stages.length || deprecatedOnly) chip.classList.add("stage-date");
    stages.forEach(stage => {
      const stageClass = ERROR_STAGE_CHIP_CLASSES[stage];
      if (stageClass) chip.classList.add(stageClass);
    });
    if (hasCashFlowOk && stages.length === 0 && !deprecatedOnly) chip.classList.add("stage-cash-flow-ok");
    chip.title = missing
      ? `${date} has no enrolled report`
      : deprecatedOnly ? `${date} has only deprecated reports`
      : stages.length ? `${date}: ${stages.join(", ")}` : `${date} has a completed cash-flow report`;
    if (missing || deprecatedOnly || hasNonCashFlowOkReport) {
      const reportForCopy = reportsForDate.find(report =>
        report.digestion_stage !== "Deprecated" && !CASH_FLOW_OK_STAGES.has(report.digestion_stage),
      ) || reportsForDate[0];
      const filePath = fullPath(reportForCopy?.local_path || null);
      chip.append(
        copyButton(filePath, "full file path", "F"),
        copyButton(reportForCopy?.pdf_hash || null, "full hash", "H"),
      );
    }
    dateChips.append(chip);
  }
  reportDates.hidden = dateChips.childElementCount === 0;

  rows.replaceChildren();
  const sortedReports = [...reports].sort((left, right) => {
    if (!left.reporting_date) return right.reporting_date ? 1 : 0;
    if (!right.reporting_date) return -1;
    return right.reporting_date.localeCompare(left.reporting_date);
  });
  for (const report of sortedReports) {
    const row = document.createElement("tr");
    const stage = document.createElement("select");
    stage.className = `stage-select ${stageClass(report.digestion_stage)}`;
    stage.setAttribute("aria-label", `Stage for ${report.stock_code || "report"} ${report.reporting_date || ""}`);
    for (const value of [...new Set([...REPORT_STAGES, report.digestion_stage])]) {
      stage.add(new Option(value, value));
    }
    stage.value = report.digestion_stage;
    stage.addEventListener("change", async () => {
      const previousStage = report.digestion_stage;
      const nextStage = stage.value;
      stage.disabled = true;
      try {
        const response = await fetch(`/api/report-digestion/${encodeURIComponent(report.pdf_hash)}/stage`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ digestion_stage: nextStage }),
        });
        if (!response.ok) throw new Error(`Unable to update report stage (HTTP ${response.status}).`);
        report.digestion_stage = nextStage;
        renderStatement();
      } catch (reason) {
        stage.value = previousStage;
        error.textContent = reason instanceof Error ? reason.message : "Unable to update report stage.";
        error.hidden = false;
      } finally {
        stage.disabled = false;
      }
    });
    const stageCell = document.createElement("td");
    stageCell.append(stage);
    const fileCell = document.createElement("td");
    fileCell.className = "copyable-cell";
    fileCell.append(document.createTextNode(fileName(report.local_path)), copyButton(fullPath(report.local_path), "full file path"));
    const hash = document.createElement("code");
    hash.textContent = report.pdf_hash.slice(0, 12);
    hash.title = report.pdf_hash;
    const hashCell = document.createElement("td");
    hashCell.className = "copyable-cell";
    hashCell.append(hash, copyButton(report.pdf_hash, "full hash"));
    const markdownCell = document.createElement("td");
    markdownCell.className = "markdown-cell";
    markdownCell.append(createMarkdownExportControls(report));
    row.append(
      textCell(report.reporting_date),
      stageCell,
      fileCell,
      markdownCell,
      hashCell,
    );
    rows.append(row);
  }
  if (!reports.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.className = "empty-cell";
    cell.textContent = "No reports";
    row.append(cell);
    rows.append(row);
  }
}

function createMarkdownExportControls(report: Report): HTMLDivElement {
  const control = document.createElement("div");
  control.className = "stock-md-export-control";
  const statements = [
    ["balance_sheet", "BS"],
    ["income_statement", "IS"],
    ["cash_flow_statement", "CF"],
  ] as const;
  const buttons = statements.map(([statement, abbreviation]) => {
    const exported = report.md_exported_by_statement?.[statement] ?? report.md_exported === "true";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "stock-md-export-button";
    button.textContent = exported ? `${abbreviation} exported` : `export ${abbreviation}`;
    button.disabled = exported;
    if (exported) button.classList.add("is-exported");
    button.setAttribute("aria-label", `${exported ? "Exported" : "Export"} ${abbreviation} Markdown for ${report.pdf_hash}`);
    button.addEventListener("click", async () => {
      button.disabled = true;
      feedback.textContent = "Exporting…";
      try {
        const response = await fetch(
          `/api/report-digestion/${encodeURIComponent(report.pdf_hash)}/export-md/${statement}`,
          { method: "POST" },
        );
        if (!response.ok) {
          const body = await response.json().catch(() => ({})) as { detail?: string };
          throw new Error(body.detail || `Unable to export Markdown (HTTP ${response.status}).`);
        }
        button.textContent = `${abbreviation} exported`;
        button.classList.add("is-exported");
        report.md_exported_by_statement = { ...report.md_exported_by_statement, [statement]: true };
        report.md_exported = String(statements.every(([key]) => report.md_exported_by_statement?.[key]));
        removeButton.hidden = false;
        removeButton.disabled = false;
        feedback.textContent = "";
      } catch (reason) {
        feedback.textContent = reason instanceof Error ? reason.message : "Unable to export Markdown.";
        button.disabled = false;
      }
    });
    return button;
  });
  const feedback = document.createElement("span");
  feedback.className = "stock-md-feedback";
  feedback.setAttribute("role", "status");
  const removeButton = document.createElement("button");
  removeButton.type = "button";
  removeButton.className = "stock-md-remove-button";
  removeButton.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true" focusable="false"><path d="M2.5 4h11M6 4V2.5h4V4m2.5 0-.6 9.2a1 1 0 0 1-1 .8H5.1a1 1 0 0 1-1-.8L3.5 4m3 2.2v5m3-5v5"/></svg>';
  removeButton.title = `Remove exported Markdown for ${report.pdf_hash}`;
  removeButton.setAttribute("aria-label", removeButton.title);
  removeButton.hidden = !Object.values(report.md_exported_by_statement || {}).some(Boolean)
    && report.md_exported !== "true";
  removeButton.addEventListener("click", async () => {
    if (!window.confirm(`Remove this report's exported Markdown files?\n\n${report.pdf_hash}\n${report.stock_code || "—"} · ${report.reporting_date || "—"}`)) return;
    removeButton.disabled = true;
    feedback.textContent = "Removing…";
    try {
      const response = await fetch(`/api/report-digestion/${encodeURIComponent(report.pdf_hash)}/export-md`, { method: "DELETE" });
      if (!response.ok) {
        const body = await response.json().catch(() => ({})) as { detail?: string };
        throw new Error(body.detail || `Unable to remove exported Markdown (HTTP ${response.status}).`);
      }
      report.md_exported = "false";
      report.md_exported_by_statement = {};
      for (const [index, button] of buttons.entries()) {
        button.textContent = `export ${statements[index][1]}`;
        button.disabled = false;
        button.classList.remove("is-exported");
      }
      removeButton.hidden = true;
      feedback.textContent = "";
    } catch (reason) {
      feedback.textContent = reason instanceof Error ? reason.message : "Unable to remove exported Markdown.";
      removeButton.disabled = false;
    }
  });
  control.append(...buttons, removeButton, feedback);
  return control;
}

function textCell(value: string | null): HTMLTableCellElement {
  const cell = document.createElement("td");
  cell.textContent = value || "—";
  return cell;
}

async function loadReports(stockCode: string, currentRequest: number): Promise<void> {
  const allReports: Report[] = [];
  let page = 1;
  let totalPages = 1;
  do {
    const query = new URLSearchParams({
      report_group: "Search",
      stock_code: stockCode,
      page: String(page),
      page_size: "100",
    });
    const response = await fetch(`/api/report-digestion?${query}`);
    if (!response.ok) throw new Error(`Unable to load reports (HTTP ${response.status}).`);
    const data: ReportPage = await response.json();
    allReports.push(...data.items);
    totalPages = data.total_pages;
    page += 1;
  } while (page <= totalPages);
  if (currentRequest !== requestId) return;
  selectedReports = allReports;
  const statementResults = await Promise.all(
    (Object.entries(STATEMENT_ENDPOINTS) as [Exclude<Statement, "all">, string][]).map(async ([statement, endpoint]) => {
      const response = await fetch(`${endpoint}/${encodeURIComponent(stockCode)}`);
      if (!response.ok) throw new Error(`Unable to load ${statement.replaceAll("_", " ")} data (HTTP ${response.status}).`);
      const items: StatementItem[] = await response.json();
      return [statement, new Set(items.map(item => item.reporting_date))] as const;
    }),
  );
  statementDates = {
    all: new Set(allReports.map(report => report.reporting_date).filter((date): date is string => Boolean(date))),
    ...Object.fromEntries(statementResults),
  } as Record<Statement, Set<string>>;
  renderStatement();
}

function renderStatement(): void {
  const reports = selectedReports;
  renderTabCounts();
  const reportingPeriodCount = new Set(
    reports.map(report => report.reporting_date).filter((date): date is string => Boolean(date)),
  ).size;
  selectedSummary.textContent = `${reports.length} reports · ${reportingPeriodCount} reporting periods`;
  renderReports(reports);
}

function renderTabCounts(): void {
  for (const countElement of statementCounts) {
    const category = countElement.dataset.countFor;
    const count = category === "all"
      ? countNonCashFlowOkChips()
      : category === "extract_err" || category === "audit_err"
        ? selectedReports.filter(report => report.digestion_stage === (category === "extract_err" ? "ExtractErr" : "AuditErr")).length
        : selectedReports.filter(report => report.digestion_stage === ERROR_STAGES[category as Exclude<Statement, "all">]).length;
    countElement.textContent = count.toLocaleString();
  }
}

function countNonCashFlowOkChips(): number {
  const actualDates = statementDates.all;
  const sortedActualDates = [...actualDates].sort();
  if (!sortedActualDates.length) return 0;
  const dates = quarterEndsFrom(sortedActualDates[0], REPORTING_DATE_END);
  return dates.filter(date => {
    if (!actualDates.has(date)) return true;
    const reportsForDate = selectedReports.filter(report => report.reporting_date === date);
    const deprecatedOnly = reportsForDate.length > 0
      && reportsForDate.every(report => report.digestion_stage === "Deprecated");
    const otherStages = reportsForDate.filter(report =>
      report.digestion_stage !== "Deprecated" && !CASH_FLOW_OK_STAGES.has(report.digestion_stage));
    return deprecatedOnly || otherStages.length > 0;
  }).length;
}

async function selectStock(stockCode: string): Promise<void> {
  selectedCode = stockCode;
  const url = new URL(window.location.href);
  url.searchParams.set("stock", stockCode);
  url.hash = "";
  window.history.replaceState(null, "", url);
  stockCodeInput.value = stockCode;
  document.title = `${stockCode} · ${basePageTitle}`;
  renderStocks();
  const stock = stocks.find(item => item.stock_code === stockCode);
  selectedTitle.textContent = stock ? `${stock.stock_code} · ${stock.stock_name || "Unnamed"}` : stockCode;
  renderSelectedStatusEditor();
  selectedSummary.textContent = "Loading…";
  rows.replaceChildren();
  reportDates.hidden = true;
  error.hidden = true;
  card.setAttribute("aria-busy", "true");
  const currentRequest = ++requestId;
  try {
    await loadReports(stockCode, currentRequest);
  } catch (reason) {
    if (currentRequest !== requestId) return;
    selectedSummary.textContent = "";
    error.textContent = reason instanceof Error ? reason.message : "Unable to load reports.";
    error.hidden = false;
  } finally {
    if (currentRequest === requestId) card.setAttribute("aria-busy", "false");
  }
}

async function loadStocks(): Promise<void> {
  refresh.disabled = true;
  stockCodeInput.disabled = true;
  error.hidden = true;
  try {
    const response = await fetch("/api/balance_sheet_items");
    if (!response.ok) throw new Error(`Unable to load stocks (HTTP ${response.status}).`);
    const data: Stock[] = await response.json();
    stocks = data;
    renderStockCodeSuggestions(stocks);
    if (!stocks.length) {
      document.title = basePageTitle;
      stocksElement.textContent = "No stocks available.";
      stockCount.textContent = "0";
      reportTotal.textContent = "Total reports: 0";
      return;
    }
    if (!stocks.some(stock => stock.stock_code === selectedCode)) selectedCode = stocks[0].stock_code;
    renderStocks();
    await selectStock(selectedCode);
  } catch (reason) {
    error.textContent = reason instanceof Error ? reason.message : "Unable to load stocks.";
    error.hidden = false;
  } finally {
    refresh.disabled = false;
    stockCodeInput.disabled = false;
  }
}

refresh.addEventListener("click", () => void loadStocks());
stockCodeInput.addEventListener("input", () => {
  stockCodeInput.setCustomValidity("");
  stockCodeSuggestions.hidden = false;
  updateStockCodeSuggestions();
});
stockCodeInput.addEventListener("focus", () => {
  if (stockCodeInput.value.trim()) updateStockCodeSuggestions();
});
stockCodeInput.addEventListener("blur", () => {
  window.setTimeout(() => {
    stockCodeSuggestions.hidden = true;
    stockCodeInput.setAttribute("aria-expanded", "false");
  }, 100);
});
stockCodeInput.addEventListener("change", applyStockCodeInput);
stockCodeInput.addEventListener("keydown", event => {
  if (event.key === "ArrowDown" && suggestionMatches.length) {
    event.preventDefault();
    stockCodeSuggestions.hidden = false;
    stockCodeInput.setAttribute("aria-expanded", "true");
    highlightStockSuggestion(highlightedSuggestion + 1);
    return;
  }
  if (event.key === "ArrowUp" && suggestionMatches.length) {
    event.preventDefault();
    highlightStockSuggestion(highlightedSuggestion < 0 ? suggestionMatches.length - 1 : highlightedSuggestion - 1);
    return;
  }
  if (event.key === "Enter") {
    event.preventDefault();
    if (highlightedSuggestion >= 0) {
      chooseStockSuggestion(highlightedSuggestion);
      return;
    }
    applyStockCodeInput();
    stockCodeSuggestions.hidden = true;
    stockCodeInput.setAttribute("aria-expanded", "false");
  } else if (event.key === "Escape") {
    stockCodeSuggestions.hidden = true;
    stockCodeInput.setAttribute("aria-expanded", "false");
  }
});
showDoneStocksToggle.checked = showDoneStocks;
showDoneStocksToggle.addEventListener("change", () => {
  showDoneStocks = showDoneStocksToggle.checked;
  localStorage.setItem(SHOW_DONE_STOCKS_KEY, String(showDoneStocks));
  renderStocks();
});
void loadStocks();
