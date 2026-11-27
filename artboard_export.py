#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""artboard_export.py -- export every Inkscape page with label-derived names.

Illustrator's "Export for Screens" reads artboard names and writes
``home@2x.png``.  Inkscape has pages with labels, but its command line has no
tokens for them in 1.4, so a batch export means juggling ``--export-page`` and
``--export-filename`` by hand.  This extension does the juggling:

* reads every page's label from the document (1.4 ``inkscape:page`` and the
  1.5 ``svg:view`` format),
* slugifies the label into a predictable filename,
* renders each page at every requested scale with Inkscape's own exporter,
* optionally tiles all pages into one contact-sheet PNG.

Names follow the Illustrator convention: ``{slug}.png`` for 1x and
``{slug}@2x.png`` for 2x.  Pages without a usable label, and pages whose
label repeats an earlier one, fall back to ``page-N`` and are reported rather
than silently overwriting another page's output.

PNG, WebP and JPEG are offered.  Inkscape 1.4's CLI exports PNG only from that
list, so WebP and JPEG are converted through Pillow after rendering.

This program is free software; you can redistribute it and/or modify it under
the terms of the GNU General Public License version 3, or (at your option) any
later version.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import uuid
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import inkex
from lxml import etree

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover - Pillow ships with Inkscape
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageFont = None  # type: ignore[assignment]

BASE_DPI = 96.0
DEFAULT_SCALES = "1,2"
CONTACT_SHEET_NAME = "contact-sheet.png"
BACKGROUNDS = ("document", "transparent", "white")
FORMAT_EXTENSIONS = {"png": "png", "webp": "webp", "jpeg": "jpg"}

# NFKD handles accented Latin letters; these do not decompose and need a hand.
_TRANSLITERATE = {
    "æ": "ae",
    "ð": "d",
    "đ": "d",
    "ł": "l",
    "ø": "o",
    "œ": "oe",
    "ß": "ss",
    "þ": "th",
    "ĳ": "ij",
}


class ExportError(inkex.AbortExtension):
    """A user-facing problem with the export, shown as an extension error."""


@dataclass(frozen=True)
class Page:
    """One page in document order."""

    number: int
    label: str


# --------------------------------------------------------------------------- #
# Reading pages
# --------------------------------------------------------------------------- #


def read_pages(svg) -> List[Page]:
    """Return the document's pages, in export order.

    Inkscape 1.4 stores pages as ``inkscape:page`` children of
    ``sodipodi:namedview``.  Inkscape 1.5 moves them to ``svg:view`` elements
    in ``defs``.  Anything unrecognised degrades to a single unnamed page
    rather than raising: a document opened in the wrong version should still
    export, just without nice names.
    """
    try:
        for namedview in svg.findall("sodipodi:namedview"):
            nodes = namedview.findall("inkscape:page")
            if nodes:
                return [
                    Page(index, node.get("inkscape:label") or "")
                    for index, node in enumerate(nodes, 1)
                ]
    except Exception:
        pass

    try:
        views = svg.xpath("//svg:view[@inkscape:label]")
        if views:
            return [
                Page(index, view.get("inkscape:label") or "")
                for index, view in enumerate(views, 1)
            ]
    except Exception:
        pass

    return [Page(1, "")]


# --------------------------------------------------------------------------- #
# Naming
# --------------------------------------------------------------------------- #


