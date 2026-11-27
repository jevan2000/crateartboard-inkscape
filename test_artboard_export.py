#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for artboard_export.py -- naming, alpha handling and real exports.

Run with:

    set PYTHONPATH=M:\\InkScape\\share\\inkscape\\extensions
    M:\\InkScape\\bin\\python.exe -m unittest discover -s . -p "test_*.py"

The export tests drive the real Inkscape CLI on a synthetic three-page file.
They are skipped only when no Inkscape executable sits next to the Python
interpreter running the tests.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image

import inkex
from inkex.inx import InxFile
from inkex.tester import TestCase
from inkex.tester.inx import InxMixin

import artboard_export
from artboard_export import Page, ExportError


SVG_HEAD = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"
     width="{width}" height="{height}" viewBox="0 0 {width} {height}" version="1.1">
  <sodipodi:namedview id="namedview1" pagecolor="{pagecolor}"
                      inkscape:pageopacity="{pageopacity}"
                      inkscape:document-units="px">
{pages}
  </sodipodi:namedview>
{body}
</svg>
"""


def page(label, x, y, width, height, number):
    """An ``inkscape:page`` element as Inkscape 1.4 writes it."""
    label_attr = ' inkscape:label="%s"' % label if label else ""
    return (
        '    <inkscape:page x="%s" y="%s" width="%s" height="%s" '
        'id="page%d"%s/>' % (x, y, width, height, number, label_attr)
    )


def svg_document(
    pages="",
    body="",
    width="100",
    height="100",
    pagecolor="#ffffff",
    pageopacity="0.0",
):
    return SVG_HEAD.format(
        width=width,
        height=height,
        pagecolor=pagecolor,
        pageopacity=pageopacity,
        pages=pages,
        body=body,
    )


THREE_PAGES = svg_document(
    pages="\n".join(
        [
            page("Home Page", 0, 0, 100, 100, 1),
            page("Über uns", 0, -120, 80, 60, 2),
            page("A/B", 0, -200, 40, 40, 3),
        ]
    ),
    body=(
        '  <rect x="0" y="0" width="50" height="50" fill="#e4002b"/>\n'
        '  <rect x="0" y="-120" width="40" height="30" fill="#1b3f8b"/>\n'
        '  <rect x="0" y="-200" width="20" height="20" fill="#00aa00"/>'
    ),
)


def inkscape_cli() -> str:
    """Path to the Inkscape CLI next to the interpreter running the tests."""
    name = "inkscape.com" if os.name == "nt" else "inkscape"
    candidate = os.path.join(os.path.dirname(sys.executable), name)
    return candidate if os.path.isfile(candidate) else ""


# --------------------------------------------------------------------------- #
# Pure-function tests
# --------------------------------------------------------------------------- #


class SlugTests(unittest.TestCase):
    def test_spaces_become_dashes(self):
        self.assertEqual(artboard_export.slugify("Home Page"), "home-page")

    def test_accents_are_transliterated(self):
        self.assertEqual(artboard_export.slugify("Über uns"), "uber-uns")
        self.assertEqual(artboard_export.slugify("Café & Bar"), "cafe-bar")
        self.assertEqual(artboard_export.slugify("Straße"), "strasse")

    def test_punctuation_becomes_one_dash(self):
        self.assertEqual(artboard_export.slugify("A/B"), "a-b")
        self.assertEqual(artboard_export.slugify("  Home---Page  "), "home-page")
        self.assertEqual(artboard_export.slugify("Hero_2: final!"), "hero-2-final")

    def test_nothing_usable_is_empty(self):
        self.assertEqual(artboard_export.slugify(""), "")
        self.assertEqual(artboard_export.slugify("   "), "")
        self.assertEqual(artboard_export.slugify("日本語"), "")


class ExportNameTests(unittest.TestCase):
    def test_duplicate_labels_fall_back_and_warn(self):
        names, warnings = artboard_export.export_names(
            [Page(1, "Home Page"), Page(2, "Home Page"), Page(3, "A/B")]
        )
        self.assertEqual(names, ["home-page", "page-2", "a-b"])
        self.assertEqual(len(warnings), 1)
        self.assertIn("already used", warnings[0].lower())

    def test_empty_label_uses_page_number(self):
        names, warnings = artboard_export.export_names(
            [Page(1, "Intro"), Page(2, "")]
        )
        self.assertEqual(names, ["intro", "page-2"])
        self.assertIn("no label", warnings[0])

    def test_fallback_never_overwrites_another_page(self):
        names, _warnings = artboard_export.export_names(
            [Page(1, "Page 2"), Page(2, "")]
        )
        self.assertEqual(names, ["page-2", "page-2-2"])
        self.assertEqual(len(set(names)), 2)

    def test_unusable_label_is_reported(self):
        names, warnings = artboard_export.export_names([Page(1, "日本語")])
        self.assertEqual(names, ["page-1"])
        self.assertIn("no usable characters", warnings[0])


class ScaleTests(unittest.TestCase):
    def test_default_list(self):
        self.assertEqual(artboard_export.parse_scales("1,2"), [1.0, 2.0])

    def test_spaces_semicolons_and_trailing_x_are_accepted(self):
        self.assertEqual(
            artboard_export.parse_scales(" 1, 2x; 1.5 "),
            [1.0, 2.0, 1.5],
        )

    def test_repeats_collapse(self):
        self.assertEqual(artboard_export.parse_scales("1,2,1"), [1.0, 2.0])

    def test_bad_values_are_rejected(self):
        for text in ("", "   ", "abc", "0", "-2", "1,,x"):
            with self.subTest(scales=text):
                with self.assertRaises(ExportError):
                    artboard_export.parse_scales(text)

    def test_output_names(self):
        self.assertEqual(
            artboard_export.output_name("home-page", 1, "png"), "home-page.png"
        )
        self.assertEqual(
            artboard_export.output_name("home-page", 2, "png"),
            "home-page@2x.png",
        )
        self.assertEqual(
            artboard_export.output_name("home-page", 1.5, "webp"),
            "home-page@1.5x.webp",
        )


class BackgroundTests(unittest.TestCase):
    def test_arguments(self):
        self.assertEqual(
            artboard_export.background_arguments("transparent", "#ff0000", 0.5),
            ("#000000", 0),
        )
        self.assertEqual(
            artboard_export.background_arguments("white", "#ff0000", 0.5),
            ("#ffffff", 255),
        )
        self.assertEqual(
            artboard_export.background_arguments("document", "#ff0000", 1.0),
            ("#ff0000", 255),
        )

    def test_flattening_rules(self):
        self.assertEqual(
            artboard_export.flatten_colour("white", "#ff0000", 1.0, "png"),
            (255, 255, 255),
        )
        self.assertIsNone(
            artboard_export.flatten_colour("transparent", "#ffffff", 0.0, "png")
        )
        self.assertEqual(
            artboard_export.flatten_colour("document", "#ff0000", 1.0, "png"),
            (255, 0, 0),
        )
        self.assertIsNone(
            artboard_export.flatten_colour("document", "#ffffff", 0.0, "png")
        )
        # JPEG cannot carry alpha, so even a transparent page needs paper.
        self.assertEqual(
            artboard_export.flatten_colour("transparent", "#ffffff", 0.0, "jpeg"),
            (255, 255, 255),
        )


class ReadPagesTests(unittest.TestCase):
    def load(self, text):
        return inkex.load_svg(text.encode("utf-8")).getroot()

    def test_14_pages_in_document_order(self):
        svg = self.load(THREE_PAGES)
        self.assertEqual(
            [page.label for page in artboard_export.read_pages(svg)],
            ["Home Page", "Über uns", "A/B"],
        )

    def test_15_views_are_read(self):
        svg = self.load(
            """<svg xmlns="http://www.w3.org/2000/svg"
                    xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
                    width="10" height="10">
                 <defs>
                   <view id="view1" inkscape:label="Front" viewBox="0 0 10 10"/>
                   <view id="view2" inkscape:label="Back" viewBox="0 0 10 10"/>
                 </defs>
               </svg>"""
        )
        self.assertEqual(
            [page.label for page in artboard_export.read_pages(svg)],
            ["Front", "Back"],
        )

    def test_unknown_format_degrades_to_one_page(self):
        svg = self.load(
            '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'
        )
        pages = artboard_export.read_pages(svg)
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0].label, "")

    def test_page_colour_and_opacity(self):
        svg = self.load(
            svg_document(pagecolor="#123456", pageopacity="0.5")
        )
        self.assertEqual(artboard_export.page_background(svg), ("#123456", 0.5))


# --------------------------------------------------------------------------- #
# Whole-extension tests against the real Inkscape CLI
# --------------------------------------------------------------------------- #


class ArtboardExportTests(InxMixin, TestCase):
    effect_class = artboard_export.ArtboardExportExtension
    stderr_protect = False  # the extension reports progress through stderr

    def setUp(self):
        super().setUp()
        self.folder = tempfile.mkdtemp(prefix="artboard-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.out = os.path.join(self.folder, "out")
        os.makedirs(self.out)

    # -- helpers ----------------------------------------------------------- #

    def require_inkscape(self):
        if not inkscape_cli():
            self.skipTest("Inkscape CLI not found next to the interpreter")

    def write_svg(self, text, name="pages.svg"):
        path = os.path.join(self.folder, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def run_export(self, infile, *extra, folder=None):
        args = [
            "--folder=%s" % (folder or self.out),
            "--open-folder=false",
        ]
        args.extend(extra)
        return self.assertEffect(infile, args=args)

    def output(self, name, folder=None):
        return os.path.join(folder or self.out, name)

    def image(self, name, folder=None):
        path = self.output(name, folder)
        self.assertTrue(os.path.isfile(path), "Missing export: %s" % path)
        return Image.open(path)

    # -- inx --------------------------------------------------------------- #

    def test_inx_is_schema_valid(self):
        self.assertInxSchemaValid(
            os.path.join(os.path.dirname(__file__), "artboard_export.inx")
        )

    def test_inx_params_match_the_script(self):
        inx = InxFile(
            os.path.join(os.path.dirname(__file__), "artboard_export.inx")
        )
        declared = {param.name for param in inx.params}
        parser = artboard_export.ArtboardExportExtension().arg_parser
        script = {
            option[2:]
            for action in parser._optionals._actions  # pylint: disable=protected-access
            for option in action.option_strings
            if option.startswith("--")
        }
        internal = {"help", "output", "id", "selected-nodes"}
        self.assertEqual(declared, script - internal)

    # -- naming in a real run ---------------------------------------------- #

    def test_three_pages_export_at_two_scales(self):
        self.require_inkscape()
        infile = self.write_svg(THREE_PAGES)
        self.run_export(
            infile, "--scales=1,2", "--format=png", "--background=transparent"
        )

        expected = {
            "home-page.png": (100, 100),
            "home-page@2x.png": (200, 200),
            "uber-uns.png": (80, 60),
            "uber-uns@2x.png": (160, 120),
            "a-b.png": (40, 40),
            "a-b@2x.png": (80, 80),
        }
        for name, size in expected.items():
            with self.subTest(file=name):
                with self.image(name) as image:
                    self.assertEqual(image.size, size)
        self.assertEqual(sorted(os.listdir(self.out)), sorted(expected))

    def test_blank_label_still_exports_and_does_not_overwrite(self):
        self.require_inkscape()
        infile = self.write_svg(
            svg_document(
                pages="\n".join(
                    [
                        page("Page 2", 0, 0, 100, 100, 1),
                        page("", 0, -120, 60, 40, 2),
                    ]
                ),
                body=(
                    '  <rect x="0" y="0" width="50" height="50" fill="#e4002b"/>\n'
                    '  <rect x="0" y="-120" width="30" height="20" fill="#1b3f8b"/>'
                ),
            )
        )
        with mock.patch.object(
            artboard_export.ArtboardExportExtension, "msg"
        ) as reported:
            self.run_export(
                infile, "--scales=1", "--background=white", "--format=png"
            )

        with self.image("page-2.png") as first:
            self.assertEqual(first.size, (100, 100))
        with self.image("page-2-2.png") as second:
            self.assertEqual(second.size, (60, 40))

        messages = " ".join(str(call) for call in reported.call_args_list)
        self.assertIn("no label", messages)

    # -- backgrounds ------------------------------------------------------- #

    ONE_TRANSPARENT_PAGE = svg_document(
        pages=page("Card", 0, 0, 100, 100, 1),
        body='  <rect x="0" y="0" width="50" height="50" fill="#e4002b"/>',
    )

    def test_transparent_background_keeps_alpha(self):
        self.require_inkscape()
        infile = self.write_svg(self.ONE_TRANSPARENT_PAGE)
        self.run_export(
            infile, "--scales=1", "--background=transparent", "--format=png"
        )
        with self.image("card.png") as image:
            self.assertEqual(image.mode, "RGBA")
            self.assertEqual(image.getpixel((99, 99))[3], 0)

    def test_white_background_has_no_alpha(self):
        self.require_inkscape()
        infile = self.write_svg(self.ONE_TRANSPARENT_PAGE)
        self.run_export(infile, "--scales=1", "--background=white", "--format=png")
        with self.image("card.png") as image:
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.getpixel((99, 99)), (255, 255, 255))

    def test_document_background_uses_the_page_colour(self):
        self.require_inkscape()
        infile = self.write_svg(
            svg_document(
                pages=page("Card", 0, 0, 100, 100, 1),
                body='  <rect x="0" y="0" width="50" height="50" fill="#e4002b"/>',
                pagecolor="#ff0000",
                pageopacity="1.0",
            )
        )
        self.run_export(
            infile, "--scales=1", "--background=document", "--format=png"
        )
        with self.image("card.png") as image:
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.getpixel((99, 99)), (255, 0, 0))

    # -- formats and extras ------------------------------------------------ #

    def test_webp_and_jpeg_are_written(self):
        self.require_inkscape()
        infile = self.write_svg(self.ONE_TRANSPARENT_PAGE)
        for fmt, extension in (("webp", "webp"), ("jpeg", "jpg")):
            with self.subTest(format=fmt):
                folder = os.path.join(self.out, fmt)
                os.makedirs(folder)
                self.run_export(
                    infile,
                    "--scales=1",
                    "--background=transparent",
                    "--format=%s" % fmt,
                    folder=folder,
                )
                with self.image("card.%s" % extension, folder) as image:
                    self.assertEqual(image.size, (100, 100))
                    if fmt == "jpeg":
                        self.assertEqual(image.mode, "RGB")

    def test_contact_sheet_tiles_every_page(self):
        self.require_inkscape()
        infile = self.write_svg(
            svg_document(
                pages="\n".join(
                    [
                        page("One", 0, 0, 100, 100, 1),
                        page("Two", 0, -120, 80, 60, 2),
                    ]
                ),
                body=(
                    '  <rect x="0" y="0" width="50" height="50" fill="#e4002b"/>\n'
                    '  <rect x="0" y="-120" width="40" height="30" fill="#1b3f8b"/>'
                ),
            )
        )
        self.run_export(
            infile,
            "--scales=1",
            "--background=white",
            "--format=png",
            "--contact-sheet=true",
        )
        with self.image(artboard_export.CONTACT_SHEET_NAME) as sheet:
            self.assertEqual(sheet.mode, "RGB")
            # Two 100px-wide cells, margins and gaps make it wider than a page.
            self.assertGreater(sheet.width, 100)
            self.assertGreater(sheet.height, 100)

    # -- failing paths ----------------------------------------------------- #

    def test_bad_scale_aborts_before_rendering(self):
        infile = self.write_svg(self.ONE_TRANSPARENT_PAGE)
        for scales in ("abc", "0", ""):
            with self.subTest(scales=scales):
                with self.assertRaises(SystemExit):
                    self.run_export(infile, "--scales=%s" % scales)
        self.assertEqual(os.listdir(self.out), [])

    def test_unknown_format_is_rejected_by_the_parser(self):
        infile = self.write_svg(self.ONE_TRANSPARENT_PAGE)
        with self.assertRaises(SystemExit):
            self.run_export(infile, "--format=tiff")


if __name__ == "__main__":
    unittest.main()
