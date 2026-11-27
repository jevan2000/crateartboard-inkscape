# Artboard Export for Inkscape

**Export every page in one go, named from its label.** Illustrator's *Export for
Screens* habit — artboard names become filenames — wrapped into one Inkscape menu
item, with scales, formats and an optional contact sheet.

![Three labelled pages become six named files](screenshots/pages-to-files.png)

![License](https://img.shields.io/badge/license-GPL--3.0-blue)
![Inkscape](https://img.shields.io/badge/Inkscape-1.4%2B-black)
![Python](https://img.shields.io/badge/Python-3.12-3776AB)

---

## Why

Inkscape 1.4 has pages, and pages have labels, but its command line gives you no
usable `%n`/`%p` filename tokens: `--export-filename` writes them literally. Batch
exporting a brand sheet therefore means hand-writing one `--export-page=N` call per
page per scale, and a `.bat` file that breaks on spaces in paths.

This extension reads the labels from the open document and does that work:

- one file per page, per scale: `home-page.png`, `home-page@2x.png`;
- labels are slugified, never guessed from object IDs;
- blank or duplicate labels fall back to `page-N` and are reported, so no page can
  overwrite another;
- PNG, WebP or JPEG; transparent, white or document page background;
- optional `contact-sheet.png` tiling every page at 1x with its label.

## Name your pages

The label in the Pages tool is the filename. Inkscape shows it above the page and in
the page selector at the bottom of the window.

![Three labelled pages open in Inkscape](screenshots/ui-pages.png)

*`sample/brand-sheet.svg`: three pages labelled “Home Page”, “Über uns” and “A/B Test”.*

## Run it

**Extensions → Export → Artboard Export.**

![The Artboard Export dialog](screenshots/ui-dialog.png)

| Field | Default | Meaning |
|---|---|---|
| Output folder | document folder | Created if it does not exist |
| Format | PNG | PNG, WebP or JPEG |
| Scales | `1,2` | Comma-separated pixel scales; `2` means 2× width and height |
| Background | Document page colour | `document`, `transparent` or `white` |
| Quality | 90 | WebP and JPEG only |
| Contact sheet | off | Also writes `contact-sheet.png` |
| Show folder | on | Opens the output folder when finished |

Every requested file is written in one run. Existing files are overwritten; that is
what a re-export means.

## What comes out

The extension writes the pages and, if asked, one contact sheet built from the same
renders:

![Contact sheet with every page labelled](screenshots/contact-sheet.png)

### Naming rules

- Lowercase. Accents are transliterated first (`Über uns` → `uber-uns`,
  `Straße` → `strasse`), then everything outside `[a-z0-9]` becomes a dash.
  `A/B Test` → `a-b-test`.
- Repeated dashes collapse; leading and trailing dashes are stripped.
- `@1x` is omitted; other scales get `@2x`, `@1.5x`, and so on.
- A page with no usable label, or one that repeats an earlier label, falls back to
  `page-N` (N = page number), then `page-N-2` if needed. Each fallback is reported
  in the extension message log.

### Backgrounds and formats

- **Document** uses `pagecolor` and `inkscape:pageopacity` from the file. An opaque
  page colour produces a file with no alpha channel.
- **White** is fully opaque white.
- **Transparent** keeps alpha.
- **JPEG** cannot store alpha, so a transparent page is flattened onto white (or the
  opaque document colour).

Inkscape 1.4's command line exports PNG only from that list, so WebP and JPEG are
rendered as PNG and converted through Pillow.

## Install

```powershell
.\install.ps1
# or for a stock install:
.\install.ps1 -InkscapeRoot "C:\Program Files\Inkscape"
```

Restart Inkscape (extensions are scanned only at startup). The install copies
`artboard_export.inx`, `artboard_export.py` and the test file; no shipped Inkscape
file is touched.

## How it works

1. Read page labels from the open document. Inkscape 1.4 stores them as
   `inkscape:page` children of `sodipodi:namedview`; the 1.5 `svg:view` format is
   read too. Anything unrecognised degrades to a single unnamed page.
2. Serialise the in-memory document to a temporary SVG beside the original, so
   relative links to placed images keep working.
3. Render each page with
   `inkscape --export-page=N --export-area-page --export-dpi=96×scale`, then
   composite and convert with Pillow.
4. Remove the temporary file and report what was written.

CLI facts this relies on, all verified on Inkscape 1.4.4:

- `--export-filename` does **not** expand `%p`/`%n`; it writes them literally.
- `--export-page=all` (and `--export-page=1`) silently write nothing on a
  single-page document, so the flag is omitted for one page.
- `--export-page` is 1-based.
- `--export-type` has no WebP or JPEG.
- PNG export is always RGBA, even for an opaque background; opaque output is
  flattened in Pillow.

## Tests

`inkex.tester` ships with Inkscape; the suite uses the bundled Python and drives the
real CLI for the export tests.

```powershell
cd M:\creative-workspace\inkscape-artboard-export
$env:PYTHONPATH = "M:\InkScape\share\inkscape\extensions"
M:\InkScape\bin\python.exe -m unittest discover -s . -p "test_*.py"
```

30 tests: slugify cases, duplicate/blank labels, a three-page export at 1× and 2×,
transparent alpha vs opaque white, document page colour, WebP/JPEG conversion, the
contact sheet, scale validation, the `.inx` schema, and that every `.inx` parameter
exists in the argument parser.

The README figures are generated from the real extension output:

```powershell
M:\InkScape\bin\python.exe tools\make_visuals.py
```

It re-exports `sample/brand-sheet.svg`, then composes
`screenshots/pages-to-files.png` and copies the real `contact-sheet.png`. The two UI
screenshots are captured from the running app and are not generated.

## Requirements

- Inkscape 1.4 or newer (verified on 1.4.4, portable install).
- Pillow, which ships with Inkscape's bundled Python (verified 12.0.0).

## Limits

- One Inkscape process per page per scale. A 16-page sheet at 1× and 2× is 32
  renders: slower than a native batch exporter, but predictable.
- Output is pixels. For print/CMYK use the companion
  [CMYK & Spot Colours](https://github.com/jevan2000/CrateCMYK-inkscape) extension.
- Page margins and bleed are ignored; the export area is the page itself.
- The 1.5 `svg:view` path is read-only best effort and has not been exercised on a
  native 1.5 install.

## Sample

`sample/brand-sheet.svg` is the three-page demo used above. It is a normal Inkscape
document: open it, and every page label and rectangle is editable.
