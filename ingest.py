"""Build a normalized, evidence-preserving local conversation archive.

Scans the configured export folder for Facebook/Instagram exports.
Contains no personal data; the owner's name(s) come from config.json.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup

from config import DB_PATH, TEMP_DB, export_dir, load_config, owner_names

PARSER_VERSION = "2.1.0"
CLASSIFIER_VERSION = "1.0.0"
MESSAGE_AREAS = {
    "inbox", "e2ee_cutover", "archived_threads", "filtered_threads",
    "message_requests",
}
DATE_FORMATS = ("%b %d, %Y %I:%M:%S %p", "%b %d, %Y %I:%M %p")
UNPARSED_TIMESTAMPS = {"count": 0, "examples": []}   # reported at the end of a build
SPACE_RE = re.compile(r"\s+")


def normalized(value: str | None) -> str:
    return SPACE_RE.sub(" ", value or "").strip()


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def discover_message_files() -> list[tuple[str, str, Path, Path]]:
    """Find every Facebook/Instagram message HTML file under the export folder."""
    root_dir = export_dir()
    found = []
    if not root_dir.exists():
        return found
    for export_root in sorted(root_dir.iterdir()):
        if not export_root.is_dir():
            continue
        name = export_root.name.lower()
        if name.startswith("facebook-") or (export_root / "your_facebook_activity").exists():
            platform = "facebook"
            messages_root = export_root / "your_facebook_activity" / "messages"
        elif name.startswith("instagram-") or (export_root / "your_instagram_activity").exists():
            platform = "instagram"
            messages_root = export_root / "your_instagram_activity" / "messages"
        else:
            continue
        if not messages_root.exists():
            continue
        for path in messages_root.glob("**/message_*.html"):
            relative = path.relative_to(messages_root)
            if len(relative.parts) >= 3 and relative.parts[0] in MESSAGE_AREAS:
                found.append((platform, export_root.name, messages_root, path))
    return sorted(found, key=lambda item: str(item[3]).lower())


def source_manifest(files) -> str:
    records = []
    for platform, export_name, root, path in files:
        stat = path.stat()
        records.append((platform, export_name, str(path.relative_to(root)), stat.st_size, stat.st_mtime_ns))
    owner = sorted(owner_names())
    return digest(json.dumps([records, owner], separators=(",", ":")))


def current_database_matches(manifest: str) -> bool:
    if not DB_PATH.exists():
        return False
    try:
        with sqlite3.connect(DB_PATH) as conn:
            values = dict(conn.execute("SELECT key, value FROM archive_meta"))
        return values.get("parser_version") == PARSER_VERSION and values.get("source_manifest") == manifest
    except sqlite3.Error as e:
        print(f"Existing archive database {DB_PATH} could not be read ({e}); rebuilding it.")
        return False


def parse_timestamp(raw: str) -> str | None:
    cleaned = normalized(raw)
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).isoformat(sep=" ")
        except ValueError:
            continue
    if cleaned:
        # No known format matched: the message will have no date. Count it so
        # the build summary says so instead of dropping it from the timeline quietly.
        UNPARSED_TIMESTAMPS["count"] += 1
        if len(UNPARSED_TIMESTAMPS["examples"]) < 3:
            UNPARSED_TIMESTAMPS["examples"].append(cleaned)
    return None


def extract_message_body(body_tag) -> str:
    outer = body_tag.find("div", recursive=False)
    if outer:
        for child in outer.find_all("div", recursive=False):
            text = normalized(child.get_text(" ", strip=True))
            if text:
                return text
    return normalized(body_tag.get_text(" ", strip=True))


def attachment_values(card) -> list[tuple[str, str]]:
    values, seen = [], set()
    for tag, attr, kind in (("a", "href", "link"), ("img", "src", "image"),
                            ("video", "src", "video"), ("source", "src", "media")):
        for element in card.find_all(tag):
            value = normalized(element.get(attr))
            if value and (kind, value) not in seen:
                seen.add((kind, value))
                values.append((kind, value))
    return values


def event_type(body: str, sender: str | None, attachments) -> str:
    lower = body.lower()
    if "this message was unsent" in lower:
        return "unsent"
    if "reacted " in lower or lower.startswith("liked a message"):
        return "reaction"
    if "call" in lower and ("missed" in lower or "duration:" in lower or "joined" in lower):
        return "call"
    if "sent an attachment" in lower or attachments:
        return "attachment"
    if not sender:
        return "system"
    return "text"


def parser_cards(soup, platform: str):
    main = soup.select_one("main[role=main]")
    if not main:
        return []
    tag_name = "section" if platform == "facebook" else "div"
    cards = []
    for card in main.find_all(tag_name, recursive=False):
        if "_a6-g" not in (card.get("class") or []):
            continue
        timestamp = card.select_one("footer._a6-o") if platform == "facebook" else card.select_one("div._a6-o")
        body = card.find("div", class_="_a6-p", recursive=False)
        if timestamp and body:
            cards.append((card, timestamp, body))
    return cards


def parse_file(path: Path, platform: str):
    soup = BeautifulSoup(path.read_bytes(), "html.parser")
    title_tag = soup.select_one("header h1") or soup.find("title")
    title = normalized(title_tag.get_text(" ", strip=True) if title_tag else path.parent.name)
    generated = soup.select_one("header aside[role=contentinfo] time[datetime]")
    generated_at = generated.get("datetime") if generated else None
    records = []
    for source_index, (card, timestamp_tag, body_tag) in enumerate(parser_cards(soup, platform)):
        sender_tag = card.find("h2", recursive=False)
        sender = normalized(sender_tag.get_text(" ", strip=True)) if sender_tag else None
        body = extract_message_body(body_tag)
        raw_time = normalized(timestamp_tag.get_text(" ", strip=True))
        attachments = attachment_values(body_tag)
        reactions = [normalized(span.get_text(" ", strip=True))
                     for span in body_tag.select("ul._a6-q li span")
                     if normalized(span.get_text(" ", strip=True))]
        records.append({"source_index": source_index, "sender": sender, "body": body,
                        "timestamp_raw": raw_time, "sent_at": parse_timestamp(raw_time),
                        "attachments": attachments, "reactions": reactions,
                        "event_type": event_type(body, sender, attachments)})
    return title, generated_at, records


def create_schema(conn: sqlite3.Connection):
    conn.executescript("""
    PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;
    CREATE TABLE archive_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE exports(id INTEGER PRIMARY KEY, name TEXT UNIQUE, platform TEXT,
      root_path TEXT, generated_at TEXT);
    CREATE TABLE source_files(id INTEGER PRIMARY KEY, export_id INTEGER REFERENCES exports,
      relative_path TEXT, sha256 TEXT, byte_size INTEGER, parse_status TEXT,
      UNIQUE(export_id, relative_path));
    CREATE TABLE threads(id INTEGER PRIMARY KEY, platform TEXT, area TEXT, slug TEXT,
      title TEXT, UNIQUE(platform, area, slug));
    CREATE TABLE participants(id INTEGER PRIMARY KEY, platform TEXT, normalized_name TEXT,
      display_name TEXT, is_owner INTEGER DEFAULT 0, UNIQUE(platform, normalized_name));
    CREATE TABLE thread_participants(thread_id INTEGER REFERENCES threads,
      participant_id INTEGER REFERENCES participants, PRIMARY KEY(thread_id, participant_id));
    CREATE TABLE thread_labels(thread_id INTEGER PRIMARY KEY REFERENCES threads,
      thread_type TEXT, is_spam INTEGER DEFAULT 0, excluded INTEGER DEFAULT 0,
      reason TEXT, user_override INTEGER DEFAULT 0);
    CREATE TABLE messages(id INTEGER PRIMARY KEY, thread_id INTEGER REFERENCES threads,
      sender_id INTEGER REFERENCES participants, sent_at TEXT, timestamp_raw TEXT,
      body TEXT NOT NULL, event_type TEXT, fingerprint TEXT, UNIQUE(thread_id, fingerprint));
    CREATE TABLE message_sources(message_id INTEGER REFERENCES messages,
      source_file_id INTEGER REFERENCES source_files, source_index INTEGER,
      PRIMARY KEY(message_id, source_file_id, source_index));
    CREATE TABLE attachments(id INTEGER PRIMARY KEY, message_id INTEGER REFERENCES messages,
      kind TEXT, value TEXT, UNIQUE(message_id, kind, value));
    CREATE TABLE reactions(id INTEGER PRIMARY KEY, message_id INTEGER REFERENCES messages,
      value TEXT, UNIQUE(message_id, value));
    CREATE TABLE conversation_windows(id INTEGER PRIMARY KEY, thread_id INTEGER REFERENCES threads,
      sequence INTEGER, start_message_id INTEGER, end_message_id INTEGER,
      start_at TEXT, end_at TEXT, text TEXT, fingerprint TEXT UNIQUE);
    CREATE TABLE window_messages(window_id INTEGER REFERENCES conversation_windows,
      message_id INTEGER REFERENCES messages, ordinal INTEGER,
      PRIMARY KEY(window_id, message_id));
    CREATE TABLE reflections(id INTEGER PRIMARY KEY, created_at TEXT, topic TEXT,
      question TEXT, response TEXT, analysis TEXT);
    CREATE VIRTUAL TABLE messages_fts USING fts5(message_id UNINDEXED, body,
      sender_name, thread_title, tokenize='unicode61');
    CREATE INDEX idx_messages_thread_time ON messages(thread_id, sent_at);
    CREATE INDEX idx_messages_sender ON messages(sender_id);
    CREATE INDEX idx_messages_time ON messages(sent_at);
    CREATE INDEX idx_thread_participant ON thread_participants(participant_id, thread_id);
    """)


def upsert_participant(conn, cache, owners, platform, name):
    if not name:
        return None
    key = (platform, normalized(name).casefold())
    if key in cache:
        return cache[key]
    owner = int(key[1] in owners)
    conn.execute("INSERT OR IGNORE INTO participants(platform,normalized_name,display_name,is_owner) VALUES(?,?,?,?)",
                 (platform, key[1], normalized(name), owner))
    participant_id = conn.execute("SELECT id FROM participants WHERE platform=? AND normalized_name=?", key).fetchone()[0]
    cache[key] = participant_id
    return participant_id


SPAM_TITLE_RE = re.compile(
    r"(room.{0,8}passion|18\+|dating|singles|hook.?up|adult|tumpah|"
    r"crypto|bitcoin|investment|forex|giveaway|sugar.{0,5}(mom|dad)|"
    r"nude|porn|sex chat|hot girls)", re.IGNORECASE)


def classify_threads(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS thread_labels(
      thread_id INTEGER PRIMARY KEY REFERENCES threads, thread_type TEXT,
      is_spam INTEGER DEFAULT 0, excluded INTEGER DEFAULT 0,
      reason TEXT, user_override INTEGER DEFAULT 0)""")
    rows = conn.execute("""
      SELECT t.id,t.title,t.area, COUNT(DISTINCT tp.participant_id),
        COUNT(DISTINCT CASE WHEN p.is_owner=1 THEN m.id END), COUNT(DISTINCT m.id),
        SUM(CASE WHEN a.kind='link' AND a.value LIKE 'http%' THEN 1 ELSE 0 END)
      FROM threads t LEFT JOIN thread_participants tp ON tp.thread_id=t.id
      LEFT JOIN messages m ON m.thread_id=t.id
      LEFT JOIN participants p ON p.id=m.sender_id
      LEFT JOIN attachments a ON a.message_id=m.id GROUP BY t.id
    """).fetchall()
    for thread_id, title, area, people, owner_count, total, links in rows:
        existing = conn.execute("SELECT user_override FROM thread_labels WHERE thread_id=?", (thread_id,)).fetchone()
        if existing and existing[0]:
            continue
        thread_type = "direct" if people <= 2 else "group"
        spam, reasons = False, []
        if area == "filtered_threads":
            spam = True; reasons.append("Meta filtered thread")
        if SPAM_TITLE_RE.search(title or ""):
            spam = True; reasons.append("spam-like title")
        if people >= 5 and owner_count <= 1:
            spam = True; reasons.append("large group with little owner participation")
        if area == "message_requests" and owner_count == 0 and (links or 0) >= 2:
            spam = True; reasons.append("unsolicited request with external links")
        conn.execute("""INSERT INTO thread_labels(thread_id,thread_type,is_spam,excluded,reason,user_override)
          VALUES(?,?,?,?,?,0) ON CONFLICT(thread_id) DO UPDATE SET
          thread_type=excluded.thread_type,is_spam=excluded.is_spam,
          excluded=excluded.excluded,reason=excluded.reason WHERE thread_labels.user_override=0""",
          (thread_id, thread_type, int(spam), int(spam), "; ".join(reasons)))


