"""
album_export.py — Export sorted student photos to Word and PowerPoint albums.

Reads the per-student folders that PhotoSorter produced and writes albums into
``Output/_albums/``.  No Microsoft Office installation is needed.

Designed for low-memory PCs: photos are shrunk one at a time before being
embedded, only one document is open at once, and long albums are split.
"""

import hashlib
import io
import logging
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from utils import (
    ALBUMS_FOLDER,
    UNMATCHED_FOLDER,
    create_unique_file,
    decode_at_reduced_size,
    is_image_file,
    validate_input_path,
)

WORD = "docx"
POWERPOINT = "pptx"

MAX_PHOTOS_PER_FILE = 100
"""Longer albums continue in ``_part2``, ``_part3``… so that both this program
and Word or PowerPoint can handle them on a PC with little memory."""

IMAGE_PIXELS = {1: 1600, 2: 1280, 4: 960}
"""Longest embedded side in pixels, keyed by photos per page."""

JPEG_QUALITY = 82
FONT = "Calibri"
EAST_ASIAN_FONT = "Microsoft YaHei"
EMU_PER_CM = 360000


@dataclass(frozen=True)
class ExportOptions:
    """Teacher's export choices."""

    formats: tuple[str, ...]
    """Any of ``WORD`` and ``POWERPOINT``."""

    whole_class: bool = False
    """True for one class album, False for one album per student."""

    photos_per_page: int = 1
    """Photos on each Word page or PowerPoint slide: 1, 2 or 4."""

    def __post_init__(self) -> None:
        """Reject values the page layouts do not support."""
        if not self.formats or not set(self.formats) <= {WORD, POWERPOINT}:
            raise ValueError("Choose Word, PowerPoint or both.")
        if self.photos_per_page not in IMAGE_PIXELS:
            raise ValueError("Photos per page must be 1, 2 or 4.")


@dataclass(frozen=True)
class AlbumPhoto:
    """One sorted photo and the student whose folder it came from."""

    student: str
    path: Path

    @property
    def caption(self) -> str:
        """Event name taken from the ``Event__file.jpg`` naming convention."""
        event, separator, _ = self.path.stem.partition("__")
        return _clean_text(event.replace("_", " ")).strip() if separator else ""


def _clean_text(text: str) -> str:
    """Drop control characters, which are not allowed in Office XML."""
    return re.sub(r"[\x00-\x1f\x7f\ud800-\udfff\ufffe\uffff]", "", text)


def collect_student_photos(output_folder: Path) -> dict[str, list[Path]]:
    """Return each student's sorted photos, ordered by filename.

    ``_unmatched`` and ``_albums`` are ignored, as are students with no photos.
    Links are rejected for the same reason as in the sorter.
    """
    validate_input_path(output_folder)
    ignored = {UNMATCHED_FOLDER, ALBUMS_FOLDER}
    students: dict[str, list[Path]] = {}
    for folder in sorted(output_folder.iterdir()):
        if not folder.is_dir() or folder.name.casefold() in ignored:
            continue
        validate_input_path(folder)
        photos = []
        for path in sorted(folder.iterdir()):
            if is_image_file(path):
                validate_input_path(path)
                if path.is_file():
                    photos.append(path)
        if photos:
            students[folder.name] = photos
    return students


def prepare_photo(path: Path, longest_side: int) -> tuple[io.BytesIO, int, int]:
    """Return an upright, shrunken JPEG copy of a photo with its pixel size."""
    with Image.open(path) as source:
        decode_at_reduced_size(source, longest_side)
        image = ImageOps.exif_transpose(source)
        image.thumbnail((longest_side, longest_side), Image.LANCZOS)
        if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
            image = image.convert("RGBA")
            background = Image.new("RGB", image.size, "white")
            background.paste(image, mask=image.getchannel("A"))
            image = background
        else:
            image = image.convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=JPEG_QUALITY)
    buffer.seek(0)
    return buffer, image.width, image.height


def _fit(width: int, height: int, box_width: int, box_height: int) -> tuple[int, int]:
    """Scale width × height to fill a box while keeping its proportions."""
    scale = min(box_width / width, box_height / height)
    return max(1, int(width * scale)), max(1, int(height * scale))


