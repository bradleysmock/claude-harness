BANDS = ((90, "A"), (80, "B"), (70, "C"), (60, "D"))


def letter_grade(score: float) -> str:
    """Letter for a 0-100 score; a score is rounded half up before banding."""
    if not 0 <= score <= 100:
        raise ValueError("score must be between 0 and 100")
    rounded = int(score + 0.5)
    for floor, letter in BANDS:
        if rounded >= floor:
            return letter
    return "D"
