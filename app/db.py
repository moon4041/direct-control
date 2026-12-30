"""SQLite-база данных сайта: пользователи, сообщения, личные данные, статистика.

Всё синхронно; вызывается из FastAPI через asyncio.to_thread.
Одно соединение + lock: sqlite3 с check_same_thread=False.
Файл: ai-chat/data.db (рядом с кодом), WAL-режим для устойчивости.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

DB_PATH = Path(__file__).resolve().parent.parent / "data.db"

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None


def _get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.execute("PRAGMA busy_timeout=5000")  # ждать лок БД вместо ошибки "database is locked"
        _conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                uid TEXT PRIMARY KEY,
                owner INTEGER NOT NULL DEFAULT 0,
                ip TEXT,
                geo TEXT,
                first_seen REAL,
                last_seen REAL
            );
            CREATE TABLE IF NOT EXISTS accounts (
                uid TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                salt TEXT NOT NULL,
                pass_hash TEXT NOT NULL,
                created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid TEXT,
                role TEXT,
                text TEXT,
                created_at REAL,
                latency_ms REAL,
                tokens_in INTEGER,
                tokens_out INTEGER,
                tps REAL,
                ip TEXT,
                geo TEXT
            );
            CREATE TABLE IF NOT EXISTS profiles (
                uid TEXT,
                key TEXT,
                value TEXT,
                updated_at REAL,
                PRIMARY KEY (uid, key)
            );
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                uid TEXT,
                title TEXT,
                created_at REAL,
                updated_at REAL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_uid ON messages(uid);
            CREATE INDEX IF NOT EXISTS idx_messages_role ON messages(role);
            CREATE INDEX IF NOT EXISTS idx_chats_uid ON chats(uid);
            """
        )
        # Миграция: колонка chat_id в messages (для старых баз)
        try:
            _conn.execute("ALTER TABLE messages ADD COLUMN chat_id TEXT")
        except sqlite3.OperationalError:
            pass  # колонка уже есть
        _conn.commit()
    return _conn


# ---------- Аккаунты (вход с любого устройства) ----------

def _hash_password(password: str, salt_hex: str) -> str:
    """PBKDF2-HMAC-SHA256, 120k итераций — пароль в БД не хранится."""
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000
    ).hex()


def account_exists(name: str) -> bool:
    with _lock:
        row = _get_conn().execute(
            "SELECT 1 FROM accounts WHERE name = ?", (name,)
        ).fetchone()
    return row is not None


def register_account(name: str, password: str) -> Optional[str]:
    """Создать аккаунт. Возвращает uid или None, если имя уже занято."""
    with _lock:
        conn = _get_conn()
        if conn.execute("SELECT 1 FROM accounts WHERE name = ?", (name,)).fetchone():
            return None
        uid = secrets.token_hex(8)
        salt = secrets.token_hex(16)
        conn.execute(
            "INSERT INTO accounts (uid, name, salt, pass_hash, created) VALUES (?, ?, ?, ?, ?)",
            (uid, name, salt, _hash_password(password, salt), time.time()),
        )
        conn.commit()
        return uid


def login_account(name: str, password: str) -> Optional[str]:
    """Проверить пару имя/пароль. Возвращает uid или None."""
    with _lock:
        row = _get_conn().execute(
            "SELECT uid, salt, pass_hash FROM accounts WHERE name = ?", (name,)
        ).fetchone()
    if row is None:
        return None
    if secrets.compare_digest(_hash_password(password, row["salt"]), row["pass_hash"]):
        return str(row["uid"])
    return None


