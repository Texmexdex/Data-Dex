"""Create local semantic conversation windows (distributable edition)."""
from __future__ import annotations

import gc
import hashlib
import os
import shutil
import sqlite3

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

import chromadb
from chromadb.config import Settings

from config import BUILD_DIR, CHROMA_DIR, COLLECTION_NAME, DB_PATH, EMBED_MODEL_NAME
from embedding_backend import embed_texts

WINDOW_MESSAGES = 14
WINDOW_STRIDE = 9
MAX_WORDS = 650
BATCH_SIZE = 64
EMBED_VERSION = "2.0.0"


def make_windows(rows):
    windows, start = [], 0
    while start < len(rows):
        selected, words = [], 0
        for row in rows[start:start + WINDOW_MESSAGES]:
            body_words = len((row[4] or "").split())
            if selected and words + body_words > MAX_WORDS:
                break
            selected.append(row)
            words += body_words
        if not selected:
            selected = [rows[start]]
        windows.append(selected)
        if start + len(selected) >= len(rows):
            break
        start += min(WINDOW_STRIDE, max(1, len(selected)))
    return windows


def window_text(title, platform, rows):
    lines = [f"Conversation: {title}", f"Platform: {platform}"]
    for message_id, sent_at, raw_time, sender, body, event_type in rows:
        when = sent_at or raw_time or "unknown time"
        lines.append(f"[{message_id}] {when} | {sender or 'System/unknown'}: {body or f'[{event_type}]'}")
    return "\n".join(lines)


def database_signature(conn):
    row = conn.execute("SELECT value FROM archive_meta WHERE key='source_manifest'").fetchone()
    source = row[0] if row else ""
    count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    labels = conn.execute("SELECT group_concat(thread_id || ':' || excluded || ':' || user_override, '|') FROM thread_labels ORDER BY thread_id").fetchone()[0] or ""
    return hashlib.sha256(f"{EMBED_VERSION}|{EMBED_MODEL_NAME}|{source}|{count}|{labels}".encode()).hexdigest()


def current_signature():
    marker = CHROMA_DIR / "build_signature.txt"
    return marker.read_text(encoding="utf-8").strip() if marker.exists() else None


def build():
    if not DB_PATH.exists():
        raise SystemExit("Run ingest.py first.")
    conn = sqlite3.connect(DB_PATH)
    signature = database_signature(conn)
    if CHROMA_DIR.exists() and current_signature() == signature:
        print("Semantic index is current.")
        conn.close()
        return
    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    BUILD_DIR.mkdir(parents=True)
    import posthog
    posthog.disabled = True
    posthog.capture = lambda *args, **kwargs: None
    client = chromadb.PersistentClient(path=str(BUILD_DIR),
                                       settings=Settings(anonymized_telemetry=False))
    collection = client.create_collection(COLLECTION_NAME, metadata={"hnsw:space": "cosine"})

    conn.execute("DELETE FROM window_messages")
    conn.execute("DELETE FROM conversation_windows")
    threads = conn.execute("""
        SELECT t.id, t.title, t.platform FROM threads t
        JOIN thread_labels label ON label.thread_id=t.id AND label.excluded=0
        WHERE EXISTS (SELECT 1 FROM messages m WHERE m.thread_id=t.id) ORDER BY t.id
    """).fetchall()
    print(f"Building windows for {len(threads):,} threads...")
    batch_ids, batch_docs, batch_meta, total = [], [], [], 0

    def flush():
        nonlocal total, batch_ids, batch_docs, batch_meta
        if not batch_ids:
            return
        embeddings = embed_texts(batch_docs)
        collection.add(ids=batch_ids, documents=batch_docs, metadatas=batch_meta, embeddings=embeddings)
        total += len(batch_ids)
        print(f"  Embedded {total:,} windows", end="\r")
        batch_ids, batch_docs, batch_meta = [], [], []

    for thread_id, title, platform in threads:
        rows = conn.execute("""
            SELECT m.id, m.sent_at, m.timestamp_raw,
                   COALESCE(p.display_name,'System/unknown'), m.body, m.event_type
            FROM messages m LEFT JOIN participants p ON p.id=m.sender_id
            WHERE m.thread_id=? ORDER BY COALESCE(m.sent_at,''), m.id
        """, (thread_id,)).fetchall()
        for sequence, selected in enumerate(make_windows(rows)):
            text = window_text(title, platform, selected)
            window_hash = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
            cursor = conn.execute("""INSERT INTO conversation_windows
                (thread_id, sequence, start_message_id, end_message_id, start_at, end_at, text, fingerprint)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (thread_id, sequence, selected[0][0], selected[-1][0],
                 selected[0][1], selected[-1][1], text, window_hash))
            window_id = cursor.lastrowid
            conn.executemany("INSERT INTO window_messages(window_id,message_id,ordinal) VALUES(?,?,?)",
                             [(window_id, row[0], ordinal) for ordinal, row in enumerate(selected)])
            batch_ids.append(str(window_id))
            batch_docs.append(text)
            batch_meta.append({"window_id": window_id, "thread_id": thread_id, "platform": platform,
                               "title": title, "start_at": selected[0][1] or "", "end_at": selected[-1][1] or ""})
            if len(batch_ids) >= BATCH_SIZE:
                flush()
    flush()
    conn.commit()
    conn.close()
    (BUILD_DIR / "build_signature.txt").write_text(signature, encoding="utf-8")
    try:
        client._system.stop()
    except Exception:
        pass
    del collection, client
    gc.collect()
    if CHROMA_DIR.exists():
        shutil.rmtree(CHROMA_DIR)
    BUILD_DIR.replace(CHROMA_DIR)
    print(f"\nSemantic index ready: {total:,} local windows.")


if __name__ == "__main__":
    build()
