# Phase 1 audit — 22 December 2026

## Verified baseline

- The supplied project already contained a FastAPI API, Streamlit interface, SQLite models, PDF extraction, a Groq adapter and 15 tests.
- A fresh Python 3.11 environment installed the declared dependencies successfully with `pip check` reporting no broken requirements.
- The repaired suite passes **19 tests**. It covers health, authorization, deletion, PDF handling, resume confirmation, pasted-text recovery, five-question flow, duplicate answer handling, retry after an evaluation outage, scoring arithmetic, structured Groq validation and offline/demo behavior.

## Fixed in this phase

| Area | Finding | Repair |
|---|---|---|
| Offline mode | No API key produced empty resume data, repeated generic questions and the same demo score for every non-empty answer. | Added a transparent local extractor, varied role/resume-aware prompts and heuristic feedback that rewards demonstrated concepts and structure. All output remains reviewable and explicitly non-hiring-grade. |
| Resume flow | An interview could start before the user reviewed/confirmed extracted information; scanned PDFs advertised pasted-text recovery but did not provide it. | Successful, non-empty analysis is now saved and confirmed automatically, with optional resume edits; scanned PDFs remain unconfirmed and keep the pasted-text recovery path. |
| Interview integrity | Provider-selected question IDs were used as database IDs; whitespace answers were accepted as scored answers. | Use server-owned question IDs and require an answer or an explicit skip. |
| Video UX | Selecting video repeatedly called an endpoint that is deliberately unsupported, causing avoidable errors. | Removed the premature provider call and show an explicit typed-text fallback notice. The endpoint remains provider-gated. |
| Setup | README referred to a missing `.env.example`; the frontend's direct `requests` dependency was indirect; unbounded PyMuPDF versions introduced breaking API changes. | Added safe environment defaults, declared `requests`, and constrained PyMuPDF to the supported 1.x line. |

## Still intentionally out of scope for Phase 1

- No real live-avatar/video or speech-to-text transport is implemented. The video endpoint correctly responds that verified provider integration is required.
- Adaptive follow-up questions, job-description matching, interview analytics/history, recruiter workflows, production authentication, rate limiting and deployment are later phases.
- SQLite plus a localhost-only CORS policy are appropriate for local development, not a multi-user public deployment.
- Groq outputs are schema-validated and retried for malformed JSON, but their assessment quality still needs a manually graded benchmark before it is presented as reliable.

## Suggested next phase

Implement job-description matching plus adaptive follow-ups on the existing text-interview engine, then record attempt history and analytics before pursuing the video integration.
