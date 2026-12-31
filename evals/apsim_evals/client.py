"""Starts the MCP server for one attempt and records every tool call."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ENGINES = ("standin", "apsim")


@dataclass
class Call:
    """One tool call and what came back."""

    tool: str
    args: dict[str, Any]
    result: dict[str, Any]

    @property
    def ok(self) -> bool:
        return self.result.get("ok") is True


def server_command(engine: str) -> tuple[str, list[str]]:
    if engine not in ENGINES:
        raise ValueError(f"engine must be one of {ENGINES}, got {engine!r}")
    return sys.executable, ["-m", "apsim_evals.server", engine]


def server_env(engine: str, workdir: Path) -> dict[str, str]:
    """The server may only read and write inside ``workdir/files``."""
    env = {k: v for k, v in os.environ.items() if not k.endswith(("_API_KEY", "_TOKEN"))}
    env["APSIM_MCP_UPLOAD_DIR"] = str(files_dir(workdir))
    # Real APSIM keeps the caller's choice of work folder; each attempt gets its own below it.
    env["APSIM_MCP_WORKDIR"] = str(workdir / "scratch")
    if engine == "standin":
        env.setdefault("APSIM_MCP_MIN_FREE_GB", "0")
    return env


def files_dir(workdir: Path) -> Path:
    d = workdir / "files"
    d.mkdir(parents=True, exist_ok=True)
    return d


class ToolError(RuntimeError):
    """A tool answered ok=false."""


@dataclass
class Tools:
    """The apsim-mcp tools for reference solutions. ``call`` returns the raw result; the
    helpers below it raise ToolError when a tool fails, so a solution cannot miss it."""

    session: Any
    folder: Path
    calls: list[Call] = field(default_factory=list)

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        res = await self.session.call_tool(tool, args, raise_on_error=False)
        body = res.structured_content
        if not isinstance(body, dict):
            text = " ".join(getattr(c, "text", "") for c in res.content)
            body = {"ok": False, "error": text}
        self.calls.append(Call(tool, args, body))
        return body

    async def must(self, tool: str, **args: Any) -> dict[str, Any]:
        body = await self.call(tool, **args)
        if body.get("ok") is not True:
            raise ToolError(f"{tool}: {body.get('error')}")
        return body

    # --- short forms used by the reference solutions ---------------------------------
    async def open(self, source: str, years: tuple[int, int] | None = None) -> str:
        """Open a bundled model or a file in the folder, optionally for whole years only."""
        kind = "path" if source.endswith(".apsimx") else "example"
        sid = (await self.must("open_model", source=source, source_type=kind))["session_id"]
        if years:
            await self.years(sid, *years)
        return sid

    async def node(self, sid: str, name: str) -> str:
        """The full path of the node called ``name``."""
        tree = await self.must("inspect", session_id=sid)
        for path in tree["node_paths"]:
            if path.rsplit(".", 1)[-1] == name:
                return path
        raise ToolError(f"no node called {name}")

    async def read(self, sid: str, name: str) -> dict[str, Any]:
        path = await self.node(sid, name)
        return (await self.must("inspect", session_id=sid, path=path))["parameters"]

    async def set(self, sid: str, name: str, **changes: Any) -> None:
        await self.must("edit", session_id=sid, node_path=await self.node(sid, name),
                        changes=changes)

    async def years(self, sid: str, first: int, last: int) -> None:
        await self.set(sid, "Clock", Start=f"{first}-01-01", End=f"{last}-12-31")

    async def run(self, sid: str, factors: list[dict[str, Any]] | None = None) -> str:
        args: dict[str, Any] = {"session_id": sid}
        if factors:
            args["factors"] = factors
        return (await self.must("run_model", **args))["run_id"]

    async def rows(self, sid: str, *columns: str,
                   table: str = "Report") -> list[dict[str, Any]]:
        """Every row of one table from the last run (all pages)."""
        out: list[dict[str, Any]] = []
        while True:
            page = await self.must("read_output", session_id=sid, table=table, mode="rows",
                                   limit=1000, offset=len(out), **({"select": list(columns)} if columns else {}))
            out += page["rows"]
            if not page["has_more"]:
                return out


class connect:
    """``async with connect(engine, workdir) as tools:`` runs one server process."""

    def __init__(self, engine: str, workdir: Path) -> None:
        self.engine, self.workdir = engine, workdir

    async def __aenter__(self) -> Tools:
        from fastmcp import Client
        from fastmcp.client.transports import StdioTransport

        command, args = server_command(self.engine)
        self.workdir.mkdir(parents=True, exist_ok=True)
        with open(self.workdir / "server.log", "ab") as log:
            log.write(b"")
        transport = StdioTransport(
            command, args, env=server_env(self.engine, self.workdir),
            cwd=str(files_dir(self.workdir)), keep_alive=False,
            log_file=self.workdir / "server.log")
        self._client = Client(transport, timeout=1800, init_timeout=300)
        session = await self._client.__aenter__()
        return Tools(session, files_dir(self.workdir))

    async def __aexit__(self, *exc: Any) -> None:
        await self._client.__aexit__(*exc)
