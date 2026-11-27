# How IT runs the app on Outcrop. Test it locally with:
#   docker build -t earthquake-record-selection . && docker run -p 8000:8000 earthquake-record-selection
FROM python:3.15-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev

# Ground-motion databases (uploaded or imported) and their processed-spectra cache.
# Mount persistent storage here so they survive restarts.
ENV RECORD_DATA_DIR=/data
RUN mkdir -p /data && chown nobody /data
VOLUME /data

USER nobody
EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "earthquake_record_selection.api:app", "--host", "0.0.0.0", "--port", "8000"]
