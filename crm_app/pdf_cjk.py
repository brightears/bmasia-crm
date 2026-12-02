"""Chinese and Japanese text in ReportLab PDFs: a per-run font fallback.

DejaVu Sans, the body font of every BMAsia PDF, has no Han or kana glyphs, so a
Chinese legal name or address printed as empty boxes while the text layer kept
the right characters (Theo defect sd-01473444eb702255). This module keeps
DejaVu as the base font and switches only runs of CJK characters to Noto Sans
SC (SIL OFL 1.1), with the bold DejaVu face mapped to Noto Sans SC Bold. A
paragraph without CJK characters is not touched, so its PDF does not change.

It works the same way as the Thai fallback in ``pdf_thai`` and runs after it,
on the parsed paragraph fragments, so it applies to every value however it was
escaped or tagged, and line wrapping measures each run with its own font.
Han, kana and CJK punctuation need no shaping, so the characters are drawn one
glyph each, in stored order, and the text layer still holds the stored string.

Coverage: Simplified and Traditional Chinese characters (Traditional ones in
their Simplified-Chinese glyph style), Japanese kana and CJK punctuation.
Hangul is not in the font and still prints as boxes.

The font files are static Regular (400) and Bold (700) instances of Google's
variable ``NotoSansSC[wght].ttf`` (github.com/google/fonts, ofl/notosanssc),
made with ``fonttools varLib.instancer``; see crm_app/fonts/README.md.
"""

from __future__ import annotations

import os
import re

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont


CJK_FONT = "NotoSansSC"
CJK_BOLD_FONT = "NotoSansSC-Bold"

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
CJK_FONT_FILES = {
    CJK_FONT: os.path.join(FONT_DIR, "NotoSansSC-Regular.ttf"),
    CJK_BOLD_FONT: os.path.join(FONT_DIR, "NotoSansSC-Bold.ttf"),
}

# CJK radicals, punctuation, kana, bopomofo, strokes, enclosed and compatibility
# forms, Han (extension A, unified, compatibility, supplementary planes),
# vertical and small form variants, and full/half-width forms.
_CJK_CHARS = (
    "⺀-⿟　-〿぀-ヿ㄀-ㄯ㆐-ㇿ"
    "㈀-㏿㐀-䶿一-鿿豈-﫿︐-︟"
    "︰-﹏＀-￯\U00020000-\U0003134F"
)
# A run continues across ordinary and no-break spaces between CJK characters,
# so a space inside a Chinese address uses the CJK font's spacing.
CJK_RUN = re.compile(f"[{_CJK_CHARS}]+(?:[  ]+[{_CJK_CHARS}]+)*")
_CJK_CHAR = re.compile(f"[{_CJK_CHARS}]")


def ensure_cjk_fonts():
    """Register Noto Sans SC Regular and Bold from the repository, or fail loudly.

    A missing font file must stop the render (and the deploy check) rather
    than let Chinese text print as boxes again.
    """
    missing = [path for path in CJK_FONT_FILES.values() if not os.path.isfile(path)]
    if missing:
        raise RuntimeError(
            "CJK PDF font file missing: " + ", ".join(missing)
            + ". Noto Sans SC Regular and Bold must ship in crm_app/fonts/."
        )
    for font_name, path in CJK_FONT_FILES.items():
        try:
            pdfmetrics.getFont(font_name)
        except KeyError:
            pdfmetrics.registerFont(TTFont(font_name, path))


def check_cjk_fonts(app_configs=None, **kwargs):
    """Django system check: the CJK font files ship with the code.

    Runs with ``manage.py migrate --check`` in start.sh, like the Thai check,
    so a deploy without the fonts stops before Gunicorn starts.
    """
    from django.core.checks import Error

    stopped = (" The deploy stops here; the 'pending migrations' message start.sh"
               " prints after this is a consequence of this check.")
    errors = []
    for font_name, path in CJK_FONT_FILES.items():
        if not os.path.isfile(path):
            errors.append(Error(
                f"CJK PDF font file is missing: {path}",
                hint="Add Noto Sans SC Regular and Bold (SIL OFL 1.1) to crm_app/fonts/." + stopped,
                id="crm_app.E111",
            ))
            continue
        try:
            face = TTFont(f"{font_name}-check", path).face
        except Exception as exc:
            errors.append(Error(f"CJK PDF font file cannot be read: {path} ({exc})",
                                hint=stopped.strip(), id="crm_app.E112"))
            continue
        # 中 (Han), あ (kana), 、 (CJK punctuation).
        if any(code not in face.charToGlyph for code in (0x4E2D, 0x3042, 0x3001)):
            errors.append(Error(f"CJK PDF font file has no Chinese/Japanese glyphs: {path}",
                                hint=stopped.strip(), id="crm_app.E113"))
    return errors


def _is_cjk_font(font_name):
    return str(font_name) in CJK_FONT_FILES


def _cjk_face_for(font_name):
    return CJK_BOLD_FONT if "bold" in str(font_name).lower() else CJK_FONT


def cjk_fragments(frags):
    """Return paragraph fragments with every CJK run in Noto Sans SC."""
    if not any(_CJK_CHAR.search(getattr(frag, "text", "") or "") for frag in frags):
        return frags
    ensure_cjk_fonts()
    result = []
    for frag in frags:
        text = getattr(frag, "text", "") or ""
        if (
            not _CJK_CHAR.search(text)
            or getattr(frag, "cbDefn", None) is not None
            or _is_cjk_font(frag.fontName)
        ):
            result.append(frag)
            continue
        cjk_face = _cjk_face_for(frag.fontName)
        position = 0
        for match in CJK_RUN.finditer(text):
            if match.start() > position:
                result.append(frag.clone(text=text[position:match.start()]))
            result.append(frag.clone(text=match.group(0), fontName=cjk_face))
            position = match.end()
        if position < len(text):
            result.append(frag.clone(text=text[position:]))
    return result
