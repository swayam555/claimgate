FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
RUN uv sync --frozen --no-dev
COPY web/ web/
COPY samples/ samples/
RUN useradd -r -u 10001 claimgate
USER claimgate
ENV HOST=0.0.0.0 PORT=8061 PATH="/app/.venv/bin:$PATH"
EXPOSE 8061
HEALTHCHECK --interval=15s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8061/api/health',timeout=2)"
CMD ["claimgate"]
