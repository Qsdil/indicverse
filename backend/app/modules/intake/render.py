"""Read the pages of an untrusted PDF or image file.

The worker does not read a file in its own process. It calls in_child, which starts this file as a
program for one task. That program has a memory limit, a time limit, and no secrets in its
environment. If a bad file stops it, the worker continues. The program has only one thread,
because pypdfium2 is not safe for use in parallel threads.

This file must not import from app, because the program starts with no search path.
"""

import json
import math
import resource
import signal
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any, cast

import cv2
import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from numpy.typing import NDArray

MAX_PIXELS = 60_000_000
# Maximum number of characters in the text layer of a page. A full page has less than 20,000.
MAX_TEXT = 500_000
MAX_MEMORY = 2 * 1024**3
MAX_SECONDS: float = 120
POINTS_PER_INCH = 72
# The system or a person sends these signals. A bad file does not cause them.
STOP_SIGNALS = (signal.SIGKILL, signal.SIGTERM, signal.SIGINT)

Image = NDArray[np.uint8]


class BadFile(Exception):
    """The content of the file is the cause of the problem. A second try cannot correct it."""


def _is_pdf(path: Path) -> bool:
    with path.open("rb") as file:
        return file.read(5) == b"%PDF-"


def _open_pdf(path: Path) -> pdfium.PdfDocument:
    # PDFium repairs a file that is cut off, but pages are then lost with no message.
    with path.open("rb") as file:
        file.seek(max(path.stat().st_size - 1024, 0))
        if b"%%EOF" not in file.read():
            raise BadFile("The PDF is cut off. Its end is missing.")
    try:
        pdf = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as error:
        if error.err_code == pdfium_raw.FPDF_ERR_PASSWORD:
            raise BadFile("The PDF has a password.") from error
        if error.err_code == pdfium_raw.FPDF_ERR_SUCCESS:
            raise BadFile("The PDF has no pages.") from error
        raise BadFile("The PDF is damaged.") from error
    if len(pdf) == 0:
        pdf.close()
        raise BadFile("The PDF has no pages.")
    return pdf


def _tiff_number(path: Path, kind: str, position: int) -> int:
    with path.open("rb") as file:
        order = "<" if file.read(2) == b"II" else ">"
        file.seek(position)
        data = file.read(struct.calcsize(kind))
    if len(data) < struct.calcsize(kind):
        raise BadFile("The TIFF is cut off.")
    return int(struct.unpack(order + kind, data)[0])


def _tiff_frames(path: Path) -> list[int]:
    """Give the position of each frame. OpenCV stops at a damaged frame with no message."""
    size = path.stat().st_size
    frames: dict[int, None] = {}
    position = _tiff_number(path, "I", 4)
    while position:
        if position in frames or position >= size:
            raise BadFile("The TIFF is damaged or cut off.")
        frames[position] = None
        entries = _tiff_number(path, "H", position)
        position = _tiff_number(path, "I", position + 2 + 12 * entries)
    if not frames:
        raise BadFile("The TIFF has no images.")
    return list(frames)


def _is_tiff(path: Path) -> bool:
    with path.open("rb") as file:
        return file.read(4) in (b"II*\x00", b"MM\x00*")


def _is_png(path: Path) -> bool:
    with path.open("rb") as file:
        return file.read(4) == b"\x89PNG"


def count_pages(path: Path) -> int:
    """Give the number of pages of a PDF, or the number of frames of an image."""
    if _is_pdf(path):
        with _open_pdf(path) as pdf:
            return len(pdf)
    return len(_tiff_frames(path)) if _is_tiff(path) else 1


def _png(image: Image) -> bytes:
    return cv2.imencode(".png", image)[1].tobytes()


def _scale(width: float, height: float, dpi: int) -> float:
    """Give the pixels for each point. Make the DPI lower if the page has too many pixels."""
    if not 0 < width * height < math.inf:
        raise BadFile("A page of the PDF has an incorrect size.")
    scale = min(dpi / POINTS_PER_INCH, math.sqrt(MAX_PIXELS / (width * height)))
    while math.ceil(width * scale) * math.ceil(height * scale) > MAX_PIXELS:
        scale *= 0.99
    return scale


