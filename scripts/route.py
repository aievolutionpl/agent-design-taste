#!/usr/bin/env python3
"""Route a design brief to a style — DECISION-MATRIX.md Parts 2, 3 and 5, executable.

    python3 scripts/route.py density:high audience:technical personality:precise \\
        complexity:dense-relational emotion:competence device:desktop-first

    python3 scripts/route.py --brief brief.txt      # one signal per line or space-separated
    python3 scripts/route.py ... --json             # machine-readable result
    python3 scripts/route.py --signals              # list every valid signal

Signals use the `key:value` vocabulary of styles/index.json (`signals`). The
script never guesses: an unknown key or value is an error, and a brief that
vetoes every style is reported as a contradiction, not silently resolved.

It reads only styles/index.json, so it routes exactly like an agent following
the matrix by hand. The DESIGN BRIEF it prints is a starting point: the agent
still writes the "Why not <runner-up>" line and the typography / layout lines.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INDEX = os.path.join(ROOT, "styles", "index.json")

# DECISION-MATRIX.md Part 5 — tie-breaker 1 (accessibility) and 4 (mobile)
# are approximated by each style's own scoring for those signals; the final
# fallback is Minimalism (01).
FALLBACK_ID = "01"


def load_index() -> dict:
    with open(INDEX, encoding="utf-8") as f:
        return json.load(f)


def parse_signals(tokens: list[str], vocab: dict[str, list[str]]) -> list[str]:
    signals: list[str] = []
    errors: list[str] = []
    seen_keys: dict[str, str] = {}
    for raw in tokens:
        tok = raw.strip().lower()
        if not tok or tok.startswith("#"):
            continue
        if ":" not in tok:
            errors.append(f"'{raw}' is not key:value")
            continue
        key, value = tok.split(":", 1)
        value = value.replace("/", "-").replace(" ", "-")
        if key not in vocab:
            errors.append(f"unknown signal key '{key}' (valid: {', '.join(vocab)})")
            continue
        if value not in vocab[key]:
            errors.append(f"unknown value '{value}' for {key} (valid: {', '.join(vocab[key])})")
            continue
        # personality and emotion may legitimately carry two values; every
        # other signal is a single answer.
        if key in seen_keys and key not in ("personality", "emotion"):
            errors.append(f"{key} given twice ({seen_keys[key]} and {value})")
            continue
        seen_keys[key] = value
        sig = f"{key}:{value}"
        if sig not in signals:
            signals.append(sig)
    if errors:
        raise ValueError("\n".join(errors))
    return signals


def route(index: dict, signals: list[str]) -> dict:
    styles = index["styles"]
    vetoed, survivors = [], []
    for s in styles:
        hits = [v for v in s["vetoedBy"] if v in signals]
        if hits:
            vetoed.append({"id": s["id"], "name": s["name"], "by": hits})
            continue
        parts = [(sig, s["scoring"][sig]) for sig in signals if sig in s["scoring"]]
        parts.sort(key=lambda p: (-p[1], p[0]))
        survivors.append({
            "id": s["id"], "name": s["name"], "slug": s["slug"],
            "score": sum(w for _, w in parts), "breakdown": parts,
            "supportingStyles": s["supportingStyles"],
            "densityFit": s["densityFit"],
        })

    survivors.sort(key=lambda r: (-r["score"], r["id"]))
    result: dict = {"signals": signals, "vetoed": vetoed, "ranking": survivors}

    if not survivors:
        result["contradiction"] = True
        return result

    top = survivors[0]["score"]
    tied = [r for r in survivors if r["score"] == top]
    result["tied"] = [r["id"] for r in tied] if len(tied) > 1 else []
    if len(tied) > 1:
        fallback = next((r for r in tied if r["id"] == FALLBACK_ID), None)
        result["dominant"] = (fallback or tied[0])["id"]
        result["tieNote"] = (
            "tie — apply DECISION-MATRIX.md Part 5 (accessibility, density "
            "durability, brand accommodation, mobile survivability) before "
            "accepting; "
            + ("Minimalism (01) is the stated final fallback." if fallback
               else "no tied style is the fallback, so the pick above is provisional.")
        )
    else:
        result["dominant"] = survivors[0]["id"]

    by_id = {r["id"]: r for r in survivors}
    dom = by_id[result["dominant"]]
    result["supportingCandidates"] = [
        {"id": sid, "name": by_id[sid]["name"], "score": by_id[sid]["score"]}
        for sid in dom["supportingStyles"] if sid in by_id
    ]
    density = next((s.split(":")[1] for s in signals if s.startswith("density:")), None)
    if density and density not in dom["densityFit"]:
        result["densityWarning"] = (
            f"{dom['name']} is documented for {'/'.join(dom['densityFit'])} density, "
            f"the brief says {density}"
        )
    return result


def fmt_parts(parts: list[tuple[str, int]]) -> str:
    if not parts:
        return "no matching modifiers"
    return " ".join(f"{'+' if w > 0 else '−'}{abs(w)} {sig}" for sig, w in parts)


def render(result: dict, top_n: int) -> str:
    out = ["STYLE ROUTING  (DECISION-MATRIX.md, computed from styles/index.json)", ""]
    out.append("Signals         " + (" · ".join(result["signals"]) or "none"))
    if not result["signals"]:
        out.append("                ! an empty brief routes to the fallback — answer the"
                   " Part 1 signals first")
    if result["vetoed"]:
        out.append("Vetoes applied  " + "\n                ".join(
            f"{v['name']} ({v['id']}) ← {', '.join(v['by'])}" for v in result["vetoed"]))
    else:
        out.append("Vetoes applied  none triggered")

    if result.get("contradiction"):
        out += ["", "CONTRADICTION   every style is vetoed. The brief asks for incompatible",
                "                things — name the conflicting signals to the user and",
                "                propose a trade-off. Do not pick a survivor silently."]
        return "\n".join(out)

    out.append("")
    width = max(len(f"{r['name']} ({r['id']})") for r in result["ranking"][:top_n])
    for i, r in enumerate(result["ranking"][:top_n]):
        label = f"{r['name']} ({r['id']})".ljust(width)
        out.append(f"{'Scores' if i == 0 else '':16}{label}  {r['score']:>3}   {fmt_parts(r['breakdown'])}")

    by_id = {r["id"]: r for r in result["ranking"]}
    dom = by_id[result["dominant"]]
    out += ["", f"Dominant        {dom['name']} ({dom['id']})  →  {dom['slug']}/README.md + tokens.css"]
    if result.get("tieNote"):
        out.append(f"                ! {result['tieNote']}")
    if result.get("densityWarning"):
        out.append(f"                ! {result['densityWarning']}")
    runner = next((r for r in result["ranking"] if r["id"] != dom["id"]), None)
    if runner:
        out.append(f"Runner-up       {runner['name']} ({runner['id']}), {runner['score']} — "
                   f"write the 'Why not {runner['name'].split(' /')[0]}' line yourself")
    sup = result["supportingCandidates"]
    out.append("Supporting      " + ("optional, from: " + " · ".join(
        f"{s['name']} ({s['id']})" for s in sup) if sup else "none allowed by the dominant style"))
    out += ["", "Load exactly one style DNA. Then: TYPOGRAPHY → LAYOUT → TOKENS (SKILL.md)."]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("signals", nargs="*", help="key:value brief signals")
    ap.add_argument("--brief", help="file with signals (whitespace or newline separated, # comments)")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--top", type=int, default=5, help="how many ranked styles to print (default 5)")
    ap.add_argument("--signals", dest="list_signals", action="store_true", help="list valid signals")
    args = ap.parse_args()

    index = load_index()
    vocab = index["signals"]
    if args.list_signals:
        for k, vals in vocab.items():
            print(f"{k:12} {' · '.join(vals)}")
        return 0

    tokens = list(args.signals)
    if args.brief:
        with open(args.brief, encoding="utf-8") as f:
            for line in f:
                tokens += line.split("#", 1)[0].split()
    try:
        signals = parse_signals(tokens, vocab)
    except ValueError as e:
        print(f"route.py: {e}", file=sys.stderr)
        return 2

    result = route(index, signals)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(render(result, max(1, args.top)))
    return 3 if result.get("contradiction") else 0


if __name__ == "__main__":
    sys.exit(main())
