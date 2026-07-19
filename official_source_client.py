"""
Official Blofin SDK loader (demo-first).

Loads the cloned official `third_party/blofin-sdk-python` package and builds
either DemoClient or Client based on TRADING_CONFIG.DEMO_MODE.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from config import BLOFIN_API_KEY, BLOFIN_SECRET_KEY, BLOFIN_PASSPHRASE, TRADING_CONFIG, require_isolated_margin

_OFFICIAL_ROOT = Path(__file__).resolve().parent / "third_party" / "blofin-sdk-python" / "src"
_OFFICIAL_PKG_DIR = _OFFICIAL_ROOT / "blofin"

OFFICIAL_AVAILABLE = False
_official_client = None
_official_market = None
_official_trading = None
_is_demo = bool(getattr(TRADING_CONFIG, "DEMO_MODE", True))


def _load() -> bool:
    global OFFICIAL_AVAILABLE, _official_client, _official_market, _official_trading, _is_demo
    if not _OFFICIAL_ROOT.exists() or not _OFFICIAL_PKG_DIR.exists():
        return False

    _blofin_backup = {}
    for mod_name in list(sys.modules.keys()):
        if mod_name == "blofin" or mod_name.startswith("blofin."):
            _blofin_backup[mod_name] = sys.modules.pop(mod_name)

    _prev_paths = list(sys.path)
    if str(_OFFICIAL_ROOT) not in sys.path:
        sys.path.insert(0, str(_OFFICIAL_ROOT))
    try:
        from blofin.client import Client, DemoClient  # noqa: E402
        from blofin.rest_market import MarketAPI  # noqa: E402
        from blofin.rest_trading import TradingAPI  # noqa: E402
    except Exception:
        for mod_name, mod in _blofin_backup.items():
            sys.modules[mod_name] = mod
        sys.path[:] = _prev_paths
        return False

    try:
        _is_demo = bool(getattr(TRADING_CONFIG, "DEMO_MODE", True))
        ctor = DemoClient if _is_demo else Client
        kwargs: dict[str, Any] = {
            "apiKey": BLOFIN_API_KEY or "",
            "apiSecret": BLOFIN_SECRET_KEY or "",
            "passphrase": BLOFIN_PASSPHRASE or "",
            "useServerTime": False,
        }
        if not _is_demo:
            kwargs["isDemo"] = False
        _official_client = ctor(**kwargs)
        try:
            from cf_session import patch_official_client_session

            patch_official_client_session(_official_client)
        except Exception:
            pass
        # If demo host is Cloudflare-blocked, keep trading on DemoClient for signed
        # endpoints when possible, but also create a live market client for public data.
        _official_market = MarketAPI(_official_client)
        _official_trading = TradingAPI(_official_client)
        if _is_demo:
            # Our demo execution is local (full 480+ universe). Always pull public
            # market data from the live BloFin openapi feed.
            live = Client(
                apiKey="",
                apiSecret="",
                passphrase="",
                useServerTime=False,
                isDemo=False,
            )
            try:
                from cf_session import patch_official_client_session

                patch_official_client_session(live)
            except Exception:
                pass
            _official_market = MarketAPI(live)
    except Exception:
        for mod_name, mod in _blofin_backup.items():
            sys.modules[mod_name] = mod
        sys.path[:] = _prev_paths
        return False

    OFFICIAL_AVAILABLE = True
    return True


if not OFFICIAL_AVAILABLE:
    _load()


def _ensure_official() -> None:
    if (not OFFICIAL_AVAILABLE) or _official_market is None or _official_trading is None:
        raise RuntimeError("official Blofin SDK not available")


def is_demo() -> bool:
    return bool(_is_demo)


def get_instruments(inst_id: str | None = None) -> list[dict[str, Any]]:
    _ensure_official()
    params: dict[str, Any] = {}
    if inst_id:
        params["instId"] = inst_id
    data = _official_market.getInstruments(**params)
    rows = data.get("data") or []
    return [r for r in rows if isinstance(r, dict)]


def get_tickers(symbols: list[str] | None = None) -> list[dict[str, Any]]:
    _ensure_official()
    # Fetch full ticker board once, then filter locally (live feed).
    data = _official_market.getTickers()
    rows = data.get("data") or []
    rows = [r for r in rows if isinstance(r, dict)]
    if symbols:
        wanted = set()
        for s in symbols:
            wanted.add(s)
            wanted.add(s.replace("-SWAP", ""))
            if not s.endswith("-SWAP") and s.endswith("-USDT"):
                wanted.add(f"{s}-SWAP")
        rows = [r for r in rows if r.get("instId") in wanted]
    return rows


def get_candles(inst_id: str, bar: str = "1m", limit: str = "100") -> list[list[Any]]:
    _ensure_official()
    clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
    data = _official_market.getCandlesticks(instId=clean_id, bar=bar, limit=str(limit))
    rows = data.get("data") or []
    return [r for r in rows if isinstance(r, list)]


def get_positions() -> list[dict[str, Any]]:
    if not OFFICIAL_AVAILABLE or _official_trading is None:
        return []
    try:
        data = _official_trading.getPositions()
    except Exception:
        return []
    rows = data.get("data") or []
    return [r for r in rows if isinstance(r, dict)]


def update_account() -> dict[str, Any] | None:
    if not OFFICIAL_AVAILABLE or _official_trading is None:
        return None
    try:
        data = _official_trading.getAccountBalance()
    except Exception:
        try:
            data = _official_trading.getBalances(accountType="futures", currency="USDT")
        except Exception:
            return None
    if isinstance(data, dict):
        return data.get("data", data)
    return data


def place_order(
    inst_id: str,
    side: str,
    order_type: str,
    size: str,
    *,
    margin_mode: str = "isolated",
    position_side: str = "net",
    reduce_only: str = "false",
    leverage: int = 5,
) -> dict[str, Any]:
    _ensure_official()
    margin_mode = require_isolated_margin(margin_mode)
    clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
    # Ensure leverage before order when possible.
    try:
        set_leverage(clean_id, leverage, position_side or "net")
    except Exception:
        pass
    data = _official_trading.placeOrder(
        instId=clean_id,
        marginMode=margin_mode,
        positionSide=position_side or "net",
        side=side,
        orderType=order_type,
        size=str(size),
        reduceOnly=str(reduce_only),
    )
    rows = data.get("data") if isinstance(data, dict) else data
    if isinstance(rows, list) and rows:
        return rows[0] if isinstance(rows[0], dict) else {"data": rows[0]}
    return rows if isinstance(rows, dict) else (data if isinstance(data, dict) else {})


def close_position(inst_id: str, position_side: str = "net") -> dict[str, Any]:
    _ensure_official()
    clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
    data = _official_trading.closePosition(
        instId=clean_id,
        marginMode=require_isolated_margin(),
        positionSide=position_side or "net",
    )
    return data if isinstance(data, dict) else {}


def set_leverage(inst_id: str, leverage: int, position_side: str = "net") -> dict[str, Any] | None:
    _ensure_official()
    clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
    try:
        data = _official_trading.setLeverage(
            instId=clean_id,
            leverage=str(max(int(leverage), 1)),
            marginMode=require_isolated_margin(),
            positionSide=position_side or "net",
        )
        return data if isinstance(data, dict) else {}
    except Exception:
        return None


def place_tpsl(
    inst_id: str,
    side: str,
    size: str,
    *,
    margin_mode: str = "isolated",
    position_side: str = "net",
    tp_trigger_price: str = "",
    tp_order_price: str = "-1",
    sl_trigger_price: str = "",
    sl_order_price: str = "-1",
) -> dict[str, Any]:
    _ensure_official()
    margin_mode = require_isolated_margin(margin_mode)
    clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
    data = _official_trading.placeTpsl(
        instId=clean_id,
        marginMode=margin_mode,
        positionSide=position_side or "net",
        side=side,
        size=str(size),
        tpTriggerPrice=tp_trigger_price or None,
        tpOrderPrice=tp_order_price or None,
        slTriggerPrice=sl_trigger_price or None,
        slOrderPrice=sl_order_price or None,
    )
    rows = data.get("data") if isinstance(data, dict) else data
    if isinstance(rows, list) and rows:
        return rows[0] if isinstance(rows[0], dict) else {"data": rows[0]}
    return rows if isinstance(rows, dict) else (data if isinstance(data, dict) else {})


def demo_apply_money(amount: float, *, adjust_type: int = 0, currency: str = "USDT", account_type: str = "futures") -> dict[str, Any]:
    """Add (0) or reduce (1) demo funds via POST /api/v1/asset/demo-apply-money."""
    _ensure_official()
    if not _is_demo:
        raise RuntimeError("demo_apply_money is only available in DEMO_MODE")
    body = {
        "adjustType": int(adjust_type),
        "accountType": account_type,
        "demoApplyMoney": [
            {
                "currency": currency,
                "amountStr": f"{abs(float(amount)):.8f}".rstrip("0").rstrip(".") or "0",
            }
        ],
    }
    return _official_client.post("/api/v1/asset/demo-apply-money", data=body, sign=True)


class OfficialSourceClient:
    def __init__(self) -> None:
        self._available = OFFICIAL_AVAILABLE

    def available(self) -> bool:
        return self._available

    def is_demo(self) -> bool:
        return is_demo()

    def get_instruments(self, inst_id: str | None = None) -> list[dict[str, Any]]:
        return get_instruments(inst_id)

    def get_tickers(self, symbols: list[str] | None = None) -> list[dict[str, Any]]:
        return get_tickers(symbols)

    def get_candles(self, inst_id: str, bar: str = "1m", limit: str = "100") -> list[list[Any]]:
        return get_candles(inst_id, bar, limit)

    def get_positions(self) -> list[dict[str, Any]]:
        return get_positions()

    def update_account(self) -> dict[str, Any] | None:
        return update_account()

    def place_order(self, *args, **kwargs) -> dict[str, Any]:
        return place_order(*args, **kwargs)

    def close_position(self, inst_id: str, position_side: str = "net") -> dict[str, Any]:
        return close_position(inst_id, position_side)

    def set_leverage(self, inst_id: str, leverage: int, position_side: str = "net"):
        return set_leverage(inst_id, leverage, position_side)

    def place_tpsl(self, *args, **kwargs) -> dict[str, Any]:
        return place_tpsl(*args, **kwargs)

    def demo_apply_money(self, amount: float, *, adjust_type: int = 0, currency: str = "USDT", account_type: str = "futures"):
        return demo_apply_money(amount, adjust_type=adjust_type, currency=currency, account_type=account_type)
