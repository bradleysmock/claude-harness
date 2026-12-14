def title_case(text: str) -> str:
    """Capitalise each whitespace-separated word."""
    return " ".join(word.capitalize() for word in text.split())
