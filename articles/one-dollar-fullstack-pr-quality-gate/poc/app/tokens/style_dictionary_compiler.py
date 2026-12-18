#!/usr/bin/env python3
"""W3C DTCG 2025.10 -> Tailwind CSS v4 @theme token compiler (Style Dictionary v5 strict semantics).

Implements strict direct-`$value` alias resolution (catching unresolved or circular aliases
deterministically at $0.00) and outputs a CSS-first Tailwind v4 `@theme` block containing
native CSS custom properties (`--color-*`, `--spacing-*`, `--font-*`, `--radius-*`, `--shadow-*`).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any

ALIAS_RE = re.compile(r"^\{([a-zA-Z0-9_.-]+)\}$")


class TokenCompilationError(ValueError):
    """Raised when a W3C DTCG 2025.10 token contract fails strict resolution."""


@dataclass
class CompiledToken:
    path: str
    css_var: str
    token_type: str
    raw_value: str
    resolved_value: str
    is_alias: bool
    description: str = ""


def _camel_to_kebab(segment: str) -> str:
    return re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", segment).lower().replace("_", "-")


def _collect_leaf_tokens(
    node: dict[str, Any],
    prefix: list[str],
    inherited_type: str | None,
    out: dict[str, dict[str, Any]],
) -> None:
    current_type = node.get("$type", inherited_type)
    if "$value" in node:
        token_path = ".".join(prefix)
        out[token_path] = {
            "value": node["$value"],
            "type": current_type or "unknown",
            "description": node.get("$description", ""),
        }
        return

    for key, child in node.items():
        if key.startswith("$"):
            continue
        if isinstance(child, dict):
            _collect_leaf_tokens(child, prefix + [key], current_type, out)


def _resolve_alias(
    token_path: str,
    leaves: dict[str, dict[str, Any]],
    visiting: set[str],
) -> tuple[str, bool]:
    if token_path in visiting:
        raise TokenCompilationError(f"Circular W3C DTCG token alias detected at '{token_path}'")
    if token_path not in leaves:
        raise TokenCompilationError(
            f"Unresolved W3C DTCG token reference '{{{token_path}}}' (Style Dictionary v5 strict check)"
        )

    raw_val = str(leaves[token_path]["value"]).strip()
    m = ALIAS_RE.match(raw_val)
    if not m:
        return raw_val, False

    target_path = m.group(1)
    visiting.add(token_path)
    resolved, _ = _resolve_alias(target_path, leaves, visiting)
    visiting.remove(token_path)
    return resolved, True


def compile_dtcg_to_tailwind_v4(
    tokens_path: Path,
    output_css_path: Path | None = None,
) -> tuple[list[CompiledToken], str]:
    """Compile a W3C DTCG 2025.10 JSON file into a Tailwind CSS v4 `@theme` stylesheet."""
    raw_doc = json.loads(tokens_path.read_text(encoding="utf-8"))
    if not isinstance(raw_doc, dict):
        raise TokenCompilationError("Root DTCG document must be a JSON object.")

    leaves: dict[str, dict[str, Any]] = {}
    _collect_leaf_tokens(raw_doc, [], None, leaves)
    if not leaves:
        raise TokenCompilationError(f"No leaf $value tokens found in {tokens_path}")

    compiled: list[CompiledToken] = []
    for path_key in sorted(leaves.keys()):
        resolved_val, is_alias = _resolve_alias(path_key, leaves, set())
        kebab_parts = [_camel_to_kebab(p) for p in path_key.split(".")]
        css_var = "--" + "-".join(kebab_parts)
        compiled.append(
            CompiledToken(
                path=path_key,
                css_var=css_var,
                token_type=leaves[path_key]["type"],
                raw_value=str(leaves[path_key]["value"]),
                resolved_value=resolved_val,
                is_alias=is_alias,
                description=leaves[path_key]["description"],
            )
        )

    css_lines = [
        "/* AUTO-GENERATED from tokens/design-tokens.json (W3C DTCG 2025.10) */",
        "/* Target: Tailwind CSS v4 CSS-first @theme custom properties (no resolveConfig) */",
        '@import "tailwindcss";',
        "",
        "@theme {",
    ]
    for tok in compiled:
        comment = f" /* alias -> {tok.raw_value} */" if tok.is_alias else ""
        css_lines.append(f"  {tok.css_var}: {tok.resolved_value};{comment}")
    css_lines.append("}")
    css_lines.append("")
    css_text = "\n".join(css_lines)

    if output_css_path is not None:
        output_css_path.parent.mkdir(parents=True, exist_ok=True)
        output_css_path.write_text(css_text, encoding="utf-8")

    return compiled, css_text


if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    tokens, _ = compile_dtcg_to_tailwind_v4(base / "design-tokens.json", base / "generated_theme.css")
    print(f"Compiled {len(tokens)} W3C DTCG 2025.10 tokens -> generated_theme.css")
