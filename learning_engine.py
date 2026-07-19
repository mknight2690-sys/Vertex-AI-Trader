"""
VERTEX AI TRADER - Learning Engine
Pattern memory, trade history, and adaptive strategy optimization
FULLY PERSISTENT: survives restarts and crashes
"""
import json
import logging
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from collections import deque
from config import TRADING_CONFIG

logger = logging.getLogger("LearningEngine")

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

@dataclass
class TradePattern:
    pattern_id: str
    symbol: str
    direction: str
    trend_direction: str
    momentum_score: float
    volume_ratio: float
    timeframe_alignment: Dict[str, str]
    candlestick_patterns: List[str]
    entry_price: float
    leverage_used: float
    position_size_pct: float
    signal_strength: float
    exit_price: Optional[float] = None
    pnl_pct: Optional[float] = None
    pnl_usd: Optional[float] = None
    exit_reason: Optional[str] = None
    entry_time: str = field(default_factory=_now_iso)
    exit_time: Optional[str] = None
    lessons_learned: str = ""
    confidence_adjustment: float = 0.0
    pattern_hash: str = ""
    tp_pct: float = 1.0
    sl_pct: float = 0.6

    def compute_hash(self) -> str:
        key = f"{self.symbol}:{self.direction}:{self.trend_direction}:{self.timeframe_alignment}:{sorted(self.candlestick_patterns)}"
        return __import__('hashlib').md5(key.encode()).hexdigest()[:16]

@dataclass
class AssetBehavior:
    symbol: str
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    total_pnl_usd: float = 0.0
    avg_win_pct: float = 0.0
    avg_loss_pct: float = 0.0
    best_setup: str = ""
    worst_setup: str = ""
    optimal_leverage_avg: float = 15.0
    optimal_tp_avg_pct: float = 1.0
    optimal_sl_avg_pct: float = 0.6
    volatility_class: str = "medium"
    momentum_sustain_rate: float = 0.5
    pattern_scores: Dict[str, float] = field(default_factory=dict)

