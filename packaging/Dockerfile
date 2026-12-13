# Image for MCP directories that start the server to list its tools. Build it from the repo
# root:  docker build -f packaging/Dockerfile -t apsim-mcp .
# It has the Python package but not APSIM Next Gen or .NET: the server starts over stdio and
# lists all its tools, but tools that run APSIM report that the engine is not available.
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
 && VIRTUAL_ENV=/opt/venv uv pip install --no-cache .

FROM python:3.13-slim
LABEL org.opencontainers.image.title="apsim-mcp" \
      org.opencontainers.image.description="MCP server for the APSIM Next Gen crop simulator (no APSIM engine in the image)" \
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
