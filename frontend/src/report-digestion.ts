import "./reports-admin.css";
import "./report-digestion.css";

type Report = Record<string, string | null> & {
  pdf_hash: string;
  digestion_stage: string;
  md_exported?: string | null;
  md_exported_by_statement?: Record<string, boolean>;
};
type ReportPage = { items: Report[]; page: number; page_size: number; total: number; total_pages: number };
const rows = document.querySelector<HTMLTableSectionElement>("#reports")!;
const previous = document.querySelector<HTMLButtonElement>("#previous")!;
const next = document.querySelector<HTMLButtonElement>("#next")!;
const refresh = document.querySelector<HTMLButtonElement>("#refresh")!;
const size = document.querySelector<HTMLSelectElement>("#page-size")!;
const reportTabs = Array.from(document.querySelectorAll<HTMLButtonElement>('.report-tabs [role="tab"]'));
const reportPanel = document.querySelector<HTMLElement>("#report-panel")!;
const searchForm = document.querySelector<HTMLFormElement>("#report-search")!;
const searchFields = document.querySelector<HTMLFieldSetElement>("#search-fields")!;
const searchHash = document.querySelector<HTMLInputElement>("#search-pdf-hash")!;
const searchStock = document.querySelector<HTMLInputElement>("#search-stock-code")!;
const searchReportingDate = document.querySelector<HTMLInputElement>("#search-reporting-date")!;
const searchStage = document.querySelector<HTMLSelectElement>("#search-stage")!;
let searchFilters: Record<string, string> = {};
let reportGroup = "Search";
const summary = document.querySelector<HTMLElement>("#summary")!;
const label = document.querySelector<HTMLElement>("#page-label")!;
const error = document.querySelector<HTMLElement>("#error")!;
let page = 1, totalPages = 1, loading = false;
const stages = ["FileOK", "FileErr", "FileOCR", "ExtractOK", "ExtractErr",
  "AuditOK", "AuditErr", "Deprecated", "DuplicateDate", "BalanceOK", "BalanceErr",
  "IncomeOK", "IncomeErr", "CashFlowOK", "CashFlowErr",
];
for (const stage of stages) {
  searchStage.add(new Option(stage, stage));
}

function stageEditor(report: Report): HTMLDivElement {
  const editor = document.createElement("div");
  editor.className = "stage-editor";
  const select = document.createElement("select");
  select.setAttribute("aria-label", `Stage for report ${report.pdf_hash}`);
  for (const value of stages) {
    const option = document.createElement("option");
    option.value = option.textContent = value;
    select.append(option);
  }
  select.value = report.digestion_stage;
  const save = document.createElement("button");
  save.type = "button";
  save.textContent = "Save";
  save.disabled = true;
  save.setAttribute("aria-label", `Save stage for report ${report.pdf_hash}`);
  const feedback = document.createElement("span");
  feedback.setAttribute("role", "status");
  feedback.className = "stage-feedback";
  select.addEventListener("change", () => {
    save.disabled = select.value === report.digestion_stage;
    feedback.textContent = "";
  });
  save.addEventListener("click", async () => {
    select.disabled = save.disabled = true;
    feedback.textContent = "Saving…";
    try {
      const response = await fetch(`/api/report-digestion/${encodeURIComponent(report.pdf_hash)}/stage`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ digestion_stage: select.value }),
      });
      if (!response.ok) throw new Error(`Unable to save stage (HTTP ${response.status}).`);
      const updated: Pick<Report, "digestion_stage" | "updated_at"> = await response.json();
      Object.assign(report, updated);
      await load();
      feedback.textContent = "Saved";
      summary.textContent += " · Stage saved";
    } catch (reason) {
      feedback.textContent = reason instanceof Error ? reason.message : "Unable to save stage.";
    } finally {
      select.disabled = false;
      save.disabled = select.value === report.digestion_stage;
    }
  });
  editor.append(select, save, feedback);
  return editor;
}

