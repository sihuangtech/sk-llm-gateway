"""
SQLite database module for usage logging and billing.
"""
import sqlite3
import json
import os
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
from contextlib import contextmanager

# Database path
DATABASE_PATH = os.environ.get("SK_LLM_GATEWAY_DB", "data/usage.db")


def ensure_db_dir():
    """Ensure the database directory exists."""
    db_dir = os.path.dirname(DATABASE_PATH)
    if db_dir and not os.path.exists(db_dir):
        os.makedirs(db_dir, exist_ok=True)


@contextmanager
def get_db_connection():
    """Get a database connection with context manager."""
    ensure_db_dir()
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_database():
    """Initialize the database schema."""
    with get_db_connection() as conn:
        cursor = conn.cursor()

        # Usage logs table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS usage_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                api_key TEXT,
                model TEXT NOT NULL,
                provider TEXT NOT NULL,
                request_type TEXT NOT NULL,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                total_tokens INTEGER DEFAULT 0,
                estimated_cost REAL DEFAULT 0,
                status TEXT DEFAULT 'success',
                duration_ms INTEGER DEFAULT 0,
                error_message TEXT,
                metadata TEXT
            )
        """)

        # API keys table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT UNIQUE NOT NULL,
                user_id TEXT,
                enabled INTEGER DEFAULT 1,
                rate_limit_rpm INTEGER DEFAULT 100,
                monthly_budget REAL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        # Create indexes for faster queries
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_usage_logs_timestamp
            ON usage_logs(timestamp)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_usage_logs_model
            ON usage_logs(model)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_usage_logs_provider
            ON usage_logs(provider)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_usage_logs_api_key
            ON usage_logs(api_key)
        """)

        conn.commit()


def log_usage(
    model: str,
    provider: str,
    request_type: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    estimated_cost: float = 0.0,
    api_key: str = None,
    status: str = 'success',
    duration_ms: int = 0,
    error_message: str = None,
    metadata: Dict[str, Any] = None
) -> int:
    """
    Log a usage record to the database.

    Returns the ID of the inserted record.
    """
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO usage_logs (
                timestamp, api_key, model, provider, request_type,
                input_tokens, output_tokens, total_tokens, estimated_cost,
                status, duration_ms, error_message, metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            datetime.utcnow().isoformat(),
            api_key,
            model,
            provider,
            request_type,
            input_tokens,
            output_tokens,
            input_tokens + output_tokens,
            estimated_cost,
            status,
            duration_ms,
            error_message,
            json.dumps(metadata) if metadata else None
        ))
        conn.commit()
        return cursor.lastrowid


def get_usage_stats(
    start_date: datetime = None,
    end_date: datetime = None,
    api_key: str = None,
    model: str = None,
    provider: str = None,
    group_by: str = 'day'
) -> List[Dict[str, Any]]:
    """
    Get usage statistics grouped by time period.

    Args:
        start_date: Start of the period (default: 30 days ago)
        end_date: End of the period (default: now)
        api_key: Filter by API key
        model: Filter by model
        provider: Filter by provider
        group_by: Grouping period ('hour', 'day', 'week', 'month')

    Returns:
        List of usage statistics records
    """
    if not start_date:
        start_date = datetime.utcnow() - timedelta(days=30)
    if not end_date:
        end_date = datetime.utcnow()

    # Determine the date format for grouping
    if group_by == 'hour':
        date_format = "%Y-%m-%d %H:00"
    elif group_by == 'day':
        date_format = "%Y-%m-%d"
    elif group_by == 'week':
        date_format = "%Y-W%W"
    elif group_by == 'month':
        date_format = "%Y-%m"
    else:
        date_format = "%Y-%m-%d"

    with get_db_connection() as conn:
        cursor = conn.cursor()

        query = f"""
            SELECT
                strftime('{date_format}', timestamp) as period,
                COUNT(*) as request_count,
                SUM(input_tokens) as total_input_tokens,
                SUM(output_tokens) as total_output_tokens,
                SUM(total_tokens) as total_tokens,
                SUM(estimated_cost) as total_cost
            FROM usage_logs
            WHERE timestamp >= ? AND timestamp <= ?
        """
        params = [start_date.isoformat(), end_date.isoformat()]

        if api_key:
            query += " AND api_key = ?"
            params.append(api_key)
        if model:
            query += " AND model = ?"
            params.append(model)
        if provider:
            query += " AND provider = ?"
            params.append(provider)

        query += f" GROUP BY period ORDER BY period"

        cursor.execute(query, params)
        rows = cursor.fetchall()

        return [dict(row) for row in rows]


