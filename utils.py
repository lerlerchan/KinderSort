"""
utils.py — File helpers, naming, and logging for KinderSort.

No face_recognition dependency — safe to import without dlib installed.
"""

import ctypes
import logging
import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

UNMATCHED_FOLDER = "_unmatched"
ALBUMS_FOLDER = "_albums"

LOW_MEMORY_BYTES = 4 * 1024 ** 3
"""PCs with this much memory or less start in low-spec mode."""


def total_memory_bytes() -> int | None:
    """Return installed physical memory, or None if it cannot be determined."""
    try:
        if os.name != "nt":
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")

        class MemoryStatus(ctypes.Structure):
            """Windows MEMORYSTATUSEX structure."""

            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                *((name, ctypes.c_ulonglong) for name in (
                    "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                    "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                    "ullAvailExtendedVirtual",
                )),
            ]

        status = MemoryStatus(dwLength=ctypes.sizeof(MemoryStatus))
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return status.ullTotalPhys
    except (AttributeError, OSError, ValueError):
        return None


def is_low_memory_pc() -> bool:
    """Return True on PCs with 4 GB of memory or less."""
    memory = total_memory_bytes()
    return memory is not None and memory <= LOW_MEMORY_BYTES


class SourceReadError(OSError):
    """Identify an OSError proven to originate from source open/read."""

    def __init__(self, error: OSError):
        """Retain the original error without exposing arbitrary payloads."""
        super().__init__(error.errno, "Could not read source photo", error.filename)
        self.original_error = error


class _SourceReader:
    """Tag source reads without catching destination writes in copyfileobj."""

    def __init__(self, stream):
        """Keep the already opened source stream."""
        self.stream = stream

    def read(self, size=-1):
        """Wrap only the actual source read failure."""
        try:
            return self.stream.read(size)
        except OSError as exc:
            raise SourceReadError(exc) from exc

def validate_folder_separation(
    reference_folder: Path,
    events_folder: Path,
    output_folder: Path,
) -> None:
    """
    Validate that the output folder does not overlap with
    the reference or events folders.

    Raises:
        ValueError: If the output folder overlaps with an input folder.
    """
    output = output_folder.resolve()

    for name, source in (
        ("Reference", reference_folder),
        ("Events", events_folder),
    ):
        resolved_source = source.resolve()

        if (
            output == resolved_source
            or output in resolved_source.parents
            or resolved_source in output.parents
        ):
            raise ValueError(
                f"Output folder must be separate from {name} folder."
            )

def setup_logger(output_folder: Path) -> logging.Logger:
    """Create and return a logger that writes to output_folder/kindersort_log.txt.

    Also attaches a StreamHandler so messages appear in the terminal during
    development. Safe to call multiple times — duplicate handlers are avoided.
    """
    log_path = output_folder / "kindersort_log.txt"
    # FileHandler follows links too; reject both directory reparse points and
    # a linked log file before it can create or append outside the output.
    _reject_linked_output(log_path)
    logger = logging.getLogger("kindersort")
    logger.setLevel(logging.DEBUG)

    # Avoid adding duplicate handlers when called multiple times
    if logger.handlers:
        logger.handlers.clear()

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)

    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    file_handler.setFormatter(formatter)
    stream_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)

    return logger


def decode_at_reduced_size(image, longest_side: int) -> None:
    """Ask Pillow to decode a large JPEG at no less than longest_side pixels.

    A 12 MP photo then never has to be fully expanded in memory. Must be
    called before the pixels are loaded; does nothing for other formats.
    """
    width, height = image.size
    scale = longest_side / max(width, height)
    if scale < 1:
        image.draft("RGB", (max(1, int(width * scale)), max(1, int(height * scale))))


def is_image_file(path: Path) -> bool:
    """Return True if path has a supported image extension (case-insensitive)."""
    return path.suffix.lower() in SUPPORTED_EXTENSIONS


def validate_input_path(path: Path) -> os.stat_result:
    """Fail closed on symlinks/reparse points before traversing or opening.

    Inspect ancestors from the filesystem root down using lstat, so checking a
    child never first follows a linked parent. Internal, external, dangling and
    cyclic links are all rejected, without resolving or enumerating targets.
    Missing or inaccessible paths also fail closed. This is a path check, not
    an atomic guarantee against concurrent filesystem replacement.
    """
    absolute = path.absolute()
    for component in reversed((absolute, *absolute.parents)):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        ):
            raise ValueError(f"Input path must not contain links or reparse points: {component}")
    return info


