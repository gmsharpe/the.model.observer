#!/usr/bin/env python3
"""Centralized Studio FinOps Budget Guardrail & Progressive Circuit Breaker.

Enforces three progressive budget states across BOTH:
1. Per-experiment spend (`experiment_cap_usd`)
2. Studio-wide monthly spend across all 49 articles (`global_monthly_budget_usd`)

Progressive thresholds (configurable in `%USERPROFILE%\\.tmo-cloud-admin\\admin.env`):
- **WARN_CLOSE (`>= 70%`)**: First prominent warning when spend gets close to cap.
- **WARN_CLOSER (`>= 90%`)**: Escalated warning when spend gets even closer to cap.
- **HARD_STOP (`>= 100%`)**: Immediately halts the experiment (`BudgetExceededError` /
  CLI exit code `42`) BEFORE dispatching further Terraform applies, probes, or API calls.

Reads ONLY non-secret budget keys from the centralized vault (never touches cloud admin keys).
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any

BUDGET_EXCEEDED_EXIT_CODE = 42

DEFAULT_GLOBAL_MONTHLY_BUDGET_USD = 25.00
DEFAULT_WARN_CLOSE_PCT = 70.0
DEFAULT_WARN_CLOSER_PCT = 90.0
DEFAULT_HARD_STOP_PCT = 100.0

BUDGET_ONLY_KEYS = {
    "TMO_GLOBAL_MONTHLY_BUDGET_USD",
    "TMO_BUDGET_WARN_CLOSE_PCT",
    "TMO_BUDGET_WARN_CLOSER_PCT",
    "TMO_BUDGET_HARD_STOP_PCT",
    "TMO_AUTO_DESTROY_ON_EXCEED",
}


class BudgetExceededError(RuntimeError):
    """Raised immediately when an experiment or monthly studio budget cap is reached/exceeded."""

    def __init__(self, message: str, *, scope: str, spent_usd: float, limit_usd: float) -> None:
        super().__init__(message)
        self.scope = scope
        self.spent_usd = spent_usd
        self.limit_usd = limit_usd


@dataclass
class BudgetPolicy:
    """Resolved progressive budget policy."""

    global_monthly_budget_usd: float = DEFAULT_GLOBAL_MONTHLY_BUDGET_USD
    warn_close_pct: float = DEFAULT_WARN_CLOSE_PCT
    warn_closer_pct: float = DEFAULT_WARN_CLOSER_PCT
    hard_stop_pct: float = DEFAULT_HARD_STOP_PCT
    auto_destroy_on_exceed: bool = False


@dataclass
class BudgetEvent:
    """Recorded alert or hard-stop evaluation event."""

    timestamp_utc: str
    scope: str  # "experiment" | "global_monthly"
    level: str  # "OK" | "WARN_CLOSE" | "WARN_CLOSER" | "HARD_STOP"
    projected_usd: float
    limit_usd: float
    pct_used: float
    remaining_usd: float
    message: str


def default_vault_path() -> Path:
    """Return path to the centralized vault outside the git repository."""
    override = os.environ.get("TMO_ADMIN_ENV_FILE", "").strip()
    if override:
        return Path(override)
    pointer = Path(__file__).resolve().parents[2] / ".tmo_vault_path"
    if pointer.exists():
        val = pointer.read_text(encoding="utf-8", errors="ignore").strip()
        if val:
            return Path(val)
    return Path.home() / ".tmo-cloud-admin" / "admin.env"


def default_ledger_path() -> Path:
    """Return path to the persistent studio monthly spend ledger outside git."""
    override = os.environ.get("TMO_SPEND_LEDGER_PATH", "").strip()
    if override:
        return Path(override)
    return default_vault_path().parent / "spend_ledger.json"


def load_budget_policy(vault_path: Path | None = None) -> BudgetPolicy:
    """Load non-secret budget policy from centralized vault + environment overrides.

    Never reads cloud admin secrets; ignores all keys outside `BUDGET_ONLY_KEYS`.
    """
    raw: dict[str, str] = {}
    vp = vault_path or default_vault_path()
    if vp.exists():
        for line in vp.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.strip()
            if k in BUDGET_ONLY_KEYS:
                raw[k] = v.strip().strip('"').strip("'")

    # Process environment variables override file defaults when explicitly set
    for k in BUDGET_ONLY_KEYS:
        if os.environ.get(k):
            raw[k] = os.environ[k].strip()

    def _f(key: str, default: float) -> float:
        try:
            val = float(raw.get(key, default))
            return val if val > 0 else default
        except ValueError:
            return default

    warn_close = _f("TMO_BUDGET_WARN_CLOSE_PCT", DEFAULT_WARN_CLOSE_PCT)
    warn_closer = max(warn_close + 1.0, _f("TMO_BUDGET_WARN_CLOSER_PCT", DEFAULT_WARN_CLOSER_PCT))
    hard_stop = max(warn_closer + 1.0, _f("TMO_BUDGET_HARD_STOP_PCT", DEFAULT_HARD_STOP_PCT))
    auto_destroy = raw.get("TMO_AUTO_DESTROY_ON_EXCEED", "false").lower() in ("1", "true", "yes")

    return BudgetPolicy(
        global_monthly_budget_usd=_f("TMO_GLOBAL_MONTHLY_BUDGET_USD", DEFAULT_GLOBAL_MONTHLY_BUDGET_USD),
        warn_close_pct=warn_close,
        warn_closer_pct=warn_closer,
        hard_stop_pct=hard_stop,
        auto_destroy_on_exceed=auto_destroy,
    )


def _current_month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


class SpendLedger:
    """Month-partitioned JSON spend ledger stored outside the git repo."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_ledger_path()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"months": {}}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {"months": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def monthly_total_usd(self, month_key: str | None = None) -> float:
        mk = month_key or _current_month_key()
        data = self._load()
        entries = data.get("months", {}).get(mk, [])
        return round(sum(float(e.get("cost_usd", 0.0)) for e in entries), 6)

    def monthly_entries(self, month_key: str | None = None) -> list[dict[str, Any]]:
        mk = month_key or _current_month_key()
        data = self._load()
        return list(data.get("months", {}).get(mk, []))

    def monthly_by_article(self, month_key: str | None = None) -> dict[str, dict[str, Any]]:
        """Aggregate monthly spend separately per article (with per-provider subtotals)."""
        entries = self.monthly_entries(month_key)
        total_all = sum(float(e.get("cost_usd", 0.0)) for e in entries)
        grouped: dict[str, dict[str, Any]] = {}
        for e in entries:
            slug = str(e.get("article_slug") or "unattributed")
            prov = str(e.get("provider") or "unknown")
            cost = float(e.get("cost_usd", 0.0))
            rec = grouped.setdefault(
                slug,
                {"total_usd": 0.0, "runs": 0, "by_provider_usd": {}, "last_utc": ""},
            )
            rec["total_usd"] = round(rec["total_usd"] + cost, 6)
            rec["runs"] += 1
            rec["by_provider_usd"][prov] = round(rec["by_provider_usd"].get(prov, 0.0) + cost, 6)
            ts = str(e.get("timestamp_utc") or "")
            if ts > rec["last_utc"]:
                rec["last_utc"] = ts
        for slug, rec in grouped.items():
            rec["share_of_global_pct"] = round((rec["total_usd"] / total_all) * 100.0, 2) if total_all > 0 else 0.0
        return dict(sorted(grouped.items(), key=lambda kv: (-kv[1]["total_usd"], kv[0])))

    def article_monthly_total_usd(self, article_slug: str, month_key: str | None = None) -> float:
        by_art = self.monthly_by_article(month_key)
        return float(by_art.get(article_slug, {}).get("total_usd", 0.0))

    def record(
        self,
        *,
        article_slug: str,
        provider: str,
        cost_usd: float,
        note: str = "",
        month_key: str | None = None,
    ) -> float:
        """Append a live cloud/API spend entry and return the updated monthly total."""
        mk = month_key or _current_month_key()
        data = self._load()
        months = data.setdefault("months", {})
        entries = months.setdefault(mk, [])
        entries.append(
            {
                "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "article_slug": article_slug,
                "provider": provider,
                "cost_usd": round(max(0.0, cost_usd), 6),
                "note": note,
            }
        )
        self._save(data)
        return self.monthly_total_usd(mk)