class LearningEngine:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.trades_file = data_dir / TRADING_CONFIG.TRADE_HISTORY_FILE
        self.memory_file = data_dir / TRADING_CONFIG.LEARNING_DB_FILE
        self.trades: List[TradePattern] = []
        self.asset_behavior: Dict[str, AssetBehavior] = {}
        self.recent_trades: deque = deque(maxlen=200)
        self._load()

    def _load(self):
        try:
            if self.memory_file.exists():
                raw = json.loads(self.memory_file.read_text(encoding='utf-8'))
                self.trades = [self._dict_to_trade(t) for t in raw.get('trades', [])]
                self.recent_trades = deque(self.trades[-200:], maxlen=200)
                asset_data = raw.get('asset_behavior', {})
                for sym, data in asset_data.items():
                    fields = AssetBehavior.__dataclass_fields__
                    filtered = {k: v for k, v in data.items() if k in fields and k != 'symbol'}
                    self.asset_behavior[sym] = AssetBehavior(symbol=sym, **filtered)
        except Exception as e:
            logger.error(f"Learning engine load failed: {e}")

    def _save(self):
        try:
            raw = {
                'trades': [self._trade_to_dict(t) for t in self.trades],
                'asset_behavior': {sym: {k: v for k, v in asdict(ab).items()} for sym, ab in self.asset_behavior.items()},
            }
            self.memory_file.write_text(json.dumps(raw, indent=2, default=str), encoding='utf-8')
        except Exception as e:
            logger.error(f"Learning engine save failed: {e}")

    def _dict_to_trade(self, d: Dict) -> TradePattern:
        data = dict(d)
        entry_time = data.pop('entry_time', _now_iso())
        exit_time = data.pop('exit_time', None)
        fields = TradePattern.__dataclass_fields__
        filtered = {k: v for k, v in data.items() if k in fields}
        t = TradePattern(**filtered)
        t.entry_time = entry_time
        t.exit_time = exit_time
        return t

    def _trade_to_dict(self, t: TradePattern) -> Dict:
        d = asdict(t)
        d['entry_time'] = t.entry_time
        d['exit_time'] = t.exit_time
        return d

    def record_trade_entry(self, trade: TradePattern):
        if not trade.pattern_hash:
            trade.pattern_hash = trade.compute_hash()
        self.trades.append(trade)
        self.recent_trades.append(trade)
        if len(self.trades) > TRADING_CONFIG.LEARNING_MEMORY_SIZE:
            self.trades = self.trades[-TRADING_CONFIG.LEARNING_MEMORY_SIZE:]
        # Entry only stores memory; win/loss stats update on exit.
        self._save()
        logger.info(
            "Learning entry stored: %s %s id=%s mom=%.2f vol=%.2f",
            trade.symbol, trade.direction, trade.pattern_id, trade.momentum_score, trade.volume_ratio,
        )

    def record_trade_exit(self, pattern_id: str, exit_price: float, pnl_pct: float, pnl_usd: float, exit_reason: str):
        for t in reversed(self.trades):
            if t.pattern_id == pattern_id and t.exit_price is None:
                t.exit_price = exit_price
                t.pnl_pct = pnl_pct
                t.pnl_usd = pnl_usd
                t.exit_reason = exit_reason
                t.exit_time = _now_iso()
                t.lessons_learned = self._generate_lesson(t)
                t.confidence_adjustment = self._compute_confidence_adjustment(t)
                self._update_asset_behavior(t)
                self._save()
                logger.info(
                    "Trade closed: %s %s PnL=%.2f PnL%%=%.1f reason=%s adj=%+.1f",
                    t.symbol, t.direction, pnl_usd, pnl_pct * 100, exit_reason, t.confidence_adjustment,
                )
                return True
        # Fallback: create a completed pattern if entry was missed (older agent versions).
        logger.warning("No open learning entry for %s; recording standalone exit", pattern_id)
        return False

    def evaluate_setup(
        self,
        symbol: str,
        direction: str,
        momentum_score: float,
        volume_ratio: float,
        signal_strength: float,
    ) -> Dict[str, Any]:
        """Return live decision adjustments from persistent memory."""
        ab = self.get_asset_behavior(symbol)
        similar = [
            t for t in self.trades
            if t.symbol == symbol and t.direction == direction and t.pnl_pct is not None
        ][-30:]
        closed = [t for t in similar if t.pnl_pct is not None]
        wins = [t for t in closed if (t.pnl_pct or 0) > 0]
        losses = [t for t in closed if (t.pnl_pct or 0) <= 0]
        win_rate = (len(wins) / len(closed)) if closed else None

        confidence = float(signal_strength)
        size_mult = 1.0
        lev_mult = 1.0
        take = True
        reasons: List[str] = []

        if win_rate is not None:
            if win_rate >= 0.6 and len(closed) >= 3:
                confidence += 8
                size_mult *= 1.15
                lev_mult *= 1.05
                reasons.append(f"hot setup wr={win_rate:.0%} n={len(closed)}")
            elif win_rate <= 0.35 and len(closed) >= 4:
                confidence -= 12
                size_mult *= 0.55
                lev_mult *= 0.75
                reasons.append(f"cold setup wr={win_rate:.0%} n={len(closed)}")
                if win_rate < 0.25 and len(closed) >= 6:
                    take = False
                    reasons.append("blocked: chronic loser")

        # Recent streak penalty/bonus
        recent = [t for t in self.trades if t.symbol == symbol and t.pnl_pct is not None][-5:]
        if len(recent) >= 3:
            recent_wins = sum(1 for t in recent if (t.pnl_pct or 0) > 0)
            if recent_wins == 0:
                confidence -= 10
                size_mult *= 0.6
                reasons.append("recent 0/5 streak")
            elif recent_wins >= 4:
                confidence += 5
                size_mult *= 1.1
                reasons.append("recent hot streak")

        # Momentum/volume fit vs historical winners
        if wins:
            avg_win_mom = sum(abs(t.momentum_score or 0) for t in wins) / len(wins)
            if abs(momentum_score) >= avg_win_mom * 0.8:
                confidence += 3
            else:
                confidence -= 3
                size_mult *= 0.9

        if volume_ratio < 1.1:
            confidence -= 5
            size_mult *= 0.8
            reasons.append("weak volume")

        if ab.total_trades >= 8 and ab.winning_trades / max(ab.total_trades, 1) < 0.3:
            take = False
            reasons.append("asset historically poor")

        size_mult = max(0.35, min(1.35, size_mult))
        lev_mult = max(0.6, min(1.25, lev_mult))
        confidence = max(0.0, min(100.0, confidence))

        # Suggested TP/SL from learned asset averages (percent points)
        tp_pct = max(TRADING_CONFIG.MIN_TP_PCT, min(TRADING_CONFIG.MAX_TP_PCT, ab.optimal_tp_avg_pct * 100 if ab.optimal_tp_avg_pct < 1 else ab.optimal_tp_avg_pct))
        sl_pct = max(TRADING_CONFIG.MIN_TP_PCT, min(TRADING_CONFIG.SL_PCT, ab.optimal_sl_avg_pct * 100 if ab.optimal_sl_avg_pct < 1 else ab.optimal_sl_avg_pct))
        leverage_hint = ab.optimal_leverage_avg if ab.winning_trades >= 3 else None

        return {
            "take": take,
            "confidence": round(confidence, 2),
            "size_mult": round(size_mult, 3),
            "leverage_mult": round(lev_mult, 3),
            "win_rate": None if win_rate is None else round(win_rate, 4),
            "samples": len(closed),
            "tp_pct_hint": round(tp_pct, 3),
            "sl_pct_hint": round(sl_pct, 3),
            "leverage_hint": leverage_hint,
            "reasons": reasons,
            "context": self.get_learning_context(symbol, limit=12),
        }

    def _generate_lesson(self, trade: TradePattern) -> str:
        if trade.pnl_pct is None:
            return "Incomplete trade"
        if trade.pnl_pct > 0:
            reason = f"WINNER: {trade.direction.upper()} {trade.symbol}. "
            if trade.candlestick_patterns:
                reason += f"Patterns: {', '.join(trade.candlestick_patterns)}. "
            reason += f"Signal strength: {trade.signal_strength:.0f}. "
            reason += f"Leverage: {trade.leverage_used:.0f}x was optimal."
            return reason
        reason = f"LOSER: {trade.direction.upper()} {trade.symbol}. "
        if trade.candlestick_patterns:
            reason += f"Failed patterns: {', '.join(trade.candlestick_patterns)}. "
        reason += f"Signal: {trade.signal_strength:.0f}. "
        reason += "Avoid repeating this setup."
        return reason

    def _compute_confidence_adjustment(self, trade: TradePattern) -> float:
        if trade.pnl_pct is None:
            return 0.0
        if trade.pnl_pct > 0.01:
            return +3.0
        if trade.pnl_pct > 0:
            return +1.0
        if trade.pnl_pct > -0.01:
            return -1.0
        similar = self._find_similar_trades(trade, limit=20)
        if similar:
            win_rate = sum(1 for t in similar if t.pnl_pct and t.pnl_pct > 0) / max(len(similar), 1)
            if win_rate < 0.3:
                return -5.0
            if win_rate < 0.4:
                return -2.0
        return -2.0

    def _update_asset_behavior(self, trade: TradePattern):
        sym = trade.symbol
        if sym not in self.asset_behavior:
            self.asset_behavior[sym] = AssetBehavior(symbol=sym)
        ab = self.asset_behavior[sym]
        if trade.pnl_pct is None:
            return
        ab.total_trades += 1
        if trade.pnl_pct > 0:
            ab.winning_trades += 1
            ab.total_pnl_usd += trade.pnl_usd or 0
            ab.avg_win_pct = ((ab.avg_win_pct * (ab.winning_trades - 1)) + trade.pnl_pct) / max(ab.winning_trades, 1)
            if trade.candlestick_patterns:
                ab.best_setup = str(trade.candlestick_patterns)
            ab.optimal_leverage_avg = ((ab.optimal_leverage_avg * (ab.winning_trades - 1)) + trade.leverage_used) / max(ab.winning_trades, 1)
            tp_val = float(getattr(trade, "tp_pct", 1.0) or 1.0)
            # TradePattern stores percent points (1.2 = 1.2%); asset averages store fractions.
            tp_frac = tp_val / 100.0 if tp_val > 0.2 else tp_val
            ab.optimal_tp_avg_pct = ((ab.optimal_tp_avg_pct * (ab.winning_trades - 1)) + tp_frac) / max(ab.winning_trades, 1)
            sl_val = float(getattr(trade, "sl_pct", 0.6) or 0.6)
            sl_frac = sl_val / 100.0 if sl_val > 0.2 else sl_val
            ab.optimal_sl_avg_pct = ((ab.optimal_sl_avg_pct * max(ab.winning_trades - 1, 0)) + sl_frac) / max(ab.winning_trades, 1)
        else:
            ab.losing_trades += 1
            ab.total_pnl_usd += trade.pnl_usd or 0
            ab.avg_loss_pct = ((ab.avg_loss_pct * (ab.losing_trades - 1)) + trade.pnl_pct) / max(ab.losing_trades, 1)
            if trade.candlestick_patterns:
                ab.worst_setup = str(trade.candlestick_patterns)
        for p in (trade.candlestick_patterns or []):
            score = ab.pattern_scores.get(p, 0.0)
            delta = trade.pnl_pct if trade.pnl_pct else 0
            ab.pattern_scores[p] = max(-10.0, min(10.0, score + delta))

    def get_learning_context(self, symbol: str, limit: int = 20) -> str:
        similar = self._find_similar_by_symbol(symbol, limit=limit)
        if not similar:
            return f"No trade history yet for {symbol}."
        wins = [t for t in similar if t.pnl_pct and t.pnl_pct > 0]
        losses = [t for t in similar if t.pnl_pct and t.pnl_pct <= 0]
        lines = [f"{symbol} history: {len(similar)} trades, {len(wins)} wins, {len(losses)} losses."]
        if wins:
            avg_win = sum(t.pnl_pct for t in wins) / len(wins)
            lines.append(f"Average win: {avg_win*100:.1f}%")
        if losses:
            avg_loss = sum(t.pnl_pct for t in losses) / len(losses)
            lines.append(f"Average loss: {avg_loss*100:.1f}%")
        if symbol in self.asset_behavior:
            ab = self.asset_behavior[symbol]
            total = max(ab.total_trades, 1)
            lines.append(f"Win rate: {ab.winning_trades}/{ab.total_trades} = {ab.winning_trades/total*100:.0f}%")
            lines.append(f"Optimal leverage: {ab.optimal_leverage_avg:.0f}x, TP: {ab.optimal_tp_avg_pct*100:.1f}%")
            if ab.pattern_scores:
                best = sorted(ab.pattern_scores.items(), key=lambda x: x[1], reverse=True)[:3]
                lines.append(f"Best patterns: {[p[0] for p in best]}")
        return "\n".join(lines)

    def get_asset_behavior(self, symbol: str) -> AssetBehavior:
        return self.asset_behavior.get(symbol, AssetBehavior(symbol=symbol))

    def _find_similar_trades(self, trade: TradePattern, limit: int = 20) -> List[TradePattern]:
        candidates = [t for t in self.trades if t.symbol == trade.symbol and t.direction == trade.direction]
        candidates.sort(key=lambda t: abs((t.momentum_score or 0) - (trade.momentum_score or 0)))
        return candidates[:limit]

    def _find_similar_by_symbol(self, symbol: str, limit: int = 20) -> List[TradePattern]:
        return [t for t in self.trades if t.symbol == symbol][-limit:]

    def get_recent_activity(self, limit: int = 50) -> List[Dict]:
        entries = []
        for t in reversed(self.trades[-limit:]):
            pnl_str = f"{t.pnl_usd:.2f}" if t.pnl_usd is not None else "open"
            msg = f"{t.direction.upper()} {t.symbol} @ {t.entry_price:.4f}"
            if t.exit_price:
                msg += f" -> {t.exit_price:.4f} ({pnl_str}) [{t.exit_reason}]"
            entries.append({
                'type': 'trade',
                'message': msg,
                'symbol': t.symbol,
                'side': t.direction.lower(),
                'execPnl': t.pnl_usd if t.pnl_pct is not None else None,
                'loggedAt': t.entry_time,
            })
        return entries

learning_engine = LearningEngine(TRADING_CONFIG.DATA_DIR)
