"""Seed a DEMO user with 6 completed sessions so the dashboard can be shown before real pilot data exists.

Every seeded session has is_demo=1: it is labeled DEMO in the UI and excluded from every eval / reported metric.
Usage:  venv\\Scripts\\python scripts\\seed_demo.py      (login: demo / demo1234)"""
import json
import random
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bcrypt  # noqa: E402

from app import db  # noqa: E402
from app.scorer import DIM_LABELS, WEIGHTS  # noqa: E402

random.seed(7)
DIMS = ["technical_knowledge", "communication", "job_relevance", "structure", "depth", "delivery"]
TOPICS = ["sql", "overfitting", "a/b testing", "project deep dive", "evaluation metrics", "teamwork", "rag",
          "feature engineering"]
PLAN = [("beginner", 2.6), ("beginner", 3.3), ("medium", 3.0), ("medium", 3.5), ("medium", 4.0), ("real", 3.4)]


def make_report(sid, level, base, started, dur):
    dims = {d: round(min(5, max(1, base + random.uniform(-0.6, 0.6) + (0.3 if d == "communication" else 0)
                                  - (0.4 if d == "depth" else 0))), 2) for d in DIMS}
    tot = sum(dims[d] * w for d, w in WEIGHTS.items())
    o100 = round(tot / 5 * 100)
    questions = []
    for i, t in enumerate(random.sample(TOPICS, 5), start=1):
        qs = round(min(5, max(1, base + random.uniform(-0.8, 0.8))), 2)
        questions.append({"q_no": i, "round": "technical", "topic": t, "question": f"(demo) Question about {t}",
                          "source": "kb:demo", "overall_5": qs, "overall_100": round(qs / 5 * 100),
                          "dimensions": [{"dimension": d, "label": DIM_LABELS[d], "score": round(qs), "evidence_quote": "",
                                          "rationale": "Demo data."} for d in DIMS],
                          "strengths": [], "improvements": [], "missed_points": [], "exchange": [], "delivery": {}})
    fr = round(max(0.5, 7 - base * 1.2 + random.uniform(-0.5, 0.5)), 2)
    return {
        "session_id": sid, "level": level, "level_label": level.title(), "role": "Junior Data Scientist",
        "mode": "voice", "started_at": started, "duration_sec": dur, "resume_filename": "demo_resume.pdf",
        "jd_filename": "demo_jd.pdf", "jd_title": "Junior Data Scientist", "overall_5": round(tot, 2),
        "overall_100": o100, "readiness": "Improving", "dimension_averages": dims, "dimension_labels": DIM_LABELS,
        "weights": WEIGHTS, "weakest_dimensions": sorted(dims, key=dims.get)[:3],
        "delivery": {"avg_wpm": round(118 + base * 6 + random.uniform(-8, 8), 1), "filler_count": int(fr * 3),
                     "filler_rate": fr, "long_pauses": max(0, int(6 - base)), "hedging_count": max(0, int(5 - base)),
                     "confidence": round(50 + base * 9, 1), "pace_stability": 60, "total_words": 900},
        "summary": {"headline": "Demo session.", "score_reasoning": "Seeded demo data.",
                    "strengths": ["Clear communication of project goals"],
                    "weaknesses": ["Answers lack measurable results"],
                    "areas_to_improve": ["Quantify the impact of your projects with a baseline"],
                    "action_plan": ["Prepare two STAR stories with numbers"], "hiring_signal": "Lean hire"},
        "questions": questions, "weak_topics": [], "topic_scores": {}, "revision_notes": [], "comparison": None,
        "cost": {"cost_usd": 0.0, "prompt_tokens": 0, "completion_tokens": 0, "llm_calls": 0},
        "latency": {}, "guardrails": [], "disclaimer": "DEMO DATA. Not a real interview.",
    }, questions


def main():
    db.init_db()
    existing = db.get_user_by_username("demo")
    if existing:
        db.delete_user_data(existing["user_id"], delete_account=True)
    uid = "demo_" + uuid.uuid4().hex[:8]
    db.create_user(uid, "demo", "Demo Candidate", bcrypt.hashpw(b"demo1234", bcrypt.gensalt()).decode(), False)
    now = time.time()
    topic_scores = {}
    for i, (level, base) in enumerate(PLAN):
        sid = "demo" + uuid.uuid4().hex[:8]
        started = now - (len(PLAN) - i) * 86400 * 1.0
        dur = random.randint(900, 1600)
        rep, qs = make_report(sid, level, base, started, dur)
        db.create_session({"session_id": sid, "user_id": uid, "role": "Junior Data Scientist", "level": level,
                           "quick": 0, "mode": "voice", "started_at": started, "status": "completed",
                           "resume_filename": "demo_resume.pdf", "resume_version": "demo", "resume_json": "{}",
                           "jd_filename": "demo_jd.pdf", "jd_title": "Junior Data Scientist", "jd_json": None,
                           "plan_json": json.dumps({"stats": {"track": "data"}}), "targeted": 0, "is_demo": 1})
        db.update_session(sid, ended_at=started + dur, duration_sec=dur, overall_score=rep["overall_100"],
                          report_json=json.dumps(rep))
        for q in qs:
            topic_scores.setdefault(q["topic"], []).append(q["overall_5"])
    db.update_topic_stats(uid, topic_scores)
    print("Seeded demo user. Sign in with  demo / demo1234")


if __name__ == "__main__":
    main()
