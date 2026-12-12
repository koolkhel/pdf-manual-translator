#!/usr/bin/env python3
"""Translate extracted paragraphs EN->RU with a local OpenAI-compatible LLM.

Reads work/pages.json, writes the translation memory work/tm.json
({source: russian}). Identical sources are translated once. Batches of
consecutive paragraphs go out as a JSON object; each answer is checked for
the ⟦n⟧ icon placeholders and <b> tags before it is accepted.
"""
import argparse, collections, json, re, sys, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

from profiles import DOC, HERE, P, WORK

TM_PATH = WORK / "tm.json"
GLOSSARY = HERE / P["glossary"]

SYSTEMS = {"sprinter": """You translate a Mercedes-Benz Sprinter (2024, US edition) Operator's Manual from English into Russian.

Write the way an official Mercedes-Benz Russian Руководство по эксплуатации reads: precise, neutral, technical; address the reader with lowercase «вы»; instructions use the imperative («Отрегулируйте сиденье…»). Translate meaning, not word order, but never add or drop information. Keep Russian concise — the text must fit the same space as the English.

Input: a JSON object of numbered segments. Output: ONLY a JSON object with exactly the same keys, each value the Russian translation of that segment. No comments, no markdown.

Rules for every segment:
1. ⟦1⟧, ⟦2⟧, … are icons/buttons drawn inline. Keep every placeholder exactly once, unchanged, at the matching place in the Russian sentence. Never translate, renumber, or drop them.
2. <b>…</b> marks bold text (terms, labels). Keep the same number of <b>…</b> pairs around the corresponding Russian words.
3. A segment may be a fragment (table cell, heading, list item). Translate it as a fragment; don't complete it. Start with a capital letter exactly when the English segment does.
4. Keep unchanged: part numbers, model codes, tire sizes (LT215/85R16 115/112Q), radio approval numbers, URLs, e-mail addresses, company names (Hirschmann, MARQUARDT), product names (MBUX, Mercedes me, SmartKey, PARKTRONIC, ESP®, 4MATIC) and the abbreviations GAWR, GVWR, GVW, TIN, PSI, VIN. When the English spells an abbreviation out, translate the spelled-out words: "GAWR (Gross Axle Weight Rating)" → «GAWR (допустимая нагрузка на ось)».
5. Units: kg→кг, km/h→км/ч, mph→миль/ч, kPa→кПа, bar→бар, lbs→фунт., in→дюйм., mm→мм, °C/°F unchanged, psi unchanged. Keep every number's value; write decimals with a comma as Russian does (4.5 → 4,5), but never touch digits inside codes, part numbers or tire sizes.
6. "(⟦1⟧ page 32)" → "(⟦1⟧ стр. 32)". Quotation marks → «…».
7. Signal words: DANGER→ОПАСНОСТЬ, WARNING→ПРЕДУПРЕЖДЕНИЕ, CAUTION→ОСТОРОЖНО, NOTE→ВНИМАНИЕ.
8. Each request may come with glossary entries for terms in that batch. Use those Russian terms whenever the English term occurs (inflect them as Russian grammar requires).
9. <c>…</c> marks text exactly as the vehicle shows it on its displays and controls (display messages, menu items, button labels). The vehicle shows it in English, so copy the text inside <c>…</c> unchanged, in English, and right after </c> add its Russian translation in parentheses; build the Russian sentence around it: "The <c>Engine Oil Level OK</c> message appears." → «Появляется сообщение <c>Engine Oil Level OK</c> (Уровень масла в норме).» Add no translation after all-capital labels, numbers and units (OFF, AUTO, P, 22 °C).
""",

"mixpre": """You translate the Sound Devices MixPre II Series User Guide (portable multichannel audio recorders, mixers and USB audio interfaces) from English into Russian.

Write the way a professional Russian manual for studio and location-sound equipment reads: precise, neutral, technical, with standard Russian pro-audio terminology; address the reader with lowercase «вы»; instructions use the imperative («Нажмите…», «Выберите…»). Translate meaning, not word order, but never add or drop information. Keep Russian concise — the text must fit the same space as the English.

Input: a JSON object of numbered segments. Output: ONLY a JSON object with exactly the same keys, each value the Russian translation of that segment. No comments, no markdown.

Rules for every segment:
1. <b>…</b> marks bold text (headings, run-in labels). Keep the same number of <b>…</b> pairs around the corresponding Russian words. A heading written in capitals stays in capitals.
2. A segment may be a fragment (table cell, heading, list item, a label next to a picture, one line of a specification list, a contents entry). Translate it as a fragment; don't complete it. Start with a capital letter exactly when the English segment does.
3. The MixPre shows its screen in English. Text exactly as the screen shows it stays in English, unchanged: menu paths (Main Menu > Outputs, Menu > Timecode > TC Mode), names of menus, settings and options (Aux In Mode, Camera Gain, Locked, Unlocked*, ISOs & Mix). Physical controls and connectors (Power LED, Headphone Knob, XLR inputs) are translated.
4. Keep unchanged: model and accessory names (MixPre-3 II, MixPre-10 II, MX-4AA, MX-PSU, XL-WPH3), product and company names (Sound Devices, Kashmir, Wingman, MixAssist, NoiseAssist, Sennheiser AMBEO, Energizer, X-Keys, Viviana Cloud), connector, port and format names (XLR, TRS, USB-A, USB-C, HDMI, SD, SDXC, WAV, LTC, MIDI, ASIO), version numbers (v7.10), keyboard keys and shortcuts (Ctrl+V, MIC+HP), URLs, e-mail addresses, phone and patent numbers.
5. Units: Hz→Гц, kHz→кГц, dB→дБ (dBu→дБu, dBV→дБV, dBFS→дБFS), V→В, mA→мА, W→Вт, mW→мВт, ohm→Ом, ms→мс, GB→ГБ, mm→мм, kg→кг, oz.→унц., inch→дюйм. Keep every number's value; write decimals with a comma as Russian does (44.1 kHz → 44,1 кГц, 0.005% → 0,005%), but never touch digits in model names, versions, codes, frame rates written as names (29.97DF) or patent numbers.
6. Quotation marks → «…». A cross-reference to a section (See Transport.) names the section in Russian the way its heading is translated.
7. Warning! → Внимание!; Note → Примечание. An asterisk (*) marks the factory default: keep it where it is.
8. ⟦1⟧, ⟦2⟧, … are icons drawn inline ("Tap ⟦1⟧ to…"). Keep every placeholder exactly once, unchanged, at the matching place in the Russian sentence.
9. Each request may come with glossary entries for terms in that batch. Use those Russian terms whenever the English term occurs (inflect them as Russian grammar requires).
""",

"sv680": """You translate the Inovance SV680P-INT servo drive user guide (chapter «Синхронизация портала», gantry synchronization) from Simplified Chinese into Russian.

Write the way a Russian technical manual for industrial servo drives reads: precise, neutral, technical, with standard Russian motion-control terminology; instructions are imperative («Установите H14.21 = 1»). Translate meaning, not word order, but never add or drop information. Keep Russian as concise as you can: it must fit the space of the Chinese, and Russian is much longer.

Input: a JSON object of numbered segments. Output: ONLY a JSON object with exactly the same keys, each value the Russian translation of that segment. No comments, no markdown.

Rules for every segment:
1. <b>…</b> marks bold text (headings, run-in labels). Keep the same number of <b>…</b> pairs around the corresponding Russian words.
2. A segment may be a fragment (table cell, heading, list item, a label in a wiring diagram, a caption). Translate it as a fragment; don't complete it.
3. Keep exactly as written: parameter (function code) numbers and values (H14.21, H0b.17, H32.01=1, H08.00~H08.02, 6064h, (6064)), error codes (E601.4), connectors, pins and signal names (CN2, CN7, PS1+/DATA+, HALL_U+, GND, PE, DI, DO, RS485), model and software names (SV680-INT, SV680P, InoServoShop), every number, formula and math sign. Do not convert decimal points.
4. The output must not contain any Chinese characters or full-width punctuation: ，→ ,  。→ .  ：→ :  ；→ ;  （）→ ()  、→ ,  “”→ «». Keep ~ between parameter codes (H14.26~H14.33).
5. Cross-references: 第502页“13-3 龙门同步控制方案” → стр. 502 «13-3 Схемы управления синхронизацией портала»; 图13-1 → Рис. 13-1; 表13–1 → Табл. 13–1; 说明 → Примечание; 方案1 → Схема 1.
6. Units: mm→мм, rpm→об/мин, ms→мс, s→с, V→В, mA→мА, Hz→Гц.
7. Each request may come with glossary entries for terms in that batch. Use those Russian terms whenever the Chinese term occurs (inflect them as Russian grammar requires).
""",
}
SYSTEM = SYSTEMS[DOC]


