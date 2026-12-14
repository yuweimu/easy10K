"""Operations and report-management endpoints.

Public statement and report pages are registered separately from these
administrative routes. URL paths intentionally remain unchanged for now.
"""

from pathlib import Path
import logging
from typing import Callable, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from exported_markdown import exported_markdown_paths
from line_item_storage import LineItemStorage, ReportDigestionStage, StockEnrollment
from report_renderer import render_report


router = APIRouter(tags=["admin"])


class ReportStageUpdate(BaseModel):
    digestion_stage: ReportDigestionStage


class StockEnrollmentUpdate(BaseModel):
    enrollment: StockEnrollment


_storage_factory: Callable[[], LineItemStorage] = LineItemStorage
_logger_provider: Callable[[], object] = lambda: logging.getLogger(__name__)
_project_dir_provider: Callable[[], Path] = lambda: Path(__file__).resolve().parents[1]
_markdown_paths_provider = exported_markdown_paths
_report_renderer = render_report


def configure_runtime(
    *,
    storage_factory: Callable[[], LineItemStorage],
    logger_provider: Callable[[], object],
    project_dir_provider: Callable[[], Path],
    markdown_paths_provider: Callable = exported_markdown_paths,
    report_renderer: Callable = render_report,
) -> None:
    """Inject application dependencies while keeping handlers independently importable."""
    global _storage_factory, _logger_provider, _project_dir_provider
    global _markdown_paths_provider, _report_renderer
    _storage_factory = storage_factory
    _logger_provider = logger_provider
    _project_dir_provider = project_dir_provider
    _markdown_paths_provider = markdown_paths_provider
    _report_renderer = report_renderer


def _logger():
    return _logger_provider()


