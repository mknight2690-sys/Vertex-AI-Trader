"""
VERTEX AI TRADER - Trading Agent
"""
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from blofin_client import blofin_client
from config import TRADING_CONFIG, BEST_OPTIMIZED_PARAMS
from learning_engine import TradePattern, learning_engine
from persistent_state import append_trade, load_state, save_state, get_lessons
from pnl_tracker import performance_summary, record_open_entry
from hermes_learning import learn_from_activity_tail, learn_from_cycle, lessons_digest
from order_guard import apply_open_guard, bootstrap_order_guard_from_trades, execution_context, record_execution
from activity_log import log_event

logger = logging.getLogger("VertexAgent")

_EST = __import__("datetime").timezone(__import__("datetime").timedelta(hours=-4))
try:
    from zoneinfo import ZoneInfo

    _EST = ZoneInfo("America/New_York")
except Exception:
    pass


def now_est() -> datetime:
    return datetime.now(_EST)


def now_est_ms() -> int:
    return int(now_est().timestamp() * 1000)


def est_day_start_ms(now_ms: int | None = None) -> int:
    """Midnight America/New_York for daily PnL / trades-today."""
    ms = int(now_ms if now_ms is not None else now_est_ms())
    dt = datetime.fromtimestamp(ms / 1000.0, tz=_EST)
    start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp() * 1000)


class AgentState:
    def __init__(self):
        self.is_running: bool = False
        self.start_time = None
        self.last_trade_time = None
        self.positions: dict[str, dict[str, Any]] = {}
        self.trades_this_hour: int = 0
        self.winning_trades: int = 0
        self.losing_trades: int = 0
        self.total_fees: float = 0.0
        self.total_pnl_pct: float = 0.0
        self.closed_trades: list[dict[str, Any]] = []
        self.trader_activity_log: list[dict[str, Any]] = []
        self.equity_history: list[dict[str, Any]] = []
        self.account = None
        self.universe_size: int = 0

    def add_activity(self, type: str, message: str, symbol: str = "", side: str = "",
                     exec_pnl: float = None):
        entry = {"loggedAt": now_est_ms(), "type": type, "message": message,
                 "symbol": symbol, "side": side}
        if exec_pnl is not None:
            entry["execPnl"] = round(exec_pnl, 2)
        self.trader_activity_log.insert(0, entry)
        self.trader_activity_log = self.trader_activity_log[:200]

    def record_equity(self, equity: float):
        self.equity_history.append({"at": now_est_ms(), "equity": equity})
        if len(self.equity_history) > 20000:
            self.equity_history = self.equity_history[-20000:]

    def record_closed_trade(self, symbol: str, side: str, pnl_pct: float,
                            entry_price: float, exit_price: float, reason: str = "manual",
                            amount: float = 0, leverage: float = 1, pattern_id: str = "",
                            pnl_usd: float = 0.0, margin: float = 0.0):
        now = now_est_ms()
        trade = {
            "contract": symbol, "side": side, "pnlPct": pnl_pct,
            "pnlUsd": round(float(pnl_usd or 0.0), 4),
            "closedAt": now, "entryPrice": entry_price, "exitPrice": exit_price,
            "closeReason": reason, "amount": amount, "size": amount,
            "leverage": leverage, "margin": margin, "reason": reason, "manualPosition": False,
            "pattern_id": pattern_id,
        }
        self.closed_trades.insert(0, trade)
        cutoff = now - (48 * 60 * 60 * 1000)
        self.closed_trades = [t for t in self.closed_trades if t.get("closedAt", 0) > cutoff]


