import hashlib
import json
import logging
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, UploadFile, File
from groq import APIConnectionError, APIStatusError, APITimeoutError, AuthenticationError, NotFoundError, RateLimitError
from pydantic import ValidationError
from sqlalchemy.orm import Session as DBSession

from app.config import get_settings
from app.db.database import get_db
from app.db.models import Session, Resume, Question, Answer, Evaluation, Report
from app.schemas import SessionCreate, ResumeConfirm, ResumeTextSubmit, ResumeSummary, InterviewStart, AnswerSubmit
from app.services.resume import extract_pdf
from app.services.interview import llm
from app.services.scoring import question_score, score_band
from app.services.avatar_adapter import AvatarAdapter

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)


def utcnow():
    return datetime.now(timezone.utc)


def require_session(id: str, x_session_token: str = Header(...), db: DBSession = Depends(get_db)):
    session = db.get(Session, id)
    if not session:
        raise HTTPException(404, "Session not found")
    token_hash = hashlib.sha256(x_session_token.encode()).hexdigest()
    if secrets.compare_digest(token_hash, session.access_token_hash) is False:
        raise HTTPException(404, "Session not found")
    expires = session.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < utcnow():
        db.delete(session)
        db.commit()
        raise HTTPException(404, "Session expired")
    return session


@router.post("/sessions")
def create_session(payload: SessionCreate, db: DBSession = Depends(get_db)):
    if not payload.candidate_name.strip() or not payload.role.strip():
        raise HTTPException(400, "Name and role are required")
    if not payload.consent:
        raise HTTPException(400, "Provider consent is required")
    session, token = Session.create(payload.candidate_name.strip(), payload.role.strip())
    db.add(session)
    db.commit()
    return {"id": session.id, "access_token": token, "status": session.status}


@router.post("/sessions/{id}/resume")
async def upload_resume(
    id: str,
    file: UploadFile = File(...),
    session: Session = Depends(require_session),
    db: DBSession = Depends(get_db),
):
    ensure_resume_editable(session)
    settings = get_settings()
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "A PDF resume is required")
    data = await file.read(max(settings.max_resume_mb * 1024 * 1024 + 1, 1))
    if len(data) > settings.max_resume_mb * 1024 * 1024:
        raise HTTPException(413, f"Resume exceeds {settings.max_resume_mb} MB")
    try:
        text, warning = extract_pdf(data, settings.max_resume_pages)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    if not text:
        summary = {"skills": [], "education": [], "projects": [], "experience": [], "uncertainties": [warning]}
        return save_resume_summary(session, summary, warning, db)
    return extract_and_save_resume(session, text, warning, db)


@router.post("/sessions/{id}/resume/text")
def submit_resume_text(
    id: str,
    payload: ResumeTextSubmit,
    session: Session = Depends(require_session),
    db: DBSession = Depends(get_db),
):
    ensure_resume_editable(session)
    text = payload.resume_text.strip()
    if not text:
        raise HTTPException(400, "Resume text is required")
    return extract_and_save_resume(session, text, None, db)


def ensure_resume_editable(session: Session) -> None:
    if session.status not in ("CREATED", "RESUME_READY"):
        raise HTTPException(409, "Resume details cannot be changed after the interview starts")


def extract_and_save_resume(session: Session, text: str, warning: str | None, db: DBSession):
    try:
        summary = ResumeSummary.model_validate(llm.extract_resume(text)).model_dump()
    except ValidationError as exc:
        raise HTTPException(
            502,
            "Resume analysis returned an incomplete summary. Retry or paste the resume text.",
        ) from exc
    except (
        RateLimitError,
        AuthenticationError,
        NotFoundError,
        APITimeoutError,
        APIConnectionError,
        APIStatusError,
        ValueError,
        TypeError,
        KeyError,
    ) as exc:
        raise resume_extraction_error(exc) from exc
    if not any(summary[field] for field in ("skills", "education", "projects", "experience")):
        raise HTTPException(
            502,
            "Resume analysis returned no usable details. Retry or paste the resume text.",
        )
    return save_resume_summary(session, summary, warning, db)


