#!/usr/bin/env python3
"""Extract translatable paragraphs from a manual PDF (profiles.py: DOC=...).

Output: work/pages.json — one entry per page with paragraphs (text with
⟦n⟧ symbol placeholders and <b> tags), their geometry, and the layout
limits the renderer needs (right edge, bottom limit of the flow group).
Also writes work/symfonts/<name>.ttf: the embedded icon fonts with a cmap
added (U+E000+gid -> glyph), so icons can be re-drawn after reflow.
"""
import argparse, collections, io, json, re, sys
from pathlib import Path

import pymupdf
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

from profiles import P, SRC, WORK

SYMFONT = re.compile(r"mbsymb|nfz_|MRVCode", re.I)
CORPO = re.compile(r"CorpoSWGL", re.I)
MARKER_FONTS = {"MBSymb4", "mbsymb10-Regular"}      # bullets, callout digits
HEADER_BOTTOM = P["header_bottom"]                   # running header zone
PAGE_BOTTOM = P["page_bottom"]                       # bottom of text area
FOOTER_TOP = P.get("footer_top")                     # running footer: its own flow group
BOLD_FONT = P.get("bold_fonts")                      # bold by font name, not synthetic
MAX_PITCH = P.get("max_pitch", 1.28)                 # line pitch / size still inside one paragraph
CJK = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")
PUA = 0xE000
BOLD = 32                                            # char_flags: synthetic bold


def base(font):
    return font.split("+")[-1]


def is_sym(font, text):
    b = base(font)
    if SYMFONT.search(b):
        return True
    if CORPO.search(b) and not any(c.isalnum() for c in text):
        return True                                  # the ▌ heading bar
    return False


def grid(page_no_in_book, x0):
    """Column limits from the measured page grid (even/odd pages differ)."""
    mid, left_r, right_r = P["grid"][page_no_in_book % 2]
    return (left_r if x0 < mid else right_r), right_r


# --------------------------------------------------------------------------
# symbol fonts: ucs -> gid maps from the texttrace, fixed font files

def build_symbol_maps(doc, pages):
    m = collections.defaultdict(dict)                # font -> ucs -> gid
    conflicts = collections.Counter()
    for pno in pages:
        for sp in doc[pno].get_texttrace():
            b = base(sp["font"])
            if not (SYMFONT.search(b) or CORPO.search(b)):
                continue
            for ucs, gid, *_ in sp["chars"]:
                old = m[b].setdefault(ucs, gid)
                if old != gid:
                    conflicts[b] += 1
    return m, conflicts


def write_symbol_fonts(doc, symmap, outdir):
    outdir.mkdir(parents=True, exist_ok=True)
    done = set()
    for pno in range(len(doc)):
        for xref, ext, typ, basefont, *_ in doc[pno].get_fonts():
            b = base(basefont)
            if b in done or b not in symmap:
                continue
            done.add(b)
            buf = doc.extract_font(xref)[3]
            f = TTFont(io.BytesIO(buf))
            order = f.getGlyphOrder()
            sub = CmapSubtable.newSubtable(4)
            sub.platformID, sub.platEncID, sub.language = 3, 1, 0
            sub.cmap = {PUA + gid: order[gid] for gid in set(symmap[b].values())
                        if gid < len(order)}
            cmap = newTable("cmap")
            cmap.tableVersion = 0
            cmap.tables = [sub]
            f["cmap"] = cmap
            if "name" not in f:
                from fontTools.ttLib.tables._n_a_m_e import table__n_a_m_e
                f["name"] = table__n_a_m_e()
                f["name"].names = []
            f["name"].setName(b, 1, 3, 1, 0x409)
            f["name"].setName(b, 4, 3, 1, 0x409)
            f["name"].setName(b, 6, 3, 1, 0x409)
            f.save(outdir / f"{b}.ttf")


# --------------------------------------------------------------------------
# lines