def slugify(label: str) -> str:
    """Turn a page label into a safe lowercase filename stem.

    ``Über uns`` becomes ``uber-uns`` (accents are transliterated, not
    dropped); ``A/B`` becomes ``a-b``; anything that is not ``[a-z0-9]``
    becomes a single dash.  A label with nothing usable becomes ``""`` and
    the caller supplies a fallback.
    """
    text = unicodedata.normalize("NFKD", str(label or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = "".join(_TRANSLITERATE.get(ch, ch) for ch in text)
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = re.sub(r"-{2,}", "-", text)
    return text.strip("-")


def _unique(base: str, used) -> str:
    """``base``, or ``base-2``/``base-3``/... if it is already taken."""
    if base not in used:
        return base
    suffix = 2
    while "%s-%d" % (base, suffix) in used:
        suffix += 1
    return "%s-%d" % (base, suffix)


def export_names(pages: Sequence[Page]) -> Tuple[List[str], List[str]]:
    """Slugs for every page, plus warnings for fallbacks.

    Duplicate labels and labels with no usable characters fall back to
    ``page-N`` (N is the 1-based page number) so that no export can overwrite
    another page's file.
    """
    used = set()
    names: List[str] = []
    warnings: List[str] = []

    for page in pages:
        base = slugify(page.label)
        if not base:
            candidate = "page-%d" % page.number
            if page.label.strip():
                warnings.append(
                    "Page %d: label %r has no usable characters; using %s."
                    % (page.number, page.label.strip(), candidate)
                )
            else:
                warnings.append(
                    "Page %d has no label; using %s." % (page.number, candidate)
                )
        elif base in used:
            candidate = "page-%d" % page.number
            warnings.append(
                "Page %d: label %r is already used; using %s."
                % (page.number, page.label.strip(), candidate)
            )
        else:
            candidate = base

        slug = _unique(candidate, used)
        used.add(slug)
        names.append(slug)

    return names, warnings


def parse_scales(text: str) -> List[float]:
    """Parse ``"1,2"`` into ``[1.0, 2.0]``, rejecting nonsense early."""
    parts = [part for part in re.split(r"[,;\s]+", (text or "").strip()) if part]
    if not parts:
        raise ExportError(
            "Enter at least one export scale, for example 1,2."
        )

    scales: List[float] = []
    for part in parts:
        number = part[:-1] if part.lower().endswith("x") else part
        try:
            value = float(number)
        except ValueError:
            raise ExportError(
                "Scale %r is not a number. Use a comma-separated list such as 1,2."
                % part
            )
        if not math.isfinite(value) or value <= 0:
            raise ExportError(
                "Scale %r must be a positive number." % part
            )
        if value not in scales:
            scales.append(value)
    return scales


def format_scale(scale: float) -> str:
    """``1.0`` -> ``"1"``; ``2.5`` -> ``"2.5"``."""
    return "%g" % scale


def output_name(slug: str, scale: float, extension: str) -> str:
    """``home-page@2x.png``; the ``@1x`` suffix is omitted by convention."""
    if abs(scale - 1.0) < 1e-9:
        return "%s.%s" % (slug, extension)
    return "%s@%sx.%s" % (slug, format_scale(scale), extension)


# --------------------------------------------------------------------------- #
# Backgrounds
# --------------------------------------------------------------------------- #


def page_background(svg) -> Tuple[str, float]:
    """The document's page colour and opacity, as Inkscape would export them."""
    colour = "#ffffff"
    opacity = 0.0
    try:
        namedviews = svg.findall("sodipodi:namedview")
        if namedviews:
            namedview = namedviews[0]
            colour = namedview.get("pagecolor") or colour
            opacity = float(namedview.get("inkscape:pageopacity") or 0.0)
    except (TypeError, ValueError):
        opacity = 0.0
    return colour, min(1.0, max(0.0, opacity))


def background_arguments(
    background: str, colour: str, opacity: float
) -> Tuple[str, int]:
    """Colour and 0-255 alpha to hand to ``--export-background``."""
    if background == "transparent":
        return "#000000", 0
    if background == "white":
        return "#ffffff", 255
    return colour, int(round(opacity * 255))


def _rgb(colour: str) -> Tuple[int, int, int]:
    """Parse any SVG colour into an opaque RGB triple."""
    try:
        channels = list(inkex.Color(colour or "").to_rgb())[:3]
        if len(channels) == 3:
            return tuple(  # type: ignore[return-value]
                max(0, min(255, int(round(float(channel))))) for channel in channels
            )
    except Exception:
        pass
    return (255, 255, 255)


def flatten_colour(
    background: str, colour: str, opacity: float, fmt: str
) -> Optional[Tuple[int, int, int]]:
    """RGB paper to composite onto, or ``None`` to keep transparency.

    An opaque white background must produce a PNG without an alpha channel;
    a truly transparent one must keep its alpha.  JPEG has no alpha at all,
    so it is always flattened onto paper white or the page colour.
    """
    if background == "white":
        return (255, 255, 255)
    if background == "document" and opacity >= 0.999:
        return _rgb(colour)
    if fmt == "jpeg":
        return (255, 255, 255)
    return None


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def inkscape_executable() -> Optional[str]:
    """The Inkscape CLI that belongs to this installation."""
    configured = os.environ.get("INKSCAPE_COMMAND")
    if configured and os.path.isfile(configured):
        return configured
    names = ("inkscape.com", "inkscape.exe") if os.name == "nt" else ("inkscape",)
    for name in names:
        candidate = os.path.join(os.path.dirname(sys.executable), name)
        if os.path.isfile(candidate):
            return candidate
    return shutil.which("inkscape")


def build_render_command(
    exe: str,
    svg_path: str,
    png_path: str,
    page_number: int,
    page_count: int,
    scale: float,
    background: str,
    colour: str,
    opacity: float,
) -> List[str]:
    """The Inkscape command that renders one page at one scale."""
    command = [
        exe,
        svg_path,
        "--export-type=png",
        "--export-area-page",
        "--export-dpi=%s" % format_scale(BASE_DPI * scale),
        "--export-filename=%s" % png_path,
    ]
    # A single-page document has no page list, and --export-page=1 makes
    # Inkscape 1.4 exit without writing anything.
    if page_count > 1:
        command.append("--export-page=%d" % page_number)

    bg_colour, bg_opacity = background_arguments(background, colour, opacity)
    command.append("--export-background=%s" % bg_colour)
    command.append("--export-background-opacity=%d" % bg_opacity)
    return command


def run_render(command: Sequence[str], target: str) -> str:
    """Run one Inkscape render and make sure a file actually appeared."""
    try:
        result = subprocess.run(
            list(command),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=1800,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as error:
        raise ExportError(
            "Could not start Inkscape's command line tool:\n\n%s" % error
        )
    output = (result.stdout or b"").decode("utf-8", "replace")
    if result.returncode != 0 or not os.path.isfile(target):
        raise ExportError(
            "Inkscape could not export a page (exit code %s).\n\n%s"
            % (result.returncode, output[-1500:] or "(no output)")
        )
    return target


def _require_pillow() -> None:
    if Image is None:  # pragma: no cover - only on a broken install
        raise ExportError(
            "Pillow is required to write this image format, and it could not "
            "be imported from Inkscape's Python."
        )


def save_image(
    png_path: str,
    target: str,
    fmt: str,
    flat: Optional[Tuple[int, int, int]],
    quality: int,
) -> str:
    """Turn Inkscape's RGBA render into the requested format."""
    _require_pillow()
    with Image.open(png_path) as image:
        image.load()
        rgba = image.convert("RGBA")

    if flat is not None:
        paper = Image.new("RGBA", rgba.size, flat + (255,))
        rgba = Image.alpha_composite(paper, rgba)

    if fmt == "png":
        out = rgba.convert("RGB") if flat is not None else rgba
        out.save(target, "PNG")
    elif fmt == "webp":
        out = rgba.convert("RGB") if flat is not None else rgba
        out.save(target, "WEBP", quality=quality, method=4)
    else:
        rgba.convert("RGB").save(
            target, "JPEG", quality=quality, subsampling=0
        )
    return target


_CAPTION_FONTS = (
    r"C:\Windows\Fonts\segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
)


def _caption_font():
    """A real font, so labels like "Über uns" do not become boxes.

    Pillow's built-in bitmap font has no accented Latin coverage; fall back
    to it only when no TrueType font can be found.
    """
    for path in _CAPTION_FONTS:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, 15)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=15)
    except TypeError:  # pragma: no cover - Pillow < 10.1
        return ImageFont.load_default()


def build_contact_sheet(
    tiles: Sequence[Tuple[Page, str]],
    target: str,
    paper: Optional[Tuple[int, int, int]],
) -> str:
    """Tile every rendered page into one PNG, captioned with its label."""
    _require_pillow()
    if not tiles:
        raise ExportError("There are no pages to put on a contact sheet.")

    images: List[Tuple[Page, "Image.Image"]] = []
    for page, path in tiles:
        with Image.open(path) as image:
            image.load()
            images.append((page, image.convert("RGBA")))

    gap = 24
    margin = 24
    caption = 28
    columns = int(math.ceil(math.sqrt(len(images))))
    rows = int(math.ceil(len(images) / float(columns)))
    cell_width = max(image.width for _page, image in images)
    cell_height = max(image.height for _page, image in images)

    width = margin * 2 + columns * cell_width + (columns - 1) * gap
    height = (
        margin * 2
        + rows * (cell_height + caption)
        + (rows - 1) * gap
    )
    sheet = Image.new(
        "RGBA", (width, height), (paper + (255,)) if paper else (0, 0, 0, 0)
    )
    draw = ImageDraw.Draw(sheet)
    font = _caption_font()
    ink = (40, 40, 40, 255)

    for index, (page, image) in enumerate(images):
        column = index % columns
        row = index // columns
        x = margin + column * (cell_width + gap)
        y = margin + row * (cell_height + caption + gap)
        sheet.paste(image, (x, y), image)
        label = page.label.strip() or "Page %d" % page.number
        draw.text(
            (x, y + cell_height + 7),
            "%d. %s" % (page.number, label),
            fill=ink,
            font=font,
        )

    if paper is not None:
        sheet.convert("RGB").save(target, "PNG")
    else:
        sheet.save(target, "PNG")
    return target


# --------------------------------------------------------------------------- #
# System integration
# --------------------------------------------------------------------------- #


def reveal(path: str) -> None:
    """Show a file or folder in the system file manager, best effort."""
    if not path:
        return
    quiet = {
        "check": False,
        "timeout": 15,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    try:
        target = os.path.normpath(path)
        if os.name == "nt":
            if os.path.isdir(target):
                os.startfile(target)  # noqa: S606 (intentional)
            else:
                subprocess.run(
                    ["explorer", "/select," + target],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    **quiet,
                )
        elif sys.platform == "darwin":
            command = ["open"] + (["-R"] if os.path.isfile(target) else []) + [target]
            subprocess.run(command, **quiet)
        else:
            folder = target if os.path.isdir(target) else os.path.dirname(target)
            subprocess.run(["xdg-open", folder], **quiet)
    except Exception:
        # Never fail an export because a file manager is missing.
        pass


# --------------------------------------------------------------------------- #
# The extension
# --------------------------------------------------------------------------- #


class ArtboardExportExtension(inkex.EffectExtension):
    """Export every page, named from the page labels, at each requested scale."""

    def add_arguments(self, parser):
        # Inkscape passes the selected notebook page as --tab=<page>.
        parser.add_argument(
            "--tab", default="", help="Selected notebook page (ignored)"
        )
        parser.add_argument(
            "--folder",
            type=str,
            default="",
            help="Output folder (blank: next to the document)",
        )
        parser.add_argument(
            "--format",
            type=str,
            default="png",
            choices=tuple(FORMAT_EXTENSIONS),
            help="png, webp or jpeg",
        )
        parser.add_argument(
            "--scales",
            type=str,
            default=DEFAULT_SCALES,
            help="Comma-separated pixel scales, for example 1,2",
        )
        parser.add_argument(
            "--background",
            type=str,
            default="document",
            choices=BACKGROUNDS,
            help="document: the page colour; transparent; white",
        )
        parser.add_argument(
            "--quality",
            type=int,
            default=90,
            help="Quality for WebP and JPEG, 1-100",
        )
        parser.add_argument(
            "--contact-sheet",
            type=inkex.Boolean,
            dest="contact_sheet",
            default=False,
            help="Also tile all pages into contact-sheet.png",
        )
        parser.add_argument(
            "--open-folder",
            type=inkex.Boolean,
            dest="open_folder",
            default=True,
            help="Reveal the output folder when the run finishes",
        )

    # -- helpers ----------------------------------------------------------- #

    def output_folder(self) -> str:
        chosen = (self.options.folder or "").strip()
        if chosen:
            folder = os.path.abspath(os.path.expanduser(os.path.expandvars(chosen)))
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as error:
                raise ExportError(
                    "Cannot write to the output folder:\n%s\n\n%s"
                    % (folder, error)
                )
            return folder

        path = self.document_path() or ""
        if path and os.path.isdir(os.path.dirname(path)):
            return os.path.dirname(path)
        raise ExportError(
            "Choose an output folder, or save the document first so the "
            "export can go next to it."
        )

    def stage_document(self) -> str:
        """Write the in-memory document to a temporary SVG to render from.

        Keeping the copy in the document's own folder preserves relative
        links to placed images.  If that folder is not writable, fall back to
        a temp directory rather than refusing to export.
        """
        payload = etree.tostring(
            self.svg, xml_declaration=True, encoding="utf-8", pretty_print=False
        )
        path = self.document_path() or ""
        folders: List[Optional[str]] = [
            os.path.dirname(path) if path else None,
            None,
        ]
        for folder in folders:
            try:
                if folder is None:
                    folder = tempfile.mkdtemp(prefix="artboard-stage-")
                staged = os.path.join(
                    folder, ".artboard-%s.svg" % uuid.uuid4().hex[:8]
                )
                with open(staged, "wb") as handle:
                    handle.write(payload)
                return staged
            except OSError:
                continue
        raise ExportError(
            "Could not write a temporary copy of the document to export from."
        )

    def quality(self) -> int:
        return max(1, min(100, int(self.options.quality or 90)))

    # -- main -------------------------------------------------------------- #

    def effect(self):
        pages = read_pages(self.svg)
        names, warnings = export_names(pages)
        try:
            scales = parse_scales(self.options.scales)
        except ExportError as error:
            raise inkex.AbortExtension(str(error))

        fmt = (self.options.format or "png").lower()
        if fmt not in FORMAT_EXTENSIONS:
            raise inkex.AbortExtension(
                "Unknown format %r. Choose PNG, WebP or JPEG." % fmt
            )
        extension = FORMAT_EXTENSIONS[fmt]

        folder = self.output_folder()
        colour, opacity = page_background(self.svg)
        flat = flatten_colour(self.options.background, colour, opacity, fmt)
        quality = self.quality()

        exe = inkscape_executable()
        if not exe:
            raise inkex.AbortExtension(
                "Could not find Inkscape's command line tool next to the "
                "Python interpreter (%s).\n\nSet the INKSCAPE_COMMAND "
                "environment variable to inkscape.com, or export through "
                "the Export dialog instead." % sys.executable
            )

        for warning in warnings:
            self.msg("Warning: %s" % warning)

        written: List[str] = []
        stage = self.stage_document()
        workdir = tempfile.mkdtemp(prefix="artboard-export-")
        try:
            for page, slug in zip(pages, names):
                for scale in scales:
                    target = os.path.join(
                        folder, output_name(slug, scale, extension)
                    )
                    png = os.path.join(
                        workdir,
                        "page-%d-%s.png" % (page.number, format_scale(scale)),
                    )
                    command = build_render_command(
                        exe,
                        stage,
                        png,
                        page.number,
                        len(pages),
                        scale,
                        self.options.background,
                        colour,
                        opacity,
                    )
                    run_render(command, png)
                    save_image(png, target, fmt, flat, quality)
                    written.append(target)
                    self.msg(
                        "Page %d of %d: %s"
                        % (page.number, len(pages), os.path.basename(target))
                    )

            if self.options.contact_sheet:
                tiles: List[Tuple[Page, str]] = []
                for page in pages:
                    png = os.path.join(
                        workdir, "contact-%d.png" % page.number
                    )
                    command = build_render_command(
                        exe,
                        stage,
                        png,
                        page.number,
                        len(pages),
                        1.0,
                        self.options.background,
                        colour,
                        opacity,
                    )
                    run_render(command, png)
                    tiles.append((page, png))
                sheet = os.path.join(folder, CONTACT_SHEET_NAME)
                build_contact_sheet(tiles, sheet, flat)
                written.append(sheet)
                self.msg("Contact sheet: %s" % CONTACT_SHEET_NAME)
        finally:
            if os.path.isfile(stage):
                os.remove(stage)
            shutil.rmtree(workdir, ignore_errors=True)

        self.msg(
            "Wrote %d file(s) to %s" % (len(written), folder)
        )
        if self.options.open_folder:
            reveal(folder)


if __name__ == "__main__":
    ArtboardExportExtension().run()
