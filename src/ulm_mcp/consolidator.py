"""Non-destructive consolidation. A high cosine is not logical equivalence."""
from __future__ import annotations

from dataclasses import dataclass, field
import time
import uuid
import weakref

from .storage import Memory, VECTOR

DAY = 86400


_FIELDS = "SELECT n.id,n.seen,n.importance,"
_SCOPE = """
    (EXISTS(SELECT 1 FROM edge e JOIN decision_version d ON d.id=e.b
            WHERE e.a=n.id AND e.weight>=0.65)
     OR EXISTS(SELECT 1 FROM edge e JOIN decision_version d ON d.id=e.a
               WHERE e.b=n.id AND e.weight>=0.65)) AS tied_to_decision
    FROM node n WHERE n.archived=0
    AND NOT EXISTS(SELECT 1 FROM decision_version d WHERE d.id=n.id)
"""
PAGE_SIZE = 256


def _eligible(row, now):
    # Score decay uses last access, not the number of preview runs.
    age = max(0.0, now - row["seen"])
    score = row["importance"] * 0.5 ** (age / (60 * DAY))
    return age >= 30 * DAY and score < 0.1 and row["importance"] < 0.8


def preview_page(memory: Memory, *, after_id: str | None = None, now: float | None = None):
    """Read-only live walk of active untyped notes, ordered by immutable ID.

    As rows can be created or changed between pages, this is not a snapshot.
    A saved candidate ID is not a grant to archive it.
    """
    with memory.transaction(write=False):
        return preview_page_rows(memory.db, after_id=after_id, now=now)


def preview_page_rows(db, *, after_id: str | None = None, now: float | None = None):
    """Preview using a caller-owned SQLite connection with sqlite3.Row."""
    now = time.time() if now is None else now
    if after_id is not None and (len(after_id) != 36 or str(uuid.UUID(after_id)) != after_id):
        raise ValueError("Invalid archive preview cursor")
    rows = list(db.execute(
        _FIELDS + _SCOPE + " AND n.id>? ORDER BY n.id LIMIT ?",
        (after_id or "", PAGE_SIZE + 1),
    ))
    more = len(rows) > PAGE_SIZE
    rows = rows[:PAGE_SIZE]
    cold, retained = [], []
    for row in rows:
        if _eligible(row, now):
            (retained if row["tied_to_decision"] else cold).append(row["id"])
    return {
        "scanned": len(rows),
        "has_more": more,
        "next_after_id": rows[-1]["id"] if more else None,
        "archive_candidates": cold,
        "retained_decision_evidence": retained,
        "snapshot": False,
    }


def consolidate(memory: Memory, *, apply_archive: bool = False, now: float | None = None):
    now = time.time() if now is None else now
    with memory.transaction(write=apply_archive):
        # Retain evidence attached to any typed decision version, including
        # superseded ones: historical provenance must remain recoverable.
        rows = list(memory.db.execute(
            _FIELDS + "n.vector," + _SCOPE + " ORDER BY n.seen,n.id LIMIT 256"
        ))
        cold, pairs, retained = [], set(), []
        for row in rows:
            if _eligible(row, now):
                (retained if row["tied_to_decision"] else cold).append(row["id"])
            if len(pairs) < 30:
                for hit in memory._query(list(VECTOR.unpack(row["vector"])), 4):
                    if str(hit.id) != row["id"] and hit.score > 0.92:
                        pairs.add(tuple(sorted((row["id"], str(hit.id)))))
                        if len(pairs) >= 30:
                            break
        if apply_archive and cold:
            memory.db.executemany("UPDATE node SET archived=1 WHERE id=?", [(key,) for key in cold])
            memory._changed(cold)
        return {"archived": cold if apply_archive else [], "archive_candidates": cold,
                "retained_decision_evidence": retained, "review_pairs": sorted(pairs),
                "scanned": len(rows), "permanently_deleted": 0}


