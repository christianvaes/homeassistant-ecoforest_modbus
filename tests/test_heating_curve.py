"""The drawing of the heating curve, without Home Assistant."""

from __future__ import annotations

from dataclasses import replace
from itertools import combinations, product
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from custom_components.ecoforest_modbus.heating_curve import (
    HEIGHT,
    ORANGE,
    WIDTH,
    CurveInput,
    Now,
    Text,
    _Chart,
    overlaps,
    render,
)

SVG = "{http://www.w3.org/2000/svg}"
EXPECTED_IMAGE = Path(__file__).parent / "fixtures" / "heating-curve.svg"
MINE = CurveInput(
    highest=42, external=0, range_point=21, correction=0, target=37.3, outdoor=8.8
)


def _texts(image: bytes) -> list[Text]:
    """The texts of an image."""
    return [
        Text(
            float(node.attrib["x"]),
            float(node.attrib["y"]),
            node.text or "",
            node.attrib["text-anchor"],
            node.attrib["fill"],
        )
        # Our own output, not untrusted data.
        for node in ET.fromstring(image).iter(f"{SVG}text")  # noqa: S314
    ]


@pytest.mark.parametrize(
    "changes",
    [
        {"highest": None},
        {"external": None},
        {"range_point": None},
        {"correction": None},
        {"external": 21},  # External point not below the range point.
        {"highest": 20.5},  # Highest point below the range point.
    ],
)
def test_an_unknown_or_invalid_curve_is_not_drawn(changes: dict[str, float]) -> None:
    assert render(replace(MINE, **changes)) is None


def test_my_curve_matches_the_expected_image() -> None:
    """After a change to the drawing, write ``render(MINE)`` to the file and
    look at it before committing. Also take a new screenshot for the README.
    """
    assert render(MINE) == EXPECTED_IMAGE.read_bytes()


@pytest.mark.parametrize(
    ("correction", "on_axes", "correction_text"),
    [
        (0, {"0", "21", "42"}, "Correction 0 °C"),
        (2, {"0", "21", "44", "23"}, "Correction +2 °C"),
        (-4, {"0", "21", "38", "17"}, "Correction -4 °C"),
    ],
)
def test_the_axes_show_the_points_and_the_supply_with_the_correction(
    correction: int, on_axes: set[str], correction_text: str
) -> None:
    image = render(replace(MINE, correction=correction))

    assert image is not None
    texts = _texts(image)
    assert {text.text for text in texts if text.color == ORANGE} == on_axes
    assert correction_text in {text.text for text in texts}


@pytest.mark.parametrize(
    ("curve", "expected"),
    [
        # On the slope: placed by the target in whole degrees.
        (MINE, Now(5, 37, 37)),
        # On the flat part: by the outdoor temperature, also with a correction.
        (
            replace(
                MINE,
                highest=41.5,
                range_point=22.5,
                correction=2,
                target=43.6,
                outdoor=-3,
            ),
            Now(-3, 43.5, 44),
        ),
        (replace(MINE, target=42, outdoor=None), Now(0, 42, 42)),
        # Kept off the y-axis, where the values of the points are.
        (replace(MINE, target=42, outdoor=-30), Now(-6, 42, 42)),
        # A curve that is flat all the way.
        (
            replace(MINE, highest=30, external=5, range_point=30, target=30, outdoor=2),
            Now(2, 30, 30),
        ),
        # Rounding never pushes the dot off the curve, the number stays true.
        (replace(MINE, range_point=22.5, target=22.3), Now(22.5, 22.5, 22)),
        # Halves round up.
        (replace(MINE, target=34.5), Now(7, 35, 35)),
        # Off the curve: the target does not come from the heating curve.
        (replace(MINE, target=18.0), None),
        (replace(MINE, target=43.0), None),
        (replace(MINE, target=None), None),
    ],
)
def test_the_target_sits_on_the_curve(curve: CurveInput, expected: Now | None) -> None:
    chart = _Chart.of(curve)
    assert chart is not None
    assert chart.now(curve) == expected


def _curves_within_the_emodul_limits() -> list[CurveInput]:
    curves = []
    for external, range_point, correction in product(
        (-15, -5, 0, 10, 20, 29.5), (0, 15, 21, 30, 35), (-4, -2, 0, 2, 4)
    ):
        for range_end in {range_point, external + 0.5}:
            if not external < range_end <= 35:
                continue
            for highest in {range_end, range_end + 0.5, 42, 55}:
                if not 15 <= highest <= 55 or highest < range_end:
                    continue
                top, bottom = highest + correction, range_end + correction
                for target, outdoor in (
                    (None, None),
                    (top, -20),
                    (top, external),
                    ((top + bottom) / 2, None),
                    (bottom, None),
                ):
                    curves.append(
                        CurveInput(
                            highest, external, range_end, correction, target, outdoor
                        )
                    )
    return curves


def test_texts_never_overlap_and_stay_in_the_image() -> None:
    curves = _curves_within_the_emodul_limits()
    # Guards against the list above quietly shrinking.
    assert len(curves) > 500

    for curve in curves:
        image = render(curve)
        assert image is not None, curve
        texts = _texts(image)
        boxes = [text.box for text in texts]
        for left, top, right, bottom in boxes:
            assert left >= 0, curve
            assert right <= WIDTH, curve
            assert top >= 0, curve
            assert bottom <= HEIGHT, curve
        for a, b in combinations(boxes, 2):
            assert not overlaps(a, b), curve
        if curve.target is not None:
            assert any(text.text.startswith("Now ") for text in texts), curve
        assert _always_shown(curve) <= {text.text for text in texts}, curve


def _always_shown(curve: CurveInput) -> set[str]:
    """The values and names every image shows when the points are apart.

    Points closer than 3 °C, rare on a real curve, leave no room for all of
    them.
    """
    assert curve.highest is not None
    assert curve.external is not None
    assert curve.range_point is not None
    assert curve.correction is not None
    if curve.highest - curve.range_point < 3 or curve.range_point - curve.external < 3:
        return set()
    values = (
        curve.external,
        curve.range_point,
        curve.highest + curve.correction,
        curve.range_point + curve.correction,
    )
    return {f"{v:g}" for v in values} | {
        "Highest point",
        "External point",
        "Range point",
    }
