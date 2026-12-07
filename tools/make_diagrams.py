"""Generate the proposed wiring diagrams in docs/wiring/.

Run ``python tools/make_diagrams.py`` after changing anything here.
tests/test_diagrams.py fails if the committed SVGs are out of date.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from misol_vane.vane import NOMINAL_RESISTANCES, DirectionTable, compass_point, divider_ratio  # noqa: E402

OUT_DIR = ROOT / "docs" / "wiring"
FONT = "Segoe UI, Helvetica, Arial, sans-serif"

RED = "#d62828"
BLACK = "#1b1b1b"
BLUE = "#1d4ed8"
YELLOW = "#e0a800"
GREEN = "#2a9d3c"
ORANGE = "#f77f00"
GREY = "#8a8f98"
VANE = "#7b2cbf"

Point = Tuple[float, float]


class Svg:
    def __init__(self, width: int, height: int, title: str, desc: str) -> None:
        self.width = width
        self.height = height
        self.parts: List[str] = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" font-family="{FONT}">',
            f"  <title>{escape(title)}</title>",
            f"  <desc>{escape(desc)}</desc>",
            f'  <rect width="{width}" height="{height}" fill="#ffffff"/>',
        ]

    def add(self, element: str) -> None:
        self.parts.append("  " + element)

    def rect(self, x, y, w, h, fill, stroke="#222", rx=6, sw=1.5, dash: Optional[str] = None) -> None:
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{sw}"{dash_attr}/>'
        )

    def text(self, x, y, content, size=13, anchor="start", weight="normal", fill="#111",
             style: str = "") -> None:
        style_attr = f' font-style="{style}"' if style else ""
        self.add(
            f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" '
            f'font-weight="{weight}" fill="{fill}"{style_attr}>{escape(content)}</text>'
        )

    def lines(self, x, y, rows: Sequence[str], size=13, gap=18, **kwargs) -> None:
        for index, row in enumerate(rows):
            self.text(x, y + index * gap, row, size=size, **kwargs)

    def wire(self, points: Sequence[Point], color, width=3.5, dash: Optional[str] = None) -> None:
        path = " ".join(f"{x},{y}" for x, y in points)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(
            f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="{width}" '
            f'stroke-linecap="round" stroke-linejoin="round"{dash_attr}/>'
        )

    def dot(self, x, y, r=4.5, fill=BLACK) -> None:
        self.add(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}"/>')

    def terminal(self, x, y, label: str, side: str, fill="#f2c14e") -> None:
        self.add(f'<circle cx="{x}" cy="{y}" r="6" fill="{fill}" stroke="#222" stroke-width="1.5"/>')
        if side == "left":
            self.text(x - 12, y + 4, label, size=12, anchor="end", fill="#fff", weight="bold")
        else:
            self.text(x + 12, y + 4, label, size=12, fill="#fff", weight="bold")

    def resistor_vertical(self, x, y1, y2, color=BLACK, label: str = "", label_dx=14) -> None:
        body = (y2 - y1) * 0.6
        top = y1 + (y2 - y1 - body) / 2
        zig = [(x, y1), (x, top)]
        steps = 6
        for i in range(steps):
            zig.append((x + (8 if i % 2 == 0 else -8), top + body * (i + 0.5) / steps))
        zig += [(x, top + body), (x, y2)]
        self.wire([(round(px, 1), round(py, 1)) for px, py in zig], color, width=2.5)
        if label:
            self.text(x + label_dx, (y1 + y2) / 2 + 4, label, size=12, weight="bold")

    def capacitor_vertical(self, x, y1, y2, color=BLACK, dash: Optional[str] = None) -> None:
        mid = (y1 + y2) / 2
        self.wire([(x, y1), (x, mid - 4)], color, width=2.5, dash=dash)
        self.wire([(x, mid + 4), (x, y2)], color, width=2.5, dash=dash)
        self.wire([(x - 11, mid - 4), (x + 11, mid - 4)], color, width=3)
        self.wire([(x - 11, mid + 4), (x + 11, mid + 4)], color, width=3)

    def ground(self, x, y) -> None:
        for index, half in enumerate((14, 9, 4)):
            self.wire([(x - half, y + index * 5), (x + half, y + index * 5)], BLACK, width=2)

    def render(self) -> str:
        return "\n".join(self.parts + ["</svg>", ""])


def _vane_icon(svg: Svg, x: float, y: float) -> None:
    """Small side view of the vane at (x, y) = top of the mast."""
    svg.wire([(x, y), (x, y + 120)], "#555", width=5)
    svg.rect(x - 14, y - 8, 28, 22, "#e9ecef", rx=4)
    svg.add(
        f'<polygon points="{x - 70},{y + 2} {x - 50},{y - 10} {x - 50},{y + 14}" '
        f'fill="#adb5bd" stroke="#222" stroke-width="1.5"/>'
    )
    svg.wire([(x - 52, y + 2), (x + 44, y + 2)], "#222", width=3)
    svg.add(
        f'<polygon points="{x + 40},{y - 26} {x + 76},{y - 26} {x + 76},{y + 30} {x + 40},{y + 30}" '
        f'fill="#dee2e6" stroke="#222" stroke-width="1.5"/>'
    )
    svg.text(x, y - 24, "MS-WH-SP-WD", size=12, anchor="middle", weight="bold")
    svg.text(x, y + 140, "wind vane", size=12, anchor="middle", fill="#444")


def host_diagram(
    filename: str,
    host_name: str,
    host_subtitle: str,
    host_fill: str,
    host_rows: Sequence[Tuple[str, str]],
    supply_note: str,
    steps: Sequence[str],
) -> Tuple[str, str]:
    """``host_rows`` are (label, role) for the VCC, SDA, SCL and GND connections."""
    svg = Svg(
        1320,
        800,
        f"Proposed wiring: MISOL MS-WH-SP-WD wind vane to DFRobot Gravity ADS1115 to {host_name}",
        "Proposed wiring diagram generated by tools/make_diagrams.py. Verify against the board "
        "silkscreen and with a multimeter before powering up.",
    )
    svg.text(40, 40, f"MISOL MS-WH-SP-WD wind vane \u2192 DFRobot Gravity ADS1115 \u2192 {host_name}",
             size=22, weight="bold")
    svg.text(40, 66, "PROPOSED wiring \u2014 match pins by silkscreen label, not by position or wire "
             "colour, and verify the vane pair with a multimeter before powering up.",
             size=13, fill=ORANGE, weight="bold")

    # Host.
    svg.rect(40, 110, 260, 330, host_fill)
    svg.text(60, 140, host_name, size=17, weight="bold", fill="#fff")
    svg.text(60, 160, host_subtitle, size=12, fill="#e8f5e9")
    rows_y = [200, 250, 300, 350]
    colors = [RED, BLUE, YELLOW, BLACK]
    for (label, _), y, color in zip(host_rows, rows_y, colors):
        svg.terminal(300, y, label, side="left")
        svg.add(f'<rect x="54" y="{y - 7}" width="10" height="14" fill="{color}" stroke="#fff"/>')

    # ADS1115 board.
    bx, by, bw, bh = 470, 110, 300, 430
    svg.rect(bx, by, bw, bh, "#1f5fae")
    svg.text(bx + bw / 2, by + 30, "DFRobot Gravity ADS1115", size=16, anchor="middle", weight="bold",
             fill="#fff")
    svg.text(bx + bw / 2, by + 48, "DFR0553 \u00b7 16-bit \u00b7 I2C \u00b7 3.3\u20135 V", size=12,
             anchor="middle", fill="#dbe7ff")
    svg.rect(bx + 95, by + 230, 110, 70, "#222", stroke="#000", rx=3)
    svg.text(bx + 150, by + 270, "ADS1115", size=14, anchor="middle", weight="bold", fill="#fff")
    svg.rect(bx + 90, by + 330, 120, 46, "#f8f9fa", rx=4)
    svg.text(bx + 150, by + 349, "ADDR switch", size=12, anchor="middle", weight="bold")
    svg.text(bx + 150, by + 367, "0x48 (default) | 0x49", size=11, anchor="middle")
    svg.text(bx + 12, by + 66, "Gravity I2C port", size=12, fill="#fff", weight="bold")
    i2c_labels = ["VCC (+)", "SDA (D)", "SCL (C)", "GND (\u2212)"]
    for label, y in zip(i2c_labels, rows_y):
        svg.terminal(bx, y, label, side="right")

    # Analog Gravity ports on the right edge.
    a0 = {"VCC": 175, "SIG": 225, "GND": 275}
    a1 = {"VCC": 345, "SIG": 385}
    svg.text(bx + bw - 12, 160, "A0 port", size=13, anchor="end", fill="#fff", weight="bold")
    for name, y in a0.items():
        svg.terminal(bx + bw, y, {"VCC": "+", "SIG": "SIG", "GND": "\u2212"}[name], side="left")
    svg.text(bx + bw - 12, 328, "A1 port", size=13, anchor="end", fill="#fff", weight="bold")
    for name, y in a1.items():
        svg.terminal(bx + bw, y, {"VCC": "+", "SIG": "SIG"}[name], side="left")
    svg.text(bx + bw - 12, 425, "A2, A3 unused", size=12, anchor="end", fill="#dbe7ff")

    # Host -> board I2C.
    for y, color in zip(rows_y, colors):
        svg.wire([(306, y), (bx - 6, y)], color)
    svg.text(385, 190, "Gravity I2C cable", size=12, anchor="middle", fill="#444")

    # Divider and vane.
    right = bx + bw
    vcc_x = 860
    svg.wire([(right + 6, a0["VCC"]), (vcc_x, a0["VCC"])], RED)
    svg.resistor_vertical(vcc_x, a0["VCC"], a0["SIG"], label="10 k\u03a9 pull-up")
    svg.wire([(right + 6, a0["SIG"]), (1030, a0["SIG"])], GREEN)
    svg.dot(vcc_x, a0["SIG"])
    svg.wire([(right + 6, a0["GND"]), (1030, a0["GND"])], BLACK)
    svg.capacitor_vertical(960, a0["SIG"], a0["GND"], color=GREY, dash="5 4")
    svg.dot(960, a0["SIG"], fill=GREY)
    svg.dot(960, a0["GND"], fill=GREY)
    svg.text(975, a0["SIG"] + 30, "100 nF", size=11, fill=GREY)
    svg.text(975, a0["SIG"] + 44, "(optional)", size=11, fill=GREY)

    # Optional A1 supply-sense jumper.
    svg.wire([(right + 6, a1["VCC"]), (830, a1["VCC"]), (830, a1["SIG"]), (right + 6, a1["SIG"])],
             ORANGE, dash="7 5")
    svg.lines(845, a1["VCC"] + 12, ["Optional: jumper A1 signal to A1 +", "so the supply is measured",
                                    "(--supply-channel 1)."], size=12, gap=16, fill=ORANGE)

    # RJ11 breakout.
    svg.rect(1030, 140, 80, 170, "#f1f3f5")
    svg.text(1070, 132, "RJ11 breakout", size=12, anchor="middle", weight="bold")
    svg.terminal(1030, a0["SIG"], "", side="right", fill="#c9b6e4")
    svg.terminal(1030, a0["GND"], "", side="right", fill="#c9b6e4")
    svg.text(1042, a0["SIG"] + 4, "VANE a", size=11, weight="bold", fill=VANE)
    svg.text(1042, a0["GND"] + 4, "VANE b", size=11, weight="bold", fill=VANE)
    svg.text(1042, 172, "anemo. (n/c)", size=10, fill=GREY)
    svg.text(1042, 300, "anemo. (n/c)", size=10, fill=GREY)
    svg.wire([(1110, 250), (1230, 250)], VANE, width=6)
    _vane_icon(svg, 1230, 160)

    svg.lines(1030, 335, ["Vane pair: resistance", "changes 0.7\u2013120 k\u03a9", "as the vane turns.",
                          "Polarity doesn't matter."], size=11, gap=15, fill="#444")

    # Notes and legend.
    svg.rect(40, 570, 1240, 210, "#f8f9fa", stroke="#ced4da")
    svg.text(60, 598, "Steps", size=15, weight="bold")
    svg.lines(60, 622, steps, size=13, gap=20)
    legend = [(RED, "VCC"), (BLACK, "GND"), (BLUE, "SDA"), (YELLOW, "SCL"), (GREEN, "A0 signal"),
              (VANE, "vane cable"), (ORANGE, "optional jumper")]
    for index, (color, label) in enumerate(legend):
        lx = 960 + (index % 2) * 140
        ly = 600 + (index // 2) * 26
        svg.wire([(lx, ly), (lx + 30, ly)], color, dash="7 5" if "optional" in label else None)
        svg.text(lx + 38, ly + 4, label, size=12)
    svg.text(960, 712, supply_note, size=12, fill="#444")
    svg.text(960, 760, "Colours are illustrative only.", size=11, fill=GREY, style="italic")
    return filename, svg.render()


def raspberry_pi_diagram() -> Tuple[str, str]:
    return host_diagram(
        "raspberry-pi-wiring.svg",
        "Raspberry Pi",
        "40-pin GPIO header (all models)",
        "#2e7d4f",
        [("Pin 1 \u00b7 3V3", "VCC"), ("Pin 3 \u00b7 GPIO2 SDA", "SDA"), ("Pin 5 \u00b7 GPIO3 SCL", "SCL"),
         ("Pin 6 \u00b7 GND", "GND")],
        "Power from 3V3 so A0 never exceeds 3.3 V.",
        [
            "1. Enable I2C (sudo raspi-config \u2192 Interface Options \u2192 I2C) and reboot.",
            "2. Wire the Gravity I2C port to pins 1, 3, 5 and 6. Leave the ADDR switch on 0x48.",
            "3. Check the board appears: i2cdetect -y 1 shows 48.",
            "4. Find the vane pair with a multimeter, then wire it and the 10 k\u03a9 pull-up to port A0.",
            "5. pip install . then run: misol-vane read   (add --supply-channel 1 with the A1 jumper).",
            "6. Turn the vane to each mark; calibrate with misol-vane calibrate if any point is off.",
        ],
    )


def arduino_diagram() -> Tuple[str, str]:
    return host_diagram(
        "arduino-uno-wiring.svg",
        "Arduino Uno R3",
        "5 V logic \u00b7 SDA = A4, SCL = A5",
        "#00818a",
        [("5V", "VCC"), ("SDA / A4", "SDA"), ("SCL / A5", "SCL"), ("GND", "GND")],
        "5 V supply: the sketch uses the \u00b16.144 V range.",
        [
            "1. Install the DFRobot_ADS1115 library (Library Manager, or zip vendor/DFRobot_ADS1115).",
            "2. Wire the Gravity I2C port to 5V, GND, SDA (A4) and SCL (A5). ADDR switch on 0x48.",
            "3. Find the vane pair with a multimeter, then wire it and the 10 k\u03a9 pull-up to port A0.",
            "4. Optional: jumper A1 signal to A1 + and keep USE_SUPPLY_CHANNEL 1 in the sketch.",
            "5. Upload arduino/MisolWindVane and open the serial monitor at 115200 baud.",
            "6. Turn the vane to each mark and check the printed heading.",
        ],
    )


def divider_schematic() -> Tuple[str, str]:
    svg = Svg(
        960,
        720,
        "Wind vane voltage divider schematic",
        "Schematic generated by tools/make_diagrams.py showing the pull-up resistor, the vane's eight "
        "reed switch branches and the ADS1115 inputs.",
    )
    svg.text(40, 40, "Voltage divider \u2014 how the vane is read", size=22, weight="bold")

    rail_y, node_y, bus_y, gnd_y = 90, 200, 290, 520
    svg.wire([(60, rail_y), (940, rail_y)], RED)
    svg.text(60, rail_y - 12, "VCC \u2014 the A0 port's + pin (3.3 V on a Pi, 5 V on an Arduino)", size=13,
             weight="bold", fill=RED)

    node_x = 355
    svg.resistor_vertical(node_x, rail_y, node_y, label="R pull-up 10 k\u03a9")
    svg.dot(node_x, rail_y)
    svg.dot(node_x, node_y)

    # ADC inputs.
    svg.rect(720, 170, 200, 110, "#1f5fae")
    svg.text(820, 196, "ADS1115", size=15, anchor="middle", weight="bold", fill="#fff")
    svg.text(820, 222, "AIN0 \u2190 vane", size=12, anchor="middle", fill="#fff")
    svg.text(820, 244, "AIN1 \u2190 VCC (optional)", size=12, anchor="middle", fill="#fff")
    svg.text(820, 266, "GND", size=12, anchor="middle", fill="#fff")
    svg.wire([(node_x, node_y), (720, node_y)], GREEN)
    svg.text(560, node_y - 8, "V_A0", size=13, weight="bold", fill=GREEN)
    svg.wire([(940, rail_y), (940, 240), (920, 240)], ORANGE, width=2.5, dash="7 5")
    svg.text(932, 130, "optional supply sense", size=11, anchor="end", fill=ORANGE)
    svg.capacitor_vertical(480, node_y, gnd_y, color=GREY, dash="5 4")
    svg.dot(480, node_y, fill=GREY)
    svg.dot(480, gnd_y, fill=GREY)
    svg.text(494, (node_y + gnd_y) / 2 + 30, "100 nF optional", size=11, fill=GREY)

    # Vane: eight reed switch + resistor branches.
    svg.rect(50, bus_y - 48, 410, 243, "none", stroke=VANE, rx=10, dash="8 5")
    svg.text(60, bus_y - 56, "Inside the MS-WH-SP-WD (published nominal values)", size=12,
             weight="bold", fill=VANE)
    svg.wire([(node_x, node_y), (node_x, bus_y)], GREEN)
    branches = [("N", "33k"), ("NE", "8.2k"), ("E", "1k"), ("SE", "2.2k"), ("S", "3.9k"),
                ("SW", "16k"), ("W", "120k"), ("NW", "64.9k")]
    xs = [80 + i * 50 for i in range(len(branches))]
    svg.wire([(xs[0], bus_y), (xs[-1], bus_y)], BLACK, width=2.5)
    for x, (name, value) in zip(xs, branches):
        svg.dot(x, bus_y, r=3)
        # Reed switch: two contacts in a glass envelope.
        svg.wire([(x, bus_y), (x, bus_y + 22)], BLACK, width=2)
        svg.add(f'<ellipse cx="{x}" cy="{bus_y + 38}" rx="9" ry="18" fill="#e7f5ff" stroke="#74c0fc"/>')
        svg.wire([(x, bus_y + 22), (x - 5, bus_y + 40)], BLACK, width=2)
        svg.wire([(x, bus_y + 56), (x, bus_y + 42)], BLACK, width=2)
        svg.resistor_vertical(x, bus_y + 56, bus_y + 150)
        svg.wire([(x, bus_y + 150), (x, bus_y + 180)], BLACK, width=2)
        svg.text(x, bus_y - 30, name, size=11, anchor="middle", weight="bold")
        svg.text(x, bus_y - 16, value, size=10, anchor="middle")
    svg.wire([(xs[0], bus_y + 180), (xs[-1], bus_y + 180)], BLACK, width=2.5)
    svg.wire([(node_x, bus_y + 180), (node_x, gnd_y)], BLACK, width=2.5)
    svg.wire([(node_x, gnd_y), (700, gnd_y), (700, 266), (720, 266)], BLACK, width=2.5)
    svg.dot(node_x, gnd_y)
    svg.ground(node_x, gnd_y + 14)
    svg.wire([(node_x, gnd_y), (node_x, gnd_y + 14)], BLACK, width=2.5)
    svg.text(node_x + 22, gnd_y + 26, "GND \u2014 the A0 port's \u2212 pin", size=13, weight="bold")

    svg.rect(40, 570, 900, 126, "#f8f9fa", stroke="#ced4da")
    svg.lines(60, 596, [
        "V_A0 = VCC \u00d7 R_vane / (R_vane + 10 k\u03a9). Between marks two switches close, giving the 8 "
        "in-between values (e.g. N\u2016NE = 6.57 k\u03a9).",
        "The decoder matches V_A0 / VCC to the nearest of 16 ratios; near 1 means an open circuit, near 0 a short.",
        "Because the divider runs from the ADC board's own VCC, A0 can never exceed the ADS1115's VDD + 0.3 V limit.",
        "A magnet on the shaft closes one reed switch, or two adjacent ones. Long cable? Add the 100 nF capacitor at the board.",
    ], size=13, gap=22)
    return "vane-divider-schematic.svg", svg.render()


def voltage_chart() -> Tuple[str, str]:
    rows = sorted(NOMINAL_RESISTANCES, key=lambda entry: divider_ratio(entry[1], 10_000))
    row_h, top = 28, 90
    svg = Svg(
        960,
        top + row_h * len(rows) + 70,
        "Expected vane voltages",
        "Expected A0 voltage for each of the 16 vane positions with a 10 kOhm pull-up, generated "
        "from misol_vane.vane.NOMINAL_RESISTANCES.",
    )
    svg.text(40, 40, "Expected A0 voltage per heading (10 k\u03a9 pull-up), sorted by voltage", size=20,
             weight="bold")
    svg.text(40, 64, "Generated from NOMINAL_RESISTANCES \u2014 the decoder picks the nearest bar.",
             size=12, fill="#444")
    bar_x, bar_w = 190, 440
    for offset, heading_text in ((70, "ratio"), (150, "@ 3.3 V"), (230, "@ 5 V")):
        svg.text(bar_x + bar_w + offset, top - 6, heading_text, size=12, anchor="end", weight="bold")
    previous = None
    for index, (heading, ohms) in enumerate(rows):
        ratio = divider_ratio(ohms, 10_000)
        y = top + index * row_h
        svg.text(40, y + 18, f"{compass_point(heading):>3}  {heading:g}\u00b0", size=13, weight="bold")
        svg.text(178, y + 18, f"{ohms / 1000:g} k\u03a9", size=12, anchor="end", fill="#444")
        svg.rect(bar_x, y + 5, round(bar_w * ratio, 1), row_h - 10, GREEN, stroke="none", rx=3)
        svg.text(bar_x + bar_w + 70, y + 18, f"{ratio:.4f}", size=12, anchor="end")
        svg.text(bar_x + bar_w + 150, y + 18, f"{ratio * 3.3:.3f} V", size=12, anchor="end")
        svg.text(bar_x + bar_w + 230, y + 18, f"{ratio * 5:.3f} V", size=12, anchor="end")
        if previous is not None and (ratio - previous) * 3.3 < 0.035:
            svg.text(920, y + 4, f"\u0394 {(ratio - previous) * 3300:.0f} mV", size=11, anchor="end",
                     fill=ORANGE, weight="bold")
        previous = ratio
    footer = top + row_h * len(rows) + 30
    tolerance = DirectionTable.from_resistances().supply_tolerance
    svg.text(40, footer, "Closest pair: ENE/E (891 \u03a9 vs 1 k\u03a9). Supply error tolerance without "
             f"--supply-channel is {tolerance * 100:.1f}% (SW vs WSW).", size=12, fill="#444")
    return "direction-voltages.svg", svg.render()


def render_all() -> dict:
    return dict(
        [raspberry_pi_diagram(), arduino_diagram(), divider_schematic(), voltage_chart()]
    )


def main(argv: Iterable[str] = ()) -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, content in render_all().items():
        (OUT_DIR / name).write_text(content, encoding="utf-8", newline="\n")
        print(f"wrote docs/wiring/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
