import signal
import struct
import subprocess
import zlib

import cv2
import numpy as np
import pytest

from app.modules.intake import render
from app.modules.intake.render import BadFile
from tests.intake.files import (
    TEXT,
    make_alpha_tiff,
    make_image,
    make_pdf,
    make_png,
    make_tiff,
)


def _save(tmp_path, data):
    path = tmp_path / "file"
    path.write_bytes(data)
    return path


def _decode(png):
    return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)


def test_a_pdf_page_is_a_gray_png_of_300_dpi(tmp_path):
    path = _save(tmp_path, make_pdf(TEXT, None, size=(72, 144)))
    image = _decode(render.render_page(path, 1))
    assert image.shape == (600, 300)
    # The drawing is black, and the page is white.
    assert (image[500, 100], image[5, 5]) == (0, 255)
    assert _decode(render.render_page(path, 1, dpi=72)).shape == (144, 72)


@pytest.mark.parametrize("size", [(200, 200), (14000, 1), (3, 14000)])
def test_a_large_pdf_page_gets_a_lower_dpi(tmp_path, monkeypatch, size):
    monkeypatch.setattr(render, "MAX_PIXELS", 10_000)
    path = _save(tmp_path, make_pdf(None, size=size))
    height, width = _decode(render.render_page(path, 0)).shape
    assert 0.3 * 10_000 < width * height <= 10_000


def test_the_text_and_the_fonts_of_a_page(tmp_path):
    path = _save(tmp_path, make_pdf(TEXT, None))
    text, fonts = render.read_text(path, 0)
    assert text.strip() == TEXT
    assert "Helvetica" in fonts
    assert render.read_text(path, 1) == ("", [])


def test_a_page_with_too_much_text_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "MAX_TEXT", 10)
    with pytest.raises(BadFile, match="text"):
        render.read_text(_save(tmp_path, make_pdf(TEXT)), 0)


@pytest.mark.parametrize("extension", [".png", ".jpg", ".tiff"])
def test_an_image_is_one_page(tmp_path, extension):
    path = _save(tmp_path, make_image(extension))
    assert render.count_pages(path) == 1
    image = _decode(render.render_image(path, 0))
    assert image.shape == (40, 60)
    assert image[2, 2] < 50 < 200 < image[30, 50]


def test_each_tiff_frame_is_a_page(tmp_path):
    path = _save(tmp_path, make_tiff(10, 20, 30))
    assert render.count_pages(path) == 3
    assert [_decode(render.render_image(path, index)).shape for index in range(3)] == [
        (10, 64),
        (20, 64),
        (30, 64),
    ]


def test_a_tiff_with_a_loop_is_refused(tmp_path):
    data = bytearray(make_tiff(10))
    data[-4:] = data[4:8]  # The next directory is the first directory.
    with pytest.raises(BadFile):
        render.count_pages(_save(tmp_path, bytes(data)))


def test_a_large_image_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "MAX_PIXELS", 60 * 40 - 1)
    with pytest.raises(BadFile, match="megapixels"):
        render.render_image(_save(tmp_path, make_image(".png")), 0)


@pytest.mark.parametrize(
    "data",
    [make_image(".png"), make_image(".jpg", 600, 400), make_tiff(10, 20), make_pdf(TEXT, None)],
    ids=["png", "jpg", "tiff", "pdf"],
)
@pytest.mark.parametrize("part", [0.1, 0.5, 0.97])
def test_a_cut_off_file_is_refused(tmp_path, data, part):
    path = _save(tmp_path, data[: int(len(data) * part)])
    with pytest.raises(BadFile):
        for index in range(render.count_pages(path)):
            render.render_image(path, index)


def test_the_child_process_gives_the_page(tmp_path):
    path = _save(tmp_path, make_pdf(TEXT, None, size=(72, 72)))
    out = tmp_path / "out.png"
    assert render.in_child("count", path) == {"pages": 2}
    page = render.in_child("page", path, 0, out)
    assert (page["width"], page["height"]) == (300, 300)
    assert page["text"].strip() == TEXT
    assert "Helvetica" in page["fonts"]
    assert _decode(out.read_bytes()).shape == (300, 300)