def page_lines(page, symmap):
    flags = pymupdf.TEXTFLAGS_DICT | pymupdf.TEXT_COLLECT_STYLES
    d = page.get_text("dict", flags=flags)
    out = []
    for b in d["blocks"]:
        if b["type"] != 0:
            continue
        for l in b["lines"]:
            if l["dir"] != (1.0, 0.0):
                continue
            items = []                               # text / sym items
            for s in l["spans"]:
                s["text"] = s["text"].replace("\x08", "").replace("\t", " ")   # InDesign tab/indent marks
                if not s["text"]:
                    continue
                col = f'{s["color"]:06x}'
                if is_sym(s["font"], s["text"]):
                    b_ = base(s["font"])
                    for ch, cbox in zip(s["text"], _char_boxes(s)):
                        if ch == " ":
                            items.append({"t": " ", "bold": False})
                            continue
                        gid = symmap.get(b_, {}).get(ord(ch))
                        items.append({"sym": {"font": b_, "gid": gid, "ch": ch,
                                              "size": round(s["size"], 2), "color": col,
                                              "x": round(cbox[0], 2),
                                              "base": round(s["origin"][1], 2)}})
                else:
                    prev = items[-1] if items else None
                    if (prev and "x1" in prev and not prev["t"][-1:].isspace() and not s["text"][:1].isspace()
                            and s["bbox"][0] - prev["x1"] > 0.15 * s["size"]):
                        items.append({"t": " ", "bold": False})   # word gap drawn without a space char
                    items.append({"t": s["text"], "bold": bool(s["char_flags"] & BOLD or BOLD_FONT and re.search(BOLD_FONT, s["font"])),
                                  "size": round(s["size"], 2), "color": col,
                                  "font": base(s["font"]), "base": s["origin"][1],
                                  "x0": s["bbox"][0], "x1": s["bbox"][2]})
            if not items:
                continue
            texts = [i for i in items if "t" in i and i["t"].strip()]
            line_base = max((i["base"] for i in texts), default=l["spans"][0]["origin"][1])
            for i in items:
                if "sym" in i:
                    i["sym"]["dy"] = round(i["sym"]["base"] - line_base, 2)
            out.append({
                "bbox": list(l["bbox"]),
                "items": items,
                "base": max((i["base"] for i in texts), default=l["spans"][0]["origin"][1]),
                "size": max((i["size"] for i in texts), default=0),
                "color": collections.Counter(i["color"] for i in texts).most_common(1)[0][0]
                         if texts else None,
                "x_text": min((i["x0"] for i in texts), default=l["bbox"][0]),
            })
    return out


def inline_images(page, lines):
    """A small picture set inside a text line ("Tap [icon] to…") joins that
    line as a symbol, so the sentence is translated whole and render.py
    moves the picture to where the Russian puts it. Returns their rects."""
    used = []
    for im in page.get_image_info(xrefs=True):
        r = pymupdf.Rect(im["bbox"])
        if r.height > 30 or not im["xref"]:
            continue
        row = [l for l in lines if l["bbox"][1] < r.y1 - 2 and l["bbox"][3] > r.y0 + 2]
        left = [l for l in row if -2 <= r.x0 - l["bbox"][2] < 8]
        if not left:
            continue
        a = max(left, key=lambda l: l["bbox"][2])
        right = [l for l in row if -2 <= l["bbox"][0] - r.x1 < 8 and abs(l["base"] - a["base"]) < 1]
        a["items"].append({"sym": {"img": im["xref"], "font": "", "x": round(r.x0, 2), "base": round(r.y1, 2),
                                   "w": round(r.width, 2), "h": round(r.height, 2),
                                   "dy": round(r.y1 - a["base"], 2)}})
        x1 = r.x1
        if right:
            b = min(right, key=lambda l: l["bbox"][0])
            a["items"] += b["items"]
            x1 = b["bbox"][2]
            lines.remove(b)
        a["bbox"] = [a["bbox"][0], min(a["bbox"][1], r.y0), x1, max(a["bbox"][3], r.y1)]
        used.append(r)
    return used


LIST_NUMBER = re.compile(r"\d{1,2}\.|[•●■–]")


def attach_numbers(paras):
    """A list number set as its own line ('2.' + tab) becomes the marker of
    the item text on the same baseline, so it moves when the item does."""
    for q in paras:
        t = "".join(i.get("t", "") for l in q["lines"] for i in l["items"]).strip()
        if len(q["lines"]) != 1 or not LIST_NUMBER.fullmatch(t):
            continue
        ln = q["lines"][0]
        item = next((p for p in paras if p is not q and "number" not in p and not p.get("absorbed")
                     and abs(p["lines"][0]["base"] - ln["base"]) < 3
                     and 0 < p["lines"][0]["bbox"][0] - ln["bbox"][2] < 30), None)
        if item:
            item["number"] = {"t": t, "x": round(ln["bbox"][0], 2), "base": round(ln["base"], 2),
                              "size": ln["size"], "color": ln["color"], "bbox": [round(v, 2) for v in ln["bbox"]]}
            q["absorbed"] = True


def _char_boxes(span):
    # approximate per-char x positions (only the start x matters for markers)
    n = max(len(span["text"]), 1)
    x0, y0, x1, y1 = span["bbox"]
    w = (x1 - x0) / n
    return [(x0 + i * w, y0, x0 + (i + 1) * w, y1) for i in range(n)]


