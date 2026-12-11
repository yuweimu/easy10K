from contextlib import redirect_stderr
import io
import unittest
from unittest.mock import Mock, patch

import run


class RunCliTests(unittest.TestCase):
    def test_complete_exports_skip_pdf_extraction_even_when_reextracting(self):
        for stage in ("FileOK", "ExtractErr", "AuditErr"):
            for reextract in (False, True):
                with self.subTest(stage=stage, reextract=reextract):
                    report = {"pdf_hash": "exported", "stock_code": "000333",
                              "reporting_date": "2026-06-30", "local_path": None,
                              "digestion_stage": stage}
                    storage = Mock()
                    with patch("run.has_exported_markdown", return_value=True), \
                            patch("extract.has_exported_markdown", return_value=True), \
                            patch("extract.extract_report") as extract_pdf, \
                            patch("run._queue_manual_extraction_fallback") as fallback, \
                            patch("run._refresh_report", side_effect=[
                                {**report, "digestion_stage": "ExtractOK"},
                                {**report, "digestion_stage": "CashFlowOK"}]), \
                            patch("run.audit_extraction.audit_extracted_reports", return_value=[]) as audit, \
                            patch("builtins.print"):
                        run._process_report(storage, report, "000333", reextract=reextract)
                    storage.update_report_digestion_stage.assert_called_once_with("exported", "ExtractOK")
                    extract_pdf.assert_not_called()
                    fallback.assert_not_called()
                    audit.assert_called_once()

    def test_stock_code_is_required_positional_argument(self):
        with patch("run.LineItemStorage") as storage:
            for arguments in ([], ["--stock_code", "600398"]):
                with self.subTest(arguments=arguments), redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as error:
                        run.main(arguments)
                    self.assertEqual(error.exception.code, 2)
            storage.assert_not_called()

    def test_positional_stock_code_is_used(self):
        with patch("run.LineItemStorage") as storage_class, patch("run._copy_error_reports", return_value=0), patch("run._print_stage_summary"):
            storage = storage_class.return_value.__enter__.return_value
            storage.database_url = "postgresql://test"
            storage.get_report_pipeline_rows.return_value = []
            self.assertEqual(run.main(["600398"]), 0)
            self.assertEqual(storage.get_report_pipeline_rows.call_count, 2)
            storage.get_report_pipeline_rows.assert_called_with("600398")
