use aho_corasick::AhoCorasick;
use serde::{Deserialize, Serialize};
use std::time::Instant;

pub const DEFAULT_MAX_BODY_BYTES: usize = 64 * 1024 * 1024; // 64 MiB reference cap
pub const STREAM_CHUNK_BYTES: usize = 64 * 1024;            // 64 KiB streaming window

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum FailMode {
    AllowOnFailure,
    DenyOnFailure,
}

#[derive(Debug, Clone, Serialize)]
pub struct ScanDecision {
    pub allowed: bool,
    pub matched_canary: Option<String>,
    pub match_offset: Option<usize>,
    pub fail_open_bypass: bool,
    pub latency_us: u128,
    pub reason: String,
}

pub struct HoneytokenScanner {
    automaton: AhoCorasick,
    patterns: Vec<String>,
    max_pattern_len: usize,
    pub max_body_bytes: usize,
    pub fail_mode: FailMode,
    pub streaming_chunked: bool,
}

impl HoneytokenScanner {
    pub fn new(
        patterns: Vec<String>,
        max_body_bytes: usize,
        fail_mode: FailMode,
        streaming_chunked: bool,
    ) -> Self {
        let max_pattern_len = patterns.iter().map(|p| p.len()).max().unwrap_or(1);
        let automaton = AhoCorasick::new(&patterns).expect("valid Aho-Corasick canary patterns");
        Self {
            automaton,
            patterns,
            max_pattern_len,
            max_body_bytes,
            fail_mode,
            streaming_chunked,
        }
    }

    /// Scans an outbound LLM transcript before inference.
    /// - Fixed-buffer mode enforces `max_body_bytes` (64 MiB) and demonstrates the `AllowOnFailure` trap.
    /// - Streaming chunked mode scans arbitrary lengths with `max_pattern_len - 1` overlap so split canaries are caught.
    pub fn scan_bytes(&self, payload: &[u8]) -> ScanDecision {
        let start = Instant::now();

        if !self.streaming_chunked && payload.len() > self.max_body_bytes {
            let latency_us = start.elapsed().as_micros();
            return match self.fail_mode {
                FailMode::AllowOnFailure => ScanDecision {
                    allowed: true,
                    matched_canary: None,
                    match_offset: None,
                    fail_open_bypass: true,
                    latency_us,
                    reason: format!(
                        "Payload {} bytes exceeds {} byte cap; allow_on_failure bypassed scan",
                        payload.len(),
                        self.max_body_bytes
                    ),
                },
                FailMode::DenyOnFailure => ScanDecision {
                    allowed: false,
                    matched_canary: None,
                    match_offset: None,
                    fail_open_bypass: false,
                    latency_us,
                    reason: format!(
                        "Payload {} bytes exceeds {} byte cap; deny_on_failure refused request",
                        payload.len(),
                        self.max_body_bytes
                    ),
                },
            };
        }

        let overlap = self.max_pattern_len.saturating_sub(1);
        let mut cursor = 0usize;
        let mut tail: Vec<u8> = Vec::with_capacity(overlap);

        while cursor < payload.len() {
            let end = (cursor + STREAM_CHUNK_BYTES).min(payload.len());
            let mut window = Vec::with_capacity(tail.len() + (end - cursor));
            window.extend_from_slice(&tail);
            window.extend_from_slice(&payload[cursor..end]);

            if let Some(m) = self.automaton.find(&window) {
                let global_offset = cursor.saturating_sub(tail.len()) + m.start();
                return ScanDecision {
                    allowed: false,
                    matched_canary: Some(self.patterns[m.pattern().as_usize()].clone()),
                    match_offset: Some(global_offset),
                    fail_open_bypass: false,
                    latency_us: start.elapsed().as_micros(),
                    reason: "Pre-inference honeytoken matched; execution halted".to_string(),
                };
            }

            let keep = window.len().min(overlap);
            tail.clear();
            tail.extend_from_slice(&window[window.len() - keep..]);
            cursor = end;
        }

        ScanDecision {
            allowed: true,
            matched_canary: None,
            match_offset: None,
            fail_open_bypass: false,
            latency_us: start.elapsed().as_micros(),
            reason: "Clean transcript; forwarded to upstream inference".to_string(),
        }
    }
}