def starts_with_marker(line):
    for it in line["items"]:
        if "t" in it:
            if it["t"].strip():
                return None
            continue
        s = it["sym"]
        if (s["font"] in MARKER_FONTS or (s["font"] == "mbsymbsys-Regular" and s["ch"] == "#")
                or CORPO.search(s["font"])):
            return s
        return None
    return None


def only_symbols(line):
    return all(("sym" in i) or not i["t"].strip() for i in line["items"])


# --------------------------------------------------------------------------
# paragraphs

def continues(par, line, right=None):
    last = par["lines"][-1]
    if starts_with_marker(line) or only_symbols(line) or last.get("fixed"):
        return False
    if right and forced_break(last, line, right(last["bbox"][0])):
        return False
    if abs(line["size"] - par["size"]) > 0.3 or edge_color(line, 0) != edge_color(last, -1):
        return False
    dy = line["base"] - last["base"]
    if not (0 < dy <= MAX_PITCH * par["size"]):
        # small print with wide leading: join only when the sentence visibly runs on
        prev_t = "".join(i.get("t", "") for i in last["items"]).rstrip()
        next_t = "".join(i.get("t", "") for i in line["items"]).lstrip()
        if not (0 < dy <= 11.0 and prev_t and prev_t[-1] not in ".!?:" and next_t[:1].islower()):
            return False
    x = line["bbox"][0]
    if not (par["x_left"] - 3 <= x <= par["x_left"] + 25):
        return False
    return x < last["bbox"][2]


def forced_break(last, line, right):
    """The next line's first word would have fit on this one: the break was
    typed (spec lines, list items under a heading). Body size only: small
    picture labels are broken by hand on purpose."""
    prev = "".join(i.get("t", "") for i in last["items"]).rstrip()
    first = next((i for i in line["items"] if "t" in i and i["t"].strip()), None)
    if prev and first is not None and CJK.search(prev):
        # justified CJK has no word-fit test: a list item after a stop starts anew, so does text after a bold heading
        bold = lambda l: all(i.get("bold") for i in l["items"] if "t" in i and re.search(r"[A-Za-z\u4e00-\u9fff]", i["t"]))
        return bool(re.search(r"[。；;：:！？]$", prev) and re.match(r"(\d+|[a-zA-Z])[.、)]", first["t"].lstrip())
                    or bold(last) and not bold(line))
    if (not prev or first is None or line["size"] < 8.5 or re.match(r"[a-z(]", first["t"].lstrip())
            or re.search(r"([-,/\u00ad]|\b(and|or|the|of|to|a|an|for|with|in|on))$", prev)):
        return False
    word = first["t"].split()[0]
    w = (first["x1"] - first["x0"]) * len(word) / max(len(first["t"]), 1)
    slack = right - 2 - last["bbox"][2] - 0.3 * line["size"] - w
    full = last["bbox"][2] - last["bbox"][0] > 0.75 * (right - last["bbox"][0])
    if slack < 6 and full and not re.search(r"[.!?:;)”]$", prev):
        return False                                  # the paragraph composer broke early, not the author
    return slack > 0


def edge_color(line, k):
    """Colour of the first (k=0) or last (k=-1) text run of a line: inline
    display texts are blue, so whole-line colours differ inside a paragraph."""
    texts = [i for i in line["items"] if "t" in i and i["t"].strip()]
    return texts[k]["color"] if texts else line["color"]


def para_color(lines):
    """Body colour of a paragraph: the commonest colour by characters,
    leaving out inline display text (CorpoSWGL) when there is other text."""
    runs = [i for l in lines for i in l["items"] if "t" in i and re.search(r"[A-Za-z0-9\u4e00-\u9fff]", i["t"])]   # not leader dots
    body = [i for i in runs if not CORPO.search(i.get("font", ""))]
    if runs and not body:
        return "231f20"                               # only display text: the gloss is body text
    if not body:
        return lines[0]["color"]
    cnt = collections.Counter()
    for i in body:
        cnt[i["color"]] += len(i["t"])
    return cnt.most_common(1)[0][0]


def join_text(a, b, vocab):
    """Split point between two line texts, undoing end-of-line hyphenation.
    Returns the (possibly trimmed) tail of a and head of b."""
    m = re.search(r"([A-Za-z]+)-$", a)
    n = re.match(r"([a-z]+)", b)
    if m and n:
        if f"{m.group(1)}-{n.group(1)}".lower() in vocab:
            return a, b
        return a[:-1], b
    if a.rstrip().endswith("\u00ad"):                 # soft hyphen
        return a.rstrip()[:-1], b.lstrip()
    if CJK.match(a.rstrip()[-1:]) or CJK.match(b.lstrip()[:1]):
        return a.rstrip(), b.lstrip()                 # Chinese lines join without a space
    if a.endswith("/") or not a.strip():
        return a, b
    return a.rstrip() + " ", b.lstrip()


