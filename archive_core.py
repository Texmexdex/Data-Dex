"""Shared local retrieval and analysis helpers (distributable edition)."""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

from config import (
    CHROMA_DIR, COLLECTION_NAME, DB_PATH, EMBED_MODEL_NAME, load_config,
)


def llm_base_url() -> str:
    return os.getenv("LM_STUDIO_URL", load_config().get("llm_base_url", "http://127.0.0.1:1234/v1"))


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def archive_stats():
    with connect() as conn:
        return dict(conn.execute("""
            SELECT
              (SELECT COUNT(*) FROM messages) messages,
              (SELECT COUNT(*) FROM threads) threads,
              (SELECT COUNT(*) FROM participants WHERE is_owner=0) people,
              (SELECT COUNT(*) FROM exports) exports,
              (SELECT MIN(sent_at) FROM messages WHERE sent_at IS NOT NULL) first_date,
              (SELECT MAX(sent_at) FROM messages WHERE sent_at IS NOT NULL) last_date
        """).fetchone())


def safe_fts_query(text: str) -> str:
    stop = {"a","an","the","and","or","with","to","of","in","on","for","is",
            "was","were","what","who","how","my","me","i","you","your","about"}
    words = [word for word in re.findall(r"[\w@.'-]+", text, flags=re.UNICODE)
             if word.casefold() not in stop and len(word) > 1]
    return " OR ".join(f'"{word.replace(chr(34), "")}"' for word in words[:20])


def participant_options():
    with connect() as conn:
        return conn.execute("""
            SELECT id, display_name, platform, message_count
            FROM participant_stats
            WHERE is_owner=0 AND display_name NOT IN ('Facebook user','Instagram User')
            ORDER BY message_count DESC, display_name
        """).fetchall()


def person_stats(limit=100):
    with connect() as conn:
        return conn.execute("""
            SELECT id, display_name, platform, message_count, owner_messages,
                   other_messages, thread_count, first_message, last_message
            FROM participant_stats
            WHERE is_owner=0 AND display_name NOT IN ('Facebook user','Instagram User')
            ORDER BY message_count DESC LIMIT ?
        """, (limit,)).fetchall()


def search_messages(query="", participant_id=None, platform=None,
                    start_date=None, end_date=None, limit=200, include_spam=False):
    joins, where, params = ["JOIN thread_labels label ON label.thread_id=t.id"], [], []
    if not include_spam:
        where.append("label.excluded=0")
    fts = ""
    if query.strip():
        fts = safe_fts_query(query)
        if fts:
            joins.append("JOIN messages_fts f ON f.message_id=m.id")
            where.append("f.messages_fts MATCH ?")
            params.append(fts)
    if participant_id:
        where.append("(m.sender_id=? OR EXISTS (SELECT 1 FROM thread_participants tp WHERE tp.thread_id=m.thread_id AND tp.participant_id=?))")
        params.extend([participant_id, participant_id])
    if platform:
        where.append("t.platform=?")
        params.append(platform)
    if start_date:
        where.append("date(m.sent_at)>=date(?)")
        params.append(str(start_date))
    if end_date:
        where.append("date(m.sent_at)<=date(?)")
        params.append(str(end_date))
    order_by = "ORDER BY f.rank, COALESCE(m.sent_at,'') DESC" if query.strip() and fts else "ORDER BY COALESCE(m.sent_at,'') DESC, m.id DESC"
    sql = f"""SELECT m.id, t.id thread_id, t.platform, t.title,
              COALESCE(p.display_name,'System/unknown') sender, m.sent_at,
              m.timestamp_raw, m.body, m.event_type
              FROM messages m JOIN threads t ON t.id=m.thread_id
              LEFT JOIN participants p ON p.id=m.sender_id {' '.join(joins)}
              {'WHERE ' + ' AND '.join(where) if where else ''}
              {order_by} LIMIT ?"""
    params.append(limit)
    with connect() as conn:
        return conn.execute(sql, params).fetchall()