def resume_extraction_error(exc: Exception) -> HTTPException:
    status = exc.status_code if isinstance(exc, APIStatusError) else None
    logger.warning(
        "Resume extraction provider failure: type=%s upstream_status=%s",
        type(exc).__name__,
        status if status is not None else "n/a",
    )
    if isinstance(exc, RateLimitError):
        retry_after = exc.response.headers.get("retry-after")
        headers = {"Retry-After": retry_after} if retry_after else None
        return HTTPException(
            429,
            "Groq rate limit or usage quota reached. Wait before retrying, or paste the resume text instead.",
            headers=headers,
        )
    if isinstance(exc, AuthenticationError):
        return HTTPException(
            503,
            "Groq authentication failed. Verify GROQ_API_KEY is valid and set in the service environment.",
        )
    if isinstance(exc, NotFoundError):
        return HTTPException(503, "The configured Groq model is unavailable. Check GROQ_MODEL for your account.")
    if isinstance(exc, APITimeoutError):
        return HTTPException(504, "Groq took too long to analyze this resume. Retry or paste the resume text.")
    if isinstance(exc, APIConnectionError):
        return HTTPException(503, "Could not connect to Groq. Check your internet connection and retry.")
    if isinstance(exc, APIStatusError):
        body = exc.body if isinstance(exc.body, dict) else {}
        error = body.get("error", {}) if isinstance(body, dict) else {}
        if isinstance(error, dict) and error.get("code") == "json_validate_failed":
            return HTTPException(
                502,
                "Groq could not format a valid resume summary after one retry. Try again or paste the resume text.",
            )
        code = 503 if status and status >= 500 else 502
        return HTTPException(
            code,
            f"Groq rejected resume analysis (HTTP {status}). Check the model and request configuration.",
        )
    return HTTPException(
        502,
        "Groq did not return a valid resume summary after one retry. Retry or paste the resume text.",
    )


def save_resume_summary(session: Session, summary: dict, warning: str | None, db: DBSession):
    resume = session.resume or Resume(session_id=session.id)
    resume.confirmed_summary_json = json.dumps(summary)
    resume.extraction_status = "needs_review" if warning else "confirmed"
    db.add(resume)
    session.status = "RESUME_READY"
    db.commit()
    db.refresh(resume)
    return {"status": resume.extraction_status, "warning": warning, "summary": summary}


@router.patch("/sessions/{id}/resume")
def confirm_resume(
    id: str,
    payload: ResumeConfirm,
    session: Session = Depends(require_session),
    db: DBSession = Depends(get_db),
):
    ensure_resume_editable(session)
    if not session.resume:
        raise HTTPException(409, "Upload a resume first")
    session.resume.confirmed_summary_json = payload.summary.model_dump_json()
    session.resume.extraction_status = "confirmed"
    session.status = "RESUME_READY"
    db.commit()
    return {"status": "confirmed", "summary": payload.summary.model_dump()}


@router.post("/sessions/{id}/start")
def start_interview(
    id: str,
    payload: InterviewStart,
    session: Session = Depends(require_session),
    db: DBSession = Depends(get_db),
):
    if session.status not in ("RESUME_READY", "CREATED"):
        raise HTTPException(409, "Interview cannot be started from this state")
    if not session.resume or session.resume.extraction_status != "confirmed":
        raise HTTPException(409, "Confirm the resume before starting")
    if payload.mode == "video":
        session.mode = "video"
        session.difficulty = payload.difficulty
        session.status = "IN_PROGRESS"
        db.commit()
        db.refresh(session)
        return {"status": session.status, "questions": []}

    summary = json.loads(session.resume.confirmed_summary_json)
    try:
        generated = llm.generate_questions(session.role, payload.difficulty, summary, payload.question_count)
    except Exception as exc:
        raise HTTPException(503, "Question provider temporarily unavailable") from exc
    if len(generated) < payload.question_count:
        raise HTTPException(503, "Provider returned an incomplete question plan")

    for old in session.questions:
        db.delete(old)
    db.flush()
    for index, item in enumerate(generated[:payload.question_count], start=1):
        if not isinstance(item.get("question"), str) or not item["question"].strip():
            raise HTTPException(503, "Provider returned invalid question output")
        question = Question(
            id=f"{session.id}-q{index}",
            session_id=session.id,
            sequence=index,
            category=str(item.get("category", "role fundamentals")),
            text=item["question"].strip(),
            expected_concepts_json=json.dumps(item.get("expected_concepts", [])),
            max_followups=min(int(item.get("max_followups", 1)), 1),
        )
        db.add(question)
    session.mode = payload.mode
    session.difficulty = payload.difficulty
    session.status = "IN_PROGRESS"
    db.commit()
    db.refresh(session)
    return {"status": session.status, "questions": [{"id": q.id, "sequence": q.sequence, "text": q.text} for q in sorted(session.questions, key=lambda q: q.sequence)]}


