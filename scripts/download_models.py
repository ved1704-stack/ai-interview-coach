"""Download the embedding model ahead of time (run at build time on the server, so the first interview
doesn't wait for a download).   python -m scripts.download_models"""
import time

from app.rag.hybrid import _engine, embed

if __name__ == "__main__":
    t0 = time.time()
    vec = embed(["warm-up sentence"])
    print(f"embedding model ready (engine: {_engine()}, dim {vec.shape[1]}) in {time.time() - t0:.1f}s")
