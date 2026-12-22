from typing import get_args

import cv2
import numpy as np
import pytest

from app.modules.ocr.cleanup import Profile, clean


def make_page(border: int = 0) -> np.ndarray:
    """Make a white page with rows of black bars, like lines of text."""
    page = np.full((800, 600), 255, np.uint8)
    for row in range(12):
        top = 100 + row * 50
        for left in range(80, 480, 100):
            cv2.rectangle(page, (left, top), (left + 80, top + 10), 0, -1)
    if border:
        page = cv2.copyMakeBorder(
            page, border, border, border, border, cv2.BORDER_CONSTANT, value=20
        )
    return page


def add_noise(image: np.ndarray, seed: int, level: int) -> np.ndarray:
    noise = np.random.default_rng(seed).integers(0, level, image.shape)
    return np.clip(image.astype(int) - noise, 0, 255).astype(np.uint8)


def turn(image: np.ndarray, degrees: float) -> np.ndarray:
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), degrees, 1.0)
    return cv2.warpAffine(image, matrix, (width, height), borderValue=255)


def test_deskew_corrects_rotation() -> None:
    result = clean(turn(make_page(), 4.0), "a")
    assert abs(result.skew_degrees - 4.0) < 0.5
    # A second pass finds no skew in the output.
    assert abs(clean(result.image, "a").skew_degrees) < 0.5


def test_deskew_corrects_rotation_in_the_other_direction() -> None:
    result = clean(turn(make_page(), -6.0), "b")
    assert abs(result.skew_degrees + 6.0) < 0.5


def test_border_is_removed() -> None:
    page = make_page(border=40)
    result = clean(page, "a")
    assert result.image.shape[0] < page.shape[0]
    assert result.image.shape[1] < page.shape[1]
    for edge in (result.image[0], result.image[-1], result.image[:, 0], result.image[:, -1]):
        assert edge.mean() > 250


def test_output_is_binary() -> None:
    noisy = add_noise(make_page(), 1, 30)
    for profile in get_args(Profile):
        result = clean(noisy, profile)
        assert result.image.dtype == np.uint8
        assert set(np.unique(result.image)) <= {0, 255}


def test_blank_page_does_not_fail() -> None:
    blank = np.full((300, 200), 255, np.uint8)
    for profile in get_args(Profile):
        result = clean(blank, profile)
        assert result.skew_degrees == 0
        assert result.image.shape == blank.shape


def test_profiles_differ() -> None:
    noisy = add_noise(make_page(), 2, 60)
    assert not np.array_equal(clean(noisy, "a").image, clean(noisy, "b").image)


def test_input_image_does_not_change() -> None:
    page = turn(make_page(border=30), 3.0)
    before = page.copy()
    clean(page, "a")
    clean(page, "b")
    assert np.array_equal(page, before)


def test_colour_image_is_accepted() -> None:
    colour = cv2.cvtColor(make_page(), cv2.COLOR_GRAY2BGR)
    assert clean(colour, "a").image.ndim == 2


def test_rule_line_does_not_cut_the_page() -> None:
    page = make_page()
    cv2.line(page, (0, 400), (599, 400), 0, 3)
    result = clean(page, "a")
    assert result.image.shape == page.shape


def test_frame_does_not_cut_the_page() -> None:
    page = make_page()
    cv2.rectangle(page, (30, 30), (569, 769), 0, 3)
    cv2.putText(page, "12", (280, 790), cv2.FONT_HERSHEY_SIMPLEX, 0.6, 0, 2)
    result = clean(page, "a")
    assert result.image.shape == page.shape


def test_dark_scan_is_not_cut() -> None:
    page = (make_page().astype(np.uint16) * 100 // 255).astype(np.uint8)
    result = clean(page, "a")
    assert result.image.shape == page.shape


def turn_dark(image: np.ndarray, degrees: float) -> np.ndarray:
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), degrees, 1.0)
    return cv2.warpAffine(image, matrix, (width, height), borderValue=20)


def test_bordered_page_that_is_turned_gives_the_skew_and_no_black_corners() -> None:
    for degrees, profile in ((4.0, "a"), (-6.0, "b")):
        page = turn_dark(make_page(border=60), degrees)
        result = clean(page, profile)
        assert abs(result.skew_degrees - degrees) < 0.5
        out = result.image
        for corner in (out[:40, :40], out[:40, -40:], out[-40:, :40], out[-40:, -40:]):
            assert corner.mean() > 250


