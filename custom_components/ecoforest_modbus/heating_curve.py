"""Draw the heating curve as an SVG image, without Home Assistant.

The curve is flat at the highest point up to the external point, then falls
in a straight line to the range point, where it ends. The range point is
both an outdoor and a supply temperature. The correction shifts the whole
curve up or down.

A dot marks the target supply temperature on the curve. On the slope the
dot is placed by the target: the heat pump follows a damped outdoor
temperature, so it can differ from the outdoor temperature of this moment.
On the flat part the target is the same at any outdoor temperature, so the
dot sits at the measured outdoor temperature.

Texts never overlap each other, the curve, the guide lines or the dots. Each
text tries a few fixed spots in turn and is left out when none is free.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from xml.sax.saxutils import escape

from .ecoforest import broken_curve_rule, round_half_up

WIDTH, HEIGHT = 640, 360
LEFT, RIGHT, TOP, BOTTOM = 56.0, 624.0, 40.0, 322.0
"""The plot area. Axis numbers and titles sit around it."""
WHOLE = (0.0, 0.0, float(WIDTH), float(HEIGHT))
PLOT = (LEFT, TOP, RIGHT, BOTTOM)
AXIS_ROW = BOTTOM + 20
"""Baseline of the numbers below the x-axis."""

FONT = 14
CHAR_WIDTH = 0.6
"""Estimated width of a character, as a share of the font size."""
CLEARANCE = 3
"""Pixels between a text and a line."""

GREY, ORANGE, BLUE = "#8a8a8a", "#ff9800", "#03a9f4"

NEAR_LINE = 0.5
"""How far, in degrees, the target may lie off the curve and still be on it."""

Point = tuple[float, float]
Box = tuple[float, float, float, float]
Segment = tuple[float, float, float, float]


@dataclass(frozen=True)
class CurveInput:
    """What the image shows. A value is ``None`` when it is unknown."""

    highest: float | None
    external: float | None
    range_point: float | None
    correction: int | None
    """Shift of the whole curve in degrees."""
    target: float | None
    """Target supply temperature."""
    outdoor: float | None
    """Measured outdoor temperature."""


@dataclass(frozen=True)
class Now:
    """Where the target sits on the curve, and the number shown for it."""

    outdoor: float
    supply: float
    shown: int


@dataclass(frozen=True)
class Text:
    """A text in the image, at its baseline."""

    x: float
    y: float
    text: str
    anchor: str = "start"
    color: str = GREY
    bold: bool = False

    @property
    def box(self) -> Box:
        """The estimated space the text takes."""
        width = CHAR_WIDTH * FONT * len(self.text)
        left = self.x - {"start": 0.0, "middle": width / 2, "end": width}[self.anchor]
        return (left, self.y - FONT, left + width, self.y + 0.25 * FONT)


def render(curve: CurveInput) -> bytes | None:
    """Draw the heating curve, ``None`` when a setting is unknown or invalid."""
    chart = _Chart.of(curve)
    return None if chart is None else chart.draw(chart.now(curve))


def now_on_curve(curve: CurveInput) -> Now | None:
    """Return where the target sits on the curve, ``None`` when it is off it."""
    chart = _Chart.of(curve)
    return None if chart is None else chart.now(curve)


def overlaps(a: Box, b: Box) -> bool:
    """Tell whether two boxes share any space."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class _Chart:
    """The scale and the shapes of one valid heating curve."""

    @classmethod
    def of(cls, curve: CurveInput) -> _Chart | None:
        highest, external = curve.highest, curve.external
        range_point, correction = curve.range_point, curve.correction
        if (
            highest is None
            or external is None
            or range_point is None
            or correction is None
            or broken_curve_rule(highest, external, range_point) is not None
        ):
            return None
        return cls(highest, external, range_point, correction)

    def __init__(
        self, highest: float, external: float, range_point: float, correction: int
    ) -> None:
        self.external = external
        self.range_point = range_point
        self.correction = correction
        self.top = highest + correction
        self.bottom = range_point + correction
        # Room around the curve for the names of the points and for "Now".
        self.x_min, self.x_max = _floor5(external - 10), _ceil5(range_point + 15)
        self.y_min, self.y_max = _floor5(self.bottom - 10), _ceil5(self.top + 10)
        self.knee = (self.px(external), self.py(self.top))
        self.end = (self.px(range_point), self.py(self.bottom))
        self.curve: list[Segment] = [
            (LEFT, self.knee[1], *self.knee),
            (*self.knee, *self.end),
        ]
        self.guides: list[Segment] = [
            (self.knee[0], self.knee[1], self.knee[0], BOTTOM),
            (self.end[0], self.end[1], self.end[0], BOTTOM),
            (LEFT, self.end[1], self.end[0], self.end[1]),
        ]

    def px(self, outdoor: float) -> float:
        share = (outdoor - self.x_min) / (self.x_max - self.x_min)
        return round(LEFT + share * (RIGHT - LEFT), 1)

    def py(self, supply: float) -> float:
        share = (supply - self.y_min) / (self.y_max - self.y_min)
        return round(BOTTOM - share * (BOTTOM - TOP), 1)

    def now(self, curve: CurveInput) -> Now | None:
        """Place the target on the curve in whole degrees.

        So the image only changes when the shown number does.
        """
        target = curve.target
        if target is None:
            return None
        if not self.bottom - NEAR_LINE <= target <= self.top + NEAR_LINE:
            return None  # Not from the heating curve.
        shown = round_half_up(target)
        flat = self.top == self.bottom
        if flat or target >= self.top - NEAR_LINE:
            # On the flat part the target does not tell the outdoor temperature.
            if curve.outdoor is None:
                return Now(self.external, self.top, shown)
            flat_end = self.range_point if flat else self.external
            # Keep the dot off the y-axis, where the values of the points are.
            flat_start = self.x_min + 4
            outdoor = min(max(round_half_up(curve.outdoor), flat_start), flat_end)
            return Now(outdoor, self.top, shown)
        supply = min(max(shown, self.bottom), self.top)
        share = (self.top - supply) / (self.top - self.bottom)
        outdoor = self.external + share * (self.range_point - self.external)
        return Now(outdoor, supply, shown)

    def draw(self, now: Now | None) -> bytes:
        """Return the SVG of the curve, with the target on it when known."""
        dot = None if now is None else (self.px(now.outdoor), self.py(now.supply))
        shapes = [_square(self.knee, 5), _square(self.end, 5)]
        if dot is not None:
            shapes.append(_square(dot, 8))
        labels = _Labels([*self.curve, *self.guides], shapes)

        # Most important first: a later text gives way to an earlier one.
        labels.place([Text(RIGHT, 22, _correction_text(self.correction), "end")])
        labels.place([Text(8, 22, "Supply °C")])
        self._place_axis_values(labels)
        if now is not None:
            self._place_now(labels, now)
        self._place_names(labels)
        labels.place(
            [
                Text(RIGHT, AXIS_ROW, "Outdoor °C", "end"),
                Text(RIGHT - 4, BOTTOM - 6, "Outdoor °C", "end"),
                Text(RIGHT - 4, TOP + 18, "Outdoor °C", "end"),
            ]
        )
        grid_x = _multiples(self.x_min, self.x_max)
        grid_y = _multiples(self.y_min, self.y_max)
        for value in grid_x:
            labels.place([Text(self.px(value), AXIS_ROW, _degrees(value), "middle")])
        for value in grid_y:
            labels.place([Text(LEFT - 6, self.py(value) + 5, _degrees(value), "end")])
        return self._svg(grid_x, grid_y, dot, labels.texts)

    def _place_axis_values(self, labels: _Labels) -> None:
        """Put the values of the points on the axes, as the display does."""
        for value in dict.fromkeys((self.external, self.range_point)):
            x, label = self.px(value), _degrees(value)
            labels.place(
                [
                    Text(x + dx, AXIS_ROW + dy, label, anchor, ORANGE, bold=True)
                    for dy in (0, 14)
                    for dx, anchor in ((0, "middle"), (-2, "end"), (2, "start"))
                ]
            )
        for value in dict.fromkeys((self.top, self.bottom)):
            y, label = self.py(value) + 5, _degrees(value)
            labels.place(
                [
                    Text(LEFT - 6, y + dy, label, "end", ORANGE, bold=True)
                    for dy in (0, -8, 8, -15, 15)
                ]
            )

    def _place_now(self, labels: _Labels, now: Now) -> None:
        """Put "Now" next to the dot, clear of the names of the points.

        Below the flat part, below the slope near the knee, above it near the
        range point. One spot is always free: the test of all curves within
        the limits of eModul checks this.
        """
        text = f"Now {now.shown} °C"
        x, y = self.px(now.outdoor), self.py(now.supply)

        def at(dx: float, dy: float) -> Text:
            anchor = "end" if dx < 0 else "start" if dx > 0 else "middle"
            return Text(x + dx, y + dy, text, anchor, BLUE, bold=True)

        below, above = at(0, 26), at(0, -14)
        below_left, below_right = at(-12, 26), at(12, 26)
        above_left, above_right = at(-12, -14), at(12, -14)
        if y == self.knee[1]:
            # On the flat part: keep clear of the name of the highest point.
            spots = [below, below_left, below_right, above_left, above, above_right]
        elif abs(x - self.knee[0]) <= abs(self.end[0] - x):
            spots = [below_left, below_right, above_right, above_left]
        else:
            spots = [above_right, below_left, above_left, below_right]
        labels.place(spots, PLOT)

    def _place_names(self, labels: _Labels) -> None:
        kx, ky = self.knee
        ex, ey = self.end
        name = "Highest point"
        labels.place(
            [
                Text(kx + dx, ky + dy, name, "start" if dx > 0 else "end")
                for dy in (-12, -34)
                for dx in (8, -8)
            ],
            PLOT,
        )
        name = "External point"
        labels.place(
            [
                Text(kx + dx, BOTTOM - dy, name, "start" if dx > 0 else "end")
                for dy in (6, 26, 46)
                for dx in (6, -6)
            ],
            PLOT,
        )
        name = "Range point"
        labels.place(
            [
                Text(ex + 10, ey - 10, name),
                Text(ex + 10, ey + 20, name),
                Text(ex - 10, ey - 12, name, "end"),
                Text(ex - 10, ey + 20, name, "end"),
                Text(ex + 10, ey - 30, name),
            ],
            PLOT,
        )

    def _svg(
        self,
        grid_x: list[float],
        grid_y: list[float],
        dot: Point | None,
        texts: list[Text],
    ) -> bytes:
        grid = f'stroke="{GREY}" stroke-opacity="0.25"'
        dashed = f'stroke="{ORANGE}" stroke-opacity="0.6" stroke-dasharray="4 4"'
        (kx, ky), (ex, ey) = self.knee, self.end
        parts = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}"'
                f' height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}"'
                f' font-family="sans-serif" font-size="{FONT}">'
            ),
            "<title>Heating curve</title>",
            *(_line((self.px(v), TOP, self.px(v), BOTTOM), grid) for v in grid_x),
            *(_line((LEFT, self.py(v), RIGHT, self.py(v)), grid) for v in grid_y),
            _line((LEFT, TOP, LEFT, BOTTOM), f'stroke="{GREY}"'),
            _line((LEFT, BOTTOM, RIGHT, BOTTOM), f'stroke="{GREY}"'),
            *(_line(guide, dashed) for guide in self.guides),
            (
                f'<polyline points="{LEFT},{ky} {kx},{ky} {ex},{ey}" fill="none"'
                f' stroke="{ORANGE}" stroke-width="3.5" stroke-linejoin="round"'
                ' stroke-linecap="round"/>'
            ),
            *(
                f'<circle cx="{x}" cy="{y}" r="5" fill="{ORANGE}"/>'
                for x, y in (self.knee, self.end)
            ),
        ]
        if dot is not None:
            parts.append(
                f'<circle cx="{dot[0]}" cy="{dot[1]}" r="8" fill="{BLUE}"'
                ' stroke="#ffffff" stroke-width="2"/>'
            )
        parts += [_svg_text(text) for text in texts]
        parts.append("</svg>")
        return "\n".join(parts).encode()


