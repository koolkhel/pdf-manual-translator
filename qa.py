#!/usr/bin/env python3
"""Sanity checks on the translation memory.

Flags segments that are missing, have no Cyrillic, have a suspicious
length ratio (truncated or invented text), or keep English words that are
not product names / codes. With --drop, removes flagged entries from the
memory so `translate.py` retranslates them.
"""
import argparse, collections, json, re
from pathlib import Path

from translate import check, seg_src

from profiles import WORK
KEEP = set("""Mercedes Benz Mercedes-Benz MBUX me Connect SmartKey PARKTRONIC ESP ABS ASR BAS 4MATIC DISTRONIC
ATTENTION ASSIST HOLD LOW RANGE DIRECT SELECT KEYLESS-START KEYLESS GO USB Bluetooth Apple CarPlay Android
Auto Wi-Fi LED ISOFIX Top Tether AdBlue DEF SAE ACEA API MB Freigabe Approval VIN TIN GAWR GVWR GVW PSI psi
MixPre Sound Devices Kashmir Wingman MixAssist NoiseAssist Ambisonics AMBEO Sennheiser Energizer
Lithium Sony Hirose Viviana Cloud Mac iPad iPhone Windows Smart Thumbdrive Midi ISOs Mix Menu Main Aux Mic
Line Camera Timecode Locked Unlocked Off Input Inputs Output Outputs Gain
LLC Inc AG GmbH USA Canada California Hirschmann MARQUARDT Huf Baolong Schrader ECO Start Stop TEMPOMAT
SPEEDTRONIC ADR DSR PTO Sprinter Vans Group Service Booklet QR Rescue Card ESC EBD HOLD EASY-PACK TIREFIT
FCC IC ISED NHTSA DOT TPMS OBD SOS Mercedesstraße Stuttgart Hz MHz GHz kW RPM AUTO ON OFF OK""".split())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages-json", default=str(WORK / "pages.json"))
    ap.add_argument("--tm", default=str(WORK / "tm.json"))
    ap.add_argument("--drop", action="store_true", help="remove flagged entries from the memory")
    args = ap.parse_args()
    pages = json.loads(Path(args.pages_json).read_text())
    tm = json.loads(Path(args.tm).read_text())
    srcs = {seg_src(p) for pg in pages for p in pg["paras"] if p["translate"]}

    flags = collections.defaultdict(list)
    # display texts stay English and get a Russian gloss in parentheses: leave both out
    strip = lambda s: re.sub(r"<[^>]+>|⟦\d+⟧", "", re.sub(r"<c>.*?</c>(\s*\([^()]*\))?", "", s))
    for s in srcs:
        ru = tm.get(s)
        if ru is None:
            flags["missing"].append(s)
            continue
        err = check(s, ru)
        if err:
            flags[f"check: {err.split()[0]}"].append(s)
            continue
        e, r = len(strip(s)), len(strip(ru))
        lo, hi = (1.2, 6.0) if re.search(r"[\u4e00-\u9fff]", s) else (0.6, 1.8)   # Chinese is ~3x denser
        if e > (15 if lo > 1 else 40) and not (lo <= r / e <= hi):
            flags["length ratio"].append(s)
        latin = [w for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", re.sub(r"https?://\S+|\S+@\S+", "", strip(ru)))
                 if w not in KEEP and w not in strip(s).split()[:0] and not w.isupper()]
        # English words that are also in the source and not names are suspicious
        leaked = [w for w in latin if w.lower() in strip(s).lower() and w[0].islower()]
        if leaked:
            flags["english left"].append(s)

    total = sum(len(v) for v in flags.values())
    print(f"{len(srcs)} segments, {len(srcs) - len(flags['missing'])} translated, {total} flagged")
    for k, v in sorted(flags.items()):
        print(f"\n== {k}: {len(v)}")
        for s in v[:6]:
            print("  EN:", s[:140])
            if s in tm:
                print("  RU:", tm[s][:140])
    if args.drop:
        for k, v in flags.items():
            if k != "missing":
                for s in v:
                    tm.pop(s, None)
        Path(args.tm).write_text(json.dumps(tm, ensure_ascii=False, indent=1))
        print("\ndropped flagged entries; rerun translate.py to redo them")


if __name__ == "__main__":
    main()