def migrate_uid(old_uid: str, new_uid: str) -> None:
    """Перенести все данные пользователя (чаты, сообщения, профиль) на другой uid.

    Нужно при входе в аккаунт: гостевые чаты с текущего устройства становятся
    частями аккаунта и видны с любого другого устройства.
    """
    if not old_uid or not new_uid or old_uid == new_uid:
        return
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE chats SET uid = ? WHERE uid = ?", (new_uid, old_uid))
        conn.execute("UPDATE messages SET uid = ? WHERE uid = ?", (new_uid, old_uid))
        # users: PK — uid. Если у аккаунта уже есть строка (например, с другого
        # устройства), простой UPDATE упал бы с UNIQUE constraint — поэтому
        # объединяем строки через ON CONFLICT, затем удаляем старую
        conn.execute(
            """
            INSERT INTO users (uid, ip, geo, first_seen, last_seen)
            SELECT ?, ip, geo, first_seen, last_seen FROM users WHERE uid = ?
            ON CONFLICT(uid) DO UPDATE SET
                ip = COALESCE(NULLIF(excluded.ip, ''), users.ip),
                geo = COALESCE(NULLIF(excluded.geo, ''), users.geo),
                first_seen = MIN(users.first_seen, excluded.first_seen),
                last_seen = MAX(users.last_seen, excluded.last_seen)
            """,
            (new_uid, old_uid),
        )
        conn.execute("DELETE FROM users WHERE uid = ?", (old_uid,))
        # профили: PK (uid, key) — возможен конфликт, поэтому OR REPLACE
        conn.execute(
            "INSERT OR REPLACE INTO profiles (uid, key, value, updated_at) "
            "SELECT ?, key, value, updated_at FROM profiles WHERE uid = ?",
            (new_uid, old_uid),
        )
        conn.execute("DELETE FROM profiles WHERE uid = ?", (old_uid,))
        conn.commit()


def upsert_user(uid: str, ip: str, geo: str) -> None:
    """Фиксирует пользователя: IP, геолокацию, время визита."""
    now = time.time()
    with _lock:
        conn = _get_conn()
        conn.execute(
            """
            INSERT INTO users (uid, ip, geo, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(uid) DO UPDATE SET
                ip = COALESCE(NULLIF(excluded.ip, ''), users.ip),
                geo = COALESCE(NULLIF(excluded.geo, ''), users.geo),
                last_seen = excluded.last_seen
            """,
            (uid, ip or "", geo or "", now, now),
        )
        conn.commit()