@router.get("/sessions/{id}")
def get_session(id: str, session: Session = Depends(require_session), db: DBSession = Depends(get_db)):
    questions = sorted(session.questions, key=lambda q: q.sequence)
    answered_ids = {a.question_id for q in questions for a in q.answers}
    pending = next((q for q in questions if q.answers and not q.evaluation), None)
    current = pending or next((q for q in questions if q.id not in answered_ids), None)
    resume = json.loads(session.resume.confirmed_summary_json) if session.resume else None
    return {
        "id": session.id,
        "candidate_name": session.candidate_name,
        "role": session.role,
        "mode": session.mode,
        "difficulty": session.difficulty,
        "status": session.status,
        "resume": resume,
        "resume_status": session.resume.extraction_status if session.resume else None,
        "current_question": None if not current else {
            "id": current.id,
            "sequence": current.sequence,
            "text": current.text,
            "answer": current.answers[0].transcript if pending else "",
        },
        "pending_evaluation": pending is not None,
        "answered_count": len(answered_ids),
        "question_count": len(questions),
    }


def build_evaluation(question: Question, answer: str) -> Evaluation:
    result = llm.evaluate_answer(question.text, json.loads(question.expected_concepts_json), answer)
    dimensions = result["dimensions"]
    score = question_score(dimensions)
    return Evaluation(
        question_id=question.id,
        model_id=llm.model,
        dimensions_json=json.dumps(dimensions),
        evidence=json.dumps(result["evidence"]),
        feedback=json.dumps({
            "feedback": result["feedback"],
            "missing_concepts": result["missing_concepts"],
            "improved_answer_outline": result["improved_answer_outline"],
        }),
        score=score,
    )


@router.post("/sessions/{id}/answers")
def submit_answer(
    id: str,
    payload: AnswerSubmit,
    session: Session = Depends(require_session),
    db: DBSession = Depends(get_db),
):
    existing = db.query(Answer).filter(Answer.submission_id == payload.submission_id).first()
    if session.status not in ("IN_PROGRESS", "EVALUATING", "ERROR") and not (
        session.status == "COMPLETED" and existing
    ):
        raise HTTPException(409, "Interview is not accepting answers")
    if existing:
        question = db.get(Question, existing.question_id)
        if not question or question.session_id != session.id:
            raise HTTPException(409, "Submission ID belongs to another session")
        if not question.evaluation:
            if existing.skipped:
                raise HTTPException(409, "Skipped answer is missing its evaluation")
            try:
                db.add(build_evaluation(question, existing.transcript))
            except Exception as exc:
                session.status = "ERROR"
                db.commit()
                raise HTTPException(503, "Evaluation temporarily unavailable; answer was preserved") from exc
        next_question = next_question_payload(db, session)
        if next_question is None:
            session.status = "COMPLETED"
        elif session.status != "COMPLETED":
            session.status = "IN_PROGRESS"
        db.commit()
        return {
            "status": "COMPLETED" if session.status == "COMPLETED" else "accepted",
            "duplicate": True,
            "next_question": next_question,
        }

    if not payload.skipped and not payload.answer.strip():
        raise HTTPException(400, "Enter an answer or choose Skip question")

    question = db.get(Question, payload.question_id)
    if not question or question.session_id != session.id:
        raise HTTPException(409, "Stale or invalid question")
    questions = sorted(session.questions, key=lambda q: q.sequence)
    answered_ids = {a.question_id for q in questions for a in q.answers}
    if question.id in answered_ids:
        raise HTTPException(409, "Question already answered")
    if question.sequence != min(q.sequence for q in questions if q.id not in answered_ids):
        raise HTTPException(409, "Stale question")
    answer = Answer(
        id=secrets.token_urlsafe(12),
        question_id=question.id,
        submission_id=payload.submission_id,
        transcript="" if payload.skipped else payload.answer.strip(),
        skipped=1 if payload.skipped else 0,
    )
    db.add(answer)
    db.flush()

    session.status = "EVALUATING"
    if not payload.skipped:
        try:
            db.add(build_evaluation(question, payload.answer.strip()))
        except Exception as exc:
            session.status = "ERROR"
            db.commit()
            raise HTTPException(503, "Evaluation temporarily unavailable; answer was preserved") from exc
    else:
        db.add(Evaluation(
            question_id=question.id,
            model_id="none",
            dimensions_json=json.dumps({"technical_correctness": 0, "relevance": 0, "depth": 0, "clarity": 0}),
            evidence=json.dumps("No answer submitted"),
            feedback=json.dumps({"feedback": "Skipped", "missing_concepts": [], "improved_answer_outline": ""}),
            score=0,
        ))
    next_question = next_question_payload(db, session)
    session.status = "COMPLETED" if next_question is None else "IN_PROGRESS"
    db.commit()
    db.refresh(question)
    return {
        "status": "COMPLETED" if session.status == "COMPLETED" else "accepted",
        "next_question": next_question,
    }


