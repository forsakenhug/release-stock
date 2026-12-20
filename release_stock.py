"""Check expected GitHub Release files using a read-only metadata snapshot."""
import argparse
from hashlib import sha256
import json
import re
import sys


def check(release, tag, expected, require_draft=False, staged=None):
    if (not isinstance(release, dict) or type(release.get("draft")) is not bool
            or not isinstance(release.get("tag_name"), str)
            or not isinstance(release.get("assets"), list)):
        raise ValueError("expected a GitHub REST release object with tag_name, draft and assets")
    assets = {}
    for asset in release["assets"]:
        if (not isinstance(asset, dict) or not isinstance(asset.get("name"), str)
                or not asset["name"] or type(asset.get("size")) is not int or asset["size"] < 0
                or not isinstance(asset.get("state"), str)):
            raise ValueError("expected name, size and state for each release asset")
        if asset["name"] in assets:
            raise ValueError(f"duplicate asset name in snapshot: {asset['name']!r}")
        assets[asset["name"]] = asset

    findings = []
    if release["tag_name"] != tag:
        findings.append({"issue": "wrong-tag", "expected": tag, "actual": release["tag_name"]})
    if require_draft and not release["draft"]:
        findings.append({"issue": "not-draft"})

    ready = []
    for name in expected:
        asset = assets.get(name)
        if asset is None:
            findings.append({"issue": "missing-asset", "name": name})
        elif asset["state"] != "uploaded":
            findings.append({"issue": "asset-not-uploaded", "name": name, "state": asset["state"]})
        elif asset["size"] == 0:
            findings.append({"issue": "empty-asset", "name": name})
        else:
            item = {"name": name, "size": asset["size"]}
            if staged is not None:
                digest = asset.get("digest")
                if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                    findings.append({"issue": "asset-digest-unavailable", "name": name})
                    continue
                with open(staged[name], "rb") as stream:
                    local = sha256()
                    size = 0
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        local.update(chunk)
                        size += len(chunk)
                if size != asset["size"] or f"sha256:{local.hexdigest()}" != digest:
                    findings.append({"issue": "asset-digest-mismatch", "name": name})
                    continue
                item["digest"] = digest
            ready.append(item)
    return {"tag": release["tag_name"], "status": "draft" if release["draft"] else "published",
            "ready": ready, "findings": findings}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("snapshot", help="release JSON file, or - for stdin")
    p.add_argument("--tag", required=True, help="exact expected tag")
    p.add_argument("--expect", action="append", required=True, help="exact expected asset name; repeatable")
    p.add_argument("--require-draft", action="store_true", help="fail if the release is already public")
    p.add_argument("--staged-file", action="append", metavar="NAME=PATH", help="compare API digest against this local asset; repeat for every expected name")
    p.add_argument("--json", action="store_true")
    a = p.parse_args()
    if not a.tag.strip() or any(not name.strip() for name in a.expect) or len(set(a.expect)) != len(a.expect):
        p.error("tag and unique, nonempty expected asset names are required")
    staged = None
    if a.staged_file:
        staged = {}
        for mapping in a.staged_file:
            name, separator, path = mapping.partition("=")
            if not separator or not name or not path or name in staged:
                p.error("--staged-file expects unique NAME=PATH mappings")
            staged[name] = path
        if set(staged) != set(a.expect):
            p.error("--staged-file must map every expected name and no others")
    try:
        if a.snapshot == "-":
            release = json.load(sys.stdin)
        else:
            with open(a.snapshot, encoding="utf-8-sig") as source:
                release = json.load(source)
        result = check(release, a.tag, a.expect, a.require_draft, staged)
    except (OSError, ValueError) as err:
        p.exit(2, f"release-stock: {err}\n")
    if a.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{result['tag']!r}: {result['status']}")
        for item in result["ready"]:
            print(f"  OK {item['name']!r}: {item['size']} bytes")
        for finding in result["findings"]:
            issue = finding["issue"]
            fields = ", ".join(f"{k}={v!r}" for k, v in finding.items() if k != "issue")
            print(f"  FAIL {issue}" + (f": {fields}" if fields else ""))
    return int(bool(result["findings"]))


if __name__ == "__main__":
    sys.exit(main())
