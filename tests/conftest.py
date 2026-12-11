import os
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from consentgate.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def app():
    return create_app()


@pytest.fixture()
def gateway(app):
    return app.state.gateway


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def live_server():
    """Real uvicorn server on a random port (used by the MCP stdio test)."""
    import uvicorn

    config = uvicorn.Config(create_app(), host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    assert server.started, "uvicorn did not start"
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture()
def mcp_env(live_server):
    env = dict(os.environ)
    env.update({
        "CONSENTGATE_URL": live_server,
        "CONSENTGATE_TIMEOUT": "2",
        "CONSENTGATE_AGENT": "pytest-mcp",
        "PYTHONPATH": str(REPO_ROOT),
    })
    return env
