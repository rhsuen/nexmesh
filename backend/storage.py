import asyncio
import json
import sqlite3

from backend.config import DB_PATH, DEFAULT_WORKDIR


def _db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db_sync():
    conn = _db_connect()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS imported_sessions (
                id TEXT PRIMARY KEY,
                claude_session_id TEXT NOT NULL,
                session_source TEXT NOT NULL,
                session_source_label TEXT,
                provider TEXT NOT NULL,
                provider_label TEXT,
                title TEXT NOT NULL,
                workdir TEXT NOT NULL,
                node_id TEXT NOT NULL,
                node_name TEXT NOT NULL,
                created_at TEXT,
                updated_at INTEGER,
                imported INTEGER NOT NULL DEFAULT 1
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS nodes (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                token TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'unknown'
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                endpoint TEXT PRIMARY KEY,
                subscription_json TEXT NOT NULL
            )
        """)
        conn.commit()
    finally:
        conn.close()


async def init_db():
    await asyncio.to_thread(_init_db_sync)


def _table_count_sync(table: str) -> int:
    conn = _db_connect()
    try:
        row = conn.execute(f"SELECT COUNT(*) AS count FROM {table}").fetchone()
        return int(row["count"]) if row else 0
    finally:
        conn.close()


async def table_count(table: str) -> int:
    return await asyncio.to_thread(_table_count_sync, table)


def _load_imported_sessions_sync():
    conn = _db_connect()
    try:
        rows = conn.execute("""
            SELECT
                id,
                claude_session_id,
                session_source,
                session_source_label,
                provider,
                provider_label,
                title,
                workdir,
                node_id,
                node_name,
                created_at,
                updated_at,
                imported
            FROM imported_sessions
            ORDER BY COALESCE(updated_at, 0) DESC, id ASC
        """).fetchall()
        return [
            {
                "id": row["id"],
                "claudeSessionId": row["claude_session_id"],
                "sessionSource": row["session_source"],
                "sessionSourceLabel": row["session_source_label"],
                "provider": row["provider"],
                "providerLabel": row["provider_label"],
                "title": row["title"],
                "workdir": row["workdir"],
                "nodeId": row["node_id"],
                "nodeName": row["node_name"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
                "imported": bool(row["imported"]),
            }
            for row in rows
        ]
    finally:
        conn.close()


async def load_imported_sessions():
    return await asyncio.to_thread(_load_imported_sessions_sync)


def _save_imported_sessions_sync(records: list[dict]):
    conn = _db_connect()
    try:
        conn.execute("DELETE FROM imported_sessions")
        conn.executemany("""
            INSERT INTO imported_sessions (
                id,
                claude_session_id,
                session_source,
                session_source_label,
                provider,
                provider_label,
                title,
                workdir,
                node_id,
                node_name,
                created_at,
                updated_at,
                imported
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            (
                rec["id"],
                rec["claudeSessionId"],
                rec.get("sessionSource", "claude"),
                rec.get("sessionSourceLabel"),
                rec.get("provider", "claude"),
                rec.get("providerLabel"),
                rec.get("title", "Imported"),
                rec.get("workdir", DEFAULT_WORKDIR),
                rec.get("nodeId", "local"),
                rec.get("nodeName", "Local"),
                rec.get("createdAt"),
                rec.get("updatedAt"),
                1 if rec.get("imported", True) else 0,
            )
            for rec in records
        ])
        conn.commit()
    finally:
        conn.close()


async def save_imported_sessions(records: list[dict]):
    await asyncio.to_thread(_save_imported_sessions_sync, records)


def _nodes_get_all_sync():
    conn = _db_connect()
    try:
        rows = conn.execute("SELECT id, name, url, token, status FROM nodes ORDER BY name ASC, id ASC").fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


async def nodes_get_all():
    return await asyncio.to_thread(_nodes_get_all_sync)


def _node_get_sync(node_id: str):
    conn = _db_connect()
    try:
        row = conn.execute("SELECT id, name, url, token, status FROM nodes WHERE id = ?", (node_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


async def node_get(node_id: str):
    return await asyncio.to_thread(_node_get_sync, node_id)


def _node_save_sync(node: dict):
    conn = _db_connect()
    try:
        conn.execute("""
            INSERT INTO nodes (id, name, url, token, status)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                url = excluded.url,
                token = excluded.token,
                status = excluded.status
        """, (
            node["id"],
            node["name"],
            node["url"],
            node["token"],
            node.get("status", "unknown"),
        ))
        conn.commit()
    finally:
        conn.close()


async def node_save(node: dict):
    await asyncio.to_thread(_node_save_sync, node)


def _node_delete_sync(node_id: str):
    conn = _db_connect()
    try:
        conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        conn.commit()
    finally:
        conn.close()


async def node_delete(node_id: str):
    await asyncio.to_thread(_node_delete_sync, node_id)


def _load_push_subscriptions_sync():
    conn = _db_connect()
    try:
        rows = conn.execute("SELECT subscription_json FROM push_subscriptions ORDER BY endpoint ASC").fetchall()
        subs = []
        for row in rows:
            try:
                subs.append(json.loads(row["subscription_json"]))
            except Exception:
                continue
        return subs
    finally:
        conn.close()


async def load_push_subscriptions():
    return await asyncio.to_thread(_load_push_subscriptions_sync)


def _save_push_subscription_sync(subscription: dict):
    endpoint = (subscription or {}).get("endpoint")
    if not endpoint:
        return
    conn = _db_connect()
    try:
        conn.execute("""
            INSERT INTO push_subscriptions (endpoint, subscription_json)
            VALUES (?, ?)
            ON CONFLICT(endpoint) DO UPDATE SET
                subscription_json = excluded.subscription_json
        """, (endpoint, json.dumps(subscription)))
        conn.commit()
    finally:
        conn.close()


async def save_push_subscription(subscription: dict):
    await asyncio.to_thread(_save_push_subscription_sync, subscription)


def _delete_push_subscriptions_sync(subscriptions: list[dict]):
    endpoints = [((sub or {}).get("endpoint") or "") for sub in subscriptions]
    endpoints = [ep for ep in endpoints if ep]
    if not endpoints:
        return
    conn = _db_connect()
    try:
        conn.executemany("DELETE FROM push_subscriptions WHERE endpoint = ?", [(ep,) for ep in endpoints])
        conn.commit()
    finally:
        conn.close()


async def delete_push_subscriptions(subscriptions: list[dict]):
    await asyncio.to_thread(_delete_push_subscriptions_sync, subscriptions)
