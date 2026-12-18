# DESIGN.md — Machine-Readable Visual Identity Contract

> Governs all human and AI-generated frontend pull requests in this repository.
> Enforced deterministically by Tier 1 (`tier1_anti_slop.py`) before any LLM QA agent executes.

## 1. Design Token Source of Truth
- Canonical contract: `tokens/design-tokens.json` (**W3C Design Tokens Format Module `2025.10`**).
- Compiled output: `tokens/generated_theme.css` (**Tailwind CSS v4 `@theme`** CSS custom properties).
- **Rule**: Never hardcode raw `#hex`, `rgb()`, or `rgba()` colors inside component CSS/JSX/HTML. Always reference compiled `var(--color-*)` tokens.

## 2. Visual Identity & The "Motivated Move" Rule
- **Brand Palette**: Slate neutral surfaces (`--color-semantic-surface`) paired with Editorial Teal (`--color-brand-primary`) and Warm Amber (`--color-brand-accent`).
- **Banned AI Monoculture**: Indigo/purple aurora gradients (`#6366f1`, `#8b5cf6`, `#a855f7`, `from-indigo-* via-purple-*`) are banned.
- **No Fake Telemetry**: Pulsing dots (`animate-pulse`, `animate-ping`) are prohibited on static badges or cards. Motion is allowed *only* when backed by `aria-busy="true"` (loading skeleton) or `data-live-source` (real streaming socket).
- **No Monospace Eyebrows**: Numbered all-caps section tags (`01 // OVERVIEW`, `02 // ARCHITECTURE`) are banned. Use semantic headings (`<h1>`–`<h3>`).
- **Flat Layout Hierarchy**: Maximum card nesting depth is `2`. Do not wrap cards inside cards inside cards ("card inception").
- **Factual Microcopy**: No performative hype clichés ("Supercharge your workflow", "Unlock next-gen synergy") and no unrequested context-leakage disclaimers ("All files processed locally in your browser").

## 3. Accessibility & Internationalization Invariants
- Every interactive control must use semantic `<button>`/`<a>` elements with an accessible name (`textContent` or `aria-label`).
- All body text pairs must satisfy WCAG 2.1 AA contrast (`>= 4.5:1`).
- Use CSS logical properties (`margin-inline-start`, `padding-inline`, `inset-inline-start`) so RTL locales and 200% zoom reflow cleanly without clipping.
