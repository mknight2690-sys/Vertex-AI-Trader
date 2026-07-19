"""
VERTEX AI TRADER - Blofin API Client
Official-first demo trading client with $40 starting-equity bootstrap.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from config import (
    BLOFIN_API_KEY,
    BLOFIN_SECRET_KEY,
    BLOFIN_PASSPHRASE,
    TRADING_CONFIG,
    BEST_OPTIMIZED_PARAMS,
    require_isolated_margin,
)
from local_demo_broker import get_local_demo

logger = logging.getLogger("BlofinClient")

BASE_URL = TRADING_CONFIG.BLOFIN_REST_URL
_INSTRUMENTS_DISK = Path(__file__).resolve().parent / "data" / "instruments-cache.json"
_INSTRUMENTS_DISK_MAX_AGE_SEC: float = 86400.0
_DEMO_MODE = bool(getattr(TRADING_CONFIG, "DEMO_MODE", True))
_USE_LOCAL_DEMO = _DEMO_MODE  # default on; remote demo host is often CF-blocked from Python

try:
    from official_source_client import OfficialSourceClient, OFFICIAL_AVAILABLE

    _official = OfficialSourceClient()
except Exception:  # pragma: no cover
    _official = None
    OFFICIAL_AVAILABLE = False

_pypi_client = None
_PYPI_AVAILABLE = False
if not _DEMO_MODE:
    try:
        from blofin import BloFinClient  # type: ignore

        _pypi_client = BloFinClient(
            api_key=BLOFIN_API_KEY,
            api_secret=BLOFIN_SECRET_KEY,
            passphrase=BLOFIN_PASSPHRASE,
            use_server_time=True,
        )
        _PYPI_AVAILABLE = True
    except Exception:  # pragma: no cover
        _pypi_client = None
        _PYPI_AVAILABLE = False


def _effective_shortlist() -> dict[str, Any] | None:
    p = BEST_OPTIMIZED_PARAMS if isinstance(BEST_OPTIMIZED_PARAMS, dict) else None
    return p or None


def _coerce_positive_float(value: Any, default: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float(default)
    return max(num, float(default))


def _apply_shortlist_overrides(
    symbol: str,
    side: str,
    last_price: float,
    raw_tp_pct: float,
    raw_sl_pct: float,
) -> tuple[float, float]:
    override = _effective_shortlist()
    if not override:
        return raw_tp_pct, raw_sl_pct

    # Per-asset shortlist: only override matching instrument.
    inst = str(override.get("inst_id", "") or "").strip()
    if inst:
        aliases = {inst, inst.replace("-SWAP", ""), f"{inst}-SWAP" if not inst.endswith("-SWAP") else inst}
        if symbol not in aliases and symbol.replace("-SWAP", "") not in aliases:
            return raw_tp_pct, raw_sl_pct
        target_side = (override.get("side") or "").lower()
        if target_side and target_side != side.lower():
            return raw_tp_pct, raw_sl_pct
        tp_pct = _coerce_positive_float(override.get("tp_pct"), raw_tp_pct)
        sl_pct = _coerce_positive_float(override.get("sl_pct"), raw_sl_pct)
        tp_pct = min(max(tp_pct, TRADING_CONFIG.MIN_TP_PCT), TRADING_CONFIG.MAX_TP_PCT)
        sl_pct = max(min(sl_pct, TRADING_CONFIG.SL_PCT), TRADING_CONFIG.MIN_TP_PCT)
        return tp_pct, sl_pct

    # Full-board portfolio params: scale TP/SL from ATR multiples when present.
    tp_mult = override.get("tp_atr_mult")
    sl_mult = override.get("sl_atr_mult")
    if tp_mult is None and sl_mult is None:
        return raw_tp_pct, raw_sl_pct
    # Convert ATR multiples into pct envelope relative to raw signal (approx).
    # Agent supplies ATR-aware prices when available; here we bias the pct band.
    tp_pct = raw_tp_pct
    sl_pct = raw_sl_pct
    try:
        if tp_mult is not None:
            tp_pct = max(raw_tp_pct, float(tp_mult) * 0.35)
        if sl_mult is not None:
            sl_pct = max(TRADING_CONFIG.MIN_TP_PCT, float(sl_mult) * 0.35)
    except (TypeError, ValueError):
        return raw_tp_pct, raw_sl_pct
    tp_pct = min(max(tp_pct, TRADING_CONFIG.MIN_TP_PCT), TRADING_CONFIG.MAX_TP_PCT)
    sl_pct = max(min(sl_pct, max(TRADING_CONFIG.SL_PCT, sl_pct)), TRADING_CONFIG.MIN_TP_PCT)
    return tp_pct, sl_pct


def _min_size_from_instrument(symbol: str, detail: dict[str, Any]) -> float:
    return _coerce_positive_float(detail.get("minSz", 1), 1.0)


def _lot_size_from_instrument(symbol: str, detail: dict[str, Any]) -> float:
    return _coerce_positive_float(detail.get("lotSz", 1), 1.0)


def _ct_val_from_instrument(symbol: str, detail: dict[str, Any]) -> float:
    return _coerce_positive_float(detail.get("ctVal", 0.001), 0.001)


def _round_size_to_lot(size_contracts: float, lot_sz: float, min_sz: float) -> float:
    if lot_sz <= 0:
        lot_sz = 1.0
    rounded = max(min_sz, (int(size_contracts / lot_sz)) * lot_sz)
    return float(rounded)


def _extract_equity(account: Any) -> float:
    if account is None:
        return 0.0
    if isinstance(account, list):
        total = 0.0
        for row in account:
            if not isinstance(row, dict):
                continue
            for key in ("totalEquity", "equity", "balance", "availBal", "available", "cashBal"):
                if row.get(key) is not None:
                    try:
                        total = max(total, float(row.get(key) or 0))
                    except (TypeError, ValueError):
                        pass
            details = row.get("details")
            if isinstance(details, list):
                for d in details:
                    if not isinstance(d, dict):
                        continue
                    if str(d.get("currency", d.get("ccy", ""))).upper() not in ("USDT", ""):
                        continue
                    for key in ("equity", "availBal", "available", "cashBal", "balance"):
                        if d.get(key) is not None:
                            try:
                                total = max(total, float(d.get(key) or 0))
                            except (TypeError, ValueError):
                                pass
        return total
    if isinstance(account, dict):
        for key in ("totalEquity", "equity", "availBal", "available", "balance", "cashBal"):
            if account.get(key) is not None:
                try:
                    return float(account.get(key) or 0)
                except (TypeError, ValueError):
                    pass
        details = account.get("details")
        if isinstance(details, list):
            return _extract_equity(details)
    return 0.0


def _normalize_account(account: Any) -> dict[str, Any] | None:
    equity = _extract_equity(account)
    if isinstance(account, dict):
        out = dict(account)
        out.setdefault("totalEquity", equity)
        out.setdefault("equity", equity)
        out.setdefault("availBal", equity)
        return out
    if isinstance(account, list):
        return {"totalEquity": equity, "equity": equity, "availBal": equity, "details": account}
    if equity > 0:
        return {"totalEquity": equity, "equity": equity, "availBal": equity}
    return None


class _LegacyClient:
    def __init__(self):
        self.broker_id = ""

    def get_instruments(self, inst_id=None):
        if OFFICIAL_AVAILABLE and _official is not None:
            try:
                return _official.get_instruments(inst_id)
            except Exception:
                pass
        if _PYPI_AVAILABLE and _pypi_client is not None:
            try:
                return self._from_pypi_instruments(inst_id)
            except Exception:
                pass
        return self._load_instruments_disk()

    def get_tickers(self, symbols=None):
        if OFFICIAL_AVAILABLE and _official is not None:
            try:
                return _official.get_tickers(symbols)
            except Exception:
                pass
        if _PYPI_AVAILABLE and _pypi_client is not None:
            try:
                rows = _pypi_client.public.get_tickers() or []
                rows = [r for r in rows if isinstance(r, dict)]
                if symbols:
                    symbol_set = set(symbols)
                    rows = [r for r in rows if r.get("instId") in symbol_set]
                return rows
            except Exception:
                pass
        raise RuntimeError("No Blofin client available")

    def get_candles(self, inst_id, bar="1m", limit="100"):
        last_err = None
        if OFFICIAL_AVAILABLE and _official is not None:
            for attempt in range(3):
                try:
                    rows = _official.get_candles(inst_id, bar, limit)
                    if rows:
                        return rows
                except Exception as exc:
                    last_err = exc
                    time.sleep(0.25 * (attempt + 1))
            # Try alternate bar casing used by some Blofin routes.
            alt_bar = "1M" if bar == "1m" else bar
            if alt_bar != bar:
                try:
                    rows = _official.get_candles(inst_id, alt_bar, limit)
                    if rows:
                        return rows
                except Exception as exc:
                    last_err = exc
        if _PYPI_AVAILABLE and _pypi_client is not None:
            try:
                clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
                rows = _pypi_client.public.get_candlesticks(
                    inst_id=clean_id,
                    bar=bar,
                    limit=str(limit),
                )
                return rows if isinstance(rows, list) else []
            except Exception as exc:
                last_err = exc
        # Final fallback: curl_cffi direct public candles from live openapi.
        try:
            from cf_session import CloudflareSession
            clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
            sess = CloudflareSession()
            url = f"https://openapi.blofin.com/api/v1/market/candles?instId={clean_id}&bar={bar}&limit={limit}"
            resp = sess.get(url, timeout=20)
            data = resp.json()
            rows = data.get("data") if isinstance(data, dict) else None
            if isinstance(rows, list):
                return rows
        except Exception as exc:
            last_err = exc
        raise RuntimeError(f"No Blofin client available ({last_err})")

    def update_account(self):
        if _USE_LOCAL_DEMO:
            return get_local_demo().account()
        if OFFICIAL_AVAILABLE and _official is not None:
            try:
                return _normalize_account(_official.update_account())
            except Exception as exc:
                logger.warning("Official account refresh failed: %s", exc)
        if _PYPI_AVAILABLE and _pypi_client is not None:
            try:
                data = _pypi_client.account.get_balance(account_type="futures")
                if isinstance(data, dict):
                    return _normalize_account(data.get("data", data))
                return _normalize_account(data)
            except Exception:
                pass
        return None

    def get_positions(self):
        if _USE_LOCAL_DEMO:
            return get_local_demo().positions()
        if OFFICIAL_AVAILABLE and _official is not None:
            try:
                return _official.get_positions()
            except Exception:
                pass
        if _PYPI_AVAILABLE and _pypi_client is not None:
            try:
                data = _pypi_client.account.get_positions() or []
                if isinstance(data, dict):
                    return data.get("data", [])
                return data if isinstance(data, list) else []
            except Exception:
                pass
        return []

    def place_order(self, inst_id, side, order_type, size, *, margin_mode="isolated", position_side="",
                    reduce_only="false", leverage=5, price=None):
        margin_mode = require_isolated_margin(margin_mode)
        if _USE_LOCAL_DEMO:
            px = price
            if px is None:
                try:
                    ticks = self.get_tickers([inst_id])
                    if ticks:
                        px = float(ticks[0].get("last") or 0)
                except Exception:
                    px = None
            return get_local_demo().place_order(
                inst_id=inst_id,
                side=side,
                order_type=order_type,
                size=size,
                margin_mode=margin_mode,
                position_side=position_side,
                reduce_only=reduce_only,
                leverage=leverage,
                price=px,
            )
        if OFFICIAL_AVAILABLE and _official is not None:
            try:
                return _official.place_order(
                    inst_id=inst_id,
                    side=side,
                    order_type=order_type,
                    size=size,
                    margin_mode=margin_mode,
                    position_side=position_side,
                    reduce_only=reduce_only,
                    leverage=leverage,
                )
            except Exception as exc:
                logger.warning("Official place_order failed: %s", exc)
        if _PYPI_AVAILABLE and _pypi_client is not None:
            try:
                clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
                pos_side = position_side or "net"
                data = _pypi_client.trading.place_order(
                    inst_id=clean_id,
                    margin_mode=margin_mode,
                    position_side=pos_side,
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
                        row = row[0]
                    return row
                return data if isinstance(data, dict) else {}
            except Exception:
                pass
        raise RuntimeError("No Blofin client available")

    def close_position(self, inst_id, position_side="net"):
        if _USE_LOCAL_DEMO:
            px = None
            try:
                ticks = self.get_tickers([inst_id])
                if ticks:
                    px = float(ticks[0].get("last") or 0)
            except Exception:
                px = None
            return get_local_demo().close_position(inst_id, position_side, price=px)
        if OFFICIAL_AVAILABLE and _official is not None:
            try:
                return _official.close_position(inst_id, position_side)
            except Exception:
                pass
        if _PYPI_AVAILABLE and _pypi_client is not None:
            try:
                clean_id = inst_id.replace("-SWAP", "") if inst_id.endswith("-SWAP") else inst_id
                # Prefer isolated close when the SDK accepts margin mode.
                try:
                    data = _pypi_client.trading.close_position(
                        inst_id=clean_id,
                        margin_mode=require_isolated_margin(),
                        position_side=position_side,
                    )
                except TypeError:
                    data = _pypi_client.trading.close_position(
                        inst_id=clean_id,
                        position_side=position_side,
                    )
                return data if isinstance(data, dict) else {}
            except Exception:
                pass
        raise RuntimeError("No Blofin client available")

    def _from_pypi_instruments(self, inst_id=None):
        if _pypi_client is None:
            return []
        rows = _pypi_client.public.get_instruments(inst_type="SWAP") or []
        rows = [r for r in rows if isinstance(r, dict)]
        if rows:
            self._save_instruments_disk(rows)
        if inst_id:
            return [r for r in rows if r.get("instId") == inst_id]
        return rows

    def _save_instruments_disk(self, rows):
        try:
            _INSTRUMENTS_DISK.parent.mkdir(parents=True, exist_ok=True)
            _INSTRUMENTS_DISK.write_text(
                json.dumps({"updated_at": time.time(), "instruments": rows}),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _load_instruments_disk(self):
        if not _INSTRUMENTS_DISK.is_file():
            return []
        try:
            data = json.loads(_INSTRUMENTS_DISK.read_text(encoding="utf-8"))
            updated = float(data.get("updated_at") or 0)
            if time.time() - updated > _INSTRUMENTS_DISK_MAX_AGE_SEC:
                return []
            rows = data.get("instruments")
            return rows if isinstance(rows, list) else []
        except Exception:
            return []


class BlofinClient:
    def __init__(self) -> None:
        self._client = _LegacyClient()
        self.demo_mode = _DEMO_MODE

    def discover_symbols(self) -> list[str]:
        """Full BloFin USDT perpetual universe from the live market feed."""
        symbols: list[str] = []
        seen: set[str] = set()

        def _add(inst_id: str) -> None:
            iid = str(inst_id or "").strip()
            if not iid:
                return
            # Prefer native instIds from the live board (usually BTC-USDT form).
            if not (iid.endswith("-USDT") or iid.endswith("-USDT-SWAP") or iid.endswith("-SWAP")):
                return
            if iid in seen:
                return
            seen.add(iid)
            symbols.append(iid)

        # Primary: live ticker board (works even when instruments endpoint is WAF-flaky).
        try:
            for row in self.get_tickers() or []:
                _add(str(row.get("instId", "")))
        except Exception:
            pass

        # Secondary: instruments endpoint / disk cache.
        if len(symbols) < 50:
            try:
                for row in self.get_instruments() or []:
                    _add(str(row.get("instId", "")))
            except Exception:
                pass

        if not symbols:
            for s in TRADING_CONFIG.TRADING_PAIRS:
                _add(s)
        return symbols

    def get_instrument(self, symbol: str) -> dict[str, Any]:
        rows = self.get_instruments(symbol) or []
        if rows:
            return rows[0]
        alt = symbol.replace("-SWAP", "") if symbol.endswith("-SWAP") else f"{symbol}-SWAP"
        rows = self.get_instruments(alt) or []
        return rows[0] if rows else {}

    def propose_order_size(
        self,
        symbol: str,
        available: float,
        side: str,
        last_price: float,
        leverage: int,
    ) -> tuple[str, float, float, float, float, float]:
        if available <= 0 or last_price <= 0 or leverage <= 0:
            return "", 0.0, 0.0, 0.0, 0.0, 0.0
        detail = self.get_instrument(symbol)
        min_sz = _min_size_from_instrument(symbol, detail)
        lot_sz = _lot_size_from_instrument(symbol, detail)
        ct_val = _ct_val_from_instrument(symbol, detail)
        params = _effective_shortlist() or {}
        base_size_pct = float(params.get("base_size_pct") or 11.0)
        max_notional = float(params.get("max_notional_per_trade") or 120.0)
        # Mirror tested sizing envelope (portfolio winners can exceed old 18% clamp).
        base_size_pct = min(max(base_size_pct, 3.0), 25.0)
        max_notional = min(max_notional, max(available * 6.0, 40.0))
        margin = max(available * (base_size_pct / 100.0), 0.01)
        notional = min(margin * float(leverage), max_notional)
        size_contracts = notional / max(ct_val * max(last_price, 1e-9), 1e-9)
        size_contracts = _round_size_to_lot(size_contracts, lot_sz, min_sz)
        if size_contracts < min_sz:
            size_contracts = min_sz
        if size_contracts <= 0:
            return "", 0.0, 0.0, 0.0, 0.0, 0.0
        size_out = str(int(size_contracts) if float(size_contracts).is_integer() else size_contracts)
        return size_out, float(size_contracts), notional, margin, lot_sz, min_sz

    def propose_close_size(self, symbol: str, current_size: float) -> str:
        if current_size <= 0:
            return "0"
        detail = self.get_instrument(symbol)
        min_sz = _min_size_from_instrument(symbol, detail)
        lot_sz = _lot_size_from_instrument(symbol, detail)
        size_contracts = _round_size_to_lot(float(current_size), lot_sz, min_sz)
        if size_contracts < min_sz:
            return str(min_sz)
        return str(int(size_contracts) if float(size_contracts).is_integer() else size_contracts)

    def refined_tp_sl(
        self,
        symbol: str,
        side: str,
        last_price: float,
        base_tp_pct: float,
        base_sl_pct: float,
    ) -> tuple[float, float]:
        if last_price <= 0:
            return base_tp_pct, base_sl_pct
        return _apply_shortlist_overrides(symbol, side, last_price, base_tp_pct, base_sl_pct)

    def ensure_demo_starting_equity(self, target: float | None = None) -> dict[str, Any]:
        """Ensure demo has at least the $40 floor — never wipe realized demo profits."""
        target_eq = float(target if target is not None else getattr(TRADING_CONFIG, "STARTING_EQUITY_USDT", 40.0))
        if not self.demo_mode:
            return {"ok": False, "reason": "not_demo", "equity": None, "target": target_eq}

        # Prefer local demo broker (reliable when remote demo host is CF-blocked).
        if _USE_LOCAL_DEMO:
            result = get_local_demo().ensure_floor(target_eq)
            logger.info(
                "Local demo equity ensure: reason=%s equity=$%.4f",
                result.get("reason"),
                float(result.get("equity_after") or 0),
            )
            return result

        if not (OFFICIAL_AVAILABLE and _official is not None):
            return {"ok": False, "reason": "official_sdk_unavailable", "equity": None, "target": target_eq}

        account = self.update_account()
        equity = _extract_equity(account)
        # Never pull funds down — only top up if below floor.
        if equity >= target_eq - 0.5:
            return {
                "ok": True,
                "reason": "preserved_demo_equity",
                "target": target_eq,
                "equity_before": round(equity, 4),
                "adjusted": 0.0,
                "equity_after": round(equity, 4),
            }
        delta = target_eq - equity
        result: dict[str, Any] = {
            "ok": True,
            "target": target_eq,
            "equity_before": round(equity, 4),
            "adjusted": 0.0,
            "equity_after": round(equity, 4),
        }
        try:
            _official.demo_apply_money(
                delta,
                adjust_type=0,
                currency=getattr(TRADING_CONFIG, "DEMO_CURRENCY", "USDT"),
                account_type=getattr(TRADING_CONFIG, "DEMO_ACCOUNT_TYPE", "futures"),
            )
            result["adjusted"] = round(delta, 4)
            result["reason"] = "added_demo_funds"
            time.sleep(0.8)
            after = self.update_account()
            result["equity_after"] = round(_extract_equity(after), 4)
            return result
        except Exception as exc:
            logger.error("Remote demo equity bootstrap failed (%s); falling back to local demo floor", exc)
            return get_local_demo().ensure_floor(target_eq)

    def set_leverage(self, symbol: str, leverage: int, position_side: str = "net") -> None:
        if OFFICIAL_AVAILABLE and _official is not None:
            try:
                _official.set_leverage(symbol, leverage, position_side)
                return
            except Exception:
                pass
        if _PYPI_AVAILABLE and _pypi_client is not None:
            try:
                clean_id = symbol.replace("-SWAP", "") if symbol.endswith("-SWAP") else symbol
                _pypi_client.trading.set_leverage(
                    inst_id=clean_id,
                    lever=str(max(leverage, 1)),
                    mgn_mode=require_isolated_margin(),
                    pos_side=position_side or "net",
                )
            except Exception:
                pass

    def place_tpsl(
        self,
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
        margin_mode = require_isolated_margin(margin_mode)
        if _USE_LOCAL_DEMO:
            # Persist TP/SL on the local position for the review loop.
            demo = get_local_demo()
            positions = demo.state.get("positions") or {}
            for pos in positions.values():
                if pos.get("symbol") == inst_id:
                    try:
                        if tp_trigger_price:
                            pos["tp_price"] = float(tp_trigger_price)
                        if sl_trigger_price:
                            pos["sl_price"] = float(sl_trigger_price)
                    except (TypeError, ValueError):
                        pass
            demo._save()
            return {"code": "0", "msg": "local_tpsl_set", "data": [{"instId": inst_id}]}
        if OFFICIAL_AVAILABLE and _official is not None:
            try:
                return _official.place_tpsl(
                    inst_id=inst_id,
                    side=side,
                    size=size,
                    margin_mode=margin_mode,
                    position_side=position_side,
                    tp_trigger_price=tp_trigger_price,
                    tp_order_price=tp_order_price,
                    sl_trigger_price=sl_trigger_price,
                    sl_order_price=sl_order_price,
                )
            except Exception as exc:
                logger.warning("Official place_tpsl failed: %s", exc)
        raise RuntimeError("No Blofin client available")

    def get_instruments(self, inst_id: str | None = None) -> list[dict[str, Any]]:
        return self._client.get_instruments(inst_id)

    def get_tickers(self, symbols: list[str] | None = None) -> list[dict[str, Any]]:
        return self._client.get_tickers(symbols)

    def get_candles(self, inst_id: str, bar: str = "1m", limit: str = "100") -> list[list[Any]]:
        return self._client.get_candles(inst_id, bar, limit)

    def update_account(self) -> dict[str, Any] | None:
        return self._client.update_account()

    def get_positions(self) -> list[dict[str, Any]]:
        return self._client.get_positions()

    def place_order(
        self,
        inst_id: str,
        side: str,
        order_type: str,
        size: str,
        *,
        margin_mode: str = "isolated",
        position_side: str = "",
        reduce_only: str = "false",
        leverage: int = 5,
        price: float | None = None,
    ) -> dict[str, Any]:
        return self._client.place_order(
            inst_id=inst_id,
            side=side,
            order_type=order_type,
            size=size,
            margin_mode=require_isolated_margin(margin_mode),
            position_side=position_side,
            reduce_only=reduce_only,
            leverage=leverage,
            price=price,
        )

    def close_position(self, inst_id: str, position_side: str = "net") -> dict[str, Any]:
        return self._client.close_position(inst_id, position_side)


blofin_client = BlofinClient()
