#!/usr/bin/env python3
"""Calculate company Git Flow versions from live remote refs; never write Git state."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+\Z")


def git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"git {' '.join(args)} failed")
    return result.stdout.strip()


def version(text):
    return tuple(map(int, text.split("."))) if VERSION.fullmatch(text) else None


def tag_version(name):
    # Only historical tags may carry a prefix. Keep the original ref for Git checks.
    return version(name.removeprefix("v"))


def render(parts):
    return ".".join(map(str, parts))


def calculate(args):
    if args.production not in ("main", "master"):
        raise ValueError("production must be main or master")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", args.remote):
        raise ValueError("invalid remote name")
    finishing = args.mode.startswith("finish-")
    if finishing and args.bump not in ("patch", "minor", "major"):
        raise ValueError("finish requires --bump patch|minor|major after compatibility assessment")

    # Calculation-only callers may omit the branch outside release mode.
    if finishing and args.branch:
        kind, sep, _ = args.branch.removeprefix("refs/heads/").partition("/")
        expected = f"finish-{kind}" if sep and kind in ("hotfix", "release") else "finish-feature"
        if args.mode != expected:
            raise ValueError(f"branch {args.branch} requires {expected} mode")

    repo = Path(args.repo).resolve()
    if Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise ValueError("repo must be the repository root")

    production_ref = f"refs/heads/{args.production}"
    if finishing:
        # Branch numbers reserve no release tags. Only creation needs other branch names.
        refs = git(repo, "ls-remote", "--refs", args.remote, production_ref, "refs/tags/*")
    else:
        refs = git(repo, "ls-remote", "--heads", "--tags", args.remote)
    live = {}
    for line in refs.splitlines():
        sha, ref = line.split("\t", 1)
        live[ref] = sha

    production_sha = live.get(production_ref)
    if not production_sha:
        raise ValueError(f"remote {production_ref} is missing")
    tracking_ref = f"refs/remotes/{args.remote}/{args.production}"
    if git(repo, "rev-parse", "--verify", tracking_ref) != production_sha:
        raise ValueError("local remote-tracking production branch is stale; fetch and retry")

    merged_tags = set(git(repo, "tag", "--merged", tracking_ref).splitlines())
    local_tags = dict(
        line.split("\t", 1)
        for line in git(repo, "for-each-ref", "--format=%(refname)%09%(objectname)", "refs/tags").splitlines()
    )
    # Parse historical spellings numerically, but compare the exact tag objects.
    tags = []
    for ref in live:
        if ref.startswith("refs/tags/") and not ref.endswith("^{}"):
            name = ref.removeprefix("refs/tags/")
            parsed = tag_version(name)
            if parsed is not None:
                tags.append((parsed, name))

    # Once the highest reachable tag is verified, lower tags cannot change a finish.
    # Branch creation retains its original all-tags consistency check.
    reachable = []
    unmerged = []
    for number, name in sorted(tags, reverse=True):
        if finishing and reachable and number < reachable[0][0]:
            break
        ref = f"refs/tags/{name}"
        if local_tags.get(ref) != live[ref]:
            raise ValueError(f"local tag {name} differs from remote; fetch and retry")
        if name in merged_tags:
            reachable.append((number, name))
        else:
            unmerged.append(name)
    if not reachable:
        raise ValueError("no X.Y.Z or vX.Y.Z tag reachable from remote production branch")

    # A shallow boundary can hide a same-version alias or a higher production tag.
    if finishing and unmerged and git(repo, "rev-parse", "--is-shallow-repository") == "true":
        raise ValueError(f"shallow history cannot establish reachability of tag {unmerged[0]}")

    tag_number, tag_name = reachable[0]
    if finishing and len(reachable) > 1:
        # Only the top version remains. Distinct annotated tags can peel to one commit.
        objects = [live[f"refs/tags/{name}"] + "^{commit}" for _, name in reachable]
        commits = git(repo, "rev-parse", *objects).splitlines()
        if len(commits) != len(objects) or len(set(commits)) != 1:
            raise ValueError(f"ambiguous production commits for version {render(tag_number)}")
    if (tag_number, render(tag_number)) in reachable:
        tag_name = render(tag_number)
    result = {
        "status": "ok",
        "mode": args.mode,
        "production": args.production,
        "production_sha": production_sha,
        "base_tag": tag_name,
    }
    if finishing:
        major, minor, patch = tag_number
        if args.bump == "patch":
            minimum = (major, minor, patch + 1)
        elif args.bump == "minor":
            minimum = (major, minor + 1, 0)
        else:
            minimum = (major + 1, 0, 0)
        result.update(bump=args.bump, minimum_version=render(minimum))

    if args.mode == "create-hotfix":
        hotfixes = []
        for ref in live:
            if ref.startswith("refs/heads/hotfix/"):
                name = ref.removeprefix("refs/heads/hotfix/")
                parsed = version(name)
                if parsed is not None:
                    hotfixes.append((parsed, name))
        highest_hotfix = max(hotfixes) if hotfixes else None
        result["highest_remote_hotfix"] = highest_hotfix[1] if highest_hotfix else None
        highest = max(tag_number, highest_hotfix[0]) if highest_hotfix else tag_number
        candidate = render((highest[0], highest[1], highest[2] + 1))
        result["candidate"] = f"hotfix/{candidate}"
        if highest_hotfix and highest_hotfix[0] > tag_number and highest_hotfix[0][:2] != tag_number[:2]:
            result["status"] = "needs_review"
            result["reason"] = "highest hotfix uses a newer version line than the production tag"
        if f"refs/heads/hotfix/{candidate}" in live:
            raise ValueError("candidate hotfix branch already exists on remote")
    elif args.mode in ("finish-feature", "finish-hotfix"):
        result["candidate"] = render(minimum)
    else:
        if not args.branch or not args.branch.startswith("release/"):
            raise ValueError("release mode requires --branch release/X.Y.Z")
        target = args.branch.removeprefix("release/")
        parsed = version(target)
        if parsed is None or render(parsed) != target or parsed <= tag_number:
            raise ValueError("release version must be X.Y.Z without leading zeros and higher than production tag")
        if finishing and parsed < minimum:
            raise ValueError(f"release version must be at least {render(minimum)} for --bump {args.bump}")
        result["candidate"] = target

    if args.mode == "create-release":
        if f"refs/heads/{args.branch}" in live:
            raise ValueError("candidate release branch already exists on remote")

    candidate = result["candidate"]
    if finishing or args.mode == "create-release":
        # Compare numeric identities too: 02.0.1 must not bypass occupancy of 2.0.1.
        target_number = version(candidate)
        for number, name in tags:
            if number == target_number:
                raise ValueError(f"remote tag {name} already exists")
        if finishing:
            for ref in local_tags:
                name = ref.removeprefix("refs/tags/")
                if tag_version(name) == target_number:
                    raise ValueError(f"local tag {name} already exists")

    if args.mode == "create-release":
        # The exact release branch name was checked above.
        if f"refs/heads/hotfix/{candidate}" in live:
            result["status"] = "needs_review"
            result["reason"] = f"candidate version has another remote branch: hotfix/{candidate}"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("create-hotfix", "create-release", "finish-feature", "finish-hotfix", "finish-release"))
    parser.add_argument("--repo", default=".")
    parser.add_argument("--remote", required=True)
    parser.add_argument("--production", required=True)
    parser.add_argument("--branch", help="source branch; required for release modes")
    parser.add_argument("--bump", choices=("patch", "minor", "major"), help="assessed numeric increment; required for finish modes")
    args = parser.parse_args()
    try:
        print(json.dumps(calculate(args), ensure_ascii=False, separators=(",", ":")))
    except (ValueError, OSError) as exc:
        print(json.dumps({"status": "error", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
