"""Load the index manifest and the source inventory, compare them, and build a re-index plan."""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DOC_EXT = {".md", ".txt", ".html", ".htm", ".pdf", ".docx", ".doc", ".pptx", ".xlsx", ".csv", ".json", ".rst", ".adoc"}


@dataclass
class Chunk:
    chunk_id: str
    doc: str            # normalised source path
    doc_hash: str       # hash of the source document when it was indexed (may be empty)
    text_hash: str      # hash of the chunk text (computed from text when given)
    indexed_at: datetime | None
    model: str
    length: int


@dataclass
class Source:
    path: str
    sha256: str
    modified: datetime | None
    size: int


def _dt(v):
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)) or str(v).replace(".", "", 1).isdigit():
        x = float(v)
        return datetime.fromtimestamp(x / 1000 if x > 1e11 else x, tz=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def norm_path(p: str, strip: list[str] | None = None, fold_case: bool = True) -> str:
    s = str(p).replace("\\", "/").strip()
    for pre in strip or []:
        pre = pre.replace("\\", "/").rstrip("/") + "/"
        if s.lower().startswith(pre.lower()):
            s = s[len(pre):]
            break
    s = s.lstrip("./").lstrip("/")
    return s.lower() if fold_case else s


def _get(r, *names):
    for n in names:
        if n in r and r[n] not in (None, ""):
            return r[n]
    return None


def load_manifest(path, strip=None, fold_case=True) -> list[Chunk]:
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig")
    rows = list(csv.DictReader(text.splitlines())) if p.suffix.lower() == ".csv" else \
        [json.loads(l) for l in text.splitlines() if l.strip()]
    out = []
    for i, r in enumerate(rows):
        meta = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
        r = {**meta, **{k: v for k, v in r.items() if k != "metadata"}}
        src = _get(r, "source", "doc_path", "path", "file", "doc_id", "document")
        if not src:
            continue
        body = next((r[k] for k in ("text", "content", "page_content", "chunk") if k in r and r[k] is not None), None)
        th = _get(r, "text_hash", "chunk_hash") or (hashlib.sha256(" ".join(str(body).split()).encode()).hexdigest() if body and str(body).strip() else "")
        out.append(Chunk(str(_get(r, "chunk_id", "id") or i), norm_path(src, strip, fold_case),
                         str(_get(r, "doc_hash", "source_hash", "content_hash", "sha256") or "").lower(), th,
                         _dt(_get(r, "indexed_at", "ingested_at", "created_at", "updated_at")),
                         str(_get(r, "embedding_model", "model") or ""), len(str(body).strip()) if body is not None else int(_get(r, "length", "chars") or -1)))
    return out


def scan_folder(root, fold_case=True, exts=DOC_EXT) -> list[Source]:
    root = Path(root)
    out = []
    for f in sorted(root.rglob("*")):
        if f.is_file() and f.suffix.lower() in exts and not any(part.startswith(".") for part in f.relative_to(root).parts):
            data = f.read_bytes()
            out.append(Source(norm_path(f.relative_to(root).as_posix(), None, fold_case), hashlib.sha256(data).hexdigest(),
                              datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc), len(data)))
    return out


def load_inventory(path, strip=None, fold_case=True) -> list[Source]:
    """A listing exported from SharePoint, S3, Confluence, etc.: path, sha256 (or etag), modified, size."""
    rows = list(csv.DictReader(Path(path).read_text(encoding="utf-8-sig").splitlines()))
    return [Source(norm_path(_get(r, "path", "key", "url", "file") or "", strip, fold_case),
                   str(_get(r, "sha256", "hash", "etag", "checksum") or "").lower().strip('"'),
                   _dt(_get(r, "modified", "last_modified", "mtime", "updated")), int(float(_get(r, "size", "bytes") or 0)))
            for r in rows if _get(r, "path", "key", "url", "file")]


