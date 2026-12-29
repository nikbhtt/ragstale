"""Build a small HR/IT knowledge base folder and an index manifest that has drifted from it.

The manifest was written when the index was built; since then a policy was deleted, two were edited,
one was renamed, three were added, part of the index was re-embedded with a newer model, and a
boilerplate footer was chunked many times.

Usage: python examples/make_example.py OUTDIR   -> OUTDIR/kb/..., OUTDIR/manifest.jsonl
"""
import hashlib
import json
import os
import sys
from pathlib import Path

DOCS = {
    "policies/leave.md": "# Leave policy\n\nEmployees get 24 days of annual leave.\n\nCarry-over is capped at 5 days.",
    "policies/travel.md": "# Travel policy\n\nBook economy for flights under 6 hours.\n\nSubmit receipts within 30 days.",
    "policies/expenses.md": "# Expenses\n\nMeals are reimbursed up to the daily limit.\n\nUse the expense tool for all claims.",
    "policies/remote-work.md": "# Remote work\n\nUp to 3 days a week from home.\n\nHome office allowance is paid once.",
    "it/vpn.md": "# VPN\n\nInstall the client from the portal.\n\nUse your SSO login.",
    "it/password-reset.md": "# Password reset\n\nUse the self-service page.\n\nPasswords expire every 90 days.",
    "it/laptop-policy.md": "# Laptops\n\nLaptops are replaced every 4 years.",
    "handbook/code-of-conduct.md": "# Code of conduct\n\nTreat colleagues with respect.",
}
FOOTER = "Questions? Contact the People team on the intranet."
INDEXED_AT = "2026-11-02T09:00:00Z"


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def chunks(path, text):
    return [p for p in text.split("\n\n") if p.strip()] + [FOOTER]


def main(out):
    out = Path(out)
    kb = out / "kb"
    manifest = []
    # index as it was built on 2 Nov
    old = dict(DOCS)
    old["policies/parental-leave-2025.md"] = "# Parental leave 2025\n\n16 weeks paid leave."
    old["it/wifi-guest.md"] = "# Guest wifi\n\nAsk reception for a voucher."
    for path, text in old.items():
        for i, c in enumerate(chunks(path, text)):
            model = "embed-v3" if path.startswith("policies/") and path != "policies/leave.md" else "embed-v2"
            manifest.append({"id": f"{path}#{i}", "text": c, "metadata": {"source": "/srv/kb/" + path, "doc_hash": sha(text),
                             "indexed_at": INDEXED_AT, "embedding_model": model}})
    # the knowledge base today
    now = dict(DOCS)
    now["policies/travel.md"] = now["policies/travel.md"].replace("6 hours", "8 hours")
    now["it/password-reset.md"] = now["it/password-reset.md"].replace("90 days", "180 days")
    now["it/guest-wifi.md"] = old["it/wifi-guest.md"]  # renamed
    now["policies/parental-leave-2026.md"] = "# Parental leave 2026\n\n20 weeks paid leave, split allowed."
    now["it/new-travel-portal.md"] = "# Travel portal\n\nAll bookings move to the new portal from 1 December."
    now["policies/sabbatical.md"] = "# Sabbatical\n\nAfter 5 years, up to 3 months unpaid."
    for path, text in now.items():
        f = kb / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        os.utime(f, (1767000000, 1767000000))  # a fixed mtime; hashes decide staleness here
    (out / "manifest.jsonl").write_text("\n".join(json.dumps(m) for m in manifest) + "\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "examples/out")
