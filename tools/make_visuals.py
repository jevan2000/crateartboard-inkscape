#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_visuals.py -- regenerate the README images from the sample document.

Everything except the two UI screenshots is produced by the extension itself:
the sample is exported through the real command line, then the page renders,
the file names and the contact sheet are composed into the README figures.
Nothing here is drawn by hand or mocked.

    M:\\InkScape\\bin\\python.exe tools\\make_visuals.py

The UI screenshots (screenshots/ui-pages.png, screenshots/ui-dialog.png) are
captured from the running Inkscape window and are not generated here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from typing import List, Tuple

from PIL import Image, ImageDraw, ImageFont

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXTENSIONS = os.path.join(
    os.path.dirname(os.path.dirname(sys.executable)),
    "share",
    "inkscape",
    "extensions",
)
for path in (REPO, EXTENSIONS):
    if os.path.isdir(path) and path not in sys.path:
        sys.path.insert(0, path)

import inkex  # noqa: E402  (path set above)
import artboard_export  # noqa: E402

BG = (246, 245, 242)
CARD = (255, 255, 255)
INK = (26, 26, 26)
MUTED = (112, 110, 106)
LINE = (219, 214, 205)
ACCENT = (255, 90, 60)

FONT_HINTS = (
    r"C:\Windows\Fonts\segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)
BOLD_HINTS = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for path in BOLD_HINTS if bold else FONT_HINTS:
        if os.path.isfile(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def _export_env() -> dict:
    """Environment with inkex importable, for the child extension process."""
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        EXTENSIONS + os.pathsep + existing if existing else EXTENSIONS
    )
    return env


def run_export(sample: str, folder: str) -> None:
    """Run the extension exactly as a user would, on the sample document."""
    command = [
        sys.executable,
        os.path.join(REPO, "artboard_export.py"),
        sample,
        "--folder=%s" % folder,
        "--scales=1,2",
        "--format=png",
        "--background=white",
        "--contact-sheet=true",
        "--open-folder=false",
        "--output=%s" % os.path.join(folder, "out.svg"),
    ]
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=_export_env(),
    )
    output = (result.stdout or b"").decode("utf-8", "replace")
    if result.returncode != 0:
        raise SystemExit("Export failed:\n%s" % output)
    print(output.strip())


def sample_pages(sample: str) -> List[artboard_export.Page]:
    with open(sample, "rb") as handle:
        svg = inkex.load_svg(handle.read()).getroot()
    return artboard_export.read_pages(svg)


def file_icon(draw: ImageDraw.ImageDraw, x: int, y: int, colour) -> None:
    draw.rounded_rectangle([x, y, x + 16, y + 21], radius=2, outline=colour, width=2)
    draw.line([x + 10, y, x + 16, y + 6], fill=colour, width=2)
    draw.line([x + 5, y + 11, x + 11, y + 11], fill=colour, width=2)
    draw.line([x + 5, y + 15, x + 11, y + 15], fill=colour, width=2)


def compose_pages_to_files(
    pages: List[artboard_export.Page],
    names: List[str],
    renders: List[str],
    sizes: List[Tuple[int, int]],
    target: str,
) -> str:
    margin, gap = 56, 44
    card_w, thumb_h = 440, 330
    width = margin * 2 + card_w * len(pages) + gap * (len(pages) - 1)
    height = 760
    canvas = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(canvas)

    draw.rectangle([0, 0, width, 6], fill=ACCENT)
    draw.text(
        (margin, 44),
        "One label in, two files out",
        font=font(32, bold=True),
        fill=INK,
    )
    draw.text(
        (margin, 88),
        "The extension read these page labels and wrote these files — "
        "PNG, scales 1,2, white background.",
        font=font(17),
        fill=MUTED,
    )

    top = 142
    for index, (page, slug, render, size) in enumerate(
        zip(pages, names, renders, sizes)
    ):
        x = margin + index * (card_w + gap)
        with Image.open(render) as opened:
            opened.load()
            thumb = opened.convert("RGB").resize((card_w, thumb_h))

        label = page.label.strip() or "Page %d" % page.number
        chip_font = font(16, bold=True)
        chip_w = int(draw.textlength(label, font=chip_font)) + 28
        draw.rounded_rectangle(
            [x, top, x + chip_w, top + 32], radius=7, fill=INK
        )
        draw.text((x + 14, top + 7), label, font=chip_font, fill=(255, 255, 255))

        image_top = top + 46
        canvas.paste(thumb, (x, image_top))
        draw.rectangle(
            [x - 1, image_top - 1, x + card_w, image_top + thumb_h],
            outline=LINE,
            width=1,
        )

        rows_top = image_top + thumb_h + 26
        now = size
        rows = [
            (artboard_export.output_name(slug, 1, "png"), now),
            (artboard_export.output_name(slug, 2, "png"), (now[0] * 2, now[1] * 2)),
        ]
        for row, (name, dims) in enumerate(rows):
            y = rows_top + row * 40
            file_icon(draw, x, y + 2, MUTED)
            draw.text((x + 26, y), name, font=font(17, bold=True), fill=INK)
            draw.text(
                (x + card_w, y + 3),
                "%d × %d" % dims,
                font=font(14),
                fill=MUTED,
                anchor="ra",
            )

    draw.text(
        (margin, height - 38),
        "Blank or duplicate labels become page-N (then page-N-2), so no page "
        "can overwrite another.",
        font=font(14),
        fill=MUTED,
    )
    canvas.save(target, "PNG", optimize=True)
    return target


def main() -> int:
    sample = os.path.join(REPO, "sample", "brand-sheet.svg")
    if not os.path.isfile(sample):
        raise SystemExit("sample document missing: %s" % sample)

    shots = os.path.join(REPO, "screenshots")
    os.makedirs(shots, exist_ok=True)

    pages = sample_pages(sample)
    names, warnings = artboard_export.export_names(pages)
    for warning in warnings:
        print("warning: %s" % warning)

    with tempfile.TemporaryDirectory(prefix="artboard-visuals-") as work:
        run_export(sample, work)

        renders: List[str] = []
        sizes: List[Tuple[int, int]] = []
        for slug in names:
            path = os.path.join(work, "%s.png" % slug)
            with Image.open(path) as image:
                sizes.append(image.size)
            renders.append(path)

        compose_pages_to_files(
            pages, names, renders, sizes, os.path.join(shots, "pages-to-files.png")
        )
        shutil.copyfile(
            os.path.join(work, artboard_export.CONTACT_SHEET_NAME),
            os.path.join(shots, "contact-sheet.png"),
        )

    for name in ("pages-to-files.png", "contact-sheet.png"):
        path = os.path.join(shots, name)
        print("wrote %s (%d KB)" % (path, os.path.getsize(path) // 1024))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
