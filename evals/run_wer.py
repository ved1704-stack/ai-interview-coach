"""Speech-to-text accuracy on technical vocabulary (word error rate, jiwer).

Audio: if data/audio_samples/<n>.(wav|webm|mp3) + <n>.txt pairs exist (your own recordings), those are used.
Otherwise the 8 tech-heavy sentences in evals/datasets/wer_sentences.json are synthesized with edge-tts
(formatting-only differences such as hyphens are not counted; synthetic speech is cleaner than a real mic, so treat absolute WER as optimistic; the comparison between
configurations is the useful part).

Configurations: baseline Whisper / + glossary prompt / + glossary prompt + fuzzy term correction (production).

    python -m evals.run_wer
"""
import asyncio
import json
import re
import time

from evals.common import DATASETS, ROOT, save, table


def norm(s: str) -> str:
    s = s.lower().replace("-", "")                     # "re-ranker" == "reranker", "auto-scaled" == "autoscaled"
    s = re.sub(r"[^a-z0-9.' ]", " ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def load_samples():
    d = ROOT / "data" / "audio_samples"
    pairs = []
    for txt in sorted(d.glob("*.txt")):
        for ext in (".wav", ".webm", ".mp3", ".m4a"):
            a = txt.with_suffix(ext)
            if a.exists():
                pairs.append((a.name, a.read_bytes(), txt.read_text(encoding="utf-8").strip()))
                break
    if pairs:
        return pairs, "recorded"
    from app import voice
    out = []
    for i, ref in enumerate(json.loads((DATASETS / "wer_sentences.json").read_text(encoding="utf-8"))):
        audio = asyncio.run(voice._edge(ref, "en-US-AndrewMultilingualNeural", "+0%"))
        out.append((f"tts_{i}.mp3", audio, ref))
    return out, "synthetic (edge-tts)"


def _transcribe(voice, audio, fn, kw):
    """Whisper on the free tier allows 10 requests/minute: pace calls and retry once after a rate limit."""
    for attempt in range(3):
        try:
            r = voice.transcribe(audio, filename=fn, **kw)
            time.sleep(6.5)
            return r
        except Exception as e:
            if "429" not in str(e) or attempt == 2:
                raise
            time.sleep(30)


def main():
    import jiwer
    from app import voice
    samples, kind = load_samples()
    configs = {"baseline": dict(use_prompt=False, use_correction=False),
               "+ glossary prompt": dict(use_prompt=True, use_correction=False),
               "+ prompt + term correction": dict(use_prompt=True, use_correction=True)}
    res, rows = {}, []
    for name, kw in configs.items():
        refs, hyps, errs = [], [], []
        for fn, audio, ref in samples:
            r = _transcribe(voice, audio, fn, kw)
            refs.append(norm(ref))
            hyps.append(norm(r["text"]))
            if norm(ref) != norm(r["text"]):
                errs.append({"ref": ref, "hyp": r["text"]})
        wer = jiwer.wer(refs, hyps)
        res[name] = {"wer": round(wer, 4), "errors": errs}
        rows.append([name, f"{wer:.1%}", len(errs)])
    md = (f"{len(samples)} {kind} clips of tech-heavy sentences.\n\n"
          + table(["configuration", "WER", "clips with any error"], rows))
    save("wer", {"audio": kind, "n": len(samples), "results": res}, md)


if __name__ == "__main__":
    main()
