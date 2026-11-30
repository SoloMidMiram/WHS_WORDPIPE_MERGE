"""Resolve source-context selectors from a trusted local report using one source read."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import unicodedata
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from wordpipe.chronicle.markdown_sections import SourceLines
from wordpipe.markdown_contract import LEGACY_MODE, STRUCTURAL_MODE

SIDECAR_NAME = "source-context.json"
SCHEMA = "source-context-v1"
SELECTOR_PREFIX = "source-context-"
STRUCTURAL_PROVENANCE = "structural-producer-accounting"
LEGACY_PROVENANCE = "legacy-report-time-snapshot"
PROVENANCE = {STRUCTURAL_MODE: STRUCTURAL_PROVENANCE, LEGACY_MODE: LEGACY_PROVENANCE}
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SELECTOR = re.compile(SELECTOR_PREFIX + _SHA256.pattern)
_DEVICE = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]")


class ContextUnavailable(ValueError):
    """A fixed reason suitable for publication without source or path details."""


def _alias_key(name: str) -> str:
    return unicodedata.normalize("NFC", name.rstrip(". ").casefold())


def source_identity(name: object) -> str:
    """Validate the portable top-level basename and return its alias key."""
    if (
        type(name) is not str
        or not name.lower().endswith(".md")
        or name.lower() == ".md"
        or any(char in '/\\:<>|?*"%'
               or unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in name)
        or _DEVICE.fullmatch(name.split(".", 1)[0].rstrip(" ").upper())
    ):
        raise ContextUnavailable("unsafe_source_identity")
    return _alias_key(name)


def read_source(root: Path, name: str) -> SourceLines:
    """Read a regular canonical member of the authorized local source root."""
    identity = source_identity(name)
    try:
        root = root.resolve(strict=True)
        # Exact spelling prevents case and DOS short-name aliases. Check siblings
        # on case-sensitive filesystems so the identity is portable.
        matches = [p.name for p in root.iterdir() if _alias_key(p.name) == identity]
        if not matches:
            raise ContextUnavailable("source_unavailable")
        if matches != [name]:
            raise ContextUnavailable("ambiguous_source_identity")
        candidate = root / name
        resolved = candidate.resolve(strict=True)
        if resolved.parent != root or resolved.name != name or candidate.is_symlink():
            raise ContextUnavailable("unsafe_source_identity")
        metadata = resolved.stat()
        if not stat.S_ISREG(metadata.st_mode):
            raise ContextUnavailable("source_unavailable")
        if metadata.st_nlink > 1:
            raise ContextUnavailable("ambiguous_source_identity")
        return SourceLines.from_bytes(resolved.read_bytes())
    except (OSError, RuntimeError, UnicodeError) as exc:
        raise ContextUnavailable("source_unavailable") from exc


@dataclass(frozen=True)
class SourceContextLocator:
    selector: str
    source_file: str
    source_sha256: str
    kind: str
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int
    mode: str
    provenance: str


_LOCATOR_FIELDS = tuple(field.name for field in fields(SourceContextLocator))


def _selector(record: dict) -> str:
    payload = [SCHEMA, *(record[key] for key in _LOCATOR_FIELDS if key != "selector")]
    canonical = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return SELECTOR_PREFIX + hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _validate_locator(record: object) -> SourceContextLocator:
    if type(record) is not dict or record.keys() != set(_LOCATOR_FIELDS):
        raise ContextUnavailable("invalid_locator")
    source_identity(record["source_file"])
    if (
        any(type(record[key]) is not str for key in ("kind", "source_sha256", "mode", "provenance", "selector"))
        or record["kind"] != "preamble"
        or not _SHA256.fullmatch(record["source_sha256"])
        or PROVENANCE.get(record["mode"]) != record["provenance"]
        or any(type(record[key]) is not int for key in ("start_line", "end_line", "start_byte", "end_byte"))
        or not 1 <= record["start_line"] <= record["end_line"]
        or not 0 <= record["start_byte"] < record["end_byte"]
    ):
        raise ContextUnavailable("invalid_locator")
    if record["selector"] != _selector(record):
        raise ContextUnavailable("selector_mismatch")
    return SourceContextLocator(**record)


def make_locator(name: str, mode: str, source: SourceLines, start: int, end: int) -> SourceContextLocator:
    """Bind an already verified producer or report-time preamble to its source."""
    if not 0 <= start < end <= len(source.lines):
        raise ContextUnavailable("invalid_locator")
    record = {
        "source_file": name, "kind": "preamble", "source_sha256": source.sha256,
        **source.span(start, end), "mode": mode, "provenance": PROVENANCE[mode],
    }
    return _validate_locator({"selector": _selector(record), **record})


def _validate_sidecar(document: object) -> dict[str, SourceContextLocator]:
    if (
        type(document) is not dict or document.keys() != {"$schema", "locators"}
        or document["$schema"] != SCHEMA or type(document["locators"]) is not list
    ):
        raise ContextUnavailable("unsupported_sidecar")
    locators = {}
    identities = set()
    for record in document["locators"]:
        locator = _validate_locator(record)
        identity = source_identity(locator.source_file)
        if locator.selector in locators or identity in identities:
            raise ContextUnavailable("ambiguous_locator")
        locators[locator.selector] = locator
        identities.add(identity)
    return locators


def serialize_locators(locators: list[SourceContextLocator]) -> str:
    records = [asdict(item) for item in sorted(locators, key=lambda item: item.source_file)]
    document = {"$schema": SCHEMA, "locators": records}
    _validate_sidecar(document)
    return json.dumps(document, indent=2, ensure_ascii=True) + "\n"


def _unique_object(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ContextUnavailable("invalid_sidecar")
    return result


def verify_selector(sidecar: Path, selector: str, *, source_root: Path) -> dict:
    """Resolve a manifest selector and verify it against an explicit local root."""
    try:
        if type(selector) is not str or not _SELECTOR.fullmatch(selector):
            raise ContextUnavailable("invalid_selector")
        try:
            document = json.loads(sidecar.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        except ContextUnavailable:
            raise
        except (OSError, ValueError, RecursionError) as exc:
            raise ContextUnavailable("invalid_sidecar") from exc
        locator = _validate_sidecar(document).get(selector)
        if locator is None:
            raise ContextUnavailable("selector_unavailable")
        source = read_source(source_root, locator.source_file)
        if source.sha256 != locator.source_sha256:
            raise ContextUnavailable("source_digest_mismatch")
        if (
            locator.end_line > len(source.lines)
            or source.offsets[locator.start_line - 1] != locator.start_byte
            or source.offsets[locator.end_line] != locator.end_byte
        ):
            raise ContextUnavailable("source_coordinates_mismatch")
        return {"status": "verified", **asdict(locator)}
    except ContextUnavailable as exc:
        return {"status": "unavailable", "reason": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sidecar", type=Path)
    parser.add_argument("selector")
    parser.add_argument("--source-root", type=Path, required=True)
    args = parser.parse_args()
    result = verify_selector(args.sidecar, args.selector, source_root=args.source_root)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