class VertexAgent:
    def __init__(self, on_state_update=None, on_trade_executed=None):
        self.config = TRADING_CONFIG
        self.state = AgentState()
        self._running = False
        self.on_state_update = on_state_update
        self.on_trade_executed = on_trade_executed
        # Hermes-identical persistent learning state (survives restarts).
        self.persist = load_state()
        bootstrap_order_guard_from_trades(self.persist)
        if not self.persist.get("lessons"):
            learn_from_activity_tail(self.persist)
        # Restore closed-trade counters / snapshot when available.
        snap = self.persist.get("agent_snapshot") or {}
        if snap.get("closed_trades"):
            self.state.closed_trades = list(snap["closed_trades"])[:200]
        self.state.winning_trades = int(snap.get("winning_trades") or 0)
        self.state.losing_trades = int(snap.get("losing_trades") or 0)
        self.state.total_pnl_pct = float(snap.get("total_pnl_pct") or 0)
        self.state.total_fees = float(snap.get("total_fees") or 0)
        if snap.get("equity_history"):
            self.state.equity_history = list(snap["equity_history"])[-500:]
        if snap.get("positions"):
            self.state.positions = dict(snap["positions"])
        logger.info(
            "Loaded persistent learning: lessons=%s closes=%s peak=$%.2f",
            len(self.persist.get("lessons") or []),
            (performance_summary(self.persist) or {}).get("closed_trades", 0),
            float(self.persist.get("peak_equity") or 0),
        )

    def _save_persist(self) -> None:
        self.persist["agent_snapshot"] = {
            "closed_trades": self.state.closed_trades[:200],
            "winning_trades": self.state.winning_trades,
            "losing_trades": self.state.losing_trades,
            "total_pnl_pct": self.state.total_pnl_pct,
            "total_fees": self.state.total_fees,
            "equity_history": self.state.equity_history[-500:],
            "positions": self.state.positions,
            "universe_size": self.state.universe_size,
        }
        save_state(self.persist)

    def start(self):
        if self.state.is_running:
            return False
        self._running = True
        self.state.is_running = True
        self.state.start_time = now_est()
        mode = "DEMO" if getattr(self.config, "DEMO_MODE", True) else "LIVE"
        target = float(getattr(self.config, "STARTING_EQUITY_USDT", 40.0))
        logger.info("VERTEX AI TRADER STARTING (%s) target_equity=$%.2f", mode, target)
        self.state.add_activity("system", f"VERTEX AI TRADER started ({mode})")
        log_event("system", "Agent started", f"{mode} target=${target:.2f}")
        if getattr(self.config, "DEMO_MODE", True):
            bootstrap = blofin_client.ensure_demo_starting_equity(target)
            logger.info("Demo equity bootstrap: %s", bootstrap)
            self.state.add_activity(
                "system",
                f"Demo equity ensure: {bootstrap.get('reason')} equity={bootstrap.get('equity_after')}",
            )
            acc = blofin_client.update_account()
            if acc:
                self.state.account = acc
                eq = float(acc.get("totalEquity", acc.get("equity", target)) or target)
                self.state.record_equity(eq)
                self.persist["peak_equity"] = max(float(self.persist.get("peak_equity") or 0), eq)
        if BEST_OPTIMIZED_PARAMS:
            logger.info(
                "Loaded best-equity params: strategy=%s inst=%s final_equity=%s",
                BEST_OPTIMIZED_PARAMS.get("strategy"),
                BEST_OPTIMIZED_PARAMS.get("inst_id"),
                BEST_OPTIMIZED_PARAMS.get("final_equity"),
            )
        symbols = blofin_client.discover_symbols()
        self.state.universe_size = len(symbols)
        logger.info("Trading universe: %s symbols", len(symbols))
        self.state.add_activity("system", f"Universe loaded: {len(symbols)} BloFin USDT assets (live feed)")
        digest = lessons_digest(self.persist, limit=8)
        self.state.add_activity("research", f"Learning memory online — {len(self.persist.get('lessons') or [])} lessons")
        log_event("research", "Lessons digest", digest[:400])
        self._save_persist()
        return True

    def stop(self):
        self._running = False
        self.state.is_running = False
        self.state.add_activity("system", "VERTEX AI TRADER stopped")
        logger.info("VERTEX AI TRADER STOPPED")
        self._save_persist()
        self._emergency_close_all()
        log_event("system", "Agent stopped", "")

    def _emergency_close_all(self):
        for key in list(self.state.positions.keys()):
            pos = self.state.positions[key]
            if pos.get("size", 0) > 0:
                try:
                    blofin_client.close_position(pos["symbol"], pos.get("side", "net"))
                    self.state.add_activity("emergency", f"Force closed {pos['symbol']}", pos["symbol"])
                except Exception as e:
                    logger.error("Emergency close failed %s: %s", pos["symbol"], e)

    def step(self):
        if not self._running:
            return
        try:
            self.persist["cycles"] = int(self.persist.get("cycles") or 0) + 1
            self._refresh_account()
            self._refresh_positions()
            cycle_results: list[dict[str, Any]] = []
            self._cycle_trade_results = cycle_results
            self._scan_and_trade()
            self._review_positions()
            acc = self.state.account if isinstance(self.state.account, dict) else {}
            equity = float(acc.get("totalEquity", acc.get("equity", 0)) or 0)
            if equity > 0:
                self.persist["peak_equity"] = max(float(self.persist.get("peak_equity") or 0), equity)
            learn_from_cycle(
                self.persist,
                account={"equity": equity, "totalEquity": equity, "availBal": float(acc.get("availBal") or 0)},
                decision=self.persist.get("last_decision") or {"action": "hold"},
                trade_results=cycle_results,
                peak_equity=float(self.persist.get("peak_equity") or 0),
            )
            self._save_persist()
        except Exception as e:
            logger.error("Agent step error: %s", e)
            log_event("error", "Agent step error", str(e))
            try:
                self._save_persist()
            except Exception:
                pass

    def _refresh_account(self):
        previous_account = self.state.account
        try:
            acc = blofin_client.update_account()
            if acc:
                self.state.account = acc
                total_equity = float(acc.get("totalEquity", acc.get("equity", 0)))
                self.state.record_equity(total_equity)
            elif previous_account:
                self.state.account = previous_account
                logger.warning("Account refresh returned no data; preserving previous account snapshot")
            else:
                logger.warning("Account refresh returned no data and no previous snapshot available")
        except RuntimeError as e:
            err = str(e)
            if "HTTP 429" in err:
                if previous_account:
                    self.state.account = previous_account
                    logger.warning("Account refresh rate-limited; preserving previous account snapshot")
                else:
                    logger.warning("Account refresh rate-limited and no previous account snapshot available")
            else:
                logger.error("Account refresh error: %s", e)
        except Exception as e:
            logger.error("Account refresh error: %s", e)

    def _refresh_positions(self):
        previous_positions = dict(self.state.positions)
        try:
            positions = blofin_client.get_positions()
            self.state.positions = {}
            for p in positions:
                ps = p.get("positionSide", p.get("posSide", "net")).lower()
                if ps in ("net", ""):
                    # Map net to long/short from size sign if needed; local demo stores long/short.
                    ps = str(p.get("positionSide") or p.get("posSide") or "long").lower()
                symbol = p.get("instId", "")
                if not symbol:
                    continue
                size = float(p.get("totalSize", p.get("size", 0)))
                if size == 0:
                    continue
                # Prefer explicit side from broker; fall back to previous key match.
                side = ps if ps in ("long", "short") else "long"
                key = f"{symbol}:{side}"
                prev = previous_positions.get(key) or {}
                # Also try matching any previous key for this symbol.
                if not prev:
                    for pk, pv in previous_positions.items():
                        if pv.get("symbol") == symbol:
                            prev = pv
                            side = str(pv.get("side") or side)
                            key = f"{symbol}:{side}"
                            break
                tp = p.get("tpPrice", p.get("tp_price", prev.get("tp_price")))
                sl = p.get("slPrice", p.get("sl_price", prev.get("sl_price")))
                try:
                    tp_f = float(tp) if tp is not None else None
                except (TypeError, ValueError):
                    tp_f = prev.get("tp_price")
                try:
                    sl_f = float(sl) if sl is not None else None
                except (TypeError, ValueError):
                    sl_f = prev.get("sl_price")
                self.state.positions[key] = {
                    "symbol": symbol,
                    "side": side,
                    "size": size,
                    "entry_price": float(p.get("openAvgPx", p.get("avgPx", prev.get("entry_price", 0))) or 0),
                    "mark_price": float(p.get("markPx", prev.get("mark_price", 0)) or 0),
                    "unrealized_pnl": float(p.get("unrealizedPnl", 0) or 0),
                    "realized_pnl": float(p.get("realizedPnl", 0) or 0),
                    "leverage": float(p.get("lever", prev.get("leverage", 1)) or 1),
                    "margin": float(p.get("margin", prev.get("margin", 0)) or 0),
                    "notional": float(p.get("notional", prev.get("notional", 0)) or 0),
                    "tp_price": tp_f,
                    "sl_price": sl_f,
                    "pattern_id": p.get("patternId") or prev.get("pattern_id") or key,
                }
        except RuntimeError as e:
            err = str(e)
            if "HTTP 429" in err:
                self.state.positions = previous_positions
                logger.warning("Position refresh rate-limited; preserving previous position state")
            else:
                logger.error("Position refresh error: %s", e)
        except Exception as e:
            logger.error("Position refresh error: %s", e)

    def _scan_and_trade(self):
        if not self.state.account:
            logger.info("Skipping scan: no account data yet")
            return

        # Identical demo/live path: pull the full live board, rank, then analyze top movers.
        try:
            tickers = blofin_client.get_tickers()
        except Exception as e:
            logger.error("Ticker board fetch failed: %s", e)
            return
        if not tickers:
            logger.info("Skipping scan: empty ticker board")
            return

        candidates = []
        for t in tickers:
            symbol = str(t.get("instId", "")).strip()
            if not symbol.endswith("-USDT") and not symbol.endswith("-SWAP"):
                continue
            last = float(t.get("last", 0) or 0)
            open_p = float(t.get("open24h", last) or last)
            change = (last - open_p) / max(open_p, 0.0001) * 100
            vol = float(t.get("volCurrency24h", t.get("volUsd24h", t.get("volCcy24h", 0))) or 0)
            candidates.append(
                {
                    "symbol": symbol,
                    "change_pct": change,
                    "last": last,
                    "volume": vol,
                    "momentum": abs(change),
                }
            )

        # Full board ranked for priority — no extra SCAN_UNIVERSE_MAX / volume floors.
        # Entry gates come only from BEST_OPTIMIZED_PARAMS (+ persistent learning).
        candidates.sort(key=lambda c: c["momentum"], reverse=True)
        params = BEST_OPTIMIZED_PARAMS if isinstance(BEST_OPTIMIZED_PARAMS, dict) else {}
        max_open = int(params.get("max_open_trades") or self.config.MAX_POSITIONS or 0)
        max_new = int(params.get("max_new_per_bar") or params.get("max_new_per_cycle") or 1)
        self._cycle_new_opens = 0

        for cand in candidates:
            if max_open > 0 and len(self.state.positions) >= max_open:
                break
            if self._cycle_new_opens >= max_new:
                break
            if cand["last"] <= 0:
                continue
            self._analyze_and_trade(cand)

    def _analyze_and_trade(self, cand: dict[str, Any]):
        symbol = cand["symbol"]
        try:
            candles: list[dict[str, Any]] = []
            # Match backtest bar size used for $880.74 params (1H, not 1m).
            raw = blofin_client.get_candles(symbol, "1H", "100")
            for c in raw:
                candles.append({
                    "ts": int(c[0]), "open": float(c[1]), "high": float(c[2]),
                    "low": float(c[3]), "close": float(c[4]), "volume": float(c[5]),
                })
            # Blofin returns newest-first; always sort oldest->newest so [-1] is latest.
            candles.sort(key=lambda x: int(x["ts"]))
            if len(candles) < 12:
                return

            # Live realism: signals from CLOSED 1H bars only; fills at live ticker last.
            hour_ms = 3_600_000
            now_ms = int(time.time() * 1000)
            open_of_current_hour = now_ms - (now_ms % hour_ms)
            confirmed = [c for c in candles if int(c["ts"]) < open_of_current_hour]
            if len(confirmed) < 12:
                return

            live_px = float(cand.get("last") or 0)
            if live_px <= 0:
                try:
                    ticks = blofin_client.get_tickers([symbol])
                    if ticks:
                        live_px = float(ticks[0].get("last") or 0)
                except Exception:
                    live_px = 0.0
            if live_px <= 0:
                return

            closes = [c["close"] for c in confirmed]
            volumes = [c["volume"] for c in confirmed]

            momentum_3 = (closes[-1] - closes[-4]) / max(closes[-4], 0.0001) * 100
            avg_vol = sum(volumes[-5:]) / max(len(volumes[-5:]), 1)
            vol_ratio = volumes[-1] / max(avg_vol, 0.0001)
            params = BEST_OPTIMIZED_PARAMS if isinstance(BEST_OPTIMIZED_PARAMS, dict) else {}
            min_vol = float(params.get("min_volume_ratio") or self.config.MIN_VOLUME_RATIO or 1.2)
            min_mom = float(params.get("min_momentum_pct") or 0.1)
            strategy = str(params.get("strategy") or "trend_momentum")
            sma_period = int(params.get("sma_period") or 20)
            mr_thr = float(params.get("mean_reversion_threshold") or params.get("trend_threshold_pct") or 1.5)

            if vol_ratio < min_vol:
                return

            side = None
            if strategy == "mean_reversion" and len(closes) >= sma_period:
                sma = sum(closes[-sma_period:]) / sma_period
                deviation = (closes[-1] - sma) / max(sma, 1e-9) * 100.0
                if abs(deviation) < mr_thr:
                    return
                side = "long" if deviation < 0 else "short"
                momentum_3 = deviation
                if abs(momentum_3) < min_mom:
                    return
            else:
                if abs(momentum_3) < min_mom:
                    return
                side = "long" if momentum_3 > 0 else "short"

            key = f"{symbol}:{side}"
            if key in self.state.positions:
                return
            max_open = int(params.get("max_open_trades") or self.config.MAX_POSITIONS or 0)
            if max_open > 0 and len(self.state.positions) >= max_open:
                return

            signal_strength = min(100.0, abs(momentum_3) * 25 + max(0.0, vol_ratio - 1.0) * 20)
            learn = learning_engine.evaluate_setup(
                symbol=symbol,
                direction=side,
                momentum_score=momentum_3,
                volume_ratio=vol_ratio,
                signal_strength=signal_strength,
            )
            # Persistent learning may veto; no extra hardcoded confidence floor.
            if not learn.get("take", True):
                logger.info(
                    "LEARN SKIP %s %s conf=%.1f reasons=%s",
                    side.upper(), symbol, learn.get("confidence", 0), learn.get("reasons"),
                )
                self.state.add_activity(
                    "learn",
                    f"SKIP {side.upper()} {symbol}: {', '.join(learn.get('reasons') or ['memory gate'])}",
                    symbol,
                    side,
                )
                return

            available = float(self.state.account.get("availBal", 0)) if isinstance(self.state.account, dict) else 0.0
            if available <= 0.5:
                logger.warning("Low balance: %s", available)
                return

            order_side = "buy" if side == "long" else "sell"
            account_for_guard = {
                "equity": float(self.state.account.get("totalEquity", self.state.account.get("equity", available)) or available),
                "totalEquity": float(self.state.account.get("totalEquity", available) or available),
                "availBal": available,
                "available": available,
            }
            decision = {
                "action": "open",
                "instId": symbol,
                "side": order_side,
                "confidence": float(learn.get("confidence") or signal_strength),
                "reasoning": f"mom={momentum_3:.3f} vol={vol_ratio:.2f}",
            }
            open_ids = {str(p.get("symbol") or "") for p in self.state.positions.values()}
            decision = apply_open_guard(
                self.persist, account_for_guard, decision, open_inst_ids=open_ids,
            )
            self.persist["last_decision"] = decision
            if decision.get("_guard_blocked"):
                reason = decision.get("_guard_reason") or "guard"
                logger.info("HERMES GUARD BLOCK %s %s: %s", side.upper(), symbol, reason)
                self.state.add_activity("learn", f"GUARD BLOCK {symbol}: {reason}", symbol, side)
                tr = {"action": "open_blocked", "instId": symbol, "side": order_side, "ok": False, "reason": reason}
                getattr(self, "_cycle_trade_results", []).append(tr)
                record_execution(self.persist, decision, [tr])
                return

            params = BEST_OPTIMIZED_PARAMS if isinstance(BEST_OPTIMIZED_PARAMS, dict) else {}
            max_lev = int(params.get("max_leverage") or self.config.MAX_LEVERAGE)
            lev_scale = float(params.get("leverage_scale") or 10.0)
            size_mult = float(learn.get("size_mult") or 1.0)
            lev_mult = float(learn.get("leverage_mult") or 1.0)
            leverage = max(min(int(available / max(lev_scale, 0.01)), max_lev), self.config.MIN_LEVERAGE)
            if learn.get("leverage_hint"):
                leverage = int(round((leverage + float(learn["leverage_hint"])) / 2))
            leverage = max(self.config.MIN_LEVERAGE, min(max_lev, int(round(leverage * lev_mult))))
            sized_available = max(0.5, available * size_mult)
            size_str, size_contracts, notional, margin, lot_sz, min_sz = blofin_client.propose_order_size(
                symbol=symbol,
                available=sized_available,
                side=side,
                last_price=live_px,
                leverage=leverage,
            )
            if not size_str or size_contracts < min_sz or notional <= 0:
                logger.info("Rejected entry for %s after size validation", symbol)
                return

            base_tp_pct = min(max(abs(momentum_3) * 2, self.config.MIN_TP_PCT), self.config.MAX_TP_PCT)
            base_sl_pct = max(min(abs(momentum_3) * 0.8, self.config.SL_PCT), self.config.MIN_TP_PCT)
            # Blend live signal TP/SL with learned asset averages after enough samples.
            if int(learn.get("samples") or 0) >= 3:
                base_tp_pct = (base_tp_pct + float(learn.get("tp_pct_hint") or base_tp_pct)) / 2
                base_sl_pct = (base_sl_pct + float(learn.get("sl_pct_hint") or base_sl_pct)) / 2
            tp_pct, sl_pct = blofin_client.refined_tp_sl(symbol, side, live_px, base_tp_pct, base_sl_pct)
            # Market fill at live last — not the signal candle close.
            entry_price = live_px
            # Prefer ATR multiples from mirrored portfolio params on confirmed 1H bars.
            atr_period = int(params.get("atr_period") or 14)
            tp_atr_mult = float(params.get("tp_atr_mult") or 0)
            sl_atr_mult = float(params.get("sl_atr_mult") or 0)
            atr = None
            if tp_atr_mult > 0 and sl_atr_mult > 0 and len(confirmed) >= atr_period + 2:
                trs = []
                for i in range(1, len(confirmed)):
                    h = float(confirmed[i]["high"])
                    l = float(confirmed[i]["low"])
                    pc = float(confirmed[i - 1]["close"])
                    trs.append(max(h - l, abs(h - pc), abs(l - pc)))
                if len(trs) >= atr_period:
                    atr = sum(trs[-atr_period:]) / atr_period
            if atr and atr > 0:
                tp_dist = atr * tp_atr_mult
                sl_dist = atr * sl_atr_mult
                if side == "long":
                    tp_price = entry_price + tp_dist
                    sl_price = entry_price - sl_dist
                else:
                    tp_price = entry_price - tp_dist
                    sl_price = entry_price + sl_dist
            elif side == "long":
                tp_price = entry_price * (1 + tp_pct / 100)
                sl_price = entry_price * (1 - sl_pct / 100)
            else:
                tp_price = entry_price * (1 - tp_pct / 100)
                sl_price = entry_price * (1 + sl_pct / 100)

            pattern_id = f"{symbol}:{side}:{now_est_ms()}"
            logger.info(
                "VERTEX DECISION: %s %s size=%s lev=%sx entry=%.6f tp=%.6f sl=%.6f learn_conf=%.1f size_x=%.2f",
                side.upper(), symbol, size_str, leverage, entry_price, tp_price, sl_price,
                learn.get("confidence", 0), size_mult,
            )

            try:
                blofin_client.set_leverage(symbol, leverage, position_side="net")
            except Exception as e:
                logger.warning("Set leverage warning: %s", e)

            result = blofin_client.place_order(
                inst_id=symbol, side=order_side, order_type="market",
                size=size_str, margin_mode=self.config.MARGIN_MODE, position_side="net",
                leverage=leverage, price=entry_price,
            )
            if result:
                logger.info("ORDER FILLED: %s", result)
                self.state.add_activity("exec", f"ENTERED {side.upper()} {symbol} sz={size_str}", symbol, side)
                log_event("trade", "Open filled", f"{side} {symbol} sz={size_str}", {"instId": symbol, "side": order_side})

                try:
                    tpsl_result = blofin_client.place_tpsl(
                        inst_id=symbol, side=order_side, size=size_str,
                        margin_mode=self.config.MARGIN_MODE, position_side="net",
                        tp_trigger_price=f"{tp_price:.6f}",
                        tp_order_price="-1",
                        sl_trigger_price=f"{sl_price:.6f}",
                        sl_order_price="-1",
                    )
                    logger.info("TP/SL placed: %s", tpsl_result)
                except Exception as e:
                    logger.warning("TP/SL placement failed: %s", e)

                # Keep local-demo broker metadata in sync for live TP/SL reviews.
                try:
                    if getattr(self.config, "DEMO_MODE", True):
                        from local_demo_broker import get_local_demo

                        demo = get_local_demo()
                        for dpos in (demo.state.get("positions") or {}).values():
                            if dpos.get("symbol") == symbol:
                                dpos["pattern_id"] = pattern_id
                                dpos["tp_price"] = float(tp_price)
                                dpos["sl_price"] = float(sl_price)
                                dpos["notional"] = float(notional)
                                dpos["margin"] = float(margin)
                                dpos["side"] = side
                        demo._save()
                except Exception as e:
                    logger.warning("Demo position metadata sync failed: %s", e)

                # Hermes-identical: ledger open (wins only count on close).
                record_open_entry(
                    self.persist,
                    inst_id=symbol,
                    side=order_side,
                    price=entry_price,
                    size=str(size_str),
                    leverage=int(leverage),
                )
                open_tr = {
                    "action": "open",
                    "instId": symbol,
                    "side": order_side,
                    "ok": True,
                    "ts": time.time(),
                    "response": result if isinstance(result, dict) else {"ok": True},
                }
                append_trade(self.persist, open_tr)
                getattr(self, "_cycle_trade_results", []).append(open_tr)
                record_execution(self.persist, decision, [open_tr])

                try:
                    learning_engine.record_trade_entry(TradePattern(
                        pattern_id=pattern_id,
                        symbol=symbol,
                        direction=side,
                        trend_direction=side,
                        momentum_score=momentum_3,
                        volume_ratio=vol_ratio,
                        timeframe_alignment={"1H": side},
                        candlestick_patterns=["momentum_burst"] if abs(momentum_3) >= 0.4 else ["momentum"],
                        entry_price=entry_price,
                        leverage_used=float(leverage),
                        position_size_pct=(margin / max(available, 0.0001)) * 100.0,
                        signal_strength=float(learn.get("confidence") or signal_strength),
                        tp_pct=float(tp_pct),
                        sl_pct=float(sl_pct),
                    ))
                except Exception as e:
                    logger.warning("Learning engine entry record failed for %s: %s", symbol, e)

                self.state.positions[key] = {
                    "symbol": symbol, "side": side, "size": float(size_str),
                    "entry_price": entry_price, "mark_price": entry_price,
                    "unrealized_pnl": 0, "realized_pnl": 0,
                    "leverage": leverage, "margin": margin,
                    "tp_price": tp_price, "sl_price": sl_price,
                    "notional": notional,
                    "pattern_id": pattern_id,
                    "learn_confidence": learn.get("confidence"),
                }
                self._cycle_new_opens = int(getattr(self, "_cycle_new_opens", 0) or 0) + 1
                self.state.last_trade_time = now_est()
                self.state.trades_this_hour += 1

                if self.on_trade_executed:
                    self.on_trade_executed("ENTERED", {"symbol": symbol, "side": side}, {"result": "ok"})
            else:
                fail_tr = {
                    "action": "open_failed",
                    "instId": symbol,
                    "side": order_side,
                    "ok": False,
                    "response": {"msg": "empty_result"},
                }
                getattr(self, "_cycle_trade_results", []).append(fail_tr)
                record_execution(self.persist, decision, [fail_tr])
        except Exception as e:
            logger.error("Trade analysis error for %s: %s", symbol, e)
            log_event("error", "Trade analysis error", f"{symbol}: {e}")

    def _review_positions(self):
        """Mark open positions against live ticker; exit only on stored ATR TP/SL levels."""
        fee_rate = float((BEST_OPTIMIZED_PARAMS or {}).get("fee_rate") or 0.0006)
        for key in list(self.state.positions.keys()):
            pos = self.state.positions[key]
            if pos.get("size", 0) <= 0:
                continue
            try:
                ticker = blofin_client.get_tickers([pos["symbol"]])
                if not ticker:
                    continue
                last = float(ticker[0].get("last", 0) or 0)
                if last <= 0:
                    continue
                pos["mark_price"] = last
                entry = float(pos.get("entry_price") or 0)
                side = str(pos.get("side") or "")
                notional = float(pos.get("notional") or 0)
                margin = float(pos.get("margin") or 0)
                tp = pos.get("tp_price")
                sl = pos.get("sl_price")
                try:
                    tp_f = float(tp) if tp is not None else None
                except (TypeError, ValueError):
                    tp_f = None
                try:
                    sl_f = float(sl) if sl is not None else None
                except (TypeError, ValueError):
                    sl_f = None

                # Require real TP/SL from params path — do not invent % exits.
                if tp_f is None or sl_f is None or entry <= 0 or notional <= 0:
                    continue

                hit = False
                reason = ""
                exit_px = last
                if side == "long":
                    if last >= tp_f:
                        hit, reason, exit_px = True, "tp", tp_f
                    elif last <= sl_f:
                        hit, reason, exit_px = True, "sl", sl_f
                elif side == "short":
                    if last <= tp_f:
                        hit, reason, exit_px = True, "tp", tp_f
                    elif last >= sl_f:
                        hit, reason, exit_px = True, "sl", sl_f
                else:
                    continue

                if not hit:
                    # Keep unrealized mark fresh for dashboard.
                    direction = 1 if side == "long" else -1
                    pos["unrealized_pnl"] = notional * direction * ((last - entry) / max(entry, 1e-9))
                    continue

                order_side = "sell" if side == "long" else "buy"
                size_out = blofin_client.propose_close_size(pos["symbol"], float(pos["size"]))
                blofin_client.place_order(
                    inst_id=pos["symbol"],
                    side=order_side,
                    order_type="market",
                    size=str(size_out),
                    margin_mode=self.config.MARGIN_MODE,
                    position_side="net",
                    reduce_only="true",
                    price=exit_px,
                )
                direction = 1 if side == "long" else -1
                fee = abs(notional) * fee_rate
                exec_pnl = notional * direction * ((exit_px - entry) / max(entry, 1e-9)) - fee
                pnl_pct = (exec_pnl / max(margin, 0.0001)) * 100.0 if margin > 0 else 0.0

                self.state.record_closed_trade(
                    pos["symbol"], side, pnl_pct, entry, exit_px, reason,
                    amount=pos.get("size", 0), leverage=pos.get("leverage", 1),
                    pattern_id=pos.get("pattern_id", key),
                    pnl_usd=exec_pnl, margin=margin,
                )
                self.state.total_pnl_pct += pnl_pct
                self.state.total_fees += fee
                try:
                    learning_engine.record_trade_exit(
                        pattern_id=pos.get("pattern_id", key),
                        exit_price=exit_px,
                        pnl_pct=(exit_px - entry) / max(entry, 1e-9) * (1 if side == "long" else -1),
                        pnl_usd=exec_pnl,
                        exit_reason=reason,
                    )
                except Exception as e:
                    logger.warning("Learning engine exit record failed for %s: %s", pos["symbol"], e)

                close_side = "buy" if side == "long" else "sell"
                close_tr = {
                    "action": "close",
                    "instId": pos["symbol"],
                    "side": close_side,
                    "ok": True,
                    "realized_pnl": float(exec_pnl),
                    "ts": time.time(),
                    "reason": reason,
                }
                append_trade(self.persist, close_tr)
                getattr(self, "_cycle_trade_results", []).append(close_tr)
                record_execution(
                    self.persist,
                    {"action": "close", "instId": pos["symbol"], "side": close_side},
                    [close_tr],
                )
                log_event(
                    "trade",
                    "Close filled",
                    f"{pos['symbol']} {reason} pnl=${exec_pnl:.4f}",
                    {"instId": pos["symbol"], "pnl": exec_pnl, "reason": reason},
                )

                if exec_pnl > 0:
                    self.state.winning_trades += 1
                else:
                    self.state.losing_trades += 1
                self.state.add_activity(
                    "closed",
                    f"{reason.upper()} HIT {pos['symbol']} pnl={pnl_pct:.2f}%",
                    pos["symbol"],
                    exec_pnl=exec_pnl,
                )
                del self.state.positions[key]
            except Exception as e:
                logger.error("Review error for %s: %s", pos.get("symbol"), e)


    def refresh_marks_for_dashboard(self) -> None:
        """Light mark-to-market for open positions so daily PnL slides on UI poll."""
        import time as _time

        now = _time.time()
        last = float(getattr(self, "_dash_mark_ts", 0.0) or 0.0)
        if now - last < 0.35 and getattr(self, "_dash_mark_ok", False):
            return
        positions = list(self.state.positions.values())
        if not positions:
            self._dash_mark_ts = now
            self._dash_mark_ok = True
            return
        symbols = sorted({str(pos.get("symbol") or "") for pos in positions if pos.get("symbol")})
        try:
            tickers = blofin_client.get_tickers(symbols) or []
        except Exception:
            self._dash_mark_ok = False
            return
        last_by: dict[str, float] = {}
        for t in tickers:
            if not isinstance(t, dict):
                continue
            inst = t.get("instId") or t.get("symbol")
            if not inst:
                continue
            try:
                last_px = float(t.get("last") or t.get("lastPr") or t.get("markPx") or 0)
            except (TypeError, ValueError):
                last_px = 0.0
            if last_px > 0:
                last_by[str(inst)] = last_px
        if not last_by:
            self._dash_mark_ok = False
            return
        try:
            from local_demo_broker import get_local_demo

            get_local_demo().mark_positions(last_by)
        except Exception:
            pass
        for pos in self.state.positions.values():
            sym = pos.get("symbol")
            last_px = last_by.get(str(sym))
            if not last_px:
                continue
            entry = float(pos.get("entry_price") or 0)
            notional = float(pos.get("notional") or 0)
            side = str(pos.get("side") or "long").lower()
            if entry <= 0 or notional <= 0:
                continue
            direction = 1 if side == "long" else -1
            pos["mark_price"] = last_px
            pos["unrealized_pnl"] = notional * direction * ((last_px - entry) / max(entry, 1e-9))
        self._dash_mark_ts = now
        self._dash_mark_ok = True

    def get_state_dict(self) -> dict[str, Any]:
        acc = self.state.account if isinstance(self.state.account, dict) else {}
        equity = float(acc.get("totalEquity", acc.get("equity", acc.get("total_equity", 0))) or 0)
        available = float(acc.get("availBal", acc.get("available_balance", equity)) or 0)
        positions = list(self.state.positions.values())
        margin_used = sum(float(p.get("margin", 0) or 0) for p in positions)
        mark_cache = getattr(self.state, "_last_mark_cache", None) or {}
        try:
            self.refresh_marks_for_dashboard()
        except Exception:
            pass
        if positions:
            try:
                updated = {str(p.get("symbol") or ""): float(p.get("unrealized_pnl") or 0) for p in self.state.positions.values() if p.get("symbol")}
                if updated:
                    mark_cache = updated
                    setattr(self.state, "_last_mark_cache", mark_cache)
            except Exception:
                pass
        use_positions = []
        for pos in positions:
            sym = str(pos.get("symbol") or "")
            if sym and sym in (mark_cache or {}):
                pos = dict(pos)
                pos["unrealized_pnl"] = mark_cache[sym]
            use_positions.append(pos)
        live_addon = sum(float(p.get("unrealized_pnl") or 0) for p in use_positions)
        live_equity = round(equity + live_addon, 4)
        available = max(0.0, round(live_equity - margin_used, 4))
        account_cache = {
            "total_equity": round(live_equity, 4),
            "available_balance": round(available, 4),
            "total_margin": round(margin_used, 4),
            "totalEquity": round(live_equity, 4),
            "equity": round(live_equity, 4),
            "availBal": round(available, 4),
            "currency": "USDT",
            "mode": acc.get("mode", "futures"),
            "details": acc.get("details"),
        }
        # Closed trades shaped for the dashboard (looks like live fills).
        closed = []
        source_closed = list(self.state.closed_trades[:50])
        # Fallback: hydrate from righteous pnl ledger if snapshot empty.
        if not source_closed:
            for e in reversed(list((self.persist.get("pnl_ledger") or {}).get("entries") or [])[-50:]):
                ts = float(e.get("ts") or 0)
                closed_at = int(ts * 1000) if 0 < ts < 1e12 else int(ts)
                side_raw = str(e.get("side") or "").lower()
                side = "long" if side_raw in ("buy", "long") else "short"
                source_closed.append(
                    {
                        "contract": e.get("instId"),
                        "side": side,
                        "pnlPct": 0.0,
                        "pnlUsd": float(e.get("realized_pnl") or 0),
                        "closedAt": closed_at,
                        "entryPrice": e.get("entry_price") or 0,
                        "exitPrice": 0,
                        "closeReason": "ledger",
                        "reason": "ledger",
                    }
                )
        for t in source_closed:
            pnl_pct = float(t.get("pnlPct", 0) or 0)
            # Agent stores percent points (e.g. 1.5 for +1.5%). Dashboard does *100 for display.
            pnl_frac = pnl_pct / 100.0 if abs(pnl_pct) > 1.0 else pnl_pct
            pnl_usd = float(t.get("pnlUsd") or 0.0)
            closed.append(
                {
                    **t,
                    "pnlUsd": round(pnl_usd, 4),
                    "pnlPct": pnl_frac,
                    "contract": t.get("contract") or t.get("symbol"),
                    "entryPrice": t.get("entryPrice") or t.get("entry_price"),
                    "exitPrice": t.get("exitPrice") or t.get("exit_price"),
                    "closedAt": t.get("closedAt") or t.get("closed_at"),
                    "reason": t.get("reason") or t.get("closeReason"),
                }
            )
        now = now_est_ms()
        day_start = est_day_start_ms(now)
        trades_today = sum(1 for t in closed if int(t.get("closedAt", 0) or 0) >= day_start)
        hourly_tp = sum(
            1
            for t in closed
            if int(t.get("closedAt", 0) or 0) >= now - 3600_000
            and str(t.get("closeReason") or t.get("reason") or "").lower() == "tp"
        )
        # Daily PnL slides: realized closes today + live unrealized (mark-to-market).
        realized_today = sum(
            float(t.get("pnlUsd") or 0) for t in closed if int(t.get("closedAt", 0) or 0) >= day_start
        )
        unrealized = sum(float(pos.get("unrealized_pnl") or 0) for pos in positions)
        sliding_pnl = round(realized_today + unrealized, 4)
        # If flat book and no closes, fall back to equity delta vs first snapshot today.
        if abs(sliding_pnl) < 1e-12 and trades_today == 0:
            eq_today = [h for h in self.state.equity_history if int(h.get("at", 0) or 0) >= day_start]
            if eq_today and equity > 0:
                start_eq = float(eq_today[0].get("equity") or equity)
                sliding_pnl = round(equity - start_eq, 4)
        mode = "DEMO" if getattr(self.config, "DEMO_MODE", True) else "LIVE"
        account = account_cache
        universe_size = int(getattr(self.state, "universe_size", 0) or 0)
        persist = getattr(self, "persist", None) or {}
        account_ctx = {
            "equity": live_equity,
            "totalEquity": live_equity,
            "availBal": available,
            "available": available,
        }
        return {
            "is_running": self.state.is_running,
            "account": account,
            "positions": positions,
            "trades_this_hour": self.state.trades_this_hour,
            "winning_trades": self.state.winning_trades,
            "losing_trades": self.state.losing_trades,
            "total_pnl_pct": round(self.state.total_pnl_pct, 4),
            "total_fees": round(self.state.total_fees, 2),
            "equity_history": self.state.equity_history[-500:],
            "closed_trades": closed,
            "closed_trades_48h": closed,
            "trader_activity_log": self.state.trader_activity_log[:50],
            "sliding_pnl": round(sliding_pnl, 4),
            "unrealized_pnl": round(unrealized, 4),
            "realized_pnl_today": round(realized_today, 4),
            "lessons": get_lessons(persist, limit=30),
            "hermes_memory": {
                "lessons": lessons_digest(persist, limit=12),
                "lesson_count": len(persist.get("lessons") or []),
            },
            "execution_guard": execution_context(persist, account_ctx),
            "realized_pnl_summary": performance_summary(persist),
            "agent_state": {
                "is_running": self.state.is_running,
                "account_connected": bool(acc) or equity > 0,
                "positions_count": len(positions),
                "trades_today": trades_today,
                "hourly_tp_hits": hourly_tp,
                "mode": mode,
                "starting_equity": float(getattr(self.config, "STARTING_EQUITY_USDT", 40.0)),
                "universe_size": universe_size,
                "cycles": int(persist.get("cycles") or 0),
                "peak_equity": float(persist.get("peak_equity") or 0),
                "lessons": len(persist.get("lessons") or []),
            },
            "meta": {
                "exchange": "BloFin",
                "mode": mode,
                "data_feed": "live",
                "execution": "local_demo" if getattr(self.config, "DEMO_MODE", True) else "blofin_live",
                "starting_equity": float(getattr(self.config, "STARTING_EQUITY_USDT", 40.0)),
                "universe_size": universe_size,
                "learning": "hermes_persistent",
            },
        }


_trading_agent = None


def get_trading_agent() -> VertexAgent:
    global _trading_agent
    if _trading_agent is None:
        _trading_agent = VertexAgent()
    return _trading_agent
