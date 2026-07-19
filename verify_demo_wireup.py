"""Confirm demo == live behavior surface: full universe + $40 account. Leaves stopped."""
from __future__ import annotations
import json
from blofin_client import blofin_client
from config import TRADING_CONFIG, BEST_OPTIMIZED_PARAMS
from trading_agent import get_trading_agent

print("demo_mode", TRADING_CONFIG.DEMO_MODE)
print("scan_max", TRADING_CONFIG.SCAN_UNIVERSE_MAX)
print("max_positions", TRADING_CONFIG.MAX_POSITIONS)
print("best_params", (BEST_OPTIMIZED_PARAMS or {}).get("inst_id"), (BEST_OPTIMIZED_PARAMS or {}).get("strategy"))

syms = blofin_client.discover_symbols()
print("universe", len(syms))
print("sample", syms[:8])

boot = blofin_client.ensure_demo_starting_equity(40.0)
print("bootstrap", boot)

agent = get_trading_agent()
agent.start()
st = agent.get_state_dict()
print("account", json.dumps(st["account"]))
print("agent_state", json.dumps(st["agent_state"]))
print("meta", json.dumps(st["meta"]))
print("universe_size", st["agent_state"].get("universe_size"))
agent.stop()
print("DONE left_stopped=1")
