"""Scoring consistency: score the same answers N times (temperature 0) and report the spread.
A scorer you can trust should give the same grade for the same answer.

    python -m evals.run_consistency [--n 3]
"""
import json
import statistics
import sys

from evals.common import DATASETS, save, table


def main(n: int):
    from app.interview_schemas import PlannedQuestion
    from app.levels import get_level_cfg
    from app.rag import kb
    from app.scorer import score_exchange

    gold = json.loads((DATASETS / "gold_scores.json").read_text(encoding="utf-8"))["items"]
    picks = [gold[0], gold[1], gold[4], gold[9]]          # strong / medium / medium / medium answers
    cfg = get_level_cfg("medium")
    rows, res = [], []
    for it in picks:
        e = kb.entry(it["kb_id"]) or {}
        q = PlannedQuestion(question=it["question"], kb_id=it["kb_id"], expected_key_points=e.get("key_points", []),
                            reference=e.get("notes", ""), topic=e.get("topic", ""))
        ex = [{"speaker": "interviewer", "text": it["question"]}, {"speaker": "candidate", "text": it["answer"]}]
        s = [score_exchange(q, ex, cfg)["overall_5"] for _ in range(n)]
        sd = statistics.pstdev([x for x in s if x is not None]) if all(x is not None for x in s) else None
        res.append({"question": it["question"], "gold": it["gold"], "scores": s, "stdev": sd})
        rows.append([it["question"][:55] + "...", it["gold"], ", ".join(str(x) for x in s),
                     f"{sd:.2f}" if sd is not None else "n/a", round(max(s) - min(s), 2)])
    sds = [r["stdev"] for r in res if r["stdev"] is not None]
    md = (table(["question", "gold", f"{n} runs (overall 1-5)", "std dev", "range"], rows)
          + f"\n\nMean std dev: {statistics.mean(sds):.3f} on a 1-5 scale.")
    save("consistency", {"runs": n, "items": res, "mean_stdev": statistics.mean(sds) if sds else None}, md)


if __name__ == "__main__":
    main(int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 3)
