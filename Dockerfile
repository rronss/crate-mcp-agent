# The MCP server only, served over streamable HTTP.
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt
COPY crate_mcp ./crate_mcp

# Not root: the server only makes HTTP calls and needs no rights on the machine.
RUN useradd --uid 10001 --create-home appuser
USER 10001

# Inside a container the server has to listen on every address. Who can reach it is decided by
# how the port is published: see compose.example.yml.
ENV CRATE_MCP_HOST=0.0.0.0 CRATE_MCP_PORT=8000
EXPOSE 8000
CMD ["python", "-m", "crate_mcp", "--http"]
