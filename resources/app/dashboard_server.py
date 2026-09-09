import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

"""
VERTEX AI TRADER - Dashboard Server
Exposes REST API + WebSocket for real-time dashboard updates.
Demo $40 account is shaped identically to live money on the UI.
"""
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)
import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from config import TRADING_CONFIG
from trading_agent import get_trading_agent

logger = logging.getLogger("Dashboard")

app = FastAPI(title="VERTEX AI Trader Dashboard")
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "dashboard" / "static")), name="static")

dashboard_state: dict[str, Any] = {
    "last_update": None,
    "equity_history": [],
    "closed_trades_48h": [],
    "account_flows": [],
}
_manager = None


class ConnectionManager:
    def __init__(self) -> None:
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)
        logger.info("Dashboard client connected (%d total)", len(self.active))

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, msg: dict[str, Any]):
        disconnected: list[WebSocket] = []
        for conn in self.active:
            try:
                await conn.send_json(msg)
            except Exception:
                disconnected.append(conn)
        for c in disconnected:
            if c in self.active:
                self.active.remove(c)


def _get_manager() -> ConnectionManager:
    global _manager
    if _manager is None:
        _manager = ConnectionManager()
    return _manager


manager = _get_manager()


def _compose_dashboard_payload() -> dict[str, Any]:
    try:
        agent = get_trading_agent()
        state = agent.get_state_dict()
    except Exception as exc:
        logger.error("Dashboard payload error: %s", exc)
        return {
            "account": {},
            "positions": [],
            "agent_state": {"is_running": False, "account_connected": False},
            "equity_history": [],
            "closed_trades_48h": [],
            "sliding_pnl": 0,
            "unrealized_pnl": 0,
            "sync_insights": [{"text": "Dashboard Error", "class": "recovery"}],
        }
    account = state.get("account") or {}
    equity = float(account.get("total_equity", account.get("totalEquity", 0)) or 0)
    total_margin = float(account.get("total_margin", 0) or 0)
    available = float(account.get("available_balance", account.get("availBal", 0)) or 0)
    total_unrealized = round(equity - total_margin - available, 4)

    # Agent already throttles/compacts equity_history — don't re-append every poll.
    hist = [
        p
        for p in (state.get("equity_history") or [])
        if isinstance(p, dict) and float(p.get("equity") or 0) > 0
    ]
    if equity > 0:
        try:
            agent.state.record_equity(equity)
            hist = list(agent.state.equity_history or [])[-5000:]
        except Exception:
            if not hist or abs(float(hist[-1].get("equity", 0)) - equity) >= 0.02:
                hist.append({"at": int(datetime.utcnow().timestamp() * 1000), "equity": equity})
                hist = hist[-5000:]
    dashboard_state["equity_history"] = hist
    dashboard_state["closed_trades_48h"] = state.get("closed_trades_48h") or state.get("closed_trades") or []
    dashboard_state["last_update"] = datetime.utcnow().isoformat()

    # Insights styled identically for demo and live (fills differ under the hood only).
    insights = []
    running = bool(state.get("is_running") or (state.get("agent_state") or {}).get("is_running"))
    insights.append({"text": "Trading Active" if running else "Paused", "class": "healthy" if running else "hold"})
    insights.append({"text": "API Connected", "class": "healthy" if equity > 0 else "recovery"})
    insights.append({"text": "Live Market Feed", "class": "healthy"})
    positions = state.get("positions") or []
    if positions:
        insights.append({"text": f"{len(positions)} Positions", "class": "active"})
    universe = int((state.get("agent_state") or {}).get("universe_size") or 0)
    if universe:
        insights.append({"text": f"{universe} Assets", "class": "info"})

    state["equity_history"] = dashboard_state["equity_history"]
    state["closed_trades_48h"] = dashboard_state["closed_trades_48h"]
    state["unrealized_pnl"] = total_unrealized
    state["sync_insights"] = insights
    return state


@app.get("/", response_class=HTMLResponse)
async def dashboard_root():
    return (Path(__file__).parent / "dashboard" / "templates" / "dashboard.html").read_text(encoding="utf-8")


@app.get("/api/state")
async def get_state():
    return _compose_dashboard_payload()


@app.get("/api/research")
async def get_research():
    agent = get_trading_agent()
    persist = getattr(agent, "persist", {}) or {}
    return {
        "notes": list(persist.get("research_notes") or [])[-30:],
        "lessons": list(persist.get("lessons") or [])[-30:],
        "digest": (agent.get_state_dict().get("hermes_memory") or {}).get("lessons", ""),
        "realized_pnl_summary": (agent.get_state_dict().get("realized_pnl_summary") or {}),
    }


@app.post("/api/refresh_now")
async def refresh_now():
    agent = get_trading_agent()
    try:
        agent._refresh_account()
        agent._refresh_positions()
    except Exception as exc:
        logger.error("Refresh failed: %s", exc)
    return _compose_dashboard_payload()


@app.post("/api/control/{action}")
async def control_agent(action: str):
    agent = get_trading_agent()
    try:
        from run_agent import request_start, request_stop
    except Exception:
        request_start = request_stop = None  # type: ignore
    if action == "start":
        if request_start:
            request_start()
        if not agent.state.is_running:
            agent.start()
            return {"success": True, "message": "Agent started"}
        return {"success": True, "message": "Already running"}
    elif action == "stop":
        if request_stop:
            request_stop()
        if agent.state.is_running:
            agent.stop()
            return {"success": True, "message": "Agent stopped"}
        return {"success": True, "message": "Already stopped"}
    return {"success": False, "message": "Unknown action"}


@app.on_event("startup")
async def _dashboard_push_loop() -> None:
    async def _loop() -> None:
        while True:
            try:
                await broadcast_update()
            except Exception:
                pass
            await asyncio.sleep(0.2)

    asyncio.create_task(_loop())


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await manager.connect(ws)
    try:
        state = _compose_dashboard_payload()
        await ws.send_json({"type": "init", "data": state})
        while True:
            msg = await ws.receive_text()
            data = json.loads(msg)
            if data.get("action") == "ping":
                await ws.send_json({"type": "pong", "timestamp": datetime.utcnow().isoformat()})
            elif data.get("action") == "get_state":
                state = _compose_dashboard_payload()
                await ws.send_json({"type": "state_update", "data": state})
    except WebSocketDisconnect:
        manager.disconnect(ws)


async def broadcast_update():
    try:
        state = _compose_dashboard_payload()
        await manager.broadcast(
            {"type": "state_update", "data": state, "timestamp": datetime.utcnow().isoformat()}
        )
    except Exception:
        pass


def run_dashboard(host: str = "127.0.0.1", port: int = 18080):
    import uvicorn

    logger.info("Dashboard server starting at http://%s:%d", host, port)
    uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning")).run()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=18080)
