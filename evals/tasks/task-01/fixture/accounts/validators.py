import re

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(raw: str) -> str:
    """Trim and lower-case an address; raise ValueError if it is not one."""
    email = raw.strip().lower()
    if not _EMAIL.match(email):
        raise ValueError(f"invalid email: {raw!r}")
    return email
