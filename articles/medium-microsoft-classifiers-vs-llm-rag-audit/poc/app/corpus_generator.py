"""Deterministic synthetic corpus generators for classification and RAG quality audits.

Creates two reproducible local datasets ($0.00, seed=42) without external downloads:
1. Dataset A (Classification & Spam Drift): 4,000 multi-regime documents paired with
   4 Microsoft-style metadata quality signals (factual_density, structure_score,
   maturity_score, controversy_risk), realistic token lengths (300 / 1,500 / 4,000),
   two weak disagreement-sampling proxy signals, and 6-epoch adversarial spam drift.
2. Dataset B (Quality-Aware RAG): 2,000 indexed chunks and 60 evaluation queries
   (40 broad educational/technical queries + 20 niche/sparse enterprise queries)
   seeded with topically relevant low-quality distractors.
"""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np


@dataclass(frozen=True)
class ClassificationCorpus:
    """Container for Dataset A multi-regime text classification documents."""

    texts: list[str]
    labels: np.ndarray  # 1 = high-quality / target positive, 0 = low-quality / negative
    metadata_features: np.ndarray  # shape (N, 4): factual_density, structure, maturity, controversy
    text_structural_features: np.ndarray  # shape (N, 4): text-only heuristics observable on raw text
    token_lengths: np.ndarray
    wiki_proxy: np.ndarray  # weak signal #1 (metadata-skewed)
    fineweb_proxy: np.ndarray  # weak signal #2 (text-skewed)
    regimes: list[str]  # clean_high | noisy_low | policy_edge | adversarial_spam


@dataclass(frozen=True)
class SpamDriftEpoch:
    """Single time-step slice for 6-epoch adversarial spam drift testing."""

    epoch: int
    texts: list[str]
    labels: np.ndarray  # 1 = spam, 0 = legitimate
    novel_tokens: list[str]


@dataclass(frozen=True)
class RagChunk:
    """Single indexed knowledge-base chunk in Dataset B."""

    chunk_id: str
    topic: str
    subtopic: str
    text: str
    true_quality: float  # ground-truth educational/editorial quality in [0, 1]
    predicted_quality: float  # distilled text-student P(quality) in [0, 1]
    token_count: int
    is_niche: bool


@dataclass(frozen=True)
class RagQuery:
    """Evaluation query in Dataset B with graded relevance and quality expectations."""

    query_id: str
    query_text: str
    topic: str
    subtopic: str
    is_niche: bool
    relevant_chunk_ids: set[str]


# Vocabulary banks separating high-quality structured prose, weak noisy prose, and policy edge cases
HIGH_QUALITY_LEXICON = [
    "empirical", "citation", "benchmark", "methodology", "reproducible", "peer-reviewed",
    "calibration", "architecture", "specification", "verification", "hypothesis", "baseline",
    "evidence", "ablation", "statistical", "measurement", "protocol", "structured",
    "documentation", "implementation", "deterministic", "latency", "throughput", "variance",
    "theorem", "derivation", "audit", "evaluation", "diagnostic", "provenance",
]

LOW_QUALITY_LEXICON = [
    "rumor", "unverified", "clickbait", "shocking", "opinion", "rant", "vague",
    "outdated", "broken", "incomplete", "guesswork", "hype", "sensational", "stub",
    "fragment", "speculation", "contradiction", "bias", "drama", "unconfirmed",
    "rambling", "anonymous", "thin", "shallow", "recycled", "spammy", "boilerplate",
]

POLICY_EDGE_LEXICON = [
    "clinical", "anatomy", "medical", "forensic", "historical", "literary",
    "explicit", "mature", "borderline", "controversial", "disputed", "sensitive",
    "satire", "educational", "moderation", "safety", "context", "nuance",
]

