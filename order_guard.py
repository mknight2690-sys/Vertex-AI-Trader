"""Connect learning + state to execution — block repeat / churn orders (Hermes-identical)."""

from __future__ import annotations

import time
from typing import Any

from activity_log import log_event
from pnl_tracker import drawdown_state, performance_summary

# Retained for history/metrics only — validate_open no longer applies cooldowns.
OPEN_SAME_INST_COOLDOWN_SEC = 10 * 60
FAILED_OPEN_COOLDOWN_SEC = 15 * 60
DUPLICATE_DECISION_CYCLES = 2
CHURN_AFTER_CLOSE_SEC = 5 * 60
SYMBOL_DAILY_TOUCH_LIMIT_RECOVERY = 2
SYMBOL_DAILY_TOUCH_LIMIT_SUBPEAK = 4
SYMBOL_LOOKBACK_SEC = 24 * 3600
ABSOLUTE_MIN_AVAILABLE = 0.5


def _history(state: dict[str, Any]) -> list[dict[str, Any]]:
    guard = state.setdefault("order_guard", {})
    rows = list(guard.get("history") or [])
    guard["history"] = rows[-300:]
    return guard["history"]


def _cooldown_multiplier(state: dict[str, Any], account: dict[str, Any]) -> float:
    dd = drawdown_state(account, state)
    if dd["recovery_mode"]:
        return 2.0
    if dd["sub_peak"]:
        return 1.5
    return 1.0


def _symbol_open_count(state: dict[str, Any], inst: str, *, window_sec: float = SYMBOL_LOOKBACK_SEC) -> int:
    cutoff = time.time() - window_sec
    return sum(
        1
        for h in _history(state)
        if h.get("instId") == inst
        and h.get("action") == "open"
        and h.get("ok")
        and not h.get("blocked")
        and float(h.get("ts") or 0) >= cutoff
    )


def _recent_history(state: dict[str, Any], *, window_sec: float) -> list[dict[str, Any]]:
    cutoff = time.time() - window_sec
    return [h for h in _history(state) if float(h.get("ts") or 0) >= cutoff]


def _normalize_side(side: str) -> str:
    s = str(side or "").strip().lower()
    if s in ("long", "buy"):
        return "buy"
    if s in ("short", "sell"):
        return "sell"
    return s


def record_execution(
    state: dict[str, Any],
    decision: dict[str, Any],
    trade_results: list[dict[str, Any]],
) -> None:
    now = time.time()
    action = str(decision.get("action") or "hold").lower()
    inst = decision.get("instId")
    side = decision.get("side")
    ok = any(bool(tr.get("ok")) for tr in trade_results) if trade_results else False
    blocked = bool(decision.get("_guard_blocked"))
    row = {
        "ts": now,
        "cycle": state.get("cycles", 0),
        "action": action,
        "instId": inst,
        "side": side,
        "ok": ok,
        "blocked": blocked,
        "reason": decision.get("_guard_reason") or str(decision.get("reasoning") or "")[:160],
        "results": [
            {"action": tr.get("action"), "instId": tr.get("instId"), "ok": bool(tr.get("ok"))}
            for tr in trade_results[:6]
        ],
    }
    hist = _history(state)
    hist.append(row)
    state["order_guard"]["history"] = hist[-300:]
    state["last_executed_decision"] = {"ts": now, "action": action, "instId": inst, "side": side, "ok": ok}


def validate_open(
    state: dict[str, Any],
    account: dict[str, Any],
    decision: dict[str, Any],
    *,
    open_inst_ids: set[str] | None = None,
) -> tuple[bool, str]:
    """Structural checks only — no anti-churn / cooldown / loss bans.

    Strategy filters come from BEST_OPTIMIZED_PARAMS; judgment from persistent learning.
    """
    inst = str(decision.get("instId") or "").strip()
    side = _normalize_side(decision.get("side"))
    if not inst or side not in ("buy", "sell"):
        return False, "missing instId or side"

    if open_inst_ids is None:
        open_inst_ids = set()
    if inst in open_inst_ids:
        return False, f"already have open position on {inst} — manage or close first"

    available = float(
        account.get("availBal")
        or account.get("available_balance")
        or account.get("available")
        or account.get("equity")
        or 0
    )
    if available < ABSOLUTE_MIN_AVAILABLE:
        return False, f"insufficient margin (available ${available:.2f} < ${ABSOLUTE_MIN_AVAILABLE:.2f} floor)"

    return True, ""


def apply_open_guard(
    state: dict[str, Any],
    account: dict[str, Any],
    decision: dict[str, Any],
    *,
    open_inst_ids: set[str] | None = None,
) -> dict[str, Any]:
    action = str(decision.get("action") or "hold").lower()
    if action != "open":
        return decision

    allowed, reason = validate_open(state, account, decision, open_inst_ids=open_inst_ids)
    if allowed:
        return decision

    inst = decision.get("instId")
    log_event("trade", "Open blocked", reason, {"instId": inst, "side": decision.get("side"), "guard": True})
    blocked = dict(decision)
    blocked["action"] = "hold"
    blocked["_guard_blocked"] = True
    blocked["_guard_reason"] = reason
    blocked["reasoning"] = f"Execution guard: {reason}"
    return blocked


def execution_context(state: dict[str, Any], account: dict[str, Any]) -> dict[str, Any]:
    dd = drawdown_state(account, state)
    perf = performance_summary(state)
    return {
        "drawdown": dd,
        "realized_pnl_summary": perf,
        "recent_executions": [
            {
                "action": h.get("action"),
                "instId": h.get("instId"),
                "ok": h.get("ok"),
                "blocked": h.get("blocked"),
                "mins_ago": int((time.time() - float(h.get("ts") or 0)) // 60),
            }
            for h in reversed(_history(state)[-8:])
        ],
        "rules": [
            "Success = realized PnL on close, not open fills.",
            "Entries follow BEST_OPTIMIZED_PARAMS only (plus persistent learning).",
            "No anti-churn / repeat / cooldown execution bans.",
        ],
    }


def bootstrap_order_guard_from_trades(state: dict[str, Any]) -> int:
    guard = state.setdefault("order_guard", {"history": []})
    if guard.get("history"):
        return 0
    added = 0
    for tr in state.get("trades") or []:
        action = str(tr.get("action") or "")
        if action not in ("open", "close", "open_blocked", "close_failed"):
            continue
        ok = tr.get("ok")
        if ok is None:
            ok = action in ("open", "close")
        guard["history"].append(
            {
                "ts": float(tr.get("ts") or time.time()),
                "cycle": 0,
                "action": action.replace("_blocked", "").replace("_failed", ""),
                "instId": tr.get("instId"),
                "side": tr.get("side"),
                "ok": bool(ok) and "failed" not in action and "blocked" not in action,
                "blocked": "blocked" in action,
                "reason": tr.get("reason", ""),
                "results": [],
            }
        )
        added += 1
    guard["history"] = guard["history"][-300:]
    return added