def render_page(pdf_path: Path, index: int, dpi: int = 300) -> bytes:
    """Give a page of a PDF as a gray PNG. The first page has the index 0."""
    with _open_pdf(pdf_path) as pdf:
        try:
            page = pdf[index]
            width, height = page.get_size()
            scale = _scale(width, height, dpi)
            return _png(page.render(scale=scale, grayscale=True).to_numpy())
        except pdfium.PdfiumError as error:
            raise BadFile("The PDF is damaged.") from error


def read_text(pdf_path: Path, index: int) -> tuple[str, list[str]]:
    """Give the text layer of a page of a PDF and the names of its fonts."""
    with _open_pdf(pdf_path) as pdf:
        try:
            page = pdf[index]
            text_page = page.get_textpage()
            if text_page.count_chars() > MAX_TEXT:
                raise BadFile("A page of the PDF has too much text.")
            fonts = set()
            for item in page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_TEXT]):
                font = item.get_font()
                fonts |= {font.get_base_name(), font.get_family_name()}
            return text_page.get_text_range(errors="replace"), sorted(fonts)
        except pdfium.PdfiumError as error:
            raise BadFile("The PDF is damaged.") from error


def _is_cut_jpeg(path: Path) -> bool:
    """Tell if the end mark is not after the last start of image data.

    OpenCV fills the missing part of a JPEG with gray and gives no error.
    """
    data = path.read_bytes()
    return data.startswith(b"\xff\xd8") and data.rfind(b"\xff\xd9") < data.rfind(b"\xff\xda")


def _read_frame(path: Path, index: int, flags: int) -> Image:
    if _is_tiff(path):
        frames = cv2.imreadmulti(str(path), start=index, count=1, flags=flags)[1]
        image = frames[0] if frames else None
    else:
        image = cv2.imread(str(path), flags)
    if image is None:
        raise BadFile("The image is damaged or cut off.")
    return cast(Image, image)


def _alpha(image: Image) -> Image:
    """Give the alpha values as 8 bits. An image without them cannot go on white correctly."""
    if image.ndim != 3 or image.shape[2] != 4 or image.dtype not in (np.uint8, np.uint16):
        raise BadFile("The image is transparent. Save it with a white background.")
    alpha = image[:, :, 3]
    if image.dtype == np.uint16:
        return cast(Image, cv2.convertScaleAbs(alpha, alpha=1 / 257))
    return alpha.copy()


def _put_tiff_on_white(path: Path, index: int, gray: Image) -> Image:
    position = _tiff_frames(path)[index]
    for entry in range(_tiff_number(path, "H", position)):
        start = position + 2 + 12 * entry
        # The value 1 or 2 of the tag ExtraSamples shows that the last sample is an alpha value.
        if _tiff_number(path, "H", start) == 338 and _tiff_number(path, "H", start + 8) in (1, 2):
            alpha = _alpha(_read_frame(path, index, cv2.IMREAD_UNCHANGED))
            # OpenCV gives colors that are already multiplied by the alpha values.
            return cast(Image, cv2.add(gray, cv2.bitwise_not(alpha)))
    return gray


def _png_chunks(path: Path) -> dict[bytes, bytes]:
    """Give the chunks of a PNG that have an effect on the transparency and the rotation."""
    found = {}
    with path.open("rb") as file:
        file.seek(8)
        while len(head := file.read(8)) == 8:
            length, name = struct.unpack(">I4s", head)
            if name in (b"IHDR", b"tRNS", b"eXIf"):
                found[name] = file.read(length)
                file.seek(4, 1)
            else:
                file.seek(length + 4, 1)
    return found