def next_question_payload(db: DBSession, session: Session):
    answered_ids = {
        question_id
        for (question_id,) in db.query(Answer.question_id)
        .join(Question, Answer.question_id == Question.id)
        .filter(Question.session_id == session.id)
        .all()
    }
    next_q = next((q for q in sorted(session.questions, key=lambda q: q.sequence) if q.id not in answered_ids), None)
    return None if not next_q else {"id": next_q.id, "text": next_q.text}


@router.post("/sessions/{id}/video")
def create_video_session(
    id: str,
    session: Session = Depends(require_session),
):
    try:
        return AvatarAdapter().create_session(
            next((q.text for q in sorted(session.questions, key=lambda q: q.sequence)), "")
        )
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))


@router.post("/sessions/{id}/finish")
def finish_interview(
    id: str,
    session: Session = Depends(require_session),
    db: DBSession = Depends(get_db),
):
    if session.status == "COMPLETED":
        return {"status": "COMPLETED"}
    if session.status not in ("IN_PROGRESS", "ERROR"):
        raise HTTPException(409, "Interview cannot be finalized in this state")
    session.status = "COMPLETED"
    db.commit()
    return {"status": "COMPLETED"}


@router.get("/sessions/{id}/report")
def get_report(
    id: str,
    session: Session = Depends(require_session),
    db: DBSession = Depends(get_db),
):
    questions = sorted(session.questions, key=lambda q: q.sequence)
    answered = [q for q in questions if q.answers]
    evaluations = [q.evaluation for q in answered if q.evaluation]
    if session.status != "COMPLETED":
        return {"status": "pending", "message": "Finish the interview to generate the report"}
    if len(evaluations) != len(answered):
        return {"status": "pending", "message": "One or more evaluations are pending"}

    scores = [q.evaluation.score for q in answered if q.evaluation]
    overall = round(sum(scores) / len(answered), 2) if answered else 0
    coverage = round(len(answered) / len(questions) * 100, 2) if questions else 0
    details = []
    for q in questions:
        evaluation = q.evaluation
        if not evaluation:
            continue
        details.append({
            "question_id": q.id,
            "question": q.text,
            "score": evaluation.score,
            "dimensions": json.loads(evaluation.dimensions_json),
            "evidence": json.loads(evaluation.evidence),
            "feedback": json.loads(evaluation.feedback),
        })
    strengths = [d["question"] for d in details if d["score"] >= 70][:3]
    summary = {
        "band": score_band(overall),
        "strengths": strengths,
        "improvement_plan": ["Review missed concepts", "Add concrete examples", "Practice explaining reasoning aloud"],
        "incomplete": coverage < 100,
    }
    report = session.report or Report(session_id=session.id)
    report.overall_score = overall
    report.coverage = coverage
    report.status = "completed"
    report.summary_json = json.dumps(summary)
    db.add(report)
    db.commit()
    return {
        "status": "completed",
        "overall_score": overall,
        "coverage": coverage,
        "band": score_band(overall),
        "summary": summary,
        "questions": details,
    }


@router.delete("/sessions/{id}")
def delete_session(
    id: str,
    session: Session = Depends(require_session),
    db: DBSession = Depends(get_db),
):
    db.delete(session)
    db.commit()
    return {"status": "deleted"}
