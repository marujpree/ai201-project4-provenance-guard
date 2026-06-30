import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "provenance.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS classifications (
                content_id        TEXT PRIMARY KEY,
                creator_id        TEXT NOT NULL,
                timestamp         TEXT NOT NULL,
                text_snippet      TEXT,
                llm_score         REAL,
                stylometric_score REAL,
                combined_score    REAL NOT NULL,
                confidence_band   TEXT NOT NULL,
                label_text        TEXT NOT NULL,
                status            TEXT DEFAULT 'classified'
            );

            CREATE TABLE IF NOT EXISTS appeals (
                appeal_id   TEXT PRIMARY KEY,
                content_id  TEXT NOT NULL REFERENCES classifications(content_id),
                creator_id  TEXT NOT NULL,
                reasoning   TEXT NOT NULL,
                timestamp   TEXT NOT NULL
            );
        """)


def log_classification(content_id, creator_id, timestamp, text_snippet,
                       llm_score, stylometric_score, combined_score,
                       confidence_band, label_text, status="classified"):
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO classifications
              (content_id, creator_id, timestamp, text_snippet, llm_score,
               stylometric_score, combined_score, confidence_band, label_text, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (content_id, creator_id, timestamp, text_snippet, llm_score,
             stylometric_score, combined_score, confidence_band, label_text, status),
        )


def log_appeal(appeal_id, content_id, creator_id, reasoning, timestamp):
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO appeals (appeal_id, content_id, creator_id, reasoning, timestamp)
            VALUES (?, ?, ?, ?, ?)
            """,
            (appeal_id, content_id, creator_id, reasoning, timestamp),
        )
        conn.execute(
            "UPDATE classifications SET status = 'under_review' WHERE content_id = ?",
            (content_id,),
        )


def get_classification(content_id):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM classifications WHERE content_id = ?", (content_id,)
        ).fetchone()
        return dict(row) if row else None


def get_log_entries(limit=50, offset=0):
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                c.content_id, c.creator_id, c.timestamp, c.text_snippet,
                c.llm_score, c.stylometric_score, c.combined_score,
                c.confidence_band, c.label_text, c.status,
                a.appeal_id, a.creator_id AS appeal_creator_id,
                a.reasoning AS appeal_reasoning,
                a.timestamp AS appeal_timestamp
            FROM classifications c
            LEFT JOIN appeals a ON c.content_id = a.content_id
            ORDER BY c.timestamp DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        return [dict(row) for row in rows]
