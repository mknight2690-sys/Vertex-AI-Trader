"""
VERTEX AI TRADER - Dashboard Server Starter
Runs in its own thread with its own event loop to avoid conflicts
"""
import threading
import uvicorn
from pathlib import Path
import logging

logger = logging.getLogger("Dashboard")

_api_app = None

def _run_in_thread(host, port):
    try:
        from dashboard_server import app
        config = uvicorn.Config(app, host=host, port=port, log_level="warning")
        server = uvicorn.Server(config)
        server.run()
    except Exception as e:
        logger.error(f"Dashboard thread error: {e}")

def start_dashboard(host="127.0.0.1", port=18080):
    t = threading.Thread(target=_run_in_thread, args=(host, port), daemon=True)
    t.start()
    logger.info(f"Dashboard server started in background at http://{host}:{port}")
    import time
    time.sleep(1)
    return t
