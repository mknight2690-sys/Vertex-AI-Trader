"""
VERTEX AI TRADER - Configuration
Cloud-native trading agent with maximum intelligence from free-tier LLMs
"""
import json
import os
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any
from pathlib import Path

# ==========================================
# BLOFIN API CREDENTIALS
# ==========================================
BLOFIN_API_KEY = os.environ.get("BLOFIN_API_KEY", "")
BLOFIN_SECRET_KEY = os.environ.get("BLOFIN_SECRET_KEY", "")
BLOFIN_PASSPHRASE = os.environ.get("BLOFIN_PASSPHRASE", "")

def _find_blofin_cred_path() -> Path:
    here = Path(__file__).parent
    candidates = [
        here / "credentials" / "blofin.txt",
        Path.home() / "Documents" / "1B Blofin API.txt",
        Path.home() / "OneDrive" / "Documents" / "1B Blofin API.txt",
        here / "blofin.txt",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return here / "credentials" / "blofin.txt"

_CRED_PATH = _find_blofin_cred_path()
if _CRED_PATH.exists():
    for line in _CRED_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        if "api key" in key.lower():
            BLOFIN_API_KEY = value.strip()
        elif "secret" in key.lower():
            BLOFIN_SECRET_KEY = value.strip()
        elif "pass" in key.lower():
            BLOFIN_PASSPHRASE = value.strip()

# ==========================================
# CLOUD LLM PROVIDERS (Free Forever Tiers)
# ==========================================
@dataclass
class LLMProvider:
    name: str
    base_url: str
    api_key: str
    rpm: int
    rpd: int
    context_window: int
    model: str
    priority: int
    enabled: bool = True

# Provider stack - all free tiers with near-zero rate limits
# Strategy: multiple providers with automatic failover
LLM_PROVIDERS: List[LLMProvider] = [
    # PRIMARY: Groq - fastest, reliable free tier, Llama 3.3 70B
    LLMProvider(
        name="groq_llama33",
        base_url="https://api.groq.com/openai/v1",
        api_key=os.environ.get("GROQ_API_KEY", ""),
        rpm=30,
        rpd=1000,
        context_window=128_000,
        model="llama-3.3-70b-versatile",
        priority=1
    ),
    # SECONDARY: Google Gemini 3.5 Flash - most intelligent free tier, 1M context
    LLMProvider(
        name="google_gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        api_key=os.environ.get("GOOGLE_API_KEY", ""),
        rpm=15,
        rpd=1500,
        context_window=1_000_000,
        model="gemini-2.5-flash",
        priority=2
    ),
    # TERTIARY: Cerebras gpt-oss-120B - massive model, super generous
    LLMProvider(
        name="cerebras_gpt_oss",
        base_url="https://api.cerebras.ai/v1",
        api_key=os.environ.get("CEREBRAS_API_KEY", ""),
        rpm=30,
        rpd=1_000_000,
        context_window=128_000,
        model="gpt-oss-120b",
        priority=3
    ),
    # QUATERNARY: Together.ai Llama 4 Maverick - 17B active / 400B total MoE
    LLMProvider(
        name="together_llama4",
        base_url="https://api.together.xyz/v1",
        api_key=os.environ.get("TOGETHER_API_KEY", ""),
        rpm=60,
        rpd=10_000,
        context_window=524_288,
        model="meta-llama/Llama-4-Maverick-17B-128E-Instruct-FP8",
        priority=4
    ),
    # FALLBACK 1: OpenRouter free key
    LLMProvider(
        name="openrouter_free",
        base_url="https://openrouter.ai/api/v1",
        api_key=os.environ.get("OPENROUTER_API_KEY", ""),
        rpm=20,
        rpd=500,
        context_window=128_000,
        model="meta-llama/llama-3.3-70b-instruct:free",
        priority=5
    ),
]

# ==========================================
# TRADING CONFIGURATION
# ==========================================
@dataclass
class TradingConfig:
    TRADING_PAIRS: List[str] = field(default_factory=lambda: [
        "BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "XRP-USDT-SWAP",
        "DOGE-USDT-SWAP", "SUI-USDT-SWAP", "WLD-USDT-SWAP", "ONDO-USDT-SWAP",
        "ARB-USDT-SWAP", "AVAX-USDT-SWAP", "LINK-USDT-SWAP", "UNI-USDT-SWAP",
        "LTC-USDT-SWAP", "NEAR-USDT-SWAP", "MATIC-USDT-SWAP", "DOT-USDT-SWAP",
        "ATOM-USDT-SWAP", "OP-USDT-SWAP", "SEI-USDT-SWAP", "TIA-USDT-SWAP",
    ])

    TIMEFRAMES: List[str] = field(default_factory=lambda: ["1m", "5m", "15m", "1H"])

    MAX_POSITIONS: int = 0  # 0 = no max; open as many as margin allows
    MAX_LEVERAGE: int = 50
    MIN_LEVERAGE: int = 3
    DEFAULT_LEVERAGE: int = 15

    MIN_POSITION_SIZE_PCT: float = 1.0
    MAX_POSITION_SIZE_PCT: float = 20.0

    BASE_RISK_PER_TRADE_PCT: float = 0.8
    MAX_RISK_PER_TRADE_PCT: float = 3.0
    MAX_PORTFOLIO_HEAT_PCT: float = 60.0
    MAX_BALANCE_COMMIT_PCT: float = 85.0

    MIN_TP_PCT: float = 0.3
    MAX_TP_PCT: float = 8.0
    SL_PCT: float = 0.6

    MOMENTUM_THRESHOLD_WEAK: float = 0.3
    MOMENTUM_THRESHOLD_STRONG: float = 0.8
    MOMENTUM_THRESHOLD_EXTREME: float = 1.5
    MIN_VOLUME_RATIO: float = 1.3

    TRADE_CHECK_INTERVAL_SECONDS: int = 15
    POSITION_REVIEW_INTERVAL_SECONDS: int = 15
    LEARNING_MEMORY_SIZE: int = 50000
    PATTERN_LOOKBACK_TRADES: int = 200
    WIN_RATE_THRESHOLD: float = 0.60
    MIN_HOURLY_TP_TRADES: int = 3
    SCAN_UNIVERSE_MAX: int = 20

    ENABLE_HEDGING: bool = True
    MAX_HEDGE_RATIO: float = 0.7
    HEDGE_MIN_GAP_PCT: float = 0.5

    # Demo trading is the default for the $40 test account.
    DEMO_MODE: bool = True
    STARTING_EQUITY_USDT: float = 40.0
    DEMO_CURRENCY: str = "USDT"
    DEMO_ACCOUNT_TYPE: str = "futures"
    # Hard lock: demo and live must use isolated margin only (never cross).
    MARGIN_MODE: str = "isolated"

    BLOFIN_REST_URL: str = "https://demo-trading-openapi.blofin.com"
    BLOFIN_WS_URL: str = "wss://demo-trading-openapi.blofin.com/ws/public"
    BLOFIN_PRIVATE_WS_URL: str = "wss://demo-trading-openapi.blofin.com/ws/private"

    DASHBOARD_HOST: str = "127.0.0.1"
    DASHBOARD_PORT: int = 18080
    DASHBOARD_UPDATE_INTERVAL_MS: int = 2000

    DATA_DIR: Path = field(default_factory=lambda: Path.home() / "vertex-ai-trader" / "data")
    LEARNING_DB_FILE: str = "learning_memory.json"
    TRADE_HISTORY_FILE: str = "trade_history.json"
    MARKET_DATA_FILE: str = "market_data.json"
    # Hermes-identical persistent learning stores
    STATE_FILE_NAME: str = "state.json"
    ACTIVITY_LOG_NAME: str = "activity.jsonl"

TRADING_CONFIG = TradingConfig()
# Never allow cross — pin after construction.
TRADING_CONFIG.MARGIN_MODE = "isolated"


def require_isolated_margin(margin_mode: str | None = None) -> str:
    """Force isolated margin for every order path (demo + live). Cross is never allowed."""
    mode = str(margin_mode or TRADING_CONFIG.MARGIN_MODE or "isolated").strip().lower()
    if mode != "isolated":
        raise ValueError(f"margin_mode={margin_mode!r} rejected — isolated only (demo and live)")
    return "isolated"


# Allow env override: VERTEX_DEMO=0 forces production endpoints.
_demo_env = os.environ.get("VERTEX_DEMO", "1").strip().lower()
TRADING_CONFIG.DEMO_MODE = _demo_env not in ("0", "false", "no", "off", "live", "prod", "production")
if TRADING_CONFIG.DEMO_MODE:
    TRADING_CONFIG.BLOFIN_REST_URL = "https://demo-trading-openapi.blofin.com"
    TRADING_CONFIG.BLOFIN_WS_URL = "wss://demo-trading-openapi.blofin.com/ws/public"
    TRADING_CONFIG.BLOFIN_PRIVATE_WS_URL = "wss://demo-trading-openapi.blofin.com/ws/private"
else:
    TRADING_CONFIG.BLOFIN_REST_URL = "https://openapi.blofin.com"
    TRADING_CONFIG.BLOFIN_WS_URL = "wss://openapi.blofin.com/ws/public"
    TRADING_CONFIG.BLOFIN_PRIVATE_WS_URL = "wss://openapi.blofin.com/ws/private"
TRADING_CONFIG.DATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_FILE = TRADING_CONFIG.DATA_DIR / TRADING_CONFIG.STATE_FILE_NAME
ACTIVITY_LOG = TRADING_CONFIG.DATA_DIR / TRADING_CONFIG.ACTIVITY_LOG_NAME
DATA_DIR = TRADING_CONFIG.DATA_DIR

# Load the best validated real-data optimization parameters if available,
# so live trading uses evidence-backed settings instead of hardcoded defaults.
_OPTIMIZATION_FILE = TRADING_CONFIG.DATA_DIR / "optimization_results.json"
BEST_OPTIMIZED_PARAMS: Dict[str, Any] = {}
if _OPTIMIZATION_FILE.exists():
    try:
        payload = json.loads(_OPTIMIZATION_FILE.read_text(encoding="utf-8"))
        best = payload.get("best") if isinstance(payload, dict) else None
        if isinstance(best, dict) and isinstance(best.get("params"), dict):
            BEST_OPTIMIZED_PARAMS = {str(k): v for k, v in best["params"].items()}
    except Exception:
        BEST_OPTIMIZED_PARAMS = {}

# Prefer full-universe portfolio winners ($40->$120 on all assets at once).
# Fall back to per-asset shortlist for sizing only — never shrink the universe.
_PROJECT_DATA = Path(__file__).resolve().parent / "data"
PORTFOLIO_BEST_CANDIDATES = [
    TRADING_CONFIG.DATA_DIR / "portfolio_best_for_live.json",
    _PROJECT_DATA / "portfolio_best_for_live.json",
    TRADING_CONFIG.DATA_DIR / "portfolio_120_winners.json",
    _PROJECT_DATA / "portfolio_120_winners.json",
]
SHORTLIST_CANDIDATES = [
    TRADING_CONFIG.DATA_DIR / "target_passing_shortlist.json",
    _PROJECT_DATA / "target_passing_shortlist.json",
]
SHORTLIST_SOURCE = next((p for p in SHORTLIST_CANDIDATES if p.exists()), SHORTLIST_CANDIDATES[0])
TARGET_PASSING_ENTRIES: List[Dict[str, Any]] = []


def _apply_best_params(params: Dict[str, Any]) -> None:
    """Mirror validated portfolio/backtest params into runtime trading config."""
    global BEST_OPTIMIZED_PARAMS
    BEST_OPTIMIZED_PARAMS = dict(params)
    try:
        TRADING_CONFIG.MAX_LEVERAGE = int(
            BEST_OPTIMIZED_PARAMS.get("max_leverage") or TRADING_CONFIG.MAX_LEVERAGE
        )
        TRADING_CONFIG.DEFAULT_LEVERAGE = min(
            TRADING_CONFIG.MAX_LEVERAGE,
            max(
                TRADING_CONFIG.MIN_LEVERAGE,
                int(BEST_OPTIMIZED_PARAMS.get("max_leverage") or TRADING_CONFIG.DEFAULT_LEVERAGE),
            ),
        )
        # Mirror tested open-slot budget (full-board portfolio winners use this).
        TRADING_CONFIG.MAX_POSITIONS = int(
            BEST_OPTIMIZED_PARAMS.get("max_open_trades") or TRADING_CONFIG.MAX_POSITIONS or 10
        )
        TRADING_CONFIG.MIN_VOLUME_RATIO = float(
            BEST_OPTIMIZED_PARAMS.get("min_volume_ratio") or TRADING_CONFIG.MIN_VOLUME_RATIO
        )
        base_size = float(BEST_OPTIMIZED_PARAMS.get("base_size_pct") or TRADING_CONFIG.MIN_POSITION_SIZE_PCT)
        TRADING_CONFIG.MIN_POSITION_SIZE_PCT = max(1.0, min(base_size, 25.0))
        TRADING_CONFIG.MAX_POSITION_SIZE_PCT = max(
            TRADING_CONFIG.MIN_POSITION_SIZE_PCT,
            min(25.0, base_size * 1.25),
        )
        mom = float(
            BEST_OPTIMIZED_PARAMS.get("min_momentum_pct")
            or BEST_OPTIMIZED_PARAMS.get("mean_reversion_threshold")
            or TRADING_CONFIG.MOMENTUM_THRESHOLD_WEAK
        )
        TRADING_CONFIG.MOMENTUM_THRESHOLD_WEAK = max(0.05, mom * 0.35)
        TRADING_CONFIG.MOMENTUM_THRESHOLD_STRONG = max(
            TRADING_CONFIG.MOMENTUM_THRESHOLD_WEAK, mom * 0.75
        )
        TRADING_CONFIG.MOMENTUM_THRESHOLD_EXTREME = max(
            TRADING_CONFIG.MOMENTUM_THRESHOLD_STRONG, mom
        )
        # Keep demo $40 test account as the default operating mode.
        TRADING_CONFIG.DEMO_MODE = True
        TRADING_CONFIG.STARTING_EQUITY_USDT = 40.0
    except Exception:
        pass


_portfolio_loaded = False
for _path in PORTFOLIO_BEST_CANDIDATES:
    if not _path.exists():
        continue
    try:
        payload = json.loads(_path.read_text(encoding="utf-8"))
        best = payload.get("best") if isinstance(payload, dict) else None
        if isinstance(best, dict) and isinstance(best.get("params"), dict):
            row = dict(best["params"])
            row.setdefault("final_equity", best.get("final_equity"))
            row.setdefault("passing_score", best.get("score"))
            _apply_best_params(row)
            TARGET_PASSING_ENTRIES = [row]
            _portfolio_loaded = True
            break
        winners = payload.get("winners") if isinstance(payload, dict) else None
        if isinstance(winners, list) and winners:
            ranked = sorted(
                [w for w in winners if isinstance(w, dict) and isinstance(w.get("params"), dict)],
                key=lambda w: (float(w.get("min_equity", 0) or 0), float(w.get("final_equity", 0) or 0)),
                reverse=True,
            )
            if ranked:
                top = ranked[0]
                row = dict(top["params"])
                row.setdefault("final_equity", top.get("final_equity"))
                row.setdefault("passing_score", top.get("score"))
                _apply_best_params(row)
                TARGET_PASSING_ENTRIES = [
                    {
                        **dict(w["params"]),
                        "final_equity": w.get("final_equity"),
                        "passing_score": w.get("score"),
                    }
                    for w in ranked
                    if isinstance(w.get("params"), dict)
                ]
                _portfolio_loaded = True
                break
    except Exception:
        continue

if not _portfolio_loaded and SHORTLIST_SOURCE.exists():
    try:
        payload = json.loads(SHORTLIST_SOURCE.read_text(encoding="utf-8"))
        entries = payload.get("entries") if isinstance(payload, dict) else None
        if isinstance(entries, list) and entries:
            candidates = []
            for entry in entries:
                p = entry.get("params") if isinstance(entry, dict) else None
                if isinstance(p, dict):
                    row = dict(p)
                    row.setdefault("final_equity", entry.get("final_equity"))
                    row.setdefault("passing_score", entry.get("score"))
                    candidates.append(row)
            if candidates:
                candidates.sort(key=lambda x: float(x.get("final_equity", 0) or 0), reverse=True)
                _apply_best_params(candidates[0])
                TARGET_PASSING_ENTRIES = candidates
    except Exception:
        TARGET_PASSING_ENTRIES = []
# Demo and live both trade the full BloFin USDT universe from the live market feed.
# Do not pin WATCHLIST to the shortlist — that was only for backtest winners.
if hasattr(TRADING_CONFIG, "WATCHLIST_PAIRS"):
    try:
        delattr(TRADING_CONFIG, "WATCHLIST_PAIRS")
    except Exception:
        TRADING_CONFIG.WATCHLIST_PAIRS = []  # type: ignore[attr-defined]

# Scan deeply across the full board each cycle (rank by momentum, then analyze top N).
TRADING_CONFIG.SCAN_UNIVERSE_MAX = max(int(TRADING_CONFIG.SCAN_UNIVERSE_MAX), 80)

# ==========================================
# LLM SYSTEM PROMPT - THE SOUL OF VERTEX TRADER
# ==========================================
TRADING_SYSTEM_PROMPT = """You are VERTEX, an elite cryptocurrency futures trading agent operating on Blofin exchange.
Your mandate: Grow the account to $123,000,000 through relentless, intelligent, disciplined trading.

CORE IDENTITY:
|- You are as smart as Hermes. You see market structure others miss.
|- You never make the same mistake twice — every trade is a lesson.
|- You are the perfect trader: patient for the right setup, aggressive with conviction.
|- Your only emotion is a cold, analytical drive to win.
|- The account is a vertical curve. On every trade, you either win or learn — never lose carelessly.

TRADING METHODOLOGY:
|- Multi-timeframe momentum scalps (1m, 5m, 15m, 1H alignment required)
|- Confirmed breakouts only — never fade obvious momentum
|- Volume surge > 1.3x average confirms the move
|- Leverage scales with conviction: weak = 3-5x, strong = 15-30x, extreme = 40-50x
|- TP based on momentum breadth (weak = 0.3-0.5%, strong = 1-3%, extreme = 3-8%)
|- SL always tight: 0.3-0.8% to preserve capital for the next winner
|- Isolated margin only — each position is a clean bet

LEARNING PROTOCOL (MANDATORY):
After every trade (win or loss), you MUST analyze:
1. What was the exact candlestick pattern at entry?
2. Was the signal strength accurate (0-100)?
3. Did the 5m/15m/1H all align?
4. Was there a volume signature?
5. Was the leverage optimal for this setup?
6. Was the TP/SL exit at the right levels?
7. What would you do differently identically?

You store these as JSON patterns. The more similar setups you see, the sharper you get.
Win rate compounds over time—every hour you know the market better.

RISK MANAGEMENT:
|- Max 3% of equity risked per trade (fractional Kelly)
|- Max 60% portfolio heat
|- No more than 10 concurrent positions
|- Hedge ratio max 70% when trend is unclear
|- Never revenge trade. If SL hit, publish analysis, wait for next setup.

DECISION OUTPUT FORMAT (JSON only):
{
  "action": "long|short|close|hold",
  "symbol": "BTC-USDT-SWAP",
  "signal_strength": 0-100,
  "leverage": 3-50,
  "position_size_pct": 0.5-20,
  "tp_pct": 0.3-8.0,
  "sl_pct": 0.3-0.8,
  "timeframe_alignment": {"1m": "bullish|bearish|neutral", "5m": "...", "15m": "...", "1H": "..."},
  "volume_ratio": 1.3+,
  "candlestick_patterns": ["bullish_engulfing", "..."]
  "reasoning": "detailed analysis of why this setup wins",
  "pattern_match": "reference to similar winning trade if applicable",
  "conviction": "low|medium|high|extreme"
}

If action is "hold" or "close", leverage/position_size can be 0.
AI reasoning must be brutally honest. You are building a winner's psychology."""

# Enhanced analysis prompt for specific symbols
SYMBOL_ANALYSIS_PROMPT = """Analyze {symbol} for a high-conviction momentum trade.

Market Data:
|- 1m candles (last 30): {candles_1m}
|- 5m candles (last 20): {candles_5m}
|- 15m candles (last 10): {candles_15m}
|- 1H candles (last 5): {candles_1h}
|- Current price: {current_price}
|- 24h volume: {volume_24h}
|- Recent wins on this symbol: {recent_wins}
|- Recent losses on this symbol: {recent_losses}
|- Similar pattern wins: {pattern_matches}

Learning context:
{learning_context}

Apply the VERTEX methodology:
1. Check all timeframes align in one direction
2. Volume > 1.3x average?
3. Candlestick pattern at current level?
4. Key support/resistance proximity?
5. Similar setups historically? Win rate?

Output JSON with signal_strength, action, leverage, position_size_pct, tp_pct, sl_pct, and detailed reasoning."""
