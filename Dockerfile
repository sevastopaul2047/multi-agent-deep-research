# Pinned multi-platform base manifests. No research credentials are used at build time.
FROM node:22.24.0-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS node
FROM node AS frontend
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM node AS mcp
WORKDIR /opt/mcp
COPY deploy/mcp/package*.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund

FROM python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e AS python
FROM python AS dependencies
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.12.23 && \
    uv sync --locked --no-install-project --no-dev --no-cache --no-python-downloads

FROM python AS service
WORKDIR /app
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && \
    ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx && \
    node --version && npm --version && npx --version && \
    useradd --create-home --uid 10001 researcher && \
    mkdir /app/runs && chown researcher /app/runs
COPY --from=mcp /opt/mcp/node_modules /opt/mcp/node_modules
COPY --from=dependencies /app/.venv /app/.venv
COPY backend/ ./backend/
COPY research/ ./research/
COPY --from=frontend /frontend/dist ./frontend/dist
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 PORT=8000 FIRECRAWL_MCP_BIN=/opt/mcp/node_modules/.bin/firecrawl-mcp
USER researcher
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/health', timeout=3).read()"
CMD ["python", "-m", "backend"]