def build_paragraphs(lines, vocab, right=None):
    paras = []
    for ln in lines:
        if paras and not only_symbols(ln) and continues(paras[-1], ln, right):
            paras[-1]["lines"].append(ln)
            continue
        paras.append({"lines": [ln], "size": ln["size"], "color": ln["color"],
                      "x_left": ln["bbox"][0]})
        if only_symbols(ln):
            ln["fixed"] = True
    return paras


NUM_TAIL = re.compile(r"^(.*?)[\s.…\u2026]*?(\d+(?:,\s*\d+)*)\s*$", re.S)


def split_number(line):
    """If a contents/index line ends in '.... 123', return (line without the
    dots and number, number info); else None."""
    items = list(line["items"])
    while items and "t" in items[-1] and not items[-1]["t"].strip():
        items.pop()
    if not items or "t" not in items[-1]:
        return None
    last = items[-1]
    m = NUM_TAIL.match(last["t"])
    if not m:
        return None
    head = m.group(1)
    if not head.strip() and len(items) == 1:
        return None                                   # a bare number: not an entry
    num = {"text": m.group(2), "x1": round(last["x1"], 2), "size": last["size"],
           "bold": last["bold"], "color": last["color"]}
    rest = items[:-1]
    head = re.sub(r"[\s.…\u2026]+$", "", head)
    if head.strip():
        rest.append(dict(last, t=head))
    # strip leaders left at the end of the previous item
    while rest and "t" in rest[-1]:
        t = re.sub(r"[\s.…\u2026]+$", "", rest[-1]["t"])
        if t.strip():
            rest[-1] = dict(rest[-1], t=t)
            break
        rest.pop()
    return dict(line, items=rest), num


def build_leader_paragraphs(lines, vocab):
    """Contents/index: one paragraph per entry; an entry ends at the line
    carrying the page number. Lines without a number are headings unless
    the entry visibly continues on the next line."""
    merged = []
    for ln in lines:                                  # 'Battery.....' + '48' split apart
        m = merged[-1] if merged else None
        if (m is not None and abs(m["base"] - ln["base"]) < 0.6 and 0 <= ln["bbox"][0] - m["bbox"][2] < 20
                and re.fullmatch(r"\d+(?:,\s*\d+)*", "".join(i.get("t", "") for i in ln["items"]).strip())):
            merged[-1] = dict(m, items=m["items"] + [{"t": " ", "bold": False}] + ln["items"],
                              bbox=[m["bbox"][0], min(m["bbox"][1], ln["bbox"][1]),
                                    ln["bbox"][2], max(m["bbox"][3], ln["bbox"][3])])
        else:
            merged.append(ln)
    lines = merged
    paras, cur = [], None
    for i, ln in enumerate(lines):
        if only_symbols(ln):
            ln["fixed"] = True
            paras.append({"lines": [ln], "size": ln["size"], "color": ln["color"], "x_left": ln["bbox"][0]})
            continue
        sp = split_number(ln)
        line = sp[0] if sp else ln
        if cur is None:
            cur = {"lines": [], "size": ln["size"], "color": ln["color"], "x_left": ln["bbox"][0],
                   "kind": "leader"}
        cur["lines"].append(line)
        if sp:
            cur["num"] = sp[1]
            paras.append(cur)
            cur = None
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else None
        text = "".join(it.get("t", "") for it in ln["items"]).rstrip()
        cont = (nxt is not None and 0 < nxt["base"] - ln["base"] < 1.3 * ln["size"]
                and abs(nxt["bbox"][0] - ln["bbox"][0]) < 20
                and (text.endswith("-") or (split_number(nxt) and nxt["bbox"][0] <= ln["bbox"][0] + 1)))
        if not cont:
            cur["kind"] = "text"
            paras.append(cur)
            cur = None
    if cur:
        paras.append(cur)
    return paras


