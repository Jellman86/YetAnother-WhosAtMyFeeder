"""Match a batch of names the way SQLite's LOWER() matches one."""

import string

# SQLite takes a limited number of parameters in one statement.
NAMES_PER_READ = 300

_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def sqlite_lower(name: str) -> str:
    """SQLite's LOWER(): it folds ASCII letters only, so Python's own lower() would match other rows."""
    return name.translate(_ASCII_LOWER)
