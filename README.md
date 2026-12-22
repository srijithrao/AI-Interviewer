# AI Interviewer

AI Interviewer is a resume-aware mock interview platform built as a FastAPI backend with a Streamlit interface. It supports complete text interviews, embedded Beyond Presence video interviews, structured LLM adapters, local PDF parsing, SQLite persistence, scoring, and reports.

## Features

- Upload a PDF resume for local text extraction and structured analysis.
- Choose from curated technology roles and generate role-aware interview questions.
- Practice text interviews with answer evaluation, feedback, and a final report.
- Run an embedded Beyond Presence video interview and manually finish the session in the app.
- Keep sessions in SQLite and protect API routes with per-session tokens.

## Technology stack

- **Frontend:** Streamlit
- **Backend:** FastAPI and Pydantic
- **Database:** SQLite with SQLAlchemy
- **Resume parsing:** PyMuPDF
- **AI provider:** Groq when `GROQ_API_KEY` is configured; otherwise the local demo fallback is used
- **Video avatar:** Beyond Presence Managed Agent iframe

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

The default `LLM_PROVIDER=mock` configuration runs the app offline: it creates a reviewable local resume summary, a varied role/resume-aware question plan, and a transparent keyword/structure-based demo score. It is not a real hiring-grade assessment. To use Groq, set `LLM_PROVIDER=groq` and `GROQ_API_KEY`. The example model is `openai/gpt-oss-20b`; check Groq's current model availability for your account before changing it.

## Run

Terminal 1:

```bash
uvicorn app.main:app --reload --port 8000
```

Terminal 2:

```bash
streamlit run frontend/streamlit_app.py --server.port 8501
```

Open `http://localhost:8501`. API documentation is at `http://localhost:8000/docs`; health is at `http://localhost:8000/health`.

## Free cloud deployment

The root `render.yaml` configures separate free Render web services for FastAPI and Streamlit. Push this repository to GitHub, then create a Blueprint in Render from the repository. During setup, enter `GROQ_API_KEY` in Render's environment/secrets form; never put the key in GitHub or `render.yaml`. The video Agent ID is public configuration, not an API key.

Render's free web services can sleep after inactivity, and their local files are temporary. This demo uses SQLite, so cloud sessions can be lost when a service sleeps, restarts, or redeploys. The free tier is intended for demos, not production or long-term candidate data storage. Do not upload real resumes to a public demo.

## Architecture

```mermaid
flowchart TD
  U[Candidate browser] --> S[Streamlit UI]
  S --> A[FastAPI]
  S --> V[Beyond Presence Managed Agent iframe]
  A --> P[PyMuPDF]
  A --> O[Interview orchestrator]
  O --> L[Groq/mock LLM adapter]
  O --> D[(SQLite)]
```

## API authentication

Create a session with `POST /api/sessions`. Save the returned `access_token` and send it as `X-Session-Token` on subsequent requests. The token is never stored in plaintext.

## Environment

| Variable | Purpose |
|---|---|
| `GROQ_API_KEY` | Groq credential |
| `GROQ_MODEL` | Groq model ID; defaults to `openai/gpt-oss-20b` |
| `BEYOND_PRESENCE_AGENT_ID` | Managed Agent ID embedded in video mode |
| `DATABASE_URL` | SQLAlchemy database URL |
| `SESSION_TTL_HOURS` | Session lifetime |
| `LLM_PROVIDER` | `mock` or `groq` |
| `MAX_RESUME_MB` | PDF upload limit |
| `MAX_RESUME_PAGES` | PDF page limit |

PDF text is extracted locally with PyMuPDF before it is sent to Groq. The Groq adapter uses strict JSON Schema output when the configured model supports it, validates responses, retries malformed output once, and translates provider failures into actionable messages. Tests use synthetic provider behavior and do not send data to Groq.

Video mode embeds the configured Beyond Presence Managed Agent in the interview page. After ending the call in the embedded player, the candidate selects **Finish interview** to return to a completion screen. This mode does not generate text questions or an app score; the conversation is provider-hosted and is not included in this app's transcript or scoring. The `BEYOND_PRESENCE_AGENT_ID` is a non-secret setting. See the [Managed Agent quickstart](https://docs.bey.dev/get-started/quickstart/managed-agent) and [iframe embedding guide](https://docs.bey.dev/integrations/web/iframe-embedding).

After a PDF is analysed successfully, its validated summary is saved and confirmed automatically, and the app opens interview mode selection. The summary remains available in an optional collapsed edit section. If a PDF is scanned or extraction fails, retry the analysis or paste readable resume text. The final answer completes the interview and opens the results automatically.

Candidate setup uses a curated list of technology roles, and the API rejects unsupported role names instead of accepting arbitrary text.

## Testing

```bash
pytest -q
```

Synthetic tests cover rubric arithmetic, invalid dimensions, PDF parsing, malformed PDFs, health, consent, token authorization, deletion, and video-session completion without a scored report.

## Privacy

Resumes are parsed locally and raw PDF bytes are not stored. Session retention is configured through `SESSION_TTL_HOURS`. Candidate deletion removes the session and associated records. Provider data retention remains governed by provider policies.

## Known limitations

- The mock provider is for demos only; it is not a hiring-grade assessment. Real Groq access depends on API availability and account limits.
- Video calls are hosted by Beyond Presence. The candidate must click **Finish interview** after ending the call; this app does not receive the call transcript or score it.
- Render's free service sleeps and has ephemeral storage; SQLite sessions are not durable there.
- This project is a portfolio demo, not a production service for real candidate data.

## Sample report shape

```json
{
  "status": "completed",
  "overall_score": 81.0,
  "coverage": 100,
  "band": "good",
  "summary": {
    "band": "good",
    "strengths": [],
    "improvement_plan": ["Review missed concepts", "Add concrete examples"]
  }
}
```
