"""Apply pending migrations to data/app.duckdb (run before seed_rules.py)."""

from pathlib import Path

import duckdb

from website.db import run_migrations
from website.services.standardise_followup import complete_standardisation

db_path = Path("data/app.duckdb")
con = duckdb.connect(str(db_path))
run_migrations(con)
complete_standardisation(con)
con.close()
print("Migrations applied.")
