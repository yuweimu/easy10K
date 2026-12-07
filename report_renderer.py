"""Render the self-contained report viewer without coupling it to API routing."""

from functools import lru_cache
from html import escape
from pathlib import Path
import secrets
from string import Template

import markdown
from fastapi.responses import HTMLResponse


VIEW_DIR = Path(__file__).resolve().parent / "report_view"
REPORT_TEMPLATE = Template("""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${title}</title>
  <style>${styles}</style>
</head>
<body>
  <aside class="report-navigation" aria-label="报告导航 / Report navigation" hidden>
    <button class="report-navigation-toggle" type="button" aria-expanded="true"
            aria-controls="report-navigation-links">目录 / Contents <span aria-hidden="true">⌃</span></button>
    <nav id="report-navigation-links" aria-label="报告章节 / Report sections"></nav>
  </aside>
  <div class="report-scroll" id="report-document" tabindex="0"><main class="report-content">${content}</main></div>
  <div class="report-page-indicator" role="status" aria-live="polite" hidden></div>
  <div class="report-scrollbar" role="scrollbar" tabindex="0" aria-label="Report scroll position"
       aria-controls="report-document" aria-orientation="vertical" aria-valuemin="0"
       aria-valuemax="0" aria-valuenow="0"><div class="report-scrollbar-thumb"></div></div>
  <script nonce="${script_nonce}">${script}</script>
</body>
</html>
""")


@lru_cache(maxsize=1)
def _load_assets() -> tuple[Template, str, str]:
    """Load trusted viewer assets once per server process."""
    return (
        REPORT_TEMPLATE,
        (VIEW_DIR / "report.css").read_text(encoding="utf-8"),
        (VIEW_DIR / "report.js").read_text(encoding="utf-8"),
    )


def render_report(text: str, *, title: str) -> HTMLResponse:
    """Render report Markdown with the viewer and nonce-protected script."""
    content = markdown.markdown(text, extensions=["tables", "fenced_code"])
    template, styles, script = _load_assets()
    nonce = secrets.token_urlsafe(24)
    html = template.substitute(
        title=escape(title),
        content=content,
        styles=styles,
        script=script,
        script_nonce=nonce,
    )
    return HTMLResponse(
        html,
        headers={
            "Content-Security-Policy": (
                f"default-src 'none'; script-src 'nonce-{nonce}'; "
                "style-src 'unsafe-inline'; img-src 'self' data:; "
                "base-uri 'none'; form-action 'none'"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )
