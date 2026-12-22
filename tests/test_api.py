import io
import pymupdf
import pytest
import httpx
from groq import APIStatusError, AuthenticationError, RateLimitError
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.main import app
from app.db.database import SessionLocal
from app.db.models import Base
from app.api import routes

client = TestClient(app)
test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
SessionLocal.configure(bind=test_engine)


def setup_function():
    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)


class FakeLLM:
    model = "test-model"

    def extract_resume(self, resume_text):
        return {
            "skills": ["Python", "SQL"],
            "education": ["B.Tech"],
            "projects": ["Sales dashboard"],
            "experience": [],
            "uncertainties": [],
        }

    def generate_questions(self, role, difficulty, summary, count):
        return [
            {
                "id": f"q{index}",
                "category": "role fundamentals",
                "difficulty": difficulty,
                "question": f"Question {index} for {role}?",
                "expected_concepts": ["reasoning"],
                "max_followups": 1,
            }
            for index in range(1, count + 1)
        ]

    def evaluate_answer(self, question, expected_concepts, answer):
        if getattr(self, "fail_once", False):
            self.fail_once = False
            raise RuntimeError("Synthetic provider outage")
        return {
            "dimensions": {
                "technical_correctness": 3,
                "relevance": 3,
                "depth": 3,
                "clarity": 3,
            },
            "evidence": answer,
            "feedback": "Add a specific example.",
            "missing_concepts": [],
            "improved_answer_outline": "Explain and give an example.",
        }


@pytest.fixture(autouse=True)
def use_fake_llm(monkeypatch):
    monkeypatch.setattr(routes, "llm", FakeLLM())


def headers(token):
    return {"X-Session-Token": token}


def create_session():
    response = client.post("/api/sessions", json={
        "candidate_name": "Test Candidate",
        "role": "Software Developer",
        "consent": True,
    })
    assert response.status_code == 200
    return response.json()


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_session_requires_consent_and_valid_setup():
    response = client.post("/api/sessions", json={
        "candidate_name": " ",
        "role": "Software Engineer",
        "consent": True,
    })
    assert response.status_code == 400

    invalid_role = client.post("/api/sessions", json={
        "candidate_name": "Test",
        "role": "ss",
        "consent": True,
    })
    assert invalid_role.status_code == 422
    assert "supported technology role" in invalid_role.json()["detail"][0]["msg"]

    response = client.post("/api/sessions", json={
        "candidate_name": "Test",
        "role": "Software Engineer",
        "consent": False,
    })
    assert response.status_code == 400


def test_unauthorized_session_access():
    created = create_session()
    response = client.get(
        f"/api/sessions/{created['id']}",
        headers={"X-Session-Token": "wrong-token"},
    )
    assert response.status_code == 404