def create_stats_view(conn):
    conn.executescript("""
    DROP VIEW IF EXISTS participant_stats;
    CREATE VIEW participant_stats AS
    WITH direct_threads AS (
      SELECT thread_id FROM thread_participants GROUP BY thread_id HAVING COUNT(*)=2
    )
    SELECT p.id, p.display_name, p.platform, p.is_owner,
      COUNT(DISTINCT CASE
        WHEN m.sender_id=p.id OR (sender.is_owner=1 AND dt.thread_id IS NOT NULL)
        THEN m.id END) AS message_count,
      COUNT(DISTINCT CASE WHEN sender.is_owner=1 AND dt.thread_id IS NOT NULL THEN m.id END) AS owner_messages,
      COUNT(DISTINCT CASE WHEN m.sender_id=p.id THEN m.id END) AS other_messages,
      COUNT(DISTINCT tp.thread_id) AS thread_count,
      MIN(CASE WHEN m.sender_id=p.id OR dt.thread_id IS NOT NULL THEN m.sent_at END) AS first_message,
      MAX(CASE WHEN m.sender_id=p.id OR dt.thread_id IS NOT NULL THEN m.sent_at END) AS last_message
    FROM participants p
    JOIN thread_participants tp ON tp.participant_id=p.id
    JOIN messages m ON m.thread_id=tp.thread_id
    JOIN thread_labels label ON label.thread_id=tp.thread_id AND label.excluded=0
    LEFT JOIN participants sender ON sender.id=m.sender_id
    LEFT JOIN direct_threads dt ON dt.thread_id=tp.thread_id
    GROUP BY p.id;
    """)


