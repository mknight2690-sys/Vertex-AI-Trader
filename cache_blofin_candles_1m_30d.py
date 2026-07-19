"""Cache ~30 days of 1m candles for full Blofin USDT universe. Does not touch the running demo."""
from __future__ import annotations

import hashlib
import os
import pickle
import time
from typing import Any

from official_source_client import OFFICIAL_AVAILABLE, _official_market
from blofin_client import BlofinClient

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "data", "candle_cache_1m_30d.pkl")
BACKTEST_DAYS = 30
CANDLE_BAR = "1m"
PAGE_LIMIT = 1440
PAGE_SLEEP_SEC = 0.08
ASSET_SLEEP_SEC = 0.02


def _fetch_candles(inst_id: str, horizon_ms: int) -> list[dict[str, float]]:
    clean = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
    collected: list[list[Any]] = []
    after: str | None = None
    # 30d * 1440m/day / 1440 per page ~= 30 pages; allow headroom
    for _page in range(40):
        kwargs: dict[str, Any] = {"instId": clean, "bar": CANDLE_BAR, "limit": str(PAGE_LIMIT)}
        if after:
            kwargs["after"] = after
        data = _official_market.getCandlesticks(**kwargs)
        rows = [r for r in (data.get("data") or []) if isinstance(r, list) and r]
        if not rows:
            break
        collected.extend(rows)
        oldest = int(rows[-1][0])
        if oldest < horizon_ms:
            break
        after = str(oldest)
        time.sleep(PAGE_SLEEP_SEC)
    by_ts: dict[int, dict[str, float]] = {}
    for r in collected:
        ts = int(r[0])
        if ts < horizon_ms:
            continue
        by_ts[ts] = {
            "ts": ts,
            "open": float(r[1]),
            "high": float(r[2]),
            "low": float(r[3]),
            "close": float(r[4]),
            "volume": float(r[5]),
        }
    return [by_ts[k] for k in sorted(by_ts)]


def build_cache() -> None:
    if not OFFICIAL_AVAILABLE or _official_market is None:
        raise RuntimeError("Official Blofin market client unavailable")
    sig = hashlib.sha256(f"{BACKTEST_DAYS}|{CANDLE_BAR}|{PAGE_LIMIT}".encode()).hexdigest()[:24]
    client = BlofinClient()
    usdt: list[str] = []
    for row in client.get_tickers() or []:
        iid = str(row.get("instId", "")).strip()
        if iid.endswith("-USDT") or iid.endswith("-USDT-SWAP"):
            usdt.append(iid.replace("-SWAP", "") if iid.endswith("-SWAP") else iid)
    usdt = sorted(set(usdt))
    horizon_ms = int(time.time() * 1000) - BACKTEST_DAYS * 24 * 3600 * 1000
    cache: dict[str, list[dict[str, float]]] = {}
    t0 = time.time()
    for idx, inst_id in enumerate(usdt, 1):
        try:
            candles = _fetch_candles(inst_id, horizon_ms)
        except Exception as exc:
            print(f"[{idx}/{len(usdt)}] FAIL {inst_id}: {exc}", flush=True)
            time.sleep(0.4)
            continue
        if len(candles) >= 500:
            cache[inst_id] = candles
        if idx % 5 == 0 or idx == len(usdt):
            elapsed = (time.time() - t0) / 60.0
            print(
                f"[{idx}/{len(usdt)}] kept={len(cache)} last={inst_id} bars={len(candles)} "
                f"elapsed_min={elapsed:.1f}",
                flush=True,
            )
            # incremental save so progress isn't lost
            payload = {
                "signature": sig,
                "days": BACKTEST_DAYS,
                "bar": CANDLE_BAR,
                "candles": cache,
                "built_at": int(time.time()),
                "assets_requested": len(usdt),
                "assets_cached": len(cache),
                "partial": idx < len(usdt),
            }
            os.makedirs(os.path.dirname(OUT), exist_ok=True)
            with open(OUT, "wb") as f:
                pickle.dump(payload, f)
        time.sleep(ASSET_SLEEP_SEC)

    payload = {
        "signature": sig,
        "days": BACKTEST_DAYS,
        "bar": CANDLE_BAR,
        "candles": cache,
        "built_at": int(time.time()),
        "assets_requested": len(usdt),
        "assets_cached": len(cache),
        "partial": False,
    }
    with open(OUT, "wb") as f:
        pickle.dump(payload, f)
    print(f"Saved {len(cache)} symbols -> {OUT}", flush=True)


if __name__ == "__main__":
    build_cache()