def archive_selected(memory: Memory, keys: list[str], *, now: float | None = None,
                     expected_revision: int | None = None, _review_expires: float | None = None):
    """Provisional local API. An authorized caller must supply reviewed IDs.

    Every ID must still qualify in the transaction that applies the archive.
    If supplied, the reviewed revision must match after acquiring the write
    transaction. That match never bypasses live age and provenance checks.
    A preview is not authorization. Not exposed to agents, CLI or scheduling.
    """
    if expected_revision is not None and (type(expected_revision) is not int
            or not 0 <= expected_revision <= 2**63 - 1):
        raise ValueError("Invalid reviewed revision")
    if not isinstance(keys, list) or not 1 <= len(keys) <= PAGE_SIZE:
        raise ValueError("Select between 1 and 256 archive candidates")
    try:
        if any(not isinstance(key, str) or len(key) != 36 or str(uuid.UUID(key)) != key
               for key in keys) or len(set(keys)) != len(keys):
            raise ValueError
    except ValueError:
        raise ValueError("Select unique canonical memory IDs") from None
    ids = tuple(keys)
    with memory.transaction(write=True):
        # A writer could have held this transaction until after the review expired.
        if _review_expires is not None and time.monotonic() >= _review_expires:
            return {"status": "review_expired", "archived": []}
        if expected_revision is not None:
            current = int(memory.db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0])
            if current != expected_revision:
                return {"status": "review_stale", "archived": [], "revision": current}
        check_time = time.time() if now is None else now
        placeholders = ",".join("?" for _ in ids)
        rows = list(memory.db.execute(
            _FIELDS + _SCOPE + f" AND n.id IN ({placeholders})", ids,
        ))
        eligible = {row["id"] for row in rows
                    if not row["tied_to_decision"] and _eligible(row, check_time)}
        not_applied = [key for key in ids if key not in eligible]
        if not_applied:
            return {"status": "review_required", "archived": [], "not_eligible": not_applied}
        memory.db.executemany("UPDATE node SET archived=1 WHERE id=?", [(key,) for key in ids])
        memory._changed(list(ids))
        return {"status": "archived", "archived": list(ids), "not_eligible": []}


@dataclass(frozen=True)
class LocalArchiveReview:
    """One bounded page for an in-process operator, not a credential."""
    revision: int
    scanned: int
    next_after_id: str | None
    archive_candidates: tuple[str, ...]
    retained_decision_evidence: tuple[str, ...]
    _owner: weakref.ReferenceType[Memory] = field(repr=False, compare=False)
    _expires: float = field(repr=False, compare=False)


def prepare_local_archive_review(memory: Memory, *, after_id: str | None = None,
                                 now: float | None = None) -> LocalArchiveReview:
    """Bind the candidate list and revision to the same committed view."""
    with memory.transaction(write=False):
        revision = int(memory.db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0])
        page = preview_page_rows(memory.db, after_id=after_id, now=now)
        return LocalArchiveReview(
            revision=revision, scanned=page["scanned"], next_after_id=page["next_after_id"],
            archive_candidates=tuple(page["archive_candidates"]),
            retained_decision_evidence=tuple(page["retained_decision_evidence"]),
            _owner=weakref.ref(memory), _expires=time.monotonic() + 600,
        )


def archive_reviewed_page(memory: Memory, review: LocalArchiveReview, keys: list[str], *,
                          now: float | None = None):
    """Apply a selection explicitly confirmed by a trusted local operator.

    A review from another connection, a copied store, or a previous process
    is not accepted. The preview neither selects all IDs nor grants authority
    to write. Do not expose this entry point to MCP clients or the CLI.
    """
    if type(review) is not LocalArchiveReview or review._owner() is not memory:
        return {"status": "review_scope_mismatch", "archived": []}
    if time.monotonic() >= review._expires:
        return {"status": "review_expired", "archived": []}
    if (type(keys) is not list or not 1 <= len(keys) <= PAGE_SIZE or
            any(type(key) is not str for key in keys)):
        raise ValueError("Select between 1 and 256 archive candidates")
    # Freeze and validate the exact caller selection before acquiring the
    # write transaction. Membership only, not a substitute for revalidation.
    selection = list(keys)
    shown = set(review.archive_candidates)
    if any(key not in shown for key in selection):
        return {"status": "selection_not_reviewed", "archived": []}
    return archive_selected(memory, selection, now=now, expected_revision=review.revision,
                            _review_expires=review._expires)
