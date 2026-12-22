import json
import httpx
import pytest
from groq import APIStatusError

from app.services.groq_adapter import LLMAdapter
from app.services.scoring import question_score


def adapter_with_responses(responses):
    adapter = LLMAdapter.__new__(LLMAdapter)
    adapter.client = object()
    adapter.model = "test-model"
    calls = []

    def completion(system, user, response_schema=None):
        calls.append(system)
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    adapter._json_completion = completion
    return adapter, calls


def valid_evaluation():
    return {
        "dimensions": {
            "technical_correctness": 4,
            "relevance": 5,
            "depth": 3,
            "clarity": 4,
        },
        "evidence": "Explained SQL grouping.",
        "feedback": "Good reasoning.",
        "missing_concepts": [],
        "improved_answer_outline": "Add a concrete example.",
    }


def test_evaluation_normalizes_flat_dimension_output():
    result = valid_evaluation()
    dimensions = result.pop("dimensions")
    result.update(dimensions)
    adapter, _ = adapter_with_responses([result])

    evaluated = adapter.evaluate_answer("SQL question", ["grouping"], "Use GROUP BY")

    assert evaluated["dimensions"] == dimensions


def test_invalid_evaluation_retried_once():
    adapter, calls = adapter_with_responses([
        {"feedback": "Incomplete response"},
        valid_evaluation(),
    ])

    evaluated = adapter.evaluate_answer("SQL question", ["grouping"], "Use GROUP BY")

    assert evaluated["dimensions"]["relevance"] == 5
    assert len(calls) == 2
    assert "previous response" in calls[1]


def test_invalid_rating_rejected_after_retry():
    invalid = valid_evaluation()
    invalid["dimensions"]["depth"] = 6
    adapter, calls = adapter_with_responses([invalid, invalid.copy()])

    with pytest.raises(ValueError, match="after one retry"):
        adapter.evaluate_answer("SQL question", ["grouping"], "Use GROUP BY")
    assert len(calls) == 2


def test_invalid_json_retried_once():
    adapter, _ = adapter_with_responses([valid_evaluation()])
    original_completion = adapter._json_completion
    attempts = 0

    def malformed_once(system, user, response_schema=None):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise json.JSONDecodeError("invalid", "", 0)
        return original_completion(system, user, response_schema)

    adapter._json_completion = malformed_once
    result = adapter.evaluate_answer("SQL question", ["grouping"], "Use GROUP BY")

    assert result["dimensions"]["relevance"] == 5
    assert attempts == 2


def test_groq_json_validation_error_retried_once():
    response = httpx.Response(
        400,
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    provider_error = APIStatusError(
        "Synthetic JSON validation failure",
        response=response,
        body={"error": {"code": "json_validate_failed"}},
    )
    adapter, calls = adapter_with_responses([provider_error, valid_evaluation()])

    evaluated = adapter.evaluate_answer("SQL question", ["grouping"], "Use GROUP BY")

    assert evaluated["dimensions"]["relevance"] == 5
    assert len(calls) == 2
    assert "failed JSON validation" in calls[1]


def test_offline_mode_extracts_resume_and_varied_questions():
    adapter = LLMAdapter.__new__(LLMAdapter)
    adapter.client = None
    adapter.model = "offline-demo"

    summary = adapter.extract_resume(
        "B.Tech in Computer Science\nSkills: Python, SQL, FastAPI\nProject: Sales dashboard application"
    )
    assert {"Python", "SQL", "FastAPI"}.issubset(summary["skills"])
    assert summary["projects"]

    questions = adapter.generate_questions("Data Analyst", "beginner", summary, 5)
    assert len({item["question"] for item in questions}) == 5
    assert {item["category"] for item in questions} >= {
        "role fundamentals",
        "practical scenario",
        "resume/project",
        "behavioral",
    }


def test_offline_feedback_rewards_specific_structured_answers():
    adapter = LLMAdapter.__new__(LLMAdapter)
    adapter.client = None
    adapter.model = "offline-demo"
    concepts = ["SQL", "validation", "result"]

    vague = adapter.evaluate_answer("Explain your approach", concepts, "I know the topic.")
    specific = adapter.evaluate_answer(
        "Explain your approach",
        concepts,
        "First, I use SQL to join and aggregate the source tables. I validate row counts and null values before sharing the dashboard. For example, I compared the result with a trusted monthly report, explained the assumptions to stakeholders, and documented the result.",
    )

    assert question_score(specific["dimensions"]) > question_score(vague["dimensions"])
    assert specific["missing_concepts"] == []
