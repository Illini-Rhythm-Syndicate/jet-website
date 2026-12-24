"""J.E.T. qualifier charts and exact, per-chart score validation."""

import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Chart:
    slot: str
    title: str
    level: str
    kind: str
    notes: int
    cover: str

    @property
    def max_dx(self):
        return 3 * self.notes


CHARTS = {
    chart.slot: chart for chart in (
        Chart("q1", "宵の鳥", "13.6", "DX", 746, "yoi-no-tori.webp"),
        Chart("q2", "Mare Maris", "13.9", "Standard", 856, "mare-maris.webp"),
        Chart("q3", "ULTRA POWER", "13.5", "DX", 780, "ultra-power.webp"),
    )
}


def achievement_units(value):
    """Store achievement as integer ten-thousandths of a percentage point."""
    text = str(value).strip().removesuffix("%").strip()
    if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,4})?", text):
        units = int(Decimal(text) * 10000)
        if units <= 1_010_000:
            return units
    raise ValueError("Enter an achievement from 0 to 101 with up to four decimal places.")


def dx_points(value, chart):
    text = str(value).strip()
    if re.fullmatch(r"(?:[0-9]{1,4}|[0-9],[0-9]{3})", text):
        points = int(text.replace(",", ""))
        if points <= chart.max_dx:
            return points
    raise ValueError(f"Enter a whole DX score from 0 to {chart.max_dx:,}.")
