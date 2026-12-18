"""Pydantic models = the contract for everything the LLM must return. Defaults keep partial extractions valid."""
from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class Project(BaseModel):
    title: str = ""
    tech: List[str] = Field(default_factory=list)
    description: str = ""
    claimed_impact: str = ""          # e.g. "improved accuracy by 12%"; empty if no result stated


class Experience(BaseModel):
    role: str = ""
    company: str = ""
    duration: str = ""
    highlights: List[str] = Field(default_factory=list)


class ResumeData(BaseModel):
    name: str = ""
    skills: List[str] = Field(default_factory=list)
    projects: List[Project] = Field(default_factory=list)
    experience: List[Experience] = Field(default_factory=list)
    education: List[str] = Field(default_factory=list)
    inferred_role: str = ""


class JDData(BaseModel):
    is_job_description: bool = True   # classifier flag; false -> fall back to role dropdown
    job_title: str = ""
    company: str = ""
    seniority: Literal["intern", "junior", "mid", "senior", "unknown"] = "unknown"
    required_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    responsibilities: List[str] = Field(default_factory=list)
    tools_and_technologies: List[str] = Field(default_factory=list)
    domain: str = ""
    soft_skills: List[str] = Field(default_factory=list)
    experience_years: Optional[float] = None


class ResumeParseResponse(BaseModel):
    data: ResumeData
    injection_flags: int
    parse_seconds: float


class JDRequest(BaseModel):
    text: str


class JDParseResponse(BaseModel):
    data: JDData
    injection_flags: int
    parse_seconds: float