def load_glossary():
    """[(regex, 'en → ru')] — the regex finds the term (plural too)."""
    rows = []
    if GLOSSARY.exists():
        for line in GLOSSARY.read_text().splitlines():
            if line.strip() and not line.startswith("#") and "\t" in line:
                en, ru = (x.strip() for x in line.split("\t", 1))
                words = [re.escape(w) for w in en.split()]
                words[-1] += r"(?:s|es)?"
                rx = re.compile(r"(?<![A-Za-z])" + r"[\s\-]+".join(words) + r"(?![A-Za-z])", re.I)
                rows.append((rx, f"- {en} → {ru}"))
    return rows


def glossary_for(glossary, texts):
    blob = "\n".join(re.sub(r"<[^>]+>", "", t) for t in texts)
    return [line for rx, line in glossary if rx.search(blob)]


PH = re.compile(r"⟦\d+⟧")


def seg_src(p):
    """The source string translated for a paragraph (a run-on sentence is
    translated together with its continuation)."""
    return p["joint"]["src"] if "joint" in p else p["src"]


CJK = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")


def check(src, ru):
    if not isinstance(ru, str) or not ru.strip():
        return "empty"
    if CJK.search(ru):
        return "chinese left"                        # the Russian fonts have no CJK glyphs
    if collections.Counter(PH.findall(src)) != collections.Counter(PH.findall(ru)):
        return f"placeholders {PH.findall(src)} vs {PH.findall(ru)}"
    for tag in ("<b>", "</b>", "<c>", "</c>"):
        if src.count(tag) != ru.count(tag):
            return f"tag {tag} {src.count(tag)} vs {ru.count(tag)}"
    ui = re.compile(r"<c>(.*?)</c>")
    norm = lambda t: re.sub(r"<[^>]+>|\s+", "", t)
    if collections.Counter(map(norm, ui.findall(src))) != collections.Counter(map(norm, ui.findall(ru))):
        return "display text inside <c> changed"
    # display text that is a plain label (OFF, AUTO) needs no Russian
    bare = ui.sub(lambda m: "" if re.fullmatch(r"[A-Z0-9\s\-–./°%+:]*", m.group(1)) else m.group(1), src)
    if (re.search(r"[A-Za-z]{3,}", bare) or CJK.search(bare)) and not re.search(r"[А-Яа-яЁё]", ru):
        # nothing Cyrillic: fine only for codes/names that stay as they are
        short_name = len(re.sub(r"<[^>]+>", "", src)) <= 20 and not re.search(r"\b[a-z]{3,}", ru)
        if ru.strip() != src.strip() and not short_name:
            return "no cyrillic"
    return None


