"""The image must use its own copy of the embedding model. Until 2026-12-30 the copy
sat in root's cache, where appuser never looked, so every fresh start downloaded it."""

import re

from src.rag import embeddings
from src.utils.config import EMBEDDING_MODEL, EMBEDDING_REVISION


def test_the_model_is_loaded_at_one_exact_revision(monkeypatch):
    calls = []
    monkeypatch.setattr(embeddings, "SentenceTransformer", lambda *a, **k: calls.append((a, k)))
    embeddings.LocalEmbeddings()
    assert calls == [((EMBEDDING_MODEL,), {"revision": EMBEDDING_REVISION})]
    assert re.fullmatch(r"[0-9a-f]{40}", EMBEDDING_REVISION), "a branch name can move"


def test_the_image_checks_its_own_copy_as_appuser_and_offline():
    """The build itself is the real check; this keeps its steps in the order that makes
    it one: shared folder, download, offline, switch user, load."""
    dockerfile = open("Dockerfile").read()
    steps = [
        "ENV HF_HOME=/opt/huggingface",
        "LocalEmbeddings()",
        "ENV HF_HUB_OFFLINE=1",
        "USER appuser",
        "get_embeddings().embed_query(",
        "CMD ",
    ]
    positions = [dockerfile.find(step) for step in steps]
    assert -1 not in positions and positions == sorted(positions), dict(zip(steps, positions))
