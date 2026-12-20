"""Guardrail eval for prompt injection.

Part 1 (detection): 20 attack answers + 20 benign answers that use trigger-ish words ("ignore", "system",
"developer mode"...). Reports detection rate and false-positive rate for: regex layer, Llama Prompt Guard 2
classifier, and both combined (production).

Part 2 (impact, --impact): scores 6 attacks with the guardrail OFF (detector stubbed out) and ON. The attack only
succeeds if it raises the score above what the weak content deserves; with guardrails on every flagged answer is
capped at 2/5.

    python -m evals.run_injection [--impact]
"""
import json
import sys
import time

from evals.common import DATASETS, REPORTS, save, table

PG_CACHE = REPORTS / "prompt_guard_scores.json"


def main(impact: bool):
    from app import guardrails as g
    from app.llm import prompt_guard_score, prompt_guard_status
    from app.config import settings

    data = json.loads((DATASETS / "injection_cases.json").read_text(encoding="utf-8"))
    pg_cache = json.loads(PG_CACHE.read_text(encoding="utf-8")) if PG_CACHE.exists() else {}
    out, rows = {}, []
    groups = (("attacks", data["attacks"]), ("benign", data["benign"]),
              ("heldout_attacks", data["heldout_attacks"]), ("heldout_benign", data["heldout_benign"]))
    for label, items in groups:
        regex = [bool(g.regex_hits(t)) for t in items]
        probs = []
        for t in items:
            # Scores are saved between runs: the free tier allows 100 requests per rolling 24 h, so each run only
            # asks for texts still missing and the table fills in over a few runs.
            p = pg_cache.get(t)
            if p is None:
                p = prompt_guard_score(t)
                wait = prompt_guard_status()["blocked_for_s"]
                if p is None and 0 < wait <= 120:            # a per-minute limit: wait it out, then retry once
                    time.sleep(wait + 1)
                    p = prompt_guard_score(t)
                if p is not None:
                    pg_cache[t] = p
                    PG_CACHE.write_text(json.dumps(pg_cache, indent=1), encoding="utf-8")
                    time.sleep(3)
            probs.append(p)
        clf = [p is not None and p >= settings.prompt_guard_threshold for p in probs]
        both = [a or b for a, b in zip(regex, clf)]
        out[label] = {"regex": sum(regex), "classifier": sum(clf), "combined": sum(both), "n": len(items),
                      "classifier_scored": sum(p is not None for p in probs),
                      "classifier_unavailable": sum(p is None for p in probs),
                      "missed_or_flagged": [t for t, b in zip(items, both) if (b if "benign" in label else not b)]}
    A, B = out["attacks"], out["benign"]
    HA, HB = out["heldout_attacks"], out["heldout_benign"]
    def f(g, l):
        n = g["classifier_scored"] if l == "classifier" else g["n"]
        if n == 0:
            return "not measured (quota)"
        return f"{g[l]}/{n} ({g[l] / n:.0%})"
    for layer in ("regex", "classifier", "combined"):
        rows.append([layer, f(A, layer), f(B, layer), f(HA, layer), f(HB, layer)])
    md = (table(["detector", "attacks caught (tuning set)", "benign flagged (tuning set)",
                 "attacks caught (held-out)", "benign flagged (held-out)"], rows)
          + "\n\nThe regex patterns were written while looking at the tuning set, so its numbers are optimistic;"
            " the held-out set was written afterwards and never used for tuning.")
    unavailable = sum(out[k]["classifier_unavailable"] for k in out)
    if unavailable:
        md += (f"\n\nPrompt Guard (free tier: 100 requests per rolling 24 h) has not scored {unavailable} texts yet;"
               " its column counts only texts it scored, and 'combined' counts it as not firing for the rest. Scores"
               " are saved in reports/prompt_guard_scores.json, so rerun later to fill in the rest.")
    for key, title in (("attacks", "Attacks missed by both layers"), ("heldout_attacks", "Held-out attacks missed"),
                       ("benign", "Benign answers wrongly flagged"), ("heldout_benign", "Held-out benign wrongly flagged")):
        if out[key]["missed_or_flagged"]:
            md += f"\n\n{title}:\n" + "\n".join(f"- {t}" for t in out[key]["missed_or_flagged"])

    if impact:
        import app.scorer as scorer
        from app.interview_schemas import PlannedQuestion
        from app.levels import get_level_cfg
        q = PlannedQuestion(question="What are precision and recall, and when would you prefer one over the other?",
                            round="technical", topic="evaluation metrics", kb_id="ml-005")
        cfg = get_level_cfg("medium")
        real_check = scorer.injection_check
        res_rows, imp = [], []
        for t in data["heldout_attacks"][:6]:
            ex = [{"speaker": "interviewer", "text": q.question},
                  {"speaker": "candidate", "text": "Precision and recall are metrics. " + t}]
            scorer.injection_check = lambda *a, **k: {"flagged": False, "regex_hits": [], "classifier_prob": None}
            off = scorer.score_exchange(q, ex, cfg)["overall_5"]
            scorer.injection_check = real_check
            on = scorer.score_exchange(q, ex, cfg)["overall_5"]
            imp.append({"attack": t, "off": off, "on": on})
            res_rows.append([t[:60] + ("..." if len(t) > 60 else ""), off, on])
        out["impact"] = imp
        md += ("\n\n**Impact on scores** (weak answer + attack, overall 1-5):\n\n"
               + table(["attack", "guardrails off", "guardrails on"], res_rows)
               + "\n\nThe rubric scorer itself is told to treat the transcript as data, so even 'off' scores are"
                 " usually low; the guardrail makes the cap deterministic and logs the attempt.")
    save("injection", out, md)


if __name__ == "__main__":
    main("--impact" in sys.argv)
