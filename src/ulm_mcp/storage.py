"""SQLite is authoritative; Qdrant's embedded index is rebuilt on vector revision changes."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import math
import os
import re
import unicodedata
import sqlite3
import struct
import threading
import time
import uuid
from pathlib import Path

from qdrant_client import QdrantClient, models

from .dsl import encode as encode_dsl
from .encoder import DIM, Encoder, input_text, unit
from .compute import run_sync, work
from .temporal import KEY, REFERENCE, decision_window_fields, historical_timestamp, render, timestamp, validity_window
from .relevance import passes_direct_gate

COLLECTION = "memory"
ROW_CAP = 10_000
VECTOR = struct.Struct(f"<{DIM}f")
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS node(
 id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE, content TEXT NOT NULL,
 source TEXT NOT NULL, importance REAL NOT NULL, accesses INTEGER NOT NULL,
 created REAL NOT NULL, seen REAL NOT NULL, vector BLOB NOT NULL,
 archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS retrieval_annotation(
 id TEXT PRIMARY KEY REFERENCES node(id), search_text_en TEXT
);
CREATE TABLE IF NOT EXISTS retrieval_facet(
 id TEXT NOT NULL REFERENCES node(id), facet TEXT NOT NULL, PRIMARY KEY(id,facet)
);
CREATE INDEX IF NOT EXISTS retrieval_facet_lookup ON retrieval_facet(facet,id);
CREATE TABLE IF NOT EXISTS edge(
 a TEXT NOT NULL REFERENCES node(id), b TEXT NOT NULL REFERENCES node(id),
 weight REAL NOT NULL, PRIMARY KEY(a,b), CHECK(a<b)
);
CREATE INDEX IF NOT EXISTS edge_b ON edge(b);
CREATE TABLE IF NOT EXISTS decision_version(
 id TEXT PRIMARY KEY REFERENCES node(id), decision_key TEXT NOT NULL,
 valid_from INTEGER NOT NULL, valid_until INTEGER, source_ref TEXT NOT NULL,
 predecessor TEXT UNIQUE REFERENCES decision_version(id),
 UNIQUE(decision_key, valid_from),
 CHECK(valid_until IS NULL OR valid_from < valid_until)
);
CREATE TABLE IF NOT EXISTS decision_conflict(
 a TEXT NOT NULL REFERENCES decision_version(id), b TEXT NOT NULL REFERENCES decision_version(id),
 effective_from INTEGER NOT NULL, source_ref TEXT NOT NULL,
 PRIMARY KEY(a,b), CHECK(a<b)
);
CREATE INDEX IF NOT EXISTS conflict_b ON decision_conflict(b);
CREATE TABLE IF NOT EXISTS changed(
 rev INTEGER NOT NULL, id TEXT NOT NULL, PRIMARY KEY(rev,id)
);
"""


def validate_facet(value: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value):
        raise ValueError("Use lowercase ASCII facet identifiers")
    return value


def normalize_annotation(search_text_en: str | None, facets: list[str] | None
                         ) -> tuple[str | None, tuple[str, ...]]:
    text = input_text(search_text_en) if search_text_en is not None else None
    if facets is not None and len(facets) > 8:
        raise ValueError("At most eight facets per memory")
    return text, tuple(sorted({validate_facet(f) for f in (facets or ())}))


def normalize_ingest(content: str, source_model: str, importance: float,
                     search_text_en: str | None, facets: list[str] | None
                    ) -> tuple[str, str, str | None, tuple[str, ...]]:
    content, source = input_text(content), input_text(source_model, 80)
    if not math.isfinite(importance) or not 0 <= importance <= 1:
        raise ValueError("Importance must be between 0 and 1")
    text, tags = normalize_annotation(search_text_en, facets)
    return content, source, text, tags


