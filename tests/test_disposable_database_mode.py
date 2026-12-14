"""The database-mode CI server applies exactly the migrations live has.

tests/disposable_database_mode.py mirrors live's migration ledger by hand
(LIVE_MIGRATION_HEAD). When a migration is applied on live (step 8 of
docs/internal-uat-coolify-deploy.md), move LIVE_MIGRATION_HEAD and this test's
expected head in the same change, so CI keeps testing live's schema.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.disposable_database_mode import LIVE_MIGRATION_HEAD, live_migrations  # noqa: E402
from webapp.postgres_migrations import migration_manifest  # noqa: E402

# Live's ledger since 26 Nov 2026 13:14 UTC: 001 to 013 applied (release 83309d9
# go-live record: POST check head 013, 12 applied, nothing pending).
EXPECTED_LIVE_HEAD = "013_quote_templates_postgres.sql"


class LiveMigrationHeadTests(unittest.TestCase):
    def test_database_mode_applies_live_migrations_and_no_later_one(self) -> None:
        self.assertEqual(LIVE_MIGRATION_HEAD, EXPECTED_LIVE_HEAD)
        ids = [item.migration_id for item in live_migrations()]
        self.assertEqual(ids[-1], EXPECTED_LIVE_HEAD)
        manifest = [item.migration_id for item in migration_manifest(ROOT / "migrations")]
        later = manifest[manifest.index(EXPECTED_LIVE_HEAD) + 1:]
        self.assertFalse([item for item in ids if item in later], "a migration live has not applied is in the CI database")
        self.assertEqual(ids, manifest[: manifest.index(EXPECTED_LIVE_HEAD) + 1])
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
