# Fixed by digest, like every package below; Dependabot proposes newer ones.
FROM python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d

# Security: run as non-root
RUN useradd -m -u 1000 appuser

WORKDIR /app

# Install system dependencies needed by chromadb and sentence-transformers
RUN apt-get update && apt-get install -y \
    curl \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy the lock first — Docker layer cache means this only
# re-runs when a dependency actually changes
COPY requirements.lock .

# The lock names every package, direct and indirect, at an exact version (CPU-only
# torch: the Space has no GPU). --no-deps installs nothing that is not in it, and
# pip check fails the build if something is missing or does not fit. Without this,
# a rebuild picks up new releases and an old version can stop building.
RUN pip install --no-cache-dir --no-deps -r requirements.lock && pip check

# Bake the embedding model into the image at build time
# Without this, the 80MB model downloads on every cold start
# adding 2-3 minutes to first request on HuggingFace
RUN python -c "\
from sentence_transformers import SentenceTransformer; \
SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2'); \
print('Embedding model cached')"

# Copy application code after dependencies
# This layer only rebuilds when source code changes
COPY . .

# Set PYTHONPATH so src.* imports resolve correctly
ENV PYTHONPATH=/app

# ChromaDB persistent storage — HuggingFace Spaces provides /data
# as a persistent volume (enable in Space settings)
ENV CHROMA_PERSIST_DIR=/data/chroma
ENV REPORTS_DIR=/data/reports

RUN mkdir -p /data/chroma /data/reports && chown -R appuser:appuser /app /data

USER appuser

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["bash", "start.sh"]