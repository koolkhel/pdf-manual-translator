# Notes for coding agents

Read `README.md` first for what the pipeline does. This file covers what you
need to change the code without breaking a document that already works.

## Layout

- Flat scripts, no package. Every script imports its settings from
  `profiles.py`. The document is chosen with the `DOC` environment variable
  (default `sprinter`), and each profile has its own work folder (`work/`,
  `work_mixpre/`, `work_sv680/`).
- Order: `extract.py` → (`labels.py`) → `translate.py` → `qa.py` → `render.py`.
  The scripts pass data to each other only through files in the work folder:
  - `pages.json`: one entry per page; `paras` holds paragraphs with `id`
    (`<page>_<n>`), `kind`, `src`, `translate`, and their geometry. They are
    built near the end of `extract.py` (`result.append({...})`).
  - `labels.json`: the same format, for figure labels found by OCR.
  - `tm.json`: the translation memory, a flat `{source: translation}` map.
  - `symfonts/`: the PDF's icon fonts with a character map added.
- A paragraph that runs on across a column or page has a `joint`, and the
  joint text is translated as a whole (`seg_src()` in `translate.py`).

## The markup contract

The source strings carry markup that has to survive translation:

- `⟦n⟧`: an inline icon, which `render.py` draws again from `symfonts/`.
- `<b>…</b>`: bold text.
- `<c>…</c>`: text exactly as a device's display shows it. Only the Sprinter
  prompt uses it.

Markup is defined in three places that must agree: the prompts in `SYSTEMS`
(`translate.py`), `check()` (`translate.py`), and `TOKEN` (`render.py`).
Change all three together. `qa.py` reuses `check()`.

## Translation memory

- `tm.json` is the only record of translations, and some of its entries were
  corrected by hand. `translate.py --redo` and `qa.py --drop` throw entries
  away, so don't run them without asking.
- `translate.py` saves after every batch and only translates sources that
  are missing, so an interrupted run can simply be started again.
- To change one translation, edit its entry in `tm.json` and run `render.py`
  again. Don't retranslate the whole document.

## Checking a change

There is no test suite. Check a change like this:

```bash
python -m py_compile *.py
DOC=<profile> python extract.py --pages 3,10 --out /tmp/pages.json
DOC=<profile> python render.py --pilot --pages-json /tmp/pages.json --out /tmp/pilot.pdf
```

Then look at the pilot pages: render them to PNG with PyMuPDF and view them.
`render.py` prints `scaled (…)` for every block it had to shrink and reports
overflows. Compare those messages before and after your change on the same
pages, for every profile your change can reach.

## The LLM server

- `translate.py` and `glossary_build.py` need an OpenAI-compatible server,
  by default `http://localhost:1234` with a model named `qwen-tr`. A local
  model of that size takes most of the machine's memory.
- A full document takes from tens of minutes to hours. Don't start a full
  run, or load or unload a model, unless the user asks you to.

## Adding a document

1. Copy the profile of the most similar manual in `profiles.py`: an English
   one, or `sv680` for a Chinese source.
2. Measure the geometry from the PDF itself with PyMuPDF
   (`page.get_text("dict")`): the column grid, where the running header and
   footer sit, the bottom of the text area, and the fonts used for bold
   text. Don't guess these values.
3. Add a prompt to `SYSTEMS` in `translate.py` and a glossary file.
4. Get a few representative pages right with `--pages` and `--pilot`
   before running the whole document.
5. For a Chinese source, review the unique OCR strings from `labels.py` by
   eye and put the misreads into `ocr_fixes`.

## Don't commit

- Source PDFs, `work*/` or `out/`. The manuals are copyrighted, and so is
  everything made from them. `.gitignore` already excludes these.
- Text from a manual in code, comments or test data. If a test needs
  sample text, write your own.
- New dependencies, when the standard library or `requirements.txt` already
  covers the need.
