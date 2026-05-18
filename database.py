import sqlite3
from contextlib import contextmanager


class Database:
    def __init__(self, path: str):
        self.path = path
        self._init_db()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, detect_types=sqlite3.PARSE_DECLTYPES)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self._conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS statements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL,
                    card_name TEXT NOT NULL DEFAULT 'My Card',
                    statement_month TEXT NOT NULL,
                    total_usage REAL DEFAULT 0,
                    total_installation REAL DEFAULT 0,
                    total_amount REAL DEFAULT 0,
                    uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(card_name, statement_month)
                );

                CREATE TABLE IF NOT EXISTS transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    statement_id INTEGER NOT NULL,
                    date TEXT,
                    description TEXT,
                    amount REAL NOT NULL,
                    category TEXT DEFAULT 'Other',
                    section TEXT DEFAULT 'usage',
                    raw_text TEXT,
                    FOREIGN KEY (statement_id) REFERENCES statements(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS category_keywords (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    keyword TEXT NOT NULL,
                    UNIQUE(category, keyword)
                );
            """)
            # Migrate: add card_name column if upgrading from older schema
            cols = [r[1] for r in conn.execute("PRAGMA table_info(statements)").fetchall()]
            if "card_name" not in cols:
                conn.execute("ALTER TABLE statements ADD COLUMN card_name TEXT NOT NULL DEFAULT 'My Card'")
                conn.execute("""
                    CREATE UNIQUE INDEX IF NOT EXISTS idx_stmt_card_month
                    ON statements(card_name, statement_month)
                """)

            count = conn.execute("SELECT COUNT(*) FROM category_keywords").fetchone()[0]
            if count == 0:
                self._insert_default_keywords(conn)

    def _insert_default_keywords(self, conn):
        defaults = {
            "Food & Dining": [
                "restaurant", "food", "cafe", "coffee", "pizza", "burger", "sushi",
                "kitchen", "grill", "bistro", "bakery", "delivery", "grab food",
                "foodpanda", "lineman", "mcdonald", "kfc", "starbucks", "shabu",
                "buffet", "noodle", "rice", "bar", "pub",
            ],
            "Shopping": [
                "central", "mall", "shop", "store", "market", "amazon", "lazada",
                "shopee", "lotus", "bigc", "makro", "ikea", "tops", "villa",
                "retail", "fashion", "clothing", "outlet", "robinson", "the mall",
                "future park", "seacon", "terminal 21",
            ],
            "Travel & Transport": [
                "airline", "hotel", "flight", "airbnb", "booking", "agoda", "grab",
                "bolt", "taxi", "fuel", "gasoline", "ptt", "bts", "mrt", "airport",
                "parking", "toll", "train", "bus", "lyft", "uber", "traveloka",
            ],
            "Health & Beauty": [
                "pharmacy", "hospital", "clinic", "doctor", "dental", "spa", "gym",
                "fitness", "wellness", "beauty", "salon", "drug", "med", "health",
                "boots", "watsons", "vitamin", "cosmetic", "skincare",
            ],
        }
        rows = [(cat, kw) for cat, kws in defaults.items() for kw in kws]
        conn.executemany(
            "INSERT OR IGNORE INTO category_keywords (category, keyword) VALUES (?, ?)", rows
        )

    # --- Statements ---

    def save_statement(
        self, filename: str, card_name: str, statement_month: str, transactions: list
    ) -> int:
        total_usage = sum(t["amount"] for t in transactions if t.get("section") == "usage")
        total_installation = sum(t["amount"] for t in transactions if t.get("section") == "installation")
        total_amount = total_usage + total_installation

        with self._conn() as conn:
            conn.execute(
                """INSERT INTO statements
                       (filename, card_name, statement_month, total_usage, total_installation, total_amount)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(card_name, statement_month) DO UPDATE SET
                     filename=excluded.filename,
                     total_usage=excluded.total_usage,
                     total_installation=excluded.total_installation,
                     total_amount=excluded.total_amount,
                     uploaded_at=CURRENT_TIMESTAMP""",
                (filename, card_name, statement_month, total_usage, total_installation, total_amount),
            )
            stmt_id = conn.execute(
                "SELECT id FROM statements WHERE card_name=? AND statement_month=?",
                (card_name, statement_month),
            ).fetchone()[0]

            conn.execute("DELETE FROM transactions WHERE statement_id=?", (stmt_id,))
            conn.executemany(
                """INSERT INTO transactions
                       (statement_id, date, description, amount, category, section, raw_text)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        stmt_id,
                        t.get("date"),
                        t.get("description"),
                        t["amount"],
                        t.get("category", "Other"),
                        t.get("section", "usage"),
                        t.get("raw", ""),
                    )
                    for t in transactions
                ],
            )
            return stmt_id

    def get_statements(self) -> list:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM statements ORDER BY statement_month DESC, card_name"
            ).fetchall()]

    def get_card_names(self) -> list[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT card_name FROM statements ORDER BY card_name"
            ).fetchall()
            return [r[0] for r in rows]

    def delete_statement(self, statement_id: int):
        with self._conn() as conn:
            conn.execute("DELETE FROM statements WHERE id=?", (statement_id,))

    # --- Transactions ---

    def get_transactions(self, statement_id: int = None, card_name: str = None) -> list:
        with self._conn() as conn:
            if statement_id:
                rows = conn.execute(
                    """SELECT t.*, s.statement_month, s.card_name FROM transactions t
                       JOIN statements s ON t.statement_id = s.id
                       WHERE t.statement_id=? ORDER BY t.date""",
                    (statement_id,),
                ).fetchall()
            elif card_name:
                rows = conn.execute(
                    """SELECT t.*, s.statement_month, s.card_name FROM transactions t
                       JOIN statements s ON t.statement_id = s.id
                       WHERE s.card_name=?
                       ORDER BY s.statement_month DESC, t.date""",
                    (card_name,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT t.*, s.statement_month, s.card_name FROM transactions t
                       JOIN statements s ON t.statement_id = s.id
                       ORDER BY s.statement_month DESC, s.card_name, t.date"""
                ).fetchall()
            return [dict(r) for r in rows]

    def update_transaction_category(self, transaction_id: int, category: str):
        with self._conn() as conn:
            conn.execute(
                "UPDATE transactions SET category=? WHERE id=?", (category, transaction_id)
            )

    # --- Analytics ---

    def get_monthly_summary(self, card_name: str = None) -> list:
        with self._conn() as conn:
            if card_name:
                return [dict(r) for r in conn.execute(
                    """SELECT statement_month, card_name,
                              SUM(CASE WHEN section='usage' THEN amount ELSE 0 END) AS usage_total,
                              SUM(CASE WHEN section='installation' THEN amount ELSE 0 END) AS installation_total,
                              SUM(amount) AS total
                       FROM transactions t JOIN statements s ON t.statement_id = s.id
                       WHERE s.card_name=?
                       GROUP BY statement_month, card_name ORDER BY statement_month""",
                    (card_name,),
                ).fetchall()]
            # All cards combined + per-card rows
            return [dict(r) for r in conn.execute(
                """SELECT statement_month,
                          SUM(CASE WHEN section='usage' THEN amount ELSE 0 END) AS usage_total,
                          SUM(CASE WHEN section='installation' THEN amount ELSE 0 END) AS installation_total,
                          SUM(amount) AS total
                   FROM transactions t JOIN statements s ON t.statement_id = s.id
                   GROUP BY statement_month ORDER BY statement_month"""
            ).fetchall()]

    def get_monthly_summary_per_card(self) -> list:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                """SELECT statement_month, s.card_name,
                          SUM(CASE WHEN section='usage' THEN amount ELSE 0 END) AS usage_total,
                          SUM(CASE WHEN section='installation' THEN amount ELSE 0 END) AS installation_total,
                          SUM(amount) AS total
                   FROM transactions t JOIN statements s ON t.statement_id = s.id
                   GROUP BY statement_month, s.card_name ORDER BY statement_month, s.card_name"""
            ).fetchall()]

    def get_category_summary(self, months: list = None, card_name: str = None) -> list:
        with self._conn() as conn:
            conditions, params = [], []
            if months:
                conditions.append(f"s.statement_month IN ({','.join('?'*len(months))})")
                params.extend(months)
            if card_name:
                conditions.append("s.card_name=?")
                params.append(card_name)
            where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
            rows = conn.execute(
                f"""SELECT category, SUM(amount) AS total, COUNT(*) AS count
                    FROM transactions t JOIN statements s ON t.statement_id = s.id
                    {where}
                    GROUP BY category ORDER BY total DESC""",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Keywords ---

    def get_category_keywords(self) -> list:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM category_keywords ORDER BY category, keyword"
            ).fetchall()]

    def add_keyword(self, category: str, keyword: str):
        with self._conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO category_keywords (category, keyword) VALUES (?, ?)",
                (category, keyword.lower().strip()),
            )

    def delete_keyword(self, keyword_id: int):
        with self._conn() as conn:
            conn.execute("DELETE FROM category_keywords WHERE id=?", (keyword_id,))
