"""Per-document settings. Pick one with DOC=<name> in the environment
(default: sprinter), e.g. `DOC=mixpre python extract.py`."""
import os
from pathlib import Path

HERE = Path(__file__).parent

PROFILES = {
    "sprinter": dict(
        src="0e681a.pdf", work="work", out="out/Sprinter_2024_RU.pdf", glossary="glossary.tsv",
        title="Mercedes-Benz Sprinter 2024 — Руководство по эксплуатации (перевод)",
        wrapper=list(range(6)),                   # manualslib.com pages at the front
        page_width=493,                           # pages with the measured grid below
        grid={0: (251.0, 244.5, 428.5), 1: (242.0, 236.0, 420.0)},  # parity: mid, left col right, page right
        header_bottom=62.0, page_bottom=607.0,
        clip=(40, 455, 625, 20),                  # drawings outside: crop marks
        runon_dx=(150, 210),                      # x step from one column to the next
        hard_breaks=False,
        fonts={"R": "fonts/RobotoCondensed-Light.ttf", "B": "fonts/RobotoCondensed-Medium.ttf"},
        base=0.92,                                # Roboto's x-height is ~12% larger than DaimlerCS
    ),
    "mixpre": dict(
        src="MixPre-II-User-Guide_01.04.22.pdf", work="work_mixpre", out="out/MixPre_II_RU.pdf",
        glossary="glossary_mixpre.tsv",
        title="Sound Devices MixPre II — Руководство пользователя (перевод)",
        wrapper=[],
        page_width=612,
        grid={0: (310.0, 307.0, 580.0), 1: (310.0, 307.0, 580.0)},
        header_bottom=40.0, page_bottom=762.0, footer_top=764.0,  # footer line sits at y 766
        clip=(0, 612, 792, 0),
        runon_dx=(260, 300),
        bold_fonts=r"Heavy|Demi",
        keep=r"^(Post Office Box|\+1 608|800\.505)",  # postal address block stays as printed
        hard_breaks=True,
        inline_images=True,
        list_numbers=True,                         # "2." set apart from its item: redrawn with the item                        # "Tap [icon] to…": the icon moves with the Russian                          # spec lines and short list items end with a forced break
        fonts={"R": "fonts/FiraSansCondensed-Regular.ttf", "B": "fonts/FiraSansCondensed-SemiBold.ttf"},
        base=1.0,
    ),
    "sv680": dict(                                 # Chinese source
        src="SV680P-INT Рук. пользователя (Gantry)-CN-B00-2.pdf", work="work_sv680",
        out="out/SV680P-INT_Gantry_RU.pdf", glossary="glossary_sv680.tsv",
        title="Inovance SV680P-INT — Синхронизация портала (перевод)",
        wrapper=[],
        page_width=595,
        grid={0: (1000.0, 539.0, 539.0), 1: (1000.0, 539.0, 539.0)},   # one column
        header_bottom=52.0, page_bottom=775.0,     # page number "-500-" sits at y 785
        header_text=True,                          # running header without a page number, right-set on odd pages
        clip=(0, 595, 842, 0),
        runon_dx=(9999, 9999),
        bold_fonts=r"Bold|_75_Semi",
        hard_breaks=True, list_numbers=True,
        max_pitch=2.0,                             # Chinese leading is 1.5-1.7, paragraphs 2.3+ apart
        leading=1.3,                               # Russian is ~1.5x wider: set it tighter than the Chinese
        center_cells=True, center_axis=(110.0, 538.6),  # body column: tables and captions center on it
        ocr_fixes={"动刀线": "动力线", "何服": "伺服", "便能": "使能", "万式设直": "方式设置",   # labels.py: Vision
                   "A注意": "注意", "402=0A4日": "H14.03=0从轴", "H14.01目": "H14.01且", "H14.072": "H14.07?", "H14.073": "H14.07?",  # misreads,
                   "工）": "", "し出": ""},       # checked by eye; "" drops a hallucinated label
        extra_labels={7: [("否", (242.7, 363.4, 249.1, 369.4))]},   # page: (text, glyph box) OCR misses (rotated)
        fonts={"R": "fonts/FiraSansCondensed-Regular.ttf", "B": "fonts/FiraSansCondensed-SemiBold.ttf"},
        base=1.0,
    ),
}

DOC = os.environ.get("DOC", "sprinter")
P = PROFILES[DOC]
SRC = HERE / P["src"]
WORK = HERE / P["work"]