def build_archive(files, manifest, owners):
    overrides = {}
    if DB_PATH.exists():
        try:
            with sqlite3.connect(DB_PATH) as old:
                overrides = {(p, a, s): (spam, excluded, reason) for p, a, s, spam, excluded, reason in old.execute("""
                  SELECT t.platform,t.area,t.slug,l.is_spam,l.excluded,l.reason
                  FROM thread_labels l JOIN threads t ON t.id=l.thread_id WHERE l.user_override=1""")}
        except sqlite3.Error:
            overrides = {}
    if TEMP_DB.exists():
        TEMP_DB.unlink()
    conn = sqlite3.connect(TEMP_DB)
    create_schema(conn)
    participant_cache, export_cache, thread_cache = {}, {}, {}
    inserted = duplicates = failures = 0

    for number, (platform, export_name, messages_root, path) in enumerate(files, 1):
        if export_name not in export_cache:
            conn.execute("INSERT INTO exports(name,platform,root_path) VALUES(?,?,?)",
                         (export_name, platform, str(messages_root.parents[1])))
            export_cache[export_name] = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        export_id = export_cache[export_name]
        relative = path.relative_to(messages_root)
        area, slug = relative.parts[0], relative.parts[1]
        try:
            title, generated_at, records = parse_file(path, platform)
            status = "ok"
        except Exception as exc:
            title, generated_at, records = slug, None, []
            status = f"error: {type(exc).__name__}: {exc}"[:500]
            failures += 1
        conn.execute("INSERT INTO source_files(export_id,relative_path,sha256,byte_size,parse_status) VALUES(?,?,?,?,?)",
                     (export_id, str(relative), file_sha256(path), path.stat().st_size, status))
        source_file_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        if generated_at:
            conn.execute("UPDATE exports SET generated_at=COALESCE(generated_at,?) WHERE id=?", (generated_at, export_id))
        thread_key = (platform, area, slug)
        if thread_key not in thread_cache:
            conn.execute("INSERT OR IGNORE INTO threads(platform,area,slug,title) VALUES(?,?,?,?)",
                         (platform, area, slug, title or slug))
            thread_cache[thread_key] = conn.execute(
                "SELECT id FROM threads WHERE platform=? AND area=? AND slug=?", thread_key).fetchone()[0]
        thread_id = thread_cache[thread_key]

        for record in records:
            sender_id = upsert_participant(conn, participant_cache, owners, platform, record["sender"])
            if sender_id:
                conn.execute("INSERT OR IGNORE INTO thread_participants(thread_id,participant_id) VALUES(?,?)",
                             (thread_id, sender_id))
            fingerprint = digest(json.dumps({
                "sender": normalized(record["sender"]).casefold(), "timestamp": record["timestamp_raw"],
                "body": normalized(record["body"]), "attachments": sorted(record["attachments"]),
                "event": record["event_type"]}, sort_keys=True, ensure_ascii=False))
            cursor = conn.execute("INSERT OR IGNORE INTO messages(thread_id,sender_id,sent_at,timestamp_raw,body,event_type,fingerprint) VALUES(?,?,?,?,?,?,?)",
                                  (thread_id, sender_id, record["sent_at"], record["timestamp_raw"],
                                   record["body"], record["event_type"], fingerprint))
            message_id = conn.execute("SELECT id FROM messages WHERE thread_id=? AND fingerprint=?",
                                      (thread_id, fingerprint)).fetchone()[0]
            conn.execute("INSERT OR IGNORE INTO message_sources(message_id,source_file_id,source_index) VALUES(?,?,?)",
                         (message_id, source_file_id, record["source_index"]))
            if cursor.rowcount:
                inserted += 1
                conn.execute("INSERT INTO messages_fts(message_id,body,sender_name,thread_title) VALUES(?,?,?,?)",
                             (message_id, record["body"], record["sender"] or "", title))
            else:
                duplicates += 1
            for kind, value in record["attachments"]:
                conn.execute("INSERT OR IGNORE INTO attachments(message_id,kind,value) VALUES(?,?,?)", (message_id, kind, value))
            for value in record["reactions"]:
                conn.execute("INSERT OR IGNORE INTO reactions(message_id,value) VALUES(?,?)", (message_id, value))
        if number % 50 == 0:
            conn.commit()
            print(f"  Parsed {number:,}/{len(files):,} files; {inserted:,} unique messages", end="\r")

    classify_threads(conn)
    for (platform, area, slug), (spam, excluded, reason) in overrides.items():
        conn.execute("""UPDATE thread_labels SET is_spam=?,excluded=?,reason=?,user_override=1
          WHERE thread_id=(SELECT id FROM threads WHERE platform=? AND area=? AND slug=?)""",
          (spam, excluded, reason, platform, area, slug))
    create_stats_view(conn)
    now = datetime.now(timezone.utc).isoformat()
    conn.executemany("INSERT INTO archive_meta(key,value) VALUES(?,?)", [
        ("parser_version", PARSER_VERSION), ("classifier_version", CLASSIFIER_VERSION),
        ("source_manifest", manifest), ("built_at", now), ("source_file_count", str(len(files))),
        ("unique_message_count", str(inserted)), ("duplicate_occurrences", str(duplicates)),
        ("parse_failures", str(failures))])
    conn.commit()
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("SQLite integrity check failed")
    conn.close()
    if DB_PATH.exists():
        DB_PATH.unlink()
    TEMP_DB.replace(DB_PATH)
    print(f"\nArchive ready: {inserted:,} unique messages; {duplicates:,} duplicate occurrences; {failures} failed files.")
    if UNPARSED_TIMESTAMPS["count"]:
        print(f"WARNING: {UNPARSED_TIMESTAMPS['count']:,} message timestamps matched no known date format, so those "
              f"messages have no date (missing from Timeline/date stats). Examples: {UNPARSED_TIMESTAMPS['examples']}. "
              f"Add the format to DATE_FORMATS in ingest.py.")


def main():
    files = discover_message_files()
    if not files:
        raise SystemExit(
            f"No Facebook or Instagram message files found in:\n  {export_dir()}\n"
            "Unzip your export folder(s) there, then run again.")
    owners = owner_names()
    if not owners:
        print("WARNING: no owner name set in config.json; 'you vs. them' stats will be limited.")
    manifest = source_manifest(files)
    print(f"Discovered {len(files):,} message files in {export_dir()}")
    if current_database_matches(manifest):
        with sqlite3.connect(DB_PATH) as conn:
            classify_threads(conn)
            create_stats_view(conn)
            conn.commit()
            count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            excluded = conn.execute("SELECT COUNT(*) FROM thread_labels WHERE excluded=1").fetchone()[0]
        print(f"Conversation archive is current: {count:,} messages; {excluded:,} excluded threads.")
        return
    build_archive(files, manifest, owners)


if __name__ == "__main__":
    main()
