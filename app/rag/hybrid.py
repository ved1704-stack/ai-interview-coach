"""Generic hybrid retriever: BM25 (keyword) + dense embeddings (bge-small), fused with Reciprocal Rank Fusion,
optional metadata filtering and optional cross-encoder reranking.

Used twice: once for the curated knowledge base (kb.py) and once per interview for the candidate's resume + JD
(session_docs.py)."""
import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

import numpy as np
from rank_bm25 import BM25Okapi

from app.config import settings

log = logging.getLogger("rag")

_STOP = set("""a an the and or of to in on for with is are was were be been it this that as at by from how what why
when which who whom do does did you your i me my we our they their he she his her them can could would should will
about into than then so if not no yes but also more most very just over under using use used""".split())
_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.\-]*")

_model_lock = threading.Lock()
_embedder = None
_reranker = None


def tokenize(text: str) -> List[str]:
    return [t.strip(".-") for t in _TOKEN.findall((text or "").lower()) if t not in _STOP and len(t.strip(".-")) > 1]


def _engine() -> str:
    """Which runtime executes the embedding model. Same model and weights either way:
    - "torch":  sentence-transformers on PyTorch (local default; ~1-1.5 GB RAM)
    - "onnx":   fastembed on ONNX Runtime with the official BAAI ONNX export (~300 MB RAM, used on 512 MB hosts)
    - "auto":   torch if sentence-transformers is installed, else onnx.
    Measured on the KB + 40 eval queries: cosine 1.0000 between engines, identical top-5 for every query."""
    choice = settings.embed_engine
    if choice in ("torch", "onnx"):
        return choice
    try:
        import sentence_transformers  # noqa: F401
        return "torch"
    except ImportError:
        return "onnx"


class _OnnxEmbedder:
    """Minimal adapter so the ONNX runtime looks like SentenceTransformer.encode()."""

    def __init__(self, model_name: str):
        from fastembed import TextEmbedding
        from fastembed.common.model_description import ModelSource, PoolingType
        if model_name != "BAAI/bge-small-en-v1.5":
            raise ValueError(f"onnx engine is set up for BAAI/bge-small-en-v1.5, not {model_name}")
        # fastembed's built-in entry for this model is a quantized copy; register the official full-precision export
        name = "manthan/bge-small-en-v1.5-fp32"
        try:
            TextEmbedding.add_custom_model(model=name, pooling=PoolingType.CLS, normalization=True, dim=384,
                                           sources=ModelSource(hf="BAAI/bge-small-en-v1.5"),
                                           model_file="onnx/model.onnx")
        except ValueError:
            pass                                                 # already registered in this process
        self.model = TextEmbedding(name, cache_dir=str(settings.models_dir), threads=settings.embed_threads)

    def encode(self, texts, normalize_embeddings=True, batch_size=32, **_):
        vecs = np.asarray(list(self.model.embed(list(texts), batch_size=batch_size)), dtype=np.float32)
        if normalize_embeddings and len(vecs):
            vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
        return vecs


def get_embedder():
    global _embedder
    with _model_lock:
        if _embedder is None:
            engine = _engine()
            log.info("loading embedding model %s (engine: %s)", settings.embed_model, engine)
            if engine == "onnx":
                _embedder = _OnnxEmbedder(settings.embed_model)
            else:
                from sentence_transformers import SentenceTransformer
                _embedder = SentenceTransformer(settings.embed_model, device="cpu")
    return _embedder


def get_reranker():
    global _reranker
    with _model_lock:
        if _reranker is None:
            from sentence_transformers import CrossEncoder
            log.info("loading reranker %s", settings.reranker_model)
            _reranker = CrossEncoder(settings.reranker_model, device="cpu")
    return _reranker


def embed(texts: Sequence[str], query: bool = False) -> np.ndarray:
    # bge models recommend an instruction prefix for short queries.
    prefix = "Represent this sentence for searching relevant passages: " if query else ""
    vecs = get_embedder().encode([prefix + t for t in texts], normalize_embeddings=True, batch_size=32,
                                 show_progress_bar=False)
    return np.asarray(vecs, dtype=np.float32)


