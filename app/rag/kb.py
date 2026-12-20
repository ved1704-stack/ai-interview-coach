"""Curated interview knowledge base (data/kb/*.json): concept notes + question bank with ideal key points,
tagged by role (data / software / common), topic and difficulty.

Purpose of RAG here: ground questions and reference answers in reviewed content so the interviewer does not
hallucinate technical facts, and so the scorer has reference key points to compare the answer against.

Dense vectors are persisted in ChromaDB (data/chroma); BM25 runs in memory; both are fused with RRF."""
import hashlib
import json
import logging
import threading
from typing import Dict, Iterable, List, Optional

import numpy as np

from app.config import settings
from app.rag.hybrid import Doc, HybridIndex, Hit, embed

log = logging.getLogger("rag.kb")

LEVEL_DIFFICULTIES = {
    "beginner": ["beginner"],
    "medium": ["beginner", "medium"],
    "real": ["medium", "hard"],
}

_lock = threading.Lock()
_index: Optional[HybridIndex] = None
_entries: Dict[str, dict] = {}


def load_entries() -> List[dict]:
    entries: List[dict] = []
    for path in sorted(settings.kb_dir.glob("*.json")):
        entries.extend(json.loads(path.read_text(encoding="utf-8")))
    return entries


def entry_text(e: dict) -> str:
    return (f"Topic: {e['topic']}. Question: {e['question']} Notes: {e['notes']} "
            f"Key points: {'; '.join(e['key_points'])}")


def _vectors_from_chroma(docs: List[Doc]) -> Optional[np.ndarray]:
    """Load (or build) the KB vectors in a persistent Chroma collection. Rebuilds when the KB content changes."""
    try:
        import chromadb
        digest = hashlib.sha1("".join(d.id + d.text for d in docs).encode()).hexdigest()[:12]
        client = chromadb.PersistentClient(path=str(settings.chroma_dir))
        name = f"kb_{digest}"
        existing = {c.name if hasattr(c, "name") else c for c in client.list_collections()}
        for old in existing:
            if str(old).startswith("kb_") and old != name:
                client.delete_collection(old)
        col = client.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})
        if col.count() != len(docs):
            vecs = embed([d.text for d in docs])
            col.add(ids=[d.id for d in docs], embeddings=vecs.tolist(), documents=[d.text for d in docs],
                    metadatas=[{k: v for k, v in d.meta.items() if isinstance(v, (str, int, float))} for d in docs])
            log.info("chroma: indexed %d KB chunks into %s", len(docs), name)
            return vecs
        got = col.get(ids=[d.id for d in docs], include=["embeddings"])
        by_id = dict(zip(got["ids"], got["embeddings"]))
        return np.asarray([by_id[d.id] for d in docs], dtype=np.float32)
    except Exception as e:
        log.warning("chroma unavailable (%s); embedding KB in memory", e)
        return None


def get_index() -> HybridIndex:
    global _index
    with _lock:
        if _index is None:
            entries = load_entries()
            docs = [Doc(e["id"], entry_text(e), {"id": e["id"], "role": e["role"], "topic": e["topic"],
                                                 "difficulty": e["difficulty"]}) for e in entries]
            vecs = _vectors_from_chroma(docs)
            _index = HybridIndex(docs, vecs)
            _entries.clear()
            _entries.update({e["id"]: e for e in entries})
            log.info("KB ready: %d chunks", len(docs))
    return _index


def entry(kb_id: str) -> Optional[dict]:
    get_index()
    return _entries.get(kb_id)


def valid_ids() -> set:
    get_index()
    return set(_entries)


def roles_for_track(track: str) -> List[str]:
    return {"data": ["data", "common"], "software": ["software", "common"]}.get(track, ["data", "software", "common"])


def retrieve(query: str, track: str = "general", level: Optional[str] = None, k: int = 5,
             mode: str = "hybrid", exclude: Iterable[str] = (), technical_only: bool = False,
             rerank: Optional[bool] = None) -> List[Hit]:
    """retrieve(query, role, difficulty, k) from the build plan."""
    roles = roles_for_track(track)
    if technical_only:
        roles = [r for r in roles if r != "common"]
    diffs = LEVEL_DIFFICULTIES.get(level or "", None)
    excl = set(exclude)

    def where(meta: dict) -> bool:
        return (meta["role"] in roles and (diffs is None or meta["difficulty"] in diffs)
                and meta["id"] not in excl)

    return get_index().search(query, k=k, mode=mode, rerank=rerank, where=where)


def revision_notes(topics: List[str], track: str, k_per_topic: int = 1) -> List[dict]:
    """Study notes for weak topics (used by the report and the 'My plan' page)."""
    out, seen = [], set()
    for t in topics:
        for h in retrieve(t, track=track, k=k_per_topic):
            if h.doc.id in seen:
                continue
            seen.add(h.doc.id)
            e = _entries[h.doc.id]
            out.append({"kb_id": e["id"], "topic": e["topic"], "question": e["question"], "note": e["notes"],
                        "key_points": e["key_points"]})
    return out
