"""Bounded response-file expansion with an argument provenance ledger."""

import hashlib
import stat
from dataclasses import dataclass
from pathlib import Path

DIALECTS = ("gcc13", "gcc15")
SPACE = " \t\r\n\v\f"


@dataclass(frozen=True)
class Limits:
    file_bytes: int = 1024 * 1024
    total_bytes: int = 8 * 1024 * 1024
    files: int = 256
    depth: int = 16
    arguments: int = 10000
    argument_bytes: int = 65536


DEFAULT_LIMITS = Limits()


class TraceError(ValueError):
    def __init__(self, code, message, origin, via=()):
        super().__init__(message)
        self.finding = {"code": code, "message": message, "origin": origin, "via": list(via)}


def tokenize(data, path, dialect, limits=DEFAULT_LIMITS):
    """Lex two explicitly named GCC quoting profiles, without shell expansion.

    Locations count LF-delimited lines, Unicode code points and zero-based UTF-8
    byte offsets. This strict preflight rejects unmatched quotes, dangling escapes,
    BOM and NUL instead of reproducing permissive compiler truncation.
    """
    if dialect not in DIALECTS:
        raise ValueError("Choose dialect gcc13 or gcc15")
    initial = {"path": path, "line": 1, "column": 1, "byte_offset": 0}
    if len(data) > limits.file_bytes:
        raise TraceError("RP006", "Response file exceeds the byte limit", initial)
    if data.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        raise TraceError("RP004", "BOM is unsupported; use UTF-8 without BOM", initial)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TraceError("RP004", "Response file is not UTF-8", initial) from exc
    tokens = []
    line = column = 1
    byte_offset = i = 0
    start = None
    quote = None
    value = []
    value_bytes = 0

    def finish():
        if len(tokens) >= limits.arguments:
            raise TraceError("RP006", "Argument count limit exceeded", start)
        tokens.append({"value": "".join(value), "origin": dict(start)})

    while i < len(text):
        char = text[i]
        here = {"path": path, "line": line, "column": column, "byte_offset": byte_offset}
        if char == "\0":
            raise TraceError("RP004", "NUL would truncate compiler input", here)
        consumed = char
        emitted = None
        if quote is None and char in SPACE:
            if start is not None:
                finish()
                start, value, value_bytes = None, [], 0
        else:
            if start is None:
                start = here
            after = text[i + 1] if i + 1 < len(text) else None
            escaping = char == "\\" and (
                dialect == "gcc13"
                or (quote != "'" and (quote != '"' or after is None or after in '$`"\\\n'))
            )
            if escaping:
                if after is None:
                    raise TraceError("RP005", "Dangling backslash at end of file", here)
                if after == "\0":
                    raise TraceError("RP004", "NUL would truncate compiler input", here)
                consumed += after
                if not (dialect == "gcc15" and after == "\n"):
                    emitted = after
            elif char in "\"'" and quote in (None, char):
                quote = char if quote is None else None
            else:
                emitted = char
        if emitted is not None:
            value.append(emitted)
            value_bytes += len(emitted.encode("utf-8"))
            if value_bytes > limits.argument_bytes:
                raise TraceError("RP006", "Single argument byte limit exceeded", start)
        for part in consumed:
            if part == "\n":
                line, column = line + 1, 1
            else:
                column += 1
            byte_offset += len(part.encode("utf-8"))
        i += len(consumed)
    if quote is not None:
        raise TraceError("RP005", "Unclosed quote", start)
    if start is not None:
        finish()
    return tokens


def trace_response(entry, *, cwd, root=None, dialect, limits=DEFAULT_LIMITS):
    """Expand a response file under an explicit compiler cwd and bounded root.

    Nested @files resolve against cwd, NOT the including file's directory.
    Repeated includes are expanded repeatedly; only active-stack cycles are errors.
    """
    if dialect not in DIALECTS:
        raise ValueError("Choose dialect gcc13 or gcc15")
    if any(getattr(limits, key) < 1 for key in limits.__dataclass_fields__):
        raise ValueError("All limits must be positive")
    cwd = Path(cwd).resolve(strict=True)
    root = Path(root).resolve(strict=True) if root is not None else cwd
    if not cwd.is_dir() or not root.is_dir() or not cwd.is_relative_to(root):
        raise ValueError("cwd must be a directory within root")
    report = {
        "schema_version": 1,
        "dialect": dialect,
        "complete": False,
        "root": str(root),
        "cwd": str(cwd),
        "entry": str(entry),
        "arguments": [],
        "files": [],
        "findings": [],
    }
    total_bytes = 0
    active = []

    def expand(name, via, origin):
        nonlocal total_bytes
        try:
            file = (cwd / name).resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise TraceError("RP001", f"Cannot resolve response path: {exc}", origin, via) from exc
        if not file.is_relative_to(root):
            raise TraceError("RP003", "Response path resolves outside root", origin, via)
        if file in active:
            raise TraceError("RP002", "Recursive response-file include cycle", origin, via)
        if len(active) >= limits.depth or len(report["files"]) >= limits.files:
            raise TraceError("RP006", "Include depth or file-visit limit exceeded", origin, via)
        try:
            if not stat.S_ISREG(file.stat().st_mode):
                raise TraceError("RP001", "Response path is not a regular file", origin, via)
            with file.open("rb") as stream:
                data = stream.read(limits.file_bytes + 1)
        except OSError as exc:
            raise TraceError("RP001", f"Cannot read response file: {exc}", origin, via) from exc
        total_bytes += len(data)
        if len(data) > limits.file_bytes or total_bytes > limits.total_bytes:
            raise TraceError("RP006", "Response-file byte budget exceeded", origin, via)
        relative = file.relative_to(root).as_posix()
        report["files"].append(
            {
                "path": relative,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "via": list(via),
            }
        )
        try:
            tokens = tokenize(data, relative, dialect, limits)
        except TraceError as exc:
            exc.finding["via"] = list(via)
            raise
        active.append(file)
        try:
            for token in tokens:
                value = token["value"]
                if value.startswith("@"):
                    reference = {**token["origin"], "reference": value}
                    if value == "@":
                        raise TraceError("RP001", "Empty response-file name", token["origin"], via)
                    expand(value[1:], [*via, reference], token["origin"])
                else:
                    if len(report["arguments"]) >= limits.arguments:
                        raise TraceError(
                            "RP006", "Expanded argument count exceeded", token["origin"], via
                        )
                    report["arguments"].append(
                        {"index": len(report["arguments"]), **token, "via": list(via)}
                    )
        finally:
            active.pop()

    try:
        expand(entry, [], {"path": str(entry), "line": 1, "column": 1, "byte_offset": 0})
    except TraceError as exc:
        report["findings"].append(exc.finding)
        # An incomplete prefix is not an argument vector and must not be mistaken for one.
        report["arguments"] = []
    else:
        report["complete"] = True
    report["total_bytes_read"] = total_bytes
    return report
