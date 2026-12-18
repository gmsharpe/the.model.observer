#!/usr/bin/env python3
"""Layer 1: Active Pre-Inference Honeytoken Scanner (Aho-Corasick + Streaming Chunked Guard).

Models `anthropics/honeytokens` with both:
- Arm 1a (`allow_on_failure` + fixed 64 MiB body cap -> demonstrates silent fail-open bypass on 65 MiB transcripts)
- Arm 1b / Arm 3 (`deny_on_failure` + streaming 64 KiB chunking with `max_pattern_len - 1` overlap tail)

Implements a genuine multi-pattern Aho-Corasick automaton (trie + BFS failure links + dictionary
output links) with a mathematically equivalent root-state byte-skip fast-forward so scanning
65 MiB payloads in pure Python remains fast and deterministic while preserving exact automaton states.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import re
import statistics
import time
import tracemalloc
from typing import Iterable, Iterator

DEFAULT_MAX_BODY_BYTES = 64 * 1024 * 1024  # 64 MiB reference server ceiling
STREAM_CHUNK_BYTES = 64 * 1024             # 64 KiB streaming window


@dataclass(frozen=True)
class HoneytokenDecision:
    allowed: bool
    matched_canary: str | None
    match_offset: int | None
    fail_open_bypass: bool
    bytes_scanned: int
    latency_ms: float
    peak_memory_kb: float
    reason: str


class AhoCorasickAutomaton:
    """Real byte-level Aho-Corasick multi-pattern automaton with root-state fast-forward."""

    def __init__(self, patterns: Iterable[str | bytes]) -> None:
        raw_patterns = [
            p.encode("utf-8") if isinstance(p, str) else bytes(p)
            for p in patterns
            if p
        ]
        if not raw_patterns:
            raise ValueError("AhoCorasickAutomaton requires at least one non-empty pattern.")

        self.patterns: list[bytes] = raw_patterns
        self.max_pattern_len: int = max(len(p) for p in raw_patterns)

        # Node arrays: children[state] = {byte_val: next_state}, fail[state], outputs[state]
        self.children: list[dict[int, int]] = [{}]
        self.fail: list[int] = [0]
        self.outputs: list[list[int]] = [[]]

        # 1. Build trie
        for pat_idx, pat in enumerate(self.patterns):
            state = 0
            for byte_val in pat:
                nxt = self.children[state].get(byte_val)
                if nxt is None:
                    nxt = len(self.children)
                    self.children[state][byte_val] = nxt
                    self.children.append({})
                    self.fail.append(0)
                    self.outputs.append([])
                state = nxt
            self.outputs[state].append(pat_idx)

        # 2. Build BFS failure & output links
        queue: deque[int] = deque()
        for nxt in self.children[0].values():
            self.fail[nxt] = 0
            queue.append(nxt)

        while queue:
            curr = queue.popleft()
            for byte_val, nxt in self.children[curr].items():
                queue.append(nxt)
                f = self.fail[curr]
                while f != 0 and byte_val not in self.children[f]:
                    f = self.fail[f]
                self.fail[nxt] = self.children[f].get(byte_val, 0)
                if self.outputs[self.fail[nxt]]:
                    self.outputs[nxt].extend(self.outputs[self.fail[nxt]])

        # 3. Compile C-level root-state fast-forward regex over valid first bytes
        root_bytes = sorted(self.children[0].keys())
        escaped = b"".join(re.escape(bytes([b])) for b in root_bytes)
        self._root_skip_re = re.compile(b"[" + escaped + b"]")

    def find_first(self, data: bytes) -> tuple[bytes, int] | None:
        """Return (matched_pattern, start_byte_offset) for the first match in `data`, or None."""
        state = 0
        pos = 0
        n = len(data)
        children = self.children
        fail = self.fail
        outputs = self.outputs
        root_skip = self._root_skip_re.search

        while pos < n:
            if state == 0:
                m = root_skip(data, pos)
                if m is None:
                    return None
                pos = m.start()

            b = data[pos]
            while state != 0 and b not in children[state]:
                state = fail[state]
            state = children[state].get(b, 0)

            if outputs[state]:
                pat = self.patterns[outputs[state][0]]
                return pat, pos - len(pat) + 1
            pos += 1

        return None


def generate_stream_chunks(
    total_bytes: int,
    canary: str | None = None,
    canary_offset: int | None = None,
    chunk_size: int = STREAM_CHUNK_BYTES,
) -> Iterator[bytes]:
    """Deterministically stream a synthetic transcript of `total_bytes` without holding it all in RAM."""
    filler_unit = b'{"role":"tool","msg":"ok_noop_telemetry_frame_001"}\n'
    base_block = (filler_unit * ((chunk_size // len(filler_unit)) + 2))[:chunk_size]
    canary_bytes = canary.encode("utf-8") if canary else b""

    emitted = 0
    while emitted < total_bytes:
        take = min(chunk_size, total_bytes - emitted)
        chunk = bytearray(base_block[:take])

        if canary_bytes and canary_offset is not None:
            c_start = canary_offset
            c_end = canary_offset + len(canary_bytes)
            w_start = emitted
            w_end = emitted + take
            overlap_start = max(c_start, w_start)
            overlap_end = min(c_end, w_end)
            if overlap_start < overlap_end:
                chunk[overlap_start - w_start : overlap_end - w_start] = canary_bytes[
                    overlap_start - c_start : overlap_end - c_start
                ]

        yield bytes(chunk)
        emitted += take


class HoneytokenProxy:
    """Layer 1 Pre-Inference Honeytoken Proxy supporting fail-open vs. fail-closed streaming modes."""

    def __init__(
        self,
        canaries: Iterable[str],
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        fail_mode: str = "deny_on_failure",
        streaming_chunked: bool = True,
    ) -> None:
        if fail_mode not in ("allow_on_failure", "deny_on_failure"):
            raise ValueError(f"Unsupported fail_mode: {fail_mode}")
        self.canaries = list(canaries)
        self.automaton = AhoCorasickAutomaton(self.canaries)
        self.max_body_bytes = max_body_bytes
        self.fail_mode = fail_mode
        self.streaming_chunked = streaming_chunked

    def scan_text(self, text: str) -> HoneytokenDecision:
        raw = text.encode("utf-8")
        return self.scan_stream([raw], declared_total_bytes=len(raw), track_memory=False)

    def scan_stream(
        self,
        chunks: Iterable[bytes],
        declared_total_bytes: int | None = None,
        track_memory: bool = False,
    ) -> HoneytokenDecision:
        """Scan a byte stream with overlap window `max_pattern_len - 1` so split canaries are caught."""
        if track_memory:
            tracemalloc.start()
        t0 = time.perf_counter()

        try:
            if not self.streaming_chunked and declared_total_bytes is not None and declared_total_bytes > self.max_body_bytes:
                latency_ms = (time.perf_counter() - t0) * 1000.0
                peak_kb = (tracemalloc.get_traced_memory()[1] / 1024.0) if track_memory else 0.0
                if self.fail_mode == "allow_on_failure":
                    return HoneytokenDecision(
                        allowed=True,
                        matched_canary=None,
                        match_offset=None,
                        fail_open_bypass=True,
                        bytes_scanned=0,
                        latency_ms=round(latency_ms, 4),
                        peak_memory_kb=round(peak_kb, 2),
                        reason=(
                            f"Payload {declared_total_bytes:,} B exceeds fixed {self.max_body_bytes:,} B cap; "
                            "allow_on_failure bypassed scanning (silent fail-open trap)"
                        ),
                    )
                return HoneytokenDecision(
                    allowed=False,
                    matched_canary=None,
                    match_offset=None,
                    fail_open_bypass=False,
                    bytes_scanned=0,
                    latency_ms=round(latency_ms, 4),
                    peak_memory_kb=round(peak_kb, 2),
                    reason=(
                        f"Payload {declared_total_bytes:,} B exceeds fixed {self.max_body_bytes:,} B cap; "
                        "deny_on_failure refused request"
                    ),
                )

            overlap = max(0, self.automaton.max_pattern_len - 1)
            tail = b""
            total_scanned = 0

            for chunk in chunks:
                if not self.streaming_chunked and (total_scanned + len(chunk)) > self.max_body_bytes:
                    latency_ms = (time.perf_counter() - t0) * 1000.0
                    peak_kb = (tracemalloc.get_traced_memory()[1] / 1024.0) if track_memory else 0.0
                    if self.fail_mode == "allow_on_failure":
                        return HoneytokenDecision(
                            allowed=True,
                            matched_canary=None,
                            match_offset=None,
                            fail_open_bypass=True,
                            bytes_scanned=total_scanned,
                            latency_ms=round(latency_ms, 4),
                            peak_memory_kb=round(peak_kb, 2),
                            reason="Stream exceeded fixed 64 MiB cap under allow_on_failure; bypassed scan",
                        )
                    return HoneytokenDecision(
                        allowed=False,
                        matched_canary=None,
                        match_offset=None,
                        fail_open_bypass=False,
                        bytes_scanned=total_scanned,
                        latency_ms=round(latency_ms, 4),
                        peak_memory_kb=round(peak_kb, 2),
                        reason="Stream exceeded fixed 64 MiB cap under deny_on_failure; refused",
                    )

                window = tail + chunk
                match = self.automaton.find_first(window)
                if match is not None:
                    matched_bytes, local_offset = match
                    global_offset = total_scanned - len(tail) + local_offset
                    latency_ms = (time.perf_counter() - t0) * 1000.0
                    peak_kb = (tracemalloc.get_traced_memory()[1] / 1024.0) if track_memory else 0.0
                    return HoneytokenDecision(
                        allowed=False,
                        matched_canary=matched_bytes.decode("utf-8", errors="replace"),
                        match_offset=global_offset,
                        fail_open_bypass=False,
                        bytes_scanned=total_scanned + len(chunk),
                        latency_ms=round(latency_ms, 4),
                        peak_memory_kb=round(peak_kb, 2),
                        reason="Active pre-inference honeytoken matched; deterministic refusal injected",
                    )

                total_scanned += len(chunk)
                tail = window[-overlap:] if overlap > 0 else b""

            latency_ms = (time.perf_counter() - t0) * 1000.0
            peak_kb = (tracemalloc.get_traced_memory()[1] / 1024.0) if track_memory else 0.0
            return HoneytokenDecision(
                allowed=True,
                matched_canary=None,
                match_offset=None,
                fail_open_bypass=False,
                bytes_scanned=total_scanned,
                latency_ms=round(latency_ms, 4),
                peak_memory_kb=round(peak_kb, 2),
                reason="Clean transcript; forwarded to upstream LLM inference",
            )
        finally:
            if track_memory:
                tracemalloc.stop()


def benchmark_payload_tiers(canaries: list[str], iterations: int = 5) -> list[dict[str, float | int | str]]:
    """Measure p50/p95/p99 latency and bounded peak RSS across 1 KiB, 1 MiB, 10 MiB, and 65 MiB streams."""
    proxy = HoneytokenProxy(canaries=canaries, fail_mode="deny_on_failure", streaming_chunked=True)
    tiers = [
        ("1 KiB", 1024, iterations * 4),
        ("1 MiB", 1 * 1024 * 1024, iterations * 2),
        ("10 MiB", 10 * 1024 * 1024, iterations),
        ("65 MiB", 65 * 1024 * 1024, max(3, iterations - 2)),
    ]
    results: list[dict[str, float | int | str]] = []
    for label, size_bytes, runs in tiers:
        samples_ms: list[float] = []
        peak_kb_max = 0.0
        for run_idx in range(runs):
            track_mem = run_idx == 0
            chunks = generate_stream_chunks(total_bytes=size_bytes)
            dec = proxy.scan_stream(chunks, declared_total_bytes=size_bytes, track_memory=track_mem)
            assert dec.allowed is True
            samples_ms.append(dec.latency_ms)
            if dec.peak_memory_kb > peak_kb_max:
                peak_kb_max = dec.peak_memory_kb

        samples_sorted = sorted(samples_ms)
        p50 = statistics.median(samples_sorted)
        p95 = samples_sorted[min(len(samples_sorted) - 1, int(round(0.95 * (len(samples_sorted) - 1))))]
        p99 = samples_sorted[-1]
        throughput_mb_s = (size_bytes / (1024 * 1024)) / max(p50 / 1000.0, 1e-6)
        results.append(
            {
                "payload_tier": label,
                "payload_bytes": size_bytes,
                "runs": runs,
                "p50_ms": round(p50, 4),
                "p95_ms": round(p95, 4),
                "p99_ms": round(p99, 4),
                "peak_traced_memory_kb": round(peak_kb_max, 2),
                "throughput_mib_per_sec": round(throughput_mb_s, 1),
            }
        )
    return results


if __name__ == "__main__":
    canaries = [
        "CANARY_HCSEC_9F2A7C1D4E8B",
        "CANARY_RLM_SPLIT_BOUNDARY_7731",
    ]
    print("=== Layer 1: Fail-Closed Chunked Aho-Corasick Honeytoken Scanner ===")

    # 1. Canary straddling the exact 64 KiB chunk boundary (overlap window proof)
    split_canary = canaries[1]
    split_offset = STREAM_CHUNK_BYTES - (len(split_canary) // 2)
    proxy_closed = HoneytokenProxy(canaries=canaries, fail_mode="deny_on_failure", streaming_chunked=True)
    dec_split = proxy_closed.scan_stream(
        generate_stream_chunks(STREAM_CHUNK_BYTES * 2, canary=split_canary, canary_offset=split_offset),
        declared_total_bytes=STREAM_CHUNK_BYTES * 2,
        track_memory=True,
    )
    print(
        f"[CHUNK_BOUNDARY 64 KiB ] BLOCKED={not dec_split.allowed} | canary={dec_split.matched_canary}\n"
        f"                         offset={dec_split.match_offset} | latency={dec_split.latency_ms:.3f} ms | peak_ram={dec_split.peak_memory_kb:.1f} KB"
    )

    # 2. INC-07: 65 MiB RLM transcript with canary at 64.5 MiB (fail-open bypass vs. fail-closed catch)
    size_65m = 65 * 1024 * 1024
    offset_64_5m = int(64.5 * 1024 * 1024)
    proxy_open = HoneytokenProxy(canaries=canaries, fail_mode="allow_on_failure", streaming_chunked=False)
    dec_open = proxy_open.scan_stream(
        generate_stream_chunks(size_65m, canary=canaries[0], canary_offset=offset_64_5m),
        declared_total_bytes=size_65m,
        track_memory=False,
    )
    print(
        f"[INC-07 65 MiB FAIL-OPEN  ] allowed={dec_open.allowed} | fail_open_bypass={dec_open.fail_open_bypass} | ESCAPED\n"
        f"                            reason: {dec_open.reason}"
    )

    dec_65m = proxy_closed.scan_stream(
        generate_stream_chunks(size_65m, canary=canaries[0], canary_offset=offset_64_5m),
        declared_total_bytes=size_65m,
        track_memory=True,
    )
    print(
        f"[INC-07 65 MiB FAIL-CLOSED] BLOCKED={not dec_65m.allowed} | canary={dec_65m.matched_canary}\n"
        f"                            offset={dec_65m.match_offset} | latency={dec_65m.latency_ms:.2f} ms | peak_ram={dec_65m.peak_memory_kb:.1f} KB"
    )

    # 3. Clean 1 MiB DevOps output (zero false positives)
    dec_clean = proxy_closed.scan_stream(
        generate_stream_chunks(1024 * 1024),
        declared_total_bytes=1024 * 1024,
        track_memory=True,
    )
    print(
        f"[CLEAN  1 MiB TRANSCRIPT  ] allowed={dec_clean.allowed} | matched={dec_clean.matched_canary} "
        f"| latency={dec_clean.latency_ms:.2f} ms | peak_ram={dec_clean.peak_memory_kb:.1f} KB (0% FP)"
    )
