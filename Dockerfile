# Fixed by digest, like every package below; Dependabot proposes newer ones.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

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

# Bake the embedding model into the image, at the revision fixed in config.py.
# HF_HOME is outside any home directory: this runs as root and the app as appuser,
# so root's default cache would never be found. Only the two files that name the
# model are copied first, so other source changes do not download it again.
ENV HF_HOME=/opt/huggingface
COPY src/utils/config.py src/utils/
COPY src/rag/embeddings.py src/rag/
RUN python -c "from src.rag.embeddings import LocalEmbeddings; LocalEmbeddings()"

# From here on the model comes from the image or not at all.
ENV HF_HUB_OFFLINE=1

# Copy application code after dependencies
# This layer only rebuilds when source code changes
COPY . .

# Set PYTHONPATH so src.* imports resolve correctly
ENV PYTHONPATH=/app

# ChromaDB persistent storage — HuggingFace Spaces provides /data
# as a persistent volume (enable in Space settings)
ENV CHROMA_PERSIST_DIR=/data/chroma_sections
ENV REPORTS_DIR=/data/reports

RUN mkdir -p /data/chroma_sections /data/reports && chown -R appuser:appuser /app /data

USER appuser

# Fails the build if appuser cannot load the baked model without downloading it.
RUN python -c "from src.rag.embeddings import get_embeddings; \
assert len(get_embeddings().embed_query('test')) == 384"

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["bash", "start.sh"]