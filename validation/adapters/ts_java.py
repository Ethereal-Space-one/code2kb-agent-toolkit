"""Conservative fixed-commit candidates for UniApp/TypeScript and Java."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from pathlib import PurePosixPath
import re
import subprocess

from .uniapp_pages import parse_uniapp_pages, read_uniapp_manifest


MAX_FILES = 20000
MAX_BYTES = 1024 * 1024
SOURCE_SUFFIXES = {".ts", ".tsx", ".vue", ".js", ".jsx", ".java"}
TS_LITERAL = re.compile(r"\b(?:url|path)\s*:\s*(['\"`])([^'\"`\r\n]+)\1")
TS_DYNAMIC = re.compile(r"\b(?:url|path)\s*:\s*(?!\s*['\"`])([^,}\r\n]+)")
# ECMAScript WhiteSpace and LineTerminator characters, including those
# permitted between a literal and its following delimiter on the same line.
TS_WHITESPACE = re.compile(r"[ \t\r\n\f\v\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+")
TS_COMMENT_END = re.compile(r"\*/")
TS_LINE_END = re.compile(r"[\r\n\u2028\u2029]")
JAVA_MAPPING = re.compile(
    r"@\s*(?:org\.springframework\.web\.bind\.annotation\.)?"
    r"(?:Get|Post|Put|Patch|Delete|Request)Mapping\b"
)
# The alternatives consume an entire token, including unclosed comments/text
# blocks. Only the code view is searched for executable annotation names.
JAVA_NONCODE = re.compile(
    r'//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)|"""(?:\\[\s\S]|"(?!"")|[^"\\])*(?:"""|\Z)'
    r'|"(?:\\[^\n]|[^"\\\n])*(?:"|(?=\n|\Z))'
    r"|'(?:\\[^\n]|[^'\\\n])*(?:'|(?=\n|\Z))"
)
JAVA_LITERAL = re.compile(r'\s*(?:(?:value|path)\s*=\s*)?"([^"\\\n]+)"\s*')
METHOD = re.compile(r"\b(?:public|protected|private)\s+(?:static\s+)?[\w<>?,\[\].]+\s+([A-Za-z_][A-Za-z_0-9]*)\s*\(")


class CandidateError(ValueError):
    pass


def git(repo: str, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", repo, *args], capture_output=True, check=False)
    if result.returncode:
        raise CandidateError("固定提交无法读取")
    return result.stdout


def candidate(role: str, path: str, line: int, kind: str, expression: str, status: str) -> dict:
    return {
        "repository_id": role, "source_path": path, "line": line,
        "kind": kind, "expression": expression, "status": status,
        "anchor": f"{role}:{path}:{line}",
    }


def java_candidates(role: str, path: str, text: str):
    """Token-aware lexical scan, not Spring resolution or a Java compiler."""
    code, arguments = [], []
    last = 0
    for token in JAVA_NONCODE.finditer(text):
        prefix = text[last:token.start()]
        raw = token[0]
        blank = re.sub(r"[^\n]+", lambda m: " " * len(m[0]), raw)
        code.extend((prefix, blank))
        arguments.extend((prefix, blank if raw.startswith("/") else raw))
        last = token.end()
    code = "".join(code) + text[last:]
    arguments = "".join(arguments) + text[last:]
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    # Balance once; parentheses inside comments, chars and literals are masked.
    closed, stack = {}, []
    for paren in re.finditer(r"[()]", code):
        if paren[0] == "(":
            stack.append(paren.start())
        elif stack:
            closed[stack.pop()] = paren.start()
    for annotation in JAVA_MAPPING.finditer(code):
        pos = annotation.end()
        # Skip real whitespace/comments but don't leap over unrelated literals.
        while pos < len(arguments) and arguments[pos].isspace():
            pos += 1
        end = closed.get(pos)
        if end is None:
            expression = annotation[0]
            literal = None
        else:
            expression = arguments[pos + 1:end].strip()
            literal = JAVA_LITERAL.fullmatch(expression)
        static = literal is not None and not any(mark in literal[1] for mark in ("${", "#{"))
        yield candidate(role, path, bisect_right(starts, annotation.start()), "java_route",
                        literal[1] if static else expression or annotation[0],
                        "candidate" if static else "unresolved")
    for line, source in enumerate(code.split("\n"), start=1):
        for method in METHOD.finditer(source):
            yield candidate(role, path, line, "java_method", method[1], "candidate")


class TsLiteralBoundaries:
    """Find lexical suffix boundaries without repeatedly scanning comment text."""

    def __init__(self, text: str):
        self.text = text
        self.comments = [match.start() for match in TS_COMMENT_END.finditer(text)]
        self.lines = [match.start() for match in TS_LINE_END.finditer(text)]
        self.cache: dict[int, bool] = {}

    def complete(self, end: int) -> bool:
        # A cast, addition, property access or another continuation is
        # unresolved even when the first operand is a quoted string. Jump
        # directly to comment ends; cache shared trivia suffixes so repeated
        # lexical matches inside a long comment cannot trigger quadratic scans.
        text = self.text
        visited = []
        while end not in self.cache:
            visited.append(end)
            if match := TS_WHITESPACE.match(text, end):
                end = match.end()
                continue
            if text.startswith("//", end):
                index = bisect_left(self.lines, end + 2)
                end = self.lines[index] if index < len(self.lines) else len(text)
                continue
            if text.startswith("/*", end):
                index = bisect_left(self.comments, end + 2)
                if index < len(self.comments):
                    end = self.comments[index] + 2
                    continue
            self.cache[end] = end == len(text) or text[end] in ",};"
            break
        result = self.cache[end]
        self.cache.update((position, result) for position in visited)
        return result


def scan(repository_id: str, repository: dict, *, uniapp_manifest: str | None = None,
         scope: str | None = None) -> dict:
    repo, revision = repository["path"], repository["commit"]
    commit = git(repo, "rev-parse", "--verify", f"{revision}^{{commit}}").decode("ascii").strip()
    entries = [value for value in git(repo, "ls-tree", "--full-name", "-r", "-l", "-z", commit).split(b"\0") if value]
    if scope:
        selected = []
        for entry in entries:
            try:
                _, encoded_path = entry.split(b"\t", 1)
                path = encoded_path.decode("utf-8")
            except (ValueError, UnicodeError) as exc:
                raise CandidateError("Git 文件目录包含无效记录") from exc
            if path == scope or path.startswith(scope.rstrip("/") + "/"):
                selected.append(entry)
        entries = selected
    if len(entries) > MAX_FILES:
        raise CandidateError("固定提交文件数量超过候选扫描上限")
    results = []
    attempted, scanned, skipped = 0, 0, Counter()
    for entry in entries:
        try:
            descriptor, encoded_path = entry.split(b"\t", 1)
            mode, kind, _, size = descriptor.decode("ascii").split()
            path = encoded_path.decode("utf-8")
        except (ValueError, UnicodeError) as exc:
            raise CandidateError("Git 文件目录包含无效记录") from exc
        if PurePosixPath(path).suffix not in SOURCE_SUFFIXES:
            continue
        attempted += 1
        if mode not in {"100644", "100755"} or kind != "blob":
            skipped["non_regular"] += 1
            continue
        if int(size) > MAX_BYTES:
            skipped["oversized"] += 1
            continue
        raw = git(repo, "show", f"{commit}:{path}")
        if b"\0" in raw:
            skipped["binary"] += 1
            continue
        try:
            # Match snapshot/verifier physical lines, not Unicode display separators.
            lines = [line.decode("utf-8") for line in raw.splitlines()]
        except UnicodeError:
            skipped["non_utf8"] += 1
            continue
        scanned += 1
        if path.endswith(".java"):
            results.extend(java_candidates(repository_id, path, "\n".join(lines)))
            continue
        boundaries = TsLiteralBoundaries("\n".join(lines))
        offset = 0
        for number, line in enumerate(lines, start=1):
            for match in TS_LITERAL.finditer(line):
                dynamic_template = match[1] == "`" and "${" in match[2]
                static = (not dynamic_template and "\\" not in match[2]
                          and boundaries.complete(offset + match.end()))
                results.append(candidate(repository_id, path, number, "typescript_path", match[2], "candidate" if static else "unresolved"))
            for match in TS_DYNAMIC.finditer(line):
                results.append(candidate(repository_id, path, number, "typescript_dynamic_path", match[1].strip(), "unresolved"))
            offset += len(line) + 1
    if uniapp_manifest:
        uniapp_manifest, manifest_text = read_uniapp_manifest({**repository, "commit": commit}, uniapp_manifest)
        routes = parse_uniapp_pages(manifest_text, uniapp_manifest)
        manifest_lines = manifest_text.split("\n")
        for route in sorted(routes):
            parts = route.split("/")
            line_number = None
            for offset in range(len(parts)):
                needle = "/".join(parts[offset:])
                matches = [number for number, line in enumerate(manifest_lines, 1) if f'"{needle}"' in line]
                if len(matches) == 1:
                    line_number = matches[0]
                    break
            if line_number is None:
                results.append(candidate(repository_id, uniapp_manifest, 1, "uniapp_route", route, "unresolved"))
            else:
                results.append(candidate(repository_id, uniapp_manifest, line_number, "uniapp_route", route, "candidate"))
    results.sort(key=lambda item: (item["source_path"], item["line"], item["kind"], item["expression"]))
    return {
        "schema_version": "0.1", "repository_id": repository_id, "commit": commit,
        "capability": "deterministic_candidates_only", "candidates": results,
        "coverage": {"attempted_files": attempted, "scanned_files": scanned, "skipped": dict(sorted(skipped.items()))},
        "unresolved": sum(item["status"] == "unresolved" for item in results),
    }
