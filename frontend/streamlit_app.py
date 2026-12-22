import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

import requests
import streamlit as st

PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app.config import get_settings
from app.roles import TECH_ROLES

API_URL = os.getenv("AI_INTERVIEWER_API_URL", "http://localhost:8000")
BEYOND_PRESENCE_AGENT_ID = get_settings().beyond_presence_agent_id.strip()
BEYOND_PRESENCE_AGENT_URL = (
    f"https://bey.chat/{quote(BEYOND_PRESENCE_AGENT_ID, safe='')}"
    if BEYOND_PRESENCE_AGENT_ID
    else None
)

st.set_page_config(page_title="AI Interviewer", page_icon="AI", layout="wide")

for key, default in {
    "api_state": {},
    "workflow_step": "setup",
    "completed_api_actions": set(),
    "pending_api_actions": set(),
    "last_api_error": None,
    "resume_error": None,
    "report_cache": {},
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


def api(method: str, path: str, **kwargs):
    token = st.session_state.api_state.get("access_token")
    headers = kwargs.pop("headers", {})
    if token:
        headers["X-Session-Token"] = token
    try:
        timeout = kwargs.pop("timeout", 120)
        response = requests.request(method, f"{API_URL}{path}", headers=headers, timeout=timeout, **kwargs)
    except requests.RequestException as exc:
        message = f"Cannot reach the interview service: {exc}"
        st.session_state.last_api_error = message
        st.error(message)
        return None
    if response.ok:
        st.session_state.last_api_error = None
        return response.json()
    try:
        detail = response.json().get("detail", response.text)
    except ValueError:
        detail = response.text
    st.session_state.last_api_error = str(detail)
    st.error(detail)
    return None


def api_once(action: str, method: str, path: str, **kwargs):
    completed = st.session_state.completed_api_actions
    pending = st.session_state.pending_api_actions
    if action in completed or action in pending:
        return None

    pending.add(action)
    try:
        result = api(method, path, **kwargs)
    finally:
        pending.discard(action)
    if result is not None:
        completed.add(action)
    return result


def load_session():
    session_id = st.session_state.api_state.get("id")
    if session_id:
        return api("GET", f"/api/sessions/{session_id}")
    return None


def resume_action_id(kind: str, content: str) -> str:
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return f"{kind}:{st.session_state.api_state['id']}:{digest}"


def render_resume_editor(session_id: str, summary: dict):
    with st.expander("Review or edit your extracted resume (optional)"):
        st.caption("Your resume has already been saved. Changes here are optional.")
        values = {
            "skills": ", ".join(summary.get("skills", [])),
            "education": "\n".join(summary.get("education", [])),
            "projects": "\n".join(summary.get("projects", [])),
            "experience": "\n".join(summary.get("experience", [])),
            "uncertainties": "\n".join(summary.get("uncertainties", [])),
        }
        with st.form("resume_edit_form"):
            for name, value in values.items():
                key = f"resume_edit_{name}"
                if key not in st.session_state:
                    st.session_state[key] = value
            skills = st.text_area("Skills (comma separated)", key="resume_edit_skills")
            education = st.text_area("Education (one item per line)", key="resume_edit_education")
            projects = st.text_area("Projects (one item per line)", key="resume_edit_projects")
            experience = st.text_area("Experience (one item per line)", key="resume_edit_experience")
            uncertainties = st.text_area("Uncertainties (one item per line)", key="resume_edit_uncertainties")
            saved = st.form_submit_button("Save resume edits")
        if saved:
            updated = {
                "skills": [item.strip() for item in skills.split(",") if item.strip()],
                "education": [item.strip() for item in education.splitlines() if item.strip()],
                "projects": [item.strip() for item in projects.splitlines() if item.strip()],
                "experience": [item.strip() for item in experience.splitlines() if item.strip()],
                "uncertainties": [item.strip() for item in uncertainties.splitlines() if item.strip()],
            }
            action = resume_action_id("resume-edit", json.dumps(updated, sort_keys=True))
            if api_once(action, "PATCH", f"/api/sessions/{session_id}/resume", json={"summary": updated}):
                st.success("Resume edits saved.")


def render_resume_step(session_id: str, state: dict | None):
    st.subheader("2. Upload your resume")
    st.write("Upload a PDF and we’ll prepare your interview automatically.")
    if st.session_state.resume_error:
        st.error(st.session_state.resume_error)

    if state and state.get("resume_status") == "extracted" and state.get("resume"):
        summary_text = json.dumps(state["resume"], sort_keys=True)
        with st.spinner("Saving your validated resume details..."):
            saved = api_once(
                f"legacy-resume:{session_id}:{hashlib.sha256(summary_text.encode()).hexdigest()}",
                "PATCH",
                f"/api/sessions/{session_id}/resume",
                json={"summary": state["resume"]},
            )
        if saved:
            st.session_state.workflow_step = "interview"
            st.rerun()

    if state and state.get("resume_status") == "needs_review":
        st.warning(
            "We couldn’t read enough text from this PDF. Retry with a text-based PDF or paste the resume text below."
        )

    uploaded = st.file_uploader("Upload PDF resume", type=["pdf"], key="resume_upload")
    retrying = bool(st.session_state.resume_error)
    if uploaded is not None and st.button(
        "Retry analysis" if retrying else "Analyse resume",
        type="primary",
        key="analyse_resume",
    ):
        st.session_state.resume_error = None
        pdf_bytes = uploaded.getvalue()
        action = resume_action_id("resume-pdf", hashlib.sha256(pdf_bytes).hexdigest())
        with st.spinner("Analysing your resume and preparing your interview..."):
            data = api_once(
                action,
                "POST",
                f"/api/sessions/{session_id}/resume",
                files={"file": (uploaded.name, pdf_bytes, "application/pdf")},
            )
        if data and data.get("status") == "confirmed":
            st.session_state.workflow_step = "interview"
            st.rerun()
        if data and data.get("warning"):
            st.warning(data["warning"])
        elif not data and st.session_state.last_api_error:
            st.session_state.resume_error = st.session_state.last_api_error
            st.rerun()

    st.markdown("If your PDF cannot be read, paste the resume text instead.")
    with st.form("resume_text_form"):
        pasted_resume = st.text_area("Resume text", max_chars=50000)
        pasted = st.form_submit_button("Analyse pasted text")
    if pasted:
        st.session_state.resume_error = None
        content = pasted_resume.strip()
        if not content:
            st.error("Enter resume text to continue.")
        else:
            action = resume_action_id("resume-text", content)
            with st.spinner("Analysing your resume and preparing your interview..."):
                data = api_once(
                    action,
                    "POST",
                    f"/api/sessions/{session_id}/resume/text",
                    json={"resume_text": content},
                )
            if data and data.get("status") == "confirmed":
                st.session_state.workflow_step = "interview"
                st.rerun()
            elif not data and st.session_state.last_api_error:
                st.session_state.resume_error = st.session_state.last_api_error
                st.rerun()


def render_interview_step(session_id: str, state: dict):
    status = state["status"]
    if status in ("RESUME_READY", "CREATED"):
        st.subheader("3. Choose your interview mode")
        summary = state.get("resume")
        if summary:
            render_resume_editor(session_id, summary)

        mode_label = st.radio("Interview mode", ["Text", "Video"], horizontal=True, key="interview_mode")
        if mode_label == "Video":
            if BEYOND_PRESENCE_AGENT_URL:
                st.info(
                    "Your avatar call will appear here. After ending the call in the video, click Finish interview below. "
                    "The avatar conversation is not sent to this app for scoring."
                )
                if st.button("Start video interview", type="primary", key="start_video_interview"):
                    action = resume_action_id("start-video-interview", BEYOND_PRESENCE_AGENT_URL)
                    data = api_once(
                        action,
                        "POST",
                        f"/api/sessions/{session_id}/start",
                        json={"mode": "video", "difficulty": "beginner", "question_count": 5},
                    )
                    if data:
                        st.session_state.workflow_step = "interview"
                        st.rerun()
            else:
                st.warning(
                    "The avatar is not configured yet. Add BEYOND_PRESENCE_AGENT_ID to your local .env file."
                )
            return

        difficulty = st.selectbox(
            "Difficulty",
            ["beginner", "intermediate", "advanced"],
            key="interview_difficulty",
        )
        question_count = st.slider("Question count", 5, 10, 5, key="interview_question_count")
        if st.button("Start interview", type="primary", key="start_interview"):
            config = json.dumps(
                {"mode": "text", "difficulty": difficulty, "question_count": question_count},
                sort_keys=True,
            )
            action = resume_action_id("start-interview", config)
            data = api_once(
                action,
                "POST",
                f"/api/sessions/{session_id}/start",
                json={
                    "mode": "text",
                    "difficulty": difficulty,
                    "question_count": question_count,
                },
            )
            if data:
                st.session_state.workflow_step = "interview"
                st.rerun()
        return

    st.subheader("3. Interview")
    if state.get("mode") == "video":
        if BEYOND_PRESENCE_AGENT_URL:
            st.iframe(
                BEYOND_PRESENCE_AGENT_URL,
                height=650,
                alt="Beyond Presence video interview",
            )
        else:
            st.error("The avatar is not configured. Add BEYOND_PRESENCE_AGENT_ID to your local .env file.")
        st.caption("End the call in the video first, then select Finish interview to return to the completion screen.")
        if st.button("Finish interview", type="primary", key="finish_video_interview"):
            data = api_once(
                f"finish:{session_id}",
                "POST",
                f"/api/sessions/{session_id}/finish",
            )
            if data:
                st.session_state.workflow_step = "results"
                st.rerun()
        return

    st.progress(
        min(state["answered_count"] / max(state["question_count"], 1), 1.0),
        text=f"Interview progress: {state['answered_count']} of {state['question_count']}",
    )
    if status == "COMPLETED":
        st.session_state.workflow_step = "results"
        st.rerun()
    if status == "ERROR" and not state.get("pending_evaluation"):
        st.error("An evaluation failed. Your answer was preserved, but the report cannot publish it as a valid score.")
    elif state.get("current_question"):
        current = state["current_question"]
        if state.get("pending_evaluation"):
            st.warning("Your answer was saved, but evaluation failed. Retry evaluation below.")
        st.markdown(f"### Question {current['sequence']} of {state['question_count']}")
        st.markdown(current["text"])
        if state["mode"] == "video":
            st.caption("Microphone is unavailable in the default text fallback; browser audio requires a verified provider.")

        answer_key = f"answer-{current['id']}"
        if answer_key not in st.session_state:
            st.session_state[answer_key] = current.get("answer", "")
        answer = st.text_area("Your answer", key=answer_key, max_chars=10000)
        submission_id = f"{session_id}-{current['id']}"

        if st.button(
            "Retry evaluation" if state.get("pending_evaluation") else "Submit answer",
            type="primary",
            key=f"submit-{current['id']}",
        ):
            if not answer.strip() and not state.get("pending_evaluation"):
                st.error("Enter an answer or use Skip question.")
            else:
                data = api_once(
                    f"answer:{submission_id}",
                    "POST",
                    f"/api/sessions/{session_id}/answers",
                    json={
                        "question_id": current["id"],
                        "answer": answer,
                        "submission_id": submission_id,
                    },
                )
                if data:
                    if data.get("status") == "COMPLETED":
                        st.session_state.workflow_step = "results"
                    st.rerun()
        if st.button("Skip question", key=f"skip-{current['id']}"):
            data = api_once(
                f"answer:{submission_id}",
                "POST",
                f"/api/sessions/{session_id}/answers",
                json={
                    "question_id": current["id"],
                    "answer": "",
                    "submission_id": submission_id,
                    "skipped": True,
                },
            )
            if data:
                if data.get("status") == "COMPLETED":
                    st.session_state.workflow_step = "results"
                st.rerun()
        if state.get("pending_evaluation"):
            st.info("Retry the saved answer evaluation before ending the interview.")
        if st.button(
            "End interview early",
            key="finish_early",
            disabled=state.get("pending_evaluation", False),
        ):
            data = api_once(
                f"finish:{session_id}",
                "POST",
                f"/api/sessions/{session_id}/finish",
            )
            if data:
                st.session_state.workflow_step = "results"
                st.rerun()
    else:
        st.success("All planned questions have been answered.")
        if st.button("View results", type="primary", key="finish_interview"):
            data = api_once(
                f"finish:{session_id}",
                "POST",
                f"/api/sessions/{session_id}/finish",
            )
            if data:
                st.session_state.workflow_step = "results"
                st.rerun()


def render_results_step(session_id: str, mode: str | None):
    if mode == "video":
        st.subheader("4. Interview complete")
        st.success("Your video interview is done.")
        st.info(
            "The avatar conversation is hosted by Beyond Presence and is not included in this app’s transcript or score."
        )
    else:
        st.subheader("4. Interview results")
    report = st.session_state.report_cache.get(session_id)
    if mode != "video" and report is None:
        report = api("GET", f"/api/sessions/{session_id}/report")
        if report and report.get("status") == "completed":
            st.session_state.report_cache[session_id] = report
    if mode != "video" and report and report["status"] == "completed":
        st.metric("Overall score", f"{report['overall_score']:.1f} / 100")
        st.write(f"**Band:** {report['band'].replace('_', ' ').title()}  ")
        st.write(f"**Coverage:** {report['coverage']:.0f}%")
        if report["summary"]["incomplete"]:
            st.warning("Incomplete report: the interview ended before all questions were asked.")
        strengths, study_topics = st.columns(2)
        with strengths:
            st.markdown("**Strengths**")
            for item in report["summary"]["strengths"] or ["Keep practicing with concrete examples"]:
                st.write(f"- {item}")
        with study_topics:
            st.markdown("**Recommended study topics**")
            for item in report["summary"]["improvement_plan"]:
                st.write(f"- {item}")

        for item in report["questions"]:
            with st.expander(f"Question {item['question_id']} - {item['score']:.1f}/100"):
                st.write(item["question"])
                st.write("**Evidence:**", item["evidence"])
                st.write("**Feedback:**", item["feedback"]["feedback"])
                if item["feedback"]["missing_concepts"]:
                    st.write("**Missing concepts:**", ", ".join(item["feedback"]["missing_concepts"]))
                st.write("**Improved answer outline:**", item["feedback"]["improved_answer_outline"])
                st.json(item["dimensions"])
    elif mode != "video" and report:
        st.info(report.get("message", "The report is not ready yet."))

    st.divider()
    if st.button("Delete session", key="delete_session"):
        data = api_once(
            f"delete:{session_id}",
            "DELETE",
            f"/api/sessions/{session_id}",
        )
        if data:
            st.session_state.api_state = {}
            st.session_state.workflow_step = "setup"
            st.session_state.completed_api_actions.clear()
            st.session_state.report_cache.pop(session_id, None)
            st.success("Session and associated data deleted")
            st.rerun()
    if mode != "video" and report and report["status"] == "completed" and st.button("Export report JSON", key="export_report"):
        st.download_button(
            "Download report",
            json.dumps(report, indent=2),
            file_name="ai-interviewer-report.json",
            mime="application/json",
        )


st.title("AI Interviewer")
st.caption("Resume-aware, evidence-based mock interview coaching")

session_id = st.session_state.api_state.get("id")
if not session_id:
    st.subheader("1. Candidate setup")
    with st.form("setup"):
        name = st.text_input("Candidate name")
        role = st.selectbox("Target role", TECH_ROLES, index=TECH_ROLES.index("Data Analyst"))
        consent = st.checkbox("I consent to sending my resume and interview transcript to the configured provider")
        submitted = st.form_submit_button("Create session")
    if submitted:
        if not name.strip() or not role.strip():
            st.error("Name and role are required")
        elif not consent:
            st.error("Consent is required")
        else:
            data = api_once(
                f"create-session:{hashlib.sha256(f'{name.strip()}:{role.strip()}'.encode()).hexdigest()}",
                "POST",
                "/api/sessions",
                json={"candidate_name": name, "role": role, "consent": True},
            )
            if data:
                st.session_state.api_state = {"id": data["id"], "access_token": data["access_token"]}
                st.session_state.workflow_step = "resume"
                st.rerun()
else:
    state = load_session()
    if state:
        if state["status"] == "COMPLETED":
            st.session_state.workflow_step = "results"
        elif state["status"] in ("IN_PROGRESS", "ERROR"):
            st.session_state.workflow_step = "interview"
        elif state.get("resume_status") == "confirmed":
            st.session_state.workflow_step = "interview"
        elif st.session_state.workflow_step in ("setup", "interview", "results"):
            st.session_state.workflow_step = "resume"

        step = st.session_state.workflow_step
        if step == "resume":
            render_resume_step(session_id, state)
        elif step == "interview":
            render_interview_step(session_id, state)
        elif step == "results":
            render_results_step(session_id, state.get("mode"))
        else:
            st.error("The interview workflow is in an invalid state. Refresh the page to continue.")