def collect_event_images(events_folder: Path) -> list[tuple[Path, str]]:
    """Collect images from the Events root and its subfolders.

    Images directly inside events_folder use the root folder name
    as their event name.

    Images inside subfolders use the name of their immediate
    child folder under events_folder as their event name.

    Both root-level and nested images are always collected.
    Each image is included only once. Any link/reparse point aborts collection
    before its target is scanned; even links to internal targets are rejected.
    """
    results: list[tuple[Path, str]] = []

    # Do not use rglob: on Python 3.11 Windows it can descend into junctions
    # before a caller has an opportunity to filter the yielded paths.
    pending = [(events_folder, events_folder.name)]
    while pending:
        folder, event_name = pending.pop()
        validate_input_path(folder)
        for item in sorted(folder.iterdir()):
            info = validate_input_path(item)
            if stat.S_ISREG(info.st_mode) and is_image_file(item):
                results.append((item, event_name))
            elif stat.S_ISDIR(info.st_mode):
                pending.append((item, item.name if folder == events_folder else event_name))

    return sorted(results)
    
def build_output_filename(event_name: str, original_filename: str) -> str:
    """Build a destination filename prefixed with the event folder name.

    Format: ``{event_name}__{original_filename}``

    The double underscore acts as a separator so event names and filenames
    remain visually distinct even when both contain single underscores.

    Example:
        >>> build_output_filename("Sports_Day", "IMG_001.jpg")
        'Sports_Day__IMG_001.jpg'
    """
    return f"{event_name}__{original_filename}"


def _reject_linked_output(folder: Path) -> None:
    """Reject links in the output path, including Windows reparse points."""
    absolute = folder.absolute()
    for directory in reversed((absolute, *absolute.parents)):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        ):
            raise ValueError(f"Output directory must not contain links: {directory}")


def _open_unique(folder: Path, stem: str, suffix: str) -> tuple[BinaryIO, Path]:
    """Exclusively create stem+suffix in folder, or stem_2, stem_3, … if taken.

    A link counts as taken even when its target is missing: on Windows,
    exclusive creation follows such a link and writes outside the folder.
    """
    path = folder / f"{stem}{suffix}"
    counter = 2
    while True:
        _reject_linked_output(folder)
        if not os.path.lexists(path):
            try:
                return path.open("xb"), path
            except FileExistsError:
                pass  # Created by another program since the check.
        path = folder / f"{stem}_{counter}{suffix}"
        counter += 1


def safe_copy(src: Path, dest_folder: Path, filename: str, logger: logging.Logger) -> Path:
    """Copy src through an exclusively created destination, preserving metadata.

    If a file with the same name already exists in dest_folder, appends _2, _3,
    … before the extension until a free name is found.  Creates dest_folder if
    it does not exist.

    Returns the final destination path.
    """
    if (
        not filename
        or filename in (".", "..")
        or Path(filename).name != filename
        or (os.name == "nt" and ":" in filename)
    ):
        raise ValueError("Destination filename must be a single file name.")
    try:
        validate_input_path(src)
    except OSError as exc:
        raise SourceReadError(exc) from exc
    _reject_linked_output(dest_folder)
    dest_folder.mkdir(parents=True, exist_ok=True)
    _reject_linked_output(dest_folder)

    stem = Path(filename).stem
    suffix = Path(filename).suffix
    destination, dest_path = _open_unique(dest_folder, stem, suffix)

    created = None
    try:
        with destination:
            created = os.fstat(destination.fileno())
            try:
                validate_input_path(src)
                source = src.open("rb")
            except OSError as exc:
                raise SourceReadError(exc) from exc
            with source:
                shutil.copyfileobj(_SourceReader(source), destination)
        _reject_linked_output(dest_folder)
        if not os.path.samestat(created, dest_path.lstat()):
            raise OSError("Destination was replaced during copying.")
        validate_input_path(src)
        shutil.copystat(src, dest_path)
    except BaseException as failure:
        # Best-effort cleanup: verify file identity before unlinking.
	# Concurrent path replacement remains possible between check and unlink.
        try:
            _reject_linked_output(dest_folder)
            if created is not None:
                if not os.path.samestat(created, dest_path.lstat()):
                    raise OSError("Destination was replaced during failed copying.")
                dest_path.unlink()
        except (OSError, ValueError) as cleanup_error:
            logger.warning("Could not safely remove incomplete copy: %s", dest_path)
            if isinstance(failure, SourceReadError):
                # Cleanup is an output operation: do not disguise its failure
                # as a recoverable source error.
                raise cleanup_error from failure
        raise
    logger.debug("Copied %s → %s", src.name, dest_path)
    return dest_path


def create_unique_file(
    folder: Path, filename: str, write: Callable[[BinaryIO], None]
) -> Path:
    """Create a new file in folder and fill it using write(stream).

    Never overwrites: appends _2, _3, … when the name is taken. An incomplete
    file is removed if writing fails. Returns the path that was created.
    """
    _reject_linked_output(folder)
    folder.mkdir(parents=True, exist_ok=True)
    _reject_linked_output(folder)
    # Split by hand: a student name may itself contain periods.
    stem, dot, extension = filename.rpartition(".")
    stream, path = _open_unique(folder, stem, dot + extension)
    try:
        with stream:
            write(stream)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path
