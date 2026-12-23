"""Album export behaviour of the GUI controller, without a real window."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_gui_error_recovery as controller


class TestGuiExport(unittest.TestCase):
    drain = controller.TestGuiErrorRecovery.drain
    summary = controller.TestGuiErrorRecovery.summary
    status = controller.TestGuiErrorRecovery.status
    restored = controller.TestGuiErrorRecovery.restored

    def setUp(self):
        controller.TestGuiErrorRecovery.setUp(self)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name)
        self.sorter.output_folder = self.output
        self.choose("Word (.docx)")
        self.app._output_var = Mock(get=Mock(return_value=str(self.output)))
        self.result = dict(files=[self.output / "Ali.docx"], students=1, photos=3,
                           unreadable=[], cancelled=False)
        self.export = patch.object(self.gui, "export_albums", return_value=self.result).start()
        self.app._start_ticker = Mock()  # It reschedules itself forever.
        self.setup_logger = patch.object(self.gui, "setup_logger").start()

    def choose(self, format_label, split="One file per student", per_page="4"):
        for name, value in (("_format_var", format_label), ("_split_var", split),
                            ("_per_page_var", per_page)):
            setattr(self.app, name, Mock(get=Mock(return_value=value)))

    def click_export(self):
        self.app._on_export()
        if self.app._worker:
            self.app._worker.join(5)
        self.drain()

    def test_choices_become_options(self):
        self.choose("Word and PowerPoint", "One file for the class", "4")
        self.assertEqual(self.app._export_options(),
                         self.gui.ExportOptions(("docx", "pptx"), True, 4))
        self.choose("Don't export")
        self.assertIsNone(self.app._export_options())

    def test_export_button_needs_only_output_folder(self):
        self.click_export()
        self.assertEqual(self.status(), "Album export complete.")
        self.assertIn("Albums made: 1", self.summary())
        self.assertEqual(self.app._export_btn.config.call_args.kwargs["state"], "normal")

    def test_export_button_explains_missing_choices(self):
        self.choose("Don't export")
        self.click_export()
        self.assertEqual(self.dialog.call_args.args[0], "Choose a format")
        self.app._output_var.get.return_value = ""
        self.click_export()
        self.assertEqual(self.dialog.call_args.args[0], "Missing output folder")
        self.export.assert_not_called()

    def test_export_cannot_overlap_running_work(self):
        self.app._worker = Mock(is_alive=Mock(return_value=True))
        self.app._on_export()
        self.export.assert_not_called()

    def test_nothing_sorted_yet(self):
        self.result.update(files=[], students=0, photos=0)
        self.click_export()
        self.warning.assert_called_once()

    def test_log_file_failure_restores_controls(self):
        self.setup_logger.side_effect = PermissionError()
        self.click_export()
        self.assertEqual(self.status(), "Album export failed.")
        self.dialog.assert_called_once()
        self.assertEqual(self.app._start_btn.config.call_args.kwargs["state"], "normal")

    def test_sort_then_export(self):
        self.app._run_sorting(self.sorter, self.app._export_options())
        self.drain()
        self.assertIn("Total activity photos: 4", self.summary())
        self.assertIn("Albums made: 1", self.summary())
        self.restored()

    def test_sort_without_export_choice(self):
        self.app._run_sorting(self.sorter, None)
        self.export.assert_not_called()

    def test_cancelled_sort_does_not_export(self):
        self.app._cancel_flag.set()
        self.app._run_sorting(self.sorter, self.app._export_options())
        self.export.assert_not_called()

    def test_export_failure_keeps_sort_result_and_hides_payload(self):
        self.export.side_effect = OSError(28, "SECRET")
        self.app._run_sorting(self.sorter, self.app._export_options())
        self.drain()
        self.assertEqual(self.status(), "Sorting complete.")
        self.assertIn("Matched: 2", self.summary())
        self.assertIn("disk space", self.summary())
        self.assertNotIn("SECRET", self.summary())
        self.dialog.assert_called_once()

    def test_cancelling_export_does_not_mark_sort_cancelled(self):
        self.result["cancelled"] = True
        self.export.side_effect = lambda *_: self.app._cancel_flag.set() or self.result
        self.app._run_sorting(self.sorter, self.app._export_options())
        self.drain()
        self.assertEqual(self.status(), "Sorting complete.")
        self.assertIn("Album export cancelled", self.summary())


if __name__ == "__main__":
    unittest.main()
