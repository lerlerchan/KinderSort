"""Low-spec mode: detector choice, memory detection and reserved names."""

import unittest
from unittest.mock import Mock, patch

import test_reserved_reference_names as fixtures
import utils


class TestLowSpec(unittest.TestCase):
    setUp = fixtures.TestReservedReferenceNames.setUp
    new_sorter = fixtures.TestReservedReferenceNames.new_sorter

    def models(self):
        """Return the detector used by each face_locations call."""
        return [call.kwargs.get("model", "hog") for call in self.faces.face_locations.call_args_list]

    def sort_one(self, low_spec):
        self.sorter.low_spec = low_spec
        (self.events / "a.jpg").write_bytes(b"x")
        self.faces.face_locations.return_value = []
        self.faces.face_encodings.return_value = []
        return self.sorter.sort_all(Mock(), lambda: False)

    def test_event_photo_skips_cnn_retry_only_in_low_spec(self):
        for low_spec, expected in ((True, ["hog"]), (False, ["hog", "cnn"])):
            with self.subTest(low_spec=low_spec):
                self.faces.face_locations.reset_mock()
                self.assertEqual(self.sort_one(low_spec)["unmatched"], 1)
                self.assertEqual(self.models(), expected)

    def test_event_faces_are_encoded_once_in_low_spec(self):
        for low_spec, jitters in ((True, 1), (False, 3)):
            with self.subTest(low_spec=low_spec):
                self.sort_one(low_spec)
                self.assertEqual(self.faces.face_encodings.call_args.kwargs["num_jitters"], jitters)

    def test_reference_uses_fast_detector_first_and_never_full_size(self):
        self.sorter.low_spec = True
        (self.references / "Ali.jpg").write_bytes(b"x")
        self.sorter.load_references()
        self.assertEqual(self.models(), ["hog"])
        self.faces.load_image_file.assert_not_called()

    def test_reference_retries_with_cnn_before_rejecting(self):
        self.sorter.low_spec = True
        (self.references / "Ali.jpg").write_bytes(b"x")
        self.faces.face_locations.side_effect = [[], [(0, 8, 8, 0)]]
        self.sorter.load_references()
        self.assertEqual(self.models(), ["hog", "cnn"])

    def test_normal_mode_reference_detection_is_unchanged(self):
        (self.references / "Ali.jpg").write_bytes(b"x")
        self.sorter.load_references()
        self.assertEqual(self.models(), ["cnn"])

    def test_albums_folder_name_is_reserved(self):
        (self.references / "_Albums.jpg").write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "reserved"):
            self.sorter.load_references()

    def test_memory_threshold(self):
        gigabyte = 1024 ** 3
        for memory, expected in ((None, False), (3.9 * gigabyte, True),
                                 (4 * gigabyte, True), (7.8 * gigabyte, False)):
            with self.subTest(memory=memory), patch.object(
                    utils, "total_memory_bytes", return_value=memory):
                self.assertEqual(utils.is_low_memory_pc(), expected)

    def test_memory_is_detected_on_this_machine(self):
        self.assertGreater(utils.total_memory_bytes(), 0)


if __name__ == "__main__":
    unittest.main()
