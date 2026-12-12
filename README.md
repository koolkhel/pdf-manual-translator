# pdf-manual-translator

Translates a technical manual PDF in place. The original text is taken out
and the translation is set in its place. Pictures, vector art and inline icons
stay where they were. The translation itself comes from a local LLM, reached
through any OpenAI-compatible chat API (LM Studio, llama.cpp server, vLLM, …).

It has been used on three manuals, all into Russian:

| Profile    | Manual                                                      | Source  |
|------------|-------------------------------------------------------------|---------|
| `sprinter` | Mercedes-Benz Sprinter 2024 (US) Operator's Manual          | English |
| `mixpre`   | Sound Devices MixPre II Series User Guide                   | English |
| `sv680`    | Inovance SV680P-INT user guide, gantry synchronization chapter | Chinese |

The source PDFs and their translations are **not** included: the manuals are
copyrighted by their publishers. Get the PDF yourself and put it next to the
scripts under the file name its profile in `profiles.py` expects.

## How it works

1. **`extract.py`** reads the PDF with PyMuPDF and writes `<work>/pages.json`:
   every page's paragraphs with their position and the space they may grow
   into. Icons drawn with symbol fonts become `⟦1⟧`-style placeholders, bold
   text becomes `<b>…</b>`. The embedded icon fonts are saved with a usable
   character map into `<work>/symfonts/`, so the icons can be drawn again
   after the text reflows.
2. **`glossary_build.py`** (optional) collects frequent technical terms and
   has the model propose translations. You review them and copy the good
   ones into the profile's glossary (`English<TAB>Russian` per line).
3. **`translate.py`** sends consecutive paragraphs in batches, with the
   glossary entries that occur in the batch and the page's running header as
   context. Each answer is checked: placeholders and tags must survive, no
   source-script text may be left. Failed segments are retried one at a time.
   The result is a translation memory `<work>/tm.json`. Identical paragraphs
   are translated once, and a rerun only translates what is missing.
4. **`qa.py`** flags suspicious entries in the memory: missing, too short or
   too long, untranslated words. `--drop` removes them so that the next
   `translate.py` run redoes them.
5. **`render.py`** removes the source text and sets the translation with its
   own line breaker and hyphenation. When a block would run into the next
   one, it shrinks that block uniformly. Output goes to `out/`.
6. **`labels.py`** (Chinese source, macOS only) finds text that figures draw
   as vector outlines rather than real text, using Apple Vision OCR
   (`ocr.swift`). It writes `<work>/labels.json`, which is translated like
   the pages and set by `render.py`.

## Running it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
source .venv/bin/activate

# Start an OpenAI-compatible server and load a model under the name qwen-tr,
# for example with LM Studio's CLI:
lms server start
lms load <model> -c 32768 --parallel 4 --identifier qwen-tr

export DOC=mixpre                 # which profile in profiles.py
python extract.py                 # --pages 20,44,228-230 to try a few pages
python translate.py               # --url, --model, --parallel, --think
python qa.py                      # --drop to retranslate flagged entries
python render.py                  # --pilot: each original page next to its translation
```

For the Chinese `sv680` profile, run `labels.py` first and translate both
files in smaller batches (Chinese comes back about three times longer):

```bash
export DOC=sv680
python extract.py
python labels.py
python translate.py --chars 1000
python translate.py --chars 1000 --pages-json work_sv680/labels.json
python render.py
```

The runs so far used a Qwen3 mixture-of-experts model in LM Studio with
thinking off (the default; `--think` turns it on), at about 1.2 segments a
second with four requests in parallel.

## Limits

This is a working toolkit, not a polished product. To translate a new manual:

- **Each document is measured by hand.** A profile in `profiles.py` holds the
  page's column grid, header and footer positions, text area, fonts and a
  size factor that matches the original x-height. Start from the profile of
  the most similar manual and check the result with `--pilot`.
- **Each document has its own prompt** in `SYSTEMS` in `translate.py`.
- **The target language is Russian throughout:** the prompts, hyphenation
  (`pyphen` `ru_RU`), and the Cyrillic checks in `translate.check()` and
  `qa.py`.
- **Some font names in `extract.py`** (`SYMFONT`, `CORPO`, `MARKER_FONTS`)
  are those of the Mercedes-Benz manual.
- **OCR of figure labels is macOS only** (Apple Vision), and its output needs
  a look by eye: known misreads are fixed in the profile's `ocr_fixes`.
- **No API key is sent**, so the server must accept requests without one.

## Licence

The code and the glossaries are under the MIT licence (`LICENSE`).

The bundled fonts keep their own licences:

- Fira Sans Condensed, © The Mozilla Foundation and Telefonica S.A., SIL Open
  Font License 1.1 (`fonts/OFL-FiraSansCondensed.txt`).
- Roboto Condensed, © Google Inc., Apache License 2.0
  (`fonts/LICENSE-Apache-2.0-RobotoCondensed.txt`).

Mercedes-Benz, Sprinter, Sound Devices, MixPre and Inovance are trademarks of
their owners. This project is not affiliated with or endorsed by them.