def thread_messages(thread_id: int, limit=500, offset=0):
    with connect() as conn:
        return conn.execute("""
            SELECT m.id, COALESCE(p.display_name,'System/unknown') sender,
                   m.sent_at, m.timestamp_raw, m.body, m.event_type
            FROM messages m LEFT JOIN participants p ON p.id=m.sender_id
            WHERE m.thread_id=? ORDER BY COALESCE(m.sent_at,''), m.id LIMIT ? OFFSET ?
        """, (thread_id, limit, offset)).fetchall()


def thread_message_count(thread_id: int):
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM messages WHERE thread_id=?", (thread_id,)).fetchone()[0]


def evidence_messages(ids):
    ids = [int(value) for value in ids if str(value).isdigit()]
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    with connect() as conn:
        return conn.execute(f"""
            SELECT m.id, t.title, t.platform, COALESCE(p.display_name,'System/unknown') sender,
                   m.sent_at, m.timestamp_raw, m.body, sf.relative_path
            FROM messages m JOIN threads t ON t.id=m.thread_id
            LEFT JOIN participants p ON p.id=m.sender_id
            LEFT JOIN message_sources ms ON ms.message_id=m.id
            LEFT JOIN source_files sf ON sf.id=ms.source_file_id
            WHERE m.id IN ({placeholders}) GROUP BY m.id ORDER BY m.sent_at
        """, ids).fetchall()


def get_lm_client():
    from openai import OpenAI
    return OpenAI(base_url=llm_base_url(), api_key="not-needed", timeout=180)


def get_model_id(client=None):
    client = client or get_lm_client()
    models = client.models.list()
    return models.data[0].id if models.data else "local-model"


_LM_ERROR = ""


def lm_error():
    """Why the last lm_online() check failed ("" if it succeeded)."""
    return _LM_ERROR


def lm_online():
    global _LM_ERROR
    try:
        get_model_id(get_lm_client())
        _LM_ERROR = ""
        return True
    except Exception as e:
        _LM_ERROR = f"{type(e).__name__}: {e}"
        return False


def load_vector_resources():
    import chromadb
    from chromadb.config import Settings
    import posthog
    posthog.disabled = True
    posthog.capture = lambda *args, **kwargs: None
    client = chromadb.PersistentClient(path=str(CHROMA_DIR),
                                       settings=Settings(anonymized_telemetry=False))
    return client.get_collection(COLLECTION_NAME)


def _window_allowed(window_id, participant_id=None, start_date=None, end_date=None):
    where, params = ["w.id=?"], [window_id]
    if participant_id:
        where.append("EXISTS (SELECT 1 FROM thread_participants tp WHERE tp.thread_id=w.thread_id AND tp.participant_id=?)")
        params.append(participant_id)
    if start_date:
        where.append("date(COALESCE(w.end_at,w.start_at))>=date(?)")
        params.append(str(start_date))
    if end_date:
        where.append("date(COALESCE(w.start_at,w.end_at))<=date(?)")
        params.append(str(end_date))
    with connect() as conn:
        return conn.execute("SELECT 1 FROM conversation_windows w WHERE " + " AND ".join(where), params).fetchone() is not None