def bordered(top: int, bottom: int, left: int, right: int) -> np.ndarray:
    return cv2.copyMakeBorder(make_page(), top, bottom, left, right, cv2.BORDER_CONSTANT, value=20)


def check_partial_border(page: np.ndarray, degrees: float, profile: Profile) -> None:
    result = clean(page, profile)
    assert abs(result.skew_degrees - degrees) < 0.5
    out = result.image
    # Dark border area that stays is a loss of the clean output.
    for edge in (out[0], out[-1], out[:, 0], out[:, -1]):
        assert edge.mean() > 250
    # The ink of the page stays: the count of black pixels is the same as in the source page.
    ink = int((make_page() == 0).sum())
    assert abs(int((out == 0).sum()) - ink) < 0.1 * ink


@pytest.mark.parametrize(
    ("sides", "degrees", "profile"),
    [
        ((0, 60, 60, 0), 4.0, "a"),
        ((60, 60, 60, 0), 4.0, "a"),
        ((0, 60, 60, 60), -6.0, "b"),
        ((0, 0, 60, 0), 4.0, "a"),
    ],
)
def test_border_on_some_edges_that_is_turned(
    sides: tuple[int, int, int, int], degrees: float, profile: Profile
) -> None:
    check_partial_border(turn_dark(bordered(*sides), degrees), degrees, profile)


def test_edge_that_is_only_85_percent_dark() -> None:
    page = bordered(60, 60, 60, 60)
    page[: int(page.shape[0] * 0.15), -3:] = 255
    check_partial_border(page, 0.0, "a")


def ink_count(image: np.ndarray) -> int:
    return int((image == 0).sum())


def check_ink_stays(out: np.ndarray, source_ink: int, limit: float = 0.05) -> None:
    assert abs(ink_count(out) - source_ink) < limit * source_ink


def facing_pages(gutter: int, border: int) -> np.ndarray:
    page = make_page()
    image = np.hstack([page, np.full((page.shape[0], gutter), 20, np.uint8), page])
    if border:
        image = cv2.copyMakeBorder(
            image, border, border, border, border, cv2.BORDER_CONSTANT, value=20
        )
    return image


@pytest.mark.parametrize(
    ("gutter", "border", "degrees"),
    [(20, 0, 0.0), (80, 0, 0.0), (20, 60, 0.0), (80, 60, 0.0), (20, 60, 4.0), (80, 60, 4.0)],
)
def test_facing_pages_stay_one_image(gutter: int, border: int, degrees: float) -> None:
    image = facing_pages(gutter, border)
    if degrees:
        image = turn_dark(image, degrees)
    result = clean(image, "a")
    assert abs(result.skew_degrees - degrees) < 0.5
    # The two pages stay in one image, with the ink of both sides.
    assert result.image.shape[1] > 1100
    check_ink_stays(result.image, 2 * ink_count(make_page()))


def test_black_band_across_a_page_does_not_remove_a_part() -> None:
    page = make_page()
    page[370:386] = 20
    result = clean(page, "a")
    assert result.image.shape == page.shape
    check_ink_stays(result.image, ink_count(page))


def test_small_bright_area_with_text_stays() -> None:
    page = make_page()
    strip = np.full((12, 600), 255, np.uint8)
    cv2.rectangle(strip, (200, 4), (239, 7), 0, -1)
    image = np.vstack([page, np.full((20, 600), 20, np.uint8), strip])
    result = clean(image, "a")
    assert result.image.shape[0] >= 830
    check_ink_stays(result.image, ink_count(image), 0.005)


@pytest.mark.parametrize(
    "image",
    [
        np.zeros((0, 10), np.uint8),
        np.zeros((10, 10, 4), np.uint8),
        np.zeros((10, 10), np.uint16),
    ],
    ids=["zero-side", "4-channels", "16-bit"],
)
def test_an_incorrect_image_gives_a_clear_error(image: np.ndarray) -> None:
    with pytest.raises(ValueError, match="8 bits"):
        clean(image, "a")