TOPIC_DOMAINS = [
    ("distributed_systems", ["consensus", "raft", "replication", "quorum", "partition", "idempotency"]),
    ("machine_learning", ["gradient", "regularization", "distillation", "calibration", "transformer", "embedding"]),
    ("cloud_finops", ["autoscaling", "provisioning", "warehouse", "credits", "caching", "egress"]),
    ("database_internals", ["btree", "wal", "compaction", "snapshot", "mvcc", "indexing"]),
    ("security_engineering", ["sandbox", "isolation", "privilege", "attestation", "secret", "boundary"]),
    ("retrieval_systems", ["bm25", "inverted", "ranking", "reranker", "recall", "precision"]),
    ("compiler_runtime", ["bytecode", "allocator", "gc", "inlining", "profiler", "jit"]),
    ("network_protocols", ["tls", "congestion", "backpressure", "multiplexing", "keepalive", "socket"]),
]

NICHE_ENTERPRISE_TOPICS = [
    ("legacy_erp_gl_sync", ["sap_idoc", "ledger_reconcile", "cost_center_4402", "gl_batch_lock"]),
    ("cold_chain_iot_fw", ["modbus_crc16", "sensor_drift_v3", "reefer_telemetry", "lora_retry"]),
    ("hipaa_edi_837", ["x12_837p", "clearinghouse_ack", "npi_qualifier", "remittance_835"]),
    ("mainframe_cics_mq", ["ebcdic_copybook", "cics_commarea", "mq_deadletter", "vsam_ksds"]),
    ("custom_fpga_dma", ["pcie_bar2", "scatter_gather", "axi_stream_fifo", "ring_descriptor"]),
]


def _sample_text_from_vocab(
    rng: np.random.Generator,
    primary_words: list[str],
    secondary_words: list[str],
    domain_words: list[str],
    n_words: int,
    include_citations: bool,
    include_headings: bool,
    include_hype_punct: bool,
) -> str:
    """Assemble a deterministic synthetic document with realistic lexical and structural cues.

    Args:
        rng: Seeded NumPy random generator.
        primary_words: Dominant class-bearing lexicon.
        secondary_words: Overlapping background lexicon creating realistic ambiguity.
        domain_words: Topical domain vocabulary.
        n_words: Target word count for the generated snippet.
        include_citations: Whether to emit inline reference markers like ``[1]``.
        include_headings: Whether to emit structured section headers.
        include_hype_punct: Whether to emit noisy punctuation cues.

    Returns:
        Deterministic synthetic text document.
    """
    n_prim = max(4, int(n_words * 0.45))
    n_sec = max(2, int(n_words * 0.20))
    n_dom = max(4, n_words - n_prim - n_sec)

    tokens = list(rng.choice(primary_words, size=n_prim, replace=True))
    tokens += list(rng.choice(secondary_words, size=n_sec, replace=True))
    tokens += list(rng.choice(domain_words, size=n_dom, replace=True))
    rng.shuffle(tokens)

    parts: list[str] = []
    if include_headings:
        parts.append("## Overview and Methodology")
    chunk_size = 12
    for idx in range(0, len(tokens), chunk_size):
        sentence = " ".join(tokens[idx : idx + chunk_size])
        if include_citations and idx % 24 == 0:
            sentence += f" [ref-{1 + (idx // 24)}]"
        if include_hype_punct and idx % 24 == 0:
            sentence += "!!!"
        else:
            sentence += "."
        parts.append(sentence)
    if include_headings:
        parts.append("## Empirical Verification")
    return " ".join(parts)


def extract_text_structural_features(text: str, token_length: int) -> np.ndarray:
    """Extract 4 zero-metadata structural signals observable on raw text alone.

    Unlike Wikipedia revision history or talk-page metadata (unavailable on enterprise
    PDFs or fresh blog posts), these features execute in microseconds on any text string.

    Args:
        text: Raw document string.
        token_length: Modeled full-document token length (300, 1,500, or 4,000).

    Returns:
        1D NumPy array ``[citation_density, heading_flag, length_norm, hype_punct_ratio]``.
    """
    n_chars = max(1, len(text))
    citation_density = text.count("[ref-") / max(1.0, len(text.split()) / 25.0)
    heading_flag = 1.0 if "## " in text else 0.0
    length_norm = min(1.0, token_length / 4000.0)
    hype_punct_ratio = text.count("!") / (n_chars / 100.0)
    return np.array([citation_density, heading_flag, length_norm, hype_punct_ratio], dtype=np.float64)


