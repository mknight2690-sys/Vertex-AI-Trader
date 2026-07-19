"""
VERTEX AI TRADER - Entry Point
Launches the trading agent and dashboard server in threads.
Writes a PID file so STOP_VERTEX.bat can kill cleanly.
"""
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

# Fix Windows console encoding
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass

log_dir = Path.home() / "vertex-ai-trader" / "logs"
log_dir.mkdir(parents=True, exist_ok=True)

log_file = log_dir / "vertex.log"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(log_file, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("Vertex")

from config import TRADING_CONFIG
from trading_agent import get_trading_agent
from dashboard_starter import start_dashboard

_shutdown = threading.Event()
_PID_FILE = Path(os.environ.get("TEMP", str(Path.home()))) / "vertex-ai-trader.pid"


def signal_handler(sig, frame):
    logger.info("Signal %s received, shutting down...", sig)
    _shutdown.set()


def _write_pid() -> None:
    try:
        _PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass


def _clear_pid() -> None:
    try:
        if _PID_FILE.exists():
            _PID_FILE.unlink()
    except OSError:
        pass


def agent_loop():
    agent = get_trading_agent()
    agent.start()
    mode = "DEMO" if getattr(TRADING_CONFIG, "DEMO_MODE", True) else "LIVE"
    target = float(getattr(TRADING_CONFIG, "STARTING_EQUITY_USDT", 40.0))
    logger.info("=" * 70)
    logger.info("  VERTEX AI TRADER — %s MODE", mode)
    logger.info("  Starting equity: $%.2f USDT (dashboard shows as live account)", target)
    logger.info("  Market data: LIVE BloFin public feed")
    logger.info("  Dashboard: http://127.0.0.1:%s", TRADING_CONFIG.DASHBOARD_PORT)
    logger.info("=" * 70)

    while not _shutdown.is_set():
        try:
            agent.step()
        except Exception as e:
            logger.error("Agent step error: %s", e)
        _shutdown.wait(TRADING_CONFIG.TRADE_CHECK_INTERVAL_SECONDS)

    agent.stop()
    logger.info("VERTEX agent stopped.")


def main():
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    _write_pid()
    try:
        start_dashboard(TRADING_CONFIG.DASHBOARD_HOST, TRADING_CONFIG.DASHBOARD_PORT)
        time.sleep(2)
        agent_loop()
    finally:
        _clear_pid()


if __name__ == "__main__":
    main()