def para_source(par, vocab):
    """Turn a paragraph's items into a source string with ⟦n⟧ and <b>."""
    syms, marker = [], None
    pieces = []                                       # (kind, text, bold, ui)
    first = True
    for ln in par["lines"]:
        line_pieces = []
        for k, it in enumerate(ln["items"]):
            if "sym" in it:
                s = it["sym"]
                if first and marker is None and not line_pieces and starts_with_marker(ln) is s:
                    marker = s
                    continue
                syms.append(s)
                line_pieces.append(("sym", f"⟦{len(syms)}⟧", False, False))
            else:
                line_pieces.append(("t", it["t"], it["bold"], bool(CORPO.search(it.get("font", "")))))
        first = False
        if pieces and line_pieces:
            if pieces[-1][0] == "t" and line_pieces[0][0] == "t":
                a, b = join_text(pieces[-1][1], line_pieces[0][1], vocab)
                pieces[-1] = ("t", a) + pieces[-1][2:]
                line_pieces[0] = ("t", b) + line_pieces[0][2:]
            else:
                pieces.append(("t", " ", False, False))
        pieces.extend(line_pieces)
    # render to string
    # <b> = bold, <c> = display text (CorpoSWGL); state changes only on real text
    out, state = [], (False, False)

    def close(st):
        return ("</c>" if st[1] else "") + ("</b>" if st[0] else "")

    def open_(st):
        return ("<b>" if st[0] else "") + ("<c>" if st[1] else "")

    for kind, txt, bold, ui in pieces:
        new = (bold, ui) if kind == "t" else (state[0], False if not state[1] else state[1])
        if kind == "t" and txt.strip() and new != state:
            out.append(close(state) + open_(new))
            state = new
        elif kind == "sym" and state[1]:
            out.append("</c>")                        # icons never sit inside display text
            state = (state[0], False)
        out.append(txt)
    out.append(close(state))
    src = re.sub(r"\s+", " ", "".join(out)).strip()
    for _ in range(2):
        src = re.sub(r"\s+(</[bc]>)", r"\1 ", src)
        src = re.sub(r"(<[bc]>)\s+", r" \1", src)
        src = re.sub(r"<([bc])>\s*</\1>", "", src)
        # ligatures (ft, ff, fi) lose the synthetic-bold flag: "of</b>f <b>mode</b>"
        src = re.sub(r"(?<=[A-Za-z])</b>([A-Za-z]{1,2})(?![A-Za-z])", r"\1</b>", src)
        src = re.sub(r"</b>(\S{1,2})<b>", r"\1", src)
        src = re.sub(r"</([bc])>(\s*)<\1>", r"\2", src)
    src = re.sub(r"\s+", " ", src).strip()
    return src, syms, marker


# --------------------------------------------------------------------------
# page

def obstacles(page):
    rects = []
    for dr in page.get_drawings():
        for it in dr["items"]:
            if it[0] == "l":
                p1, p2 = it[1], it[2]
                r = pymupdf.Rect(min(p1.x, p2.x), min(p1.y, p2.y), max(p1.x, p2.x), max(p1.y, p2.y))
            elif it[0] == "re":
                r = pymupdf.Rect(it[1])
            elif it[0] == "qu":
                r = it[1].rect
            else:
                continue
            cx0, cx1, cy1, cy0 = P["clip"]
            if r.x1 < cx0 or r.x0 > cx1 or r.y0 > cy1 or r.y1 < cy0:
                continue                              # crop marks
            if r.width < 3 and r.height < 3:
                continue
            rects.append(r)
    # merge collinear touching horizontal segments (table borders are drawn per cell)
    thin = sorted((r for r in rects if r.height < 1.5), key=lambda r: (round(r.y0), r.x0))
    merged = []
    for r in thin:
        m = merged[-1] if merged else None
        if m is not None and abs(m.y0 - r.y0) < 0.6 and r.x0 <= m.x1 + 1.5:
            m.x1 = max(m.x1, r.x1)
        else:
            merged.append(pymupdf.Rect(r))
    rects = [r for r in rects if r.height >= 1.5] + merged
    for img in page.get_image_info():
        rects.append(pymupdf.Rect(img["bbox"]))
    return rects


def header_number(lines):
    for l in lines:
        if l["bbox"][3] < HEADER_BOTTOM:
            t = "".join(i.get("t", "") for i in l["items"]).strip()
            if t.isdigit():
                return int(t)
    return None