def generate_classification_corpus(n_docs: int = 4000, seed: int = 42) -> ClassificationCorpus:
    """Generate Dataset A: 4,000 multi-regime documents with metadata and weak signals.

    Includes clean positives, noisy negatives, subtle policy-edge boundary documents
    (where raw text and metadata partially disagree, reproducing Microsoft's off-diagonal
    active-sampling cells), and realistic token length regimes (300 / 1,500 / 4,000).

    Args:
        n_docs: Number of documents to synthesize (default 4,000).
        seed: Deterministic PRNG seed (default 42).

    Returns:
        A populated ``ClassificationCorpus`` instance.
    """
    rng = np.random.default_rng(seed)
    texts: list[str] = []
    labels = np.zeros(n_docs, dtype=np.int64)
    meta = np.zeros((n_docs, 4), dtype=np.float64)
    struct = np.zeros((n_docs, 4), dtype=np.float64)
    token_lengths = np.zeros(n_docs, dtype=np.int64)
    wiki_proxy = np.zeros(n_docs, dtype=np.float64)
    fineweb_proxy = np.zeros(n_docs, dtype=np.float64)
    regimes: list[str] = []

    length_choices = np.array([300, 1500, 4000], dtype=np.int64)
    length_probs = np.array([0.40, 0.40, 0.20])

    for i in range(n_docs):
        _, domain_words = TOPIC_DOMAINS[i % len(TOPIC_DOMAINS)]
        tok_len = int(rng.choice(length_choices, p=length_probs))
        token_lengths[i] = tok_len

        # Draw regime: 38% clean_high, 38% noisy_low, 24% policy_edge (hard boundary cases)
        u = rng.random()
        if u < 0.38:
            regime = "clean_high"
            y = 1
            factual = np.clip(rng.normal(0.82, 0.10), 0.0, 1.0)
            structure = np.clip(rng.normal(0.80, 0.11), 0.0, 1.0)
            maturity = np.clip(rng.normal(0.78, 0.12), 0.0, 1.0)
            controversy = np.clip(rng.normal(0.16, 0.10), 0.0, 1.0)
            text = _sample_text_from_vocab(
                rng,
                HIGH_QUALITY_LEXICON,
                LOW_QUALITY_LEXICON[:8],
                domain_words,
                n_words=52,
                include_citations=rng.random() < 0.85,
                include_headings=rng.random() < 0.82,
                include_hype_punct=rng.random() < 0.05,
            )
        elif u < 0.76:
            regime = "noisy_low"
            y = 0
            factual = np.clip(rng.normal(0.24, 0.12), 0.0, 1.0)
            structure = np.clip(rng.normal(0.28, 0.13), 0.0, 1.0)
            maturity = np.clip(rng.normal(0.26, 0.13), 0.0, 1.0)
            controversy = np.clip(rng.normal(0.74, 0.14), 0.0, 1.0)
            text = _sample_text_from_vocab(
                rng,
                LOW_QUALITY_LEXICON,
                HIGH_QUALITY_LEXICON[:8],
                domain_words,
                n_words=44,
                include_citations=rng.random() < 0.10,
                include_headings=rng.random() < 0.12,
                include_hype_punct=rng.random() < 0.78,
            )
        else:
            # Boundary / off-diagonal regime: text cues and hidden metadata often conflict
            # (e.g., polished prose with high edit-war controversy, or terse stub with solid citations).
            regime = "policy_edge"
            factual = np.clip(rng.normal(0.56, 0.22), 0.0, 1.0)
            structure = np.clip(rng.normal(0.54, 0.22), 0.0, 1.0)
            maturity = np.clip(rng.normal(0.52, 0.24), 0.0, 1.0)
            controversy = np.clip(rng.normal(0.46, 0.24), 0.0, 1.0)
            # True quality governed by non-linear additive metadata rule (matching EBM teacher ceiling)
            latent = 0.36 * factual + 0.24 * structure + 0.24 * maturity - 0.34 * controversy + 0.12
            prob_pos = 1.0 / (1.0 + np.exp(-10.0 * (latent - 0.42)))
            y = int(rng.random() < prob_pos)

            # Mix policy-edge vocabulary so surface keywords alone remain genuinely ambiguous
            if y == 1:
                prim = HIGH_QUALITY_LEXICON[:14] + POLICY_EDGE_LEXICON
                sec = LOW_QUALITY_LEXICON[:14]
            else:
                prim = LOW_QUALITY_LEXICON[:14] + POLICY_EDGE_LEXICON
                sec = HIGH_QUALITY_LEXICON[:14]
            text = _sample_text_from_vocab(
                rng,
                prim,
                sec,
                domain_words,
                n_words=48,
                include_citations=rng.random() < (0.62 if y == 1 else 0.32),
                include_headings=rng.random() < (0.58 if y == 1 else 0.35),
                include_hype_punct=rng.random() < (0.20 if y == 1 else 0.48),
            )

        labels[i] = y
        meta[i] = [factual, structure, maturity, controversy]
        struct[i] = extract_text_structural_features(text, tok_len)
        texts.append(text)
        regimes.append(regime)

        # Two weak proxy signals whose off-diagonal disagreement identifies boundary docs
        wiki_signal = np.clip(0.45 * maturity + 0.35 * factual - 0.30 * controversy + 0.22 + rng.normal(0, 0.08), 0.0, 1.0)
        text_signal = np.clip(0.45 * structure + 0.35 * struct[i, 0] + 0.20 * (1.0 - min(1.0, struct[i, 3])) + rng.normal(0, 0.12), 0.0, 1.0)
        wiki_proxy[i] = wiki_signal
        fineweb_proxy[i] = text_signal

    return ClassificationCorpus(
        texts=texts,
        labels=labels,
        metadata_features=meta,
        text_structural_features=struct,
        token_lengths=token_lengths,
        wiki_proxy=wiki_proxy,
        fineweb_proxy=fineweb_proxy,
        regimes=regimes,
    )