def test_the_child_process_gives_the_reason_of_a_bad_file(tmp_path):
    with pytest.raises(BadFile, match="cut off"):
        render.in_child("count", _save(tmp_path, b"%PDF-1.4\n"))


def test_an_unexpected_error_of_the_child_process_is_not_a_bad_file(tmp_path):
    path = _save(tmp_path, make_pdf(None))
    with pytest.raises(RuntimeError, match="No such file"):
        render.in_child("page", path, 0, tmp_path / "missing" / "out.png")


def test_the_child_process_has_a_memory_limit(tmp_path, monkeypatch):
    # The header gives an image of 1 GB.
    data = bytearray(make_image(".png"))
    data[16:24] = struct.pack(">II", 32000, 32000)
    data[29:33] = struct.pack(">I", zlib.crc32(data[12:29]))
    path = _save(tmp_path, bytes(data))
    with pytest.raises(BadFile, match="cut off"):
        render.in_child("page", path, 0, tmp_path / "out.png")
    monkeypatch.setattr(render, "MAX_MEMORY", 800 * 1024**2)
    with pytest.raises(BadFile, match="too large"):
        render.in_child("page", path, 0, tmp_path / "out.png")


def test_the_child_process_has_a_time_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "MAX_SECONDS", 0.01)
    with pytest.raises(BadFile, match="time"):
        render.in_child("count", _save(tmp_path, make_pdf(None)))


def test_the_child_process_does_not_get_the_secrets(tmp_path, monkeypatch):
    seen = {}
    run = render.subprocess.run

    def spy(*args, **options):
        seen.update(options["env"])
        return run(*args, **options)

    monkeypatch.setattr(render.subprocess, "run", spy)
    render.in_child("count", _save(tmp_path, make_pdf(None)))
    assert not [name for name in seen if name.startswith("JG_")]


@pytest.mark.parametrize("stop", [signal.SIGKILL, signal.SIGTERM, signal.SIGINT])
def test_a_stop_by_the_system_is_not_a_bad_file(tmp_path, monkeypatch, stop):
    """I1: the system can stop the child while it reads a good file."""
    _stop_child(monkeypatch, stop)
    with pytest.raises(RuntimeError, match=stop.name):
        render.in_child("count", _save(tmp_path, make_pdf(None)))


@pytest.mark.parametrize("stop", [signal.SIGSEGV, signal.SIGABRT])
def test_a_crash_of_the_child_process_is_a_bad_file(tmp_path, monkeypatch, stop):
    _stop_child(monkeypatch, stop)
    with pytest.raises(BadFile, match="damaged"):
        render.in_child("count", _save(tmp_path, make_pdf(None)))


def _stop_child(monkeypatch, stop):
    """Start a real child process that gets the signal before it reads the file."""
    run = subprocess.run
    code = f"import os, signal; signal.signal({stop:d}, signal.SIG_DFL) if {stop:d} != 9 else 0; "
    code += f"os.kill(os.getpid(), {stop:d})"

    def stopped(command, **options):
        return run([command[0], "-c", code], **options)

    monkeypatch.setattr(render.subprocess, "run", stopped)


