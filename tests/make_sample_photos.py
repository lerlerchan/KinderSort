"""Create a tiny reference/events set for checking a packaged build.

Uses the public-domain NASA portrait of Eileen Collins bundled with
scikit-image, so no real student photos are needed.

Usage:
    pip install scikit-image
    python tests/make_sample_photos.py FOLDER
"""

import sys
from pathlib import Path

from PIL import Image
from skimage import data


def main(folder: Path) -> None:
    """Write one reference photo, one matching photo and one without a face."""
    reference, event = folder / "reference", folder / "events" / "Space_Day"
    reference.mkdir(parents=True)
    event.mkdir(parents=True)
    portrait = Image.fromarray(data.astronaut())
    portrait.save(reference / "Eileen.jpg")
    portrait.resize((1536, 1536)).save(event / "IMG_001.jpg")
    Image.new("RGB", (1600, 1200), "skyblue").save(event / "IMG_002.jpg")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