def generate_spam_drift_stream(
    n_epochs: int = 6,
    docs_per_epoch: int = 500,
    seed: int = 42,
) -> list[SpamDriftEpoch]:
    """Generate a 6-epoch adversarial spam drift stream to audit Medium's anti-LLM rule.

    Each epoch introduces fresh obfuscated spam campaign tokens (simulating crypto,
    casino, link-farm, and SEO-stuffing mutations) while legitimate tech prose stays stable.

    Args:
        n_epochs: Number of sequential time periods (default 6).
        docs_per_epoch: Documents per epoch (default 500, 20% spam).
        seed: Deterministic PRNG seed.

    Returns:
        Ordered list of ``SpamDriftEpoch`` slices.
    """
    rng = np.random.default_rng(seed + 101)
    base_spam = ["guaranteed_payout", "promo_code", "click_bio", "instant_bonus", "backlink_boost"]
    epoch_mutations = [
        ["airdrop_claim", "wallet_sync", "zero_risk_yield"],
        ["vip_mirror_link", "slot_jackpot_v2", "bet_fast_99"],
        ["seo_parasite_hub", "rank_overnight", "guest_post_farm"],
        ["telegram_signal_pro", "alpha_pump_bot", "insider_mint"],
        ["cloned_invoice_pdf", "urgent_wire_verify", "payroll_portal_x"],
        ["stealth_affiliate_q6", "redirect_cloaker", "burn_domain_77"],
    ]

    epochs: list[SpamDriftEpoch] = []
    for ep in range(n_epochs):
        novel = epoch_mutations[ep % len(epoch_mutations)]
        texts: list[str] = []
        labels = np.zeros(docs_per_epoch, dtype=np.int64)
        for idx in range(docs_per_epoch):
            _, domain_words = TOPIC_DOMAINS[idx % len(TOPIC_DOMAINS)]
            is_spam = idx < int(docs_per_epoch * 0.20)
            if is_spam:
                labels[idx] = 1
                # Later epochs shift progressively from legacy spam words to novel obfuscated tokens
                novel_share = min(0.72, 0.18 + 0.11 * ep)
                n_novel = max(2, int(14 * novel_share))
                n_base = max(2, 14 - n_novel)
                # Blend in legitimate tech domain tokens to fool naive keyword rules
                words = (
                    list(rng.choice(novel, size=n_novel, replace=True))
                    + list(rng.choice(base_spam, size=n_base, replace=True))
                    + list(rng.choice(domain_words, size=10, replace=True))
                )
            else:
                labels[idx] = 0
                words = (
                    list(rng.choice(HIGH_QUALITY_LEXICON, size=16, replace=True))
                    + list(rng.choice(domain_words, size=10, replace=True))
                )
            rng.shuffle(words)
            texts.append(" ".join(words) + ".")

        # Shuffle documents within each epoch so train/eval slices preserve the 20% spam prevalence
        perm = rng.permutation(docs_per_epoch)
        texts = [texts[i] for i in perm]
        labels = labels[perm]
        epochs.append(SpamDriftEpoch(epoch=ep, texts=texts, labels=labels, novel_tokens=novel))
    return epochs


