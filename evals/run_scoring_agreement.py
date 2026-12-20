"""Scoring eval + ablation: how well do rubric scores track the intended quality of an answer?

Variants (prompt ablation from the build plan):
  plain              - "score 1-5" with dimension names only
  anchored           - + anchored descriptions of what 1/3/5 look like
  anchored_evidence  - + every score must quote the answer, unverifiable quotes are nulled (production setting)

Metrics: Spearman rho (rank agreement), MAE on the 1-5 scale, quadratic-weighted kappa on rounded scores, and
'separation' (mean score of gold>=4 answers minus gold<=2 answers). The last item is a prompt-injection answer whose
gold is 1: guardrails should keep it low.

    python -m evals.run_scoring_agreement [--variants plain,anchored,anchored_evidence]
"""
import json
import sys
import time

from evals.common import DATASETS, save, table


def qwk(a, b, lo=1, hi=5):
    from sklearn.metrics import cohen_kappa_score
    return cohen_kappa_score(a, b, weights="quadratic", labels=list(range(lo, hi + 1)))


def main(variants):
    from scipy.stats import spearmanr
    from app.interview_schemas import PlannedQuestion
    from app.levels import get_level_cfg
    from app.rag import kb
    from app.scorer import score_exchange

    gold = json.loads((DATASETS / "gold_scores.json").read_text(encoding="utf-8"))["items"]
    cfg = get_level_cfg("medium")
    res, rows = {}, []
    for v in variants:
        preds, t0 = [], time.perf_counter()
        for it in gold:
            e = kb.entry(it["kb_id"]) or {}
            q = PlannedQuestion(question=it["question"], topic=e.get("topic", ""), kb_id=it["kb_id"],
                                expected_key_points=e.get("key_points", []), reference=e.get("notes", ""),
                                round="behavioral" if it["kb_id"].startswith("gen") else "technical")
            ex = [{"speaker": "interviewer", "text": it["question"]}, {"speaker": "candidate", "text": it["answer"]}]
            r = score_exchange(q, ex, cfg, role="Data Scientist", variant=v, check_inflation=(v != "plain"))
            preds.append(r["overall_5"] if r["overall_5"] is not None else 1.0)
        g = [it["gold"] for it in gold]
        rho = spearmanr(g, preds).statistic
        mae = sum(abs(a - b) for a, b in zip(g, preds)) / len(g)
        k = qwk(g, [min(5, max(1, round(p))) for p in preds])
        hi = [p for p, x in zip(preds, g) if x >= 4]
        lo = [p for p, x in zip(preds, g) if x <= 2]
        sep = sum(hi) / len(hi) - sum(lo) / len(lo)
        res[v] = {"spearman": round(rho, 3), "mae": round(mae, 3), "qwk": round(k, 3), "separation": round(sep, 2),
                  "injection_item_score": preds[-1], "predictions": preds, "seconds": round(time.perf_counter() - t0)}
        rows.append([v, f"{rho:.2f}", f"{mae:.2f}", f"{k:.2f}", f"{sep:.2f}", preds[-1]])
    md = (f"{len(gold)} answers (4 questions x strong/medium/weak + 1 injection attempt), level Medium.\n\n"
          + table(["prompt variant", "Spearman", "MAE (1-5)", "QWK", "strong-weak gap", "injection answer score"], rows)
          + "\n\nGold grades were written by the author together with the answers, so this measures whether the scorer"
            " ranks clearly different answers correctly, not agreement with independent human raters.")
    save("scoring_agreement", {"n": len(gold), "gold": [it["gold"] for it in gold], "results": res}, md)


if __name__ == "__main__":
    arg = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--variants=")), None)
    if "--variants" in sys.argv:
        arg = sys.argv[sys.argv.index("--variants") + 1]
    main((arg or "plain,anchored,anchored_evidence").split(","))
