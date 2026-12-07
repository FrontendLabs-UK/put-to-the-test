#!/usr/bin/env python3
"""Write environment.json: per-file sha256 manifests of model snapshots and task directories, plus
software versions, so every artefact the experiment depends on is pinned by content.

Usage: x001_manifest.py OUT.json --model NAME=DIR ... --tasks DIR --protocol FILE [--image NAME]
Symlinks are followed for content (HF snapshots are symlink trees). Each entry records the relative
path, lstat type, mode bits, symlink target, size and sha256. The tree digest is the sha256 over the
sorted "path, type, mode, target, sha256" lines. Missing or empty roots and failed probes are fatal.
"""
import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
from datetime import datetime, timezone


def file_sha256(path, bufsize=8 * 1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                return h.hexdigest()
            h.update(b)


def tree_manifest(root):
    """Every entry records lstat type, mode bits and (for symlinks) the target, plus the content hash of
    what the path resolves to. Nothing is excluded. A missing or empty root is a hard error."""
    if not os.path.isdir(root):
        sys.exit(f"manifest: {root} is not a directory")
    entries = []
    for dp, dn, fn in os.walk(root, followlinks=True):
        dn.sort()
        for name in dn:
            full = os.path.join(dp, name)
            lst = os.lstat(full)
            e = {"path": os.path.relpath(full, root) + "/", "type": "dirlink" if stat.S_ISLNK(lst.st_mode) else "dir",
                 "mode": oct(stat.S_IMODE(lst.st_mode)), "size": 0, "sha256": ""}
            if stat.S_ISLNK(lst.st_mode):
                e["link_target"] = os.readlink(full)
            entries.append(e)
        for name in sorted(fn):
            full = os.path.join(dp, name)
            rel = os.path.relpath(full, root)
            st = os.lstat(full)
            kind = "symlink" if stat.S_ISLNK(st.st_mode) else "file" if stat.S_ISREG(st.st_mode) else "other"
            e = {"path": rel, "type": kind, "mode": oct(stat.S_IMODE(st.st_mode)),
                 "size": os.path.getsize(full), "sha256": file_sha256(full)}
            if kind == "symlink":
                e["link_target"] = os.readlink(full)
            entries.append(e)
    if not any(e["type"] in ("file", "symlink") for e in entries):
        sys.exit(f"manifest: {root} has no files")
    digest = hashlib.sha256("".join(f"{e['path']}\t{e['type']}\t{e['mode']}\t{e.get('link_target', '')}\t{e['sha256']}\n"
                                    for e in entries).encode()).hexdigest()
    return {"root": os.path.abspath(root), "files": len(entries), "bytes": sum(e["size"] for e in entries),
            "tree_sha256": digest, "entries": entries}


def run(cmd):
    """A failed probe is fatal: an environment record with a silently missing field is worse than none."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        sys.exit(f"manifest: probe {cmd[0]} failed: {e}")
    if r.returncode != 0 or not r.stdout.strip():
        sys.exit(f"manifest: probe {' '.join(cmd[:3])} exited {r.returncode}: {r.stderr.strip()[:200]}")
    return r.stdout.strip()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("--model", action="append", required=True, help="NAME=DIR (at least one)")
    p.add_argument("--tasks", required=True)
    p.add_argument("--protocol", required=True)
    p.add_argument("--image", default="vllm/vllm-openai:latest")
    a = p.parse_args()
    env = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "protocol_sha256": file_sha256(a.protocol),
        "vllm_image": {"name": a.image, "id": run(["docker", "image", "inspect", "-f", "{{.Id}}", a.image]),
                       "repo_digests": run(["docker", "image", "inspect", "-f", "{{json .RepoDigests}}", a.image])},
        "python_packages": run([sys.executable, "-m", "pip", "freeze"]).splitlines(),
        "nvidia": run(["nvidia-smi", "--query-gpu=index,name,driver_version,power.limit,memory.total", "--format=csv,noheader"]).splitlines(),
        "kernel": run(["uname", "-r"]),
        "models": {},
    }
    for spec in a.model:
        name, _, path = spec.partition("=")
        if not name or not path or name in env["models"]:
            sys.exit(f"manifest: bad or duplicate --model {spec!r}")
        env["models"][name] = tree_manifest(path)
        print(f"model {name}: {env['models'][name]['files']} files, tree {env['models'][name]['tree_sha256'][:16]}", flush=True)
    env["tasks"] = tree_manifest(a.tasks)
    print(f"tasks: {env['tasks']['files']} files, tree {env['tasks']['tree_sha256'][:16]}", flush=True)
    with open(a.out, "w") as f:
        json.dump(env, f, indent=1)


if __name__ == "__main__":
    main()