def hybrid_retrieve(query, participant_id=None, start_date=None, end_date=None, limit=12):
    from embedding_backend import embed_texts
    collection = load_vector_resources()
    candidate_count = min(max(limit * 8, 60), collection.count())
    result = collection.query(query_embeddings=embed_texts([query]),
                              n_results=candidate_count,
                              include=["documents", "metadatas", "distances"])
    combined = {}
    for rank, (text, meta, distance) in enumerate(zip(result["documents"][0],
            result["metadatas"][0], result["distances"][0]), 1):
        window_id = int(meta["window_id"])
        if not _window_allowed(window_id, participant_id, start_date, end_date):
            continue
        combined[window_id] = {"window_id":window_id, "thread_id":int(meta["thread_id"]),
          "platform":meta["platform"], "title":meta["title"], "start_at":meta.get("start_at"),
          "end_at":meta.get("end_at"), "text":text, "score":1-float(distance),
          "rank_score":1/(60+rank)}
    lexical = search_messages(query, participant_id, None, start_date, end_date, limit * 3)
    with connect() as conn:
        for rank, message in enumerate(lexical, 1):
            window = conn.execute("""SELECT w.id, w.thread_id, w.start_at, w.end_at, w.text
                FROM conversation_windows w JOIN window_messages wm ON wm.window_id=w.id
                WHERE wm.message_id=? ORDER BY wm.ordinal LIMIT 1""",
                (message["id"],)).fetchone()
            if not window or not _window_allowed(window["id"], participant_id, start_date, end_date):
                continue
            item = combined.setdefault(window["id"], {"window_id":window["id"],
              "thread_id":window["thread_id"], "platform":message["platform"],
              "title":message["title"], "start_at":window["start_at"], "end_at":window["end_at"],
              "text":window["text"], "score":0.0, "rank_score":0.0})
            item["rank_score"] += 2/(20+rank)
    ordered = sorted(combined.values(), key=lambda x:(x["rank_score"],x["score"]), reverse=True)
    return ordered[:limit]


def monthly_activity():
    with connect() as conn:
        return conn.execute("""
            SELECT substr(sent_at,1,7) month, t.platform,
                   COUNT(*) messages,
                   SUM(CASE WHEN p.is_owner=1 THEN 1 ELSE 0 END) owner_messages
            FROM messages m JOIN threads t ON t.id=m.thread_id
            JOIN thread_labels label ON label.thread_id=t.id AND label.excluded=0
            LEFT JOIN participants p ON p.id=m.sender_id
            WHERE sent_at IS NOT NULL GROUP BY month, t.platform ORDER BY month
        """).fetchall()


def yearly_language_stats():
    with connect() as conn:
        return conn.execute("""
            SELECT substr(m.sent_at,1,4) year,
              COUNT(*) messages,
              ROUND(AVG(length(m.body)),1) avg_chars,
              ROUND(AVG((length(m.body)-length(replace(m.body,'?','')))),3) questions_per_message,
              SUM(CASE WHEN lower(m.body) LIKE '%sorry%' OR lower(m.body) LIKE '%apolog%' THEN 1 ELSE 0 END) apology_messages,
              SUM(CASE WHEN lower(m.body) LIKE '%thank%' THEN 1 ELSE 0 END) gratitude_messages
            FROM messages m JOIN participants p ON p.id=m.sender_id
            JOIN thread_labels label ON label.thread_id=m.thread_id AND label.excluded=0
            WHERE p.is_owner=1 AND m.sent_at IS NOT NULL AND m.event_type='text'
            GROUP BY year ORDER BY year
        """).fetchall()


def thread_label_rows():
    with connect() as conn:
        return conn.execute("""
          SELECT t.id,t.title,t.platform,t.area,l.thread_type,l.is_spam,l.excluded,
                 l.reason,l.user_override,COUNT(DISTINCT m.id) messages,
                 COUNT(DISTINCT tp.participant_id) participants,
                 COUNT(DISTINCT CASE WHEN p.is_owner=1 THEN m.id END) owner_messages
          FROM threads t JOIN thread_labels l ON l.thread_id=t.id
          LEFT JOIN messages m ON m.thread_id=t.id
          LEFT JOIN participants p ON p.id=m.sender_id
          LEFT JOIN thread_participants tp ON tp.thread_id=t.id
          GROUP BY t.id ORDER BY l.excluded DESC,messages DESC
        """).fetchall()


def set_thread_excluded(thread_id: int, excluded: bool):
    with connect() as conn:
        conn.execute("""UPDATE thread_labels SET excluded=?,is_spam=?,user_override=1,
          reason=CASE WHEN ?=1 THEN 'User marked as spam/excluded'
                      ELSE 'User marked as legitimate/included' END WHERE thread_id=?""",
          (int(excluded), int(excluded), int(excluded), thread_id))
        conn.commit()
    marker = CHROMA_DIR / "build_signature.txt"
    if marker.exists():
        marker.unlink()
