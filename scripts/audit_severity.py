"""Gate pip-audit results on severity: print every finding, fail only on HIGH or CRITICAL.

pip-audit has no severity filter, so this reads its JSON report (`pip-audit -f json`) and looks
up each advisory in OSV (https://api.osv.dev) for its GitHub advisory severity. An advisory with
no severity anywhere is printed as a warning and does not fail the run.

Usage: python scripts/audit_severity.py pip-audit.json
Used by the "Dependency audit (npm + Python)" CI job. Stdlib only. See docs/dependencies.md.
"""

from __future__ import annotations

import functools
import json
import sys
import urllib.error
import urllib.request

OSV_URL = "https://api.osv.dev/v1/vulns/{}"
FAILING = {"HIGH", "CRITICAL"}


@functools.cache
def osv_severity(vuln_id: str) -> str | None:
    """Return the GitHub advisory severity (LOW/MODERATE/HIGH/CRITICAL) OSV has for an ID."""
    try:
        with urllib.request.urlopen(OSV_URL.format(vuln_id), timeout=30) as resp:
            record = json.load(resp)
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return None
        raise
    severity = record.get("database_specific", {}).get("severity")
    return severity.upper() if isinstance(severity, str) else None


def severity_for(vuln: dict[str, object]) -> str | None:
    ids = [str(vuln["id"])] + [str(a) for a in vuln.get("aliases", []) or []]  # type: ignore[union-attr]
    # GHSA records carry the severity label; try those first.
    ids.sort(key=lambda i: not i.startswith("GHSA-"))
    for vid in ids:
        sev = osv_severity(vid)
        if sev:
            return sev
    return None


def main(path: str) -> int:
    with open(path, encoding="utf-8") as fh:
        report = json.load(fh)
    deps = report["dependencies"]  # KeyError here means pip-audit didn't produce a report
    failing = 0
    found = 0
    for dep in deps:
        if "skip_reason" in dep:
            print(f"skipped {dep['name']}: {dep['skip_reason']}")
            continue
        seen: set[str] = set()
        for vuln in dep.get("vulns", []):
            if vuln["id"] in seen:  # pip-audit can repeat an advisory
                continue
            seen.add(vuln["id"])
            found += 1
            sev = severity_for(vuln) or "UNKNOWN"
            fixes = ", ".join(vuln.get("fix_versions", [])) or "none listed"
            line = f"{dep['name']} {dep['version']}: {vuln['id']} [{sev}] fixed in: {fixes}"
            if sev in FAILING:
                failing += 1
                print(f"::error::{line}")
            elif sev == "UNKNOWN":
                print(f"::warning::{line} (no severity in OSV; check it by hand)")
            else:
                print(line)
    print(f"{len(deps)} packages audited, {found} advisories, {failing} high or critical")
    return 1 if failing else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