class _Labels:
    """Texts placed so far, and the lines and shapes they keep clear of."""

    def __init__(self, segments: list[Segment], shapes: list[Box]) -> None:
        self.segments = segments
        self.taken = shapes
        self.texts: list[Text] = []

    def place(self, spots: Sequence[Text], area: Box = WHOLE) -> None:
        """Keep the first spot inside ``area`` that is free, if any."""
        for text in spots:
            box = text.box
            if (
                _inside(box, area)
                and not any(overlaps(box, other) for other in self.taken)
                and not any(_crosses(segment, box) for segment in self.segments)
            ):
                self.texts.append(text)
                self.taken.append(box)
                return


def _inside(inner: Box, outer: Box) -> bool:
    return (
        outer[0] <= inner[0]
        and inner[2] <= outer[2]
        and outer[1] <= inner[1]
        and inner[3] <= outer[3]
    )


def _crosses(segment: Segment, box: Box) -> bool:
    """Tell whether ``segment`` comes within ``CLEARANCE`` of ``box``.

    Clips the segment to the grown box (Liang-Barsky): it crosses when a part
    of it is left.
    """
    x1, y1, x2, y2 = segment
    left, top = box[0] - CLEARANCE, box[1] - CLEARANCE
    right, bottom = box[2] + CLEARANCE, box[3] + CLEARANCE
    dx, dy = x2 - x1, y2 - y1
    start, stop = 0.0, 1.0
    for step, room in (
        (-dx, x1 - left),
        (dx, right - x1),
        (-dy, y1 - top),
        (dy, bottom - y1),
    ):
        if step == 0:
            if room < 0:
                return False  # Parallel to this edge and outside it.
            continue
        share = room / step
        if step < 0:
            start = max(start, share)
        else:
            stop = min(stop, share)
        if start > stop:
            return False
    return True


def _square(center: Point, radius: float) -> Box:
    x, y = center
    return (x - radius, y - radius, x + radius, y + radius)


def _floor5(value: float) -> float:
    return 5 * math.floor(value / 5)


def _ceil5(value: float) -> float:
    return 5 * math.ceil(value / 5)


def _multiples(low: float, high: float) -> list[float]:
    """Grid values: every 10 degrees, every 5 on a short axis."""
    step = 5 if high - low <= 20 else 10
    first = step * math.ceil(low / step)
    return [float(v) for v in range(first, int(high) + 1, step)]


def _degrees(value: float) -> str:
    return f"{value:g}"


def _correction_text(correction: int) -> str:
    return f"Correction {correction:+d} °C" if correction else "Correction 0 °C"


def _line(segment: Segment, style: str) -> str:
    x1, y1, x2, y2 = segment
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" {style}/>'


def _svg_text(text: Text) -> str:
    weight = ' font-weight="bold"' if text.bold else ""
    return (
        f'<text x="{text.x}" y="{text.y}" text-anchor="{text.anchor}"'
        f' fill="{text.color}"{weight}>{escape(text.text)}</text>'
    )