def _put_png_on_white(path: Path, gray: Image) -> Image:
    chunks = _png_chunks(path)
    bits, color_type = chunks[b"IHDR"][8:10]
    if color_type not in (4, 6) and b"tRNS" not in chunks:
        return gray
    image = _read_frame(path, 0, cv2.IMREAD_UNCHANGED)
    if color_type == 0:
        # One gray value is transparent. OpenCV ignores it. It makes 8 bits from fewer bits.
        key = int.from_bytes(chunks[b"tRNS"][:2], "big")
        key = key if bits == 16 else key * 255 // (2**bits - 1)
        alpha = np.where(image == key, 0, 255).astype(np.uint8)
    else:
        alpha = _alpha(image)
    del image
    if b"eXIf" in chunks:
        # OpenCV turned the gray image, but not the alpha values. Let it turn them also.
        body = b"eXIf" + chunks[b"eXIf"]
        exif = struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body))
        data = _png(alpha)
        # The first chunk of a PNG ends at the position 33.
        data = data[:33] + exif + data[33:]
        turned = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
        alpha = cast(Image, turned)
    ink = cv2.multiply(gray, alpha, scale=1 / 255)
    return cast(Image, cv2.add(ink, cv2.bitwise_not(alpha)))


def render_image(path: Path, index: int) -> bytes:
    """Give a frame of an image file as a gray PNG. The first frame has the index 0.

    A transparent image goes on white. OpenCV ignores the alpha values when it makes a gray image.
    """
    if _is_cut_jpeg(path):
        raise BadFile("The image is cut off.")
    try:
        image = _read_frame(path, index, cv2.IMREAD_GRAYSCALE)
        if image.size > MAX_PIXELS:
            raise BadFile(f"The image has more than {MAX_PIXELS // 1_000_000} megapixels.")
        if _is_tiff(path):
            image = _put_tiff_on_white(path, index, image)
        elif _is_png(path):
            image = _put_png_on_white(path, image)
    except cv2.error as error:
        raise BadFile("The image is damaged or too large.") from error
    return _png(image)


def in_child(task: str, path: Path, *arguments: object) -> dict[str, Any]:
    """Run a task of _run in a separate program. Raise BadFile if the file is the cause.

    count <path> gives the number of pages. page <path> <index> <output> writes the PNG of a page
    and gives its size, its text layer, and its fonts.
    """
    program = [sys.executable, "-I", __file__, str(MAX_MEMORY)]
    command = [*program, task, str(path), *map(str, arguments)]
    # Each thread of these libraries uses memory.
    environment = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
    try:
        result = subprocess.run(command, env=environment, capture_output=True, timeout=MAX_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise BadFile("It takes too much time to read the file.") from error
    if -result.returncode in STOP_SIGNALS:
        name = signal.Signals(-result.returncode).name
        raise RuntimeError(f"The system stopped the program that reads the file ({name}).")
    if result.returncode < 0:
        raise BadFile("The file is damaged, or it needs too much memory.")
    if result.returncode > 0:
        raise RuntimeError(result.stderr.decode(errors="replace")[-1000:])
    answer = cast(dict[str, Any], json.loads(result.stdout))
    if "bad_file" in answer:
        raise BadFile(answer["bad_file"])
    return answer


def _run(task: str, path: Path, arguments: list[str]) -> dict[str, Any]:
    if task == "count":
        return {"pages": count_pages(path)}
    index, output = int(arguments[0]), Path(arguments[1])
    if _is_pdf(path):
        text, fonts = read_text(path, index)
        png = render_page(path, index)
    else:
        text, fonts = "", []
        png = render_image(path, index)
    output.write_bytes(png)
    # The header of a PNG has the width and the height at a fixed position.
    width, height = struct.unpack(">II", png[16:24])
    return {"width": width, "height": height, "text": text, "fonts": fonts}


def _main() -> None:
    memory, task, path, *arguments = sys.argv[1:]
    resource.setrlimit(resource.RLIMIT_AS, (int(memory), int(memory)))
    try:
        answer = _run(task, Path(path), arguments)
    except BadFile as error:
        answer = {"bad_file": str(error)}
    except MemoryError:
        answer = {"bad_file": "The file needs too much memory."}
    print(json.dumps(answer))


if __name__ == "__main__":
    _main()