def save_message(
    uid: str,
    role: str,
    text: str,
    latency_ms: Optional[float] = None,
    tokens_in: Optional[int] = None,
    tokens_out: Optional[int] = None,
    tps: Optional[float] = None,
    ip: str = "",
    geo: str = "",
    chat_id: str = "",
) -> None:
    with _lock:
        conn = _get_conn()
        conn.execute(
            """
            INSERT INTO messages
                (uid, role, text, created_at, latency_ms, tokens_in, tokens_out, tps, ip, geo, chat_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                # 8000 — как лимит сообщения в API (MAX_MESSAGE_CHARS),
                # иначе длинное сообщение терялось бы в истории после перезагрузки
                uid, role, text[:8000], time.time(), latency_ms, tokens_in,
                tokens_out, tps, ip, geo, chat_id or None,
            ),
        )
        conn.commit()


# ---------- Чаты (сессии диалогов) ----------

def ensure_chat(uid: str, chat_id: str, title: str = "") -> None:
    """Создаёт запись чата, если её ещё нет. Не трогает существующие."""
    now = time.time()
    with _lock:
        conn = _get_conn()
        conn.execute(
            "INSERT OR IGNORE INTO chats (id, uid, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (chat_id, uid, title, now, now),
        )
        conn.commit()


def touch_chat(chat_id: str, title_candidate: str = "") -> None:
    """Обновляет updated_at; ставит заголовок, если он ещё пустой."""
    now = time.time()
    with _lock:
        conn = _get_conn()
        conn.execute(
            """
            UPDATE chats SET
                updated_at = ?,
                title = CASE WHEN COALESCE(title, '') = '' AND ? <> '' THEN ? ELSE title END
            WHERE id = ?
            """,
            (now, title_candidate[:60], title_candidate[:60], chat_id),
        )
        conn.commit()


def list_chats(uid: str, limit: int = 100) -> List[dict]:
    with _lock:
        rows = _get_conn().execute(
            "SELECT id, title, updated_at FROM chats WHERE uid = ? "
            "ORDER BY updated_at DESC LIMIT ?",
            (uid, limit),
        ).fetchall()
    return [
        {"id": r["id"], "title": r["title"] or "Новый чат", "updated_at": r["updated_at"]}
        for r in rows
    ]


def get_chat_messages(chat_id: str) -> List[dict]:
    """Все сообщения чата в хронологическом порядке."""
    with _lock:
        rows = _get_conn().execute(
            "SELECT role, text, created_at FROM messages WHERE chat_id = ? ORDER BY id",
            (chat_id,),
        ).fetchall()
    return [{"role": r["role"], "text": r["text"] or "", "created_at": r["created_at"]} for r in rows]


def delete_chat(uid: str, chat_id: str) -> bool:
    """Удаляет чат и его сообщения. Возвращает True, если чат существовал."""
    with _lock:
        conn = _get_conn()
        cur = conn.execute("DELETE FROM chats WHERE id = ? AND uid = ?", (chat_id, uid))
        conn.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
        conn.commit()
        return cur.rowcount > 0


def chat_belongs(uid: str, chat_id: str) -> bool:
    with _lock:
        row = _get_conn().execute(
            "SELECT 1 FROM chats WHERE id = ? AND uid = ?", (chat_id, uid)
        ).fetchone()
    return row is not None


def save_profile(uid: str, key: str, value: str) -> bool:
    key = (key or "").strip()[:60]
    value = (value or "").strip()[:500]
    if not key or not value:
        return False
    with _lock:
        conn = _get_conn()
        conn.execute(
            """
            INSERT INTO profiles (uid, key, value, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(uid, key) DO UPDATE SET
                value = excluded.value, updated_at = excluded.updated_at
            """,
            (uid, key, value, time.time()),
        )
        conn.commit()
    return True


def get_profile(uid: str) -> Dict[str, str]:
    with _lock:
        rows = _get_conn().execute(
            "SELECT key, value FROM profiles WHERE uid = ? ORDER BY updated_at", (uid,)
        ).fetchall()
    return {str(k): str(v) for k, v in rows}


def stats() -> dict:
    """Агрегаты для панели статистики: скорость, токены, частые запросы, посетители."""
    with _lock:
        conn = _get_conn()
        row = conn.execute(
            """
            SELECT COUNT(*) AS n,
                   AVG(latency_ms) AS avg_lat,
                   AVG(tps) AS avg_tps,
                   SUM(tokens_out) AS tok_out,
                   SUM(tokens_in) AS tok_in
            FROM messages WHERE role = 'assistant'
            """
        ).fetchone()
        top = conn.execute(
            """
            SELECT text, COUNT(*) AS c FROM messages
            WHERE role = 'user'
            GROUP BY text HAVING c >= 1
            ORDER BY c DESC, MAX(created_at) DESC
            LIMIT 10
            """
        ).fetchall()
        users = conn.execute(
            """
            SELECT uid, ip, geo, first_seen, last_seen
            FROM users ORDER BY last_seen DESC LIMIT 20
            """
        ).fetchall()
        names = dict(
            conn.execute(
                "SELECT uid, value FROM profiles WHERE key IN ('name', 'имя')"
            ).fetchall()
        )
        n_msgs = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]

    top_queries: List[dict] = [
        {"text": (t[:80] if t else ""), "count": c} for t, c in top
    ]
    user_list: List[dict] = []
    for uid, ip, geo, first, last in users:
        user_list.append(
            {
                "uid": uid,
                "name": names.get(uid) or "",
                "ip": ip or "—",
                "geo": geo or "—",
                "last_seen": last,
            }
        )
    return {
        "messages_total": n_msgs,
        "answers_total": int(row["n"] or 0),
        "avg_latency_ms": round(row["avg_lat"], 0) if row["avg_lat"] is not None else None,
        "avg_tps": round(row["avg_tps"], 1) if row["avg_tps"] is not None else None,
        "tokens_out_total": int(row["tok_out"] or 0),
        "tokens_in_total": int(row["tok_in"] or 0),
        "top_queries": top_queries,
        "users": user_list,
    }