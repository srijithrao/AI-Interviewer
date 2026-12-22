from pydantic import BaseModel, Field, field_validator

from app.roles import canonical_tech_role


class SessionCreate(BaseModel):
    candidate_name: str = Field(min_length=1, max_length=120)
    role: str = Field(min_length=1, max_length=120)
    consent: bool

    @field_validator("role")
    @classmethod
    def validate_technology_role(cls, value: str) -> str:
        role = canonical_tech_role(value)
        if role is None:
            raise ValueError("Select a supported technology role from the available options.")
        return role


class ResumeSummary(BaseModel):
    skills: list[str] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    experience: list[str] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)


class ResumeConfirm(BaseModel):
    summary: ResumeSummary


class ResumeTextSubmit(BaseModel):
    resume_text: str = Field(min_length=1, max_length=50000)


class InterviewStart(BaseModel):
    mode: str = Field(pattern="^(text|video)$")
    difficulty: str = Field(pattern="^(beginner|intermediate|advanced)$")
    question_count: int = Field(default=5, ge=5, le=10)


class AnswerSubmit(BaseModel):
    question_id: str
    answer: str = Field(max_length=10000)
    submission_id: str = Field(min_length=1, max_length=100)
    skipped: bool = False
