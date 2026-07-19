"""Scrub fudged (stale-candle / 1m-era) trades from learning + ledger. Leave demo process equity alone."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def _hold_sec(entry_time: str | None, exit_time: str | None) -> float | None:
    if not entry_time or not exit_time:
        return None
    try:
        a = datetime.fromisoformat(entry_time.replace("Z", "+00:00"))
        b = datetime.fromisoformat(exit_time.replace("Z", "+00:00"))
        return max(0.0, (b - a).total_seconds())
    except Exception:
        return None


def is_fudged(trade: dict) -> bool:
    """Stale-candle / wrong-bar fills — not a fair live rendition."""
    tf = trade.get("timeframe_alignment") or {}
    if isinstance(tf, dict) and "1m" in tf:
        return True
    pnl = trade.get("pnl_usd")
    try:
        pnl_f = float(pnl) if pnl is not None else None
    except (TypeError, ValueError):
        pnl_f = None
    # Absurd instant lottery wins from oldest-bar entry bug
    if pnl_f is not None and abs(pnl_f) >= 20.0:
        return True
    hold = _hold_sec(trade.get("entry_time"), trade.get("exit_time"))
    try:
        pct = float(trade.get("pnl_pct") or 0)
    except (TypeError, ValueError):
        pct = 0.0
    if hold is not None and hold < 8.0 and abs(pct) >= 0.05:
        # >5% move resolved in <8s under old path = fudged
        return True
    # Known bad pattern ids / early lottery symbols on wrong bar path
    pid = str(trade.get("pattern_id") or "")
    if any(x in pid for x in ("SKL-USDT:long:1784458118755", "ATH-USDT:short:1784458801621", "ZEREBRO-USDT:long:1784460101309")):
        return True
    if "BANK-USDT:long:" in pid and pnl_f is not None and pnl_f > 10:
        return True
    return False


def rebuild_asset_behavior(trades: list[dict]) -> dict:
    out: dict = {}
    for t in trades:
        if t.get("pnl_usd") is None and t.get("pnl_pct") is None:
            continue  # still open
        sym = t.get("symbol")
        if not sym:
            continue
        ab = out.setdefault(
            sym,
            {
                "symbol": sym,
                "total_trades": 0,
                "winning_trades": 0,
                "losing_trades": 0,
                "total_pnl_usd": 0.0,
                "avg_win_pct": 0.0,
                "avg_loss_pct": 0.0,
                "best_setup": "",
                "worst_setup": "",
                "optimal_leverage_avg": 15.0,
                "optimal_tp_avg_pct": 1.0,
                "optimal_sl_avg_pct": 0.6,
                "volatility_class": "medium",
                "momentum_sustain_rate": 0.5,
                "pattern_scores": {},
            },
        )
        ab["total_trades"] += 1
        pnl = float(t.get("pnl_usd") or 0)
        ab["total_pnl_usd"] += pnl
        if pnl > 0:
            ab["winning_trades"] += 1
        else:
            ab["losing_trades"] += 1
    return out


def main() -> None:
    mem_path = DATA / "learning_memory.json"
    mem = json.loads(mem_path.read_text(encoding="utf-8"))
    trades = list(mem.get("trades") or [])
    kept, wiped = [], []
    for t in trades:
        if is_fudged(t):
            wiped.append(t)
        else:
            kept.append(t)
    mem["trades"] = kept
    mem["asset_behavior"] = rebuild_asset_behavior(kept)
    mem_path.write_text(json.dumps(mem, indent=2, default=str), encoding="utf-8")
    print(f"learning: kept={len(kept)} wiped={len(wiped)}", flush=True)
    for t in wiped:
        print(
            f"  WIPE {t.get('pattern_id')} pnl={t.get('pnl_usd')} tf={t.get('timeframe_alignment')}",
            flush=True,
        )

    # Scrub state ledger + rebuild closed_trades for dashboard daily PnL
    state_path = DATA / "state.json"
    st = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    ledger = st.get("pnl_ledger") or {}
    entries = list(ledger.get("entries") or [])
    # Wipe ledger rows that match fudged symbols/pnls
    wipe_keys = set()
    for t in wiped:
        wipe_keys.add((t.get("symbol"), round(float(t.get("pnl_usd") or 0), 4)))
    # Also wipe BTC placeholder / SKL / ATH / early ZEREBRO / mega BANK by identity
    new_entries = []
    for e in entries:
        inst = e.get("instId")
        pnl = round(float(e.get("realized_pnl") or 0), 4)
        bad = False
        if abs(pnl) >= 20:
            bad = True
        if inst in ("SKL-USDT", "ATH-USDT") and abs(pnl) > 1:
            bad = True
        if inst == "ZEREBRO-USDT" and pnl > 2:
            bad = True
        if inst == "BTC-USDT" and e.get("entry_price") is None:
            bad = True
        if (inst, pnl) in wipe_keys:
            bad = True
        if bad:
            print(f"  LEDGER_WIPE {inst} pnl={pnl}", flush=True)
        else:
            new_entries.append(e)
    ledger["entries"] = new_entries
    st["pnl_ledger"] = ledger

    # Rebuild closed_trades list for dashboard from righteous ledger
    closed = []
    for e in reversed(new_entries):
        pnl = float(e.get("realized_pnl") or 0)
        closed.insert(
            0,
            {
                "contract": e.get("instId"),
                "side": "long" if str(e.get("side") or "").lower() in ("buy", "long") else "short",
                "pnlPct": 0.0,
                "pnlUsd": round(pnl, 4),
                "closedAt": int(float(e.get("ts") or 0) * 1000) if float(e.get("ts") or 0) < 1e12 else int(e.get("ts") or 0),
                "entryPrice": e.get("entry_price") or 0,
                "exitPrice": 0,
                "closeReason": "scrubbed_keep",
                "amount": 0,
                "size": 0,
                "leverage": e.get("leverage") or 1,
                "margin": 0,
                "reason": "scrubbed_keep",
                "manualPosition": False,
            },
        )
    # Fix closedAt: ledger ts looks like seconds float 1784458162 -> already ms-ish? 
    # 1784458162 is ~year 2026 in seconds? 1784458162 seconds from epoch = year 2026. Yes seconds.
    # now_est_ms uses milliseconds. So closedAt must be * 1000 if ts < 1e12.
    for c in closed:
        ts = int(c.get("closedAt") or 0)
        if 0 < ts < 1e12:
            c["closedAt"] = ts * 1000

    snap = st.get("agent_snapshot") or {}
    wins = sum(1 for c in closed if float(c.get("pnlUsd") or 0) > 0)
    losses = sum(1 for c in closed if float(c.get("pnlUsd") or 0) <= 0)
    snap["closed_trades"] = closed[:200]
    snap["winning_trades"] = wins
    snap["losing_trades"] = losses
    st["agent_snapshot"] = snap

    # Drop churn lessons about fudged wins
    lessons = []
    for L in st.get("lessons") or []:
        text = str(L.get("lesson") or L.get("_key") or "").lower()
        if any(
            x in text
            for x in (
                "skl-usdt +$",
                "ath-usdt +$",
                "zerebro-usdt +$3",
                "bank-usdt +$150",
                "bank-usdt +$386",
                "bank-usdt +$384",
                "bank-usdt +$383",
                "btc-usdt +$0.55",
                "no churn: opened skl",
                "blocked repeat/churn skl",
            )
        ):
            print(f"  LESSON_WIPE {L.get('lesson', '')[:80]}", flush=True)
            continue
        lessons.append(L)
    st["lessons"] = lessons
    # Reset peak to current demo equity (no lottery peak)
    demo = json.loads((DATA / "demo_account.json").read_text(encoding="utf-8"))
    eq = float(demo.get("equity") or 40)
    st["peak_equity"] = max(eq, 40.0)
    st["_last_lesson_peak"] = st["peak_equity"]
    state_path.write_text(json.dumps(st, indent=2), encoding="utf-8")
    print(f"ledger_kept={len(new_entries)} closed_for_dash={len(closed)} peak={st['peak_equity']}", flush=True)


if __name__ == "__main__":
    main()
