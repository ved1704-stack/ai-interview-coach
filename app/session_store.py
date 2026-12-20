"""Interview session state. Kept in memory for speed and written to SQLite after every turn, so an interview can
resume after a server crash or restart (crash-recovery guardrail)."""
import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from app import db
from app.interview_schemas import PlannedQuestion
from app.levels import get_level_cfg


@dataclass
class SessionState:
    session_id: str
    user_id: str
    level: str
    quick: bool
    mode: str
    questions: List[PlannedQuestion]
    role_title: str = ""
    candidate_name: str = ""
    resume_terms: List[str] = field(default_factory=list)       # skills/tools for the Whisper glossary
    index: int = 0
    followups_used: int = 0
    hint_given: bool = False
    repeats_used: int = 0
    redirected: bool = False
    total_redirects: int = 0
    elaborate_asked: bool = False
    stt_failures: int = 0
    point_status: Dict[int, str] = field(default_factory=dict)
    new_points_last_turn: int = 0
    last_coverage: float = 0.0
    topic_started: float = field(default_factory=time.time)
    asked_followups: List[str] = field(default_factory=list)
    exchange: List[Dict[str, str]] = field(default_factory=list)      # current question's Q/A turns (for scoring)
    delivery_q: List[Dict[str, Any]] = field(default_factory=list)    # current question's per-answer delivery metrics
    turn_no: int = 0
    finished: bool = False
    created_at: float = field(default_factory=time.time)

    @property
    def cfg(self) -> Dict[str, Any]:
        return get_level_cfg(self.level, self.quick)

    @property
    def current(self) -> PlannedQuestion:
        return self.questions[self.index]

    def topic_elapsed(self) -> float:
        return time.time() - self.topic_started

    def reset_topic(self) -> None:
        self.followups_used = 0
        self.hint_given = False
        self.repeats_used = 0
        self.redirected = False
        self.elaborate_asked = False
        self.point_status = {}
        self.new_points_last_turn = 0
        self.last_coverage = 0.0
        self.topic_started = time.time()
        self.exchange = []
        self.delivery_q = []

    # ---- persistence ----
    def to_json(self) -> str:
        d = asdict(self)
        d["questions"] = [q.model_dump() for q in self.questions]
        d["point_status"] = {str(k): v for k, v in self.point_status.items()}
        return json.dumps(d, default=str)

    @classmethod
    def from_json(cls, raw: str) -> "SessionState":
        d = json.loads(raw)
        d["questions"] = [PlannedQuestion(**q) for q in d["questions"]]
        d["point_status"] = {int(k): v for k, v in d.get("point_status", {}).items()}
        return cls(**d)


SESSIONS: Dict[str, SessionState] = {}
_lock = threading.Lock()


def new_session_id() -> str:
    return uuid.uuid4().hex[:12]


def save(s: SessionState) -> None:
    SESSIONS[s.session_id] = s
    db.update_session(s.session_id, state_json=s.to_json())


def get_session(session_id: str, user_id: Optional[str] = None) -> Optional[SessionState]:
    with _lock:
        s = SESSIONS.get(session_id)
        if s is None:
            row = db.get_session_row(session_id)
            if row and row.get("state_json"):
                s = SessionState.from_json(row["state_json"])       # recovered after a restart
                SESSIONS[session_id] = s
    if s is not None and user_id is not None and s.user_id != user_id:
        return None                                                 # per-user isolation
    return s
