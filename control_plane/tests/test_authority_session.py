"""The authority session answers inside its budget without waiting for the planner's statistics.

Measured on CI runners: while the lifecycle tables were still unanalysed, every authority
exchange spent 30 to 50 ms compiling its plan with LLVM (JIT), and a Stop certification took
70 to 107 ms against the unchanged 100 ms limit. The session must never JIT.
"""

import psycopg
from test_api import DatabaseFixture
from control_plane.slot_authority import LIMIT, Ledger


class AuthoritySessionTests(DatabaseFixture):
    def session(self, options=""):
        db = psycopg.connect(self.kl_authority.dsn, options=options, autocommit=True)
        self.addCleanup(db.close)
        return db

    def test_the_budget_itself_is_unchanged(self):
        self.assertEqual(LIMIT, 0.1)
        db = self.session()
        Ledger(db)
        self.assertEqual(db.execute("SHOW statement_timeout").fetchone()[0], "80ms")

    def test_the_session_never_compiles_plans(self):
        db = self.session()
        Ledger(db)
        self.assertEqual(db.execute("SHOW jit").fetchone()[0], "off")

    def test_server_defaults_that_force_jit_do_not_apply(self):
        # The worst case: the server asks for JIT on every statement.
        db = self.session("-c jit=on -c jit_above_cost=0 -c jit_inline_above_cost=0")
        self.assertEqual(db.execute("SHOW jit").fetchone()[0], "on")
        Ledger(db)
        self.assertEqual(db.execute("SHOW jit").fetchone()[0], "off")

    def test_a_reconnected_session_never_compiles_plans(self):
        first = self.session()
        ledger = Ledger(
            first,
            lambda: self.session("-c jit=on -c jit_above_cost=0"),
        )
        first.close()
        ledger.state("00000000-0000-0000-0000-000000000000")
        self.assertIsNot(ledger.db, first)
        self.assertEqual(ledger.db.execute("SHOW jit").fetchone()[0], "off")

    def test_authority_statements_run_read_committed_whatever_the_default(self):
        # F-1: the Authority takes lifecycle lock 2 inside certify_*, so it needs the same guarantee.
        db = self.session("-c default_transaction_isolation=serializable")
        self.assertEqual(
            db.execute("SELECT current_setting('transaction_isolation')").fetchone()[0],
            "serializable",
        )
        Ledger(db)
        self.assertEqual(
            db.execute("SELECT current_setting('transaction_isolation')").fetchone()[0],
            "read committed",
        )
        self.assertEqual(db.execute("SHOW statement_timeout").fetchone()[0], "80ms")

    def test_a_role_default_of_serializable_does_not_reach_the_authority(self):
        with psycopg.connect(self.admin.dsn, autocommit=True) as admin:
            admin.execute(
                "ALTER ROLE kl_authority SET default_transaction_isolation = 'serializable'"
            )
        self.addCleanup(self._reset_role)
        first = self.session()
        self.assertEqual(
            first.execute("SHOW transaction_isolation").fetchone()[0], "serializable"
        )
        ledger = Ledger(
            first, lambda: self.session()
        )  # a reconnect also opens a serializable session
        self.assertEqual(
            ledger.db.execute("SHOW transaction_isolation").fetchone()[0],
            "read committed",
        )
        first.close()
        ledger.state("00000000-0000-0000-0000-000000000000")
        self.assertIsNot(ledger.db, first)
        self.assertEqual(
            ledger.db.execute("SHOW transaction_isolation").fetchone()[0],
            "read committed",
        )

    def _reset_role(self):
        with psycopg.connect(self.admin.dsn, autocommit=True) as admin:
            admin.execute("ALTER ROLE kl_authority RESET default_transaction_isolation")
