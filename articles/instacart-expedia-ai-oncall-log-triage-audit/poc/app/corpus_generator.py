"""Deterministic 50-incident OpenTelemetry (OTel) JSON and stack-trace corpus generator.

Generates 50 noisy production-style incident bundles (12K-85K raw tokens each) across
the five fault classes documented in Instacart's Blueberry post and Expedia's AI
log-reading post. Every bundle carries ground-truth root causes, injected decoys,
and structured telemetry snapshots so downstream triage strategies can be compared
apples-to-apples at $0.00 local cost.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import random
from typing import Any


FAULT_CLASSES: tuple[str, ...] = (
    "deploy_enum_mismatch",
    "buried_warn_smoking_gun",
    "offheap_python_driver_oom",
    "unfiltered_merge_spill",
    "k8s_jobmanager_storm",
)

SERVICES_BY_CLASS: dict[str, tuple[str, str]] = {
    "deploy_enum_mismatch": ("checkout-routing-api", "prod-fulfillment"),
    "buried_warn_smoking_gun": ("device-push-gateway", "prod-notifications"),
    "offheap_python_driver_oom": ("spark-pricing-udf-job", "prod-data-eng"),
    "unfiltered_merge_spill": ("iceberg-catalog-merge-job", "prod-lakehouse"),
    "k8s_jobmanager_storm": ("flink-jobmanager-cluster", "prod-streaming"),
}

# Realistic high-frequency background templates that inflate raw log bundles
BACKGROUND_TEMPLATES: tuple[tuple[int, str, str], ...] = (
    (9, "INFO", "GET /healthz HTTP/1.1 status=200 latency_ms={ms} pod={pod} req_id={uid}"),
    (9, "INFO", "KafkaConsumer heartbeat group=triage-v2 partition={part} offset={off} req_id={uid}"),
    (9, "INFO", "ConnectionPool checkout pool=pg-primary active=14 idle=6 wait_ms={ms} trace={uid}"),
    (9, "INFO", "MetricsExporter flush series=1420 bytes=68412 endpoint=10.24.{ip1}.{ip2}:4318 req={uid}"),
    (9, "INFO", "G1GC Young Pause duration_ms={ms} eden_mb=512 survivor_mb=64 pod={pod} id={uid}"),
    (13, "WARN", "RetryPolicy transient socket timeout upstream=10.24.{ip1}.{ip2}:8443 attempt=1/3 req={uid}"),
)


@dataclass
class IncidentBundle:
    """Single deterministic incident bundle combining raw OTel logs and structured telemetry.

    Attributes:
        incident_id: Stable identifier (`INC-01` .. `INC-50`).
        fault_class: One of the five Instacart/Expedia fault classes.
        service: Originating microservice or Spark/Flink job name.
        namespace: Kubernetes namespace owning the workload.
        team_id: Team profile slot (`team-01` .. `team-60`) for cache-fragmentation modeling.
        raw_logs: Chronological list of OTel-shaped JSON log records.
        structured_telemetry: Compact pre-aggregated plan, catalog, or cluster telemetry.
        root_cause_id: Ground-truth causal label expected from a correct diagnosis.
        decoy_culprit_ids: Plausible red-herring culprits injected to test context rot.
        smoking_gun_line_ids: Line indices inside `raw_logs` carrying the true root evidence.
        smoking_gun_severity: Severity level (`WARN`, `INFO`, or `ERROR`) of the key clue.
        raw_token_count: Measured approximate token footprint of the serialized raw log bundle.
        decoy_line_count: Count of decoy error/warning records injected into the bundle.
    """

    incident_id: str
    fault_class: str
    service: str
    namespace: str
    team_id: str
    raw_logs: list[dict[str, Any]]
    structured_telemetry: dict[str, Any]
    root_cause_id: str
    decoy_culprit_ids: list[str]
    smoking_gun_line_ids: list[int]
    smoking_gun_severity: str
    raw_token_count: int
    decoy_line_count: int
    metadata: dict[str, Any] = field(default_factory=dict)


def estimate_tokens(text: str) -> int:
    """Estimate LLM token count deterministically without external tokenizer downloads.

    Args:
        text: Serialized prompt, JSON log record, or anomaly dossier text.

    Returns:
        Approximate token count using the standard 4-characters-per-token heuristic
        calibrated against JSON-heavy observability payloads.
    """
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _make_hex(rng: random.Random, length: int) -> str:
    """Return a deterministic lowercase hex string of the requested length."""
    return "".join(rng.choices("0123456789abcdef", k=length))


def _otel_record(
    idx: int,
    ts_sec: int,
    service: str,
    namespace: str,
    severity_num: int,
    severity_text: str,
    body: str,
    trace_id: str,
    span_id: str,
    attrs: dict[str, Any],
) -> dict[str, Any]:
    """Construct a standards-aligned OpenTelemetry (OTel) JSON log record."""
    minute, sec = divmod(ts_sec, 60)
    hour, minute = divmod(minute, 60)
    return {
        "LineId": idx,
        "Timestamp": f"2026-11-12T{hour % 24:02d}:{minute:02d}:{sec:02d}Z",
        "TraceId": trace_id,
        "SpanId": span_id,
        "SeverityNumber": severity_num,
        "SeverityText": severity_text,
        "Resource": {
            "service.name": service,
            "k8s.namespace.name": namespace,
            "k8s.cluster.name": "prod-us-east-1",
        },
        "Body": body,
        "Attributes": attrs,
    }


def _build_fault_payload(
    fault_class: str,
    rng: random.Random,
    variant_idx: int,
) -> tuple[str, list[str], str, list[tuple[int, str, str, dict[str, Any]]], list[tuple[int, str, str, dict[str, Any]]], dict[str, Any]]:
    """Return ground truth, decoys, smoking-gun lines, decoy templates, and structured telemetry.

    Args:
        fault_class: Target fault family modeled on Instacart or Expedia production incidents.
        rng: Seeded random generator for deterministic variation across the 10 variants.
        variant_idx: Index (`0..9`) within the fault class.

    Returns:
        Tuple of `(root_cause_id, decoy_ids, smoking_gun_severity, smoking_gun_specs,
        decoy_specs, structured_telemetry)`.
    """
    if fault_class == "deploy_enum_mismatch":
        enum_val = f"EXPRESS_{10 + variant_idx * 5}M"
        root_id = "orm_delivery_window_enum_mismatch"
        decoys = ["upstream_gateway_502_timeout", "redis_pool_exhaustion_spike"]
        sg_specs = [
            (
                17,
                "ERROR",
                (
                    f"ValidationError InvalidDeliveryWindowEnum value='{enum_val}' "
                    f"not in allowed_enum={{STANDARD,PRIORITY,SCHEDULED}} "
                    f"migration=20261112_delivery_slot_v3\n"
                    f"  at app/models/order_slot.py:142 in coerce_window\n"
                    f"  at app/services/checkout.py:88 in persist_slot"
                ),
                {"deploy.sha": f"sha9f{variant_idx}a2c", "migration.id": "20261112_delivery_slot_v3", "signal": "root_cause"},
            )
        ]
        decoy_specs = [
            (
                17,
                "ERROR",
                "HTTP 502 Bad Gateway upstream=cart-pricing-svc retry_exhausted=true timeout_ms=2500",
                {"culprit_hint": "upstream_gateway_502_timeout", "signal": "decoy"},
            ),
            (
                13,
                "WARN",
                "RedisPool high wait_queue depth=94 key_prefix=session_lock fallback=bypass",
                {"culprit_hint": "redis_pool_exhaustion_spike", "signal": "decoy"},
            ),
        ]
        structured = {
            "source": "instacart_mcp_deploy_and_anomalies",
            "recent_deploy": {"sha": f"sha9f{variant_idx}a2c", "migration": "20261112_delivery_slot_v3", "delta_minutes": 4},
            "top_exception_signature": f"InvalidDeliveryWindowEnum:{enum_val}",
            "root_cause_signal": root_id,
        }
        return root_id, decoys, "ERROR", sg_specs, decoy_specs, structured

    if fault_class == "buried_warn_smoking_gun":
        part = 3 + variant_idx
        root_id = "preexisting_empty_device_subscriber_config"
        decoys = ["recent_pr_4812_null_check_warning", "apns_tls_handshake_jitter"]
        # Continuous 34-hour WARN smoking gun — naive ERROR-only filters drop this completely!
        sg_specs = [
            (
                13,
                "WARN",
                f"updateDeviceConfig subscriber_list=[] age_hours=34 partition={part} delivery_dropped=true config_rev=stale_r19",
                {"config.age_hours": 34, "subscriber_count": 0, "signal": "root_cause"},
            )
        ]
        decoy_specs = [
            (
                17,
                "ERROR",
                f"PR-4812 canary feature_flag=push_batch_v2 NullPointerException caught_and_recovered=true batch_id=b{variant_idx}",
                {"pr_number": 4812, "culprit_hint": "recent_pr_4812_null_check_warning", "signal": "decoy"},
            ),
            (
                17,
                "ERROR",
                "APNS TLS handshake jitter latency_ms=1120 retried_ok=true region=us-east-1",
                {"culprit_hint": "apns_tls_handshake_jitter", "signal": "decoy"},
            ),
        ]
        structured = {
            "source": "instacart_mcp_pr_and_config_history",
            "recent_pr_4812_exonerated": True,
            "continuous_warn_age_hours": 34,
            "empty_subscriber_partitions": [part],
            "root_cause_signal": root_id,
        }
        return root_id, decoys, "WARN", sg_specs, decoy_specs, structured

    if fault_class == "offheap_python_driver_oom":
        heap_pct = 11 + (variant_idx % 13)  # Exact Expedia 11%-23% JVM heap range
        root_id = "offheap_python_worker_driver_cgroup_oom"
        decoys = ["jvm_executor_heap_exhaustion", "spark_shuffle_fetch_failed"]
        # Key diagnostic proof arrives as INFO telemetry + kernel exit_code=137
        sg_specs = [
            (
                9,
                "INFO",
                f"ExecutorMetrics jvm_heap_peak_pct={heap_pct}% allocated_jvm_gb=16 python_worker_rss_gb=15.9 cgroup_limit_gb=16.0 driver_transfer_buffer_mb=3890",
                {"jvm_heap_peak_pct": heap_pct, "offheap_saturation_pct": 99.4, "signal": "root_cause"},
            ),
            (
                17,
                "ERROR",
                f"ContainerKilled exit_code=137 reason=OOMKilled cgroup_oom_kill=true jvm_heap_peak_pct={heap_pct}% offheap_python_udf=true",
                {"exit_code": 137, "cgroup_oom_kill": True, "signal": "root_cause"},
            ),
        ]
        decoy_specs = [
            (
                17,
                "ERROR",
                "HistoricalTaskLog java.lang.OutOfMemoryError: Java heap space (replayed from archived stage attempt 0)",
                {"culprit_hint": "jvm_executor_heap_exhaustion", "signal": "decoy"},
            ),
            (
                17,
                "ERROR",
                "FetchFailedException shuffle_block_fetch_failed executor_lost=true retrying_stage=14",
                {"culprit_hint": "spark_shuffle_fetch_failed", "signal": "decoy"},
            ),
        ]
        structured = {
            "source": "expedia_spark_executor_summary",
            "jvm_heap_peak_pct": heap_pct,
            "python_worker_rss_gb": 15.9,
            "cgroup_limit_gb": 16.0,
            "exit_code": 137,
            "recommended_action": "cap_python_udf_batch_and_driver_buffer_do_not_double_jvm_heap",
            "root_cause_signal": root_id,
        }
        return root_id, decoys, "INFO", sg_specs, decoy_specs, structured

    if fault_class == "unfiltered_merge_spill":
        spill_gb = round(42.0 + variant_idx * 4.5, 1)
        root_id = "unfiltered_merge_into_full_scan_and_spill"
        decoys = ["healthy_99pct_memory_zero_spill_stage", "skipped_cte_cache_hit_stage"]
        sg_specs = [
            (
                13,
                "WARN",
                f"PhysicalPlan MERGE INTO prod_bookings_iceberg ON target.id=src.id predicate_pushdown=NONE when_not_matched_by_source=DELETE rows_scanned=48200000 spill_disk_gb={spill_gb}",
                {"predicate_pushdown": "NONE", "spill_disk_gb": spill_gb, "data_loss_risk": True, "signal": "root_cause"},
            )
        ]
        decoy_specs = [
            (
                13,
                "WARN",
                "StageSummary stage_id=8 peak_exec_mem_pct=99.1% spill_disk_gb=0.0 status=SUCCEEDED cache_hit=true",
                {"culprit_hint": "healthy_99pct_memory_zero_spill_stage", "signal": "decoy"},
            ),
            (
                13,
                "WARN",
                "SQLPlan stage_id=4 Exchange skipped_stage=true cte_reuse_cache=HIT duration_ms=12",
                {"culprit_hint": "skipped_cte_cache_hit_stage", "signal": "decoy"},
            ),
        ]
        structured = {
            "source": "expedia_spark_sql_plan_and_trino_mcp",
            "physical_plan_op": "MERGE INTO (unfiltered target ON + WHEN NOT MATCHED BY SOURCE)",
            "rows_scanned": 48_200_000,
            "spill_disk_gb": spill_gb,
            "iceberg_snapshot_stale_days": 34,
            "root_cause_signal": root_id,
        }
        return root_id, decoys, "WARN", sg_specs, decoy_specs, structured

    # k8s_jobmanager_storm
    node_name = f"k8s-data-pool-{variant_idx + 1:02d}"
    root_id = "k8s_jobmanager_cluster_leadership_loss"
    decoys = ["downstream_kafka_consumer_lag_p1", "checkpoint_s3_put_timeout_p2"]
    sg_specs = [
        (
            17,
            "ERROR",
            f"JobManagerLostLeadership etcd_lease_expired=true node={node_name} pod_eviction_reason=NodeNotReady affected_namespaces=8 correlated_alerts=90",
            {"k8s.node.name": node_name, "correlated_alerts": 90, "signal": "root_cause"},
        )
    ]
    decoy_specs = [
        (
            17,
            "ERROR",
            "AlertFired severity=P1 ConsumerGroupLagExceeded lag=1450000 namespace=prod-etl-pipe",
            {"culprit_hint": "downstream_kafka_consumer_lag_p1", "signal": "decoy"},
        ),
        (
            17,
            "ERROR",
            "AlertFired severity=P2 CheckpointStorageTimeout s3_put_ms=30000 namespace=prod-metrics",
            {"culprit_hint": "checkpoint_s3_put_timeout_p2", "signal": "decoy"},
        ),
    ]
    structured = {
        "source": "instacart_mcp_k8s_cluster_events",
        "cluster_event": f"NodeNotReady:{node_name}",
        "jobmanager_leadership_lost": True,
        "correlated_alerts_in_window": 90,
        "root_cause_signal": root_id,
    }
    return root_id, decoys, "ERROR", sg_specs, decoy_specs, structured


def generate_corpus(seed: int = 42, count: int = 50) -> list[IncidentBundle]:
    """Deterministically generate noisy production-style OTel incident bundles.

    Args:
        seed: Random seed ensuring byte-for-byte reproducible corpora across runs.
        count: Total number of incident bundles to generate (default 50; 10 per fault class).

    Returns:
        List of `IncidentBundle` objects spanning 12K-85K raw tokens each.
    """
    rng = random.Random(seed)
    bundles: list[IncidentBundle] = []

    for idx in range(count):
        fault_class = FAULT_CLASSES[idx % len(FAULT_CLASSES)]
        variant_idx = idx // len(FAULT_CLASSES)
        service, namespace = SERVICES_BY_CLASS[fault_class]
        team_id = f"team-{(idx % 60) + 1:02d}"

        root_id, decoys, sg_sev, sg_specs, decoy_specs, structured = _build_fault_payload(
            fault_class, rng, variant_idx
        )

        # Target 12K-85K raw tokens per bundle (~115 to ~730 OTel JSON log records;
        # each serialized OTel record averages ~112 tokens with TraceId/SpanId/Resource).
        target_lines = rng.randint(115, 730)
        decoy_count = rng.randint(18, max(26, target_lines // 14))
        sg_positions = sorted(
            rng.sample(range(target_lines // 4, (target_lines * 3) // 4), k=len(sg_specs))
        )
        sg_map = {pos: spec for pos, spec in zip(sg_positions, sg_specs)}

        # Pick decoy positions avoiding smoking-gun slots
        candidate_positions = [p for p in range(target_lines) if p not in sg_map]
        decoy_positions = set(rng.sample(candidate_positions, k=min(decoy_count, len(candidate_positions))))

        raw_logs: list[dict[str, Any]] = []
        base_ts = 36_000 + idx * 120
        shared_trace = _make_hex(rng, 32)

        for line_idx in range(target_lines):
            ts_sec = base_ts + (line_idx // 6)
            span_id = _make_hex(rng, 16)
            if line_idx in sg_map:
                sev_num, sev_txt, body, attrs = sg_map[line_idx]
                rec = _otel_record(
                    line_idx, ts_sec, service, namespace, sev_num, sev_txt, body, shared_trace, span_id, attrs
                )
            elif line_idx in decoy_positions:
                sev_num, sev_txt, body_tpl, attrs = decoy_specs[line_idx % len(decoy_specs)]
                uid = _make_hex(rng, 12)
                body = f"{body_tpl} req_id={uid} pod={service}-{rng.randint(1, 9)}"
                rec = _otel_record(
                    line_idx,
                    ts_sec,
                    service,
                    namespace,
                    sev_num,
                    sev_txt,
                    body,
                    _make_hex(rng, 32),
                    span_id,
                    attrs,
                )
            else:
                sev_num, sev_txt, tpl = BACKGROUND_TEMPLATES[line_idx % len(BACKGROUND_TEMPLATES)]
                body = tpl.format(
                    ms=rng.randint(2, 48),
                    pod=f"{service}-{rng.randint(1, 12)}",
                    part=rng.randint(0, 31),
                    off=rng.randint(100_000, 999_999),
                    ip1=rng.randint(1, 250),
                    ip2=rng.randint(1, 250),
                    uid=_make_hex(rng, 16),
                )
                rec = _otel_record(
                    line_idx,
                    ts_sec,
                    service,
                    namespace,
                    sev_num,
                    sev_txt,
                    body,
                    _make_hex(rng, 32),
                    span_id,
                    {"env": "prod", "component": "runtime"},
                )
            raw_logs.append(rec)

        serialized = json.dumps(raw_logs, separators=(",", ":"))
        raw_tokens = estimate_tokens(serialized)

        bundles.append(
            IncidentBundle(
                incident_id=f"INC-{idx + 1:02d}",
                fault_class=fault_class,
                service=service,
                namespace=namespace,
                team_id=team_id,
                raw_logs=raw_logs,
                structured_telemetry=structured,
                root_cause_id=root_id,
                decoy_culprit_ids=decoys,
                smoking_gun_line_ids=sg_positions,
                smoking_gun_severity=sg_sev,
                raw_token_count=raw_tokens,
                decoy_line_count=len(decoy_positions),
                metadata={
                    "total_lines": len(raw_logs),
                    "smoking_gun_depth_ratio": round(sg_positions[0] / max(1, len(raw_logs)), 3),
                },
            )
        )

    return bundles


def save_corpus_summary(bundles: list[IncidentBundle], output_path: Path) -> dict[str, Any]:
    """Persist a lightweight JSON summary of the 50-incident corpus to `poc/data/`.

    Args:
        bundles: Generated incident bundles.
        output_path: Destination JSON file path.

    Returns:
        Summary dictionary written to disk.
    """
    summary = {
        "incident_count": len(bundles),
        "fault_class_counts": {
            fc: sum(1 for b in bundles if b.fault_class == fc) for fc in FAULT_CLASSES
        },
        "raw_token_min": min(b.raw_token_count for b in bundles),
        "raw_token_median": sorted(b.raw_token_count for b in bundles)[len(bundles) // 2],
        "raw_token_max": max(b.raw_token_count for b in bundles),
        "raw_token_mean": round(sum(b.raw_token_count for b in bundles) / max(1, len(bundles)), 1),
        "incidents": [
            {
                "incident_id": b.incident_id,
                "fault_class": b.fault_class,
                "service": b.service,
                "namespace": b.namespace,
                "team_id": b.team_id,
                "total_lines": len(b.raw_logs),
                "raw_token_count": b.raw_token_count,
                "decoy_line_count": b.decoy_line_count,
                "smoking_gun_severity": b.smoking_gun_severity,
                "root_cause_id": b.root_cause_id,
                "decoy_culprit_ids": b.decoy_culprit_ids,
            }
            for b in bundles
        ],
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