@dataclass
class Doc:
    id: str
    text: str
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Hit:
    doc: Doc
    score: float
    dense: Optional[float] = None
    ranks: Dict[str, int] = field(default_factory=dict)


def rrf(rankings: Dict[str, List[int]], k: int = 60) -> Dict[int, float]:
    """Reciprocal Rank Fusion: score(d) = sum over rankers of 1 / (k + rank)."""
    fused: Dict[int, float] = {}
    for ranking in rankings.values():
        for rank, idx in enumerate(ranking):
            fused[idx] = fused.get(idx, 0.0) + 1.0 / (k + rank + 1)
    return fused


class HybridIndex:
    """In-memory hybrid index. `dense_search` can be overridden (kb.py plugs Chroma in)."""

    def __init__(self, docs: List[Doc], vectors: Optional[np.ndarray] = None):
        self.docs = docs
        self.bm25 = BM25Okapi([tokenize(d.text) or ["_"] for d in docs]) if docs else None
        self.vectors = vectors if vectors is not None else (embed([d.text for d in docs]) if docs else None)

    # ---- individual rankers (return doc indices, best first) ----
    def bm25_rank(self, query: str, allowed: Optional[np.ndarray], n: int) -> List[int]:
        if not self.docs:
            return []
        scores = np.asarray(self.bm25.get_scores(tokenize(query)), dtype=np.float32)
        if allowed is not None:
            scores = np.where(allowed, scores, -1e9)
        order = np.argsort(-scores)[:n]
        return [int(i) for i in order if scores[i] > 0]

    def dense_rank(self, qvec: np.ndarray, allowed: Optional[np.ndarray], n: int) -> List[int]:
        if self.vectors is None or not len(self.docs):
            return []
        sims = self.vectors @ qvec
        if allowed is not None:
            sims = np.where(allowed, sims, -1e9)
        return [int(i) for i in np.argsort(-sims)[:n] if sims[i] > -1e8]

    def _allowed(self, where: Optional[Callable[[Dict[str, Any]], bool]]) -> Optional[np.ndarray]:
        if where is None:
            return None
        return np.array([bool(where(d.meta)) for d in self.docs])

    def search(self, query: str, k: int = 5, mode: str = "hybrid",
               where: Optional[Callable[[Dict[str, Any]], bool]] = None, rerank: Optional[bool] = None,
               qvec: Optional[np.ndarray] = None) -> List[Hit]:
        """mode: 'hybrid' | 'dense' | 'bm25'. rerank defaults to settings.use_reranker."""
        if not self.docs or not query.strip():
            return []
        allowed = self._allowed(where)
        pool = max(k * 4, 20)
        if qvec is None and mode in ("hybrid", "dense"):
            qvec = embed([query], query=True)[0]
        rankings: Dict[str, List[int]] = {}
        if mode in ("hybrid", "dense"):
            rankings["dense"] = self.dense_rank(qvec, allowed, pool)
        if mode in ("hybrid", "bm25"):
            rankings["bm25"] = self.bm25_rank(query, allowed, pool)
        fused = rrf(rankings)
        order = sorted(fused, key=lambda i: -fused[i])
        hits = []
        for i in order[:pool]:
            dense = float(self.vectors[i] @ qvec) if (qvec is not None and self.vectors is not None) else None
            ranks = {name: r.index(i) + 1 for name, r in rankings.items() if i in r}
            hits.append(Hit(self.docs[i], fused[i], dense, ranks))
        if (settings.use_reranker if rerank is None else rerank) and hits:
            try:
                scores = get_reranker().predict([(query, h.doc.text) for h in hits])
                for h, s in zip(hits, scores):
                    h.score = float(s)
                hits.sort(key=lambda h: -h.score)
            except Exception as e:
                log.warning("reranker unavailable, using fused ranking: %s", e)
        return hits[:k]
