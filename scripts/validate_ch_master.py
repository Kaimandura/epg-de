"""Swiss migration gate: all moved IDs must have actual, canonical programmes."""
import argparse
import json
from pathlib import Path

from audit_programme_freshness import audit_file
from audit_all_epg_products import inspect
from release_policy import audit
from datetime import datetime, timezone

def validate(path, reconciliation, migration, now=None):
    report = json.loads(reconciliation.read_text())
    expected = set(json.loads(migration.read_text())["channel_ids"])
    published = {cid for entry in report["mapping"]
                 for cid in entry["published_ids"].get("CH-MASTER.xml.gz", [])}
    missing = sorted(expected - published)
    freshness = audit_file(path, now or datetime.now(timezone.utc), 4)
    structure = inspect(path)
    identity = audit({"CH-MASTER.xml.gz": path})
    result = {"status": "passed" if not missing and freshness["status"] == "passed"
              and not structure["issues"] and identity["status"] == "passed" else "failed",
              "previous_master_ids": len(expected), "missing_migrated_ids": missing,
              "freshness": freshness, "structure": structure, "identity": identity}
    return result

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--guide", type=Path, required=True)
    p.add_argument("--reconciliation", type=Path, required=True)
    p.add_argument("--migration", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    a = p.parse_args()
    result = validate(a.guide, a.reconciliation, a.migration)
    a.report.write_text(json.dumps(result, indent=2))
    print("CH Master:", result["status"], result["freshness"]["fully_covered_channels"], "/", result["freshness"]["channels"],
          "missing migrated IDs:", len(result["missing_migrated_ids"]))
    return int(result["status"] != "passed")
if __name__ == "__main__":
    raise SystemExit(main())