function cell(value: string | null | undefined, mono = false): HTMLTableCellElement {
  const td = document.createElement("td");
  td.textContent = value || "—";
  if (value) td.title = value;
  if (mono) td.className = "mono";
  return td;
}

function formatJson(value: string): string {
  try {
    return JSON.stringify(JSON.parse(value), null, 2);
  } catch {
    return value;
  }
}

function datePart(value: string | null | undefined): string {
  const match = value?.match(/(?:^|\D)(\d{4})[-/]?(\d{2})[-/]?(\d{2})(?:\D|$)/);
  return match ? `${match[1]}-${match[2]}-${match[3]}` : "";
}

function textDetails(value: string | null | undefined, title: string, prettyJson = false): HTMLTableCellElement {
  const td = cell(null);
  td.className = "digestion-content";
  if (value) {
    const details = document.createElement("details");
    const heading = document.createElement("summary");
    heading.textContent = title;
    const copyControl = document.createElement("span");
    copyControl.className = "copy-control";
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "copy-path";
    copy.textContent = "Copy";
    copy.title = `Copy ${title.toLowerCase().replace(/^view /, "")}`;
    copy.setAttribute("aria-label", copy.title);
    const feedback = document.createElement("span");
    feedback.className = "copy-feedback";
    feedback.setAttribute("role", "status");
    let feedbackTimer: ReturnType<typeof setTimeout> | undefined;
    copy.addEventListener("click", async event => {
      event.preventDefault();
      event.stopPropagation();
      clearTimeout(feedbackTimer);
      copy.disabled = true;
      feedback.textContent = "";
      try {
        await navigator.clipboard.writeText(value);
        feedback.textContent = "Copied";
      } catch {
        feedback.textContent = "Copy failed";
      } finally {
        copy.disabled = false;
        feedbackTimer = setTimeout(() => { feedback.textContent = ""; }, 2000);
      }
    });
    copyControl.append(copy, feedback);
    heading.append(copyControl);
    const text = document.createElement("pre");
    text.textContent = prettyJson ? formatJson(value) : value;
    details.append(heading, text);
    td.replaceChildren(details);
  }
  return td;
}

