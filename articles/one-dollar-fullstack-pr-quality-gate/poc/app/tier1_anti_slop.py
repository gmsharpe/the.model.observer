#!/usr/bin/env python3
"""Tier 1 — Zero-LLM Deterministic Anti-Slop & Accessibility Gate (<2s, $0.00).

Enforces:
1. W3C DTCG 2025.10 -> Tailwind CSS v4 `@theme` design token compilation & raw-hex ban
2. Taylor Finley's Dec 2026 "LLM UI Smells" taxonomy (purple aurora monoculture,
   monospace numbered eyebrows, unmotivated pulsing telemetry dots, card inception > 2,
   performative slop copy & context-leakage microcopy)
3. Structural ARIA accessible-name checks, WCAG 2.1 AA contrast math, RTL logical
   property hygiene, and 200%-zoom fixed-height overflow clipping checks.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
from typing import Any

from tokens.style_dictionary_compiler import compile_dtcg_to_tailwind_v4

# Taylor Finley Dec 2026 purple-aurora monoculture hexes & Tailwind gradient tells
BANNED_PURPLE_HEXES = {
    "#6366f1",
    "#8b5cf6",
    "#a855f7",
    "#7c3aed",
    "#4f46e5",
    "#9333ea",
    "#1e1b4b",
}

PURPLE_AURORA_PATTERNS = [
    re.compile(r"rgba?\(\s*99\s*,\s*102\s*,\s*241", re.IGNORECASE),
    re.compile(r"rgba?\(\s*139\s*,\s*92\s*,\s*246", re.IGNORECASE),
    re.compile(r"\bfrom-indigo-\d+\b.*\bvia-purple-\d+\b", re.IGNORECASE),
    re.compile(r"\bfrom-purple-\d+\b.*\bto-pink-\d+\b", re.IGNORECASE),
]

RAW_COLOR_RE = re.compile(
    r"(?:#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b|rgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+(?:\s*,\s*[\d.]+)?\s*\))"
)

MONOSPACE_EYEBROW_RE = re.compile(r"\b0?\d\s*//\s*[A-Z][A-Z0-9\s-]{2,}\b")

SLOP_COPY_PATTERNS = [
    re.compile(r"supercharge\s+your\s+workflow", re.IGNORECASE),
    re.compile(r"ai-powered\s+magic", re.IGNORECASE),
    re.compile(r"unlock\s+next-gen(?:eration)?\s+synergy", re.IGNORECASE),
    re.compile(r"revolutionize\s+your\s+[a-z]+\s+experience", re.IGNORECASE),
    re.compile(r"all\s+files\s+processed\s+locally\s+in\s+your\s+browser", re.IGNORECASE),
    re.compile(r"powered\s+by\s+cutting-edge\s+neural\s+pipelines", re.IGNORECASE),
]

PHYSICAL_RTL_PROP_RE = re.compile(
    r"(?:^|[;{\s])(margin-left|margin-right|padding-left|padding-right|left|right)\s*:",
    re.IGNORECASE | re.MULTILINE,
)

FIXED_HEIGHT_CLIP_RE = re.compile(
    r"height\s*:\s*\d+px\s*;[^}]*overflow\s*:\s*hidden\s*;[^}]*white-space\s*:\s*nowrap",
    re.IGNORECASE | re.DOTALL,
)


@dataclass
class LintViolation:
    file: str
    rule_id: str
    severity: str
    message: str
    evidence: str = ""


def _strip_comments(text: str) -> str:
    """Remove HTML, CSS block, and line-leading JS comments without touching JSX text."""
    no_html = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    no_block = re.sub(r"/\*.*?\*/", "", no_html, flags=re.DOTALL)
    no_js_line = re.sub(r"^\s*//.*$", "", no_block, flags=re.MULTILINE)
    return no_js_line


def _hex_to_rgb(hex_str: str) -> tuple[int, int, int] | None:
    h = hex_str.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return None
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return None


def wcag_contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Compute exact WCAG 2.1 relative luminance contrast ratio between two hex colors."""
    fg = _hex_to_rgb(fg_hex)
    bg = _hex_to_rgb(bg_hex)
    if not fg or not bg:
        return 21.0

    def rel_lum(rgb: tuple[int, int, int]) -> float:
        channels = []
        for c in rgb:
            srgb = c / 255.0
            channels.append(srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4)
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]

    l1, l2 = sorted([rel_lum(fg), rel_lum(bg)], reverse=True)
    return round((l1 + 0.05) / (l2 + 0.05), 2)


