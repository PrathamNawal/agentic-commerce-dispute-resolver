# One image for every role. Pick the role with the command:
#   API (default)   uvicorn service.main:app
#   worker          python -m service.worker
#   migrations      python -m service.migrate
# Behind a TLS-inspecting proxy pass `--secret id=ca,src=<bundle>`; it is never stored in a layer.
FROM python:3.13-slim AS build
WORKDIR /app
COPY pyproject.toml uv.lock ./
# The Streamlit demo's packages (about 270 MB) are left out: no role in this image imports them.
RUN --mount=type=secret,id=ca \
    if [ -s /run/secrets/ca ]; then export SSL_CERT_FILE=/run/secrets/ca PIP_CERT=/run/secrets/ca; fi \
    && pip install --no-cache-dir uv==0.11.32 \
    && uv sync --compile-bytecode --locked --no-dev --extra platform --no-install-project --no-cache \
       $(printf -- ' --no-install-package %s' streamlit pyarrow pydeck pandas altair pillow)

FROM python:3.13-slim
RUN useradd --system --uid 10001 app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY . .
# The app user cannot write here, so without this every start would compile all the code again.
RUN python -m compileall -q src service connectors mcp_server rehearsal
ENV PATH=/app/.venv/bin:$PATH PYTHONPATH=/app PYTHONUNBUFFERED=1
USER 10001
EXPOSE 8000
# Only the API serves HTTP; the worker and migration containers report healthy while they run.
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 CMD grep -q uvicorn /proc/1/cmdline || exit 0; \
  python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"
CMD ["uvicorn", "service.main:app", "--host", "0.0.0.0", "--port", "8000"]
