#!/usr/bin/env python3
"""Assemble the test site, with one <slug>/ per live branch holding the WASM build from that branch's newest CI run.

Calls `gh`, which authenticates with GH_TOKEN.
"""
import argparse
import html
import io
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

ARTIFACT = "wasm-artifacts"
# GitHub Pages rejects sites over 1 GB.
MAX_SITE_BYTES = 900 * 1024 * 1024


def gh_api(path: str, paginate: bool = False) -> bytes:
    flags = ["--paginate", "--slurp"] if paginate else []
    return subprocess.run(["gh", "api", *flags, path], capture_output=True, check=True).stdout


def newest_builds(repo: str) -> list[dict]:
    """Returns the newest unexpired build artifact of each live branch, newest first."""
    live = {b["name"] for page in json.loads(gh_api(f"repos/{repo}/branches?per_page=100", True)) for b in page}
    pages = json.loads(gh_api(f"repos/{repo}/actions/artifacts?name={ARTIFACT}&per_page=100", True))
    newest: dict[str, dict] = {}
    for artifact in (a for page in pages for a in page["artifacts"]):
        run = artifact["workflow_run"]
        if artifact["expired"] or run["head_branch"] not in live:
            continue
        # Run IDs grow in creation order, so an older run that finishes later never replaces a newer one.
        # A re-run attempt keeps its run ID and uploads a second artifact with a larger artifact ID.
        key = (run["id"], artifact["id"])
        if (old := newest.get(run["head_branch"])) is None or key > (old["workflow_run"]["id"], old["id"]):
            newest[run["head_branch"]] = artifact
    return sorted(newest.values(), key=lambda a: a["workflow_run"]["id"], reverse=True)


def write_index(site: Path, repo: str, builds: list[dict]) -> None:
    rows = "\n".join(
        f'<tr><td><a href="{html.escape(b["slug"])}/">{html.escape(b["branch"])}</a></td>'
        f'<td><a href="https://github.com/{repo}/commit/{b["commit"]}">{b["commit"][:10]}</a></td>'
        f'<td>{b["date"]}</td></tr>'
        for b in builds)
    (site / "index.html").write_text(f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Pepp test deployments</title></head>
<body><h1>Pepp test deployments</h1>
<table><tr><th>Branch</th><th>Commit</th><th>Built (UTC)</th></tr>
{rows}
</table></body></html>
""")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path, help="empty or missing directory to fill")
    parser.add_argument("--source-repo", default="Matthew-McRaven/Pepp", help="owner/name of the repo that ran CI")
    args = parser.parse_args()
    args.site.mkdir(parents=True, exist_ok=True)

    included, size = [], 0
    for artifact in newest_builds(args.source_repo):
        run = artifact["workflow_run"]
        slug = re.sub(r"[^A-Za-z0-9._-]", "-", run["head_branch"])
        # Branches that differ only in punctuation share a slug. The newest one keeps it.
        if any(b["slug"] == slug for b in included):
            print(f"Skipping {run['head_branch']}: {slug}/ already holds a newer branch")
            continue
        dest = args.site / slug
        zipfile.ZipFile(io.BytesIO(gh_api(f"repos/{args.source_repo}/actions/artifacts/{artifact['id']}/zip"))).extractall(dest)
        build = {"branch": run["head_branch"], "slug": slug, "commit": run["head_sha"], "date": artifact["created_at"]}
        (dest / "build.json").write_text(json.dumps(build, indent=2) + "\n")
        branch_size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
        # Builds arrive newest first, so the stalest branches drop out when the site is full.
        if size + branch_size > MAX_SITE_BYTES:
            shutil.rmtree(dest)
            print(f"Skipping {run['head_branch']}: the site is full")
            continue
        size += branch_size
        included.append(build)
        print(f"Added {run['head_branch']} at {run['head_sha']} (run {run['id']})")
    write_index(args.site, args.source_repo, included)


if __name__ == "__main__":
    main()