# The three rows of each image: opaque, transparent, and almost half transparent.
ALPHA = (255, 0, 128)
KEY = (b"tRNS", b"\x00\x00")  # The gray value 0 is transparent.
TRANSPARENT = {
    "rgba": (make_png(6, 8, [bytes([0, 0, 0, a] * 4) for a in ALPHA]), (0, 255, 127)),
    "rgba light": (make_png(6, 8, [bytes([200] * 3 + [a]) * 4 for a in ALPHA]), (200, 255, 227)),
    "rgba 16 bit": (
        make_png(6, 16, [struct.pack(">4H", 0, 0, 0, a * 257) * 4 for a in ALPHA]),
        (0, 255, 127),
    ),
    "gray": (make_png(4, 8, [bytes([0, a] * 4) for a in ALPHA]), (0, 255, 127)),
    "gray 16 bit": (
        make_png(4, 16, [struct.pack(">2H", 0, a * 257) * 4 for a in ALPHA]),
        (0, 255, 127),
    ),
    "palette": (
        make_png(
            3, 8, [bytes([i] * 4) for i in range(3)], (b"PLTE", bytes(9)), (b"tRNS", bytes(ALPHA))
        ),
        (0, 255, 127),
    ),
    "rgb key": (
        make_png(2, 8, [bytes([v] * 12) for v in (1, 0, 9)], (b"tRNS", bytes(6))),
        (1, 255, 9),
    ),
    "gray key": (make_png(0, 8, [bytes([v] * 4) for v in (1, 0, 9)], KEY), (1, 255, 9)),
    "gray key 16 bit": (
        make_png(0, 16, [struct.pack(">H", v) * 4 for v in (257, 0, 9 * 257)], KEY),
        (1, 255, 9),
    ),
    "gray key 2 bit": (
        make_png(0, 2, [b"\x55", b"\x00", b"\xaa"], (b"tRNS", b"\x00\x01")),
        (255, 0, 170),
    ),
    "tiff": (make_alpha_tiff([bytes([0, 0, 0, a] * 4) for a in ALPHA], 4, 8, 2), (0, 255, 127)),
    "tiff light": (
        make_alpha_tiff([bytes([200, 200, 200, a] * 4) for a in ALPHA], 4, 8, 2),
        (200, 255, 227),
    ),
    "tiff 16 bit": (
        make_alpha_tiff([struct.pack("<4H", 0, 0, 0, a * 257) * 4 for a in ALPHA], 4, 16, 2),
        (0, 255, 127),
    ),
    # The colors are already multiplied by the alpha value.
    "tiff associated": (
        make_alpha_tiff([bytes([200 * a // 255] * 3 + [a]) * 4 for a in ALPHA], 4, 8, 1),
        (200, 255, 227),
    ),
    # The fourth sample is not an alpha value. It must not change the page.
    "tiff no alpha": (
        make_alpha_tiff([bytes([90, 90, 90, a] * 4) for a in ALPHA], 4, 8, 0),
        (90,) * 3,
    ),
}


@pytest.mark.parametrize("name", TRANSPARENT)
def test_a_transparent_image_goes_on_white(tmp_path, name):
    """I2: without the alpha values, black text on a transparent page becomes a black page."""
    data, rows = TRANSPARENT[name]
    image = _decode(render.render_image(_save(tmp_path, data), 0))
    assert (image.shape, image.dtype) == ((3, 4), np.uint8)
    assert image[:, 0].tolist() == pytest.approx(rows, abs=1)
    assert (image == image[:, :1]).all()


def test_a_transparent_image_keeps_its_rotation(tmp_path):
    exif = b"II*\x00\x08\x00\x00\x00\x01\x00" + struct.pack("<HHII", 0x112, 3, 1, 6) + bytes(4)
    data = make_png(6, 8, [bytes([0, 0, 0, a] * 4) for a in ALPHA], (b"eXIf", exif))
    image = _decode(render.render_image(_save(tmp_path, data), 0))
    # The first row of the file is the right column of the page.
    assert image.shape == (4, 3)
    assert image[0].tolist() == pytest.approx([127, 255, 0], abs=1)


def test_a_tiff_with_alpha_that_cannot_be_read_is_refused(tmp_path):
    """OpenCV gives no alpha values for a gray TIFF. The page could be black."""
    data = make_alpha_tiff([bytes([0, a] * 4) for a in ALPHA], 2, 8, 2)
    with pytest.raises(BadFile, match="transparent"):
        render.render_image(_save(tmp_path, data), 0)


def test_a_large_transparent_image_stays_in_the_memory_limit(tmp_path):
    """A PNG of 60 megapixels with four samples of 16 bits needs the most memory."""
    size = (6000, 10000)
    image = np.zeros((*size, 4), np.uint16)
    path = _save(
        tmp_path, cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1].tobytes()
    )
    del image
    out = tmp_path / "out.png"
    page = render.in_child("page", path, 0, out)
    assert (page["height"], page["width"]) == size
    assert _decode(out.read_bytes()).min() == 255
