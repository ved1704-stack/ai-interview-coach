"""Retrieval eval: Recall@5 and MRR for BM25 vs dense vs hybrid (RRF) vs hybrid + cross-encoder reranker,
on 40 hand-written paraphrased queries labeled with the KB entries that should come back.

    python -m evals.run_retrieval            (add --no-rerank to skip downloading the reranker)
"""
import json
import sys
import time

from evals.common import DATASETS, save, table


def main(use_rerank: bool = True):
    from app.rag import kb
    kb.get_index()
    kb.retrieve("warm up", k=1)                          # load the embedder before timing
    if use_rerank:
        try:
            from app.rag.hybrid import get_reranker
            get_reranker()
        except Exception as e:                           # model missing / offline: skip the row, don't fake it
            print("reranker unavailable, skipping:", str(e)[:120])
            use_rerank = False
    data = json.loads((DATASETS / "retrieval_queries.json").read_text(encoding="utf-8"))
    configs = [("bm25", "bm25", False), ("dense", "dense", False), ("hybrid", "hybrid", False)]
    if use_rerank:
        configs.append(("hybrid+rerank", "hybrid", True))
    rows, res = [], {}
    for name, mode, rr in configs:
        recall, mrr, misses, t0 = 0.0, 0.0, [], time.perf_counter()
        for item in data:
            hits = kb.retrieve(item["q"], track=item["track"], k=5, mode=mode, rerank=rr)
            ids = [h.doc.id for h in hits]
            rel = set(item["relevant"])
            recall += len(rel & set(ids)) / len(rel)
            first = next((i for i, x in enumerate(ids) if x in rel), None)
            mrr += 1 / (first + 1) if first is not None else 0
            if first is None:
                misses.append(item["q"])
        n = len(data)
        ms = (time.perf_counter() - t0) / n * 1000
        res[name] = {"recall@5": round(recall / n, 3), "mrr": round(mrr / n, 3), "ms_per_query": round(ms, 1),
                     "misses": misses}
        rows.append([name, f"{recall / n:.3f}", f"{mrr / n:.3f}", f"{ms:.0f}", len(misses)])
    md = (f"{len(data)} labeled queries over {len(kb.load_entries())} KB entries, k=5, filtered by track.\n\n"
          + table(["retriever", "Recall@5", "MRR", "ms/query", "queries with no hit"], rows))
    save("retrieval", {"n_queries": len(data), "results": res}, md)


if __name__ == "__main__":
    main(use_rerank="--no-rerank" not in sys.argv)
