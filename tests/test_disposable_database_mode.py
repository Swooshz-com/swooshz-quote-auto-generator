"""The database-mode CI server runs on live's schema, and live's head is recorded.

tests/disposable_database_mode.py mirrors live's migration ledger by hand
(LIVE_MIGRATION_HEAD). When a migration is applied on live (step 8 of
docs/internal-uat-coolify-deploy.md), move LIVE_MIGRATION_HEAD and this test's
expected head in the same change. The app's database mode runs on live's head,
or on APP_MIGRATION_HEAD while the app requires a migration that live does not
have yet and the next release applies before its deploy: this test names each
such migration.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.disposable_database_mode import (  # noqa: E402
    APP_MIGRATION_HEAD, DATABASE_MODE_HEAD, LIVE_MIGRATION_HEAD, DisposableDatabase, live_migrations,
)
from webapp.postgres_migrations import migration_manifest  # noqa: E402

# Live's ledger since 29 Dec 2026 14:52 UTC: 001 to 021 applied (release b0bbdb2
# go-live record: 014 to 021 applied before the deploy).
EXPECTED_LIVE_HEAD = "021_quote_api_record_guards_postgres.sql"
# What the app requires and live does not have yet, in ledger order: the next release applies it before its deploy.
NEXT_RELEASE_BATCH: list[str] = ["022_telemetry_gateway_provider_postgres.sql"]


class LiveMigrationHeadTests(unittest.TestCase):
    def test_live_head_is_recorded_and_database_mode_runs_on_live_s_schema(self) -> None:
        self.assertEqual(LIVE_MIGRATION_HEAD, EXPECTED_LIVE_HEAD)
        live = [item.migration_id for item in live_migrations()]
        manifest = [item.migration_id for item in migration_manifest(ROOT / "migrations")]
        self.assertEqual(live, manifest[: manifest.index(EXPECTED_LIVE_HEAD) + 1])
        mode = [item.migration_id for item in live_migrations(DATABASE_MODE_HEAD)]
        self.assertEqual(mode, manifest[: len(mode)])
        self.assertEqual(len(mode), len(set(mode)))
        self.assertIn(APP_MIGRATION_HEAD, mode)
        # The CI database is live's schema plus exactly what the next release applies for the app, nothing else.
        self.assertEqual(mode, live + NEXT_RELEASE_BATCH)
        self.assertEqual(DisposableDatabase({}).migration_head, DATABASE_MODE_HEAD)


if __name__ == "__main__":
    unittest.main()
