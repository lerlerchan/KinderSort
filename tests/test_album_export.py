"""Album export tests: real Word/PowerPoint files built from synthetic images."""

import io
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from docx import Document
from PIL import Image
from pptx import Presentation

import album_export
from album_export import POWERPOINT, WORD, ExportOptions, export_albums
from utils import create_unique_file


class TestAlbumExport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name) / "output"
        self.albums = self.output / "_albums"
        self.shade = 0

    def photo(self, student, name, size=(80, 60), **save):
        """Write a uniquely coloured photo so that none count as repeats."""
        self.shade += 1
        path = self.output / student / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, (self.shade % 256, self.shade // 256, 90)).save(path, **save)
        return path

    def export(self, *formats, cancelled=lambda: False, progress=lambda *_: None, **options):
        return export_albums(
            self.output, ExportOptions(formats, **options),
            logging.getLogger("album-test"), progress, cancelled,
        )

    def names(self, result):
        return [path.name for path in result["files"]]

    @staticmethod
    def slide_titles(path):
        return [slide.shapes.title.text for slide in Presentation(path).slides]

    @staticmethod
    def pictures(slide):
        return [shape for shape in slide.shapes if shape.shape_type == 13]

    def test_each_format_choice_writes_only_that_format(self):
        self.photo("Ali", "Sports_Day__1.jpg")
        self.assertEqual(self.names(self.export(WORD)), ["Ali.docx"])
        self.assertEqual(self.names(self.export(POWERPOINT)), ["Ali.pptx"])
        self.assertEqual(self.names(self.export(WORD, POWERPOINT)), ["Ali_2.docx", "Ali_2.pptx"])

    def test_per_student_excludes_unmatched_albums_and_other_files(self):
        self.photo("Ali", "Sports_Day__1.jpg")
        self.photo("陈小明", "Concert__1.jpg")
        self.photo("_unmatched", "Concert__2.jpg")
        self.photo("_albums", "stray.jpg")
        (self.output / "Ali" / "notes.txt").write_text("x")
        (self.output / "Empty").mkdir()
        result = self.export(WORD)
        self.assertEqual(self.names(result), ["Ali.docx", "陈小明.docx"])
        self.assertEqual((result["students"], result["photos"]), (2, 2))
        self.assertIn("陈小明", [p.text for p in Document(self.albums / "陈小明.docx").paragraphs])

    def test_whole_class_starts_each_student_on_a_new_page(self):
        for student in ("Ali", "Siti"):
            self.photo(student, "Concert__1.jpg")
        result = self.export(WORD, POWERPOINT, whole_class=True, photos_per_page=4)
        self.assertEqual(self.names(result), ["Class_Album.docx", "Class_Album.pptx"])
        self.assertEqual(self.slide_titles(result["files"][1]), ["Ali", "Siti"])
        headings = [p for p in Document(result["files"][0]).paragraphs if p.text]
        self.assertEqual([p.text for p in headings], ["Ali", "Siti"])
        self.assertFalse(headings[0].paragraph_format.page_break_before)
        self.assertTrue(headings[1].paragraph_format.page_break_before)

    def test_photos_per_page_controls_page_count(self):
        for number in range(5):
            self.photo("Ali", f"Concert__{number}.jpg")
        for per_page, pages in ((1, 5), (2, 3), (4, 2)):
            with self.subTest(per_page=per_page):
                word, powerpoint = self.export(WORD, POWERPOINT, photos_per_page=per_page)["files"]
                document = Document(word)
                self.assertEqual(len(document.tables), pages)
                self.assertEqual(len(document.inline_shapes), 5)
                slides = Presentation(powerpoint).slides
                self.assertEqual(len(slides), pages)
                self.assertEqual(sum(len(self.pictures(slide)) for slide in slides), 5)

    def test_pictures_stay_on_slide_and_keep_proportions(self):
        for number, size in enumerate(((400, 100), (100, 400), (100, 100), (300, 200))):
            self.photo("Ali", f"Concert__{number}.png", size)
        for per_page in (1, 2, 4):
            presentation = Presentation(
                self.export(POWERPOINT, photos_per_page=per_page)["files"][0]
            )
            for slide in presentation.slides:
                title = slide.shapes.title
                for picture in self.pictures(slide):
                    self.assertGreaterEqual(picture.top, title.top + title.height)
                    self.assertGreaterEqual(picture.left, 0)
                    self.assertLessEqual(picture.left + picture.width, presentation.slide_width)
                    self.assertLessEqual(picture.top + picture.height, presentation.slide_height)
                    width, height = picture.image.size
                    self.assertAlmostEqual(picture.width / picture.height, width / height, places=2)

    def test_caption_is_event_name(self):
        self.photo("Ali", "Sports_Day__IMG__1.jpg")
        self.photo("Ali", "untitled.jpg")  # Sorts last with or without case.
        document = Document(self.export(WORD, photos_per_page=2)["files"][0])
        cells = [cell.text.strip() for row in document.tables[0].rows for cell in row.cells]
        self.assertEqual(cells, ["Sports Day", ""])

    def test_photos_are_shrunk_and_turned_upright(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # Camera held sideways.
        path = self.photo("Ali", "Concert__1.jpg", (4000, 3000), exif=exif)
        data, width, height = album_export.prepare_photo(path, 1600)
        self.assertEqual((width, height), (1200, 1600))
        self.assertEqual(Image.open(data).size, (1200, 1600))

    def test_transparency_becomes_white(self):
        path = self.output / "clear.png"
        self.output.mkdir()
        Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(path)
        data, _, _ = album_export.prepare_photo(path, 1600)
        self.assertEqual(Image.open(data).getpixel((5, 5)), (255, 255, 255))

    def test_unreadable_photo_is_reported_once_and_skipped(self):
        self.photo("Ali", "Concert__1.jpg")
        bad = self.output / "Ali" / "Concert__bad.jpg"
        bad.write_bytes(b"not an image")
        result = self.export(WORD, POWERPOINT)
        self.assertEqual(result["unreadable"], [bad])
        self.assertEqual(len(Document(result["files"][0]).inline_shapes), 1)

    def test_student_with_only_unreadable_photos_gets_no_album(self):
        self.photo("Ali", "Concert__1.jpg").write_bytes(b"broken")
        self.assertEqual(self.export(WORD)["files"], [])
        self.assertFalse(self.albums.exists())

    def test_repeats_from_sorting_twice_appear_once(self):
        first = self.photo("Ali", "Concert__1.jpg")
        first.with_name("Concert__1_2.jpg").write_bytes(first.read_bytes())
        self.photo("Siti", "Concert__1.jpg").write_bytes(first.read_bytes())
        result = self.export(WORD)
        self.assertEqual(result["photos"], 2)  # Once for each student.
        self.assertTrue(first.with_name("Concert__1_2.jpg").exists())

    def test_long_albums_are_split(self):
        for number in range(5):
            self.photo("Ali", f"Concert__{number}.jpg")
        with patch.object(album_export, "MAX_PHOTOS_PER_FILE", 2):
            result = self.export(WORD)
        self.assertEqual(self.names(result), ["Ali.docx", "Ali_part2.docx", "Ali_part3.docx"])

    def test_cancel_keeps_finished_albums_only(self):
        for student in ("Ali", "Siti"):
            self.photo(student, "Concert__1.jpg")
        result = self.export(WORD, cancelled=Mock(side_effect=[False, True]))
        self.assertTrue(result["cancelled"])
        self.assertEqual([path.name for path in self.albums.iterdir()], ["Ali.docx"])

    def test_progress_reaches_total_across_formats(self):
        for number in range(2):
            self.photo("Ali", f"Concert__{number}.jpg")
        progress = Mock()
        self.export(WORD, POWERPOINT, progress=progress)
        self.assertEqual([call.args[:2] for call in progress.call_args_list],
                         [(1, 4), (2, 4), (3, 4), (4, 4)])

    def test_failed_write_leaves_no_partial_file(self):
        def write(stream: io.BufferedIOBase):
            stream.write(b"partial")
            raise OSError(28, "disk full")

        with self.assertRaises(OSError):
            create_unique_file(self.albums, "Ali.docx", write)
        self.assertEqual(list(self.albums.iterdir()), [])

    def test_dangling_link_is_never_written_through(self):
        self.albums.mkdir(parents=True)
        outside = self.output / "outside.docx"
        try:
            (self.albums / "Ali.docx").symlink_to(outside)
        except OSError:
            self.skipTest("Creating links is not permitted here")
        path = create_unique_file(self.albums, "Ali.docx", lambda stream: None)
        self.assertEqual(path.name, "Ali_2.docx")
        self.assertFalse(outside.exists())

    def test_name_with_periods_is_numbered_correctly(self):
        for expected in ("Ali b. Abu.docx", "Ali b. Abu_2.docx"):
            path = create_unique_file(self.albums, "Ali b. Abu.docx", lambda stream: None)
            self.assertEqual(path.name, expected)

    def test_linked_student_folder_is_rejected(self):
        self.photo("Ali", "Concert__1.jpg")
        try:
            (self.output / "Linked").symlink_to(self.output / "Ali", target_is_directory=True)
        except OSError:
            self.skipTest("Creating links is not permitted here")
        with self.assertRaises(ValueError):
            self.export(WORD)

    def test_invalid_options_are_rejected(self):
        for arguments in (((),), (("pdf",),), ((WORD,), False, 3)):
            with self.subTest(arguments), self.assertRaises(ValueError):
                ExportOptions(*arguments)


if __name__ == "__main__":
    unittest.main()
