from datetime import datetime, timedelta, timezone
import secrets
import hashlib
from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base
from app.config import get_settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    access_token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    candidate_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(120))
    mode: Mapped[str] = mapped_column(String(20), default="text")
    difficulty: Mapped[str] = mapped_column(String(20), default="beginner")
    status: Mapped[str] = mapped_column(String(30), default="CREATED")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    resume: Mapped["Resume | None"] = relationship(back_populates="session", cascade="all, delete-orphan", uselist=False)
    questions: Mapped[list["Question"]] = relationship(back_populates="session", cascade="all, delete-orphan")
    report: Mapped["Report | None"] = relationship(back_populates="session", cascade="all, delete-orphan", uselist=False)

    @staticmethod
    def create(candidate_name: str, role: str) -> tuple["Session", str]:
        token = secrets.token_urlsafe(32)
        ttl = get_settings().session_ttl_hours
        return Session(
            id=secrets.token_urlsafe(12),
            access_token_hash=hashlib.sha256(token.encode()).hexdigest(),
            candidate_name=candidate_name,
            role=role,
            expires_at=utcnow() + timedelta(hours=ttl),
        ), token


class Resume(Base):
    __tablename__ = "resumes"

    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True)
    confirmed_summary_json: Mapped[str] = mapped_column(Text, default="{}")
    extraction_status: Mapped[str] = mapped_column(String(30), default="pending")
    session: Mapped[Session] = relationship(back_populates="resume")


class Question(Base):
    __tablename__ = "questions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"))
    sequence: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(60))
    text: Mapped[str] = mapped_column(Text)
    expected_concepts_json: Mapped[str] = mapped_column(Text)
    max_followups: Mapped[int] = mapped_column(Integer, default=1)
    session: Mapped[Session] = relationship(back_populates="questions")
    answers: Mapped[list["Answer"]] = relationship(back_populates="question", cascade="all, delete-orphan")
    evaluation: Mapped["Evaluation | None"] = relationship(back_populates="question", cascade="all, delete-orphan", uselist=False)


class Answer(Base):
    __tablename__ = "answers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id", ondelete="CASCADE"))
    submission_id: Mapped[str] = mapped_column(String(100), unique=True)
    transcript: Mapped[str] = mapped_column(Text)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    question: Mapped[Question] = relationship(back_populates="answers")


class Evaluation(Base):
    __tablename__ = "evaluations"

    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True)
    rubric_version: Mapped[str] = mapped_column(String(20), default="1.0")
    model_id: Mapped[str] = mapped_column(String(100))
    dimensions_json: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    feedback: Mapped[str] = mapped_column(Text)
    score: Mapped[float] = mapped_column(Float)
    question: Mapped[Question] = relationship(back_populates="evaluation")


class Report(Base):
    __tablename__ = "reports"

    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True)
    overall_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    coverage: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    summary_json: Mapped[str] = mapped_column(Text, default="{}")
    session: Mapped[Session] = relationship(back_populates="report")
