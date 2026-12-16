"""Verify App2Docker SQLite snapshots without importing or starting the service."""

import argparse
from collections import Counter
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys


@contextmanager
def readonly(path):
    # Do not use immutable=1: the most recent committed pages can still be in WAL.
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db


def snapshot(source, destination):
    """Create a private, consistent copy. Never overwrite a previous backup."""
    with readonly(source) as db:
        os.close(os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        try:
            with closing(sqlite3.connect(destination)) as target:
                db.backup(target, pages=256)
                if target.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",):
                    raise ValueError("Snapshot failed SQLite integrity check")
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


def ident(name):
    return '"' + name.replace('"', '""') + '"'


def schema(db):
    if db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",):
        raise ValueError("Database failed SQLite integrity check")
    tables = {
        name: [row[1] for row in db.execute(f"PRAGMA table_info({ident(name)})")]
        for name, in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'"
        )
    }
    if not {"pipelines", "tasks", "deploy_configs"} <= tables.keys():
        raise ValueError("Expected an App2Docker database")
    return tables


def fingerprints(db, table, columns):
    # Compare a multiset, independent of row order and added columns. Only hashes
    # are held in memory. Do not print values, even for mismatching rows.
    fields = ", ".join(map(ident, columns))
    return Counter(
        hashlib.sha256(repr(row).encode()).digest()
        for row in db.execute(f"SELECT {fields} FROM {ident(table)}")
    )


def verify(source, candidate):
    with readonly(source) as before, readonly(candidate) as after:
        original, current = schema(before), schema(after)
        old_fk = Counter(before.execute("PRAGMA foreign_key_check"))
        new_fk = Counter(after.execute("PRAGMA foreign_key_check"))
        changed = {}
        counts = {}
        for table, columns in original.items():
            if not set(columns) <= set(current.get(table, [])):
                changed[table] = "missing table or column"
                continue
            expected = fingerprints(before, table, columns)
            actual = fingerprints(after, table, columns)
            counts[table] = sum(expected.values())
            if expected != actual:
                changed[table] = {
                    "missing": sum((expected - actual).values()),
                    "added": sum((actual - expected).values()),
                }
        # Compare individual FK entries, not just their count. Any change, even
        # a repair or rowid reassignment, requires separate migration review.
        return {
            "matched": not changed and old_fk == new_fk,
            "baseline_counts": counts,
            "added_tables": sorted(current.keys() - original.keys()),
            "changed_tables": changed,
            "baseline_fk_violations": sum(old_fk.values()),
            "new_fk_violations": sum((new_fk - old_fk).values()),
            "removed_fk_violations": sum((old_fk - new_fk).values()),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--snapshot", type=Path, help="new file in a private directory")
    action.add_argument("--compare", type=Path, help="restored or migrated copy")
    args = parser.parse_args()
    if args.snapshot:
        snapshot(args.source, args.snapshot)
        return 0
    if args.source.samefile(args.compare):
        parser.error("Compare two different database files")
    result = verify(args.source, args.compare)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["matched"] else 1


if __name__ == "__main__":
    sys.exit(main())
