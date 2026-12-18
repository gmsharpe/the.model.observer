"""Reference pure-Python WASI component template for `componentize-py`.

Build (when componentize-py is installed):
    componentize-py -d ../mcp-tool.wit -w stateless-mcp-tool componentize python_tool -o py_tool.wasm

Key Trade-Off Documented in This PoC:
- Pure-Python stdlib tools (json, re, hashlib) compile cleanly into a ~24-35 MB `.wasm`
  component (embedding CPython compiled for WASI).
- Importing native C-extension PyPI wheels (`numpy`, `pandas`, `cryptography`) fails at
  build/import time unless cross-compiled for `wasm32-wasi`, triggering our hybrid
  router's Firecracker microVM fallback.
"""

from __future__ import annotations

import json
import re


def invoke_pure_python_tool(arguments_json: str) -> str:
    """Stateless pure-Python text normalization tool compatible with componentize-py.

    Args:
        arguments_json: JSON string containing a `text` field to normalize.

    Returns:
        Compact JSON string with whitespace-normalized text and token count.
    """
    payload = json.loads(arguments_json)
    cleaned = re.sub(r"\s+", " ", str(payload.get("text", ""))).strip()
    return json.dumps({"ok": True, "normalized": cleaned, "tokens": len(cleaned.split())})
