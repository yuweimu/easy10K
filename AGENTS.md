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

- Treat “影子会计调整” as an insurance-contract OCI adjustment that follows the source statement's classification. When it appears under OCI that may be reclassified to profit or loss, map it to the reclassifiable insurance-contract finance-change item (`57.01.03.25`). When it appears under OCI that will not be reclassified, map it to the non-reclassifiable item (`57.01.01.11`). Preserve the reported subsection and amount; do not merge the two rows or map either to profit or loss or generic “other” OCI.
- Treat “应收款项类投资” as the legacy financial-asset presentation used under older financial-instrument standards. Preserve it as its own line item (`Asset.02.07`) when the source reports it. Do not automatically reclassify a comparative balance into “债权投资” (`Asset.02.03`) or “其他债权投资” (`Asset.02.05`); use those newer categories only when the source statement or notes provide the basis and amounts for that reclassification.
- Treat “银行业务应收款项净减少额” as an operating cash inflow reporting item for a decrease in banking-business receivables, not as a standalone ledger account. Keep it distinct from customer loans, central-bank/interbank deposits, funds lent, and reverse-repurchase assets when the statement reports those separately. The chart item is `81.01.59`; retain the source label and sign, and avoid double-counting the same underlying asset movements.