def test_delete_session():
    created = create_session()
    response = client.delete(
        f"/api/sessions/{created['id']}",
        headers=headers(created["access_token"]),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "deleted"


def test_successful_resume_is_auto_confirmed_and_can_start_interview():
    created = create_session()
    auth = headers(created["access_token"])
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Python SQL resume")
    pdf = document.tobytes()
    document.close()

    uploaded = client.post(
        f"/api/sessions/{created['id']}/resume",
        headers=auth,
        files={"file": ("resume.pdf", io.BytesIO(pdf), "application/pdf")},
    )
    assert uploaded.status_code == 200
    assert uploaded.json()["status"] == "confirmed"

    started = client.post(
        f"/api/sessions/{created['id']}/start",
        headers=auth,
        json={"mode": "text", "difficulty": "beginner", "question_count": 5},
    )
    assert started.status_code == 200


def test_video_interview_starts_without_scored_questions_and_can_finish(monkeypatch):
    class NoQuestionLLM(FakeLLM):
        def generate_questions(self, role, difficulty, summary, count):
            raise AssertionError("Video mode must not generate scored text questions")

    monkeypatch.setattr(routes, "llm", NoQuestionLLM())
    created = create_session()
    auth = headers(created["access_token"])
    resume = client.post(
        f"/api/sessions/{created['id']}/resume/text",
        headers=auth,
        json={"resume_text": "Python SQL. Education: B.Tech. Project: Sales dashboard."},
    )
    assert resume.status_code == 200

    started = client.post(
        f"/api/sessions/{created['id']}/start",
        headers=auth,
        json={"mode": "video", "difficulty": "beginner", "question_count": 5},
    )

    assert started.status_code == 200
    assert started.json() == {"status": "IN_PROGRESS", "questions": []}
    state = client.get(f"/api/sessions/{created['id']}", headers=auth).json()
    assert state["mode"] == "video"
    assert state["question_count"] == 0

    finished = client.post(f"/api/sessions/{created['id']}/finish", headers=auth)
    assert finished.status_code == 200
    assert finished.json()["status"] == "COMPLETED"


def test_scanned_pdf_is_not_auto_confirmed_and_keeps_text_fallback():
    created = create_session()
    auth = headers(created["access_token"])
    document = pymupdf.open()
    document.new_page()
    pdf = document.tobytes()
    document.close()

    uploaded = client.post(
        f"/api/sessions/{created['id']}/resume",
        headers=auth,
        files={"file": ("scanned-resume.pdf", io.BytesIO(pdf), "application/pdf")},
    )

    assert uploaded.status_code == 200
    assert uploaded.json()["status"] == "needs_review"
    assert uploaded.json()["warning"]
    state = client.get(f"/api/sessions/{created['id']}", headers=auth).json()
    assert state["resume_status"] == "needs_review"
    blocked_start = client.post(
        f"/api/sessions/{created['id']}/start",
        headers=auth,
        json={"mode": "text", "difficulty": "beginner", "question_count": 5},
    )
    assert blocked_start.status_code == 409


def test_pasted_resume_recovery_and_blank_answer_validation():
    created = create_session()
    auth = headers(created["access_token"])
    pasted = client.post(
        f"/api/sessions/{created['id']}/resume/text",
        headers=auth,
        json={"resume_text": "Python and SQL. B.Tech. Built a sales dashboard project."},
    )
    assert pasted.status_code == 200
    assert pasted.json()["status"] == "confirmed"
    started = client.post(
        f"/api/sessions/{created['id']}/start",
        headers=auth,
        json={"mode": "text", "difficulty": "beginner", "question_count": 5},
    )
    assert started.status_code == 200
    question = started.json()["questions"][0]
    assert question["id"].startswith(f"{created['id']}-q")

    blank = client.post(
        f"/api/sessions/{created['id']}/answers",
        headers=auth,
        json={"question_id": question["id"], "answer": "   ", "submission_id": "blank-answer"},
    )
    assert blank.status_code == 400
    skipped = client.post(
        f"/api/sessions/{created['id']}/answers",
        headers=auth,
        json={"question_id": question["id"], "answer": "", "submission_id": "skipped-answer", "skipped": True},
    )
    assert skipped.status_code == 200


def test_full_five_question_text_flow_and_duplicate():
    created = create_session()
    auth = headers(created["access_token"])

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Python SQL. Education: B.Tech. Project: Sales dashboard.")
    pdf = document.tobytes()
    document.close()

    resume = client.post(
        f"/api/sessions/{created['id']}/resume",
        headers=auth,
        files={"file": ("resume.pdf", io.BytesIO(pdf), "application/pdf")},
    )
    assert resume.status_code == 200
    assert resume.json()["status"] == "confirmed"

    started = client.post(
        f"/api/sessions/{created['id']}/start",
        headers=auth,
        json={"mode": "text", "difficulty": "beginner", "question_count": 5},
    )
    assert started.status_code == 200
    questions = started.json()["questions"]
    assert len(questions) == 5

    for index, question in enumerate(questions):
        answer = client.post(
            f"/api/sessions/{created['id']}/answers",
            headers=auth,
            json={
                "question_id": question["id"],
                "answer": "I would explain the key concept and use a practical example.",
                "submission_id": f"submission-{index}",
            },
        )
        assert answer.status_code == 200
        duplicate = client.post(
            f"/api/sessions/{created['id']}/answers",
            headers=auth,
            json={
                "question_id": question["id"],
                "answer": "Duplicate should not score twice",
                "submission_id": f"submission-{index}",
            },
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["duplicate"] is True

    state = client.get(f"/api/sessions/{created['id']}", headers=auth)
    assert state.status_code == 200
    assert state.json()["status"] == "COMPLETED"
    finished = client.post(f"/api/sessions/{created['id']}/finish", headers=auth)
    assert finished.status_code == 200
    report = client.get(f"/api/sessions/{created['id']}/report", headers=auth)
    assert report.status_code == 200
    assert report.json()["status"] == "completed"
    assert report.json()["coverage"] == 100
    assert len(report.json()["questions"]) == 5


def test_resume_analysis_rejects_an_empty_summary(monkeypatch):
    class EmptySummaryLLM(FakeLLM):
        def extract_resume(self, resume_text):
            return {
                "skills": [],
                "education": [],
                "projects": [],
                "experience": [],
                "uncertainties": [],
            }

    monkeypatch.setattr(routes, "llm", EmptySummaryLLM())
    created = create_session()

    response = client.post(
        f"/api/sessions/{created['id']}/resume/text",
        headers=headers(created["access_token"]),
        json={"resume_text": "A synthetic resume containing text"},
    )

    assert response.status_code == 502
    assert "no usable details" in response.json()["detail"]


def test_failed_evaluation_can_retry_saved_answer(monkeypatch):
    created = create_session()
    auth = headers(created["access_token"])
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Python and SQL resume")
    pdf = document.tobytes()
    document.close()
    assert client.post(
        f"/api/sessions/{created['id']}/resume",
        headers=auth,
        files={"file": ("resume.pdf", io.BytesIO(pdf), "application/pdf")},
    ).status_code == 200
    assert client.patch(
        f"/api/sessions/{created['id']}/resume",
        headers=auth,
        json={"summary": {
            "skills": ["Python", "SQL"],
            "education": [],
            "projects": [],
            "experience": [],
            "uncertainties": [],
        }},
    ).status_code == 200
    started = client.post(
        f"/api/sessions/{created['id']}/start",
        headers=auth,
        json={"mode": "text", "difficulty": "beginner", "question_count": 5},
    ).json()
    question = started["questions"][0]

    failing_llm = FakeLLM()
    failing_llm.fail_once = True
    monkeypatch.setattr(routes, "llm", failing_llm)
    submission = {
        "question_id": question["id"],
        "answer": "A preserved synthetic answer.",
        "submission_id": f"{created['id']}-{question['id']}",
    }
    failed = client.post(
        f"/api/sessions/{created['id']}/answers",
        headers=auth,
        json=submission,
    )
    assert failed.status_code == 503

    state = client.get(f"/api/sessions/{created['id']}", headers=auth).json()
    assert state["pending_evaluation"] is True
    assert state["current_question"]["answer"] == submission["answer"]

    retried = client.post(
        f"/api/sessions/{created['id']}/answers",
        headers=auth,
        json=submission,
    )
    assert retried.status_code == 200
    assert retried.json()["duplicate"] is True


def test_resume_rate_limit_returns_clear_message_and_retry_after(monkeypatch):
    class RateLimitedLLM(FakeLLM):
        def extract_resume(self, resume_text):
            request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
            response = httpx.Response(429, headers={"retry-after": "30"}, request=request)
            raise RateLimitError("Synthetic quota response", response=response, body={"error": "quota"})

    monkeypatch.setattr(routes, "llm", RateLimitedLLM())
    created = create_session()
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Synthetic resume with Python and SQL")
    pdf = document.tobytes()
    document.close()

    response = client.post(
        f"/api/sessions/{created['id']}/resume",
        headers=headers(created["access_token"]),
        files={"file": ("resume.pdf", io.BytesIO(pdf), "application/pdf")},
    )

    assert response.status_code == 429
    assert "rate limit or usage quota" in response.json()["detail"]
    assert response.headers["retry-after"] == "30"


def test_invalid_groq_json_error_is_explained():
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(400, request=request)
    error = APIStatusError(
        "Synthetic JSON validation failure",
        response=response,
        body={"error": {"code": "json_validate_failed"}},
    )

    translated = routes.resume_extraction_error(error)

    assert translated.status_code == 502
    assert "valid resume summary" in translated.detail


def test_groq_authentication_error_points_to_service_environment():
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(401, request=request)
    error = AuthenticationError(
        "Synthetic authentication failure",
        response=response,
        body={"error": {"code": "invalid_api_key"}},
    )

    translated = routes.resume_extraction_error(error)

    assert translated.status_code == 503
    assert "GROQ_API_KEY" in translated.detail
    assert "service environment" in translated.detail
    assert ".env" not in translated.detail
