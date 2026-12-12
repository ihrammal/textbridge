"""Optional page preparation before OCR: rotation, deskew, contrast, crop, grayscale and denoise.

Every step is off by default except reading the camera orientation. The original file is never
changed: the prepared copy is written to a temporary file and deleted with the job.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..paths import magick_path
from .cancellation import CancellationToken
from ..i18n import tr

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


@dataclass(frozen=True)
class PreprocessOptions:
    auto_rotate: bool = True       # follow the photo's orientation flag
    deskew: bool = False           # straighten a tilted scan
    grayscale: bool = False
    contrast: bool = False
    crop: bool = False             # trim empty borders
    denoise: bool = False

    @property
    def needed(self) -> bool:
        return any((self.auto_rotate, self.deskew, self.grayscale, self.contrast, self.crop, self.denoise))


def _image():
    try:
        from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps
    except ImportError as error:  # pragma: no cover
        raise RuntimeError(tr("The image library is missing. Reinstall TextBridge.")) from error
    return Image, ImageChops, ImageEnhance, ImageFilter, ImageOps


def prepare(source: Path, target: Path, options: PreprocessOptions,
            token: Optional[CancellationToken] = None) -> Path:
    """Writes a prepared copy of source to target. Returns source when nothing needs doing."""
    if token is not None:
        token.raise_if_cancelled()
    if not options.needed:
        return Path(source)
    Image, ImageChops, ImageEnhance, ImageFilter, ImageOps = _image()
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with Image.open(source) as opened:
            opened.load()
            image = ImageOps.exif_transpose(opened) if options.auto_rotate else opened
            image = image.convert("RGB")
            if options.grayscale:
                image = ImageOps.grayscale(image)
            if options.contrast:
                image = ImageOps.autocontrast(image, cutoff=1)
                image = ImageEnhance.Contrast(image).enhance(1.4)
            if options.denoise:
                image = image.filter(ImageFilter.MedianFilter(size=3))
            if options.crop:
                image = _crop_borders(image, ImageChops, Image)
            if image.mode != "RGB":
                image = image.convert("RGB")
            image.save(target, "JPEG", quality=92)
    except Exception as error:
        raise RuntimeError(tr("The page could not be prepared for recognition.")) from error
    if options.deskew:
        _deskew(target, token)
    if token is not None:
        token.raise_if_cancelled()
    return target


def _crop_borders(image, ImageChops, Image):
    gray = image.convert("L")
    background = Image.new("L", gray.size, 255)
    difference = ImageChops.difference(gray, background).point(lambda value: 255 if value > 12 else 0)
    box = difference.getbbox()
    if not box:
        return image
    left, top, right, bottom = box
    margin = 6
    left, top = max(0, left - margin), max(0, top - margin)
    right, bottom = min(image.width, right + margin), min(image.height, bottom + margin)
    if (right - left) < 32 or (bottom - top) < 32:
        return image
    return image.crop((left, top, right, bottom))


def _deskew(path: Path, token: Optional[CancellationToken]) -> None:
    """Straightens small tilts with the bundled ImageMagick. Failure leaves the page unchanged."""
    executable = magick_path()
    if not executable.is_file():
        return
    temporary = path.with_name(path.stem + "-deskew.jpg")
    try:
        process = subprocess.Popen(
            [str(executable), str(path), "-background", "white", "-deskew", "40%",
             "-quality", "92", str(temporary)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
            creationflags=_NO_WINDOW,
        )
        unregister = token.register(process.kill) if token is not None else (lambda: None)
        try:
            process.communicate(timeout=120)
        finally:
            unregister()
        if process.returncode == 0 and temporary.is_file() and temporary.stat().st_size > 0:
            temporary.replace(path)
    except Exception:
        pass
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass
