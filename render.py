#!/usr/bin/env python3
"""Write the Russian text back into the PDF.

For every page in work/pages.json: remove the English text of translated
paragraphs (text only — images and vector art stay), then lay the Russian
out in the same place with our own line breaker (Roboto Condensed + the
original icon fonts), shrinking a flow group uniformly when it would run
past the next obstacle.
"""
import argparse, json, re, sys
from pathlib import Path

import pymupdf
import pyphen

from translate import seg_src

from profiles import HERE, P, SRC, WORK

FONT_FILES = {k: HERE / v for k, v in P["fonts"].items()}
PUA = 0xE000
BASE = P["base"]                                      # point-size factor that matches the original x-height
LEADING = P.get("leading")                            # Russian line pitch / size, when not the original pitch
SCALES = [1.0, 0.96, 0.92, 0.88, 0.84, 0.8, 0.76, 0.72, 0.68, 0.64]
HYPH = pyphen.Pyphen(lang="ru_RU")
TOKEN = re.compile(r"(</?[bc]>|⟦\d+⟧)")
UI_COLOR = "0076a3"                                   # display texts, as in the original


def rgb(hexstr):
    v = int(hexstr or "231f20", 16)
    return ((v >> 16) / 255, ((v >> 8) & 255) / 255, (v & 255) / 255)


class Fonts:
    def __init__(self):
        self.font = {k: pymupdf.Font(fontfile=str(v)) for k, v in FONT_FILES.items()}
        self.sym = {}

    def symfont(self, name):
        if name not in self.sym:
            self.sym[name] = pymupdf.Font(fontfile=str(WORK / "symfonts" / f"{name}.ttf"))
        return self.sym[name]

    def width(self, atom, size):
        if atom["kind"] == "sym":
            return self.symfont(atom["font"]).text_length(chr(PUA + atom["gid"]), atom["size"] * size)
        return self.font[atom["style"]].text_length(atom["text"], size)


# --------------------------------------------------------------------------
# text -> boxes (unbreakable units) separated by spaces

def boxes_from(ru, syms):
    """Split a translated string into unbreakable boxes. A box is a run of
    atoms (words, icons) with no space between them; lines break only
    between boxes (or inside a box by hyphenation)."""
    ru = re.sub(r"\b(стр\.|рис\.|п\.|№) (?=\d)", "\\1\u00a0", ru)
    ru = re.sub(r"(\d) (?=(кг|кПа|бар|км/ч|мм|см|м|л|°C|°F|фунт\.|дюйм\.|psi|Нм|В|А|Вт|%|Гц|кГц|дБ\w*|мА|мВт|Ом|мс|ГБ|бит)(?![А-Яа-яA-Za-z]))",
                "\\1\u00a0", ru)
    ru = re.sub(r" ([—–]) ", " \\1\u00a0", ru)          # a dash never starts a line
    bold, ui, boxes, cur, pending = False, False, [], None, False

    def add(atom):
        nonlocal cur, pending
        if cur is None:
            cur = {"atoms": [], "space": pending and bool(boxes)}
            pending = False
        cur["atoms"].append(atom)

    def brk():
        nonlocal cur, pending
        if cur is not None:
            boxes.append(cur)
            cur = None
        pending = True

    for tok in TOKEN.split(ru):
        if not tok:
            continue
        if tok in ("<b>", "</b>"):
            bold = tok == "<b>"
            continue
        if tok in ("<c>", "</c>"):
            ui = tok == "<c>"
            continue
        m = re.fullmatch(r"⟦(\d+)⟧", tok)
        if m and "img" in syms[int(m.group(1)) - 1]:
            s = syms[int(m.group(1)) - 1]
            add({"kind": "img", "xref": s["img"], "w": s["w"], "h": s["h"], "dy": s["dy"]})
            continue
        if m:
            s = syms[int(m.group(1)) - 1]
            add({"kind": "sym", "font": s["font"], "gid": s["gid"], "size": s["size"],
                 "color": s["color"], "dy": s.get("dy", 0)})
            continue
        for part in re.split(r"( +)", tok):
            if part.startswith(" "):
                brk()
            elif part:
                add({"kind": "text", "text": part, "style": "B" if bold else "R",
                     **({"color": UI_COLOR} if ui else {})})
    if cur is not None:
        boxes.append(cur)
    return boxes


# --------------------------------------------------------------------------
# line breaking

def atom_w(F, a, size, sym_scale):
    if a["kind"] == "img":
        return a["w"] * sym_scale
    if a["kind"] == "sym":
        return F.symfont(a["font"]).text_length(chr(PUA + a["gid"]), a["size"] * sym_scale)
    return F.font[a["style"]].text_length(a["text"], size)


def box_w(F, box, size, sym_scale):
    return sum(atom_w(F, a, size, sym_scale) for a in box["atoms"])


def split_box(F, box, size, sym_scale, avail):
    """Try to hyphenate a single-word box so the head fits in avail.
    Returns (head_box, tail_box) or None."""
    atoms = box["atoms"]
    if len(atoms) != 1 or atoms[0]["kind"] != "text":
        # hyphenate the last text atom only if everything before it fits
        return None
    a = atoms[0]
    word = a["text"]
    font = F.font[a["style"]]
    core = re.match(r"^([«(\"]*)(.*?)([».,;:!?)\"]*)$", word)
    pre, mid, post = core.groups()
    if len(mid) < 5 or not re.search(r"[А-Яа-яЁё]{5,}", mid):
        return None
    best = None
    for pos in HYPH.positions(mid):
        if pos < 2 or len(mid) - pos < 2:
            continue
        head = pre + mid[:pos] + "-"
        if font.text_length(head, size) <= avail:
            best = pos
    if best is None:
        return None
    h = dict(a, text=pre + mid[:best] + "-")
    t = dict(a, text=mid[best:] + post)
    return {"atoms": [h], "space": box["space"]}, {"atoms": [t], "space": False}


def force_split(F, box, size, sym_scale, avail):
    """Break an over-long unbreakable box (codes) at a character."""
    atoms = box["atoms"]
    if len(atoms) != 1 or atoms[0]["kind"] != "text":
        return None
    a = atoms[0]
    font = F.font[a["style"]]
    for i in range(len(a["text"]) - 1, 0, -1):
        if font.text_length(a["text"][:i], size) <= avail:
            return ({"atoms": [dict(a, text=a["text"][:i])], "space": box["space"]},
                    {"atoms": [dict(a, text=a["text"][i:])], "space": False})
    return None


def break_lines(F, boxes, size, sym_scale, w_first, w_cont):
    lines, cur, x = [], [], 0.0
    space_w = F.font["R"].text_length(" ", size)
    queue = list(boxes)
    while queue:
        box = queue.pop(0)
        width = w_first if not lines else w_cont
        bw = box_w(F, box, size, sym_scale)
        gap = space_w if (cur and box["space"]) else 0.0
        if x + gap + bw <= width + 0.01:
            cur.append((box, gap))
            x += gap + bw
            continue
        avail = width - x - gap
        sp = split_box(F, box, size, sym_scale, avail) if avail > 3 * space_w else None
        if sp:
            head, tail = sp
            cur.append((head, gap))
            lines.append(cur)
            cur, x = [], 0.0
            queue.insert(0, tail)
            continue
        if cur:
            lines.append(cur)
            cur, x = [], 0.0
            queue.insert(0, dict(box, space=False))
            continue
        # box alone does not fit on an empty line
        sp = split_box(F, box, size, sym_scale, width) or force_split(F, box, size, sym_scale, width)
        if sp:
            head, tail = sp
            lines.append([(head, 0.0)])
            queue.insert(0, tail)
        else:
            lines.append([(box, 0.0)])                # overflow, but place it
    if cur:
        lines.append(cur)
    return lines


# --------------------------------------------------------------------------
# group layout

def para_pitch(p):
    b = p["baselines"]
    if len(b) > 1:
        return min(b[i + 1] - b[i] for i in range(len(b) - 1))
    return round(p["size"] * 9.5 / 8.5, 2)


def layout_group(F, members, s, gapf=1.0):
    """Lay out a flow group at scale s; gapf scales the extra space between
    paragraphs. Returns (placed, fits, overflow)."""
    placed, prev = [], None
    for p in members:
        size = p["size"] * BASE * s
        pitch = (LEADING * p["size"] if LEADING else para_pitch(p)) * s
        if p.get("align") == "right":
            w_first = w_cont = p["lines"][0][2] - 60.0
        elif p.get("num"):
            stop = p["num"]["x1"] - num_width(F, p["num"], size) - 10
            w_first, w_cont = stop - p["x_text"], stop - p["x_cont"]
        else:
            w_first = p["xlimit"] - p["x_text"]
            w_cont = p["xlimit"] - p["x_cont"]
        lines = break_lines(F, p["boxes"], size, s, w_first, w_cont)
        if prev is None:
            b0 = p["baselines"][0]
            if "cell_top" in p and len(members) == 1 and len(lines) > len(p["baselines"]):
                # a table cell grows both ways: center the lines between its rules
                h = (len(lines) - 1) * pitch + 0.95 * size
                b0 = p["cell_top"] + (p["ylimit"] + 1 - p["cell_top"] - h) / 2 + 0.75 * size
        else:
            pp, plast = prev
            gap = p["baselines"][0] - pp["baselines"][-1]
            extra = max(gap - para_pitch(p), 0.0)
            b0 = plast + (gap - extra * (1.0 - gapf)) * s
        last = b0 + pitch * (len(lines) - 1)
        placed.append((p, lines, b0, pitch, size))
        prev = (p, last)
    # the last baseline may go as low as the original one, or as low as the
    # obstacle minus a descender
    last_orig = max(p["baselines"][-1] for p in members)
    limit = max(last_orig, members[0]["ylimit"] - 0.22 * members[-1]["size"])
    return placed, prev[1] <= limit + 0.3, prev[1] - limit


def num_width(F, num, size):
    return F.font["B" if num["bold"] else "R"].text_length(num["text"], size)


def ensure_font(shape, fname, used_fonts):
    if fname not in used_fonts:
        shape.page.insert_font(fontname="RU" + fname, fontfile=str(FONT_FILES[fname]))
        used_fonts.add(fname)


def draw_leader(shape, F, p, x_end, y, size, used_fonts):
    """Dots from the end of the entry to its page number, number flush right."""
    num = p["num"]
    nw = num_width(F, num, size)
    right = num["x1"]
    dot_w = F.font["R"].text_length(".", size)
    n = int((right - nw - 3 - (x_end + 3)) / dot_w)
    ensure_font(shape, "R", used_fonts)
    if n > 0:
        shape.insert_text((right - nw - 3 - n * dot_w, y), "." * n, fontname="RUR", fontsize=size,
                         color=rgb(p["color"]))
    fname = "B" if num["bold"] else "R"
    ensure_font(shape, fname, used_fonts)
    shape.insert_text((right - nw, y), num["text"], fontname="RU" + fname, fontsize=size,
                     color=rgb(num["color"]))


def draw_group(shape, F, placed, s, used_fonts):
    for p, lines, b0, pitch, size in placed:
        color = rgb(p["color"])
        if p["marker"] and p["marker"].get("t") in ("●", "■"):    # no such glyphs in our fonts: draw them
            m = p["marker"]
            x0, y0, x1, y1 = m["bbox"]
            cx, cy, r = (x0 + x1) / 2, b0 + ((y0 + y1) / 2 - p["baselines"][0]) * s, 0.3 * m["size"]
            if m["t"] == "●":
                shape.draw_circle((cx, cy), r)
            else:
                shape.draw_rect(pymupdf.Rect(cx - r, cy - r, cx + r, cy + r))
            shape.finish(color=None, fill=rgb(m["color"]))
        elif p["marker"] and "t" in p["marker"]:
            m = p["marker"]
            ensure_font(shape, "R", used_fonts)
            shape.insert_text((m["x"], b0), m["t"], fontname="RUR", fontsize=size, color=rgb(m["color"]))
        elif p["marker"]:
            m = p["marker"]
            draw_sym(shape, F, m, m["x"], b0 + m.get("dy", 0) * s, 1.0, used_fonts)  # markers keep their size
        for li, line in enumerate(lines):
            y = b0 + li * pitch
            if p.get("align") == "right":
                w = sum(g + box_w(F, b, size, s) for b, g in line)
                x = p["lines"][0][2] - w
            elif p.get("align") == "center":
                w = sum(g + box_w(F, b, size, s) for b, g in line)
                x = p["x_text"] + (p["xlimit"] - p["x_text"] - w) / 2
            else:
                x = p["x_text"] if li == 0 else p["x_cont"]
            for box, gap in line:
                x += gap
                for a in box["atoms"]:
                    if a["kind"] == "img":
                        yb = y + a["dy"] * s
                        shape.page.insert_image(pymupdf.Rect(x, yb - a["h"] * s, x + a["w"] * s, yb), xref=a["xref"])
                        x += a["w"] * s
                    elif a["kind"] == "sym":
                        x += draw_sym(shape, F, a, x, y + a.get("dy", 0) * s, s, used_fonts)
                    else:
                        fname = a["style"]
                        ensure_font(shape, fname, used_fonts)
                        shape.insert_text((x, y), a["text"], fontname="RU" + fname,
                                          fontsize=size, color=rgb(a["color"]) if "color" in a else color)
                        x += F.font[fname].text_length(a["text"], size)
            if p.get("num") and li == len(lines) - 1:
                draw_leader(shape, F, p, x, y, size, used_fonts)


def draw_sym(shape, F, a, x, y, s, used_fonts):
    name = "S_" + re.sub(r"[^A-Za-z0-9]", "", a["font"])
    if name not in used_fonts:
        shape.page.insert_font(fontname=name, fontfile=str(WORK / "symfonts" / f"{a['font']}.ttf"))
        used_fonts.add(name)
    ch = chr(PUA + a["gid"])
    size = a["size"] * s
    shape.insert_text((x, y), ch, fontname=name, fontsize=size, color=rgb(a["color"]))
    return F.symfont(a["font"]).text_length(ch, size)


# --------------------------------------------------------------------------

def split_runon(ru, share):
    """Split the Russian of a sentence that runs on into the next column or
    page at the word boundary nearest to the English length share; tags open
    at the split are closed and reopened."""
    plain_len = len(re.sub(r"<[^>]+>", "", ru))
    target, pos, best, count = share * plain_len, 0, None, 0
    i = 0
    while i < len(ru):
        if ru[i] == "<":
            i = ru.index(">", i) + 1
            continue
        if ru[i] == " " and (best is None or abs(count - target) < abs(best[1] - target)):
            best = (i, count)
        count += 1
        i += 1
    if best is None:
        return ru, ""
    cut = best[0]
    opened = []
    for t in re.findall(r"</?[bc]>", ru[:cut]):
        if t.startswith("</"):
            if opened and opened[-1] == t[2]:
                opened.pop()
        else:
            opened.append(t[1])
    head = ru[:cut] + "".join(f"</{t}>" for t in reversed(opened))
    tail = "".join(f"<{t}>" for t in opened) + ru[cut + 1:]
    return head, tail


ONLY_UI = re.compile(r"((?:⟦\d+⟧\s*)?<c>[^<]*</c>)\s*\([^()]*\)([:.]?)")


def drop_glosses(members):
    """In a cell that holds nothing but a display message, the Russian gloss
    after it is the first thing to go when space is short (the table's
    other column explains the message). Returns True if anything changed."""
    changed = False
    for p in members:
        m = ONLY_UI.fullmatch(p.get("ru", ""))
        if m:
            p["ru"] = m.group(1) + m.group(2)
            p["boxes"] = boxes_from(p["ru"], p["joint"]["syms"] if "joint" in p else p["syms"])
            changed = True
    return changed


def fit_label(F, boxes, size, width, room):
    """Largest size (from size down) at which the label wraps into width x room."""
    while True:
        lines = break_lines(F, boxes, size, 1.0, width, width)
        widths = [sum(g + box_w(F, b, size, 1.0) for b, g in ln) for ln in lines]
        h = (len(lines) - 1) * 1.15 * size + 0.95 * size
        ok = h <= room and max(widths) <= width + 0.5
        if ok or size < 3.5:
            return size, lines, widths, h, ok
        size *= 0.92


def draw_labels(shape, F, labels, tm, used_fonts, report, page_no):
    """Figure labels found by labels.py: set the Russian into the free space
    around the removed Chinese, aligned whichever way leaves the largest type."""
    for l in labels:
        ru = tm.get(l["src"])
        bx0, by0, bx1, by1 = l["box"]
        fx0, fy0, fx1, fy1 = l["free"]
        cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
        half = min(cx - fx0, fx1 - cx)
        spans = {"left": (bx0, fx1), "right": (fx0, bx1), "center": (cx - half, cx + half)}
        room = 2 * min(cy - fy0, fy1 - cy)
        boxes = boxes_from(ru, [])
        best = None
        for a in [l["align"]] + [a for a in ("left", "right", "center") if a != l["align"]]:
            left, right = spans[a]
            r = fit_label(F, boxes, l["size"] * BASE, right - left, room)
            if best is None or r[0] > best[1][0] + 0.01:
                best = (a, r, left, right)
        align, (size, lines, widths, h, ok), left, right = best
        if not ok:
            report["overflow"].append((page_no, l["id"], round(h - room, 1)))
        if size < l["size"] * BASE:
            report["scaled"].append((page_no, l["id"], round(size / (l["size"] * BASE), 2)))
        y = cy - h / 2 + 0.75 * size
        for ln, w in zip(lines, widths):
            x = left if align == "left" else right - w if align == "right" else cx - w / 2
            for box, gap in ln:
                x += gap
                for a in box["atoms"]:
                    ensure_font(shape, a["style"], used_fonts)
                    shape.insert_text((x, y), a["text"], fontname="RU" + a["style"], fontsize=size,
                                      color=rgb(l["color"]))
                    x += F.font[a["style"]].text_length(a["text"], size)
            y += 1.15 * size


def render_page(page, pg, tm, F, report, labels=()):
    paras = pg["paras"]
    groups = {}
    for p in paras:
        groups.setdefault(p["group"], []).append(p)
    todo = []
    for gid_, members in groups.items():
        if not any(p["translate"] and seg_src(p) in tm for p in members):
            continue
        members.sort(key=lambda p: p["baselines"][0])
        for p in members:
            ru = tm.get(seg_src(p)) if p["translate"] else None
            syms = p["syms"]
            if ru and "joint" in p:
                ru = split_runon(ru, p["joint"]["share"])[p["joint"]["part"]]
                syms = p["joint"]["syms"]
            p["ru"] = ru or p["src"]
            if p["translate"] and not ru:
                report["missing"].append(p["id"])
            p["boxes"] = boxes_from(p["ru"], syms if ru else p["syms"])
        todo.append(members)

    # 0. inline pictures are drawn again where the Russian puts them
    icons = [s for members in todo for p in members for s in p["syms"] if "img" in s]
    for s in icons:
        page.add_redact_annot(pymupdf.Rect(s["x"] + 1, s["base"] - s["h"] + 1, s["x"] + s["w"] - 1, s["base"] - 1),
                              fill=False)
    if icons:
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_NONE)

    # 0b. figure labels drawn as outlines: remove the glyph paths they cover
    labels = [l for l in labels if l["translate"] and l["src"] in tm]
    for l in labels:
        page.add_redact_annot(pymupdf.Rect(l["box"]) + (-0.5, -0.5, 0.5, 0.5), fill=False)   # box = the glyph paths
    if labels:
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=pymupdf.PDF_REDACT_TEXT_NONE)

    # 1. remove the English text of everything we redraw
    for members in todo:
        for p in members:
            for x0, y0, x1, y1 in p["lines"]:
                h = y1 - y0
                page.add_redact_annot(pymupdf.Rect(x0 - 0.5, y0 + 0.3 * h, x1 + 0.5, y1 - 0.3 * h),
                                      fill=False)
            if p["marker"] and "t" in p["marker"]:      # list number in text
                x0, y0, x1, y1 = p["marker"]["bbox"]
                h = y1 - y0
                page.add_redact_annot(pymupdf.Rect(x0 - 0.5, y0 + 0.3 * h, x1 + 0.5, y1 - 0.3 * h), fill=False)
            elif p["marker"]:
                m = p["marker"]
                page.add_redact_annot(pymupdf.Rect(m["x"] - 0.5, m["base"] - m["size"] * 0.5,
                                                   m["x"] + 1.0, m["base"] - m["size"] * 0.2), fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                          text=pymupdf.PDF_REDACT_TEXT_REMOVE)

    # 2. lay out and draw (one Shape, i.e. one content stream, per page)
    used = set()
    shape = page.new_shape()
    for members in todo:
        # tighten paragraph spacing first, shrink the type only if needed
        for attempt in (0, 1):
            for s, gapf in [(1.0, 1.0), (1.0, 0.7), (1.0, 0.45)] + [(x, 0.6) for x in SCALES[1:]]:
                placed, fits, over = layout_group(F, members, s, gapf)
                if fits:
                    break
            if attempt or (fits and s >= 0.8) or not drop_glosses(members):
                break
        if not fits:
            report["overflow"].append((pg["page"], members[0]["id"], round(over, 1)))
        if s < 1.0:
            report["scaled"].append((pg["page"], members[0]["id"], s))
        draw_group(shape, F, placed, s, used)
    draw_labels(shape, F, labels, tm, used, report, pg["page"])
    shape.commit()


WRAPPER_PAGES = P["wrapper"]                         # e.g. manualslib.com pages at the front


def finish_document(doc, pages, tm):
    """Drop the manualslib.com wrapper pages, add bookmarks from the
    translated contents pages, set metadata."""
    offset = max(set(pg["page"] - pg["book_page"] for pg in pages),
                 key=[pg["page"] - pg["book_page"] for pg in pages].count)
    toc = []
    for pg in pages:
        if not any(p["kind"] == "header" and p["src"] == "Contents" for p in pg["paras"]):
            continue
        for p in sorted(pg["paras"], key=lambda p: (p["lines"][0][0] > 250, p["baselines"][0])):
            if p["kind"] != "leader" or not p.get("num") or not p["num"]["text"].isdigit():
                continue
            title = re.sub(r"<[^>]+>|⟦\d+⟧", "", tm.get(p["src"], p["src"])).strip()
            target = int(p["num"]["text"]) + offset - len(WRAPPER_PAGES)
            toc.append([1 if "<b>" in p["src"] else 2, title, target])
    last = len(doc) - 1
    if "manualslib" in doc[last].get_text().lower():
        doc.delete_page(last)
    if WRAPPER_PAGES:
        doc.delete_pages(WRAPPER_PAGES)
    # a level-2 entry needs a level-1 parent before it
    fixed, have_parent = [], False
    for lvl, title, target in toc:
        if lvl == 2 and not have_parent:
            lvl = 1
        have_parent |= lvl == 1
        if 1 <= target <= len(doc):
            fixed.append([lvl, title, target])
    if fixed or not doc.get_toc():
        doc.set_toc(fixed)
    else:                                             # the source has bookmarks: translate their titles
        plain = lambda t: re.sub(r"<[^>]+>|⟦\d+⟧", "", t).strip()
        tr = {plain(k): plain(v) for k, v in tm.items()}
        toc = []
        for lvl, title, target, *_ in doc.get_toc():
            num, _, rest = title.strip().partition(" ")
            toc.append([lvl, f"{num} {tr[rest.strip()]}" if rest.strip() in tr else title.strip(), target])
        doc.set_toc(toc)
    doc.set_metadata({"title": P["title"],
                      "subject": "Неофициальный перевод на русский язык", "producer": "", "creator": ""})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages-json", default=str(WORK / "pages.json"))
    ap.add_argument("--tm", default=str(WORK / "tm.json"))
    ap.add_argument("--out", default=str(HERE / P["out"]))
    ap.add_argument("--pilot", action="store_true",
                    help="write only the processed pages, each original next to its translation")
    args = ap.parse_args()

    pages = json.loads(Path(args.pages_json).read_text())
    tm = json.loads(Path(args.tm).read_text())
    doc = pymupdf.open(SRC)
    F = Fonts()
    report = {"missing": [], "overflow": [], "scaled": []}
    lab = WORK / "labels.json"                        # figure labels from labels.py, if any
    labels = {pg["page"]: pg["paras"] for pg in json.loads(lab.read_text())} if lab.exists() else {}
    for pg in pages:
        render_page(doc[pg["page"] - 1], pg, tm, F, report, labels.get(pg["page"], ()))

    out = Path(args.out)
    out.parent.mkdir(exist_ok=True)
    if args.pilot:
        orig = pymupdf.open(SRC)
        pilot = pymupdf.open()
        for pg in pages:
            pilot.insert_pdf(orig, from_page=pg["page"] - 1, to_page=pg["page"] - 1)
            pilot.insert_pdf(doc, from_page=pg["page"] - 1, to_page=pg["page"] - 1)
        doc = pilot
    else:
        finish_document(doc, pages, tm)
    doc.subset_fonts()
    doc.save(out, garbage=3, deflate=True)
    print(f"wrote {out}")
    print(f"scaled groups: {len(report['scaled'])}  overflow: {len(report['overflow'])}  "
          f"missing translations: {len(report['missing'])}")
    for o in report["overflow"]:
        print("  overflow", o)
    for o in report["scaled"]:
        print("  scaled", o)


if __name__ == "__main__":
    main()
