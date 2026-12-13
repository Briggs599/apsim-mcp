"""The server also runs over streamable HTTP (apsim-mcp --http), for apps that connect to a URL."""

import asyncio
import os
import socket
import subprocess
import sys
import time

import pytest

from apsim_mcp import server

pytest.importorskip("fastmcp")


def test_default_is_stdio_on_localhost():
    args = server._parse_args([])
    assert args.http is False
    assert (args.host, args.port, args.path) == ("127.0.0.1", 8000, "/mcp")


def test_http_flags_parse():
    args = server._parse_args(["--http", "--port", "8123", "--host", "0.0.0.0", "--path", "/x"])
    assert args.http and (args.host, args.port, args.path) == ("0.0.0.0", 8123, "/x")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_http_server_lists_tools(tmp_path):
    from fastmcp import Client

    port = _free_port()
    env = {"APSIM_MCP_NO_WARMUP": "1", "APSIM_MCP_WORKDIR": str(tmp_path),
           "FASTMCP_SHOW_SERVER_BANNER": "false"}
    proc = subprocess.Popen(
        [sys.executable, "-c", "from apsim_mcp.server import main; main()", "--http",
         "--port", str(port)],
        env={**os.environ, **env}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                if proc.poll() is not None:
                    pytest.fail(proc.stderr.read().decode(errors="replace")[-2000:])
                time.sleep(0.3)
        else:
            pytest.fail("HTTP server did not start within 60 s")

        async def names():
            async with Client(f"http://127.0.0.1:{port}/mcp") as c:
                return {t.name for t in await c.list_tools()}

        tools = asyncio.run(names())
        assert {"open_model", "run_model", "read_output", "set_weather"} <= tools
        assert len(tools) == 21
    finally:
        proc.terminate()
        proc.wait(timeout=10)
