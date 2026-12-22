WEIGHTS = {
    "technical_correctness": 0.40,
    "relevance": 0.25,
    "depth": 0.20,
    "clarity": 0.15,
}


def question_score(dimensions: dict[str, int]) -> float:
    for name in WEIGHTS:
        value = dimensions.get(name)
        if not isinstance(value, int) or value < 0 or value > 5:
            raise ValueError("Invalid rubric dimensions")
    return round(100 * sum(WEIGHTS[name] * dimensions[name] / 5 for name in WEIGHTS), 2)


def score_band(score: float) -> str:
    if score >= 85:
        return "strong"
    if score >= 70:
        return "good"
    if score >= 50:
        return "developing"
    return "needs practice"
