"""Combine local scanner evidence for one Workbench revision without network access."""

import json
import os
import re
import sys
from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .domain import REPO
from .github import Row
from .signals import findings

type Lock = Literal["uv.lock", "tools/airsign-bot/uv.lock"]
type Text = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.+:-]{1,128}$")]
LIMIT = 1048576


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Advisory(Strict):
    provider: Literal["OSV"]
    path: Lock
    advisory: Text
    package: Text
    version: str


class Summary(Strict):
    path: Lock
    count: int = Field(ge=0)
    findings: list[Advisory] = Field(max_length=50)


class Vulnerability(BaseModel):
    id: Text
    aliases: list[Text] = Field(default_factory=list, max_length=64)


class Package(BaseModel):
    name: Text
    version: str | None = None
    vulns: list[Vulnerability] | None = None
    skip_reason: str | None = None


class Audit(BaseModel):
    dependencies: list[Package] = Field(max_length=2000)


class Evidence(Strict):
    repository: Literal["abhinavtie2008/airsign-workbench"]
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    osv: list[Summary] = Field(max_length=2)
    pip_audit: dict[Lock, Audit]


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data: dict[str, object] = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("duplicate field")
        data[key] = value
    return data


def reject_constant(value: str) -> None:
    raise ValueError("invalid JSON constant")


def normalize_aliases(rows: list[Row]) -> dict[tuple[str, str, str, str], list[str]]:
    """Resolve connected aliases only within one inventory, package and version."""
    buckets: dict[tuple[str, str, str], list[Row]] = {}
    for row in rows:
        buckets.setdefault((row["path"], row["package"], row["version"]), []).append(
            row
        )
    aliases: dict[tuple[str, str, str, str], list[str]] = {}
    for key, entries in buckets.items():
        graph: dict[str, set[str]] = {}
        for entry in entries:
            name = entry["advisory"]
            graph.setdefault(name, set())
            for alias in entry["aliases"]:
                graph[name].add(alias)
                graph.setdefault(alias, set()).add(name)
        canonical: dict[str, str] = {}
        for name in sorted(graph):
            if name in canonical:
                continue
            pending = [name]
            members = []
            while pending:
                node = pending.pop()
                if node in canonical:
                    continue
                canonical[node] = name
                members.append(node)
                pending.extend(graph[node])
            aliases[(*key, name)] = sorted(members)[1:]
        for entry in entries:
            entry["advisory"] = canonical[entry["advisory"]]
    return aliases


def supported(version: str) -> bool:
    return re.fullmatch(r"[a-zA-Z0-9_.+:-]{1,128}", version) is not None


def summarize(raw: bytes) -> dict[str, object]:
    if len(raw) > LIMIT:
        raise ValueError
    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_keys,
            parse_constant=reject_constant,
        )
    except RecursionError as exc:
        raise ValueError("excessive nesting") from exc
    bundle = Evidence.model_validate(parsed)
    rows: list[Row] = []
    partial = False
    expected = {
        (provider, path)
        for provider in ("OSV", "pip-audit")
        for path in ("uv.lock", "tools/airsign-bot/uv.lock")
    }

    def add(
        provider: str,
        path: str,
        advisory: str,
        name: str,
        version: str,
        aliases: list[str] | None = None,
    ) -> None:
        nonlocal partial
        if "redacted" in (advisory, name, version) or not supported(version):
            partial = True
            return
        if aliases and "redacted" in aliases:
            partial = True
            aliases = [a for a in aliases if a != "redacted"]
        if len(rows) >= 2000:
            raise ValueError
        rows.append(
            {
                "provider": provider,
                "source": bundle.commit,
                "path": path,
                "advisory": advisory,
                "aliases": aliases or [],
                "package": re.sub(r"[-_.]+", "-", name).lower(),
                "version": version,
            }
        )

    for report in bundle.osv:
        if ("OSV", report.path) not in expected:
            raise ValueError("duplicate inventory")
        expected.remove(("OSV", report.path))
        if report.count < len(report.findings):
            raise ValueError
        partial |= report.count != len(report.findings)
        for item in report.findings:
            if item.path != report.path:
                raise ValueError
            add("OSV", item.path, item.advisory, item.package, item.version)
    for path, audit in bundle.pip_audit.items():
        expected.remove(("pip-audit", path))
        partial |= not audit.dependencies
        for pkg in audit.dependencies:
            if pkg.vulns and (pkg.skip_reason is not None or pkg.version is None):
                raise ValueError("inconsistent package findings")
            if pkg.skip_reason is not None or pkg.version is None or pkg.vulns is None:
                partial = True
                continue
            if not supported(pkg.version):
                partial = True
                continue
            for vuln in pkg.vulns:
                add("pip-audit", path, vuln.id, pkg.name, pkg.version, vuln.aliases)
    aliases = normalize_aliases(rows)
    groups = [
        {
            **item["identity"],
            "aliases": aliases[
                (
                    item["identity"]["path"],
                    item["identity"]["package"],
                    item["identity"]["version"],
                    item["identity"]["advisory"],
                )
            ],
            "providers": sorted(provider for provider, _ in item["sources"]),
        }
        for item in findings(rows)
    ]
    groups.sort(key=lambda g: (g["path"], g["package"], g["version"], g["advisory"]))
    return {
        "repository": REPO,
        "commit": bundle.commit,
        "verified": False,
        "partial": partial or bool(expected),
        "missing": sorted(expected),
        "groups": groups,
    }


def run(env: Mapping[str, str], args: list[str] | None = None) -> int:
    args = sys.argv[1:] if args is None else args
    usage = "Usage: airsign-bot findings < bundle.json (offline, local use only)"
    if args in (["--help"], ["-h"]):
        print(usage)
        return 0
    if env.get("CI") or env.get("GITHUB_ACTIONS") or args:
        print(usage, file=sys.stderr)
        return 2
    try:
        print(json.dumps(summarize(sys.stdin.buffer.read(LIMIT + 1)), sort_keys=True))
        return 0
    except (KeyError, ValueError, OSError):
        print("Invalid or oversized Workbench scanner bundle.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run(os.environ))