class _WordAlbum:
    """A4 portrait Word album."""

    extension = WORD

    def __init__(self, photos_per_page: int) -> None:
        """Create an empty document with album margins and fonts."""
        from docx import Document
        from docx.oxml.ns import qn
        from docx.shared import Cm, Pt

        self._columns = 2 if photos_per_page == 4 else 1
        self._rows = 1 if photos_per_page == 1 else 2
        self._photos_per_page = photos_per_page
        self._document = Document()
        section = self._document.sections[0]
        section.page_width, section.page_height = Cm(21), Cm(29.7)
        section.left_margin = section.right_margin = Cm(1.5)
        section.top_margin = section.bottom_margin = Cm(1.5)
        section.header_distance = section.footer_distance = Cm(0.7)
        for name in ("Normal", "Heading 1"):
            style = self._document.styles[name]
            style.font.name = FONT
            fonts = style.element.rPr.rFonts
            for theme in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
                fonts.attrib.pop(qn(f"w:{theme}"), None)
            fonts.set(qn("w:eastAsia"), EAST_ASIAN_FONT)
            style.paragraph_format.space_before = Pt(0)
            style.paragraph_format.space_after = Pt(0)
        self._table = None
        self._slot = 0
        self._student: str | None = None

    def _start_page(self, student: str) -> None:
        """Begin a page with the student's name and an empty photo grid."""
        from docx.enum.table import WD_ROW_HEIGHT_RULE
        from docx.shared import Cm, Pt

        first_for_student = student != self._student
        heading = self._document.add_paragraph(
            style="Heading 1" if first_for_student else "Normal"
        )
        heading.paragraph_format.page_break_before = self._table is not None
        heading.paragraph_format.space_after = Pt(6)
        run = heading.add_run(_clean_text(student))
        run.font.size = Pt(20 if first_for_student else 14)
        run.bold = True

        self._table = self._document.add_table(rows=self._rows, cols=self._columns)
        self._table.autofit = False
        for row in self._table.rows:
            row.height = Cm(24 / self._rows)
            row.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
            for cell in row.cells:
                cell.width = Cm(18 / self._columns)
        self._student = student
        self._slot = 0

    def add(self, photo: AlbumPhoto, image: io.BytesIO, width: int, height: int) -> None:
        """Place one photo in the next slot, starting a page when needed."""
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt

        if photo.student != self._student or self._slot == self._photos_per_page:
            self._start_page(photo.student)
        cell = self._table.cell(self._slot // self._columns, self._slot % self._columns)
        self._slot += 1

        box_width = int((18 / self._columns - 0.5) * EMU_PER_CM)
        box_height = int((24 / self._rows - 1.2) * EMU_PER_CM)
        fitted_width, fitted_height = _fit(width, height, box_width, box_height)
        paragraph = cell.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.keep_with_next = True
        shape = paragraph.add_run().add_picture(image, fitted_width, fitted_height)
        shape._inline.docPr.set("descr", _describe(photo))
        caption = cell.add_paragraph()
        caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
        caption.add_run(photo.caption).font.size = Pt(11)

    def save(self, stream: io.BufferedIOBase) -> None:
        """Write the finished document."""
        from docx.shared import Pt

        # Word requires a paragraph after the last table; keep it tiny so it
        # cannot spill onto a blank extra page.
        self._document.add_paragraph().add_run().font.size = Pt(1)
        self._document.save(stream)


class _PowerPointAlbum:
    """Widescreen PowerPoint album."""

    extension = POWERPOINT

    def __init__(self, photos_per_page: int) -> None:
        """Create an empty 16:9 presentation."""
        from pptx import Presentation
        from pptx.util import Cm

        self._columns = 1 if photos_per_page == 1 else 2
        self._rows = 2 if photos_per_page == 4 else 1
        self._photos_per_page = photos_per_page
        self._presentation = Presentation()
        self._presentation.slide_width = Cm(33.867)
        self._presentation.slide_height = Cm(19.05)
        self._slide = None
        self._slot = 0
        self._student: str | None = None

    def _start_slide(self, student: str) -> None:
        """Begin a slide titled with the student's name."""
        from pptx.enum.text import MSO_ANCHOR
        from pptx.util import Cm

        title_only = self._presentation.slide_layouts[5]
        self._slide = self._presentation.slides.add_slide(title_only)
        title = self._slide.shapes.title
        title.left, title.top = Cm(1), Cm(0.3)
        title.width, title.height = Cm(31.867), Cm(1.6)
        title.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        self._write(title.text_frame, student, 28, bold=True)
        self._student = student
        self._slot = 0

    @staticmethod
    def _write(frame, text: str, size: int, bold: bool = False) -> None:
        """Write one centred line using fonts that cover Chinese names."""
        from pptx.enum.text import PP_ALIGN
        from pptx.oxml.ns import qn
        from pptx.util import Pt

        paragraph = frame.paragraphs[0]
        paragraph.alignment = PP_ALIGN.CENTER
        run = paragraph.add_run()
        run.text = _clean_text(text)
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.name = FONT
        properties = run._r.get_or_add_rPr()
        east_asian = properties.makeelement(qn("a:ea"), {"typeface": EAST_ASIAN_FONT})
        properties.find(qn("a:latin")).addnext(east_asian)

    def add(self, photo: AlbumPhoto, image: io.BytesIO, width: int, height: int) -> None:
        """Place one photo in the next slot, starting a slide when needed."""
        from pptx.util import Cm

        if photo.student != self._student or self._slot == self._photos_per_page:
            self._start_slide(photo.student)
        row, column = divmod(self._slot, self._columns)
        self._slot += 1

        cell_width = int(Cm(31.867)) // self._columns
        cell_height = int(Cm(16.6)) // self._rows
        caption_height = int(Cm(0.9))
        left = int(Cm(1)) + column * cell_width
        top = int(Cm(2.1)) + row * cell_height
        fitted_width, fitted_height = _fit(
            width, height, cell_width - int(Cm(0.4)), cell_height - caption_height
        )
        picture = self._slide.shapes.add_picture(
            image,
            left + (cell_width - fitted_width) // 2,
            top + (cell_height - caption_height - fitted_height) // 2,
            fitted_width,
            fitted_height,
        )
        picture._element.nvPicPr.cNvPr.set("descr", _describe(photo))
        if photo.caption:
            box = self._slide.shapes.add_textbox(
                left, top + cell_height - caption_height, cell_width, caption_height
            )
            self._write(box.text_frame, photo.caption, 14)

    def save(self, stream: io.BufferedIOBase) -> None:
        """Write the finished presentation."""
        self._presentation.save(stream)


_ALBUM_TYPES = {WORD: _WordAlbum, POWERPOINT: _PowerPointAlbum}


def _describe(photo: AlbumPhoto) -> str:
    """Return alternative text for screen readers."""
    student = _clean_text(photo.student)
    return f"{student} — {photo.caption}" if photo.caption else student


def _plan_files(
    students: dict[str, list[Path]], whole_class: bool
) -> Iterator[tuple[str, list[AlbumPhoto]]]:
    """Yield ``(file stem, photos)`` for every album file to be written."""
    albums = {
        name: [AlbumPhoto(name, path) for path in paths]
        for name, paths in students.items()
    }
    if whole_class:
        albums = {"Class_Album": [photo for group in albums.values() for photo in group]}
    for stem, photos in albums.items():
        for start in range(0, len(photos), MAX_PHOTOS_PER_FILE):
            part = start // MAX_PHOTOS_PER_FILE + 1
            yield (
                stem if part == 1 else f"{stem}_part{part}",
                photos[start:start + MAX_PHOTOS_PER_FILE],
            )


def _drop_repeats(
    students: dict[str, list[Path]], logger: logging.Logger
) -> dict[str, list[Path]]:
    """Remove byte-identical repeats within a student's folder.

    Sorting twice into one output folder leaves ``_2`` copies behind; they
    should not appear twice in an album. Only same-sized files are hashed.
    Unreadable files are kept here and reported when they are opened.
    """
    result = {}
    for student, paths in students.items():
        by_size: dict[int, list[Path]] = {}
        for path in paths:
            by_size.setdefault(path.stat().st_size, []).append(path)
        seen: set[str] = set()
        repeats: set[Path] = set()
        for group in by_size.values():
            for path in group if len(group) > 1 else []:
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    continue
                if digest in seen:
                    repeats.add(path)
                    logger.info("Album export: ignoring repeated photo %s", path)
                seen.add(digest)
        result[student] = [path for path in paths if path not in repeats]
    return result


def export_albums(
    output_folder: Path,
    options: ExportOptions,
    logger: logging.Logger,
    progress_callback: Callable[[int, int, str], None],
    cancelled: Callable[[], bool],
) -> dict[str, object]:
    """Write albums for every sorted student into ``output_folder/_albums``.

    Existing albums are never overwritten; a new export gets ``_2``, ``_3``…
    Unreadable photos are left out and reported. Problems writing an album
    are raised, after removing the incomplete file.

    Returns:
        ``files`` (paths written), ``students``, ``photos`` (distinct sorted
        photos considered), ``unreadable`` (paths left out) and ``cancelled``.
    """
    students = _drop_repeats(collect_student_photos(output_folder), logger)
    photo_count = sum(len(paths) for paths in students.values())
    total = photo_count * len(options.formats)
    files: list[Path] = []
    unreadable: list[Path] = []
    result: dict[str, object] = {
        "files": files, "students": len(students), "photos": photo_count,
        "unreadable": unreadable, "cancelled": False,
    }
    logger.info("Starting album export — %d photo(s), %s", photo_count, options)

    current = 0
    for album_format in options.formats:
        for stem, photos in _plan_files(students, options.whole_class):
            album = _ALBUM_TYPES[album_format](options.photos_per_page)
            added = 0
            for photo in photos:
                if cancelled():
                    logger.info("Album export cancelled by user")
                    result["cancelled"] = True
                    return result
                current += 1
                progress_callback(current, total, f"{stem}.{album_format}")
                try:
                    prepared = prepare_photo(
                        photo.path, IMAGE_PIXELS[options.photos_per_page]
                    )
                except Exception as exc:  # noqa: BLE001 — decoders raise many types
                    if photo.path not in unreadable:
                        unreadable.append(photo.path)
                    logger.error(
                        "Album export: cannot read %s (%s)", photo.path, type(exc).__name__
                    )
                    continue
                album.add(photo, *prepared)
                added += 1
            if added:
                path = create_unique_file(
                    output_folder / ALBUMS_FOLDER, f"{stem}.{album_format}", album.save
                )
                files.append(path)
                logger.info("Album written: %s (%d photos)", path, added)
    return result
