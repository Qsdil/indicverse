from dataclasses import dataclass
from typing import Literal, cast

import cv2
import numpy as np
from numpy.typing import NDArray

Image = NDArray[np.uint8]
Profile = Literal["a", "b"]

MAX_SKEW = 10.0
_BRIGHT = 128
_MIN_INK = 50
# Smallest size of a dark border in pixels, and part of the image that the page covers.
_MIN_BORDER = 15
_MIN_PAGE = 0.3
_LARGE_AREA = 0.01
_SEARCH_WIDTH = 800


@dataclass
class CleanResult:
    image: Image
    skew_degrees: float


def clean(image: Image, profile: Profile) -> CleanResult:
    """Clean a page image. Remove the dark border, deskew, denoise, and make the image binary.

    The function does not change the input array. The skew has the sign of the angle that
    `cv2.getRotationMatrix2D` turns the page by. The range is -10 to 10 degrees.

    The two profiles give images with the same size and the same position of the text.

    Limit: white text on a dark band is lost if the band touches an image edge. The band becomes
    white, and the function gives no signal. The original image keeps the text.
    """
    gray = _gray(image)
    gray = _remove_border(gray)
    skew = _find_skew(gray)
    if skew:
        gray = _turn(gray, -skew)
    if profile == "a":
        binary = cv2.threshold(
            cv2.medianBlur(gray, 3), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
        )[1]
    else:
        smooth = cv2.fastNlMeansDenoising(gray, None, 10, 7, 21)
        binary = cv2.adaptiveThreshold(
            smooth, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10
        )
    return CleanResult(cast(Image, binary), skew)


def _gray(image: Image) -> Image:
    channels = image.shape[2:]
    if image.dtype != np.uint8 or image.size == 0 or channels not in ((), (3,)):
        raise ValueError("The image must have pixels, 8 bits, and one or three channels.")
    if image.ndim == 3:
        return cast(Image, cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
    return image.copy()


def _remove_border(gray: Image) -> Image:
    """Remove the dark border of a scan. Keep the image if no dark border is there.

    A border is a thick dark area that touches an image edge. The function removes thin lines
    first, so a rule line, a frame, or text is not a border. A dark band between two parts of
    the page, for example a gutter, is a border too.

    The page is each bright area that is large (1 percent of the image) or has ink. The crop
    box is the smallest rotated box around all these areas, so no page part is lost. Inside
    the box, the border becomes white. Outside the box, all pixels become white. If the page
    areas cover less than 30 percent of the image (for example a dark scan), or if there is no
    border, the function keeps the image.
    """
    dark = (gray <= _BRIGHT).astype(np.uint8)
    size = max(_MIN_BORDER, min(gray.shape) // 50)
    thick = cast(Image, cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((size, size), np.uint8)))
    count, labels = cv2.connectedComponents(thick)
    touching = {
        int(label)
        for edge in (labels[0], labels[-1], labels[:, 0], labels[:, -1])
        for label in np.unique(edge)
        if label
    }
    if count < 2 or not touching:
        return gray
    border = np.isin(labels, list(touching)).astype(np.uint8)
    # Cover the soft edge of the border.
    border = cast(Image, cv2.dilate(border, np.ones((5, 5), np.uint8)))
    ink = (dark & (border == 0)).astype(np.uint8)
    bright = ((dark == 0) & (border == 0)).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(bright)
    pages = []
    for label in range(1, count):
        left, top, width, height, area = (int(value) for value in stats[label])
        has_ink = int(ink[top : top + height, left : left + width].sum()) >= _MIN_INK
        if area >= _LARGE_AREA * gray.size or has_ink:
            pages.append(label)
    if sum(int(stats[label, cv2.CC_STAT_AREA]) for label in pages) < _MIN_PAGE * gray.size:
        return gray
    points = cv2.findNonZero(np.isin(labels, pages).astype(np.uint8))
    box = np.round(cv2.boxPoints(cv2.minAreaRect(points))).astype(np.int32)
    inside = np.zeros(gray.shape, np.uint8)
    cv2.fillConvexPoly(inside, box, 255)
    inside = cast(Image, cv2.erode(inside, np.ones((5, 5), np.uint8)))
    cleaned = gray.copy()
    cleaned[(inside == 0) | (border == 1)] = 255
    left, top, width, height = cv2.boundingRect(box)
    left, top = max(left, 0), max(top, 0)
    return cleaned[top : top + height, left : left + width]


def _turn(gray: Image, degrees: float, fill: int = 255) -> Image:
    height, width = gray.shape
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), degrees, 1.0)
    return cast(
        Image,
        cv2.warpAffine(gray, matrix, (width, height), flags=cv2.INTER_LINEAR, borderValue=fill),
    )


def _find_skew(gray: Image) -> float:
    """Find the angle that makes the rows of ink the most sharp. Return 0 if there is no ink."""
    scale = min(1.0, _SEARCH_WIDTH / max(gray.shape))
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ink = (small < cv2.threshold(small, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[0]).astype(
        np.uint8
    )
    if int(ink.sum()) < _MIN_INK:
        return 0.0

    def sharpness(angle: float) -> float:
        rows = _turn(ink * 255, -angle, 0).sum(axis=1, dtype=np.float64)
        return float(np.square(rows).sum())

    coarse = max(np.arange(-MAX_SKEW, MAX_SKEW + 0.01, 0.5), key=sharpness)
    fine = max(np.arange(coarse - 0.5, coarse + 0.51, 0.05), key=sharpness)
    return round(float(np.clip(fine, -MAX_SKEW, MAX_SKEW)), 2)
