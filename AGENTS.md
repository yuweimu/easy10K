# Repository Guidelines

## Project Structure & Modules

The Python backend and report-processing scripts live at the repository root (`main.py`, `extract.py`, `digest_*.py`). `line_item_chart.txt` defines the bilingual financial-item hierarchy. Automated Python tests are in `tests/` and use the `test_*.py` naming pattern. The React/Vite dashboard is in `frontend/src/`. Financial PDFs and derived files live in `reports/`, `markdown/`, `preprocessed/`, `extracted/`, and `output/`; use these paths as data locations, not as places for application code.

## Build, Test & Development

Install Python dependencies with `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`. Start PostgreSQL locally with `docker compose up -d postgres`; set `DATABASE_URL` in a root `.env` for persistence. Run the API with `uvicorn main:app --reload --host 0.0.0.0 --port 8000`. For the dashboard, run `cd frontend && npm install && npm run dev`. Run the Python suite using `python -m unittest discover -s tests`; build the frontend with `cd frontend && npm run build`. `docker compose up --build` starts the container stack; see README for its report-input prerequisite.

## Coding Style & Naming

Follow existing conventions: Python modules and functions use `snake_case`; tests use `test_*.py`; React components use the established frontend naming and TypeScript patterns. Keep changes focused, preserve bilingual labels and report line-item IDs, and follow nearby formatting. No separate formatter or linter is configured in the documented workflow.

## Testing Guidelines

Add or update focused `unittest` cases in `tests/` for parsing, mapping, persistence, or report-processing changes. Keep external services and PDF operations isolated or mocked as existing tests do. For frontend changes, run the Vite production build; the README notes that JavaScript checks require Node.js.

## Commits & Pull Requests

Recent history uses short, imperative or descriptive subjects (for example, `makeYAxisTicks` and `equation check refining`); keep commit subjects concise and specific. Pull requests should explain the behavior change, list validation commands and results, link relevant issues when available, and include screenshots for visible dashboard changes. Call out report or database prerequisites for reviewers.

## Configuration & Data Safety

Keep credentials in `.env` or environment variables and never commit secrets. The README's sample database credentials are for local Compose use only. Avoid committing generated reports, extracted financial data, build output, or local dependency directories unless the change specifically requires them.

## Financial Statement Mapping Rules


## PDF Extraction Rules

- Fix extraction bugs using evidence from the document plain output(in priotiry), text structure, such as cell geometry, the established header layout, or an unambiguous label continuation. Do not hard-code a report hash, company, page number, caption, or literal suffix just to make one PDF pass. If the structure does not establish a safe correction, keep the discrepancy visible for review rather than guessing.