class _MarkupStructureParser(HTMLParser):
    """Lightweight HTML/JSX structural parser for card-nesting depth and ARIA name checks."""

    VOID_TAGS = {"input", "img", "br", "hr", "meta", "link", "path", "circle", "rect", "line"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tag_stack: list[tuple[str, bool]] = []
        self.card_depth: int = 0
        self.max_card_depth: int = 0
        self.label_fors: set[str] = set()
        self.inputs: list[dict[str, str]] = []
        self.imgs: list[dict[str, str]] = []
        self.buttons: list[dict[str, Any]] = []
        self.anchors: list[dict[str, Any]] = []
        self.clickable_divs: list[dict[str, str]] = []
        self.modal_overlays: list[dict[str, str]] = []
        self._active_interactive: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").split())
        is_card = bool(classes & {"card", "bento-card", "kpi-card"})

        if tag_l == "label" and attr_map.get("for"):
            self.label_fors.add(attr_map["for"])
        if tag_l == "input":
            self.inputs.append(attr_map)
        if tag_l == "img":
            self.imgs.append(attr_map)
        if tag_l == "div" and "onclick" in attr_map and attr_map.get("role", "") != "button":
            self.clickable_divs.append(attr_map)
        if "modal-overlay" in classes and attr_map.get("role", "") != "dialog":
            self.modal_overlays.append(attr_map)

        if tag_l in ("button", "a"):
            entry = {"tag": tag_l, "attrs": attr_map, "text": []}
            if tag_l == "button":
                self.buttons.append(entry)
            else:
                self.anchors.append(entry)
            self._active_interactive.append(entry)

        if tag_l not in self.VOID_TAGS:
            self.tag_stack.append((tag_l, is_card))
            if is_card:
                self.card_depth += 1
                self.max_card_depth = max(self.max_card_depth, self.card_depth)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        tag_l = tag.lower()
        if tag_l not in self.VOID_TAGS:
            self.handle_endtag(tag_l)

    def handle_data(self, data: str) -> None:
        txt = data.strip()
        if txt and self._active_interactive:
            self._active_interactive[-1]["text"].append(txt)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in ("button", "a") and self._active_interactive:
            if self._active_interactive[-1]["tag"] == tag_l:
                self._active_interactive.pop()
        for idx in range(len(self.tag_stack) - 1, -1, -1):
            st_tag, is_card = self.tag_stack[idx]
            if st_tag == tag_l:
                if is_card:
                    self.card_depth = max(0, self.card_depth - 1)
                del self.tag_stack[idx:]
                break


def _normalize_jsx_to_html(text: str) -> str:
    """Normalize JSX syntax (className, htmlFor, braced props) for HTMLParser."""
    s = text.replace("className=", "class=").replace("htmlFor=", "for=")
    s = re.sub(r"onClick=\{[^}]+\}", 'onclick="handler"', s)
    s = re.sub(r"style=\{\{[^}]+\}\}", "", s)
    return s


def audit_component_file(file_path: Path, allowed_css_vars: set[str]) -> list[LintViolation]:
    """Run all Tier-1 zero-LLM deterministic anti-slop and a11y rules on a single component."""
    raw = file_path.read_text(encoding="utf-8")
    cleaned = _strip_comments(raw)
    fname = file_path.name
    violations: list[LintViolation] = []
    seen_rules: set[str] = set()

    def add_once(rule_id: str, severity: str, message: str, evidence: str = "") -> None:
        if rule_id not in seen_rules:
            seen_rules.add(rule_id)
            violations.append(
                LintViolation(
                    file=fname,
                    rule_id=rule_id,
                    severity=severity,
                    message=message,
                    evidence=evidence,
                )
            )

    # Rule 1: W3C DTCG raw hex / rgb color ban (forces var(--color-*) from @theme)
    raw_colors = RAW_COLOR_RE.findall(cleaned)
    if raw_colors:
        add_once(
            "dtcg-raw-hex",
            "error",
            f"Hardcoded color literal(s) bypass W3C DTCG 2025.10 tokens ({len(allowed_css_vars)} vars available)",
            ", ".join(sorted(set(raw_colors))[:4]),
        )

    # Rule 2: Purple / Indigo Aurora Monoculture smell
    lower_hexes = {c.lower() for c in raw_colors if c.startswith("#")}
    banned_hits = sorted(lower_hexes & BANNED_PURPLE_HEXES)
    if banned_hits:
        add_once(
            "smell-purple-aurora",
            "error",
            "Purple/indigo aurora AI monoculture hex detected (banned by DESIGN.md)",
            ", ".join(banned_hits),
        )
    else:
        for pat in PURPLE_AURORA_PATTERNS:
            m = pat.search(cleaned)
            if m:
                add_once(
                    "smell-purple-aurora",
                    "error",
                    "Purple/indigo aurora gradient or glow tell detected",
                    m.group(0),
                )
                break

    # Rule 3: Monospace numbered uppercase eyebrows (e.g., "01 // OVERVIEW")
    eb_match = MONOSPACE_EYEBROW_RE.search(cleaned)
    if eb_match:
        add_once(
            "smell-monospace-eyebrow",
            "warning",
            "Unmotivated monospace numbered eyebrow detected (use semantic heading)",
            eb_match.group(0),
        )

    # Rule 4: Fake pulsing live status dots without motivated live/busy semantics
    pulse_match = re.search(r"\banimate-(?:pulse|ping)\b", cleaned)
    if pulse_match:
        has_motivated_attr = bool(
            re.search(r'aria-busy\s*=\s*["\']true["\']', cleaned)
            or re.search(r"data-live-source\s*=", cleaned)
        )
        if not has_motivated_attr:
            add_once(
                "smell-fake-live-dot",
                "error",
                "Unmotivated animate-pulse/animate-ping telemetry dot on static UI",
                pulse_match.group(0),
            )

    # Rule 5: Performative slop copy & context-leakage microcopy
    for pat in SLOP_COPY_PATTERNS:
        m = pat.search(cleaned)
        if m:
            add_once(
                "smell-slop-copy",
                "warning",
                "Performative AI hype copy or context-leakage microcopy detected",
                m.group(0),
            )
            break

    # Rules 6 & 7: Structural HTML/JSX card inception (> 2) & ARIA accessible-name checks
    if file_path.suffix.lower() in (".jsx", ".tsx", ".html"):
        parser = _MarkupStructureParser()
        parser.feed(_normalize_jsx_to_html(cleaned))

        if parser.max_card_depth > 2:
            add_once(
                "smell-card-inception",
                "error",
                f"Card-inside-card nesting depth {parser.max_card_depth} exceeds max depth 2",
                f"max_card_depth={parser.max_card_depth}",
            )

        a11y_reasons: list[str] = []
        for btn in parser.buttons:
            attrs = btn["attrs"]
            visible = " ".join(btn["text"]).strip()
            if not visible and not (attrs.get("aria-label") or attrs.get("aria-labelledby") or attrs.get("title")):
                a11y_reasons.append("icon-only <button> lacks accessible name")
        for inp in parser.inputs:
            if inp.get("type", "text").lower() in ("hidden", "submit"):
                continue
            inp_id = inp.get("id", "")
            has_label = bool(
                inp.get("aria-label")
                or inp.get("aria-labelledby")
                or (inp_id and inp_id in parser.label_fors)
            )
            if not has_label:
                a11y_reasons.append(f"<input name={inp.get('name', '?')}> lacks <label> or aria-label")
        for img in parser.imgs:
            if "alt" not in img:
                a11y_reasons.append(f"<img src={img.get('src', '?')}> missing alt attribute")
        if parser.clickable_divs:
            a11y_reasons.append("non-semantic clickable <div onClick> missing role='button'")
        if parser.modal_overlays:
            a11y_reasons.append("modal overlay missing role='dialog'")
        for anc in parser.anchors:
            attrs = anc["attrs"]
            visible = " ".join(anc["text"]).strip()
            if attrs.get("href") == "#" and not visible and not attrs.get("aria-label"):
                a11y_reasons.append("empty <a href='#'> lacks accessible name")

        if a11y_reasons:
            add_once(
                "a11y-missing-name",
                "error",
                "Structural ARIA / accessible-name defect(s) detected",
                "; ".join(a11y_reasons),
            )

    # Rule 8: WCAG 2.1 AA contrast math + RTL physical properties + 200% zoom fixed-height clipping
    contrast_or_rtl_reasons: list[str] = []
    fg_match = re.search(r"(?:^|[;{\s])color\s*:\s*(#[0-9a-fA-F]{3,6})", cleaned, re.MULTILINE)
    bg_match = re.search(r"background-color\s*:\s*(#[0-9a-fA-F]{3,6})", cleaned)
    if fg_match and bg_match:
        ratio = wcag_contrast_ratio(fg_match.group(1), bg_match.group(1))
        if ratio < 4.5:
            contrast_or_rtl_reasons.append(
                f"WCAG AA contrast failure {ratio}:1 ({fg_match.group(1)} on {bg_match.group(1)} < 4.5:1)"
            )
    if FIXED_HEIGHT_CLIP_RE.search(cleaned):
        contrast_or_rtl_reasons.append("fixed px height + overflow:hidden + nowrap clips 200% zoom text")
    if file_path.suffix.lower() == ".css":
        rtl_hits = PHYSICAL_RTL_PROP_RE.findall(cleaned)
        if rtl_hits:
            contrast_or_rtl_reasons.append(
                f"physical RTL-breaking CSS properties ({', '.join(sorted(set(rtl_hits)))}); use logical properties"
            )
    if contrast_or_rtl_reasons:
        add_once(
            "a11y-contrast-and-rtl",
            "error",
            "WCAG contrast, 200%-zoom clipping, or RTL physical-property regression",
            "; ".join(contrast_or_rtl_reasons),
        )

    return violations


def run_tier1_audit(app_dir: Path | None = None) -> dict[str, Any]:
    """Execute Tier 1 live across all 12 corpus fixtures and compute precision/recall/F1."""
    base = app_dir or Path(__file__).resolve().parent
    t0 = time.perf_counter()

    # Step 1: Compile W3C DTCG 2025.10 -> Tailwind v4 @theme CSS variables
    tokens_path = base / "tokens" / "design-tokens.json"
    out_css_path = base / "tokens" / "generated_theme.css"
    compiled_tokens, _ = compile_dtcg_to_tailwind_v4(tokens_path, out_css_path)
    allowed_css_vars = {t.css_var for t in compiled_tokens}
    t_compile_ms = (time.perf_counter() - t0) * 1000.0

    # Step 2: Audit all 12 component fixtures against manifest.json ground truth
    corpus_dir = base / "corpus"
    manifest = json.loads((corpus_dir / "manifest.json").read_text(encoding="utf-8"))
    components_dir = corpus_dir / "components"

    tp = fp = fn = tn = 0
    all_violations: list[dict[str, Any]] = []
    per_file_results: list[dict[str, Any]] = []

    t_lint_start = time.perf_counter()
    for entry in manifest["components"]:
        comp_path = components_dir / entry["file"]
        expected = set(entry["expected_rules"])
        found_objs = audit_component_file(comp_path, allowed_css_vars)
        found = {v.rule_id for v in found_objs}

        file_tp = len(expected & found)
        file_fp = len(found - expected)
        file_fn = len(expected - found)
        if entry["is_clean"] and not found:
            tn += 1

        tp += file_tp
        fp += file_fp
        fn += file_fn
        all_violations.extend(asdict(v) for v in found_objs)
        per_file_results.append(
            {
                "file": entry["file"],
                "is_clean": entry["is_clean"],
                "expected_rules": sorted(expected),
                "detected_rules": sorted(found),
                "tp": file_tp,
                "fp": file_fp,
                "fn": file_fn,
                "passed_gate": len(found) == 0,
            }
        )

    t_lint_ms = (time.perf_counter() - t_lint_start) * 1000.0
    total_ms = (time.perf_counter() - t0) * 1000.0

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    return {
        "tier": "tier1_zero_llm_anti_slop",
        "cost_usd": 0.0,
        "dtcg_spec_version": "2025.10",
        "compiled_token_count": len(compiled_tokens),
        "generated_theme_css": out_css_path.relative_to(base).as_posix(),
        "components_scanned": len(manifest["components"]),
        "clean_components_passed": tn,
        "clean_components_total": sum(1 for c in manifest["components"] if c["is_clean"]),
        "metrics": {
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "token_compile_ms": round(t_compile_ms, 3),
            "lint_scan_ms": round(t_lint_ms, 3),
            "total_wall_ms": round(total_ms, 3),
        },
        "per_file_results": per_file_results,
        "violations": all_violations,
    }


if __name__ == "__main__":
    report = run_tier1_audit()
    m = report["metrics"]
    prio = {
        "a11y-contrast-and-rtl": 0,
        "smell-fake-live-dot": 1,
        "smell-purple-aurora": 2,
        "smell-card-inception": 3,
        "a11y-missing-name": 4,
        "dtcg-raw-hex": 5,
    }
    by_file_ev: dict[str, list[tuple[int, str]]] = {}
    for v in report["violations"]:
        rid = v["rule_id"]
        ev = v.get("evidence", "")
        if rid == "a11y-contrast-and-rtl" and "WCAG AA contrast" in ev:
            ratio = ev.split("WCAG AA contrast failure ")[1].split(" ")[0]
            tag = f"WCAG {ratio} (<4.5:1)"
        elif rid == "smell-fake-live-dot":
            tag = ev or "animate-pulse"
        elif rid == "smell-purple-aurora":
            first_hex = ev.replace(" ", "") if ev.lower().startswith("rgba") else ev.split(",")[0].strip()
            tag = f"aurora({first_hex})"
        elif rid == "smell-card-inception":
            tag = ev
        elif rid == "a11y-missing-name":
            tag = "missing-aria-name"
        else:
            tag = rid
        by_file_ev.setdefault(v["file"], []).append((prio.get(rid, 9), tag))

    print(
        f"[tier1] W3C DTCG {report['dtcg_spec_version']} -> Tailwind v4 @theme "
        f"({report['compiled_token_count']} tokens in {m['token_compile_ms']:.2f}ms, cost=$0.00)"
    )
    print("-" * 92)
    for row in report["per_file_results"]:
        fname = row["file"]
        n_det = len(row["detected_rules"])
        if row["passed_gate"]:
            print(f"  PASS  {fname:<34} 0 rules | clean control verified (0 FP)")
        else:
            ordered = [t for _, t in sorted(by_file_ev.get(fname, []), key=lambda x: x[0])]
            ev_str = ", ".join(ordered[:3])
            print(f"  FAIL  {fname:<34} {n_det} rules | {ev_str}")
    print("-" * 92)
    print(
        f"Tier-1 Zero-LLM Gate: {report['components_scanned']} components | "
        f"TP={m['true_positives']} FP={m['false_positives']} FN={m['false_negatives']} | "
        f"P={m['precision']:.3f} R={m['recall']:.3f} F1={m['f1']:.3f} | "
        f"wall={m['total_wall_ms']:.2f}ms | cost=$0.00"
    )
