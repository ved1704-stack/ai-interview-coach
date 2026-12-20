"""Pydantic models for the interview engine (planning, analysis, scoring, API request/response)."""
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from app.schemas import JDData, ResumeData

LevelName = Literal["beginner", "medium", "real"]
Verdict = Literal["correct", "partial", "incorrect", "missing"]


class PlannedQuestion(BaseModel):
    id: int = 0
    round: str = ""
    topic: str = ""
    question: str
    source: str = ""            # grounding: resume:project:X | resume:skill:X | resume:experience:X | jd:skill:X |
                                # jd:responsibility:X | kb:<chunk_id> | general:<topic>
    difficulty: str = ""
    expected_key_points: List[str] = Field(default_factory=list)
    kb_id: str = ""             # KB chunk whose notes are the scorer's reference answer
    reference: str = ""         # reference notes (from KB or resume evidence)


class PlanLLM(BaseModel):
    questions: List[PlannedQuestion] = Field(default_factory=list)


class InterviewPlan(BaseModel):
    questions: List[PlannedQuestion]
    stats: Dict[str, Any] = Field(default_factory=dict)
    alignment: Dict[str, Any] = Field(default_factory=dict)


class PointVerdict(BaseModel):
    point: str
    verdict: Verdict
    evidence: str = ""


class Analysis(BaseModel):
    verdicts: List[PointVerdict] = Field(default_factory=list)
    incorrect_statements: List[str] = Field(default_factory=list)
    vague_claims: List[str] = Field(default_factory=list)
    depth: Literal["basic", "adequate", "deep"] = "adequate"
    off_topic: bool = False
    said_dont_know: bool = False
    needs_clarification: bool = False
    struggling: bool = False
    interesting_hook: str = ""
    summary: str = ""
    failed: bool = Field(default=False, description="Always false. Set by the system if analysis fails.")


class FollowUpText(BaseModel):
    text: str


# ------------------------------------------------------------------ scoring
class DimensionScore(BaseModel):
    dimension: str
    score: Optional[int] = Field(default=None, description="1-5, or null when there is no evidence")
    evidence_quote: str = ""
    rationale: str = ""


class ScoreLLM(BaseModel):
    dimensions: List[DimensionScore] = Field(default_factory=list)
    strengths: List[str] = Field(default_factory=list)
    improvements: List[str] = Field(default_factory=list)
    missed_points: List[str] = Field(default_factory=list)
    better_answer_outline: str = ""
    verdict: str = ""


class SessionSummaryLLM(BaseModel):
    headline: str = ""
    score_reasoning: str = ""
    strengths: List[str] = Field(default_factory=list)
    weaknesses: List[str] = Field(default_factory=list)
    areas_to_improve: List[str] = Field(default_factory=list)
    action_plan: List[str] = Field(default_factory=list)
    hiring_signal: str = ""


# ------------------------------------------------------------------ API
class StartRequest(BaseModel):
    resume: ResumeData
    jd: Optional[JDData] = None
    resume_token: str = ""      # id of the uploaded resume (raw text kept server-side for this session's RAG)
    resume_filename: str = ""
    jd_filename: str = ""
    role: str = ""
    level: LevelName = "beginner"
    quick: bool = False
    mode: Literal["voice", "text"] = "voice"
    targeted: bool = False      # "Start targeted practice": over-sample weak topics


class StartResponse(BaseModel):
    session_id: str
    level: str
    total_questions: int
    question_number: int
    round: str
    message: str
    persona: Dict[str, str] = Field(default_factory=dict)
    policy: Dict[str, Any] = Field(default_factory=dict)
    plan_stats: Dict[str, Any] = Field(default_factory=dict)
    alignment: Dict[str, Any] = Field(default_factory=dict)
    setup_seconds: float = 0.0
    next_prefetch: List[str] = Field(default_factory=list)


class AnswerRequest(BaseModel):
    session_id: str
    answer: str
    duration_sec: Optional[float] = None
    timed_out: bool = False
    from_voice: bool = False     # review mode: use the pending STT result (word timestamps) with the edited text


class AnswerResponse(BaseModel):
    type: Literal["followup", "hint", "redirect", "repeat", "next_question", "finished"]
    message: str
    question_number: int
    total_questions: int
    round: str = ""
    transcript: str = ""
    stt: Dict[str, Any] = Field(default_factory=dict)
    debug: Dict[str, Any] = Field(default_factory=dict)
    next_prefetch: List[str] = Field(default_factory=list)
    switch_to_text: bool = False
