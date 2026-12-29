import json
import subprocess
import sys
from pathlib import Path

import pytest

from ragstale.cli import main
from ragstale.core import Chunk, Source, compare, load_inventory, load_manifest, norm_path, plan

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ex(tmp_path_factory):
    out = tmp_path_factory.mktemp("ex")
    subprocess.run([sys.executable, str(ROOT / "examples" / "make_example.py"), str(out)], check=True)
    return out


def _r(ex):
    from ragstale.core import scan_folder
    return compare(load_manifest(ex / "manifest.jsonl", ["/srv/kb"]), scan_folder(ex / "kb"))


def test_norm_path_handles_windows_prefix_and_case():
    assert norm_path(r"C:\Share\KB\Policies\Leave.md", [r"C:\Share\KB"]) == "policies/leave.md"
    assert norm_path("./a/B.md", fold_case=False) == "a/B.md"


def test_example_orphans_and_renames(ex):
    r = _r(ex)
    assert set(r.orphan) == {"it/wifi-guest.md", "policies/parental-leave-2025.md"}
    assert "it/guest-wifi.md" in r.missing  # renamed file shows as orphan + missing


def test_example_changed_documents_by_hash(ex):
    r = _r(ex)
    assert set(r.changed) == {"policies/travel.md", "it/password-reset.md"}
    assert all(v["how"] == "content hash differs" for v in r.changed.values())


def test_unchanged_documents_are_not_flagged(ex):
    r = _r(ex)
    assert "policies/leave.md" not in r.changed and "policies/leave.md" not in r.orphan


def test_mixed_models_and_duplicates(ex):
    r = _r(ex)
    codes = {f["code"] for f in r.findings}
    assert {"RI01", "RI02", "RI03", "RI04", "RI05"} <= codes
    assert set(r.models) == {"embed-v2", "embed-v3"}
    assert len(r.dup_groups) == 1 and len(r.dup_groups[0]) == 10


def test_mtime_fallback_when_no_hash():
    t0 = Source("a.md", "x", None, 1)
    from datetime import datetime, timezone
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    new = datetime(2026, 6, 1, tzinfo=timezone.utc)
    c = [Chunk("1", "a.md", "", "h1", old, "", 5), Chunk("2", "b.md", "", "h2", new, "", 5)]
    s = [Source("a.md", "aaa", new, 1), Source("b.md", "bbb", old, 1)]
    r = compare(c, s)
    assert list(r.changed) == ["a.md"] and "modified" in r.changed["a.md"]["how"]


def test_chunks_from_two_versions_flagged():
    c = [Chunk("1", "a.md", "h1", "t1", None, "", 5), Chunk("2", "a.md", "h2", "t2", None, "", 5)]
    r = compare(c, [Source("a.md", "h2", None, 1)])
    assert r.changed["a.md"]["how"].startswith("chunks from more than one")


def test_empty_chunks_and_csv_manifest(tmp_path):
    m = tmp_path / "m.csv"
    m.write_text("id,source,text,doc_hash\n1,a.md,hello,abc\n2,a.md,   ,abc\n")
    ch = load_manifest(m)
    r = compare(ch, [Source("a.md", "abc", None, 1)])
    assert r.empty == ["2"] and not r.changed
    assert any(f["code"] == "RI06" for f in r.findings)


def test_inventory_csv_with_etag(tmp_path):
    inv = tmp_path / "inv.csv"
    inv.write_text('key,etag,last_modified,size\nkb/a.md,"ABC",2026-12-01T00:00:00Z,10\n')
    s = load_inventory(inv, ["kb"])
    assert s[0].path == "a.md" and s[0].sha256 == "abc" and s[0].modified.year == 2026


def test_plan_contents(ex):
    p = plan(_r(ex))
    assert len(p["delete_chunks"]) == 6 and p["reindex_documents"] == ["it/password-reset.md", "policies/travel.md"]
    assert len(p["dedupe_chunks"]) == 9 and len(p["index_documents"]) == 4


def test_cli_outputs_and_fail_on(ex, tmp_path, capsys):
    args = [str(ex / "manifest.jsonl"), "--source-dir", str(ex / "kb"), "--strip-prefix", "/srv/kb",
            "--plan", str(tmp_path / "p.json"), "--md", str(tmp_path / "r.md"), "--json", str(tmp_path / "r.json")]
    assert main(args) == 0
    assert main(args + ["--fail-on", "high"]) == 1
    assert json.loads((tmp_path / "r.json").read_text())["plan"]["reindex_documents"]
    assert "| high | RI01 |" in (tmp_path / "r.md").read_text()


def test_cli_refuses_empty_source(tmp_path, ex, capsys):
    (tmp_path / "empty").mkdir()
    assert main([str(ex / "manifest.jsonl"), "--source-dir", str(tmp_path / "empty")]) == 2
    assert "refusing" in capsys.readouterr().err
