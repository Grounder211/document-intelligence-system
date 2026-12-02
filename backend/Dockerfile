# Build context is the repository root (so migrations/ can be copied in):  docker build -f backend/Dockerfile .
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY backend/requirements.txt .
RUN pip install -r requirements.txt

# Bake the local embedding model into the image so the container works offline and starts fast.
ENV DOCINT_MODEL_CACHE_DIR=/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/models')"

COPY backend/app ./app
COPY backend/scripts ./scripts
COPY migrations /migrations

RUN useradd --system --uid 10001 --home /app appuser && mkdir /data && chown -R appuser /data /models
USER appuser
ENV DOCINT_DATA_DIR=/data
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status==200 else 1)"
# Apply pending migrations (idempotent, checksummed), then serve.
CMD ["sh", "-c", "python scripts/migrate.py && exec uvicorn app.main:app_factory --factory --host 0.0.0.0 --port 8000 --proxy-headers --no-access-log"]
