"""SQLite store for proposals and decisions. This is what makes re-runs safe.

Each proposal has a stable `key` (see matcher.make_key). When the pipeline runs again:
  - key already decided (approved / rejected / applied / failed) -> skipped, never re-proposed
  - key already pending                                         -> refreshed in place (evidence may change)
  - new key                                                      -> inserted as pending
Pending proposals that the latest run no longer produces are marked 'obsolete'
(e.g. someone fixed the CRM by hand), so reviewers never act on stale data.
"""
import json
import sqlite3
from datetime import datetime, timezone

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    key         TEXT PRIMARY KEY,
    type        TEXT NOT NULL,
    title       TEXT NOT NULL,
    payload     TEXT NOT NULL,           -- full proposal JSON
    status      TEXT NOT NULL,           -- pending | applied | rejected | failed | obsolete
    created_at  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    decided_at  TEXT,
    decided_by  TEXT,
    result      TEXT                     -- API response or error message
);
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    locations   INTEGER, accounts INTEGER,
    new_props   INTEGER, skipped INTEGER, confident INTEGER,
    confident_json TEXT
);
"""

# Human decisions are final. 'failed' (API error) and 'obsolete' are NOT final:
# the next run puts them back in the queue if the finding still holds.
DECIDED = ("applied", "rejected")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def connect(path=None):
    db = sqlite3.connect(path or config.DB_PATH)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def save_run(db, proposals, confident, n_locations, n_accounts):
    ts, new, skipped = now(), 0, 0
    produced = set()
    for p in proposals:
        produced.add(p["key"])
        row = db.execute("SELECT status FROM proposals WHERE key=?", (p["key"],)).fetchone()
        if row is None:
            db.execute("INSERT INTO proposals (key,type,title,payload,status,created_at,last_seen) "
                       "VALUES (?,?,?,?, 'pending', ?, ?)",
                       (p["key"], p["type"], p["title"], json.dumps(p), ts, ts))
            new += 1
        elif row["status"] in DECIDED:
            skipped += 1  # already decided by a human -> never re-propose
        else:  # pending / obsolete / failed -> refresh with latest evidence, back in the queue
            db.execute("UPDATE proposals SET payload=?, title=?, status='pending', last_seen=? WHERE key=?",
                       (json.dumps(p), p["title"], ts, p["key"]))
    # pending items the matcher no longer produces are stale
    for row in db.execute("SELECT key FROM proposals WHERE status='pending'").fetchall():
        if row["key"] not in produced:
            db.execute("UPDATE proposals SET status='obsolete', last_seen=? WHERE key=?", (ts, row["key"]))
    db.execute("INSERT INTO runs (started_at,locations,accounts,new_props,skipped,confident,confident_json) "
               "VALUES (?,?,?,?,?,?,?)",
               (ts, n_locations, n_accounts, new, skipped, len(confident), json.dumps(confident)))
    db.commit()
    return new, skipped


def list_proposals(db, status=None):
    q = "SELECT * FROM proposals" + (" WHERE status=?" if status else "") + " ORDER BY type, title"
    rows = db.execute(q, (status,) if status else ()).fetchall()
    return [dict(r, payload=json.loads(r["payload"])) for r in rows]


def get_proposal(db, key):
    r = db.execute("SELECT * FROM proposals WHERE key=?", (key,)).fetchone()
    return dict(r, payload=json.loads(r["payload"])) if r else None


def decide(db, key, status, who, result=""):
    db.execute("UPDATE proposals SET status=?, decided_at=?, decided_by=?, result=? WHERE key=?",
               (status, now(), who, result, key))
    db.commit()


def last_run(db):
    r = db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r, confident_list=json.loads(r["confident_json"] or "[]")) if r else None
