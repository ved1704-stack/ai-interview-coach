"""Per-interview RAG over the candidate's own resume and the job description.

Why: the parsed JSON loses detail, and the interviewer needs the *exact* resume evidence when it challenges a claim
("you wrote you improved accuracy by 12%...") or when it checks whether an answer ties back to the job.

What it produces:
  * a hybrid index over resume chunks (projects, experience, skills, raw text windows) and JD chunks
  * a JD <-> resume alignment: for each JD requirement, the best resume evidence (or a gap). The planner uses
    this to ask overlap questions ("the JD needs X, your project used X - how...") and gap questions."""
import re
from typing import Dict, List, Optional

import numpy as np

from app.rag.hybrid import Doc, HybridIndex, embed
from app.schemas import JDData, ResumeData

MATCH_THRESHOLD = 0.62      # cosine similarity (bge-small, normalized) above which a JD item counts as covered


def _windows(text: str, size: int = 450, overlap: int = 100) -> List[str]:
    text = re.sub(r"\s+", " ", text or "").strip()
    out, i = [], 0
    while i < len(text):
        out.append(text[i:i + size])
        i += size - overlap
    return out


def resume_docs(r: ResumeData, raw_text: str = "") -> List[Doc]:
    docs: List[Doc] = []
    for i, p in enumerate(r.projects):
        if not p.title and not p.description:
            continue
        text = (f"Project: {p.title}. Tech: {', '.join(p.tech)}. {p.description} "
                f"Claimed impact: {p.claimed_impact or 'none stated'}")
        docs.append(Doc(f"resume:project:{i}", text, {"kind": "project", "ref": f"resume:project:{p.title}",
                                                       "title": p.title, "impact": p.claimed_impact}))
    for i, e in enumerate(r.experience):
        text = f"Experience: {e.role} at {e.company} ({e.duration}). " + " ".join(e.highlights)
        docs.append(Doc(f"resume:experience:{i}", text, {"kind": "experience",
                                                          "ref": f"resume:experience:{e.role or e.company}",
                                                          "title": f"{e.role} at {e.company}"}))
    if r.skills:
        for j in range(0, len(r.skills), 8):
            group = r.skills[j:j + 8]
            docs.append(Doc(f"resume:skills:{j}", "Skills: " + ", ".join(group),
                            {"kind": "skills", "ref": f"resume:skill:{group[0]}", "title": "Skills"}))
    if r.education:
        docs.append(Doc("resume:education", "Education: " + "; ".join(r.education),
                        {"kind": "education", "ref": "resume:education:" + r.education[0][:40], "title": "Education"}))
    for k, w in enumerate(_windows(raw_text)[:30]):
        docs.append(Doc(f"resume:text:{k}", w, {"kind": "raw", "ref": "resume:text", "title": "Resume text"}))
    return docs


def jd_docs(j: Optional[JDData]) -> List[Doc]:
    if j is None:
        return []
    docs: List[Doc] = []
    seen = set()
    for kind, items in (("required_skill", j.required_skills), ("preferred_skill", j.preferred_skills),
                        ("tool", j.tools_and_technologies), ("responsibility", j.responsibilities)):
        for i, it in enumerate(items):
            if it.strip() and it.strip().lower() not in seen:
                seen.add(it.strip().lower())
                docs.append(Doc(f"jd:{kind}:{i}", f"{kind.replace('_', ' ')}: {it}",
                                {"kind": kind, "item": it,
                                 "ref": f"jd:{'responsibility' if kind == 'responsibility' else 'skill'}:{it}"}))
    return docs


class SessionRAG:
    def __init__(self, resume: ResumeData, jd: Optional[JDData], raw_resume_text: str = ""):
        self.resume_index = HybridIndex(resume_docs(resume, raw_resume_text))
        self.jd_items = jd_docs(jd)
        self.jd_index = HybridIndex(self.jd_items) if self.jd_items else None

    def resume_evidence(self, query: str, k: int = 3, structured_only: bool = False) -> List[dict]:
        where = (lambda m: m["kind"] != "raw") if structured_only else None
        return [{"id": h.doc.id, "text": h.doc.text, "ref": h.doc.meta.get("ref"), "similarity": h.dense}
                for h in self.resume_index.search(query, k=k, where=where)]

    def jd_context(self, query: str, k: int = 3) -> List[dict]:
        if self.jd_index is None:
            return []
        return [{"id": h.doc.id, "text": h.doc.text, "ref": h.doc.meta.get("ref")}
                for h in self.jd_index.search(query, k=k)]

    def alignment(self, max_items: int = 14) -> Dict[str, List[dict]]:
        """For each JD requirement, the best structured resume evidence and whether it is covered."""
        res_docs = [d for d in self.resume_index.docs]
        if not self.jd_items or not res_docs:
            return {"matched": [], "gaps": []}
        items = [d for d in self.jd_items if d.meta["kind"] in ("required_skill", "tool", "responsibility",
                                                                "preferred_skill")][:max_items * 2]
        qv = embed([d.meta["item"] for d in items], query=True)
        sims = qv @ self.resume_index.vectors.T                          # items x resume chunks
        matched, gaps = [], []
        for i, d in enumerate(items):
            j = int(np.argmax(sims[i]))
            # exact keyword hit also counts (e.g. "SQL" appears verbatim in skills)
            kw = d.meta["item"].lower()
            literal = len(kw) >= 2 and any(re.search(rf"(?<![a-z]){re.escape(kw)}(?![a-z])", rd.text.lower())
                                           for rd in res_docs)
            row = {"jd_item": d.meta["item"], "jd_kind": d.meta["kind"], "jd_ref": d.meta["ref"],
                   "resume_evidence": res_docs[j].text[:240], "resume_ref": res_docs[j].meta.get("ref"),
                   "similarity": round(float(sims[i, j]), 3)}
            (matched if (sims[i, j] >= MATCH_THRESHOLD or literal) else gaps).append(row)
        matched.sort(key=lambda r: -r["similarity"])
        return {"matched": matched[:max_items], "gaps": gaps[:max_items]}
