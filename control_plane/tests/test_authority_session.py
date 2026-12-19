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
