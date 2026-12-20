"""Do the three levels really differ? Generates a plan for the same resume + JD at each level and measures
what a candidate would feel: number of questions, rounds, follow-up budget, timer, KB difficulty mix, question
length, share of 'why / trade-off / design / prove' questions, resume-claim challenges and JD-gap probes.

    python -m evals.run_level_separation
"""
import json
import re

from evals.common import ROOT, save, table

HARD_CUES = re.compile(r"\b(why|trade-?offs?|compare|design|scale|prove|measured|baseline|what would you change|"
                       r"how would you|fail|production|edge case)\b", re.I)


def main():
    from app.levels import get_level_cfg
    from app.planner import generate_plan
    from app.rag import kb
    from app.rag.session_docs import SessionRAG
    from app.schemas import JDData, ResumeData

    raw = json.loads((ROOT / "data/test_resumes/sample_data_scientist.json").read_text(encoding="utf-8"))
    resume, jd = ResumeData(**raw["resume"]), JDData(**raw["jd"])
    srag = SessionRAG(resume, jd)
    rows, res = [], {}
    for lv in ("beginner", "medium", "real"):
        cfg = get_level_cfg(lv)
        plan = generate_plan(resume, jd, lv, quick=False, role="Data Scientist", srag=srag)
        qs = plan.questions
        diffs = [kb.entry(q.kb_id)["difficulty"] for q in qs if q.kb_id and kb.entry(q.kb_id)]
        words = [len(q.question.split()) for q in qs]
        hard = sum(bool(HARD_CUES.search(q.question)) for q in qs)
        res[lv] = {
            "questions": len(qs), "rounds": [q.round for q in qs], "followups_per_answer": cfg.get("max_followups"),
            "timer_s": cfg.get("answer_seconds") or None, "hints": cfg.get("allow_hints"),
            "kb_difficulties": diffs, "avg_question_words": round(sum(words) / len(words), 1) if words else 0,
            "probing_questions": hard, "claim_challenges": sum(q.round == "claim" for q in qs),
            "gap_probes": sum(q.round == "gap" for q in qs), "grounded_pct": plan.stats.get("grounded_pct"),
            "sample": [q.question for q in qs],
        }
        r = res[lv]
        rows.append([cfg["label"], r["questions"], r["followups_per_answer"], r["timer_s"] or "none",
                     "yes" if r["hints"] else "no", "/".join(sorted(set(diffs))) or "-", r["avg_question_words"],
                     f"{hard}/{len(qs)}", r["claim_challenges"], r["gap_probes"], r["grounded_pct"]])
    md = (table(["level", "questions", "follow-ups", "timer (s)", "hints", "KB difficulty", "avg words/question",
                 "probing (why/design/trade-off)", "claim challenges", "JD-gap probes", "grounded %"], rows)
          + "\n\nSample questions:\n" + "\n".join(f"- **{lv}**: {res[lv]['sample'][2] if len(res[lv]['sample']) > 2 else ''}"
                                                  for lv in res))
    save("level_separation", res, md)


if __name__ == "__main__":
    main()
