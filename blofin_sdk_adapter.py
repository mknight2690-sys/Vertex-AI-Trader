"""
Thin wrapper around official Blofin SDK.

If `pip install blofin` succeeds, this will use:
`blofin.client.Client` / `DemoClient` and attach the market/trade helpers.
Otherwise it falls back to no-op wrappers so the project still starts.

Intended as the single place to switch everything to the official SDK.
"""
from __future__ import annotations

from typing import Any

_OFFICIAL_AVAILABLE = False
_client = None
_market = None  # type: Any[Any]
_trading = None  # type: Any[Any]

try:  # pragma: no cover - optional dependency path
    from blofin.client import Client, DemoClient  # type: ignore
    from blofin.rest_market import MarketAPI  # type: ignore
    from blofin.rest_trading import TradingAPI  # type: ignore
except Exception:
    pass
else:
    try:
        _client = Client()
        _market = MarketAPI(_client)
        _trading = TradingAPI(_client)
        _OFFICIAL_AVAILABLE = True
    except Exception:
        pass


def is_available() -> bool:
    return _OFFICIAL_AVAILABLE


class _FallbackClient:
    def get_candles(self, *args, **kwargs):
        raise RuntimeError("Official blofin SDK not available")

    def get_tickers(self, *args, **kwargs):
        raise RuntimeError("Official blofin SDK not available")

    def place_order(self, *args, **kwargs):
        raise RuntimeError("Official blofin SDK not available")


if _OFFICIAL_AVAILABLE is False:
    _market = _FallbackClient()  # type: ignore
    _trading = _FallbackClient()  # type: ignore


def get_market_api() -> Any:
    return _market


def get_trading_api() -> Any:
    return _trading
