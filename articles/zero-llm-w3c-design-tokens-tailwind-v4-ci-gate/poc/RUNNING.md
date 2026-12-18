# Running the PoC: Zero-LLM W3C DTCG `2025.10` -> Tailwind CSS v4 CI Gate Lab

> Standalone Break-and-Fix Lab companion to **[The Model Observer](https://medium.com/the-model-observer)** flagship *The $1 Full-Stack PR Quality Gate: Zero-LLM Anti-Slop Checks Plus Batched Playwright MCP*.
> All executable code lives in the shared parent PoC (`articles/one-dollar-fullstack-pr-quality-gate/poc/` in this workspace; root-relative `app/` in the exported companion repository).

## 1. Prerequisites & Compatible Environments

- **Compatible IDEs & Shells**: Runs identically in VS Code, Cursor, Antigravity, JetBrains PyCharm/WebStorm, Neovim, or any standard terminal (`pwsh`, `bash`, `zsh`). Zero IDE lock-in, zero Docker daemon, zero API keys, and zero cloud accounts required.
- **Required Runtime (`$0.00`)**:
  - **Python 3.10+** (verified on Python `3.12.6`) — **100% Python Standard Library** (`json`, `re`, `html.parser`, `dataclasses`, `pathlib`, `time`) with zero third-party runtime packages.
- **Optional Verification & Production CI**:
  - `pytest >= 8.0.0` — to run the 4 Tier-1 unit tests (pass `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` on Windows to avoid global plugin autoload stalls).
  - **Node.js 22+** & **GitHub Actions** — only if pairing the generated Tailwind CSS v4 `@theme` stylesheet with `@eslint/css` v2, Stylelint v18, or `axe-core` v4.11.0 inside `.github/workflows/pr-quality-gate.yml`.

## 2. Core Modules Used in This Lab

| File (Public Repo Path) | Role in the Zero-LLM CI Gate |
| :--- | :--- |
| `app/tokens/design-tokens.json` | Canonical **W3C DTCG `2025.10`** JSON token contract (`27` tokens: slate neutrals, editorial teal brand primary, warm amber accent, semantic aliases, spacing, fonts, radii, shadows). |
| `app/tokens/style_dictionary_compiler.py` | Strict direct-`$value` alias resolver (Style Dictionary v5 semantics) compiling `design-tokens.json` -> `app/tokens/generated_theme.css` (`@theme`) and failing fast on unresolved or circular aliases. |
| `app/tokens/generated_theme.css` | Compiled **Tailwind CSS v4 `@theme`** output exposing 27 native CSS custom properties (`--color-*`, `--spacing-*`, `--font-*`, `--radius-*`, `--shadow-*`). |
| `app/tokens/DESIGN.md` | Machine-readable visual identity contract banning indigo/purple aurora hexes (`#6366f1`/`#8b5cf6`), unmotivated pulsing dots, monospace eyebrows, and card nesting `> 2`. |
| `app/tier1_anti_slop.py` | **8-rule deterministic CI gate** auditing 12 live JSX/HTML/CSS fixtures (`8` defect-seeded `01`–`08` + `4` clean controls `09`–`12`) with exact WCAG 2.1 sRGB contrast math and comment/semantic exemptions. |
| `app/tests/test_poc.py` | Unit tests verifying `@theme` compilation, unresolved/circular alias rejection, `37/37 TP / 0 FP / F1=1.000` corpus accuracy, and exact WCAG contrast ratios (`2.31:1`, `3.61:1`, `17.85:1`). |

## 3. Setup & Duplication Cost Breakdown

| Track | Exact Cost | Why |
| :--- | :---: | :--- |
| **Local DTCG Compiler + 12-Fixture Tier-1 Gate + Break-and-Fix Lab** | **`$0.00`** | Pure Python standard library executing locally (`165.44 ms` initial cold scan; `~13–26 ms` warm local disk); zero LLM API keys or cloud accounts. |
| **Local `pytest` Verification (`4` Tier-1 tests)** | **`$0.00`** | Runs offline in `< 0.2 s` with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`. |
| **Optional GitHub Actions CI (`ubuntu-latest` Tier-1 Job)** | **`$0.00`** (public) / **`$0.006/PR`** (private, 1 whole min) | Tier-1 Python check executes in `< 2 s` before any Playwright or LLM job spawns. |

## 4. Quickstart (`$0.00` Local Execution — From Workspace Root)

```powershell
# 1. Compile W3C DTCG 2025.10 tokens -> Tailwind CSS v4 @theme CSS variables
python articles/one-dollar-fullstack-pr-quality-gate/poc/app/tokens/style_dictionary_compiler.py

# 2. Run the 8-rule zero-LLM anti-slop & WCAG luminance gate across all 12 fixtures
python articles/one-dollar-fullstack-pr-quality-gate/poc/app/tier1_anti_slop.py

# 3. Run the 4 Tier-1 unit tests (Windows plugin-autoload guard included)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
python -m pytest articles/one-dollar-fullstack-pr-quality-gate/poc/app/tests/test_poc.py -k "dtcg or tier1 or wcag" -v
```

### Expected Live Output
- **Compiler**: `Compiled 27 W3C DTCG 2025.10 tokens -> generated_theme.css`
- **Tier-1 Gate**: `Tier-1 Zero-LLM Gate: 12 components | TP=37 FP=0 FN=0 | P=1.000 R=1.000 F1=1.000 | wall=<200ms | cost=$0.00`
  - Files `01`–`08`: `FAIL` (`37` total rule detections, including `WCAG 2.31:1 (<4.5:1)` on `04_pricing_contrast_overflow.html` and `WCAG 3.61:1 (<4.5:1)` on `07_settings_rtl_drawer.css`).
  - Files `09`–`12`: `PASS` (`0 rules | clean control verified (0 FP)`).
- **Pytest**: `4 passed, 6 deselected in 0.08s` (`exit 0`).

## 5. Break-It-On-Purpose Lab Commands (Non-Destructive Perturbation)

1. **Break WCAG Contrast + Token Discipline**: In clean fixture `11_clean_settings_form.html` (lines 5–6), replace `background-color: var(--color-semantic-surface);` and `color: var(--color-semantic-text-primary);` with `background-color: #f3f4f6;` and `color: #9ca3af;`, then re-run `tier1_anti_slop.py` -> `11_clean_settings_form.html` flips from `PASS (0 rules)` to `FAIL (2 rules | WCAG 2.31:1 (<4.5:1), dtcg-raw-hex)` (`FP` jumps `0 -> 2`, `clean_components_passed` drops `4 -> 3`). Restore `var(--color-semantic-surface)` and `var(--color-semantic-text-primary)` to return to `4/4 PASS` and `F1=1.000`.
2. **Break W3C DTCG Alias Resolution**: Change `"action": {"$value": "{color.brand.primary}"}` in `design-tokens.json` to `"{color.brand.missing}"` and run `style_dictionary_compiler.py` -> immediately raises `TokenCompilationError: Unresolved W3C DTCG token reference '{color.brand.missing}'`. Revert to restore clean compilation.

## 6. Teardown (`$0.00` Guaranteed)

Zero cloud resources, Docker containers, or background processes are created. Revert any temporary lab edits via `git checkout -- <file>` to restore clean `4/4` passing controls.