function render(items: Report[]): void {
  rows.replaceChildren();
  for (const report of items) {
    const tr = document.createElement("tr");
    const hash = cell(report.pdf_hash, true);
    hash.textContent = report.pdf_hash.slice(0, 6);
    const stage = cell(report.digestion_stage);
    const badge = document.createElement("button");
    badge.type = "button";
    const hasIssues = report.digestion_stage.endsWith("Error") || report.digestion_stage === "AuditErr"
      || report.digestion_stage.endsWith("Err");
    const passed = report.digestion_stage.endsWith("Success") || report.digestion_stage.endsWith("OK");
    badge.className = `badge ${hasIssues ? "error" : passed ? "done" : "pending"}`;
    badge.textContent = report.digestion_stage;
    badge.setAttribute("aria-expanded", "false");
    badge.setAttribute("aria-label", `Edit stage ${report.digestion_stage}`);
    const editor = stageEditor(report);
    editor.hidden = true;
    badge.addEventListener("click", () => {
      editor.hidden = !editor.hidden;
      badge.setAttribute("aria-expanded", String(!editor.hidden));
    });
    stage.replaceChildren(badge);
    const download = cell(report.download_url);
    if (report.download_url) {
      try {
        const url = new URL(report.download_url);
        if (["http:", "https:"].includes(url.protocol)) {
          const link = document.createElement("a");
          link.href = url.href;
          link.textContent = "Download PDF ↗";
          link.title = report.download_url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          download.replaceChildren(link);
        }
      } catch { /* Invalid URLs remain plain text. */ }
    }
    const local = cell(report.local_path, true);
    if (report.local_path) {
      const filename = report.local_path.split(/[\\/]/).pop() || report.local_path;
      local.textContent = filename.length > 16 ? `${filename.slice(0, 16)}…` : filename;
      const open = document.createElement("a");
      const localUrl = new URL("file:///");
      localUrl.pathname = report.local_path.startsWith("/")
        ? report.local_path
        : `${import.meta.env.VITE_PROJECT_DIR}${report.local_path}`;
      open.href = localUrl.href;
      open.textContent = local.textContent;
      open.title = report.local_path;
      open.target = "_blank";
      open.rel = "noopener noreferrer";
      local.replaceChildren(open);
      const path = decodeURIComponent(localUrl.pathname);
      const projectParts = (import.meta.env.VITE_PROJECT_DIR as string).split("/").filter(Boolean);
      const fileParts = path.split("/").filter(Boolean);
      let shared = 0;
      while (shared < projectParts.length && projectParts[shared] === fileParts[shared]) shared++;
      const relativePath = "../".repeat(projectParts.length - shared) + fileParts.slice(shared).join("/");
      for (const [buttonLabel, copyValue, description] of [
        ["F", path, "Copy full PDF local path"],
        ["R", relativePath, "Copy PDF path relative to project directory"],
      ]) {
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "copy-path";
      copy.textContent = buttonLabel;
      copy.title = `${description}: ${copyValue}`;
      copy.setAttribute("aria-label", `${description}: ${copyValue}`);
      const feedback = document.createElement("span");
      feedback.className = "copy-feedback";
      feedback.setAttribute("role", "status");
      const copyControl = document.createElement("span");
      copyControl.className = "copy-control";
      copyControl.append(copy, feedback);
      let feedbackTimer: ReturnType<typeof setTimeout> | undefined;
      copy.addEventListener("click", async () => {
        clearTimeout(feedbackTimer);
        copy.disabled = true;
        feedback.textContent = "";
        try {
          await navigator.clipboard.writeText(copyValue);
          feedback.textContent = "Copied";
        } catch {
          feedback.textContent = "Copy failed";
        } finally {
          copy.disabled = false;
          feedbackTimer = setTimeout(() => { feedback.textContent = ""; }, 2000);
        }
      });
      local.classList.add("pdf-local-path");
      local.append(copyControl);
      }
    }
    const files = cell(null);
    files.className = "pdf-files";
    const sourceLine = document.createElement("div");
    sourceLine.className = "pdf-source-line";
    const localLine = document.createElement("div");
    localLine.className = "pdf-local-line";
    sourceLine.append(...Array.from(download.childNodes));
    localLine.append(...Array.from(local.childNodes));
    sourceLine.title = report.download_url || "No download URL";
    localLine.title = report.local_path || "No local PDF path";
    const creationLine = document.createElement("div");
    creationLine.className = "pdf-creation-date";
    creationLine.textContent = `Created: ${report.pdf_creation_date || "—"}`;
    creationLine.title = "PDF creation date";
    if (datePart(report.pdf_creation_date) &&
        datePart(report.pdf_creation_date) === datePart(report.reporting_date)) {
      creationLine.classList.add("pdf-creation-date-warning");
    }
    const metadataLine = document.createElement("div");
    metadataLine.className = "pdf-metadata";
    metadataLine.textContent = `${report.stock_code || "—"} · ${report.reporting_date || "—"}`;
    metadataLine.title = `Stock code: ${report.stock_code || "—"}; Reporting date: ${report.reporting_date || "—"}`;
    const downloadReport = textDetails(report.download_report, "Download report", true);
    const downloadReportLine = document.createElement("div");
    downloadReportLine.className = "pdf-download-report";
    downloadReportLine.append(...Array.from(downloadReport.childNodes));
    files.replaceChildren(sourceLine, localLine, creationLine, metadataLine, downloadReportLine);
    const content = document.createElement("div");
    const fields = [
      ["balance_sheet", "Balance sheet"],
      ["income_statement", "Income statement"],
      ["cash_flow_statement", "Cash flow statement"],
    ];
    for (const [key, title] of fields) {
      if (!content.querySelector("details")) content.replaceChildren();
      const details = document.createElement("details");
      const heading = document.createElement("summary");
      const byteCount = new TextEncoder().encode(report[key] || "").byteLength;
      heading.textContent = `${title}(${byteCount})`;
      heading.title = `${byteCount.toLocaleString()} UTF-8 bytes`;
      const copyControl = document.createElement("span");
      copyControl.className = "copy-control";
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "copy-path";
      copy.textContent = "Copy";
      copy.title = `Copy ${title.toLowerCase()}`;
      copy.setAttribute("aria-label", `Copy ${title.toLowerCase()}`);
      const statement = report[key];
      copy.disabled = !statement;
      const feedback = document.createElement("span");
      feedback.className = "copy-feedback";
      feedback.setAttribute("role", "status");
      let feedbackTimer: ReturnType<typeof setTimeout> | undefined;
      copy.addEventListener("click", async event => {
        event.preventDefault();
        event.stopPropagation();
        if (!statement) return;
        clearTimeout(feedbackTimer);
        copy.disabled = true;
        feedback.textContent = "";
        try {
          await navigator.clipboard.writeText(statement);
          feedback.textContent = "Copied";
        } catch {
          feedback.textContent = "Copy failed";
        } finally {
          copy.disabled = false;
          feedbackTimer = setTimeout(() => { feedback.textContent = ""; }, 2000);
        }
      });
      copyControl.append(copy, feedback);
      heading.append(copyControl);
      const text = document.createElement("pre");
      text.textContent = report[key] || "Not extracted yet.";
      details.append(heading, text);
      content.append(details);
    }
    const date = report.updated_at ? new Date(report.updated_at) : null;
    const updated = cell(report.updated_at);
    if (date && !Number.isNaN(date.getTime())) {
      const dateLine = document.createElement("div");
      dateLine.textContent = date.toLocaleDateString();
      const timeLine = document.createElement("div");
      timeLine.textContent = date.toLocaleTimeString();
      updated.replaceChildren(dateLine, timeLine);
    }
    updated.classList.add("updated-at");
    const hashText = document.createElement("div");
    hashText.className = "pdf-hash-line";
    hashText.textContent = hash.textContent;
    hashText.title = report.pdf_hash;
    const hashCopyControl = document.createElement("span");
    hashCopyControl.className = "copy-control";
    const hashCopy = document.createElement("button");
    hashCopy.type = "button";
    hashCopy.className = "hash-copy-button";
    hashCopy.title = "Copy full PDF hash";
    hashCopy.setAttribute("aria-label", `Copy full PDF hash: ${report.pdf_hash}`);
    hashCopy.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true" focusable="false"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5V4a1.5 1.5 0 0 0-1.5-1.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5"/></svg>';
    const hashFeedback = document.createElement("span");
    hashFeedback.className = "copy-feedback";
    hashFeedback.setAttribute("role", "status");
    let hashFeedbackTimer: ReturnType<typeof setTimeout> | undefined;
    hashCopy.addEventListener("click", async () => {
      clearTimeout(hashFeedbackTimer);
      hashCopy.disabled = true;
      hashFeedback.textContent = "";
      try {
        await navigator.clipboard.writeText(report.pdf_hash);
        hashFeedback.textContent = "Copied";
      } catch {
        hashFeedback.textContent = "Copy failed";
      } finally {
        hashCopy.disabled = false;
        hashFeedbackTimer = setTimeout(() => { hashFeedback.textContent = ""; }, 2000);
      }
    });
    hashCopyControl.append(hashCopy, hashFeedback);
    hashText.append(hashCopyControl);
    const deleteControl = document.createElement("span");
    deleteControl.className = "delete-enrollment-control";
    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "delete-enrollment";
    deleteButton.title = `Permanently delete enrollment for ${report.pdf_hash}`;
    deleteButton.setAttribute("aria-label", deleteButton.title);
    deleteButton.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true" focusable="false"><path d="M2.5 4h11M6 4V2.5h4V4m2.5 0-.6 9.2a1 1 0 0 1-1 .8H5.1a1 1 0 0 1-1-.8L3.5 4m3 2.2v5m3-5v5"/></svg>';
    deleteButton.addEventListener("click", async () => {
      if (!window.confirm(`Permanently remove this report's enrollment? The PDF will be deleted only if it is inside the reports directory.\n\n${report.pdf_hash}\n${report.stock_code || "—"} · ${report.reporting_date || "—"}`)) return;
      deleteButton.disabled = true;
      error.hidden = true;
      try {
        const response = await fetch(`/api/report-digestion/${encodeURIComponent(report.pdf_hash)}`, { method: "DELETE" });
        if (!response.ok) {
          const body = await response.json().catch(() => ({})) as { detail?: string };
          throw new Error(body.detail || `Unable to delete report enrollment (HTTP ${response.status}).`);
        }
        await load();
      } catch (reason) {
        error.textContent = reason instanceof Error ? reason.message : "Unable to delete report enrollment.";
        error.hidden = false;
        deleteButton.disabled = false;
      }
    });
    deleteControl.append(deleteButton);
    hashText.append(deleteControl);
    hash.classList.add("pdf-hash");
    const stageLine = document.createElement("div");
    stageLine.className = "pdf-stage-line";
    stageLine.append(...Array.from(stage.childNodes));
    stageLine.append(editor);
    hash.replaceChildren(hashText, stageLine);
    const digestionReports = cell(null);
    digestionReports.className = "digestion-content";
    const statementExports = report.md_exported_by_statement || {};
    const statementButtons = [
      ["balance_sheet", "BS", "Balance sheet"],
      ["income_statement", "IS", "Income statement"],
      ["cash_flow_statement", "CF", "Cash flow statement"],
    ] as const;
    const exportButtons = statementButtons.map(([statement, abbreviation, title]) => {
      const exported = statementExports[statement] ?? report.md_exported === "true";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "md-export-button";
      button.dataset.statement = statement;
      button.textContent = exported ? `${abbreviation} exported` : `export ${abbreviation}`;
      button.disabled = exported;
      if (exported) button.classList.add("md-exported");
      button.setAttribute("aria-label", `Export ${title} Markdown for ${report.pdf_hash}`);
      return button;
    });
    const exportFeedback = document.createElement("span");
    exportFeedback.className = "md-export-feedback";
    exportFeedback.setAttribute("role", "status");
    const removeExportButton = document.createElement("button");
    removeExportButton.type = "button";
    removeExportButton.className = "md-remove-button";
    removeExportButton.title = `Remove exported Markdown for ${report.pdf_hash}`;
    removeExportButton.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true" focusable="false"><path d="M2.5 4h11M6 4V2.5h4V4m2.5 0-.6 9.2a1 1 0 0 1-1 .8H5.1a1 1 0 0 1-1-.8L3.5 4m3 2.2v5m3-5v5"/></svg>';
    removeExportButton.hidden = !Object.values(statementExports).some(Boolean)
      && report.md_exported !== "true";
    removeExportButton.setAttribute("aria-label", `Remove exported Markdown for ${report.pdf_hash}`);
    removeExportButton.addEventListener("click", async () => {
      if (!window.confirm(`Remove this report's exported Markdown files?\n\n${report.pdf_hash}\n${report.stock_code || "—"} · ${report.reporting_date || "—"}`)) return;
      removeExportButton.disabled = true;
      exportFeedback.textContent = "Removing…";
      try {
        const response = await fetch(
          `/api/report-digestion/${encodeURIComponent(report.pdf_hash)}/export-md`,
          { method: "DELETE" },
        );
        if (!response.ok) {
          const body = await response.json().catch(() => ({})) as { detail?: string };
          throw new Error(body.detail || `Unable to remove exported Markdown (HTTP ${response.status}).`);
        }
        report.md_exported = "false";
        report.md_exported_by_statement = {};
        for (const button of exportButtons) {
          const abbreviation = button.dataset.statement === "balance_sheet" ? "BS"
            : button.dataset.statement === "income_statement" ? "IS" : "CF";
          button.textContent = `export ${abbreviation}`;
          button.disabled = false;
          button.classList.remove("md-exported");
        }
        removeExportButton.hidden = true;
        exportFeedback.textContent = "";
      } catch (reason) {
        exportFeedback.textContent = reason instanceof Error ? reason.message : "Unable to remove exported Markdown.";
        removeExportButton.disabled = false;
      }
    });
    for (const button of exportButtons) {
      button.addEventListener("click", async () => {
        const statement = button.dataset.statement!;
        button.disabled = true;
        exportFeedback.textContent = "Exporting…";
        try {
          const response = await fetch(
            `/api/report-digestion/${encodeURIComponent(report.pdf_hash)}/export-md/${statement}`,
            { method: "POST" },
          );
          if (!response.ok) {
            const body = await response.json().catch(() => ({})) as { detail?: string };
            throw new Error(body.detail || `Unable to export Markdown (HTTP ${response.status}).`);
          }
          const result = await response.json() as { statement: string };
          const abbreviation = statementButtons.find(([key]) => key === result.statement)?.[1];
          if (!abbreviation) throw new Error("Export response did not identify the statement.");
          button.textContent = `${abbreviation} exported`;
          button.classList.add("md-exported");
          report.md_exported_by_statement = {
            ...report.md_exported_by_statement,
            [statement]: true,
          };
          const allExported = statementButtons.every(([key]) => report.md_exported_by_statement?.[key]);
          report.md_exported = String(allExported);
          removeExportButton.hidden = false;
          removeExportButton.disabled = false;
          exportFeedback.textContent = "";
        } catch (reason) {
          exportFeedback.textContent = reason instanceof Error ? reason.message : "Unable to export Markdown.";
          button.disabled = false;
        }
      });
    }
    const exportControl = document.createElement("div");
    exportControl.className = "md-export-control";
    exportControl.append(...exportButtons, removeExportButton, exportFeedback);
    digestionReports.append(exportControl);
    for (const [value, title] of [
      [report.bs_digestion_report, "Balance sheet"],
      [report.is_digestion_report, "Income statement"],
      [report.cfs_digestion_report, "Cash flow statement"],
    ]) {
      if (!value) continue;
      const reportDetails = textDetails(value, title!, true);
      try {
        const parsed: unknown = JSON.parse(value);
        const passed = parsed && typeof parsed === "object"
          ? (parsed as { passed?: unknown }).passed
          : undefined;
        const summary = reportDetails.querySelector("summary");
        if (summary && passed === true) summary.classList.add("report-pass");
        if (summary && passed === false) summary.classList.add("report-fail");
      } catch {
        // Keep the default label color for non-JSON digestion reports.
      }
      digestionReports.append(...reportDetails.childNodes);
    }
    const extractionReport = textDetails(report.extraction_report, "Extraction report", true);
    extractionReport.append(...Array.from(content.childNodes));
    const extractionAudit = textDetails(report.extraction_audit, "Audit report", true);
    try {
      const audit: unknown = report.extraction_audit ? JSON.parse(report.extraction_audit) : undefined;
      const issues = audit && typeof audit === "object"
        ? (audit as { issues?: unknown }).issues
        : undefined;
      const summary = extractionAudit.querySelector("summary");
      if (summary && Array.isArray(issues)) {
        summary.classList.add(issues.length === 0 ? "report-pass" : "report-fail");
      }
    } catch {
      // Keep the default label color for invalid audit reports.
    }
    extractionReport.append(...Array.from(extractionAudit.childNodes));
    tr.append(hash, files,
      extractionReport,
      digestionReports,
      updated);
    rows.append(tr);
  }
  if (!items.length) {
    const td = cell("No reports match the selected filter.");
    td.colSpan = 5;
    td.className = "empty";
    const tr = document.createElement("tr");
    tr.append(td);
    rows.append(tr);
  }
}