def parse_json(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < 0:
        raise ValueError("no JSON object in reply")
    return json.loads(text[a:b + 1])


class Client:
    def __init__(self, url, model, think, timeout=900):
        self.url, self.model, self.think, self.timeout = url, model, think, timeout
        self.stats = collections.Counter()
        self.lock = threading.Lock()

    def ask(self, system, user, n_keys):
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": 0.2,
            "max_tokens": 16000,
            "stream": False,
        }
        if not self.think:
            body["chat_template_kwargs"] = {"enable_thinking": False}
            body["reasoning_effort"] = "none"
        t = time.time()
        r = requests.post(self.url, json=body, timeout=self.timeout)
        r.raise_for_status()
        j = r.json()
        u = j.get("usage", {})
        with self.lock:
            self.stats["requests"] += 1
            self.stats["prompt_tokens"] += u.get("prompt_tokens", 0)
            self.stats["completion_tokens"] += u.get("completion_tokens", 0)
            self.stats["reasoning_tokens"] += (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
            self.stats["seconds"] += time.time() - t
        return j["choices"][0]["message"].get("content") or ""


def translate_batch(client, system, batch, context, glossary=()):
    """batch: list of source strings. Returns {src: ru} for the good ones."""
    payload = {str(i + 1): s for i, s in enumerate(batch)}
    terms = glossary_for(glossary, batch)
    user = ""
    if terms:
        user += "Glossary for this batch:\n" + "\n".join(terms) + "\n\n"
    if context:
        user += f"Section: {context}\n\n"
    user += "Translate:\n" + json.dumps(payload, ensure_ascii=False, indent=0)
    good, bad = {}, {}
    try:
        out = parse_json(client.ask(system, user, len(batch)))
    except Exception as e:                          # noqa: BLE001
        return good, {s: f"reply: {e}" for s in batch}
    for i, s in enumerate(batch):
        ru = out.get(str(i + 1))
        err = check(s, ru)
        if err:
            bad[s] = err
        else:
            good[s] = ru.strip()
    return good, bad


def make_batches(items, max_items, max_chars):
    batches, cur, chars, ctx = [], [], 0, None
    for src, c in items:
        if cur and (len(cur) >= max_items or chars + len(src) > max_chars or c != ctx):
            batches.append((ctx, cur))
            cur, chars = [], 0
        cur.append(src)
        chars += len(src)
        ctx = c
    if cur:
        batches.append((ctx, cur))
    return batches


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:1234/v1/chat/completions")
    ap.add_argument("--model", default="qwen-tr")
    ap.add_argument("--think", action="store_true", help="let the model reason first")
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--chars", type=int, default=2500)
    ap.add_argument("--pages-json", default=str(WORK / "pages.json"))
    ap.add_argument("--tm", default=str(TM_PATH), help="translation memory file")
    ap.add_argument("--redo", action="store_true", help="ignore existing translations")
    args = ap.parse_args()

    pages = json.loads(Path(args.pages_json).read_text())
    tm_path = Path(args.tm)
    tm = {} if args.redo or not tm_path.exists() else json.loads(tm_path.read_text())

    # unique sources in document order, with the running header as context
    items, seen = [], set()
    for pg in pages:
        ctx = next((p["src"] for p in pg["paras"] if p["kind"] == "header"), "")
        for p in pg["paras"]:
            s = seg_src(p)
            if p["translate"] and s not in seen and s not in tm:
                seen.add(s)
                items.append((s, ctx))
    print(f"{len(items)} segments to translate ({len(tm)} already in memory)", flush=True)
    if not items:
        return

    system = SYSTEM
    glossary = load_glossary()
    client = Client(args.url, args.model, args.think)
    batches = make_batches(items, args.batch, args.chars)
    failed = {}
    lock = threading.Lock()
    t0 = time.time()

    def save():
        tmp = tm_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(tm, ensure_ascii=False, indent=1))
        tmp.replace(tm_path)

    def run(ctx, batch):
        good, bad = translate_batch(client, system, batch, ctx, glossary)
        # retry failures one by one, twice
        for _ in range(2):
            if not bad:
                break
            retry, bad = list(bad), {}
            for s in retry:
                g, b = translate_batch(client, system, [s], ctx, glossary)
                good.update(g)
                bad.update(b)
        with lock:
            tm.update(good)
            failed.update(bad)
            save()
        return len(good), len(bad)

    done = 0
    with ThreadPoolExecutor(args.parallel) as ex:
        futs = [ex.submit(run, c, b) for c, b in batches]
        for f in as_completed(futs):
            g, b = f.result()
            done += 1
            el = time.time() - t0
            print(f"[{done}/{len(batches)}] +{g} ok, {b} failed  {el:.0f}s  "
                  f"tok in/out/think {client.stats['prompt_tokens']}/{client.stats['completion_tokens']}"
                  f"/{client.stats['reasoning_tokens']}", flush=True)
    if failed:
        (WORK / "failed.json").write_text(json.dumps(failed, ensure_ascii=False, indent=1))
        print(f"{len(failed)} segments failed -> {WORK / 'failed.json'}", file=sys.stderr)
    print(f"done in {time.time() - t0:.0f}s; output tokens/s (aggregate): "
          f"{client.stats['completion_tokens'] / max(time.time() - t0, 1):.1f}")


if __name__ == "__main__":
    main()
