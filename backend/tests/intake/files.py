"""Make small PDF and image files for the intake tests."""

import ctypes
import io
import struct
import zlib

import cv2
import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as raw

TEXT = "The teacher speaks about the duty of a person."


def make_pdf(*texts, size=(200, 200), font="Helvetica") -> bytes:
    """Make a PDF with one page for each text. The text None gives a page with only a drawing."""
    pdf = pdfium.PdfDocument.new()
    for text in texts:
        page = pdf.new_page(*size)
        if text is None:
            shape = raw.FPDFPageObj_CreateNewRect(20, 20, 60, 60)
            raw.FPDFPageObj_SetFillColor(shape, 0, 0, 0, 255)
            raw.FPDFPath_SetDrawMode(shape, raw.FPDF_FILLMODE_ALTERNATE, False)
        else:
            shape = raw.FPDFPageObj_NewTextObj(pdf, font.encode(), 8)
            data = ctypes.create_string_buffer(text.encode("utf-16-le") + b"\x00\x00")
            raw.FPDFText_SetText(shape, ctypes.cast(data, raw.FPDF_WIDESTRING))
            raw.FPDFPageObj_Transform(shape, 1, 0, 0, 1, 10, 100)
        raw.FPDFPage_InsertObject(page, shape)
        page.gen_content()
    out = io.BytesIO()
    pdf.save(out)
    pdf.close()
    return out.getvalue()


def make_image(extension, width=60, height=40) -> bytes:
    """Make a white image with a black area at the top left."""
    image = np.full((height, width), 255, np.uint8)
    image[:10, :10] = 0
    return cv2.imencode(extension, image)[1].tobytes()


def make_tiff(*heights) -> bytes:
    """Make a TIFF with one black and white frame for each height. The width is 64."""
    out = b"II*\x00"
    for number, height in enumerate(heights, start=1):
        data = b"\xff" * (8 * height)
        start = len(out) + 4
        directory = start + len(data)
        # Width, height, bits, compression, photometric, strip, samples, rows, bytes.
        tags = [
            *((256, 64), (257, height), (258, 1), (259, 1), (262, 1)),
            *((273, start), (277, 1), (278, height), (279, len(data))),
        ]
        out += struct.pack("<I", directory) + data + struct.pack("<H", len(tags))
        out += b"".join(struct.pack("<HHII", tag, 4, 1, value) for tag, value in tags)
        if number == len(heights):
            out += struct.pack("<I", 0)
    return out


def _chunk(name, data) -> bytes:
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def make_png(color_type, bits, rows, *chunks) -> bytes:
    """Make a PNG of 4 pixels width from the bytes of each row. A chunk is a name and its data."""
    header = struct.pack(">IIBBBBB", 4, len(rows), bits, color_type, 0, 0, 0)
    pixels = zlib.compress(b"".join(b"\x00" + row for row in rows))
    parts = [(b"IHDR", header), *chunks, (b"IDAT", pixels), (b"IEND", b"")]
    return b"\x89PNG\r\n\x1a\n" + b"".join(_chunk(*part) for part in parts)


def make_alpha_tiff(rows, samples, bits, extra) -> bytes:
    """Make a TIFF of 4 pixels width. The value extra is the kind of the last sample."""
    data = b"".join(rows)
    sizes = struct.pack(f"<{samples}H", *[bits] * samples)
    tags = [
        *((256, 3, 1, 4), (257, 3, 1, len(rows))),
        (258, 3, samples, 8 + len(data) if samples > 2 else int.from_bytes(sizes, "little")),
        *((259, 3, 1, 1), (262, 3, 1, 2 if samples > 2 else 1), (273, 4, 1, 8)),
        *((277, 3, 1, samples), (278, 3, 1, len(rows)), (279, 4, 1, len(data)), (338, 3, 1, extra)),
    ]
    directory = struct.pack("<H", len(tags)) + b"".join(struct.pack("<HHII", *tag) for tag in tags)
    start = struct.pack("<I", 8 + len(data) + len(sizes))
    return b"II*\x00" + start + data + sizes + directory + bytes(4)
