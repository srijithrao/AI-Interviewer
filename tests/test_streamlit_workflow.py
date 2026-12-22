from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from app.config import Settings


APP_FILE = Path(__file__).parents[1] / "frontend" / "streamlit_app.py"


class FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


def test_resume_upload_retries_and_navigates_without_duplicate_requests():
    calls = []
    resume_attempts = 0
    has_resume = False

    def fake_request(method, url, **kwargs):
        nonlocal resume_attempts, has_resume
        calls.append((method, url, kwargs))
        if method == "POST" and url.endswith("/api/sessions"):
            return FakeResponse(200, {"id": "session-1", "access_token": "test-token"})
        if method == "GET" and url.endswith("/api/sessions/session-1"):
            return FakeResponse(
                200,
                {
                    "id": "session-1",
                    "status": "RESUME_READY" if has_resume else "CREATED",
                    "resume": (
                        {
                            "skills": ["Python"],
                            "education": [],
                            "projects": ["Dashboard"],
                            "experience": [],
                            "uncertainties": [],
                        }
                        if has_resume
                        else None
                    ),
                    "resume_status": "confirmed" if has_resume else None,
                    "answered_count": 0,
                    "question_count": 0,
                    "current_question": None,
                    "pending_evaluation": False,
                    "mode": None,
                },
            )
        if method == "POST" and url.endswith("/api/sessions/session-1/resume"):
            resume_attempts += 1
            if resume_attempts == 1:
                return FakeResponse(503, {"detail": "Synthetic provider timeout"})
            has_resume = True
            return FakeResponse(200, {"status": "confirmed", "summary": {"skills": ["Python"]}})
        raise AssertionError(f"Unexpected API request: {method} {url}")

    with patch("requests.request", side_effect=fake_request):
        at = AppTest.from_file(str(APP_FILE)).run(timeout=20)
        assert not at.exception

        at.text_input[0].set_value("Test Candidate")
        at.selectbox[0].select("Software Engineer")
        at.checkbox[0].check()
        at.form_submit_button[0].click().run()
        assert not at.exception
        assert at.file_uploader

        at.file_uploader[0].upload("resume.pdf", b"synthetic PDF").run()
        at.button(key="analyse_resume").click().run()
        assert not at.exception
        assert at.error
        assert any(button.label == "Retry analysis" for button in at.button), [
            (button.label, button.key) for button in at.button
        ] + [
            ("last_api_error", at.session_state.get("last_api_error")),
        ]
        assert any(widget.label == "Resume text" for widget in at.text_area)

        at.run()
        assert resume_attempts == 1
        at.button(key="analyse_resume").click().run()
        assert not at.exception
        assert resume_attempts == 2
        assert at.radio[0].label == "Interview mode"
        assert any(
            item.label == "Review or edit your extracted resume (optional)"
            for item in at.expander
        )
        assert at.session_state["api_state"] == {
            "id": "session-1",
            "access_token": "test-token",
        }
        assert sum(url.endswith("/api/sessions/session-1/resume") for _, url, _ in calls) == 2


def test_completed_session_opens_results_automatically():
    report_requests = 0
    report = {
        "status": "completed",
        "overall_score": 82.5,
        "coverage": 100,
        "band": "good",
        "summary": {
            "incomplete": False,
            "strengths": ["Clear reasoning"],
            "improvement_plan": ["Add examples"],
        },
        "questions": [],
    }

    def fake_request(method, url, **kwargs):
        nonlocal report_requests
        if method == "GET" and url.endswith("/api/sessions/session-2"):
            return FakeResponse(
                200,
                {
                    "id": "session-2",
                    "status": "COMPLETED",
                    "resume": None,
                    "resume_status": "confirmed",
                    "answered_count": 5,
                    "question_count": 5,
                    "current_question": None,
                    "pending_evaluation": False,
                    "mode": "text",
                },
            )
        if method == "GET" and url.endswith("/api/sessions/session-2/report"):
            report_requests += 1
            return FakeResponse(200, report)
        raise AssertionError(f"Unexpected API request: {method} {url}")

    with patch("requests.request", side_effect=fake_request):
        at = AppTest.from_file(str(APP_FILE))
        at.session_state["api_state"] = {"id": "session-2", "access_token": "test-token"}
        at.run(timeout=20)
        at.run()

    assert not at.exception
    assert any(item.value == "4. Interview results" for item in at.subheader)
    assert at.metric[0].value == "82.5 / 100"
    assert not at.tabs
    assert report_requests == 1


def test_video_mode_embeds_managed_agent_and_returns_to_completion_without_report():
    state = {
        "id": "session-3",
        "status": "RESUME_READY",
        "resume": {
            "skills": ["Python"],
            "education": [],
            "projects": [],
            "experience": [],
            "uncertainties": [],
        },
        "resume_status": "confirmed",
        "answered_count": 0,
        "question_count": 0,
        "current_question": None,
        "pending_evaluation": False,
        "mode": None,
    }

    def fake_request(method, url, **kwargs):
        if method == "GET" and url.endswith("/api/sessions/session-3"):
            return FakeResponse(200, state)
        if method == "POST" and url.endswith("/api/sessions/session-3/start"):
            assert kwargs["json"]["mode"] == "video"
            state["status"] = "IN_PROGRESS"
            state["mode"] = "video"
            return FakeResponse(200, {"status": "IN_PROGRESS", "questions": []})
        if method == "POST" and url.endswith("/api/sessions/session-3/finish"):
            state["status"] = "COMPLETED"
            return FakeResponse(200, {"status": "COMPLETED"})
        if method == "GET" and url.endswith("/api/sessions/session-3/report"):
            raise AssertionError("Video completion must not request a scored report")
        raise AssertionError(f"Unexpected API request: {method} {url}")

    agent_id = "test-agent-id"
    with (
        patch("app.config.get_settings", return_value=Settings(beyond_presence_agent_id=agent_id)),
        patch("requests.request", side_effect=fake_request),
    ):
        at = AppTest.from_file(str(APP_FILE))
        at.session_state["api_state"] = {"id": "session-3", "access_token": "test-token"}
        at.run(timeout=20)
        at.radio(key="interview_mode").set_value("Video").run()
        assert any(button.label == "Start video interview" for button in at.button)
        at.button(key="start_video_interview").click().run()
        assert not at.exception
        assert at.get("iframe")
        assert not at.link_button
        assert any(button.label == "Finish interview" for button in at.button)
        at.button(key="finish_video_interview").click().run()

    assert not at.exception
    assert any(item.value == "4. Interview complete" for item in at.subheader)
    assert any(item.value == "Your video interview is done." for item in at.success)
    assert not at.metric
