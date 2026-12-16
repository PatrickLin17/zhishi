from __future__ import annotations

import json
import math
import textwrap
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from PIL import Image, ImageDraw, ImageFont


FONT_PATH = Path(r"C:\Windows\Fonts\msyh.ttc")
FONT_BOLD_PATH = Path(r"C:\Windows\Fonts\msyhbd.ttc")


def color_text(value, fallback: str) -> str:
    if value is None:
        return fallback
    rgb = getattr(value, "rgb", None)
    if isinstance(rgb, str) and len(rgb) >= 6:
        return f"#{rgb[-6:]}"
    return fallback


def font(size: int, bold: bool = False):
    target = FONT_BOLD_PATH if bold and FONT_BOLD_PATH.exists() else FONT_PATH
    return ImageFont.truetype(str(target), size=size) if target.exists() else ImageFont.load_default()


def display_value(cell) -> str:
    value = cell.value
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return str(value)


def render_sheet(sheet, output: Path) -> dict:
    max_row = max(1, sheet.max_row)
    max_col = max(1, sheet.max_column)
    col_widths = []
    for col in range(1, max_col + 1):
        letter = get_column_letter(col)
        width = sheet.column_dimensions[letter].width or 12
        col_widths.append(max(70, min(420, int(width * 9))))
    row_heights = []
    for row in range(1, max_row + 1):
        height = sheet.row_dimensions[row].height or 22
        row_heights.append(max(28, min(160, int(height * 1.35))))

    total_width = min(6000, sum(col_widths) + 2)
    total_height = min(8000, sum(row_heights) + 2)
    image = Image.new("RGB", (total_width, total_height), "white")
    draw = ImageDraw.Draw(image)
    merged_children = set()
    merged_anchor_size = {}
    for merged in sheet.merged_cells.ranges:
        min_col, min_row, max_col_range, max_row_range = merged.bounds
        anchor = (min_row, min_col)
        merged_anchor_size[anchor] = (
            sum(col_widths[min_col - 1:max_col_range]),
            sum(row_heights[min_row - 1:max_row_range]),
        )
        for row in range(min_row, max_row_range + 1):
            for col in range(min_col, max_col_range + 1):
                if (row, col) != anchor:
                    merged_children.add((row, col))

    y = 1
    for row in range(1, max_row + 1):
        x = 1
        for col in range(1, max_col + 1):
            if x >= total_width or y >= total_height:
                break
            width = col_widths[col - 1]
            height = row_heights[row - 1]
            if (row, col) in merged_children:
                x += width
                continue
            cell = sheet.cell(row, col)
            draw_width, draw_height = merged_anchor_size.get((row, col), (width, height))
            draw_width = min(draw_width, total_width - x - 1)
            draw_height = min(draw_height, total_height - y - 1)
            fill = color_text(cell.fill.fgColor, "#FFFFFF") if cell.fill and cell.fill.fill_type else "#FFFFFF"
            draw.rectangle((x, y, x + draw_width, y + draw_height), fill=fill, outline="#D5DCE2", width=1)
            value = display_value(cell)
            if value:
                bold = bool(cell.font and cell.font.bold)
                size = 15 if row == 1 and draw_height >= 36 else 12
                cell_font = font(size, bold)
                text_color = color_text(cell.font.color, "#22313F") if cell.font else "#22313F"
                max_chars = max(4, int((draw_width - 12) / max(7, size * 0.75)))
                lines = []
                for paragraph in value.splitlines() or [value]:
                    lines.extend(textwrap.wrap(paragraph, width=max_chars, break_long_words=True) or [""])
                max_lines = max(1, int((draw_height - 8) / (size + 5)))
                if len(lines) > max_lines:
                    lines = lines[:max_lines]
                    lines[-1] = (lines[-1][:-1] + "…") if lines[-1] else "…"
                draw.multiline_text((x + 6, y + 5), "\n".join(lines), font=cell_font, fill=text_color, spacing=3)
            x += width
        y += row_heights[row - 1]
        if y >= total_height:
            break
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)
    return {"sheet": sheet.title, "width": image.width, "height": image.height, "path": str(output)}


def contact_sheet(images: list[Path], output: Path, title: str) -> None:
    thumbs = []
    for path in images:
        image = Image.open(path).convert("RGB")
        image.thumbnail((520, 320))
        thumbs.append((path, image.copy()))
        image.close()
    columns = 3
    rows = max(1, math.ceil(len(thumbs) / columns))
    canvas = Image.new("RGB", (columns * 550, rows * 365 + 55), "#EEF2F5")
    draw = ImageDraw.Draw(canvas)
    draw.text((20, 14), title, font=font(20, True), fill="#17324D")
    for index, (path, image) in enumerate(thumbs):
        col = index % columns
        row = index // columns
        x = col * 550 + 15
        y = row * 365 + 55
        canvas.paste(image, (x, y + 25))
        label = path.stem[:42]
        draw.text((x, y), label, font=font(11), fill="#34495E")
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output)


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    package = args.package.resolve()
    output = args.output.resolve()
    if output.exists():
        import shutil
        shutil.rmtree(output)
    output.mkdir(parents=True)
    report = {"status": "passed", "workbook_count": 0, "rendered_sheet_count": 0, "renders": []}
    rendered_paths = []
    for workbook_path in sorted(package.rglob("*.xlsx")):
        workbook = load_workbook(workbook_path, data_only=False)
        report["workbook_count"] += 1
        try:
            for sheet in workbook.worksheets:
                if sheet.sheet_state != "visible":
                    continue
                relative = workbook_path.relative_to(package)
                target = output / relative.parent / f"{workbook_path.stem}__{sheet.title}.png"
                item = render_sheet(sheet, target)
                item["workbook"] = str(relative)
                report["renders"].append(item)
                report["rendered_sheet_count"] += 1
                rendered_paths.append(target)
        finally:
            workbook.close()
    for index in range(0, len(rendered_paths), 18):
        batch = rendered_paths[index:index + 18]
        contact_sheet(batch, output / f"contact-sheet-{index // 18 + 1:02d}.png", f"手动测试包视觉检查 {index + 1}～{index + len(batch)}")
    (output / "visual-render-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"workbook_count": report["workbook_count"], "rendered_sheet_count": report["rendered_sheet_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
