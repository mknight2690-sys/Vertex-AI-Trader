"""Cache Blofin USDT-swap candle data once to avoid repeated API rate limits during backtest optimization."""
from __future__ import annotations

import hashlib
import os
import pickle
import time

from blofin_client import BlofinClient

ROOT = os.path.dirname(os.path.abspath(__file__))
CANDLE_CACHE_FILE = os.path.join(ROOT, "data", "candle_cache.pkl")
BACKTEST_DAYS = 30
CANDLE_BAR = "1h"
CANDLE_LIMIT = "1440"
PAGE_SLEEP_SEC = 0.4


def build_cache() -> None:
    sig = hashlib.sha256(f"{BACKTEST_DAYS}|{CANDLE_BAR}|{CANDLE_LIMIT}".encode("utf-8")).hexdigest()[:24]
    client = BlofinClient()
    instruments = client.get_instruments()
    artifacts = {str(i.get("instId", "")): dict(i) for i in instruments}
    usdt_swaps = sorted(
        {
            iid
            for iid, row in artifacts.items()
            if iid.endswith("-USDT")
            and str(row.get("state", "")).lower() in ("live", "trading", "")
        }
    )

    cache: dict[str, Any] = {}
    for idx, inst_id in enumerate(usdt_swaps, 1):
        horizon_ms = int(time.time() * 1000) - BACKTEST_DAYS * 24 * 3600 * 1000
        rows: list[list[Any]] = []
        limit = int(CANDLE_LIMIT)
        before_ts: int | None = None
        page = 1
        while True:
            rows.extend(client.get_candles(inst_id, CANDLE_BAR, str(limit)))
            if not rows:
                break
            earliest = int(rows[-1][0])
            if earliest < horizon_ms or len(rows) < limit or page > 12:
                break
            before_ts = earliest
            page += 1
            time.sleep(PAGE_SLEEP_SEC)

        candles = []
        seen = set()
        for r in rows:
            ts = int(r[0])
            if ts in seen:
                continue
            seen.add(ts)
            if ts >= horizon_ms:
                candles.append(
                    {
                        "ts": ts,
                        "open": float(r[1]),
                        "high": float(r[2]),
                        "low": float(r[3]),
                        "close": float(r[4]),
                        "volume": float(r[5]),
                    }
                )
        candles.sort(key=lambda x: x["ts"])
        if len(candles) >= 50:
            cache[inst_id] = candles
        print(f"Cached {idx}/{len(usdt_swaps)} {inst_id} candles={len(candles)}")
        time.sleep(0.25)

    os.makedirs(os.path.dirname(CANDLE_CACHE_FILE), exist_ok=True)
    with open(CANDLE_CACHE_FILE, "wb") as f:
        pickle.dump({"signature": sig, "candles": cache, "artifacts": artifacts}, f)
    print(f"Saved {len(cache)} symbols to {CANDLE_CACHE_FILE}")


if __name__ == "__main__":
    build_cache()
