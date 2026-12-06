#!/usr/bin/env python3
"""Static anti-slop linter — the mechanically detectable part of ANTI-SLOP.md.

    python3 scripts/slop_lint.py page.html [more.html | dir ...]
    python3 scripts/slop_lint.py                 # every styles/*/example.html
    python3 scripts/slop_lint.py page.html --json

It reads HTML (with its inline <style> and style="" attributes) and reports
findings at the three ANTI-SLOP.md severities, in the audit format that file
defines. Exit status is 1 when any BLOCKER is found, otherwise 0.

What it can NOT judge — and does not pretend to: whether a number or a
testimonial is real, whether contrast passes once rendered (use
scripts/check_contrast.py and a browser), mobile overflow (scripts/screenshot.mjs),
hierarchy, or whether the page could belong to another product. Lines marked
VERIFY are prompts for a human, never a pass. A clean run is a floor, not a
verdict: finish the audit by hand.
"""
from __future__ import annotations

import argparse
import colorsys
import glob
import html.parser
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BLOCKER, STRONG, MINOR, VERIFY = "BLOCKER", "STRONG", "MINOR", "VERIFY"
ORDER = [BLOCKER, STRONG, MINOR, VERIFY]

# ANTI-SLOP.md › Typography › "Generic marketing copy"
GENERIC_COPY = [
    r"built for modern teams", r"transform your (?:workflow|business)",
    r"supercharge your", r"the future of \w+", r"unlock (?:the )?(?:full )?(?:power|potential)",
    r"take your \w+ to the next level", r"seamless(?:ly)? integrat", r"revolutioni[sz]e",
    r"game[- ]chang", r"all-in-one platform", r"elevate your", r"effortless(?:ly)?\b",
    r"next[- ]gen(?:eration)?\b", r"cutting[- ]edge", r"empower(?:s|ing)? (?:your )?teams?",
]
PLACEHOLDER = [r"lorem ipsum|dolor sit amet", r"\byour (?:headline|tagline|text) here\b",
               r"\bplaceholder (?:text|copy)\b", r"\bTODO\b", r"\bTBD\b"]
# Patterns that look like fabricated precision. The linter cannot know if a
# number is real; it asks.
STAT_CLAIMS = [
    r"trusted by [\d,.]+\s*[kmb+]*\+?", r"\b\d{2,3}(?:\.\d+)?% uptime",
    r"\b\d+(?:\.\d+)?\s*[x×] faster", r"\b[\d,.]+\s*[kmb]?\+ (?:teams|users|customers|companies|developers)",
    r"\b\d(?:\.\d)?/5 (?:stars|rating)", r"\bjoin [\d,.]+\s*[kmb]?\+",
]
# Pictographic emoji only — not ✓ ✗ ▲ → and other text glyphs.
EMOJI = re.compile("[\U0001F300-\U0001FAFF\U0001F000-\U0001F2FF"
                   "\u26A1\u2728\u2B50\u2705\u274C\u2764\u2615\u23F1\u23F0\u2600\u26A0\u267B\u2699]")
# "Fix, or justify in one line naming the design reason" (ANTI-SLOP.md).
# In the page:  <!-- slop-lint: justify "Gradient text" — chrome headline is the DNA's signature -->
#          or:  /* slop-lint: justify "Gradient text" — ... */
JUSTIFY = re.compile(r"slop-lint:\s*justify\s+\"([^\"]+)\"\s*(?:—|--|-|:)\s*(.+?)\s*(?:-->|\*/)", re.S)


class Page(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.css: list[str] = []
        self.text_blocks: list[tuple[str, str, int]] = []  # (tag, text, line)
        self.imgs: list[tuple[dict, int]] = []
        self.buttons: list[dict] = []
        self.has_viewport = False
        self.lang = None
        self._in_style = False
        self._stack: list[tuple[str, int, list[str]]] = []
        self._btn: dict | None = None

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        line = self.getpos()[0]
        if tag == "html":
            self.lang = a.get("lang")
        if tag == "meta" and a.get("name", "").lower() == "viewport":
            self.has_viewport = True
        if tag == "style":
            self._in_style = True
        if "style" in a:
            self.css.append(f"[inline]{{{a['style']}}}")
        if tag == "img":
            self.imgs.append((a, line))
        if tag in ("button", "a") and self._btn is None:
            self._btn = {"tag": tag, "line": line, "label": a.get("aria-label") or a.get("aria-labelledby")
                         or a.get("title"), "text": "", "img_alt": ""}
        if tag == "img" and self._btn is not None:
            self._btn["img_alt"] += a.get("alt", "")
        if tag in ("p", "h1", "h2", "h3", "h4", "li", "blockquote", "figcaption", "td", "dd", "span", "a", "button"):
            self._stack.append((tag, line, []))

    def handle_endtag(self, tag):
        if tag == "style":
            self._in_style = False
        if self._btn is not None and tag == self._btn["tag"]:
            self.buttons.append(self._btn)
            self._btn = None
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                t, line, parts = self._stack.pop(i)
                txt = " ".join("".join(parts).split())
                if txt:
                    self.text_blocks.append((t, txt, line))
                    if self._stack:  # bubble text up to the enclosing block
                        self._stack[-1][2].append(" " + txt + " ")
                break

    def handle_data(self, data):
        if self._in_style:
            self.css.append(data)
            return
        if self._stack:
            self._stack[-1][2].append(data)
        if self._btn is not None:
            self._btn["text"] += data


def hex_hue(h: str) -> tuple[float, float, float] | None:
    h = h.lstrip("#")
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h[:3])
    if len(h) not in (6, 8):
        return None
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hh, l, s = colorsys.rgb_to_hls(r, g, b)
    return hh * 360, s, l


