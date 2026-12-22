from app.services.scoring import question_score, score_band


def test_known_rubric_score():
    assert question_score({
        "technical_correctness": 4,
        "relevance": 5,
        "depth": 3,
        "clarity": 4,
    }) == 81.0


def test_invalid_dimensions_rejected():
    try:
        question_score({"technical_correctness": 6, "relevance": 5, "depth": 3, "clarity": 4})
    except ValueError:
        return
    raise AssertionError("Invalid dimension should be rejected")


def test_score_bands():
    assert score_band(85) == "strong"
    assert score_band(70) == "good"
    assert score_band(50) == "developing"
    assert score_band(49) == "needs practice"
