"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS

# 内部台账随示例数据一起持久化，但不作为对外业务模块出现在概览和健康检查里。
INTERNAL_LEDGERS = {
    "entrust", "sample_custody", "analysis_method", "retained_sample", "recheck_case",
}


class Transaction:
    """One SQLite write transaction with lazily loaded module snapshots.

    Business operations sometimes have to validate and update several modules
    atomically (for example issuing a conclusion and marking the source report).
    The active transaction keeps those snapshots in one mapping so they are
    committed together or not at all.
    """

    def __init__(self, db: sqlite3.Connection, modules: tuple[str, ...] = ()):
        self.db = db
        self.records: dict[str, list[dict]] = {
            module: Store.read(db, module) for module in modules
        }

    def records_for(self, module: str) -> list[dict]:
        if module not in self.records:
            self.records[module] = Store.read(self.db, module)
        return self.records[module]


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar[Transaction | None]("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        with self.edit_many(module):
            yield

    @contextmanager
    def edit_many(self, *modules):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            transaction = Transaction(db, modules)
            token = self.active.set(transaction)
            try:
                yield transaction
                for module, records in transaction.records.items():
                    db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (json.dumps(records, ensure_ascii=False), module),
                    )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(name for name in SEED_ROWS if name not in INTERNAL_LEDGERS)

    def rows(self, module):
        transaction = self.active.get()
        if transaction:
            return transaction.records_for(module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                if key in INTERNAL_LEDGERS:
                    continue
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