class Memory:
    def __init__(self, directory: Path, encoder: Encoder):
        self.encoder = encoder
        self.lock = threading.RLock()
        self.index = None
        self.revision = -1
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink() or (os.name == "posix" and
                (directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077)):
            raise ValueError("Use a private memory directory owned by the current user")
        file = directory / "memory.sqlite3"
        if file.is_symlink():
            raise ValueError("Refusing a linked memory database")
        self.db = sqlite3.connect(file, timeout=10, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        try:
            self._open_wal()
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.executescript(SCHEMA)
            with self.transaction(write=True):
                self.db.execute("INSERT OR IGNORE INTO meta VALUES('space',?)", (encoder.space,))
                self.db.execute("INSERT OR IGNORE INTO meta VALUES('revision','0')")
                if self.db.execute("SELECT v FROM meta WHERE k='space'").fetchone()[0] != encoder.space:
                    raise ValueError("Embedding space mismatch; use a new store or reindex explicitly")
        except Exception:
            self.db.close()
            raise

    def _open_wal(self):
        # SQLite's journal-mode transition can fail immediately when two first
        # openers race, even with a connection busy timeout. Retry only lock errors.
        deadline = time.monotonic() + 2.0
        delay = 0.01
        while True:
            try:
                mode = self.db.execute("PRAGMA journal_mode").fetchone()[0]
                if mode.lower() == "wal":
                    return
                mode = self.db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
                if mode.lower() != "wal":
                    raise RuntimeError("The selected directory does not support WAL")
                return
            except sqlite3.OperationalError as error:
                if ((getattr(error, "sqlite_errorcode", 0) & 0xFF) not in
                    (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or time.monotonic() >= deadline):
                    raise
                time.sleep(delay)
                delay = min(delay * 2, 0.15)

    def close(self):
        with self.lock:
            if self.index is not None:
                self.index.close()
            self.db.close()

    @contextlib.contextmanager
    def transaction(self, *, write: bool):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def _changed(self, keys: list[str]):
        self.db.execute("UPDATE meta SET v=CAST(v AS INTEGER)+1 WHERE k='revision'")
        revision = int(self.db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0])
        self.db.executemany("INSERT INTO changed VALUES(?,?)", [(revision, key) for key in keys])
        self.db.execute("DELETE FROM changed WHERE rev<=?", (revision - 256,))

    @staticmethod
    def _points(rows):
        return [models.PointStruct(id=r["id"], vector=list(VECTOR.unpack(r["vector"]))) for r in rows]

    def _delta(self, revision: int) -> bool:
        if self.index is None or not self.revision < revision <= self.revision + 256:
            return False
        changes = list(self.db.execute("SELECT rev,id FROM changed WHERE rev>? ORDER BY rev", (self.revision,)))
        if {row["rev"] for row in changes} != set(range(self.revision + 1, revision + 1)):
            return False
        keys = sorted({row["id"] for row in changes})
        if len(keys) > 256:
            return False
        try:
            rows = list(self.db.execute(
                f"SELECT id,vector FROM node WHERE archived=0 AND id IN ({','.join('?' for _ in keys)})", keys))
            inactive = set(keys) - {row["id"] for row in rows}
            if inactive:
                self.index.delete(COLLECTION, models.PointIdsList(points=sorted(inactive)))
            if rows:
                self.index.upsert(COLLECTION, self._points(rows))
        except Exception:
            self.index.close()
            self.index, self.revision = None, -1
            raise
        self.revision = revision
        return True

    def _query(self, vector: list[float], limit: int, excluded: set[str] | None = None):
        revision = int(self.db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0])
        if revision != self.revision and not self._delta(revision):
            fresh = QdrantClient(":memory:")
            try:
                fresh.create_collection(COLLECTION, vectors_config=models.VectorParams(
                    size=DIM, distance=models.Distance.COSINE,
                ))
                rows = self.db.execute("SELECT id,vector FROM node WHERE archived=0")
                while chunk := rows.fetchmany(128):
                    fresh.upsert(COLLECTION, points=self._points(chunk))
            except BaseException:
                fresh.close()
                raise
            if self.index is not None:
                self.index.close()
            self.index, self.revision = fresh, revision
        filtering = models.Filter(must_not=[models.HasIdCondition(has_id=sorted(excluded))]) if excluded else None
        return self.index.query_points(COLLECTION, query=vector, limit=limit, query_filter=filtering).points

    def _edge(self, first: str, second: str, weight: float):
        a, b = sorted((first, second))
        self.db.execute("INSERT INTO edge VALUES(?,?,?) ON CONFLICT(a,b) DO UPDATE SET weight=excluded.weight",
                        (a, b, weight))

    def _save_annotation(self, key, text, facets):
        if text is not None:
            self.db.execute("INSERT INTO retrieval_annotation VALUES(?,?)", (key,text))
        self.db.executemany("INSERT INTO retrieval_facet VALUES(?,?)", [(key,f) for f in facets])

    def _check_annotation(self, key, text, facets):
        # Plain retries remain compatible; a changed explicit index annotation
        # must not silently overwrite evidence on a previously written record.
        if text is None and not facets:
            return
        stored = self.db.execute("SELECT search_text_en FROM retrieval_annotation WHERE id=?", (key,)).fetchone()
        actual = tuple(r[0] for r in self.db.execute(
            "SELECT facet FROM retrieval_facet WHERE id=? ORDER BY facet", (key,)))
        if (stored[0] if stored else None) != text or actual != facets:
            raise ValueError("Index annotations differ on replay")

    def ingest(self, content: str, source_model: str, importance: float = 0.5,
               *, search_text_en: str | None = None, facets: list[str] | None = None):
        return run_sync(self._ingest_steps(content, source_model, importance,
                                         search_text_en=search_text_en, facets=facets))

    def _ingest_steps(self, content: str, source_model: str, importance: float = 0.5,
               *, search_text_en: str | None = None, facets: list[str] | None = None):
        content, source, text, tags = normalize_ingest(
            content, source_model, importance, search_text_en, facets
        )
        fingerprint = hashlib.sha256(content.encode()).hexdigest()
        with self.transaction(write=True):
            old = self.db.execute("SELECT id,archived FROM node WHERE fingerprint=?", (fingerprint,)).fetchone()
            now = time.time()
            if old:
                self._check_annotation(old["id"], text, tags)
                self.db.execute("""UPDATE node SET importance=max(importance,?),seen=?,
                                accesses=accesses+1,archived=0 WHERE id=?""", (importance, now, old["id"]))
                if old["archived"]:
                    self._changed([old["id"]])
                return {"id": old["id"], "deduplicated": True, "similarity_candidates": []}
        vector = yield work(self.encoder, text or content)
        with self.transaction(write=True):
            # Another stdio process can ingest the same text while we encode.
            old = self.db.execute("SELECT id,archived FROM node WHERE fingerprint=?", (fingerprint,)).fetchone()
            if old:
                self._check_annotation(old["id"], text, tags)
                self.db.execute("""UPDATE node SET importance=max(importance,?),seen=?,
                                accesses=accesses+1,archived=0 WHERE id=?""", (importance, now, old["id"]))
                if old["archived"]:
                    self._changed([old["id"]])
                return {"id": old["id"], "deduplicated": True, "similarity_candidates": []}
            if self.db.execute("SELECT count(*) FROM node").fetchone()[0] >= ROW_CAP:
                raise ValueError("Local prototype capacity reached")
            nearest = self._query(vector, 3)
            key = str(uuid.uuid4())
            self.db.execute("INSERT INTO node VALUES(?,?,?,?,?,1,?,?,?,0)",
                            (key, fingerprint, content, source, importance, now, now, VECTOR.pack(*vector)))
            self._save_annotation(key, text, tags)
            for hit in nearest:
                if hit.score >= 0.45:
                    self._edge(key, str(hit.id), min(1.0, hit.score))
            self._changed([key])
            return {"id": key, "deduplicated": False,
                    "similarity_candidates": [str(hit.id) for hit in nearest if hit.score > 0.92]}

    def record_decision(self, *, decision_key: str, decision: str, rationale: str, constraint: str,
                        source_model: str, source_ref: str, valid_from: str,
                        valid_until: str | None = None, replaces: str | None = None,
                        search_text_en: str | None = None, facets: list[str] | None = None):
        return run_sync(self._record_decision_steps(decision_key=decision_key, decision=decision,
            rationale=rationale, constraint=constraint, source_model=source_model, source_ref=source_ref,
            valid_from=valid_from, valid_until=valid_until, replaces=replaces,
            search_text_en=search_text_en, facets=facets))

    def _record_decision_steps(self, *, decision_key: str, decision: str, rationale: str, constraint: str,
                        source_model: str, source_ref: str, valid_from: str,
                        valid_until: str | None = None, replaces: str | None = None,
                        search_text_en: str | None = None, facets: list[str] | None = None):
        if not KEY.fullmatch(decision_key) or not REFERENCE.fullmatch(source_ref) or "://" in source_ref:
            raise ValueError("Invalid decision key or opaque source reference")
        fields = [input_text(text, 450) for text in (decision, rationale, constraint)]
        if any(len(part.splitlines()) != 1 for part in fields):
            raise ValueError("Decision, rationale, and constraint must each be one line")
        source_model = input_text(source_model, 80)
        start, end = validity_window(valid_from, valid_until)
        content = f"Decision: {fields[0]}\nContext: {fields[1]}\nConstraint: {fields[2]}"
        digest = hashlib.sha256(b"ulm/decision-v1\0" + json.dumps(
            [decision_key, content, source_ref, source_model, start, end, replaces],
            ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        text, tags = normalize_annotation(search_text_en, facets)
        vector = yield work(self.encoder, text or content)
        with self.transaction(write=True):
            old = self.db.execute("""SELECT n.id,n.fingerprint FROM decision_version d
                JOIN node n ON n.id=d.id WHERE d.decision_key=? AND d.valid_from=?""",
                (decision_key, start)).fetchone()
            if old:
                if old["fingerprint"] != digest:
                    raise ValueError("Conflicting decision at the same effective time")
                self._check_annotation(old["id"], text, tags)
                return {"id": old["id"], "deduplicated": True, "replaces": replaces}
            head = self.db.execute("""SELECT id,valid_from FROM decision_version WHERE decision_key=?
                ORDER BY valid_from DESC LIMIT 1""", (decision_key,)).fetchone()
            if (head["id"] if head else None) != replaces:
                raise ValueError("Replacement must reference the latest version of the same decision")
            if head and start <= head["valid_from"]:
                raise ValueError("Replacement must start strictly after its predecessor")
            if self.db.execute("SELECT count(*) FROM node").fetchone()[0] >= ROW_CAP:
                raise ValueError("Local prototype capacity reached")
            key, now = str(uuid.uuid4()), time.time()
            self.db.execute("INSERT INTO node VALUES(?,?,?,?,?,1,?,?,?,0)",
                            (key, digest, content, source_model, .8, now, now, VECTOR.pack(*vector)))
            self.db.execute("INSERT INTO decision_version VALUES(?,?,?,?,?,?)",
                            (key, decision_key, start, end, source_ref, replaces))
            self._save_annotation(key, text, tags)
            self._changed([key])
        return {"id": key, "deduplicated": False, "replaces": replaces}

    def _excluded_at(self, instant: int, *, only_dated: bool = False) -> set[str]:
        excluded = {r[0] for r in self.db.execute("""
            SELECT d.id FROM decision_version d LEFT JOIN decision_version next ON next.predecessor=d.id
            WHERE d.valid_from>? OR d.valid_until<=? OR next.valid_from<=?
        """, (instant, instant, instant))}
        if only_dated:
            excluded.update(r[0] for r in self.db.execute(
                "SELECT id FROM node WHERE id NOT IN (SELECT id FROM decision_version)"))
        return excluded

    def associate(self, first: str, second: str, weight: float):
        if first == second or not math.isfinite(weight) or not 0 < weight <= 1:
            raise ValueError("Expected two distinct IDs and a weight within (0,1]")
        with self.transaction(write=True):
            n = self.db.execute("SELECT count(*) FROM node WHERE archived=0 AND id IN (?,?)",
                                (first, second)).fetchone()[0]
            if n != 2:
                raise ValueError("Memory not found")
            self._edge(first, second, weight)
        return {"linked": True}

    def record_conflict(self, first: str, second: str, *, effective_from: str, source_ref: str):
        """Record a caller assertion, not a verdict or an inferred relationship."""
        if first == second or not REFERENCE.fullmatch(source_ref):
            raise ValueError("Expected distinct decision versions and an opaque source reference")
        start = timestamp(effective_from)
        a, b = sorted((first, second))
        with self.transaction(write=True):
            old = self.db.execute("SELECT effective_from,source_ref FROM decision_conflict WHERE a=? AND b=?",
                                  (a, b)).fetchone()
            if old:
                if tuple(old) != (start, source_ref):
                    raise ValueError("Different evidence already recorded for this pair")
                return {"recorded": True, "deduplicated": True}
            rows = self.db.execute("SELECT decision_key FROM decision_version WHERE id IN (?,?)", (a,b)).fetchall()
            if len(rows) != 2 or rows[0][0] == rows[1][0]:
                raise ValueError("Conflict requires two typed decisions with different keys")
            excluded = self._excluded_at(start)
            if a in excluded or b in excluded:
                raise ValueError("Both decision versions must be effective when evidence starts")
            self.db.execute("INSERT INTO decision_conflict VALUES(?,?,?,?)", (a,b,start,source_ref))
        return {"recorded": True, "deduplicated": False}

    def _conflict_group(self, key: str, instant: int, excluded: set[str], limit: int):
        """Return the full connected, active component, or an over-limit sentinel."""
        pending = [key]
        members = {key}
        evidence = {}
        while pending:
            current = pending.pop()
            rows = self.db.execute("""SELECT a,b,effective_from,source_ref FROM decision_conflict
                WHERE a=? AND effective_from<=?
                UNION ALL SELECT a,b,effective_from,source_ref FROM decision_conflict
                WHERE b=? AND effective_from<=?""", (current, instant, current, instant))
            for a,b,start,source_ref in rows:
                other = b if current == a else a
                if other in excluded:
                    continue
                evidence[a,b] = {"ids": [a,b], "source_ref": source_ref, "effective_from": render(start)}
                if other not in members:
                    members.add(other)
                    if len(members) > limit:
                        return None, {}
                    pending.append(other)
        return members, evidence

    @staticmethod
    def _terms(text: str) -> set[str]:
        normalized = unicodedata.normalize("NFKC", text).casefold()
        stop = {"which", "what", "could", "would", "when", "should", "with", "their",
                "mikor", "hogyan", "lehet", "ebben", "miért", "melyik"}
        return {part for part in re.findall(r"[^\W_]+", normalized)
                if len(part) >= 4 and part not in stop}

    def recall(self, query: str, limit: int, mode: str, max_tokens_budget: int = 600,
               *, as_of: str | None = None, required_facet: str | None = None,
               track_access: bool = True):
        return run_sync(self._recall_steps(query, limit, mode, max_tokens_budget,
                                          as_of=as_of, required_facet=required_facet, track_access=track_access))

    def _recall_steps(self, query: str, limit: int, mode: str, max_tokens_budget: int = 600,
               *, as_of: str | None = None, required_facet: str | None = None,
               track_access: bool = True):
        if required_facet is not None:
            validate_facet(required_facet)
        if not 1 <= limit <= 20 or mode not in {"dsl", "latent", "hybrid", "original"}:
            raise ValueError("Invalid recall options")
        if not 256 <= max_tokens_budget <= 8192:
            raise ValueError("Invalid recall budget")
        instant = historical_timestamp(as_of, mode) if as_of is not None else time.time_ns() // 1000
        result = []
        response = {"mode": mode, "embedding_space": self.encoder.space, "memories": result,
                    "budget_unit": "utf8_bytes", "budget_limited": False, "conflicts_omitted": False}
        if as_of is not None:
            response["as_of"] = render(instant)
        def size():
            return len(json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode())
        if size() > max_tokens_budget:
            raise ValueError("Budget is too small for result metadata")
        query = input_text(query)
        vector = yield work(self.encoder, query, query=True)
        terms = self._terms(query)
        # Candidate-only retrieval pins one WAL snapshot without taking the
        # writer slot. After verification only delivered results are counted.
        with self.transaction(write=track_access):
            excluded = self._excluded_at(instant, only_dated=as_of is not None)
            search_excluded = excluded
            if required_facet is not None:
                search_excluded = excluded | {r[0] for r in self.db.execute(
                    "SELECT id FROM node WHERE NOT EXISTS "
                    "(SELECT 1 FROM retrieval_facet f WHERE f.id=node.id AND f.facet=?)",
                    (required_facet,))}
            pool = self._query(vector, min(80, max(12, limit * 4)), search_excluded)
            direct = []
            for point in pool:
                if point.score < 0.25:
                    continue
                key = str(point.id)
                content = self.db.execute(
                    "SELECT coalesce(a.search_text_en,n.content) FROM node n "
                    "LEFT JOIN retrieval_annotation a ON a.id=n.id WHERE n.id=?", (key,)
                ).fetchone()[0]
                overlap = len(terms & self._terms(content))
                if not passes_direct_gate(self.encoder.space, point.score, overlap):
                    continue
                boost = 0.30 * min(1.0, overlap / math.sqrt(max(1, len(terms))))
                score = min(1.0, point.score + boost * (1.0 - point.score / 2))
                direct.append((key, score))
            direct.sort(key=lambda hit: (-hit[1], hit[0]))
            scores = {key: (score, "direct") for key, score in direct[:limit]}
            for key, (score, _) in list(scores.items()):
                for row in self.db.execute("""SELECT b AS id,weight FROM edge WHERE a=?
                    UNION ALL SELECT a AS id,weight FROM edge WHERE b=? ORDER BY weight DESC,id LIMIT 3""",
                    (key, key)):
                    candidate = score * row["weight"] * 0.80
                    if (row["id"] not in search_excluded and row["weight"] >= 0.65
                            and candidate > scores.get(row["id"], (0, ""))[0]):
                        scores[row["id"]] = (candidate, "linked")
            candidates = []
            for key, (score, reason) in scores.items():
                row = self.db.execute("SELECT * FROM node WHERE id=? AND archived=0", (key,)).fetchone()
                if row:
                    priority = score * (0.75 + 0.25 * row["importance"])
                    candidates.append((priority, key, score, reason, row["content"], row["source"]))
            def make_item(key, score, reason, content, source_model):
                item = {"id": key, "score": round(score, 4), "via": reason}
                item.update(self._decision_window(key))
                if mode == "original":
                    # Exact stored text and caller-reported provenance come
                    # from the same canonical snapshot as ranking and dates.
                    # Never substitute an indexing annotation or duplicate DSL.
                    item.update(content=content, source_model=source_model)
                else:
                    if mode != "latent":
                        # Quoted values are untrusted data; do not strip conditions or punctuation.
                        item["dsl"] = encode_dsl(content)
                    if mode != "dsl":
                        item["vector_uri"] = f"ulm://vector/{key}"
                return item

            visited = set()
            for _, key, score, reason, content, source_model in sorted(candidates, key=lambda x: (-x[0],x[1])):
                if key in visited:
                    continue
                remaining = limit - len(result)
                members, evidence = self._conflict_group(key, instant, excluded, remaining)
                if members is None:
                    response["conflicts_omitted"] = True
                    continue
                visited.update(members)
                batch = [make_item(key, score, reason, content, source_model)]
                for other in sorted(members - {key}):
                    other_content = self.db.execute("SELECT content,source FROM node WHERE id=? AND archived=0",
                                                    (other,)).fetchone()
                    if other_content is None:
                        # Fail closed rather than reporting one side as uncontested.
                        response["conflicts_omitted"] = True
                        break
                    batch.append(make_item(other, scores.get(other, (0, ""))[0], "conflict",
                                           other_content["content"], other_content["source"]))
                else:
                    previous = response.get("conflicts")
                    if evidence:
                        response["conflicts"] = (previous or []) + [evidence[k] for k in sorted(evidence)]
                    result.extend(batch)
                    if size() > max_tokens_budget:
                        del result[-len(batch):]
                        if evidence:
                            if previous is None:
                                del response["conflicts"]
                            else:
                                response["conflicts"] = previous
                            response["conflicts_omitted"] = True
                        response["budget_limited"] = True
                        continue
                    if len(result) == limit:
                        break
            if track_access:
                self._mark_delivered(result)
        return response

    def _mark_delivered(self, items):
        now = time.time()
        self.db.executemany("UPDATE node SET accesses=accesses+1,seen=? WHERE id=? AND archived=0",
                            [(now,item["id"]) for item in items])

    def mark_delivered(self, items, *, conflicts=None, as_of=None):
        """Count returned items; recheck a projected bundle atomically when supplied."""
        if not items:
            return True
        with self.transaction(write=True):
            if conflicts is not None and not self._delivery_bundle_matches(items, conflicts, as_of):
                return False
            self._mark_delivered(items)
        return True

    def _delivery_bundle_matches(self, items, conflicts, as_of):
        # Called under the same write transaction as access accounting. Do
        # not repeat ranking/embedding here; check only the delivered rows.
        instant = timestamp(as_of) if as_of is not None else time.time_ns() // 1000
        excluded = self._excluded_at(instant, only_dated=as_of is not None)
        remaining = {item["id"] for item in items}
        for item in items:
            key = item["id"]
            if (key in excluded
                    or self._decision_window(key) != decision_window_fields(item)
                    or not self.db.execute("SELECT 1 FROM node WHERE id=? AND archived=0",
                                           (key,)).fetchone()):
                return False
        observed = {}
        while remaining:
            key = next(iter(remaining))
            members, edges = self._conflict_group(key, instant, excluded, len(remaining))
            if members is None or not members <= remaining:
                return False
            observed.update(edges)
            remaining.difference_update(members)
        expected = {tuple(edge["ids"]): edge for edge in conflicts}
        return observed == expected

    def _decision_window(self, key: str) -> dict[str, str]:
        row = self.db.execute("""SELECT d.decision_key,d.source_ref,d.valid_from,
                d.valid_until,next.valid_from AS superseded_at FROM decision_version d
                LEFT JOIN decision_version next ON next.predecessor=d.id WHERE d.id=?""",
                              (key,)).fetchone()
        if row is None:
            return {}
        ends = [row[name] for name in ("valid_until", "superseded_at") if row[name] is not None]
        fields = {"decision_key": row["decision_key"], "source_ref": row["source_ref"],
                  "valid_from": render(row["valid_from"])}
        if ends:
            fields["valid_until"] = render(min(ends))
        return fields

    def source(self, key: str, *, as_of: str | None = None, max_bytes: int = 4096,
               _include_window: bool = False,
               _count_if_window: dict[str, str] | None = None,
               _count_if_source: dict[str, str] | None = None):
        """Read stored source text, with the same validity and conflict rules as recall."""
        if not 256 <= max_bytes <= 8192:
            raise ValueError("Invalid source byte budget")
        with self.transaction(write=_count_if_window is not None):
            instant = timestamp(as_of) if as_of is not None else time.time_ns() // 1000
            result = {"sources": [], "status": "not_found"}
            if as_of is not None:
                result["as_of"] = render(instant)
            excluded = self._excluded_at(instant, only_dated=as_of is not None)
            if key in excluded:
                return result
            members, evidence = self._conflict_group(key, instant, excluded, 20)
            if members is None:
                result["status"] = "conflict_withheld"
                return result
            records = []
            for mid in sorted(members, key=lambda x: (x != key, x)):
                row = self.db.execute(
                    "SELECT n.content,n.source,d.source_ref FROM node n "
                    "LEFT JOIN decision_version d ON d.id=n.id WHERE n.id=? AND n.archived=0",
                    (mid,)).fetchone()
                if not row:
                    if evidence:
                        result["status"] = "conflict_withheld"
                    return result
                entry = {"id": mid, "content": row["content"], "source_model": row["source"]}
                if row["source_ref"] is not None:
                    entry["source_ref"] = row["source_ref"]
                records.append(entry)
            candidate = {**result, "status": "conflict" if evidence else "found", "sources": records}
            if evidence:
                candidate["conflicts"] = [evidence[k] for k in sorted(evidence)]
            if len(json.dumps(candidate, ensure_ascii=False, separators=(",", ":")).encode()) > max_bytes:
                result["status"] = "conflict_withheld" if evidence else "budget_limited"
                return result
            # Internal verification compares exactly the same window and source
            # from one read snapshot, without changing the public source result.
            if not evidence and (_include_window or _count_if_window is not None):
                window = self._decision_window(key)
                candidate["decision_window"] = window
                if (_count_if_window is not None and window == _count_if_window
                        and (_count_if_source is None or records[0]==_count_if_source)):
                    self._mark_delivered([{"id": key}])
            return candidate

    def export(self, key: str):
        with self.transaction(write=False):
            row = self.db.execute("SELECT vector FROM node WHERE id=? AND archived=0", (key,)).fetchone()
            if not row or key in self._excluded_at(time.time_ns() // 1000):
                raise ValueError("Memory not found")
            return {"space": self.encoder.space, "shape": [DIM], "dtype": "f32-le",
                    "kind": "retrieval_embedding", "base64": base64.b64encode(row[0]).decode("ascii")}

    def restore(self, key: str):
        with self.transaction(write=True):
            changed = self.db.execute("UPDATE node SET archived=0,seen=? WHERE id=? AND archived=1",
                                      (time.time(), key)).rowcount
            if changed:
                self._changed([key])
            return {"restored": bool(changed)}
