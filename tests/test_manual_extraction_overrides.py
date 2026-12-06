"""Regression coverage for exact-source manual statement reconstruction."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pymupdf
import extract


class ManualExtractionOverrideTests(TestCase):
    def test_missing_heading_detection_uses_verified_source_and_keeps_metadata(self):
        pdf_hash = 'a' * 32
        rows = [['项目', '附注', '2026年6月30日', '2025年12月31日'],
                ['资产总计', '', '100', '90']]
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'report.pdf'
            with pymupdf.open() as document:
                page = document.new_page()
                page.insert_text((72, 72), '合并资产负债表', fontname='china-s')
                page.insert_text((72, 100), '2026年6月30日', fontname='china-s')
                document.save(path)
            with patch.object(extract, '_read_pdf_hash', return_value=pdf_hash), \
                    patch.object(extract, '_find_page_boundaries', return_value=([], None)), \
                    patch.dict(extract.MANUAL_BALANCE_SHEET_TRANSCRIPTIONS,
                               {pdf_hash: (1, 1, rows)}), \
                    patch.dict(extract.MANUAL_BALANCE_SHEET_PAGE_ROW_COUNTS,
                               {pdf_hash: (2,)}), \
                    patch.dict(extract.MANUAL_STATEMENT_METADATA,
                               {pdf_hash: {'balance_sheet': ('2026-06-30', '人民币元')}}):
                result = extract.extract_report(path)
            statement = result.balance_sheet
            self.assertEqual(statement.rows, rows)
            self.assertEqual(statement.reporting_date, '2026-06-30')
            self.assertEqual(statement.amount_unit, '人民币元')
            self.assertEqual(result.reporting_date, '2026-06-30')
            self.assertEqual([row['page_number'] for row in statement.source_rows], [1, 1])
            self.assertTrue(all(row['extraction_method'] == 'manual_visual_transcription'
                                for row in statement.source_rows))
            self.assertIn('2026-06-30', statement.markdown())

    def test_manual_override_rejects_parent_company_source_page(self):
        pdf_hash = 'b' * 32
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'report.pdf'
            with pymupdf.open() as document:
                page = document.new_page()
                page.insert_text((72, 72), '母公司资产负债表', fontname='china-s')
                document.save(path)
            with patch.object(extract, '_read_pdf_hash', return_value=pdf_hash), \
                    patch.dict(extract.MANUAL_BALANCE_SHEET_TRANSCRIPTIONS,
                               {pdf_hash: (1, 1, [])}), \
                    patch.dict(extract.MANUAL_STATEMENT_METADATA,
                               {pdf_hash: {'balance_sheet': ('2026-06-30', '人民币元')}}):
                with self.assertRaisesRegex(ValueError, 'consolidated title'):
                    extract.extract_report(path)

    def test_combined_statement_keeps_source_title_and_consolidated_values(self):
        pdf_hash = 'c' * 32
        title = '合并及银行利润表'
        rows = [['项目', '附注', '2026年1-3月（合并）', '2025年1-3月（合并）'],
                ['净利润', '', '8,270', '7,456']]
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'report.pdf'
            with pymupdf.open() as document:
                page = document.new_page()
                page.insert_text((72, 72), title, fontname='china-s')
                page.insert_text((72, 100), '2026年1-3月', fontname='china-s')
                document.save(path)
            with patch.object(extract, '_read_pdf_hash', return_value=pdf_hash), \
                    patch.object(extract, '_find_page_boundaries', return_value=([], None)), \
                    patch.dict(extract.MANUAL_INCOME_STATEMENT_TRANSCRIPTIONS,
                               {pdf_hash: (1, 1, (2,), rows)}), \
                    patch.dict(extract.MANUAL_STATEMENT_TITLES,
                               {pdf_hash: {'income_statement': title}}), \
                    patch.dict(extract.MANUAL_STATEMENT_METADATA,
                               {pdf_hash: {'income_statement': ('2026-03-31', '人民币百万元')}}):
                result = extract.extract_report(path)
            statement = result.income_statement
            self.assertEqual(statement.title, title)
            self.assertEqual(statement.rows, rows)
            self.assertEqual(statement.reporting_date, '2026-03-31')
            self.assertEqual(len(statement.source_rows), 2)
