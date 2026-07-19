"""Daily trajectory tracker for VERTEX live demo + learning-adjusted projection."""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
TRACKER = DATA / "daily_tracker.json"
DASH = "http://127.0.0.1:18080"
TARGET_EQUITY = 120.0
START_EQUITY = 40.0


def now_est() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        from datetime import timezone, timedelta
        return datetime.now(timezone(timedelta(hours=-4)))


def est_day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def load_tracker() -> dict:
    if TRACKER.exists():
        return json.loads(TRACKER.read_text(encoding="utf-8"))
    return {"days": [], "baseline_taken": False}


def save_tracker(track: dict) -> None:
    TRACKER.write_text(json.dumps(track, indent=2, default=str), encoding="utf-8")
def record_baseline(force: bool = False) -> None:
    track = load_tracker()
    if not force and track.get("baseline_taken"):
        return
    try:
        r = requests.get(f"{DASH}/api/state", timeout=10)
        r.raise_for_status()
        state = r.json()
    except Exception as e:
        print(f"baseline fetch failed: {e}")
        return
    acc = state.get("account") or {}
    equity = float(acc.get("totalEquity", acc.get("equity", 0)) or 0)
    if equity <= 0:
        return
    now = now_est()
    day_start = est_day_start(now)
    snap = {
        "date": day_start.date().isoformat(),
        "timestamp_utc": now.isoformat(),
        "equity": round(equity, 4),
        "sliding_pnl": round(float(state.get("sliding_pnl") or 0), 4),
        "realized_today": round(
            sum(
                float(t.get("pnlUsd") or 0)
                for t in (state.get("closed_trades") or [])
                if int(t.get("closedAt", 0) or 0) >= int(day_start.timestamp() * 1000)
            ),
            4,
        ),
        "unrealized": round(
            sum(float(p.get("unrealized_pnl") or 0) for p in (state.get("positions") or [])), 4
        ),
        "closed_count": len(state.get("closed_trades") or []),
        "open_count": len(state.get("positions") or []),
        "trades_today": int((state.get("agent_state") or {}).get("trades_today") or 0),
        "lessons": len((state.get("lessons") or [])),
        "peak_equity": round(float((state.get("agent_state") or {}).get("peak_equity") or 0), 4),
    }
    # First snapshot of the day becomes baseline
    track["days"] = [d for d in track.get("days", []) if d.get("date") != snap["date"]]
    track.setdefault("days", []).append(snap)
    track["baseline_taken"] = True
    save_tracker(track)
    print(f"baseline recorded: {snap['date']} equity=${snap['equity']:.2f}")


def take_daily_snapshot() -> dict | None:
    try:
        r = requests.get(f"{DASH}/api/state", timeout=15)
        r.raise_for_status()
        state = r.json()
    except Exception as e:
        print(f"daily snapshot fetch failed: {e}")
        return None
    now = now_est()
    day_start = est_day_start(now)
    acc = state.get("account") or {}
    equity = float(acc.get("totalEquity", acc.get("equity", 0)) or 0)
    if equity <= 0:
        return None
    return {
        "date": day_start.date().isoformat(),
        "timestamp_est": now.isoformat(),
        "equity": round(equity, 4),
        "sliding_pnl": round(float(state.get("sliding_pnl") or 0), 4),
        "realized_today": round(
            sum(
                float(t.get("pnlUsd") or 0)
                for t in (state.get("closed_trades") or [])
                if int(t.get("closedAt", 0) or 0) >= int(day_start.timestamp() * 1000)
            ),
            4,
        ),
        "unrealized": round(
            sum(float(p.get("unrealized_pnl") or 0) for p in (state.get("positions") or [])), 4
        ),
        "closed_count": len(state.get("closed_trades") or []),
        "open_count": len(state.get("positions") or []),
        "trades_today": int((state.get("agent_state") or {}).get("trades_today") or 0),
        "lessons": len((state.get("lessons") or [])),
        "peak_equity": round(float((state.get("agent_state") or {}).get("peak_equity") or 0), 4),
    }


def projection(days: list[dict]) -> dict:
    if len(days) < 2:
        return {"status": "insufficient_data", "days_recorded": len(days)}
    # Use first snapshot as baseline, latest as today
    base = days[0]
    latest = days[-1]
    start_eq = float(base.get("equity") or START_EQUITY)
    now_eq = float(latest.get("equity") or start_eq)
    elapsed_days = max(len(days) - 1, 1)
    daily = (now_eq - start_eq) / elapsed_days
    # Backtest learning-adjusted: monthly $212.34 on $40 start ~ +0.70/day in-sim.
    # We scale live drift vs that “learning-implied” drift by realized lesson count,
    # capped so early noisy days don’t overfit.
    lesson_count = int(latest.get("lessons") or base.get("lessons") or 0)
    learning_boost = min(lesson_count, 40) / 40.0 * 0.70
    projected_daily = max(daily, 0.0) + learning_boost * 0.35
    target_days = (TARGET_EQUITY - now_eq) / projected_daily if projected_daily > 1e-9 else None
    return {
        "status": "ok",
        "days_recorded": len(days),
        "start_equity": round(start_eq, 4),
        "latest_equity": round(now_eq, 4),
        "observed_daily_drift": round(daily, 4),
        "learning_boost": round(learning_boost * 0.35, 4),
        "projected_daily": round(projected_daily, 4),
        "days_to_120": round(target_days, 2) if target_days is not None else None,
        "projected_30d_equity": round(now_eq + projected_daily * 30, 4),
    }


def report() -> None:
    track = load_tracker()
    days = track.get("days", [])
    print("\n=== 5-Day Daily Tracker ===")
    for d in days[-5:]:
        pnl = float(d.get("sliding_pnl") or 0)
        print(f"  {d['date']} eq=${d['equity']:.2f} sliding=${pnl:+.2f} lessons={d.get('lessons')}")
    proj = projection(days)
    print(f"\nprojection={json.dumps(proj, indent=2)}")


def main() -> None:
    record_baseline(force=False)
    snap = take_daily_snapshot()
    if not snap:
        print("daily snapshot skipped")
        return
    track = load_tracker()
    track.setdefault("days", [])
    track["days"] = [d for d in track["days"] if d.get("date") != snap["date"]]
    track.setdefault("days", []).append(snap)
    save_tracker(track)
    proj = projection(track["days"])
    print(
        f"recorded {snap['date']} eq=${snap['equity']:.2f} "
        f"sliding=${snap['sliding_pnl']:+.2f} lessons={snap['lessons']}"
    )
    print(f"projection={json.dumps(proj, indent=2)}")


if __name__ == "__main__":
    main()