def process_page(doc, pno, symmap, vocab, offset):
    page = doc[pno]
    lines = page_lines(page, symmap)
    if not lines:
        return None
    icons = inline_images(page, lines) if P.get("inline_images") else []
    standard = round(page.rect.width) == P["page_width"]
    book_no = header_number(lines) if standard else None
    if book_no is not None or (standard and P.get("header_text")):
        header = [l for l in lines if l["bbox"][3] < HEADER_BOTTOM]
        body = [l for l in lines if l["bbox"][3] >= HEADER_BOTTOM]
    else:
        header, body = [], lines
    if book_no is None:
        book_no = pno + 1 - offset
    wide_right = max(l["bbox"][2] for l in lines) + 4
    paras = []
    for ln in header:
        txt = "".join(i.get("t", "") for i in ln["items"]).strip()
        if txt.isdigit():
            continue
        p = {"lines": [ln], "size": ln["size"], "color": ln["color"], "x_left": ln["bbox"][0],
             "kind": "header"}
        paras.append(p)
    title = " ".join("".join(i.get("t", "") for i in l["items"]).strip() for l in header
                     if not "".join(i.get("t", "") for i in l["items"]).strip().isdigit())
    leader_page = title in ("Contents", "Index")
    right = (lambda x0: grid(book_no, x0)[0]) if P["hard_breaks"] and standard else None
    paras += build_leader_paragraphs(body, vocab) if leader_page else build_paragraphs(body, vocab, right)

    for p in paras:
        if FOOTER_TOP and p["lines"][0]["bbox"][1] >= FOOTER_TOP:
            p["kind"] = "footer"
    if P.get("list_numbers"):
        attach_numbers(paras)
    obs = [r for r in obstacles(page) if r not in icons]   # an inline icon moves with its text
    result = []
    for i, p in enumerate(paras):
        if p["lines"][0].get("fixed") or p.get("absorbed"):
            continue
        src, syms, marker = para_source(p, vocab)
        marker = p.get("number") or marker
        lines_ = p["lines"]
        x_text = first_content_x(lines_[0], marker)
        x_cont = lines_[1]["bbox"][0] if len(lines_) > 1 else x_text
        max_x1 = max(l["bbox"][2] for l in lines_)
        if standard:
            collimit, page_right = grid(book_no, p["x_left"])
        else:                                         # cover spreads: two halves
            half = page.rect.width / 2
            page_right = wide_right if p["x_left"] >= half else half - 25
            collimit = page_right
        top, bottom = min(l["bbox"][1] for l in lines_), max(l["bbox"][3] for l in lines_)
        # the horizontal rule right under the paragraph (table rows, legends)
        rule = min((r for r in obs if r.height < 3 and 0 <= r.y0 - bottom < 12
                    and r.x0 <= x_text + 1 and r.x1 >= max_x1 - 1),
                   key=lambda r: r.y0, default=None)
        cell = min((r for r in obs if r.height >= 3 and r.y0 <= top + 1 and r.y1 >= bottom - 1
                    and r.x0 <= x_text + 1 and r.x1 >= max_x1 - 1),
                   key=lambda r: r.width, default=None)  # shaded table header
        rule = cell or rule
        if rule is not None:
            if rule.x1 > collimit + 20:
                collimit = rule.x1 - 4                # full-width table
            elif abs(rule.x0 - p["x_left"]) < 6:
                collimit = min(collimit, rule.x1)     # legend item under an image
        xlimit = page_right if max_x1 > collimit + 1 else collimit
        if p.get("kind") == "header":
            xlimit = page_right
        if leader_page:
            xlimit = collimit
            if len(lines_) == 1:
                x_cont = x_text + (4 if title == "Index" else 0)
        # nearest text or graphic to the right on the same rows
        for q in paras:
            if q is p or leader_page:
                continue
            for l in q["lines"]:
                if l["bbox"][1] < bottom - 1 and l["bbox"][3] > top + 1 and l["bbox"][0] > max_x1 - 1:
                    xlimit = min(xlimit, l["bbox"][0] - 6)
        for r in obs:
            if r.height > 3 and r.y0 < bottom - 1 and r.y1 > top + 1 and r.x0 > max_x1 - 1 and r.width < 300:
                xlimit = min(xlimit, r.x0 - 4)
        has_letters = bool(re.search(r"[A-Za-z]{2,}|[\u4e00-\u9fff]", re.sub(r"<[^>]+>|⟦\d+⟧", "", src)))
        if P.get("keep") and re.search(P["keep"], src):
            has_letters = False
        if p.get("kind") == "leader" or leader_page:
            # index entries in blue are display messages: they stay as the display shows them
            words = [it for l in lines_ for it in l["items"]
                     if "t" in it and re.search(r"[A-Za-z]", it["t"]) and it["t"].strip() not in ("or", "and")]
            if words and all(it["color"] == "0076a3" for it in words):
                has_letters = False
        align = "right" if p.get("kind") == "header" and book_no % 2 else "left"
        if P.get("header_text") and p.get("kind") == "header":
            align = "right" if max_x1 > page_right - 3 and p["x_left"] > page.rect.width / 2 else "left"
        cell_top = None
        if P.get("center_cells") and p.get("kind", "text") == "text":
            # centered between the cell's vertical rules (or, without them, on the table/caption axis)
            vr = [r for r in obs if r.width < 3 and r.height > 3 and r.y0 < bottom - 1 and r.y1 > top + 1]
            cl = max((r.x1 for r in vr if r.x1 < x_text + 1), default=None)
            cr = min((r.x0 for r in vr if r.x0 > max_x1 - 1), default=None)
            if cl is not None and cr is not None:         # in a table cell: where its row starts
                tops = [r.y1 for r in obs if r.height < 3 and top - 3 * p["size"] < r.y1 <= top + 1
                        and r.x0 < cr and r.x1 > cl]
                tops += [r.y0 for r in obs if r.height >= 3 and r.y0 <= top + 1 and r.y1 >= bottom - 1
                         and top - 3 * p["size"] < r.y0 and r.x0 < cr and r.x1 > cl]
                cell_top = max(tops, default=None)
            left, right_ = (cl, cr) if cl is not None and cr is not None else P["center_axis"]
            mid = (left + right_) / 2
            if x_text - left > 6 and all(abs((l["bbox"][0] + l["bbox"][2]) / 2 - mid) < 3 for l in lines_):
                align, x_text, x_cont, xlimit = "center", left + 4, left + 4, right_ - 4
        result.append({
            "id": f"{pno + 1}_{i}",
            "kind": p.get("kind", "text"),
            "src": src,
            "translate": has_letters,
            "syms": syms,
            "marker": marker,
            "size": p["size"],
            "color": para_color(lines_),
            "bold_all": all(it.get("bold") for l in lines_ for it in l["items"]
                            if "t" in it and it["t"].strip()),
            "lines": [[round(v, 2) for v in l["bbox"]] for l in lines_],
            "baselines": [round(l["base"], 2) for l in lines_],
            "x_text": round(x_text, 2),
            "align": align,
            "x_cont": round(x_cont, 2),
            "xlimit": round(xlimit, 2),
            "top": round(top, 2),
            **({"num": p["num"]} if p.get("num") else {}),
            **({"cell_top": round(cell_top, 2)} if cell_top is not None else {}),
        })
    assign_groups(result, obs)
    return {"page": pno + 1, "book_page": book_no, "paras": result}


