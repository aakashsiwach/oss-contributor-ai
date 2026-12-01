"""Translate structured discovery filters into GitHub search qualifiers.

Every value is validated against a strict pattern before it is appended, so a filter
can never inject extra qualifiers into the user's query.
"""

import re
from datetime import date

LANGUAGE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9+#. -]{0,49}$"
TOPIC_PATTERN = r"^[a-z0-9][a-z0-9-]{0,49}$"
REPOSITORY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$"
LABEL_MAX_LENGTH = 50
MAX_LABELS = 5

_LABEL_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f"\\]')


def validate_label(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Labels must not be empty.")
    if len(cleaned) > LABEL_MAX_LENGTH:
        raise ValueError(f"Labels must be at most {LABEL_MAX_LENGTH} characters.")
    if _LABEL_FORBIDDEN.search(cleaned):
        raise ValueError("Labels must not contain quotes, backslashes, or control characters.")
    return cleaned


def validate_labels(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    if len(values) > MAX_LABELS:
        raise ValueError(f"At most {MAX_LABELS} labels may be supplied.")
    return list(dict.fromkeys(validate_label(value) for value in values))


def _quote(value: str) -> str:
    return f'"{value}"' if any(ch.isspace() for ch in value) else value


def _join(query: str, qualifiers: list[str]) -> str:
    return " ".join([query, *qualifiers]) if qualifiers else query


def build_repository_query(
    query: str,
    *,
    language: str | None = None,
    topic: str | None = None,
    min_stars: int | None = None,
    pushed_after: date | None = None,
    exclude_archived: bool = False,
) -> str:
    qualifiers: list[str] = []
    if language:
        qualifiers.append(f"language:{_quote(language.strip())}")
    if topic:
        qualifiers.append(f"topic:{topic}")
    if min_stars is not None:
        qualifiers.append(f"stars:>={min_stars}")
    if pushed_after is not None:
        qualifiers.append(f"pushed:>={pushed_after.isoformat()}")
    if exclude_archived:
        qualifiers.append("archived:false")
    return _join(query, qualifiers)


def build_issue_query(
    query: str,
    *,
    language: str | None = None,
    labels: list[str] | None = None,
    repository: str | None = None,
    no_assignee: bool = False,
    updated_after: date | None = None,
) -> str:
    qualifiers: list[str] = []
    if language:
        qualifiers.append(f"language:{_quote(language.strip())}")
    for label in labels or []:
        qualifiers.append(f"label:{_quote(label)}")
    if repository:
        qualifiers.append(f"repo:{repository}")
    if no_assignee:
        qualifiers.append("no:assignee")
    if updated_after is not None:
        qualifiers.append(f"updated:>={updated_after.isoformat()}")
    return _join(query, qualifiers)
