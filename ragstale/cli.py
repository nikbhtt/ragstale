"""ragstale command line."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import compare, load_inventory, load_manifest, plan, scan_folder

SEV = {"high": 3, "medium": 2, "low": 1, "info": 0}


def text(r) -> str:
    out = [f"ragstale: {r.chunks:,} chunks from {r.docs_indexed:,} documents in the index; {r.docs_source:,} documents in the source",
           f"  orphaned chunks {sum(len(v) for v in r.orphan.values()):,} ({len(r.orphan)} docs)   "
           f"stale chunks {sum(len(v['chunks']) for v in r.changed.values()):,} ({len(r.changed)} docs)   "
           f"never indexed {len(r.missing)} docs   duplicate chunks {sum(len(g) - 1 for g in r.dup_groups)}"]
    if r.oldest:
        out.append(f"  oldest chunk indexed {r.oldest:%Y-%m-%d}; embedding models: "
                   + (", ".join(f"{m} ({n:,})" for m, n in r.models.most_common()) or "not recorded"))
    out += ["", "Findings:"] + [f"  [{f['severity']:<6}] {f['code']} {f['message']}"
                                for f in sorted(r.findings, key=lambda f: -SEV[f["severity"]])] if r.findings else ["", "Index matches the source."]
    return "\n".join(out) + "\n"


def markdown(r, p) -> str:
    out = ["# RAG index freshness", "", f"- Chunks: {r.chunks:,} from {r.docs_indexed:,} documents; source has {r.docs_source:,} documents",
           f"- To delete: {len(p['delete_chunks']):,} chunks; to re-index: {len(p['reindex_documents'])} documents; "
           f"to add: {len(p['index_documents'])} documents; duplicates: {len(p['dedupe_chunks'])} chunks", "",
           "| Severity | Code | Finding |", "|---|---|---|"]
    out += [f"| {f['severity']} | {f['code']} | {f['message']} |" for f in sorted(r.findings, key=lambda f: -SEV[f["severity"]])]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ragstale", description="Compare a RAG index manifest with its source documents and build a re-index plan.")
    ap.add_argument("manifest", help="chunk manifest: JSONL (one chunk per line, metadata may be nested) or CSV")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--source-dir", help="folder with the current source documents")
    src.add_argument("--inventory", help="CSV listing of the source (path, sha256/etag, modified, size)")
    ap.add_argument("--strip-prefix", action="append", default=[], help="prefix to remove from manifest/inventory paths (repeatable)")
    ap.add_argument("--case-sensitive", action="store_true")
    ap.add_argument("--plan", help="write the re-index plan (JSON) here")
    ap.add_argument("--md"); ap.add_argument("--json")
    ap.add_argument("--fail-on", choices=["high", "medium", "low", "never"], default="never")
    a = ap.parse_args(argv)
    fold = not a.case_sensitive
    try:
        chunks = load_manifest(a.manifest, a.strip_prefix, fold)
        sources = scan_folder(a.source_dir, fold) if a.source_dir else load_inventory(a.inventory, a.strip_prefix, fold)
    except (OSError, ValueError) as e:
        print(f"ragstale: {e}", file=sys.stderr)
        return 2
    if not chunks:
        print("ragstale: no chunks with a source path in the manifest", file=sys.stderr)
        return 2
    if not sources:
        print("ragstale: the source is empty; refusing to mark every chunk as orphaned", file=sys.stderr)
        return 2
    r = compare(chunks, sources)
    p = plan(r)
    print(text(r))
    if a.plan:
        Path(a.plan).write_text(json.dumps(p, indent=2), encoding="utf-8")
    if a.md:
        Path(a.md).write_text(markdown(r, p), encoding="utf-8")
    if a.json:
        Path(a.json).write_text(json.dumps({"chunks": r.chunks, "docs_indexed": r.docs_indexed, "docs_source": r.docs_source,
                                            "orphan": r.orphan, "changed": r.changed, "missing": r.missing,
                                            "duplicate_groups": r.dup_groups, "models": dict(r.models),
                                            "findings": r.findings, "plan": p}, indent=2), encoding="utf-8")
    if a.fail_on != "never" and any(SEV[f["severity"]] >= SEV[a.fail_on] for f in r.findings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
