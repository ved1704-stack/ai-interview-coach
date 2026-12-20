"""Level policy lives here (not buried in prompts) so behavior can be tuned and evaluated without touching logic.

The three levels differ on every axis a real candidate would notice:
  what is asked (KB difficulty, round mix), how it is asked (persona, tone, question style, speaking rate),
  how the interviewer reacts (hints, follow-up depth, pushback, claim challenges, gap probing),
  time pressure (answer timer) and how strictly the answer is scored."""
from typing import Any, Dict

ROUND_DESCRIPTIONS = {
    "intro": "warm-up: background and motivation for this specific role",
    "fundamentals": "core concept definitions of a skill the candidate lists or the job needs, plain language",
    "project": "basic what/why/how questions about ONE named project from the resume",
    "resume": "deep-dive on a specific resume project or experience: decisions, reasons, own contribution, results",
    "claim": "challenge a specific resume claim or metric: how it was measured, baseline, what exactly the candidate did",
    "technical": "applied technical question on a JD-required skill that the candidate also claims (why / how / tradeoffs)",
    "gap": "a JD requirement NOT evidenced on the resume: probe how the candidate would approach or learn it",
    "scenario": "realistic problem-solving or system-design scenario drawn from the job responsibilities",
    "behavioral": "behavioral question answerable with STAR (teamwork, conflict, failure, ownership)",
    "closing": "closing question: weakness being worked on, or growth plans",
}

LEVELS: Dict[str, Dict[str, Any]] = {
    "beginner": {
        "label": "Beginner",
        "tagline": "Warm-up coach",
        "persona": {"name": "Maya", "title": "Friendly interview coach"},
        "rounds": [("intro", 1), ("fundamentals", 2), ("project", 1), ("behavioral", 1)],
        "kb_difficulties": ["beginner"],
        "max_followups": 1,
        "allow_hints": True,
        "go_deeper": False,
        "challenge_claims": False,
        "probe_gaps": False,
        "coverage_threshold": 0.5,
        "max_topic_seconds": 300,
        "answer_seconds": 0,                       # 0 = no timer
        "timer_enforced": False,
        "silence_ms": 2600,                        # pause length that ends a spoken answer
        "speech_rate": "-6%",
        "difficulty": "entry level: definitions and fundamentals, one concept at a time, everyday language",
        "question_style": "short (max 22 words), one concept, no jargon stacking, no trick questions",
        "tone": "warm, friendly and encouraging; reassure when the candidate is nervous",
        "acknowledge": "warm",
        "scoring_bar": "entry-level bar: a correct, clear basic explanation earns a 4; depth is a bonus, not required",
        "greeting": ("Hi, I'm Maya. Thanks for joining! This is a relaxed practice round, so take your time, "
                     "and if you get stuck I'll give you a hint. "),
    },
    "medium": {
        "label": "Medium",
        "tagline": "Professional screen",
        "persona": {"name": "Arjun", "title": "Senior engineer, technical screen"},
        "rounds": [("intro", 1), ("resume", 2), ("technical", 2), ("behavioral", 1)],
        "kb_difficulties": ["beginner", "medium"],
        "max_followups": 1,
        "allow_hints": False,
        "go_deeper": True,
        "challenge_claims": False,
        "probe_gaps": False,
        "coverage_threshold": 0.6,
        "max_topic_seconds": 240,
        "answer_seconds": 180,
        "timer_enforced": False,
        "silence_ms": 2200,
        "speech_rate": "+0%",
        "difficulty": "applied: why and how questions, trade-offs, reasoning behind the candidate's choices",
        "question_style": "max 35 words, 1-2 sentences, asks why/how or compares two options, tied to the candidate's work",
        "tone": "professional and neutral",
        "acknowledge": "neutral",
        "scoring_bar": "industry screen bar: needs correct reasoning and at least one concrete example for a 4",
        "greeting": ("Hello, I'm Arjun, I'll be running your technical screen today. We'll go through your "
                     "background, your projects and some technical questions. "),
    },
    "real": {
        "label": "Real",
        "tagline": "Panel-grade bar raiser",
        "persona": {"name": "Rhea", "title": "Hiring manager, final round"},
        "rounds": [("intro", 1), ("claim", 1), ("resume", 1), ("technical", 2), ("gap", 1), ("scenario", 1),
                   ("behavioral", 1)],
        "kb_difficulties": ["medium", "hard"],
        "max_followups": 2,
        "allow_hints": False,
        "go_deeper": True,
        "challenge_claims": True,
        "probe_gaps": True,
        "coverage_threshold": 0.75,
        "max_topic_seconds": 200,
        "answer_seconds": 120,
        "timer_enforced": True,
        "silence_ms": 1900,
        "speech_rate": "+6%",
        "difficulty": "hard: challenge claims, demand numbers and baselines, edge cases, failure modes, system-level trade-offs",
        "question_style": "max 40 words, direct and spoken, scenario-heavy, cites the candidate's own resume or the JD; ONE question, not a list of sub-questions",
        "tone": "strict, direct and concise; no small talk; push back politely on vague answers",
        "acknowledge": "terse",
        "scoring_bar": "hiring bar: a 4 needs precise reasoning, trade-offs and numbers; generic answers cap at 2",
        "greeting": ("Hi, I'm Rhea, hiring manager. We have a full agenda, so I'll keep this tight and I'll push "
                     "for specifics. You have about two minutes per answer. "),
    },
}

QUICK_ROUNDS = {
    "beginner": [("intro", 1), ("fundamentals", 1), ("behavioral", 1)],
    "medium": [("resume", 1), ("technical", 1), ("behavioral", 1)],
    "real": [("claim", 1), ("technical", 1), ("scenario", 1)],
}

ACKS = {
    "warm": {"strong": ["Nice, that's a clear explanation.", "Good, that's right.", "Great, thanks for that."],
             "ok": ["Okay, thanks.", "Alright, good start.", "Thanks, that helps."],
             "weak": ["No worries.", "Okay, thanks for trying that.", "That's alright."]},
    "neutral": {"strong": ["Good.", "Okay, that's clear.", "Thanks, that's helpful."],
                "ok": ["Okay.", "Alright.", "Thanks."],
                "weak": ["Okay.", "Alright, let's move on.", "Noted."]},
    "terse": {"strong": ["Okay.", "Fine.", "Noted."], "ok": ["Okay.", "Noted.", "Right."],
              "weak": ["Noted.", "Okay, moving on.", "Right."]},
}


def get_level_cfg(level: str, quick: bool = False) -> Dict[str, Any]:
    if level not in LEVELS:
        raise ValueError(f"Unknown level: {level}")
    cfg = dict(LEVELS[level])
    cfg["level"] = level
    if quick:
        cfg["rounds"] = QUICK_ROUNDS[level]
    cfg["num_questions"] = sum(n for _, n in cfg["rounds"])
    return cfg


def public_levels() -> Dict[str, Dict[str, Any]]:
    """What the setup page shows so the candidate understands the difference before choosing."""
    out = {}
    for k, c in LEVELS.items():
        out[k] = {
            "label": c["label"], "tagline": c["tagline"], "persona": c["persona"],
            "questions": sum(n for _, n in c["rounds"]), "max_followups": c["max_followups"],
            "hints": c["allow_hints"], "answer_seconds": c["answer_seconds"], "timer_enforced": c["timer_enforced"],
            "challenge_claims": c["challenge_claims"], "probe_gaps": c["probe_gaps"],
            "rounds": [r for r, _ in c["rounds"]], "difficulty": c["difficulty"], "tone": c["tone"],
        }
    return out