def assign_groups(paras, obs):
    """Chain paragraphs stacked in the same lane into flow groups and give
    each group the y it may grow to before hitting something."""
    order = sorted(range(len(paras)), key=lambda k: paras[k]["baselines"][0])
    group_of, groups = {}, []
    for k in order:
        p = paras[k]
        if p["kind"] in ("header", "footer"):
            group_of[k] = len(groups)
            groups.append([k])
            continue
        lane = (p["x_text"], p["xlimit"])
        best = None
        for j in order:
            q = paras[j]
            if j == k or j not in group_of or q["kind"] == "header":
                continue
            if q["baselines"][-1] >= p["baselines"][0]:
                continue
            if abs(q["xlimit"] - p["xlimit"]) > 3 or abs(lane_x(q) - lane_x(p)) > 15:
                continue
            if best is None or q["baselines"][-1] > paras[best]["baselines"][-1]:
                best = j
        if best is not None:
            q = paras[best]
            gap_top, gap_bot = q["lines"][-1][3], p["lines"][0][1]
            x0, x1 = p["x_text"], p["xlimit"]
            q_top, p_bot = q["lines"][0][1], p["lines"][-1][3]
            blocked = any(overlap_x(r, x0, x1) and r.y0 < gap_bot + 2 and r.y1 > gap_top - 1
                          and not (r.y0 <= q_top + 1 and r.y1 >= p_bot - 1)
                          for r in obs)
            # another paragraph sitting between them in this lane
            blocked |= any(o is not p and o is not q and o["kind"] != "header"
                           and o["lines"][0][1] >= gap_top - 1 and o["lines"][0][1] < gap_bot
                           and min(l[2] for l in o["lines"]) > x0 and o["x_text"] < x1
                           for o in paras)
            g = group_of[best]
            if not blocked and groups[g][-1] == best:
                groups[g].append(k)
                group_of[k] = g
                continue
        group_of[k] = len(groups)
        groups.append([k])

    for gi, members in enumerate(groups):
        first = paras[members[0]]
        top = first["top"]
        x0, x1 = min(paras[m]["x_text"] for m in members), max(paras[m]["xlimit"] for m in members)
        limit = PAGE_BOTTOM if first["kind"] != "header" else HEADER_BOTTOM - 1
        for r in obs:
            if not overlap_x(r, x0, x1):
                continue
            if r.y0 > top + 1:
                limit = min(limit, r.y0)
            elif r.y1 > top + 4 and r.height > 3:
                limit = min(limit, r.y1)             # background containing the group
        for j, o in enumerate(paras):
            if group_of[j] == gi or o["kind"] == "header":
                continue
            ox0 = min(l[0] for l in o["lines"])
            ox1 = max(l[2] for l in o["lines"])
            if o["top"] > top + 1 and ox1 > x0 + 2 and ox0 < x1 - 2:
                limit = min(limit, o["top"])
        for m in members:
            paras[m]["group"] = gi
            paras[m]["ylimit"] = round(limit - 1.0, 2)


