#!/usr/bin/env python3
"""Find the text drawn as outlines inside figures (wiring diagrams, flowcharts,
timing charts): OCR every page with macOS Vision (ocr.swift), keep the
Chinese lines that are not real PDF text and not inside a raster image, and
measure the free space around each so render.py can set the longer Russian
there.

Output: <work>/labels.json in the pages.json format, so translate.py puts the
labels into the same translation memory:
    DOC=sv680 python labels.py
    DOC=sv680 python translate.py --pages-json work_sv680/labels.json --tm work_sv680/tm.json
"""
import argparse, json, re, subprocess, sys
from pathlib import Path

import numpy as np
import pymupdf

from profiles import HERE, P, SRC, WORK

DPI = 288
K = DPI / 72                                          # pixels per point
CJK = re.compile(r"[一-鿿]")
OCR_BIN = WORK / "ocr"
CLEAR = 1.5                                           # pt kept free around neighbouring ink
GROW = (120.0, 12.0)                                  # pt a label may grow sideways / up and down


def ocr(png):
    if not OCR_BIN.exists():
        subprocess.run(["swiftc", "-O", str(HERE / "ocr.swift"), "-o", str(OCR_BIN)], check=True)
    out = subprocess.run([str(OCR_BIN), str(png)], check=True, capture_output=True, text=True).stdout
    return [json.loads(l) for l in out.splitlines()]


def covered(a, rects, frac=0.3):
    """Is at least frac of rect a covered by one of rects?"""
    a = pymupdf.Rect(a)
    return any((a & r).get_area() >= frac * a.get_area() for r in rects if (a & r).is_valid and not (a & r).is_empty)


def dilate(m, r):
    """Binary dilation by r pixels (square), separable."""
    out = m.copy()
    for d in range(1, r + 1):
        out[:, d:] |= m[:, :-d]
        out[:, :-d] |= m[:, d:]
    m2 = out.copy()
    for d in range(1, r + 1):
        out[d:, :] |= m2[:-d, :]
        out[:-d, :] |= m2[d:, :]
    return out


def grow(occ, box, page_px):
    """Grow box (pixels) sideways, then up and down, while it stays clear of occ.
    Sideways only the middle band counts: a frame line touching the label's
    top or bottom edge does not stop it."""
    H = occ.shape[0]
    x0, y0, x1, y1 = box
    q = (y1 - y0) // 4
    lx, rx = max(page_px[0], int(box[0] - GROW[0] * K)), min(page_px[2], int(box[2] + GROW[0] * K))
    ty, by = max(0, int(box[1] - GROW[1] * K)), min(H, int(box[3] + GROW[1] * K))
    while x0 - 1 >= lx and not occ[y0 + q:y1 - q, x0 - 1].any():
        x0 -= 1
    while x1 + 1 <= rx and not occ[y0 + q:y1 - q, x1].any():
        x1 += 1
    while y0 - 1 >= ty and not occ[y0 - 1, x0:x1].any():
        y0 -= 1
    while y1 + 1 <= by and not occ[y1, x0:x1].any():
        y1 += 1
    return x0, y0, x1, y1


