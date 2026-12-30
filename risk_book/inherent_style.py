"""Pure presentation helpers for frozen inherent-risk snapshots."""
import re

KEY = "inherent_justification"
HEADER = "#AE0000"
COLUMN_RATIOS = (0.30, 0.14, 0.25, 0.31)


def valid_color(value):
    text = str(value or "").strip().lstrip("#")

    if not re.fullmatch(r"[0-9A-Fa-f]{6}", text):
        return ""

    return "#" + text.upper()


def contrast(color):
    color = valid_color(color)

    if not color:
        return "#000000"

    rgb = [
        int(color[i:i+2], 16) / 255
        for i in (1, 3, 5)
    ]

    linear = [
        x / 12.92
        if x <= 0.04045
        else ((x + 0.055) / 1.055) ** 2.4
        for x in rgb
    ]

    luminance = sum(
        a * b for a, b in zip(
            linear, (0.2126, 0.7152, 0.0722)
        )
    )

    white_ratio = 1.05 / (luminance + 0.05)
    black_ratio = (luminance + 0.05) / 0.05

    return (
        "#FFFFFF" if white_ratio >= black_ratio
        else "#000000"
    )


def palette(key, meta, row, column):
    if key != KEY:
        return None

    if row == 0:
        return HEADER, "#FFFFFF"

    if column != 1:
        return None

    if not isinstance(meta, dict):
        return None

    colors = meta.get("row_colors", [])

    if not isinstance(colors, list):
        return None

    if row - 1 >= len(colors):
        return None

    color = valid_color(colors[row - 1])

    if not color:
        return None

    return color, contrast(color)


def rendered_cells(rows, meta):
    result = []

    for i, row in enumerate(rows or []):
        cells = []

        for j, value in enumerate(row):
            colors = palette(KEY, meta, i, j)

            cells.append({
                "value": value,
                "background": colors[0] if colors else "",
                "foreground": colors[1] if colors else "",
            })

        result.append(cells)

    return result
