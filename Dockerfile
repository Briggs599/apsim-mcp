# Image for MCP directories (Glama and others) that start the server to list its tools.
# It installs the server extra only, not the APSIM engine: the server starts over stdio and
# lists all 13 tools, but tools that run APSIM report that the engine is not installed.
# To run real simulations, install apsim-mcp next to an APSIM Next Gen install instead.

FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.14 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN uv venv /opt/venv \
 && VIRTUAL_ENV=/opt/venv uv pip install --no-cache ".[serve]"

FROM python:3.13-slim
LABEL org.opencontainers.image.title="apsim-mcp" \
      org.opencontainers.image.description="MCP server for the APSIM Next Gen crop simulator (server only, no engine)" \
      org.opencontainers.image.source="https://github.com/Briggs599/apsim-mcp" \
      org.opencontainers.image.licenses="Apache-2.0" \
      io.modelcontextprotocol.server.name="io.github.Briggs599/apsim-mcp"
COPY --from=build /opt/venv /opt/venv
RUN useradd --create-home --uid 10001 apsim
USER apsim
WORKDIR /home/apsim
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    APSIM_MCP_NO_WARMUP=1 \
    APSIM_MCP_WORKDIR=/home/apsim/runs

# MCP over stdio
CMD ["apsim-mcp"]
