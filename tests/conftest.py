import socket

import pytest

from crate_mcp.client import CrateClient
from crate_mcp.server import build_server

from .fake_crate import PASSWORD, USERNAME, FakeCrate

# The tests are offline. Looking up any host other than this machine fails, for the whole run and in
# every thread: LangSmith uploads traces from a background thread, which a per-test patch could miss.
LOCAL = ("127.0.0.1", "localhost", "::1")
blocked: list[str] = []
real_getaddrinfo = socket.getaddrinfo


def local_only(host, *args, **kwargs):
    if host not in LOCAL:
        blocked.append(host)
        raise OSError(f"the tests are offline, but something tried to reach {host}")
    return real_getaddrinfo(host, *args, **kwargs)


socket.getaddrinfo = local_only


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Tracing is off in every test, whatever the developer's shell has set, and nothing may try to go online."""
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    yield
    assert blocked == [], "a test tried to reach the network"


@pytest.fixture
def crate():
    return FakeCrate()


@pytest.fixture
def crate_client(crate):
    return CrateClient("http://crate.test", USERNAME, PASSWORD, transport=crate.transport)


@pytest.fixture
def read_only_server(crate_client):
    return build_server(crate_client)


@pytest.fixture
def writing_server(crate_client):
    return build_server(crate_client, allow_writes=True)
