"""Application composition and backwards-compatible route exports.

Public read-only pages live in :mod:`routes.public`; operational and
maintenance endpoints live in :mod:`routes.admin`. Keep ``main:app`` as the
ASGI entry point used by the existing development and deployment commands.
"""
import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from exported_markdown import exported_markdown_paths
from line_item_storage import LineItemStorage
from report_renderer import render_report
from routes import admin as admin_routes
from routes import public as public_routes
from routes.admin import (
    ReportStageUpdate,
    StockEnrollmentUpdate,
    delete_report_digestion,
    export_report_markdown,
    get_digestion_pdf,
    get_registry_file,
    get_report_digestion,
    get_report_registry,
    update_report_digestion_stage,
    update_stock_enrollment,
)
# Preserve the established ``main.*`` imports for scripts, tests, and callers.
from routes.public import *  # noqa: F403

logger = logging.getLogger("main")
PROJECT_DIR = Path(__file__).resolve().parent
REPORTS_DIR = PROJECT_DIR / "preprocessed"
SOURCE_CACHE_DIR = PROJECT_DIR / "reports" / ".source-cache"

# Dependency providers resolve the compatibility globals at request time so
# existing tests and integrations that patch ``main`` continue to work.
public_routes.configure_runtime(
    storage_factory=lambda: LineItemStorage(),
    logger_provider=lambda: logger,
    project_dir_provider=lambda: PROJECT_DIR,
    reports_dir_provider=lambda: REPORTS_DIR,
    source_cache_dir_provider=lambda: SOURCE_CACHE_DIR,
    report_renderer=lambda *args, **kwargs: render_report(*args, **kwargs),
)
admin_routes.configure_runtime(
    storage_factory=lambda: LineItemStorage(),
    logger_provider=lambda: logger,
    project_dir_provider=lambda: PROJECT_DIR,
    markdown_paths_provider=lambda *args: exported_markdown_paths(*args),
    report_renderer=lambda *args, **kwargs: render_report(*args, **kwargs),
)

app = FastAPI()
app.include_router(public_routes.router)
app.include_router(admin_routes.router)
