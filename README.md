# ragstale

Your RAG index drifts away from the documents it was built from. Policies get edited, files get deleted or renamed, new pages are added, and part of the index gets re-embedded with a newer model. The chatbot keeps answering from the old copy, and nobody notices until a user quotes a policy that was changed months ago.

`ragstale` compares a chunk manifest exported from your vector store with the current source documents and tells you exactly what is out of date, then writes a re-index plan your pipeline can act on.

## What it finds

| Code | Severity | Problem |
|---|---|---|
| RI01 | high | Orphaned chunks: the source document was deleted or moved, but its chunks are still searchable |
| RI02 | high | Stale chunks: the document changed after it was indexed (content hash, or modified time when no hash was stored), or its chunks come from two versions |
| RI03 | medium | Documents in the source that were never indexed |
| RI04 | low | Identical chunks (boilerplate footers, copied pages) taking retrieval slots |
| RI05 | high | Chunks embedded with different models mixed in one index, so similarity scores are not comparable |
| RI06 | low | Chunks with no text |

## Install and run

```bash
pip install git+https://github.com/nikbhtt/ragstale
ragstale manifest.jsonl --source-dir ./kb --strip-prefix /srv/kb --plan plan.json --md report.md
```

Or compare against a listing instead of a folder (SharePoint, S3 or Confluence export):

```bash
ragstale manifest.csv --inventory s3_listing.csv --strip-prefix s3://bucket/kb
```

`--fail-on high` makes it exit 1 for use in a scheduled CI job.

## Inputs

**Manifest**: JSONL (one chunk per line) or CSV. Metadata can be nested under `metadata`, the way LangChain, LlamaIndex, Chroma and pgvector exports usually look. Recognised fields:

- source path: `source`, `doc_path`, `path`, `file`, `doc_id`
- document hash at index time: `doc_hash`, `source_hash`, `content_hash`, `sha256`
- index time: `indexed_at`, `ingested_at`, `created_at` (ISO or epoch)
- model: `embedding_model`, `model`
- text: `text`, `content`, `page_content` (used for duplicate and empty checks)

**Source**: a folder (files are hashed with SHA-256), or a CSV with `path`/`key`, `sha256`/`etag`, `modified` and `size`.

Paths are normalised (slashes, prefix, case), so `C:\Share\KB\Policies\Leave.md` and `/srv/kb/policies/leave.md` match after `--strip-prefix`.

## Example

`python examples/make_example.py examples/out` builds a small HR and IT knowledge base and a manifest from a month earlier. Since then one policy was replaced, two were edited, one file was renamed, three were added, policies were re-embedded with a newer model, and a footer was chunked ten times.

```
ragstale: 36 chunks from 10 documents in the index; 12 documents in the source
  orphaned chunks 6 (2 docs)   stale chunks 8 (2 docs)   never indexed 4 docs   duplicate chunks 9
  oldest chunk indexed 2026-11-02; embedding models: embed-v2 (21), embed-v3 (15)

Findings:
  [high  ] RI01 6 chunks from 2 deleted or moved documents are still searchable ...
  [high  ] RI02 2 documents changed after they were indexed (8 stale chunks) ...
  [high  ] RI05 chunks embedded with different models are mixed in one index ...
  [medium] RI03 4 source documents were never indexed ...
  [low   ] RI04 9 duplicate chunks in 1 group take retrieval slots without adding anything
```

`plan.json` lists `delete_chunks`, `reindex_documents`, `replace_chunks`, `index_documents` and `dedupe_chunks`.

## Notes

- A renamed file shows up twice: its old path as orphaned and its new path as never indexed. That is the right action (delete and re-index).
- If the source is empty, `ragstale` stops instead of marking every chunk as orphaned, since an empty source usually means a wrong path or a failed export.
- Without stored document hashes, it falls back to modified time, which can flag files that were touched but not changed. Store a hash at ingestion if you can.

## Tests

```bash
pip install -e .[dev] && pytest
```

MIT licence.
