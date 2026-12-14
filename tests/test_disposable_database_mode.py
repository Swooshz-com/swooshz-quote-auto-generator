"""The database-mode CI server applies the migrations the app requires, and live's head is recorded.

tests/disposable_database_mode.py mirrors live's migration ledger by hand
(LIVE_MIGRATION_HEAD). When a migration is applied on live (step 8 of
docs/internal-uat-coolify-deploy.md), move LIVE_MIGRATION_HEAD and this test's
expected head in the same change. The app's database mode runs on
APP_MIGRATION_HEAD: since #209 row 6 the app requires 019, and the next release
applies 014 to 019 on live together before its deploy (owner decision
INT-SQAG-202612140023), so this test pins that batch as the only gap.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.disposable_database_mode import (  # noqa: E402
    APP_MIGRATION_HEAD, LIVE_MIGRATION_HEAD, DisposableDatabase, live_migrations,
)
from webapp.postgres_migrations import migration_manifest  # noqa: E402

# Live's ledger since 26 Nov 2026 13:14 UTC: 001 to 013 applied (release 83309d9
# go-live record: POST check head 013, 12 applied, nothing pending).
EXPECTED_LIVE_HEAD = "013_quote_templates_postgres.sql"
# What the next release applies on live before its deploy, in ledger order.
NEXT_RELEASE_BATCH = [
    "014_quote_service_postgres.sql",
    "015_quote_api_startup_readiness_postgres.sql",
    "016_quote_api_private_uploads_postgres.sql",
    "017_quote_api_staged_results_postgres.sql",
    "018_quote_api_service_custody_postgres.sql",
    "019_quote_generation_admission_postgres.sql",
]


class LiveMigrationHeadTests(unittest.TestCase):
    def test_live_head_is_recorded_and_database_mode_runs_on_the_app_head(self) -> None:
        self.assertEqual(LIVE_MIGRATION_HEAD, EXPECTED_LIVE_HEAD)
        live = [item.migration_id for item in live_migrations()]
        manifest = [item.migration_id for item in migration_manifest(ROOT / "migrations")]
        self.assertEqual(live, manifest[: manifest.index(EXPECTED_LIVE_HEAD) + 1])
        app = [item.migration_id for item in live_migrations(APP_MIGRATION_HEAD)]
        self.assertEqual(app[-1], APP_MIGRATION_HEAD)
        self.assertEqual(app, manifest[: len(app)])
        self.assertEqual(len(app), len(set(app)))
        # The CI database is live's schema plus exactly the owner-approved batch, nothing else.
        self.assertEqual(app[len(live):], NEXT_RELEASE_BATCH)
        self.assertEqual(DisposableDatabase({}).migration_head, APP_MIGRATION_HEAD)


if __name__ == "__main__":
    unittest.main()
