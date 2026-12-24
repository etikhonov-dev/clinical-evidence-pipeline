"""Compare names, column order, physical types and nullability with pinned OHDSI DDL."""

import hashlib
import sys
from pathlib import Path

import duckdb

expected = "40257d6a4fbb34adb080539f1aec323be24942df57937714f804f4219883920b"
ddl = Path(sys.argv[1]).read_bytes()
if hashlib.sha256(ddl).hexdigest() != expected:
    raise ValueError("unexpected upstream DDL checksum")
with duckdb.connect() as db:
    db.execute("create schema upstream")
    db.execute(ddl.decode().replace("@cdmDatabaseSchema", "upstream"))
    db.execute(
        (
            Path(__file__).resolve().parents[1] / "src/clinical_evidence/publication/schema.sql"
        ).read_text()
    )
    db.execute(
        (
            Path(__file__).resolve().parents[1]
            / "src/clinical_evidence/publication/release_schema.sql"
        ).read_text()
    )
    for name in [
        "person",
        "observation_period",
        "measurement",
        "drug_exposure",
        "condition_occurrence",
    ]:

        def columns(schema, name):
            return db.execute(
                """SELECT column_name,data_type,is_nullable FROM information_schema.columns
            WHERE table_schema=? AND table_name=? ORDER BY ordinal_position""",
                [schema, name],
            ).fetchall()

        local = columns("main", name)
        if not local or local != columns("upstream", name):
            raise ValueError(f"{name} differs from upstream")
        print(name, len(local), "columns match")
