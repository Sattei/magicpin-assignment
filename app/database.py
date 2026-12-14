import json
import hashlib
import sqlite3

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.schemas import ContextRequest


def get_connection():
    conn = sqlite3.connect(settings.database_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA secure_delete=ON")
    return conn


def init_db():
    Path(settings.database_path).parent.mkdir(
        parents=True, exist_ok=True
    )

    with closing(get_connection()) as conn, conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS contexts (
                scope TEXT NOT NULL,
                context_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                payload TEXT NOT NULL,
                stored_at TEXT NOT NULL,
                PRIMARY KEY (scope, context_id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY,
                merchant_id TEXT NOT NULL,
                customer_id TEXT,
                trigger_id TEXT NOT NULL,
                suppression_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                initial_action TEXT NOT NULL,
                history TEXT NOT NULL,
                created_at TEXT NOT NULL,
                wait_until TEXT
            )
        """)

        columns = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        for name in ("assistance", "context_hash", "prompt_version", "composition_source", "context_snapshot"):
            if name not in columns:
                conn.execute(f"ALTER TABLE conversations ADD COLUMN {name} TEXT")
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS unique_suppression
            ON conversations (
                merchant_id,
                COALESCE(customer_id, ''),
                suppression_key
            )
        """)


def save_context(ctx: ContextRequest):
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute("""
            SELECT version FROM contexts
            WHERE scope = ? AND context_id = ?
        """, (ctx.scope, ctx.context_id)).fetchone()

        if row and row["version"] >= ctx.version:
            return {
                "accepted": False,
                "reason": "stale_version",
                "current_version": row["version"]
            }

        now = datetime.now(timezone.utc).isoformat()

        conn.execute("""
            INSERT INTO contexts
                (scope, context_id, version, payload, stored_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(scope, context_id)
            DO UPDATE SET
                version = excluded.version,
                payload = excluded.payload,
                stored_at = excluded.stored_at
        """, (
            ctx.scope,
            ctx.context_id,
            ctx.version,
            json.dumps(ctx.payload, ensure_ascii=False),
            now
        ))

        return {
            "accepted": True,
            "ack_id": f"ack_{ctx.context_id}_v{ctx.version}",
            "stored_at": now
        }


def get_context(scope: str, context_id: str):
    with closing(get_connection()) as conn:
        row = conn.execute("""
            SELECT payload FROM contexts
            WHERE scope = ? AND context_id = ?
        """, (scope, context_id)).fetchone()

        return json.loads(row["payload"]) if row else None


def count_contexts():
    counts = {
        "category": 0,
        "merchant": 0,
        "customer": 0,
        "trigger": 0
    }

    with closing(get_connection()) as conn:
        rows = conn.execute("""
            SELECT scope, COUNT(*) AS total
            FROM contexts
            GROUP BY scope
        """).fetchall()

        for row in rows:
            counts[row["scope"]] = row["total"]

    return counts


def clear_contexts():
    with closing(get_connection()) as conn, conn:
        conn.execute("DELETE FROM contexts")


def get_suppressed_keys():
    with closing(get_connection()) as conn:
        rows = conn.execute("""
            SELECT merchant_id, customer_id, suppression_key
            FROM conversations
        """).fetchall()

        return {
            (
                row["merchant_id"],
                row["customer_id"],
                row["suppression_key"]
            )
            for row in rows
        }


def save_conversations(actions, now):
    saved = []

    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for prepared in actions:
            action = prepared.action
            candidate = prepared.candidate
            # Reject stale in-flight work after updates or teardown.
            for scope, cid, expected in (("merchant", action.merchant_id, candidate["merchant"]), ("category", candidate["category"]["slug"], candidate["category"]), ("trigger", action.trigger_id, candidate["trigger"]), ("customer", action.customer_id, candidate["customer"])):
                if expected is None:
                    continue
                row = conn.execute("SELECT payload FROM contexts WHERE scope=? AND context_id=?", (scope,cid)).fetchone()
                if not row or json.loads(row[0]) != expected:
                    break
            else:
                row = conn.execute("SELECT 1 FROM conversations WHERE merchant_id=? AND COALESCE(customer_id,'')=COALESCE(?,'') AND (status='opted_out' OR (status='waiting' AND julianday(wait_until)>julianday(?)))", (action.merchant_id, action.customer_id, now.isoformat())).fetchone()
                if row:
                    continue
                # Only the exact context used for composition may be committed.
                history = [{
                    "from": "vera",
                    "body": action.body,
                    "ts": now.isoformat()
                }]
    
                cursor = conn.execute("""
                    INSERT INTO conversations (
                        conversation_id,
                        merchant_id,
                        customer_id,
                        trigger_id,
                        suppression_key,
                        initial_action,
                        history,
                        created_at, assistance, context_hash, prompt_version, composition_source, context_snapshot
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT DO NOTHING
                """, (
                    action.conversation_id,
                    action.merchant_id,
                    action.customer_id,
                    action.trigger_id,
                    action.suppression_key,
                    action.model_dump_json(),
                    json.dumps(history, ensure_ascii=False),
                    now.isoformat(), json.dumps(prepared.assistance, ensure_ascii=False),
                    hashlib.sha256(json.dumps(candidate, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                    hashlib.sha256((Path(__file__).parent / "prompts" / "compose.txt").read_bytes()).hexdigest()[:12],
                    prepared.source, json.dumps(candidate, ensure_ascii=False, sort_keys=True)
                ))
    
                if cursor.rowcount == 1:
                    saved.append(action)

    return saved
def get_conversation(conversation_id):
    with closing(get_connection()) as conn:
        row = conn.execute("""
            SELECT * FROM conversations
            WHERE conversation_id = ?
        """, (conversation_id,)).fetchone()

        if not row:
            return None

        result = dict(row)
        result["assistance"] = json.loads(result.get("assistance") or "null")
        result["history"] = json.loads(result["history"])
        result["initial_action"] = json.loads(
            result["initial_action"]
        )

        return result


def save_reply(conversation, req, response, opted_out=False):
    from datetime import timedelta
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT history,status FROM conversations WHERE conversation_id=?", (req.conversation_id,)).fetchone()
        if not row:
            return {"action":"end", "rationale":"Conversation no longer exists"}
        history = json.loads(row["history"])
        for item in reversed(history):
            if item.get("from") == "vera" and item.get("turn_number") == req.turn_number and item.get("action"):
                return {k:v for k,v in item.items() if k not in ("from","ts","turn_number")}
        if row["status"] in ("ended", "opted_out"):
            return {"action":"end", "rationale":"Conversation already closed"}
        if any(item.get("turn_number", -1) > req.turn_number for item in history):
            return {"action":"end", "rationale":"Out-of-order reply ignored"}
        if history != conversation["history"] and not opted_out:
            return {"action":"wait", "wait_seconds":1, "rationale":"Conversation changed; retry with current state"}
        history.append({"from":req.from_role,"body":req.message,"ts":req.received_at.isoformat(),"turn_number":req.turn_number})
        history.append({"from":"vera","ts":req.received_at.isoformat(),"turn_number":req.turn_number,**response})
        status = "active"
        wait_until = None
        if response["action"] == "end":
            status = "opted_out" if opted_out else "ended"
        elif response["action"] == "wait":
            status = "waiting"
            wait_until = (req.received_at + timedelta(seconds=response["wait_seconds"])).isoformat()
        conn.execute("UPDATE conversations SET history=?, status=?, wait_until=? WHERE conversation_id=?", (json.dumps(history,ensure_ascii=False),status,wait_until,req.conversation_id))
        return response


def get_blocked_recipients(now):
    with closing(get_connection()) as conn:
        rows = conn.execute("""
            SELECT merchant_id, customer_id
            FROM conversations
            WHERE status = 'opted_out'
            OR (
                status = 'waiting'
                AND julianday(wait_until) > julianday(?)
            )
        """, (now.isoformat(),)).fetchall()

        return {
            (row["merchant_id"], row["customer_id"])
            for row in rows
        }


def clear_all_state():
    with closing(get_connection()) as conn, conn:
        conn.execute("DELETE FROM conversations")
        conn.execute("DELETE FROM contexts")