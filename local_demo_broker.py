"""
Local $40 demo broker.

Used when Blofin demo-trading-openapi is unreachable (Cloudflare/network).
Executes simulated fills against live public market data and persists equity.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from config import TRADING_CONFIG, BEST_OPTIMIZED_PARAMS, require_isolated_margin

STATE_FILE = Path(__file__).resolve().parent / "data" / "demo_account.json"


def _now_ms() -> int:
    return int(time.time() * 1000)


class LocalDemoBroker:
    def __init__(self, starting_equity: float = 40.0) -> None:
        self.starting_equity = float(starting_equity)
        self.state = self._load_or_init()

    def _load_or_init(self) -> dict[str, Any]:
        if STATE_FILE.exists():
            try:
                data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "equity" in data:
                    return data
            except Exception:
                pass
        state = {
            "mode": "local_demo",
            "currency": "USDT",
            "equity": self.starting_equity,
            "availBal": self.starting_equity,
            "totalEquity": self.starting_equity,
            "positions": {},
            "orders": [],
            "fills": [],
            "created_at": _now_ms(),
            "updated_at": _now_ms(),
            "params": dict(BEST_OPTIMIZED_PARAMS or {}),
        }
        self._save(state)
        return state

    def _save(self, state: dict[str, Any] | None = None) -> None:
        payload = state if state is not None else self.state
        payload["updated_at"] = _now_ms()
        payload["totalEquity"] = float(payload.get("equity", 0))
        payload["availBal"] = float(payload.get("equity", 0))
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.state = payload

    def ensure_floor(self, floor: float = 40.0) -> dict[str, Any]:
        """Seed to floor only for a fresh account. Never wipe realized profits or fills."""
        floor_eq = float(floor)
        before = float(self.state.get("equity", 0) or 0)
        fills = list(self.state.get("fills") or [])
        positions = self.state.get("positions") or {}
        # Preserve any account that already traded or sits at/above the floor.
        if before >= floor_eq - 1e-9 or fills or positions:
            self.state["params"] = dict(BEST_OPTIMIZED_PARAMS or self.state.get("params") or {})
            self._save()
            return {
                "ok": True,
                "reason": "preserved_demo_equity",
                "target": floor_eq,
                "equity_before": round(before, 6),
                "equity_after": round(before, 6),
                "adjusted": 0.0,
                "broker": "local_demo",
                "fills": len(fills),
            }
        return self.reset_to(floor_eq)

    def set_equity(self, equity: float, *, reason: str = "manual_restore") -> dict[str, Any]:
        before = float(self.state.get("equity", 0) or 0)
        self.state["equity"] = float(equity)
        self.state["availBal"] = float(equity)
        self.state["totalEquity"] = float(equity)
        self.state["params"] = dict(BEST_OPTIMIZED_PARAMS or self.state.get("params") or {})
        self.state["restore_reason"] = reason
        self._save()
        return {
            "ok": True,
            "reason": reason,
            "equity_before": round(before, 6),
            "equity_after": round(float(equity), 6),
            "broker": "local_demo",
        }

    def reset_to(self, equity: float = 40.0) -> dict[str, Any]:
        before = float(self.state.get("equity", equity) or equity)
        self.state = {
            "mode": "local_demo",
            "currency": "USDT",
            "equity": float(equity),
            "availBal": float(equity),
            "totalEquity": float(equity),
            "positions": {},
            "orders": [],
            "fills": [],
            "created_at": _now_ms(),
            "updated_at": _now_ms(),
            "params": dict(BEST_OPTIMIZED_PARAMS or {}),
            "reset_reason": "explicit_reset_to",
        }
        self._save()
        return {
            "ok": True,
            "reason": "local_demo_reset",
            "target": float(equity),
            "equity_before": round(before, 6),
            "equity_after": float(equity),
            "adjusted": round(float(equity) - before, 6),
            "broker": "local_demo",
        }

    def account(self) -> dict[str, Any]:
        equity = float(self.state.get("equity", self.starting_equity))
        return {
            "totalEquity": equity,
            "equity": equity,
            "availBal": equity,
            "currency": "USDT",
            "mode": "local_demo",
            "details": [{"currency": "USDT", "equity": equity, "availBal": equity}],
        }

    def positions(self) -> list[dict[str, Any]]:
        out = []
        for key, pos in list((self.state.get("positions") or {}).items()):
            if float(pos.get("size", 0) or 0) <= 0:
                continue
            out.append(
                {
                    "instId": pos.get("symbol"),
                    "positionSide": pos.get("side", "net"),
                    "totalSize": pos.get("size"),
                    "size": pos.get("size"),
                    "openAvgPx": pos.get("entry_price"),
                    "avgPx": pos.get("entry_price"),
                    "markPx": pos.get("mark_price", pos.get("entry_price")),
                    "unrealizedPnl": pos.get("unrealized_pnl", 0),
                    "realizedPnl": pos.get("realized_pnl", 0),
                    "lever": pos.get("leverage", 1),
                    "margin": pos.get("margin", 0),
                    "notional": pos.get("notional", 0),
                    "tpPrice": pos.get("tp_price"),
                    "slPrice": pos.get("sl_price"),
                    "patternId": pos.get("pattern_id"),
                }
            )
        return out

    def place_order(
        self,
        inst_id: str,
        side: str,
        order_type: str,
        size: str,
        *,
        margin_mode: str = "isolated",
        position_side: str = "net",
        reduce_only: str = "false",
        leverage: int = 5,
        price: float | None = None,
    ) -> dict[str, Any]:
        margin_mode = require_isolated_margin(margin_mode)
        qty = float(size)
        if qty <= 0:
            raise RuntimeError("invalid size")
        px = float(price or 0)
        if px <= 0:
            raise RuntimeError("price required for local demo fill")
        notional = abs(qty)  # size already contract-normalized upstream; treat as contracts*ctval*price via notional passed separately
        # Prefer explicit notional if provided via size semantics from agent (contracts). Use margin model:
        base_size_pct = float((BEST_OPTIMIZED_PARAMS or {}).get("base_size_pct") or 12.0)
        margin = float(self.state.get("equity", 40.0)) * (base_size_pct / 100.0)
        lev = max(int(leverage), 1)
        trade_notional = min(margin * lev, float((BEST_OPTIMIZED_PARAMS or {}).get("max_notional_per_trade") or 120.0))
        fee_rate = float((BEST_OPTIMIZED_PARAMS or {}).get("fee_rate") or 0.0006)
        fee = trade_notional * fee_rate
        is_reduce = str(reduce_only).lower() in ("true", "1", "yes")
        pos_side = "long" if side.lower() == "buy" else "short"
        key = f"{inst_id}:{pos_side}"
        positions = dict(self.state.get("positions") or {})

        if is_reduce:
            # Close matching side if present, else opposite.
            close_key = None
            for k, p in positions.items():
                if p.get("symbol") == inst_id:
                    close_key = k
                    break
            if close_key is None:
                return {"code": "1", "msg": "no position", "data": []}
            pos = positions[close_key]
            entry = float(pos.get("entry_price", px))
            direction = 1 if pos.get("side") == "long" else -1
            # Prefer live mark passed in; never invent a fill price.
            fill_px = float(px)
            if fill_px <= 0:
                fill_px = float(pos.get("mark_price") or entry)
            close_notional = float(pos.get("notional", trade_notional))
            close_fee = abs(close_notional) * fee_rate
            pnl = close_notional * direction * ((fill_px - entry) / max(entry, 1e-9)) - close_fee
            self.state["equity"] = max(0.05, float(self.state.get("equity", 40.0)) + pnl)
            positions.pop(close_key, None)
            self.state["positions"] = positions
            fill = {
                "orderId": str(uuid.uuid4()),
                "instId": inst_id,
                "side": side,
                "size": size,
                "price": fill_px,
                "pnl": pnl,
                "fee": close_fee,
                "ts": _now_ms(),
                "reduceOnly": True,
            }
            self.state.setdefault("fills", []).insert(0, fill)
            self._save()
            return {"code": "0", "msg": "success", "data": [fill]}

        # Open / add
        self.state["equity"] = max(0.05, float(self.state.get("equity", 40.0)) - fee)
        positions[key] = {
            "symbol": inst_id,
            "side": pos_side,
            "size": qty,
            "entry_price": px,
            "mark_price": px,
            "leverage": lev,
            "margin": margin,
            "margin_mode": margin_mode,
            "notional": trade_notional,
            "unrealized_pnl": 0.0,
            "realized_pnl": 0.0,
            "tp_price": None,
            "sl_price": None,
        }
        self.state["positions"] = positions
        fill = {
            "orderId": str(uuid.uuid4()),
            "instId": inst_id,
            "side": side,
            "size": size,
            "price": px,
            "fee": fee,
            "marginMode": margin_mode,
            "ts": _now_ms(),
            "reduceOnly": False,
        }
        self.state.setdefault("fills", []).insert(0, fill)
        self.state.setdefault("orders", []).insert(0, fill)
        self._save()
        return {"code": "0", "msg": "success", "data": [fill]}

    def close_position(self, inst_id: str, position_side: str = "net", price: float | None = None) -> dict[str, Any]:
        side = "sell" if position_side in ("long", "net", "") else "buy"
        # Find size
        positions = self.state.get("positions") or {}
        size = "0"
        for p in positions.values():
            if p.get("symbol") == inst_id:
                size = str(p.get("size", 0))
                if p.get("side") == "long":
                    side = "sell"
                else:
                    side = "buy"
                break
        return self.place_order(
            inst_id=inst_id,
            side=side,
            order_type="market",
            size=size,
            reduce_only="true",
            price=price or 0.0,
        )

    def mark_positions(self, marks: dict[str, float]) -> None:
        positions = dict(self.state.get("positions") or {})
        for key, pos in positions.items():
            sym = pos.get("symbol")
            if sym in marks:
                pos["mark_price"] = float(marks[sym])
                entry = float(pos.get("entry_price", 0) or 0)
                notional = float(pos.get("notional", 0) or 0)
                if entry > 0 and notional > 0:
                    direction = 1 if pos.get("side") == "long" else -1
                    pos["unrealized_pnl"] = notional * direction * ((float(marks[sym]) - entry) / entry)
        self.state["positions"] = positions
        self._save()


_local_demo: LocalDemoBroker | None = None


def get_local_demo() -> LocalDemoBroker:
    global _local_demo
    if _local_demo is None:
        _local_demo = LocalDemoBroker(float(getattr(TRADING_CONFIG, "STARTING_EQUITY_USDT", 40.0)))
    return _local_demo
