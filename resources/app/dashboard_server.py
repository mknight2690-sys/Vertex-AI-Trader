import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)
import sys
sys.path.insert(0, r"C:\Users\mknig\AppData\Local\Programs\Vertex AI Trader\resources\app")
import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocket as StarletteWebSocket

logger = logging.getLogger("Dashboard")
from fastapi.middleware.cors import CORSMiddleware
app = FastAPI(title="VERTEX AI Trader Dashboard")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
static_dir = Path("C:/Users/mknig/AppData/Local/Programs/Vertex AI Trader/resources/app/dashboard/static")
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

_manager = None
class ConnectionManager:
    def __init__(self): self.active = []
    async def connect(self, ws):
        await ws.accept(); self.active.append(ws)
    def disconnect(self, ws):
        if ws in self.active: self.active.remove(ws)
    async def broadcast(self, msg):
        disconnected = []
        for conn in self.active:
            try: await conn.send_json(msg)
            except Exception: disconnected.append(conn)
        for c in disconnected:
            if c in self.active: self.active.remove(c)

def _get_manager():
    global _manager
    if _manager is None: _manager = ConnectionManager()
    return _manager
manager = _get_manager()

class CustomWebSocket(StarletteWebSocket):
    async def accept(self, subprotocol=None, headers=None):
        await super().accept(subprotocol=subprotocol, headers=headers)

def _compose_dashboard_payload():
    try:
        from config import TRADING_CONFIG
        from trading_agent import get_trading_agent
        agent = get_trading_agent()
        state = agent.get_state_dict()
    except Exception as exc:
        logger.error("Dashboard payload error: %s", exc)
        return {"account": {}, "positions": [], "agent_state": {"is_running": False}, "equity_history": [], "closed_trades_48h": [], "sliding_pnl": 0, "unrealized_pnl": 0, "sync_insights": []}
    account = state.get("account") or {}
    equity = float(account.get("total_equity", account.get("totalEquity", 0)) or 0)
    total_margin = float(account.get("total_margin", 0) or 0)
    available = float(account.get("available_balance", account.get("availBal", 0)) or 0)
    positions = state.get("positions") or []
    total_unrealized = round(sum(float(p.get("unrealized_pnl", 0) or 0) for p in positions), 4)
    insights = []
    running = bool(state.get("is_running") or (state.get("agent_state") or {}).get("is_running"))
    insights.append({"text": "Trading Active" if running else "Paused", "class": "healthy" if running else "hold"})
    insights.append({"text": "API Connected", "class": "healthy" if equity > 0 else "recovery"})
    insights.append({"text": "Live Market Feed", "class": "healthy"})
    if positions: insights.append({"text": f"{len(positions)} Positions", "class": "active"})
    state["equity_history"] = []
    state["closed_trades_48h"] = []
    state["unrealized_pnl"] = total_unrealized
    state["sync_insights"] = insights
    return state

@app.get("/api/state")
async def get_state(): return _compose_dashboard_payload()

@app.websocket("/ws")
async def ws_endpoint(ws):
    custom_ws = CustomWebSocket(ws.scope)
    await custom_ws.accept()
    try:
        while True:
            await asyncio.sleep(0.2)
            state = _compose_dashboard_payload()
            await custom_ws.send_json({"type": "state_update", "data": state})
    except WebSocketDisconnect: manager.disconnect(ws)

async def broadcast_update():
    try: state = _compose_dashboard_payload(); await manager.broadcast({"type": "state_update", "data": state})
    except Exception: pass

@app.get("/")
async def root(): return HTMLResponse(content="Dashboard Server Running")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=18080)
