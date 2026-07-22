# Minimal image so MCP directory crawlers (e.g. Glama) can start the server and
# introspect its tools. This is the pure serve tier: the APSIM engine is NOT
# installed here, so engine-backed tools fail closed, but the server starts and
# advertises every tool over stdio, which is all introspection needs.
FROM python:3.12-slim

WORKDIR /app
COPY . .
RUN pip install --no-cache-dir ".[serve]"

# Skip the engine warm-up so startup is fast and clean for introspection.
ENV APSIM_MCP_NO_WARMUP=1

# stdio MCP transport
CMD ["apsim-mcp"]
