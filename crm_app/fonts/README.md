# PDF fonts

DejaVu Sans is the body font of every BMAsia PDF. It has no Thai, Chinese or
Japanese glyphs, so those runs switch to the fonts below (see
`crm_app/pdf_thai.py` and `crm_app/pdf_cjk.py`). A Django system check stops
the deploy if a file is missing.

| File | Used for | Source | Licence |
|---|---|---|---|
| `Sarabun-Regular.ttf`, `Sarabun-Bold.ttf` | Thai | github.com/cadsondemak/Sarabun | `OFL.txt` (SIL OFL 1.1) |
| `NotoSansSC-Regular.ttf`, `NotoSansSC-Bold.ttf` | Chinese (Simplified and Traditional), Japanese kana, CJK punctuation | github.com/google/fonts `ofl/notosanssc/NotoSansSC[wght].ttf` | `OFL-NotoSansSC.txt` (SIL OFL 1.1) |

The Noto Sans SC files are static instances of Google's variable font, made on
2 Dec 2026 with fonttools 4.x (ReportLab 4.0.7 reads only the default instance
of a variable font, which for this font is Thin):

```
fonttools varLib.instancer 'NotoSansSC[wght].ttf' wght=400 -o NotoSansSC-Regular.ttf --update-name-table
fonttools varLib.instancer 'NotoSansSC[wght].ttf' wght=700 -o NotoSansSC-Bold.ttf --update-name-table
```

SHA-256 of the source `NotoSansSC[wght].ttf`:
`a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da`.

PDFs embed only the glyphs they use, so a document's size grows only by the
characters it prints, and a document without CJK text embeds no CJK font.