@router.patch("/stock-metadata/{stock_code}/enrollment")
def update_stock_enrollment(stock_code: str, data: StockEnrollmentUpdate) -> dict:
    """Manually set a stock's enrollment status from the operations UI."""
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            return storage.update_stock_enrollment(stock_code, data.enrollment)
        except Exception as exc:
            _logger().warning("Unable to update stock enrollment", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to update stock status") from exc


@router.patch("/report-digestion/{pdf_hash}/stage")
def update_report_digestion_stage(pdf_hash: str, data: ReportStageUpdate) -> dict:
    """Manually set the stage of an existing report selected by PDF hash."""
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            result = storage.update_report_digestion_stage(pdf_hash, data.digestion_stage)
        except Exception as exc:
            _logger().warning("Unable to update report digestion stage", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to update report stage") from exc
        if result is None:
            raise HTTPException(status_code=404, detail="Report not found")
        return result


@router.delete("/report-digestion/{pdf_hash}")
def delete_report_digestion(pdf_hash: str) -> dict:
    """Remove a report's enrollment and delete its PDF when it is in reports/."""
    project_dir = _project_dir_provider()
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            registered_path = storage.get_digestion_pdf_path(pdf_hash)
            if registered_path is None:
                raise HTTPException(status_code=404, detail="Report not found")
            path = (project_dir / registered_path).resolve()
            delete_pdf = (
                path.is_relative_to((project_dir / "reports").resolve())
                and path.suffix.lower() == ".pdf"
            )
            local_path = storage.delete_report_digestion(pdf_hash)
        except HTTPException:
            raise
        except Exception as exc:
            _logger().warning("Unable to delete report digestion enrollment", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to delete report enrollment") from exc
        if local_path is None:
            raise HTTPException(status_code=404, detail="Report not found")
        if delete_pdf:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                _logger().warning("Report enrollment was deleted but its PDF could not be removed", exc_info=True)
                raise HTTPException(status_code=500, detail="Enrollment deleted, but unable to delete report PDF") from exc
        return {"pdf_hash": pdf_hash, "deleted": True, "pdf_deleted": delete_pdf}


@router.get("/report-digestion")
def get_report_digestion(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    show_passed: bool = False,
    report_group: Literal["InProgress", "FileErr", "ExtractOK", "ExtractErr", "AuditOK", "AuditErr",
                          "BalanceErr", "IncomeErr", "CashFlowErr", "CashFlowOK",
                          "Deprecated", "DuplicateDate", "Search"] | None = None,
    pdf_hash: str | None = Query(default=None, max_length=128),
    stock_code: str | None = Query(default=None, max_length=12),
    reporting_date: str | None = Query(default=None, max_length=10),
    digestion_stage: ReportDigestionStage | None = None,
) -> dict:
    """Return a paginated view of report digestion records."""
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            result = storage.get_report_digestion(
                page, page_size, show_passed=show_passed,
                report_group=report_group, pdf_hash=pdf_hash, stock_code=stock_code,
                reporting_date=reporting_date, digestion_stage=digestion_stage)
            for item in result["items"]:
                paths = _markdown_paths_provider(item.get("stock_code"), item.get("reporting_date"),
                                                 item["pdf_hash"])
                item["md_exported"] = str(bool(paths and all(path.is_file() for path in paths.values()))).lower()
            return result
        except Exception as exc:
            _logger().warning("Unable to fetch report digestion", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch report digestion") from exc


@router.post("/report-digestion/{pdf_hash}/export-md")
def export_report_markdown(pdf_hash: str) -> dict:
    """Write a report's statement Markdown strings to manual-edit."""
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            result = storage.get_report_digestion(
                page=1, page_size=1, show_passed=True, report_group="Search", pdf_hash=pdf_hash)
        except Exception as exc:
            _logger().warning("Unable to fetch report for Markdown export", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch report for Markdown export") from exc
    if not result["items"]:
        raise HTTPException(status_code=404, detail="Report not found")
    report = result["items"][0]
    paths = _markdown_paths_provider(report.get("stock_code"), report.get("reporting_date"), pdf_hash)
    if paths is None:
        raise HTTPException(status_code=400, detail="Report needs a valid stock code and reporting date")
    contents = {"balance_sheet": report.get("balance_sheet"),
                "income_statement": report.get("income_statement"),
                "cash_flow_statement": report.get("cash_flow_statement")}
    created_paths: list[Path] = []
    skipped_paths: list[Path] = []
    try:
        next(iter(paths.values())).parent.mkdir(parents=True, exist_ok=True)
        for statement, path in paths.items():
            try:
                with path.open("x", encoding="utf-8") as markdown_file:
                    created_paths.append(path)
                    markdown_file.write(contents[statement] or "")
            except FileExistsError:
                skipped_paths.append(path)
    except OSError as exc:
        for path in created_paths:
            path.unlink(missing_ok=True)
        _logger().warning("Unable to export statement Markdown", exc_info=True)
        raise HTTPException(status_code=500, detail="Unable to write statement Markdown files") from exc
    project_dir = _project_dir_provider()
    return {
        "md_exported": True,
        "files": [str(path.relative_to(project_dir)) for path in paths.values()],
        "created": [str(path.relative_to(project_dir)) for path in created_paths],
        "skipped": [str(path.relative_to(project_dir)) for path in skipped_paths],
    }


@router.delete("/report-digestion/{pdf_hash}/export-md")
def remove_report_markdown(pdf_hash: str) -> dict:
    """Remove a report's exported statement Markdown files from manual-edit."""
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            result = storage.get_report_digestion(
                page=1, page_size=1, show_passed=True, report_group="Search", pdf_hash=pdf_hash)
        except Exception as exc:
            _logger().warning("Unable to fetch report for Markdown removal", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch report for Markdown removal") from exc
    if not result["items"]:
        raise HTTPException(status_code=404, detail="Report not found")
    report = result["items"][0]
    paths = _markdown_paths_provider(report.get("stock_code"), report.get("reporting_date"), pdf_hash)
    if paths is None:
        raise HTTPException(status_code=400, detail="Report needs a valid stock code and reporting date")
    try:
        removed = []
        for path in paths.values():
            if path.is_file():
                path.unlink()
                removed.append(path.name)
    except OSError as exc:
        _logger().warning("Unable to remove exported statement Markdown", exc_info=True)
        raise HTTPException(status_code=500, detail="Unable to remove statement Markdown files") from exc
    return {"md_exported": False, "removed": removed}


@router.get("/report-digestion/file")
def get_digestion_pdf(pdf_hash: str = Query(min_length=1)) -> FileResponse:
    """Serve a registered PDF inline, restricted to the reports directory."""
    project_dir = _project_dir_provider()
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            local_path = storage.get_digestion_pdf_path(pdf_hash)
        except Exception as exc:
            _logger().warning("Unable to fetch digestion PDF path", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch registered PDF") from exc
    if not local_path:
        raise HTTPException(status_code=404, detail="Registered PDF not found")
    path = (project_dir / local_path).resolve()
    if not path.is_relative_to((project_dir / "reports").resolve()):
        raise HTTPException(status_code=403, detail="File is outside report directories")
    if path.suffix.lower() != ".pdf" or not path.is_file():
        raise HTTPException(status_code=404, detail="Report PDF not found")
    return FileResponse(path, media_type="application/pdf", filename=path.name,
                        content_disposition_type="inline", headers={"X-Content-Type-Options": "nosniff"})


@router.get("/report-registry")
def get_report_registry(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> dict:
    """Return a paginated view of registered reports."""
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            return storage.get_report_registry(page, page_size)
        except Exception as exc:
            _logger().warning("Unable to fetch report registry", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch report registry") from exc


@router.get("/report-registry/file/{file_kind}")
def get_registry_file(
    file_kind: Literal["pdf_local_path", "markdown_file", "preprocessed_file"],
    pdf_hash: str = Query(min_length=1),
    pdf_creation_time: str = Query(min_length=1),
) -> Response:
    """Open a registered PDF or render its Markdown in the report viewer."""
    project_dir = _project_dir_provider()
    with _storage_factory() as storage:
        if not storage.database_url:
            raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
        try:
            files = storage.get_report_files(pdf_hash, pdf_creation_time)
        except Exception as exc:
            _logger().warning("Unable to fetch registered file", exc_info=True)
            raise HTTPException(status_code=503, detail="Unable to fetch registered file") from exc
    if not files or not files.get(file_kind):
        raise HTTPException(status_code=404, detail="Registered file not found")
    path = (project_dir / files[file_kind]).resolve()
    allowed_roots = [(project_dir / folder).resolve() for folder in ("reports", "markdown", "preprocessed")]
    if not any(path.is_relative_to(root) for root in allowed_roots):
        raise HTTPException(status_code=403, detail="File is outside report directories")
    expected_suffix = ".pdf" if file_kind == "pdf_local_path" else ".md"
    if path.suffix.lower() != expected_suffix or not path.is_file():
        raise HTTPException(status_code=404, detail="Report file not found")
    if file_kind == "pdf_local_path":
        return FileResponse(path, media_type="application/pdf", filename=path.name,
                            content_disposition_type="inline", headers={"X-Content-Type-Options": "nosniff"})
    return _report_renderer(path.read_text(encoding="utf-8"), title=path.name)