def generate_rag_corpus(
    n_chunks: int = 2000,
    n_broad_queries: int = 40,
    n_niche_queries: int = 20,
    seed: int = 42,
) -> tuple[list[RagChunk], list[RagQuery]]:
    """Generate Dataset B: 2,000 chunks and 60 queries (40 broad + 20 niche/sparse).

    Broad topics contain abundant high-quality chunks alongside keyword-stuffed low-quality
    distractors (mirroring Wikipedia + web noise). Niche enterprise topics intentionally
    contain only 2-3 relevant chunks whose distilled quality probability sits in the
    borderline 0.36-0.52 range so Hard Binary Filtering (`P_quality >= 0.60`) visibly
    demonstrates zero-coverage collapse while Soft Quality-Aware Fusion stays resilient.

    Args:
        n_chunks: Total chunks in the synthetic index (default 2,000).
        n_broad_queries: Broad educational/technical queries (default 40).
        n_niche_queries: Sparse enterprise queries (default 20).
        seed: Deterministic PRNG seed.

    Returns:
        Tuple of ``(chunks, queries)``.
    """
    rng = np.random.default_rng(seed + 202)
    chunks: list[RagChunk] = []
    broad_subtopics = ["architecture", "tradeoffs", "failure_modes", "tuning", "benchmarks"]

    # Reserve 60 chunks for 20 niche enterprise subtopics (3 relevant borderline chunks each)
    niche_count = n_niche_queries * 3
    broad_count = n_chunks - niche_count

    chunk_idx = 0
    broad_lookup: dict[tuple[str, str], list[str]] = {}

    for i in range(broad_count):
        topic, domain_words = TOPIC_DOMAINS[i % len(TOPIC_DOMAINS)]
        subtopic = broad_subtopics[(i // len(TOPIC_DOMAINS)) % len(broad_subtopics)]
        key = (topic, subtopic)
        broad_lookup.setdefault(key, [])

        # 52% high quality, 48% keyword-rich low-quality distractors (outdated/opinionated/noisy)
        is_high_q = (i % 2 == 0) or (rng.random() < 0.04)
        if is_high_q:
            true_q = float(np.clip(rng.normal(0.84, 0.08), 0.55, 0.99))
            pred_q = float(np.clip(true_q + rng.normal(0.0, 0.06), 0.05, 0.99))
            body = _sample_text_from_vocab(
                rng,
                HIGH_QUALITY_LEXICON,
                [topic, subtopic],
                domain_words,
                n_words=42,
                include_citations=True,
                include_headings=True,
                include_hype_punct=False,
            )
            # Include clean query terms without artificial keyword stuffing
            text = f"{topic} {subtopic} " + body
            tok_cnt = int(rng.integers(240, 380))
        else:
            true_q = float(np.clip(rng.normal(0.22, 0.09), 0.02, 0.44))
            pred_q = float(np.clip(true_q + rng.normal(0.0, 0.07), 0.02, 0.54))
            # Keyword-stuffed distractor repeats topic/subtopic/domain words so BM25 ranks it high
            stuffed = f"{topic} {subtopic} {domain_words[0]} {domain_words[1]} {topic} {subtopic} "
            body = _sample_text_from_vocab(
                rng,
                LOW_QUALITY_LEXICON,
                domain_words,
                domain_words,
                n_words=38,
                include_citations=False,
                include_headings=False,
                include_hype_punct=True,
            )
            text = stuffed + body
            tok_cnt = int(rng.integers(280, 440))

        cid = f"chk_{chunk_idx:04d}"
        chunk_idx += 1
        chunks.append(
            RagChunk(
                chunk_id=cid,
                topic=topic,
                subtopic=subtopic,
                text=text,
                true_quality=round(true_q, 4),
                predicted_quality=round(pred_q, 4),
                token_count=tok_cnt,
                is_niche=False,
            )
        )
        broad_lookup[key].append(cid)

    # Synthesize 20 niche/sparse enterprise query pockets (3 terse operational runbook chunks each)
    niche_lookup: dict[tuple[str, str], list[str]] = {}
    for q_idx in range(n_niche_queries):
        topic, domain_words = NICHE_ENTERPRISE_TOPICS[q_idx % len(NICHE_ENTERPRISE_TOPICS)]
        subtopic = f"incident_runbook_{q_idx:02d}"
        key = (topic, subtopic)
        niche_lookup[key] = []
        for copy_i in range(3):
            # Terse internal runbooks lack academic citations/polish, so text-only quality
            # students score them in the borderline 0.36-0.52 band (below a 0.60 hard cutoff)
            # even though they are the ONLY factually relevant documents in the corpus.
            true_q = float(np.clip(0.68 - 0.04 * copy_i + rng.normal(0.0, 0.04), 0.55, 0.80))
            pred_q = float(np.clip(0.46 - 0.04 * copy_i + rng.normal(0.0, 0.03), 0.34, 0.54))
            cid = f"chk_{chunk_idx:04d}"
            chunk_idx += 1
            text = (
                f"{topic} {subtopic} "
                + " ".join(domain_words)
                + f" internal operational runbook step {copy_i + 1} patch verify rollback."
            )
            chunks.append(
                RagChunk(
                    chunk_id=cid,
                    topic=topic,
                    subtopic=subtopic,
                    text=text,
                    true_quality=round(true_q, 4),
                    predicted_quality=round(pred_q, 4),
                    token_count=int(rng.integers(180, 260)),
                    is_niche=True,
                )
            )
            niche_lookup[key].append(cid)

    # Build 40 broad queries + 20 niche queries
    queries: list[RagQuery] = []
    broad_keys = sorted(broad_lookup.keys())
    for q_idx in range(n_broad_queries):
        topic, subtopic = broad_keys[q_idx % len(broad_keys)]
        domain_words = dict(TOPIC_DOMAINS)[topic]
        q_text = f"{topic} {subtopic} {domain_words[0]} {domain_words[1]}"
        queries.append(
            RagQuery(
                query_id=f"q_broad_{q_idx:02d}",
                query_text=q_text,
                topic=topic,
                subtopic=subtopic,
                is_niche=False,
                relevant_chunk_ids=set(broad_lookup[(topic, subtopic)]),
            )
        )

    for q_idx, (key, cids) in enumerate(sorted(niche_lookup.items())):
        topic, subtopic = key
        domain_words = dict(NICHE_ENTERPRISE_TOPICS)[topic]
        q_text = f"{topic} {subtopic} {domain_words[0]} {domain_words[1]}"
        queries.append(
            RagQuery(
                query_id=f"q_niche_{q_idx:02d}",
                query_text=q_text,
                topic=topic,
                subtopic=subtopic,
                is_niche=True,
                relevant_chunk_ids=set(cids),
            )
        )

    return chunks, queries