def lane_x(p):
    """Left edge of a paragraph for lane matching: a list number set apart counts."""
    m = p["marker"]
    return m["x"] if m and "t" in m else p["lines"][0][0]


def first_content_x(line, marker):
    """x of the first icon or word after the list marker on a line."""
    for it in line["items"]:
        if "sym" in it:
            if it["sym"] is marker:
                continue
            return it["sym"]["x"]
        if it["t"].strip():
            return it["x0"] + (it["x1"] - it["x0"]) * (len(it["t"]) - len(it["t"].lstrip())) / max(len(it["t"]), 1)
    return line["x_text"]


def overlap_x(r, x0, x1):
    """Does a drawing/image overlap the lane [x0, x1] enough to matter?
    Thin decorations beside the text (step-marker strips) don't."""
    ov = min(r.x1, x1) - max(r.x0, x0)
    return ov > min(20.0, 0.3 * (x1 - x0))


def build_vocab(doc, pages):
    vocab = set()
    for pno in pages:
        for w in re.findall(r"[A-Za-z]+-[A-Za-z]+", doc[pno].get_text()):
            vocab.add(w.lower())
    return vocab


def join_runons(pages, vocab):
    """A sentence that runs on into the next column or page is translated as
    one segment (p["joint"]); render.py splits the Russian back by length."""
    plain = lambda t: re.sub(r"<[^>]+>|⟦\d+⟧", "", t).strip()
    seq = [(pg["page"], q) for pg in pages for q in pg["paras"] if q["kind"] == "text" and q["translate"]]
    n = 0
    for (pa, a), (pb, b) in zip(seq, seq[1:]):
        ta, tb = plain(a["src"]), plain(b["src"])
        if not ta or not tb or "joint" in a or a["bold_all"] or not tb[0].islower() or ta[-1] in ".!?:;)":
            continue
        dx = b["x_text"] - a["x_text"]
        if len(ta.split()) < 4 or not (pa != pb or P["runon_dx"][0] <= dx <= P["runon_dx"][1] or (abs(dx) <= 60 and a["group"] != b["group"])):
            continue
        k = len(a["syms"])
        bsrc = re.sub(r"⟦(\d+)⟧", lambda m: f"⟦{int(m.group(1)) + k}⟧", b["src"])
        head, tail = join_text(a["src"], bsrc, vocab)
        src = head + tail
        share = len(ta) / (len(ta) + len(tb))
        syms = a["syms"] + b["syms"]
        a["joint"] = {"src": src, "syms": syms, "part": 0, "share": round(share, 3)}
        b["joint"] = {"src": src, "syms": syms, "part": 1, "share": round(share, 3)}
        n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", help="1-based pages, e.g. 20,44,228-230 (default: all)")
    ap.add_argument("--out", default=str(WORK / "pages.json"))
    args = ap.parse_args()
    doc = pymupdf.open(SRC)
    allpages = range(len(doc))
    if args.pages:
        sel = []
        for part in args.pages.split(","):
            a, _, b = part.partition("-")
            sel += range(int(a) - 1, int(b or a))
    else:
        sel = list(allpages)
    WORK.mkdir(exist_ok=True)
    symmap, conflicts = build_symbol_maps(doc, allpages)
    if conflicts:
        print("symbol ucs->gid conflicts:", dict(conflicts), file=sys.stderr)
    write_symbol_fonts(doc, symmap, WORK / "symfonts")
    vocab = build_vocab(doc, allpages)
    offs = collections.Counter()
    for pno in allpages:
        if round(doc[pno].rect.width) == P["page_width"]:
            n = header_number(page_lines(doc[pno], symmap))
            if n is not None:
                offs[pno + 1 - n] += 1
    offset = offs.most_common(1)[0][0] if offs else 0  # no printed page numbers in the header
    skip = set(P["wrapper"])
    if "manualslib" in doc[-1].get_text().lower():
        skip.add(len(doc) - 1)
    pages = [r for pno in sel if pno not in skip and (r := process_page(doc, pno, symmap, vocab, offset))]
    print(f"{join_runons(pages, vocab)} sentences continued across a column or page", file=sys.stderr)
    out = Path(args.out)
    out.write_text(json.dumps(pages, ensure_ascii=False, indent=1))
    n = sum(len(p["paras"]) for p in pages)
    t = sum(1 for p in pages for q in p["paras"] if q["translate"])
    print(f"{len(pages)} pages, {n} paragraphs, {t} to translate -> {out}")


if __name__ == "__main__":
    main()