async function load(requestedPage = page): Promise<void> {
  if (loading) return;
  loading = true;
  previous.disabled = next.disabled = refresh.disabled = size.disabled = true;
  reportTabs.forEach(tab => { tab.disabled = true; });
  searchFields.disabled = true;
  error.hidden = true;
  summary.textContent = "Loading reports…";
  rows.closest("table")!.setAttribute("aria-busy", "true");
  try {
    const parameters = new URLSearchParams({page: String(requestedPage), page_size: size.value, report_group: reportGroup});
    if (reportGroup === "Search") {
      for (const [key, value] of Object.entries(searchFilters)) {
        if (value) parameters.set(key, value);
      }
    }
    const response = await fetch(`/api/report-digestion?${parameters}`);
    if (!response.ok) throw new Error(`Unable to load report digestion (HTTP ${response.status}). Check the API, database, and schema.`);
    const data: ReportPage = await response.json();
    page = data.page;
    totalPages = data.total_pages;
    render(data.items);
    const start = data.total ? (page - 1) * data.page_size + 1 : 0;
    summary.textContent = `${start}–${start ? start + data.items.length - 1 : 0} of ${data.total.toLocaleString()} reports`;
    label.textContent = `Page ${page} of ${totalPages}`;
  } catch (reason) {
    error.textContent = reason instanceof Error ? reason.message : "Unable to load reports.";
    error.hidden = false;
    summary.textContent = rows.children.length ? "Showing previously loaded reports" : "Reports unavailable";
  } finally {
    loading = false;
    previous.disabled = page <= 1;
    next.disabled = page >= totalPages;
    refresh.disabled = size.disabled = false;
    reportTabs.forEach(tab => { tab.disabled = false; });
    searchFields.disabled = false;
    rows.closest("table")!.setAttribute("aria-busy", "false");
  }
}
previous.addEventListener("click", () => void load(page - 1));
next.addEventListener("click", () => void load(page + 1));
refresh.addEventListener("click", () => void load());
size.addEventListener("change", () => void load(1));
searchForm.addEventListener("submit", event => {
  event.preventDefault();
  if (loading || reportGroup !== "Search") return;
  searchFilters = {
    pdf_hash: searchHash.value.trim(),
    stock_code: searchStock.value.trim(),
    reporting_date: searchReportingDate.value,
    digestion_stage: searchStage.value,
  };
  void load(1);
});
document.querySelector<HTMLButtonElement>("#clear-search")!.addEventListener("click", () => {
  if (loading) return;
  searchForm.reset();
  searchFilters = {};
  void load(1);
});
for (const tab of reportTabs) {
  tab.addEventListener("click", () => {
    if (loading || reportGroup === tab.dataset.group) return;
    reportGroup = tab.dataset.group!;
    searchForm.hidden = reportGroup !== "Search";
    for (const item of reportTabs) {
      item.setAttribute("aria-selected", String(item === tab));
      item.tabIndex = item === tab ? 0 : -1;
    }
    reportPanel.setAttribute("aria-labelledby", tab.id);
    rows.replaceChildren();
    page = totalPages = 1;
    label.textContent = "Page 1 of 1";
    void load(1);
  });
  tab.addEventListener("keydown", event => {
    const index = reportTabs.indexOf(tab);
    const target = event.key === "ArrowRight" ? (index + 1) % reportTabs.length
      : event.key === "ArrowLeft" ? (index + reportTabs.length - 1) % reportTabs.length
      : event.key === "Home" ? 0 : event.key === "End" ? reportTabs.length - 1 : -1;
    if (target < 0) return;
    event.preventDefault();
    reportTabs[target].focus();
    reportTabs[target].click();
  });
}
document.addEventListener("keydown", event => {
  if (event.target instanceof HTMLElement && event.target.closest("input, select, textarea, [contenteditable]")) return;
  if (event.key === "PageDown" && !next.disabled) { event.preventDefault(); void load(page + 1); }
  if (event.key === "PageUp" && !previous.disabled) { event.preventDefault(); void load(page - 1); }
});
void load();
