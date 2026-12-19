"""AG-UI JSON Patch guard: strict `/modules/*` whitelist, protected-field denylist, safe RFC 6902 apply.

Dependency-free on purpose (imported by `engine.schemas`, so it must not import other engine modules).

Security model
--------------
Stage 3 is an LLM. Its patches are *untrusted input* that will be streamed to browsers / WeChat clients and
applied there. A naive `path.startswith("/modules/")` check is not enough:

* ``/modules/../user/quota`` or ``/modules/%2e%2e`` style traversal tokens;
* ``/modules/notebook/__proto__/isAdmin`` (JS prototype pollution on the client);
* ``/modules/step1_locks/...`` (would silently override the immutable Stage 1a first-screen locks);
* ``/modules/step2_dissection/forks/0/sentence_ids`` (would break the zero-drift physical anchor contract);
* ``/modules/brand_new_module`` (would make the client render unknown, unvalidated state).

All of these are rejected here deterministically, before any patch reaches the client.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

# Modules Stage 3 may touch. `step1_locks` is deliberately absent: Stage 1a output is immutable once streamed.
PATCHABLE_MODULES: frozenset[str] = frozenset(
    {"step1_blueprint", "step2_dissection", "notebook", "summary_practice", "step6_transfer"}
)
# Every module name that may exist under /modules (patchable or not).
KNOWN_MODULES: frozenset[str] = PATCHABLE_MODULES | {"step1_locks", "step1_truth", "stage0_prompt"}

ALLOWED_OPS: frozenset[str] = frozenset({"replace", "add"})

# Field names whose subtree is owned by deterministic code (anchors / closed-set IDs / routing).
PROTECTED_FIELD_TOKENS: frozenset[str] = frozenset(
    {
        "mode",
        "sentence_ids",
        "sentence_id",
        "backfilled_paragraphs",
        "exact_quote",
        "selectedConceptIds",
        "sourceDomain",
        "categoryId",
        "id",
    }
)
# `lockedLockRefinements/<i>/phrase` would rename a Stage 1a lock phrase -> forbidden. Notes stay patchable.
_PROTECTED_REGEXES: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/modules/step1_blueprint/lockedLockRefinements/\d+/phrase$"),
    re.compile(r"^/modules/step1_blueprint/lockedLockRefinements(?:/-)?$"),
    re.compile(r"^/modules/notebook/concepts/\d+/term$"),
)

_FORBIDDEN_TOKENS: frozenset[str] = frozenset({"", ".", "..", "__proto__", "prototype", "constructor"})
_TOKEN_RE = re.compile(r"^(?:[A-Za-z0-9_\-]+|\d+|-)$")
MAX_PATCH_VALUE_CHARS = 12_000
MAX_PATCHES = 24


class PatchRejected(ValueError):
    """Raised when an audit patch violates the AG-UI whitelist."""


def parse_json_pointer(path: str) -> list[str]:
    """Parse an RFC 6901 pointer into unescaped reference tokens."""
    if not isinstance(path, str) or not path.startswith("/"):
        raise PatchRejected(f"JSON pointer must start with '/': {path!r}")
    return [tok.replace("~1", "/").replace("~0", "~") for tok in path[1:].split("/")]


def validate_patch_path(path: str) -> str:
    """Return `path` unchanged if it is a legal Stage 3 patch target, else raise PatchRejected."""
    if not isinstance(path, str):
        raise PatchRejected(f"patch path must be str, got {type(path).__name__}")
    if "%" in path or "\\" in path or any(ord(ch) < 0x20 for ch in path):
        raise PatchRejected(f"AG-UI patch path contains encoded/escape characters: {path!r}")
    raw_tokens = path[1:].split("/") if path.startswith("/") else []
    if any("~" in t and not re.fullmatch(r"(?:[^~]|~[01])*", t) for t in raw_tokens):
        raise PatchRejected(f"Invalid JSON pointer escape in: {path!r}")
    tokens = parse_json_pointer(path)
    if len(tokens) < 2 or tokens[0] != "modules":
        raise PatchRejected(f"AG-UI patch path forbidden outside /modules/*: {path}")
    for tok in tokens:
        if tok in _FORBIDDEN_TOKENS or "/" in tok or "~" in tok:
            raise PatchRejected(f"AG-UI patch path has forbidden token {tok!r}: {path}")
        if not _TOKEN_RE.match(tok):
            raise PatchRejected(f"AG-UI patch path token not in [A-Za-z0-9_-]: {tok!r} in {path}")
    module = tokens[1]
    if module not in KNOWN_MODULES:
        raise PatchRejected(f"AG-UI patch targets unknown module '{module}': {path}")
    if module not in PATCHABLE_MODULES:
        raise PatchRejected(f"AG-UI patch targets immutable module '{module}' (Stage 1a locks are frozen): {path}")
    if len(tokens) == 2:
        raise PatchRejected(f"Whole-module replacement is forbidden; patch a field inside it: {path}")
    for tok in tokens[2:]:
        if tok in PROTECTED_FIELD_TOKENS:
            raise PatchRejected(f"AG-UI patch touches deterministic protected field '{tok}': {path}")
    for rx in _PROTECTED_REGEXES:
        if rx.match(path):
            raise PatchRejected(f"AG-UI patch touches protected lock/concept field: {path}")
    return path


def validate_patch_op(op: dict[str, Any]) -> list[str]:
    """Return violations for a single op dict (empty list == legal)."""
    issues: list[str] = []
    if not isinstance(op, dict):
        return [f"PATCH_NOT_OBJECT: {type(op).__name__}"]
    extra = set(op) - {"op", "path", "value"}
    if extra:
        issues.append(f"PATCH_EXTRA_KEYS {sorted(extra)} at {op.get('path')}")
    if op.get("op") not in ALLOWED_OPS:
        issues.append(f"PATCH_OP_FORBIDDEN '{op.get('op')}' (only replace/add)")
    try:
        validate_patch_path(op.get("path", ""))
    except PatchRejected as exc:
        issues.append(f"PATCH_PATH_REJECTED: {exc}")
    if "value" not in op:
        issues.append(f"PATCH_MISSING_VALUE at {op.get('path')}")
    else:
        try:
            size = len(json.dumps(op["value"], ensure_ascii=False))
        except (TypeError, ValueError):
            issues.append(f"PATCH_VALUE_NOT_JSON at {op.get('path')}")
        else:
            if size > MAX_PATCH_VALUE_CHARS:
                issues.append(f"PATCH_VALUE_TOO_LARGE {size} > {MAX_PATCH_VALUE_CHARS} at {op.get('path')}")
    return issues


def validate_patch_list(patches: list[dict[str, Any]]) -> list[str]:
    issues: list[str] = []
    if len(patches) > MAX_PATCHES:
        issues.append(f"PATCH_COUNT_EXCEEDED {len(patches)} > {MAX_PATCHES}")
    for i, op in enumerate(patches):
        issues.extend(f"patches[{i}] {v}" for v in validate_patch_op(op))
    return issues


def apply_json_patch(document: dict[str, Any], patches: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply whitelisted replace/add ops to a deep copy of `document` ({"modules": {...}}). Atomic: all or nothing."""
    issues = validate_patch_list(patches)
    if issues:
        raise PatchRejected("; ".join(issues))
    doc = copy.deepcopy(document)
    for op in patches:
        tokens = parse_json_pointer(op["path"])
        parent: Any = doc
        for tok in tokens[:-1]:
            if isinstance(parent, dict):
                if tok not in parent:
                    raise PatchRejected(f"Patch parent path does not exist: {op['path']}")
                parent = parent[tok]
            elif isinstance(parent, list):
                if not tok.isdigit() or int(tok) >= len(parent):
                    raise PatchRejected(f"Patch list index out of range: {op['path']}")
                parent = parent[int(tok)]
            else:
                raise PatchRejected(f"Patch traverses a scalar: {op['path']}")
        last = tokens[-1]
        value = copy.deepcopy(op["value"])
        if isinstance(parent, dict):
            if op["op"] == "replace" and last not in parent:
                raise PatchRejected(f"replace target missing: {op['path']}")
            if op["op"] == "replace" and type(parent[last]) is not type(value) and parent[last] is not None:
                raise PatchRejected(
                    f"replace changes JSON type {type(parent[last]).__name__}->{type(value).__name__}: {op['path']}"
                )
            parent[last] = value
        elif isinstance(parent, list):
            if last == "-" and op["op"] == "add":
                parent.append(value)
            elif last.isdigit():
                idx = int(last)
                if op["op"] == "replace":
                    if idx >= len(parent):
                        raise PatchRejected(f"replace index out of range: {op['path']}")
                    parent[idx] = value
                else:
                    if idx > len(parent):
                        raise PatchRejected(f"add index out of range: {op['path']}")
                    parent.insert(idx, value)
            else:
                raise PatchRejected(f"Non-numeric list index: {op['path']}")
        else:
            raise PatchRejected(f"Patch target parent is scalar: {op['path']}")
    return doc


def touched_modules(patches: list[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for op in patches:
        try:
            toks = parse_json_pointer(str(op.get("path", "")))
        except PatchRejected:
            continue
        if len(toks) >= 2:
            out.add(toks[1])
    return out