class BudgetGuard:
    """Progressive 70% / 90% / 100% budget circuit breaker for live PoC runs."""

    def __init__(
        self,
        *,
        experiment_cap_usd: float,
        policy: BudgetPolicy | None = None,
        ledger: SpendLedger | None = None,
        emit_stderr: bool = True,
    ) -> None:
        self.experiment_cap_usd = max(0.01, float(experiment_cap_usd))
        self.policy = policy or load_budget_policy()
        self.ledger = ledger or SpendLedger()
        self.emit_stderr = emit_stderr
        self.experiment_spent_usd = 0.0
        self.events: list[BudgetEvent] = []
        self._emitted_levels: set[tuple[str, str]] = set()

    def _classify(self, projected_usd: float, limit_usd: float) -> tuple[str, float]:
        pct = (projected_usd / max(limit_usd, 1e-9)) * 100.0
        if pct >= self.policy.hard_stop_pct or projected_usd > limit_usd + 1e-9:
            return "HARD_STOP", round(pct, 2)
        if pct >= self.policy.warn_closer_pct:
            return "WARN_CLOSER", round(pct, 2)
        if pct >= self.policy.warn_close_pct:
            return "WARN_CLOSE", round(pct, 2)
        return "OK", round(pct, 2)

    def _evaluate_scope(self, scope: str, projected_usd: float, limit_usd: float, label: str) -> BudgetEvent:
        level, pct = self._classify(projected_usd, limit_usd)
        remaining = round(max(0.0, limit_usd - projected_usd), 4)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        if level == "HARD_STOP":
            msg = (
                f"[BUDGET HARD STOP — EXCEEDED ({scope})] {label}: projected ${projected_usd:.4f} "
                f"reaches/exceeds ${limit_usd:.2f} cap ({pct:.1f}% >= {self.policy.hard_stop_pct:.0f}%). "
                f"Halting experiment immediately to protect your budget!"
            )
        elif level == "WARN_CLOSER":
            msg = (
                f"[BUDGET WARNING — EVEN CLOSER ({scope})] {label}: ${projected_usd:.4f} / ${limit_usd:.2f} "
                f"({pct:.1f}% >= {self.policy.warn_closer_pct:.0f}%). Only ${remaining:.4f} remaining — "
                f"prepare to destroy ephemeral resources!"
            )
        elif level == "WARN_CLOSE":
            msg = (
                f"[BUDGET WARNING — CLOSE ({scope})] {label}: ${projected_usd:.4f} / ${limit_usd:.2f} "
                f"({pct:.1f}% >= {self.policy.warn_close_pct:.0f}%). ${remaining:.4f} remaining."
            )
        else:
            msg = f"[BUDGET OK ({scope})] ${projected_usd:.4f} / ${limit_usd:.2f} ({pct:.1f}%)"

        event = BudgetEvent(
            timestamp_utc=now,
            scope=scope,
            level=level,
            projected_usd=round(projected_usd, 6),
            limit_usd=round(limit_usd, 4),
            pct_used=pct,
            remaining_usd=remaining,
            message=msg,
        )

        if level != "OK":
            self.events.append(event)
            if self.emit_stderr and (scope, level) not in self._emitted_levels:
                self._emitted_levels.add((scope, level))
                print(msg, file=sys.stderr)

        return event

    def check_preflight(self, *, estimated_delta_usd: float, label: str = "step") -> list[BudgetEvent]:
        """Validate BOTH experiment cap and global monthly cap BEFORE spending `estimated_delta_usd`.

        Raises:
            BudgetExceededError: Immediately if either cap would hit or exceed `hard_stop_pct` (100%).
        """
        delta = max(0.0, float(estimated_delta_usd))
        proj_exp = self.experiment_spent_usd + delta
        proj_global = self.ledger.monthly_total_usd() + delta

        ev_exp = self._evaluate_scope("experiment", proj_exp, self.experiment_cap_usd, label)
        ev_glob = self._evaluate_scope(
            "global_monthly", proj_global, self.policy.global_monthly_budget_usd, label
        )

        if ev_exp.level == "HARD_STOP":
            raise BudgetExceededError(
                ev_exp.message, scope="experiment", spent_usd=proj_exp, limit_usd=self.experiment_cap_usd
            )
        if ev_glob.level == "HARD_STOP":
            raise BudgetExceededError(
                ev_glob.message,
                scope="global_monthly",
                spent_usd=proj_global,
                limit_usd=self.policy.global_monthly_budget_usd,
            )
        return [ev_exp, ev_glob]

    def commit_spend(
        self,
        *,
        article_slug: str,
        provider: str,
        actual_delta_usd: float,
        note: str = "",
        persist_ledger: bool = True,
    ) -> list[BudgetEvent]:
        """Record realized spend and emit any newly crossed 70% / 90% warnings."""
        delta = max(0.0, float(actual_delta_usd))
        self.experiment_spent_usd = round(self.experiment_spent_usd + delta, 6)
        if persist_ledger and delta > 0:
            global_total = self.ledger.record(
                article_slug=article_slug, provider=provider, cost_usd=delta, note=note
            )
        else:
            global_total = self.ledger.monthly_total_usd()

        ev_exp = self._evaluate_scope(
            "experiment", self.experiment_spent_usd, self.experiment_cap_usd, f"{article_slug}:{provider}"
        )
        ev_glob = self._evaluate_scope(
            "global_monthly", global_total, self.policy.global_monthly_budget_usd, f"{article_slug}:{provider}"
        )
        return [ev_exp, ev_glob]

    def summary(self) -> dict[str, Any]:
        """Return JSON-serializable budget status and alert trail for receipts."""
        monthly = self.ledger.monthly_total_usd()
        return {
            "policy": asdict(self.policy),
            "experiment_cap_usd": self.experiment_cap_usd,
            "experiment_spent_usd": round(self.experiment_spent_usd, 6),
            "global_monthly_spent_usd": monthly,
            "global_monthly_remaining_usd": round(max(0.0, self.policy.global_monthly_budget_usd - monthly), 4),
            "alerts": [asdict(e) for e in self.events],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Studio-wide FinOps budget guard (70% / 90% / 100%).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show current month spend ledger and threshold status.")

    p_check = sub.add_parser("check", help="Pre-flight budget check (exits 42 on HARD_STOP).")
    p_check.add_argument("--article", required=True)
    p_check.add_argument("--provider", default="cloud")
    p_check.add_argument("--est-cost", type=float, required=True)
    p_check.add_argument("--experiment-cap", type=float, default=25.0)

    p_rec = sub.add_parser("record", help="Record realized live cloud/API spend into monthly ledger.")
    p_rec.add_argument("--article", required=True)
    p_rec.add_argument("--provider", required=True)
    p_rec.add_argument("--cost", type=float, required=True)
    p_rec.add_argument("--note", default="")

    args = parser.parse_args(argv)
    policy = load_budget_policy()
    ledger = SpendLedger()

    if args.cmd == "status":
        spent = ledger.monthly_total_usd()
        pct = round((spent / max(policy.global_monthly_budget_usd, 1e-9)) * 100.0, 2)
        by_article = ledger.monthly_by_article()
        state = "OK"
        if pct >= policy.hard_stop_pct:
            state = "HARD_STOP"
        elif pct >= policy.warn_closer_pct:
            state = "WARN_CLOSER"
        elif pct >= policy.warn_close_pct:
            state = "WARN_CLOSE"
        print(
            json.dumps(
                {
                    "month": _current_month_key(),
                    "ledger_path": str(ledger.path),
                    "global_poc_total_usd": spent,
                    "monthly_budget_usd": policy.global_monthly_budget_usd,
                    "remaining_usd": round(max(0.0, policy.global_monthly_budget_usd - spent), 4),
                    "pct_used": pct,
                    "budget_state": state,
                    "thresholds_pct": {
                        "warn_close": policy.warn_close_pct,
                        "warn_closer": policy.warn_closer_pct,
                        "hard_stop": policy.hard_stop_pct,
                    },
                    "articles_tracked": len(by_article),
                    "entries_count": len(ledger.monthly_entries()),
                    "by_article": by_article,
                },
                indent=2,
            )
        )
        return 0

    if args.cmd == "check":
        guard = BudgetGuard(experiment_cap_usd=args.experiment_cap, policy=policy, ledger=ledger)
        try:
            events = guard.check_preflight(
                estimated_delta_usd=args.est_cost,
                label=f"{args.article} ({args.provider})",
            )
            print(json.dumps({"allowed": True, "events": [asdict(e) for e in events]}, indent=2))
            return 0
        except BudgetExceededError as exc:
            print(
                json.dumps(
                    {
                        "allowed": False,
                        "scope": exc.scope,
                        "spent_usd": exc.spent_usd,
                        "limit_usd": exc.limit_usd,
                        "error": str(exc),
                        "auto_destroy_on_exceed": policy.auto_destroy_on_exceed,
                    },
                    indent=2,
                )
            )
            return BUDGET_EXCEEDED_EXIT_CODE

    if args.cmd == "record":
        total = ledger.record(
            article_slug=args.article, provider=args.provider, cost_usd=args.cost, note=args.note
        )
        print(json.dumps({"recorded": True, "monthly_total_usd": total}, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
