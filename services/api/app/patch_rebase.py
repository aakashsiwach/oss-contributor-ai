"""Re-anchor a model-written diff on the exact files the model was shown.

Models get hunk line numbers and counts wrong. ``git apply`` rejects wrong counts but
accepts a wrong start line by searching for the context, while pull request creation
applies hunks at the stated line. Locating each hunk in the pinned source and then
regenerating the diff makes every later consumer agree on the same change.
"""

import difflib
import re
from dataclasses import dataclass, field

_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")
_SECTION_PREFIXES = ("diff --git ", "index ", "new file mode ", "deleted file mode ")
_NO_NEWLINE = "\\ No newline at end of file\n"


class PatchMismatchError(ValueError):
    """The diff does not correspond to the repository files at the pinned commit."""


@dataclass(frozen=True)
class SourceContext:
    """Repository files read at the pinned commit for one coding run."""

    files: dict[str, str] = field(default_factory=dict)
    omitted: dict[str, str] = field(default_factory=dict)
    existing: frozenset[str] = frozenset()
    # In-scope paths that do not exist, so the plan can only mean to create them.
    missing: list[str] = field(default_factory=list)
    # False when GitHub shortened the listing, so ``existing`` is incomplete.
    listing_complete: bool = True

    def can_create_missing(self) -> bool:
        """Whether a missing path fits the repository layout, unlike an invented one."""
        if not self.listing_complete:
            return True
        top_level = {path.split("/", 1)[0] for path in self.existing if "/" in path}
        return any("/" not in path or path.split("/", 1)[0] in top_level for path in self.missing)


@dataclass
class _Hunk:
    start: int
    is_insertion: bool = False
    lines: list[str] = field(default_factory=list)


@dataclass
class _FilePatch:
    old: str | None
    new: str | None
    hunks: list[_Hunk] = field(default_factory=list)


def split_lines(text: str) -> list[str]:
    """Split on newlines only, as git does.

    ``str.splitlines`` also breaks on form feeds and Unicode separators, which shifts every
    later line number in a file that contains one.
    """
    normalized = text.replace("\r\n", "\n")
    return normalized.removesuffix("\n").split("\n") if normalized else []


def _header_path(line: str) -> str | None:
    raw = line[4:].split("\t", 1)[0].strip()
    if raw == "/dev/null":
        return None
    return raw[2:] if raw.startswith(("a/", "b/")) else raw


def _parse(diff_text: str) -> list[_FilePatch]:
    patches: list[_FilePatch] = []
    current: _FilePatch | None = None
    lines = split_lines(diff_text)
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if line.startswith("--- ") and idx + 1 < len(lines) and lines[idx + 1].startswith("+++ "):
            current = _FilePatch(_header_path(line), _header_path(lines[idx + 1]))
            patches.append(current)
            idx += 2
            continue
        idx += 1
        if line.startswith(_SECTION_PREFIXES):
            current = None
        if current is None or line.startswith("\\"):
            continue
        header = _HUNK_HEADER.match(line)
        if header or line.startswith("@@"):
            current.hunks.append(
                _Hunk(int(header.group(1)), is_insertion=header.group(2) == "0")
                if header
                else _Hunk(1)
            )
        elif line == "" or line[0] in " +-":
            if not current.hunks:
                current.hunks.append(_Hunk(1))
            current.hunks[-1].lines.append(line)
        else:
            raise PatchMismatchError("The generated diff contains a malformed hunk line.")
    for patch in patches:
        for hunk in patch.hunks:
            # An empty line inside a hunk is blank context; at the end it is only spacing.
            while hunk.lines and hunk.lines[-1] == "":
                hunk.lines.pop()
    return patches


def _locate(source: list[str], old: list[str], *, cursor: int, expected: int) -> int | None:
    last = len(source) - len(old)
    for normalize in (str, str.rstrip):
        haystack = [normalize(line) for line in source]
        wanted = [normalize(line) for line in old]
        matches = [
            pos for pos in range(cursor, last + 1) if haystack[pos : pos + len(old)] == wanted
        ]
        if matches:
            return min(matches, key=lambda pos: abs(pos - expected))
    return None


def _apply(path: str, source: list[str], hunks: list[_Hunk]) -> list[str]:
    result: list[str] = []
    cursor = 0
    for hunk in hunks:
        old = [line[1:] for line in hunk.lines if not line.startswith("+")]
        if old:
            position = _locate(source, old, cursor=cursor, expected=max(hunk.start - 1, 0))
            if position is None:
                raise PatchMismatchError(
                    f"The generated diff does not match '{path}' at the pinned commit."
                )
        elif not source:
            position = 0
        elif hunk.is_insertion and cursor <= hunk.start <= len(source):
            position = hunk.start  # "@@ -N,0" inserts after line N.
        else:
            raise PatchMismatchError(
                f"The generated diff adds lines to '{path}' without context to place them."
            )
        result.extend(source[cursor:position])
        cursor = position
        for line in hunk.lines:
            if line.startswith("+"):
                result.append(line[1:])
                continue
            if not line.startswith("-"):
                result.append(source[cursor])
            cursor += 1
    result.extend(source[cursor:])
    return result


def _with_endings(lines: list[str], *, final_newline: bool) -> list[str]:
    ended = [f"{line}\n" for line in lines]
    if ended and not final_newline:
        ended[-1] = lines[-1]
    return ended


def rebase_patch(diff_text: str, context: SourceContext) -> str:
    """Return an equivalent diff with correct positions, or raise ``PatchMismatchError``."""
    seen: set[str] = set()
    output: list[str] = []
    for patch in _parse(diff_text):
        path = patch.new or patch.old
        if path is None or (patch.old and patch.new and patch.old != patch.new):
            raise PatchMismatchError("The generated diff renames a file, which is not supported.")
        if path in seen:
            raise PatchMismatchError(f"The generated diff lists '{path}' more than once.")
        seen.add(path)

        source_text = context.files.get(path)
        if source_text is None:
            if path in context.omitted or path in context.existing:
                reason = context.omitted.get(path, "not among the files sent")
                raise PatchMismatchError(
                    f"The generated diff edits '{path}', which the agent was not shown ({reason})."
                )
            if any(not line.startswith("+") for hunk in patch.hunks for line in hunk.lines):
                raise PatchMismatchError(
                    f"The generated diff edits '{path}', which does not exist at the pinned commit."
                )
        elif patch.old is None:
            raise PatchMismatchError(
                f"The generated diff creates '{path}', which already exists at the pinned commit."
            )

        before = split_lines(source_text or "")
        after = _apply(path, before, patch.hunks)
        if patch.new is None and after:
            raise PatchMismatchError(f"The generated diff only partly deletes '{path}'.")
        final_newline = not source_text or source_text.endswith("\n")
        changes = list(
            difflib.unified_diff(
                _with_endings(before, final_newline=final_newline),
                _with_endings(after, final_newline=final_newline),
                fromfile="/dev/null" if source_text is None else f"a/{path}",
                tofile="/dev/null" if patch.new is None else f"b/{path}",
            )
        )
        if not changes:
            raise PatchMismatchError(f"The generated diff makes no change to '{path}'.")
        for line in changes:
            output.append(line if line.endswith("\n") else f"{line}\n{_NO_NEWLINE}")
    if not output:
        raise PatchMismatchError("The coding model did not return a unified diff.")
    return "".join(output)