@dataclass
class Result:
    chunks: int
    docs_indexed: int
    docs_source: int
    orphan: dict = field(default_factory=dict)       # doc -> [chunk ids]
    changed: dict = field(default_factory=dict)      # doc -> {"chunks": [...], "how": "hash"|"mtime"}
    missing: list = field(default_factory=list)      # source docs with no chunks
    dup_groups: list = field(default_factory=list)   # [[chunk ids]] sharing identical text
    models: Counter = field(default_factory=Counter)
    empty: list = field(default_factory=list)
    oldest: datetime | None = None
    findings: list = field(default_factory=list)


def compare(chunks: list[Chunk], sources: list[Source], ignore_missing_ext=()) -> Result:
    src = {s.path: s for s in sources}
    by_doc = defaultdict(list)
    for c in chunks:
        by_doc[c.doc].append(c)
    r = Result(len(chunks), len(by_doc), len(src))
    for doc, cs in sorted(by_doc.items()):
        s = src.get(doc)
        ids = [c.chunk_id for c in cs]
        if s is None:
            r.orphan[doc] = ids
            continue
        hashes = {c.doc_hash for c in cs if c.doc_hash}
        last = max((c.indexed_at for c in cs if c.indexed_at), default=None)
        if hashes and s.sha256 and s.sha256 not in hashes:
            r.changed[doc] = {"chunks": ids, "how": "content hash differs"}
        elif not hashes and last and s.modified and s.modified > last:
            r.changed[doc] = {"chunks": ids, "how": f"modified {s.modified:%Y-%m-%d} after indexing {last:%Y-%m-%d}"}
        elif len(hashes) > 1:
            r.changed[doc] = {"chunks": ids, "how": "chunks from more than one version of the document"}
    r.missing = sorted(p for p in src if p not in by_doc and not p.endswith(tuple(ignore_missing_ext)))
    texts = defaultdict(list)
    for c in chunks:
        if c.text_hash:
            texts[c.text_hash].append(c)
    r.dup_groups = [[c.chunk_id for c in g] for g in texts.values() if len(g) > 1]
    r.models = Counter(c.model for c in chunks if c.model)
    r.empty = [c.chunk_id for c in chunks if c.length == 0]
    r.oldest = min((c.indexed_at for c in chunks if c.indexed_at), default=None)
    r.findings = findings(r)
    return r


def findings(r: Result) -> list[dict]:
    f = []
    add = lambda c, s, m: f.append({"code": c, "severity": s, "message": m})
    if r.orphan:
        n = sum(len(v) for v in r.orphan.values())
        add("RI01", "high", f"{n} chunks from {len(r.orphan)} deleted or moved documents are still searchable "
            f"(e.g. {', '.join(list(r.orphan)[:3])}); answers can quote content that no longer exists")
    if r.changed:
        n = sum(len(v["chunks"]) for v in r.changed.values())
        add("RI02", "high", f"{len(r.changed)} documents changed after they were indexed ({n} stale chunks), e.g. "
            + "; ".join(f"{d} ({v['how']})" for d, v in list(r.changed.items())[:3]))
    if r.missing:
        add("RI03", "medium", f"{len(r.missing)} source documents were never indexed, e.g. {', '.join(r.missing[:3])}")
    if r.dup_groups:
        extra = sum(len(g) - 1 for g in r.dup_groups)
        add("RI04", "low", f"{extra} duplicate chunks in {len(r.dup_groups)} group{'s' if len(r.dup_groups) != 1 else ''} take retrieval slots without adding anything")
    if len(r.models) > 1:
        add("RI05", "high", "chunks embedded with different models are mixed in one index: "
            + ", ".join(f"{m} ({n})" for m, n in r.models.most_common()) + "; similarity scores across them are not comparable")
    if r.empty:
        add("RI06", "low", f"{len(r.empty)} chunks have no text")
    return f


def plan(r: Result) -> dict:
    return {"delete_chunks": sorted({c for v in r.orphan.values() for c in v}),
            "reindex_documents": sorted(r.changed),
            "replace_chunks": sorted({c for v in r.changed.values() for c in v["chunks"]}),
            "index_documents": r.missing,
            "dedupe_chunks": sorted({c for g in r.dup_groups for c in g[1:]})}