def get_usage_by_model(
    start_date: datetime = None,
    end_date: datetime = None
) -> List[Dict[str, Any]]:
    """Get usage statistics grouped by model."""
    if not start_date:
        start_date = datetime.utcnow() - timedelta(days=30)
    if not end_date:
        end_date = datetime.utcnow()

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                model,
                provider,
                COUNT(*) as request_count,
                SUM(input_tokens) as total_input_tokens,
                SUM(output_tokens) as total_output_tokens,
                SUM(total_tokens) as total_tokens,
                SUM(estimated_cost) as total_cost
            FROM usage_logs
            WHERE timestamp >= ? AND timestamp <= ?
            GROUP BY model, provider
            ORDER BY total_cost DESC
        """, (start_date.isoformat(), end_date.isoformat()))

        return [dict(row) for row in cursor.fetchall()]


def get_usage_by_provider(
    start_date: datetime = None,
    end_date: datetime = None
) -> List[Dict[str, Any]]:
    """Get usage statistics grouped by provider."""
    if not start_date:
        start_date = datetime.utcnow() - timedelta(days=30)
    if not end_date:
        end_date = datetime.utcnow()

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                provider,
                COUNT(*) as request_count,
                SUM(input_tokens) as total_input_tokens,
                SUM(output_tokens) as total_output_tokens,
                SUM(total_tokens) as total_tokens,
                SUM(estimated_cost) as total_cost
            FROM usage_logs
            WHERE timestamp >= ? AND timestamp <= ?
            GROUP BY provider
            ORDER BY total_cost DESC
        """, (start_date.isoformat(), end_date.isoformat()))

        return [dict(row) for row in cursor.fetchall()]


def get_usage_by_key(
    start_date: datetime = None,
    end_date: datetime = None
) -> List[Dict[str, Any]]:
    """Get usage statistics grouped by API key."""
    if not start_date:
        start_date = datetime.utcnow() - timedelta(days=30)
    if not end_date:
        end_date = datetime.utcnow()

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                api_key,
                COUNT(*) as request_count,
                SUM(input_tokens) as total_input_tokens,
                SUM(output_tokens) as total_output_tokens,
                SUM(total_tokens) as total_tokens,
                SUM(estimated_cost) as total_cost
            FROM usage_logs
            WHERE timestamp >= ? AND timestamp <= ?
            GROUP BY api_key
            ORDER BY total_cost DESC
        """, (start_date.isoformat(), end_date.isoformat()))

        return [dict(row) for row in cursor.fetchall()]


def get_summary_stats(
    start_date: datetime = None,
    end_date: datetime = None
) -> Dict[str, Any]:
    """Get summary statistics for a period."""
    if not start_date:
        start_date = datetime.utcnow() - timedelta(days=30)
    if not end_date:
        end_date = datetime.utcnow()

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                COUNT(*) as total_requests,
                SUM(input_tokens) as total_input_tokens,
                SUM(output_tokens) as total_output_tokens,
                SUM(total_tokens) as total_tokens,
                SUM(estimated_cost) as total_cost,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) as error_count,
                AVG(duration_ms) as avg_duration_ms
            FROM usage_logs
            WHERE timestamp >= ? AND timestamp <= ?
        """, (start_date.isoformat(), end_date.isoformat()))

        row = cursor.fetchone()
        return dict(row) if row else {}


def get_usage_logs(
    start_date: datetime = None,
    end_date: datetime = None,
    limit: int = 100,
    offset: int = 0
) -> List[Dict[str, Any]]:
    """Get raw usage logs for export."""
    if not start_date:
        start_date = datetime.utcnow() - timedelta(days=7)
    if not end_date:
        end_date = datetime.utcnow()

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                timestamp, api_key, model, provider, request_type,
                input_tokens, output_tokens, total_tokens, estimated_cost,
                status, duration_ms, error_message
            FROM usage_logs
            WHERE timestamp >= ? AND timestamp <= ?
            ORDER BY timestamp DESC
            LIMIT ? OFFSET ?
        """, (start_date.isoformat(), end_date.isoformat(), limit, offset))

        return [dict(row) for row in cursor.fetchall()]


# Initialize database on module load
init_database()