def is_violet(hexcode: str) -> bool:
    v = hex_hue(hexcode)
    return bool(v) and 245 <= v[0] <= 290 and v[1] > 0.45 and 0.3 < v[2] < 0.8


def strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def ms(value: str) -> float:
    m = re.match(r"([\d.]+)(m?s)", value)
    if not m:
        return 0
    return float(m.group(1)) * (1 if m.group(2) == "ms" else 1000)


def lint(path: str) -> dict:
    raw = open(path, encoding="utf-8").read()
    p = Page()
    p.feed(raw)
    css = strip_css_comments("\n".join(p.css))
    css_l = css.lower()
    findings: list[dict] = []

    def add(sev, rule, detail, line=None):
        findings.append({"severity": sev, "rule": rule, "detail": detail, "line": line})

    def line_of(pattern: str) -> int | None:
        m = re.search(pattern, raw, re.I)
        return raw.count("\n", 0, m.start()) + 1 if m else None

    text = "\n".join(t for _, t, _ in p.text_blocks)
    # top-level blocks only, to avoid counting nested text twice
    visible = " ".join(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", " ", raw)).split())

    # ── BLOCKERS ────────────────────────────────────────────────────────────
    for pat in PLACEHOLDER:
        if re.search(pat, visible, re.I if pat != r"\bTODO\b" and pat != r"\bTBD\b" else 0):
            add(BLOCKER, "Placeholder copy", f"matches /{pat}/", line_of(pat))

    animated = bool(re.search(r"@keyframes|animation(?:-name)?\s*:\s*(?!none)", css_l)) \
        or bool(re.search(r"scroll-behavior\s*:\s*smooth", css_l))
    if animated and "prefers-reduced-motion" not in css_l:
        add(BLOCKER, "Animation with no prefers-reduced-motion fallback",
            "@keyframes / animation / smooth scroll present, no @media (prefers-reduced-motion) block")

    interactive = re.search(r"<(a|button|input|select|textarea|summary)\b", raw, re.I)
    focus_rules = [body for sel, body in re.findall(r"([^{}]*:focus[^{}]*)\{([^{}]*)\}", css_l)
                   if not re.search(r"outline\s*:\s*(?:none|0)\b", body)
                   or re.search(r"box-shadow|border(?:-\w+)?\s*:|text-decoration", body)]
    if interactive and not focus_rules:
        add(BLOCKER, "No :focus-visible style",
            "interactive elements exist but no :focus-visible / :focus rule draws a visible indicator")
    for m in re.finditer(r"([^{}]+)\{[^{}]*outline\s*:\s*(?:none|0)\b[^{}]*\}", css_l):
        sel = m.group(1).strip()
        body = m.group(0)
        replaced = re.search(r"box-shadow|border(?:-\w+)?\s*:|text-decoration", body.split("{", 1)[1])
        if ":focus" in sel and ":focus:not(:focus-visible)" not in sel and not replaced:
            add(BLOCKER, "Focus outline removed", f"`{sel[:60]}` sets outline: none")

    for a, line in p.imgs:
        if "alt" not in a:
            add(BLOCKER, "Image without alt", f"<img src=\"{a.get('src', '')[:40]}\">", line)

    if not p.has_viewport:
        add(BLOCKER, "No viewport meta", "mobile browsers will render a zoomed-out desktop page")

    for b in p.buttons:
        name = (b["label"] or "").strip() or b["text"].strip() or b["img_alt"].strip()
        if not name:
            sev = MINOR if b["tag"] == "button" else BLOCKER
            add(sev, "Icon-only control without aria-label" if sev == MINOR else "Link with no accessible name",
                f"<{b['tag']}> at line {b['line']} has no text, aria-label or alt", b["line"])

    # ── STRONG SMELLS ───────────────────────────────────────────────────────
    for m in re.finditer(r"(?:linear|radial|conic)-gradient\(([^;{}]*)\)", css_l):
        hexes = re.findall(r"#[0-9a-f]{3,8}\b", m.group(1))
        if sum(is_violet(h) for h in hexes) and len(hexes) >= 2:
            add(STRONG, "Purple gradient by default",
                f"gradient with violet stops: {', '.join(hexes[:4])} — must encode state/depth/brand")
            break

    violets = sorted({h for h in re.findall(r"#[0-9a-f]{6}\b", css_l)
                      if h in ("#8b5cf6", "#7c3aed", "#a78bfa", "#6d28d9", "#6366f1", "#4f46e5", "#a855f7", "#9333ea")})
    if violets:
        add(STRONG, "Framework-default violet/indigo", f"{', '.join(violets)} (Tailwind violet/indigo/purple)")

    if re.search(r"(?:-webkit-)?background-clip\s*:\s*text", css_l) and "gradient" in css_l:
        add(STRONG, "Gradient text", "background-clip: text with a gradient — needs a semantic reason")

    radii = [r.strip() for r in re.findall(r"border-radius\s*:\s*([^;}{]+)", css_l)]
    radii = [r for r in radii if not r.startswith("var(") and r not in ("0", "0px", "inherit")]
    # pills only: a 50% radius is a circle (avatar, dot), not a pill
    pills = [r for r in radii if re.match(r"(?:9{3,}|5\d{2,})(?:px|rem|em)", r)]
    if len(radii) >= 6 and len(set(radii)) == 1 and radii[0] not in ("50%",):
        add(STRONG, "Uniform radius on everything", f"all {len(radii)} border-radius values are {radii[0]}")
    if len(pills) >= 6:
        add(STRONG, "Excessive pills", f"{len(pills)} pill radii (999px)")

    for pat in GENERIC_COPY:
        m = re.search(pat, visible, re.I)
        if m:
            add(STRONG, "Generic marketing copy", f"“{m.group(0)}” — would fit any product", line_of(pat))

    fonts = re.findall(r"font-family\s*:\s*([^;}{]+)", css_l)
    first = {f.split(",")[0].strip().strip("'\"") for f in fonts if not f.strip().startswith("var(")}
    tok_fonts = re.findall(r"--font[\w-]*\s*:\s*([^;}{]+)", css_l)
    first |= {f.split(",")[0].strip().strip("'\"") for f in tok_fonts}
    first.discard("inherit")
    if first and first <= {"inter", "roboto", "system-ui", "-apple-system", "arial", "helvetica", "sans-serif"}:
        add(STRONG, "Inter/Roboto/system as the only typeface",
            f"families: {', '.join(sorted(first))} — fine only if the style DNA chose it")

    caps = [(t, ln) for tag, t, ln in p.text_blocks
            if tag == "p" and len(t.split()) >= 12 and t.upper() == t and re.search("[A-Z]", t)]
    for t, ln in caps[:3]:
        add(STRONG, "ALL-CAPS paragraph", f"“{t[:50]}…”", ln)

    emoji_blocks = [(t, ln) for tag, t, ln in p.text_blocks
                    if tag in ("h2", "h3", "h4", "li") and EMOJI.match(t.strip())]
    if len(emoji_blocks) >= 3:
        add(STRONG, "Emoji as feature icons",
            f"{len(emoji_blocks)} headings/items start with an emoji, first at line {emoji_blocks[0][1]}")

    slow = []
    for m in re.finditer(r"transition(?:-duration)?\s*:\s*([^;}{]+)", css_l):
        for v in re.findall(r"[\d.]+m?s\b", m.group(1)):
            if ms(v) >= 600:
                slow.append(v)
    if slow:
        add(STRONG, "Slow transitions", f"{', '.join(sorted(set(slow)))} — hover should be 150–250ms")

    infinite = len(re.findall(r"\binfinite\b", css_l))
    if infinite >= 4:  # one blinking cursor is a choice; four loops is "everything"
        add(STRONG, "Everything floats or pulses infinitely", f"{infinite} infinite animations")

    if re.search(r"(?:html|body)[^{]*\{[^}]*scroll-snap-type\s*:\s*y\s+mandatory", css_l) \
            or re.search(r"addEventListener\(\s*['\"](?:wheel|mousewheel)['\"][^)]*\)[\s\S]{0,200}preventDefault", raw):
        add(STRONG, "Scroll-jacking", "mandatory vertical snap on the document, or a wheel handler that cancels scrolling")

    # ── MINOR ───────────────────────────────────────────────────────────────
    marquee = re.search(r"<marquee|animation[^;]*marquee", raw, re.I)
    if marquee and "animation-play-state" not in css_l:
        add(MINOR, "Marquee that pauses for nobody", "no animation-play-state: paused on hover/focus")

    if p.lang is None or not p.lang.strip():
        add(MINOR, "No <html lang>", "screen readers guess the language (accessibility/ACCESSIBILITY.md)")

    # ── VERIFY (cannot be judged statically) ────────────────────────────────
    seen_stats = set()
    for pat in STAT_CLAIMS:
        for m in re.finditer(pat, visible, re.I):
            key = m.group(0).strip().lower()
            if key in seen_stats:
                continue
            seen_stats.add(key)
            add(VERIFY, "Statistic — real and sourced?", f"“{m.group(0).strip()}”", line_of(re.escape(m.group(0))))

    # Justifications move STRONG / MINOR hits out of the count. A BLOCKER
    # cannot be justified — ANTI-SLOP.md: "No exceptions, no justification."
    justified = []
    for rule, reason in JUSTIFY.findall(raw):
        reason = " ".join(reason.split())
        for f in findings:
            if f["severity"] in (STRONG, MINOR) and rule.lower() in f["rule"].lower() and not f.get("justified"):
                f["justified"] = reason
        justified.append({"rule": rule, "reason": reason,
                          "matched": any(f.get("justified") == reason for f in findings)})
    for j in justified:
        if not j["matched"]:
            add(MINOR, "Stale justification",
                f"“{j['rule']}” matches no open STRONG/MINOR finding — remove it (BLOCKERs cannot be justified)")

    open_ = [f for f in findings if not f.get("justified")]
    counts = {s: sum(f["severity"] == s for f in open_) for s in ORDER}
    counts["JUSTIFIED"] = len(findings) - len(open_)
    ap_ = os.path.abspath(path)
    return {"file": os.path.relpath(ap_, ROOT) if ap_.startswith(ROOT + os.sep) else path,
            "counts": counts, "findings": findings}


def report(r: dict) -> str:
    c = r["counts"]
    by = lambda sev: " · ".join(f["rule"] + (f" ({f['detail']})" if f["detail"] else "")
                                for f in r["findings"] if f["severity"] == sev and not f.get("justified"))
    lines = [f"ANTI-SLOP AUDIT  {r['file']}  (static — scripts/slop_lint.py)",
             f"BLOCKERS       {c[BLOCKER]}" + (f" — {by(BLOCKER)}" if c[BLOCKER] else ""),
             f"STRONG         {c[STRONG]}" + (f" — {by(STRONG)}" if c[STRONG] else ""),
             f"MINOR          {c[MINOR]}" + (f" — {by(MINOR)}" if c[MINOR] else "")]
    if c["JUSTIFIED"]:
        lines.append(f"JUSTIFIED      {c['JUSTIFIED']} — " + " · ".join(
            f"{f['rule']}: {f['justified']}" for f in r["findings"] if f.get("justified")))
    if c[VERIFY]:
        lines.append(f"VERIFY         {c[VERIFY]} — {by(VERIFY)}")
    if c[BLOCKER]:
        verdict = "not clear to deliver"
    elif c[STRONG] >= 3:
        verdict = "3+ STRONG — generated, not designed; return to SKILL.md step 1"
    elif c[STRONG]:
        verdict = "fix each STRONG hit or justify it in one line"
    else:
        verdict = "static floor passed — now render it and finish ANTI-SLOP.md by hand"
    if c[VERIFY] and not c[BLOCKER]:
        verdict += "; confirm every VERIFY line is real and sourced"
    lines.append(f"VERDICT        {verdict}")
    return "\n".join(lines)


def collect(paths: list[str]) -> list[str]:
    if not paths:
        return sorted(glob.glob(os.path.join(ROOT, "styles", "*", "example.html")))
    out = []
    for p in paths:
        if os.path.isdir(p):
            out += sorted(glob.glob(os.path.join(p, "**", "*.html"), recursive=True))
        else:
            out.append(p)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="*", help="HTML files or directories (default: every style example)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true", help="also fail on STRONG smells")
    args = ap.parse_args()

    files = collect(args.paths)
    if not files:
        print("slop_lint.py: no HTML files found", file=sys.stderr)
        return 2
    results = [lint(f) for f in files]
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        print("\n\n".join(report(r) for r in results))
        if len(results) > 1:
            tot = {s: sum(r["counts"][s] for r in results) for s in ORDER}
            print(f"\n{len(results)} files · {tot[BLOCKER]} blockers · {tot[STRONG]} strong · "
                  f"{tot[MINOR]} minor · {tot[VERIFY]} to verify")
    failed = any(r["counts"][BLOCKER] for r in results) or \
        (args.strict and any(r["counts"][STRONG] for r in results))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
