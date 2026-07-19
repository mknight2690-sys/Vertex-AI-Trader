"""
Official Blofin SDK wrapper using cloned source from GitHub.
This module imports the whitelisted official BaseClient directly from the
upstream source, instead of relying on the installed `blofin` wrapper package.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

try:
    from config import require_isolated_margin
except Exception:  # pragma: no cover - package path fallback
    def require_isolated_margin(margin_mode: str | None = None) -> str:
        mode = str(margin_mode or "isolated").strip().lower()
        if mode != "isolated":
            raise ValueError(f"margin_mode={margin_mode!r} rejected — isolated only")
        return "isolated"

_OFFICIAL_ROOT = Path(__file__).resolve().parents[2] / "third_party" / "blofin-sdk-python" / "src"
if str(_OFFICIAL_ROOT) not in sys.path:
    sys.path.insert(0, str(_OFFICIAL_ROOT))

from blofin.client import BaseClient  # type: ignore  # noqa: E402
from blofin.rest_market import MarketAPI  # type: ignore  # noqa: E402
from blofin.rest_trading import TradingAPI  # type: ignore  # noqa: E402


class OfficialBlofinClient(BaseClient):
    def __init__(self, api_key: str, api_secret: str, passphrase: str) -> None:
        super().__init__(apiKey=api_key, apiSecret=api_secret, passphrase=passphrase,
                         useServerTime=True, baseUrl="https://openapi.blofin.com")

    # Market endpoints
    def get_instruments(self, inst_id: str | None = None) -> list[dict[str, Any]]:
        rows = self._client.public.get_instruments(inst_type="SWAP") or []
        rows = [r for r in rows if isinstance(r, dict)]
        if inst_id:
            rows = [r for r in rows if r.get("instId") == inst_id]
        return rows

    def get_tickers(self, symbols: list[str] | None = None) -> list[dict[str, Any]]:
        rows = self._client.public.get_tickers() or []
        rows = [r for r in rows if isinstance(r, dict)]
        if symbols:
            symbol_set = set(symbols)
            rows = [r for r in rows if r.get("instId") in symbol_set]
        return rows

    def get_candles(self, inst_id: str, bar: str = "1m", limit: str = "100") -> list[list[Any]]:
        clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
        rows = self._client.public.get_candlesticks(
            inst_id=clean_id,
            bar=bar,
            limit=str(limit),
        )
        return rows if isinstance(rows, list) else []

    # Account endpoints
    def get_positions(self) -> list[dict[str, Any]]:
        data = self._client.account.get_positions() or []
        if isinstance(data, dict):
            return data.get("data", [])
        return data if isinstance(data, list) else []

    def update_account(self) -> dict[str, Any] | None:
        data = self._client.account.get_balance(account_type="futures")
        if isinstance(data, dict):
            return data.get("data", data)
        return data

    # Order endpoints
    def place_order(self, inst_id: str, side: str, order_type: str, size: str,
                    *, margin_mode: str = "isolated", position_side: str = "", reduce_only: str = "false",
                    leverage: int = 5) -> dict[str, Any]:
        clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
        margin_mode = require_isolated_margin(margin_mode)
        data = self._client.trading.place_order(
            inst_id=clean_id,
            margin_mode=margin_mode,
            position_side=position_side or "net",
            side=side,
            order_type=order_type,
            size=size,
            leverage=str(leverage),
        )
        if isinstance(data, list) and data:
            return data[0]
        if isinstance(data, dict):
            row = data.get("data", data)
            if isinstance(row, list) and row:
                return row[0]
            return row
        return data if isinstance(data, dict) else {}

    def close_position(self, inst_id: str, position_side: str = "net") -> dict[str, Any]:
        clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
        data = self._client.trading.close_position(inst_id=clean_id, position_side=position_side)
        return data if isinstance(data, dict) else {}
