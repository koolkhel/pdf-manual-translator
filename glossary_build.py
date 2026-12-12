#!/usr/bin/env python3
"""Propose glossary terms: frequent technical n-grams from the manual,
translated by the local model in one consistent pass.

Writes <work>/glossary_candidates.tsv (English, count, Russian) for review;
reviewed lines are merged into the profile's glossary by hand.
"""
import collections, json, re, sys

import requests

from profiles import WORK

STOP = set("""a an the and or of to in on for with without by from at as is are be been was were it its this that
these those you your if when then than can may must not no do does will would should could has have had
which who what how all any each other such only also into out up down off over under about after before
during while there here more most very so but per via both either neither one two three see page following
example particular e.g i.e etc order case same new using use used""".split())


JUNK = set("e g km h mph lbs kg t WARNING NOTE DANGER CAUTION due make sure again always away switched "
           "possible available immediately".split())


def segments():
    pages = json.loads((WORK / "pages.json").read_text())
    seen = set()
    for pg in pages:
        for p in pg["paras"]:
            if p["translate"] and p["src"] not in seen:
                seen.add(p["src"])
                yield re.sub(r"<[^>]+>|⟦\d+⟧", " ", p["src"])


def candidates(max_terms=420):
    cnt = collections.Counter()
    for s in segments():
        words = re.findall(r"[A-Za-z][A-Za-z\-']*[A-Za-z]|[A-Za-z]", s)
        seen_here = set()
        for n in (1, 2, 3, 4):
            for i in range(len(words) - n + 1):
                g = words[i:i + n]
                if g[0].lower() in STOP or g[-1].lower() in STOP:
                    continue
                if any(w.lower() in {"you", "your", "must", "not"} for w in g):
                    continue
                key = " ".join(w if w.isupper() and len(w) > 1 else w.lower() for w in g)
                if key not in seen_here:
                    seen_here.add(key)
                    cnt[key] += 1
    # prefer multi-word technical phrases; single words only if frequent
    scored = []
    for k, c in cnt.items():
        n = k.count(" ") + 1
        if n == 1:
            continue                                  # the model knows plain words
        if c < 4 or set(k.split()) & JUNK:
            continue
        scored.append((c * (1.0 + 0.6 * (n - 1)), k, c))
    scored.sort(reverse=True)
    # drop sub-phrases that almost always occur inside a longer kept phrase
    kept = []
    for _, k, c in scored:
        if any(k in kk and c <= cc * 1.15 for kk, cc in kept):
            continue
        kept.append((k, c))
        if len(kept) >= max_terms:
            break
    return kept


PROMPT = """You are building the terminology glossary for the Russian translation of the Mercedes-Benz Sprinter (2024, US edition) Operator's Manual.
For each English term give the Russian term an official Mercedes-Benz Russian Руководство по эксплуатации would use: standard Russian automotive terminology, nominative case, lowercase unless it is a proper name. Keep product names and abbreviations as they are (MBUX, SmartKey, ESP®, ABS, PARKTRONIC, 4MATIC, Mercedes me). If a term is not really terminology (generic phrase), still translate it plainly.
Answer ONLY with a JSON object mapping each English term exactly as given to its Russian term.

Terms:
"""


def ask(terms, url="http://localhost:1234/v1/chat/completions", model="qwen-tr"):
    body = {"model": model, "temperature": 0.1, "max_tokens": 8000,
            "chat_template_kwargs": {"enable_thinking": False}, "reasoning_effort": "none",
            "messages": [{"role": "user", "content": PROMPT + "\n".join(terms)}]}
    r = requests.post(url, json=body, timeout=900)
    r.raise_for_status()
    txt = r.json()["choices"][0]["message"]["content"]
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt.strip())
    return json.loads(txt[txt.find("{"): txt.rfind("}") + 1])


def main():
    terms = candidates()
    print(f"{len(terms)} candidate terms", file=sys.stderr)
    out = {}
    for i in range(0, len(terms), 60):
        chunk = [t for t, _ in terms[i:i + 60]]
        out.update(ask(chunk))
        print(f"  {min(i + 60, len(terms))}/{len(terms)}", file=sys.stderr)
    with open(WORK / "glossary_candidates.tsv", "w") as f:
        for t, c in terms:
            f.write(f"{t}\t{c}\t{out.get(t, '')}\n")


if __name__ == "__main__":
    main()
