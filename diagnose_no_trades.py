"""Diagnose why mirrored mean-reversion params are not entering yet."""
from __future__ import annotations

from config import BEST_OPTIMIZED_PARAMS as P, TRADING_CONFIG
from blofin_client import blofin_client


def main() -> None:
    print(
        "params",
        {
            k: P.get(k)
            for k in (
                "strategy",
                "sma_period",
                "mean_reversion_threshold",
                "min_volume_ratio",
                "min_momentum_pct",
                "max_open_trades",
            )
        },
        flush=True,
    )
    print("scan_max", TRADING_CONFIG.SCAN_UNIVERSE_MAX, flush=True)

    tickers = blofin_client.get_tickers()
    cands = []
    for t in tickers:
        symbol = str(t.get("instId", "")).strip()
        if not (symbol.endswith("-USDT") or symbol.endswith("-SWAP")):
            continue
        last = float(t.get("last", 0) or 0)
        open_p = float(t.get("open24h", last) or last)
        change = (last - open_p) / max(open_p, 1e-9) * 100
        vol = float(t.get("volCurrency24h", t.get("volUsd24h", t.get("volCcy24h", 0))) or 0)
        cands.append(
            {
                "symbol": symbol,
                "change_pct": change,
                "last": last,
                "volume": vol,
                "momentum": abs(change),
            }
        )
    cands.sort(key=lambda c: c["momentum"], reverse=True)
    top = cands[: TRADING_CONFIG.SCAN_UNIVERSE_MAX]
    min_mom = float(P.get("min_momentum_pct") or 0.15)
    min_vol = float(P.get("min_volume_ratio") or 1.2)
    sma_p = int(P.get("sma_period") or 20)
    mr = float(P.get("mean_reversion_threshold") or 1.5)

    pass_scan = sum(1 for c in top if c["momentum"] >= min_mom and c["volume"] >= 50000 and c["last"] > 0)
    print(f"top={len(top)} pass_24h_scan_gates={pass_scan} min_mom={min_mom}", flush=True)

    checked = candle_fail = vol_fail = mr_fail = ok = 0
    reasons = []
    for c in top:
        if c["momentum"] < min_mom or c["volume"] < 50000 or c["last"] <= 0:
            continue
        if checked >= 30:
            break
        checked += 1
        raw = blofin_client.get_candles(c["symbol"], "1m", "50")
        if len(raw) < sma_p + 2:
            candle_fail += 1
            continue
        closes = [float(x[4]) for x in raw]
        vols = [float(x[5]) for x in raw]
        avg_v = sum(vols[-5:]) / max(len(vols[-5:]), 1)
        vr = vols[-1] / max(avg_v, 1e-9)
        if vr < min_vol:
            vol_fail += 1
            reasons.append((c["symbol"], f"vol_ratio={vr:.2f}<{min_vol:.2f}", round(c["momentum"], 2)))
            continue
        sma = sum(closes[-sma_p:]) / sma_p
        dev = (closes[-1] - sma) / max(sma, 1e-9) * 100
        if abs(dev) < mr:
            mr_fail += 1
            reasons.append((c["symbol"], f"dev={dev:.2f}% need>={mr:.2f}%", round(c["momentum"], 2)))
            continue
        ok += 1
        side = "long" if dev < 0 else "short"
        reasons.append((c["symbol"], f"WOULD_TRADE {side} dev={dev:.2f} vr={vr:.2f}", round(c["momentum"], 2)))

    print(
        f"checked={checked} candle_fail={candle_fail} vol_fail={vol_fail} mr_fail={mr_fail} would_trade={ok}",
        flush=True,
    )
    print("sample rejects:", flush=True)
    for r in reasons[:15]:
        print(" ", r, flush=True)
    print("would_trade:", flush=True)
    for r in reasons:
        if str(r[1]).startswith("WOULD"):
            print(" ", r, flush=True)


if __name__ == "__main__":
    main()