def page_labels(doc, pno, tmp, fixes, extra=()):
    page = doc[pno]
    pix = page.get_pixmap(dpi=DPI)
    png = tmp / f"page{pno + 1}.png"
    pix.save(png)
    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3]
    text_rects = [pymupdf.Rect(l["bbox"]) for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])]
    image_rects = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
    # a character is one dark filled path; lines and arrows are stroked, icons coloured
    glyphs = [d["rect"] for d in page.get_drawings() if d["type"] == "f" and 0.5 < d["rect"].height < 20
              and d["rect"].width > 0.5 and sum(d.get("fill") or (1, 1, 1)) < 1.2]
    found = []
    cache = png.with_suffix(".json")                  # Vision is slow: reuse its answer
    if not cache.exists():
        cache.write_text(json.dumps(ocr(png), ensure_ascii=False))
    for o in sorted(json.loads(cache.read_text()), key=lambda o: -o["conf"]):
        t = re.sub(r"^[^\w(（]+|[^\w)）+\-%]+$", "", o["text"]).strip()   # arrows read as 〉, |
        for bad, good in fixes.items():
            t = t.replace(bad, good)
        box = pymupdf.Rect(o["box"]) / K
        if not CJK.search(t) or covered(box, text_rects) or covered(box, image_rects):
            continue
        g = [r for r in glyphs if (box + (-1, -1, 1, 1)).contains((r.tl + r.br) / 2)]
        if g:                                         # one row only: a tall OCR box catches the neighbours' glyphs
            mid = float(np.median([(r.y0 + r.y1) / 2 for r in g]))
            hh = float(np.median([r.height for r in g]))
            g = sorted((r for r in g if abs((r.y0 + r.y1) / 2 - mid) < 0.5 * hh), key=lambda r: r.x0)
        m = re.match(r"(No|NO|Yes|YES)\s*(?=[\u4e00-\u9fff])", t)
        if m and len(g) > 1:                          # a flowchart's No/Yes read into the line: leave it printed
            t = t[m.end():]
            gaps = [b.x0 - a.x1 for a, b in zip(g, g[1:])]
            cut = gaps.index(max(gaps)) + 1
            g = g[cut:] if max(gaps) > 0.8 * g[-1].height else g
        k = 0.82                                      # font size / OCR box height
        if g:
            box, k = pymupdf.Rect(g[0]), 1.1          # / glyph ink height
            for r in g[1:]:
                box |= r
        if covered(box, [b for _, b, _ in found], 0.5):
            continue                                  # the same glyphs read twice
        found.append((t, box, k))
    for t, b in extra:                                # what OCR cannot read (a rotated single character)
        found.append((t, pymupdf.Rect(b), 1.1))
    if not found:
        return []
    gray = rgb.mean(axis=2)
    ink = gray < 200
    px = [[int(v * K) for v in b] for _, b, _ in found]
    for x0, y0, x1, y1 in px:                         # the labels themselves get replaced (glyphs overhang the box)
        ink[y0 - int(K):y1 + int(K), x0 - int(K):x1 + int(K)] = False
    occ = dilate(ink, int(CLEAR * K))
    for x0, y0, x1, y1 in px:                         # but each stays reserved for its own text
        occ[y0:y1, x0:x1] = True
    margin = 40 * K
    page_px = (int(margin), 0, int(pix.w - margin), pix.h)
    out = []
    for i, ((t, box, k), b) in enumerate(zip(found, px)):
        occ[b[1]:b[3], b[0]:b[2]] = False
        f = grow(occ, b, page_px)
        occ[b[1]:b[3], b[0]:b[2]] = True
        free = pymupdf.Rect(f) / K
        gl, gr = box.x0 - free.x0, free.x1 - box.x1
        # preferred alignment when several fit equally well (render.py picks the one giving the largest type):
        # centered inside a closed box (flowchart), else keep the original left edge
        align = "center" if max(gl, gr) < 40 and abs(gl - gr) < 0.5 * max(gl, gr) + 3 else "left"
        dark = rgb[b[1]:b[3], b[0]:b[2]][gray[b[1]:b[3], b[0]:b[2]] < 140]
        color = "%02x%02x%02x" % tuple(int(v) for v in np.median(dark, axis=0)) if len(dark) else "000000"
        out.append({"id": f"L{pno + 1}_{i}", "kind": "label", "src": t, "translate": True,
                    "box": [round(v, 2) for v in box], "free": [round(v, 2) for v in free],
                    "align": align, "size": round(k * box.height, 2), "color": color})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", help="1-based pages, e.g. 1,14-27 (default: all)")
    ap.add_argument("--out", default=str(WORK / "labels.json"))
    args = ap.parse_args()
    doc = pymupdf.open(SRC)
    sel = range(len(doc))
    if args.pages:
        sel = [n for part in args.pages.split(",") for n in
               range(int(part.partition("-")[0]) - 1, int(part.partition("-")[2] or part.partition("-")[0]))]
    tmp = WORK / "ocr_pages"
    tmp.mkdir(parents=True, exist_ok=True)
    pages = []
    for pno in sel:
        labels = page_labels(doc, pno, tmp, P.get("ocr_fixes", {}), P.get("extra_labels", {}).get(pno + 1, ()))
        print(f"page {pno + 1}: {len(labels)} labels", file=sys.stderr, flush=True)
        if labels:
            pages.append({"page": pno + 1, "paras": labels})
    Path(args.out).write_text(json.dumps(pages, ensure_ascii=False, indent=1))
    print(f"{sum(len(p['paras']) for p in pages)} labels on {len(pages)} pages -> {args.out}")


if __name__ == "__main__":
    main()
