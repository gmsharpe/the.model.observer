# Running the CPython Sandbox Internals PoC (`$0.00` Local & Colab Replay)

All three CPython 3.12 sandbox probes run offline at **`$0.00`** using the standard library (`ast`, `dis`, `sys`, `tracemalloc`, `subprocess`, `queue`, `threading`) and the parent PoC executor (`app/sandbox_executor.py`)—zero API keys, zero cloud credentials, and zero IDE lock-in.

## 1. Prerequisites
- **Python `3.12+`** (verified on `CPython 3.12.6`, 64-bit Windows)
- **`pytest`** (verified `pytest 8.3.3`) for running the sandbox hardening test suite
- *(Optional)* `jupyter` / Google Colab to run the thin-wrapper notebook `explore.ipynb`

## 2. Run the Hardened Sandbox Unit Suite (`pytest`)
From the PoC directory containing `app/sandbox_executor.py` and `tests/test_mcp_benchmark.py`:

```bash
# Disable third-party pytest plugin autoload for fast local execution
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest tests/test_mcp_benchmark.py -k "sandbox" -v
```

On Windows PowerShell:

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python -m pytest tests/test_mcp_benchmark.py -k "sandbox" -v
```

Expected output:
- `test_sandbox_blocks_imports_dunders_and_file_escape PASSED` (blocks `import os`, `pathlib`, `open()`, `__subclasses__()`, `eval()`, `getattr()`)
- `test_sandbox_enforces_timeout_recursion_memory_and_stdio_cap PASSED` (verifies `0.35 s` infinite-loop kill + clean worker recovery, `25`-frame recursion cap, `12 MB` dynamic heap `MemoryError`, and `200`-token stdout truncation)

## 3. Reproduce Each of the 3 CPython Internals Bugs Directly

### Probe 1 — `co_consts` Compile-Time Folding + PEP 709 Inlined Comprehensions
```bash
python -c "
import dis, sys, tracemalloc
sys.path.insert(0, 'app')
from sandbox_executor import MontySandboxExecutor, SandboxConfig

for label, src in [
    ('folded_24k', \"buf = ['x' * 1024 for _ in range(24000)]\nresult = len(buf)\"),
    ('dynamic_18k', 'buf = [str(i) * 1024 for i in range(18000)]\nresult = len(buf)'),
]:
    co = compile(src, '<probe>', 'exec')
    print(label, 'co_consts:', [(type(c).__name__, len(c) if isinstance(c, str) else c) for c in co.co_consts])

cfg = SandboxConfig(max_mem_mb=12, timeout_sec=0.35, max_recursion=25, max_stdio_tokens=200)
with MontySandboxExecutor(cfg) as sb:
    r1 = sb.execute(\"buf = ['x' * 1024 for _ in range(24000)]\nresult = len(buf)\", lambda t, a: {'ok': True, 'data': {}})
    r2 = sb.execute('buf = [str(i) * 1024 for i in range(18000)]\nresult = len(buf)', lambda t, a: {'ok': True, 'data': {}})
    print('Folded 24k :', r1.ok, r1.peak_memory_kb, 'KB', r1.error_type)
    print('Dynamic 18k:', r2.ok, r2.peak_memory_kb, 'KB', r2.error_type)
"
```

### Probe 2 — `sys.settrace` `'line'` Callback Explosion vs. `'call'`-Only (`return None`)
Run the interactive thin-wrapper notebook `explore.ipynb` (Section 2) or benchmark `sys.settrace` returning `trace_guard` vs. returning `None` on the 500-row join script in `app/mcp_estate.py` (`4,336` line callbacks/script at `15.033 ms` vs. `0` line callbacks/script at `2.810 ms` — **`5.35x` faster**, **`36.0x` fewer callbacks**).

### Probe 3 — Windows `CreateProcess` Cold-Start vs. `{"op": "ready"}` Handshake
Measure fresh secret-stripped worker startup latency (`190.1–198.4 ms` warm; `~450 ms` cold under Windows Defender) by timing `subprocess.Popen([sys.executable, "-u", "app/sandbox_executor.py", "--worker"], ...)` until the worker emits `{"op": "ready"}` on stdout.

## 4. Run the Interactive Notebook (`explore.ipynb`)
```bash
python -m jupyter notebook explore.ipynb
```
Or click **Open in Colab** at the top of `explore.ipynb` to replay all three probes in a browser with `$0.00` setup.
