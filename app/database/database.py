import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = PROJECT_ROOT / "data/database/engine.db"

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, type TEXT NOT NULL, status TEXT NOT NULL,
    idempotency_key TEXT,
    priority INTEGER NOT NULL DEFAULT 50, payload_json TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 3,
    provider_id TEXT, error TEXT, created_at TEXT NOT NULL, started_at TEXT,
    completed_at TEXT, next_run_at TEXT, lease_until TEXT, heartbeat_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status_priority ON jobs(status, priority DESC, created_at);
CREATE TABLE IF NOT EXISTS compute_nodes (
    node_id TEXT PRIMARY KEY, cpu REAL NOT NULL DEFAULT 1, memory_gb REAL NOT NULL DEFAULT 1,
    classes_json TEXT NOT NULL DEFAULT '[\"light\"]', persistent INTEGER NOT NULL DEFAULT 1,
    burst INTEGER NOT NULL DEFAULT 0, healthy INTEGER NOT NULL DEFAULT 1,
    max_heavy_jobs INTEGER NOT NULL DEFAULT 1, last_heartbeat_at TEXT, metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_compute_nodes_health ON compute_nodes(healthy, last_heartbeat_at);
CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, adapter TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, capabilities_json TEXT NOT NULL,
    license_status TEXT NOT NULL DEFAULT 'unknown', metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS provider_capacity (
    provider_id TEXT PRIMARY KEY REFERENCES providers(id) ON DELETE CASCADE,
    remaining REAL, limit_value REAL, reset_at TEXT, cooldown_until TEXT,
    health TEXT NOT NULL DEFAULT 'unknown', last_success_at TEXT, last_error_at TEXT,
    last_error TEXT, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS provider_usage (
    id TEXT PRIMARY KEY, provider_id TEXT NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    capability TEXT NOT NULL, units REAL NOT NULL, reserved REAL NOT NULL DEFAULT 0,
    success INTEGER NOT NULL DEFAULT 0, error TEXT, job_id TEXT, content_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_provider_usage_provider_time ON provider_usage(provider_id, created_at);
CREATE TABLE IF NOT EXISTS schedules (
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, job_type TEXT NOT NULL,
    payload_json TEXT NOT NULL, interval_seconds INTEGER NOT NULL, priority INTEGER NOT NULL DEFAULT 50,
    max_attempts INTEGER NOT NULL DEFAULT 3, enabled INTEGER NOT NULL DEFAULT 1,
    next_run_at TEXT NOT NULL, last_run_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(enabled, next_run_at);
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY, source_type TEXT NOT NULL, url TEXT, title TEXT,
    published_at TEXT, checksum TEXT, raw_text TEXT, metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release_events (
    id TEXT PRIMARY KEY, dedupe_key TEXT NOT NULL UNIQUE, medium TEXT NOT NULL,
    series_id TEXT NOT NULL, series_title TEXT NOT NULL, event_type TEXT NOT NULL,
    number REAL, title TEXT, published_at TEXT, metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release_event_sources (
    release_event_id TEXT NOT NULL REFERENCES release_events(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    PRIMARY KEY (release_event_id, source_id)
);
CREATE TABLE IF NOT EXISTS release_event_verification (
 release_event_id TEXT PRIMARY KEY REFERENCES release_events(id) ON DELETE CASCADE,
 required_sources INTEGER NOT NULL DEFAULT 1,
 distinct_official_sources INTEGER NOT NULL DEFAULT 0,
 status TEXT NOT NULL DEFAULT 'confirmed',
 last_checked_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_release_event_verification_status ON release_event_verification(status);
CREATE TABLE IF NOT EXISTS monitor_state (
    adapter_id TEXT PRIMARY KEY, state_json TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
    id TEXT PRIMARY KEY, source_id TEXT, subject TEXT NOT NULL,
    predicate TEXT NOT NULL, object TEXT NOT NULL, confidence REAL,
    evidence_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_claims (
    id TEXT PRIMARY KEY, subject TEXT NOT NULL, predicate TEXT NOT NULL, object TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0, supporting_sources_json TEXT NOT NULL DEFAULT '[]',
    conflicting_sources_json TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'supported',
    updated_at TEXT NOT NULL, UNIQUE(subject,predicate,object)
);
CREATE INDEX IF NOT EXISTS idx_research_claims_subject ON research_claims(subject,predicate);
CREATE TABLE IF NOT EXISTS script_drafts (
    id TEXT PRIMARY KEY, content_id TEXT NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL, title TEXT NOT NULL, narration TEXT NOT NULL,
    estimated_seconds INTEGER NOT NULL, provider_id TEXT, qa_score REAL,
    source_fact_ids_json TEXT NOT NULL DEFAULT '[]', source_ids_json TEXT NOT NULL DEFAULT '[]',
    claims_json TEXT NOT NULL DEFAULT '[]', angle TEXT NOT NULL DEFAULT 'recap',
    spoiler_level INTEGER NOT NULL DEFAULT 1, hook TEXT NOT NULL DEFAULT '', outro TEXT NOT NULL DEFAULT '',
    qa_issues_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL,
    UNIQUE(content_id, revision)
);
CREATE TABLE IF NOT EXISTS script_claims (
    id TEXT PRIMARY KEY, script_draft_id TEXT NOT NULL REFERENCES script_drafts(id) ON DELETE CASCADE,
    claim_index INTEGER NOT NULL, claim_text TEXT NOT NULL, source_ids_json TEXT NOT NULL DEFAULT '[]',
    fact_ids_json TEXT NOT NULL DEFAULT '[]', UNIQUE(script_draft_id, claim_index)
);
CREATE INDEX IF NOT EXISTS idx_script_claims_draft ON script_claims(script_draft_id);
CREATE TABLE IF NOT EXISTS content_intelligence (
    release_event_id TEXT PRIMARY KEY REFERENCES release_events(id) ON DELETE CASCADE,
    primary_angle TEXT NOT NULL, spoiler_level INTEGER NOT NULL DEFAULT 1,
    confidence REAL NOT NULL DEFAULT 0, analysis_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS content_items (
    id TEXT PRIMARY KEY, type TEXT NOT NULL, title TEXT, status TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 50, source_event_id TEXT,
    spoiler_level INTEGER NOT NULL DEFAULT 0, metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY, asset_type TEXT NOT NULL, uri TEXT NOT NULL,
    checksum TEXT, license_status TEXT NOT NULL DEFAULT 'unknown',
    metadata_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
    UNIQUE(asset_type, checksum)
);
CREATE TABLE IF NOT EXISTS safety_reviews (
    id TEXT PRIMARY KEY, content_id TEXT NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
    status TEXT NOT NULL, errors_json TEXT NOT NULL DEFAULT '[]', warnings_json TEXT NOT NULL DEFAULT '[]',
    flags_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_safety_reviews_content ON safety_reviews(content_id, created_at);
CREATE TABLE IF NOT EXISTS publications (
    id TEXT PRIMARY KEY, content_item_id TEXT NOT NULL REFERENCES content_items(id),
    platform TEXT NOT NULL, external_id TEXT, status TEXT NOT NULL,
    published_at TEXT, metadata_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
    UNIQUE(content_item_id, platform)
);
CREATE TABLE IF NOT EXISTS production_manifests (
    content_id TEXT PRIMARY KEY REFERENCES content_items(id) ON DELETE CASCADE,
    manifest_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS youtube_analytics_daily (
    channel_id TEXT NOT NULL, day TEXT NOT NULL, video_id TEXT NOT NULL,
    metrics_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(channel_id, day, video_id)
);
CREATE INDEX IF NOT EXISTS idx_youtube_analytics_video ON youtube_analytics_daily(channel_id, video_id, day);
CREATE TABLE IF NOT EXISTS content_performance (
    content_id TEXT PRIMARY KEY REFERENCES content_items(id) ON DELETE CASCADE,
    video_id TEXT, channel_id TEXT, views REAL NOT NULL DEFAULT 0, likes REAL NOT NULL DEFAULT 0,
    comments REAL NOT NULL DEFAULT 0, shares REAL NOT NULL DEFAULT 0, engaged_views REAL NOT NULL DEFAULT 0,
    watch_minutes REAL NOT NULL DEFAULT 0, subscribers_gained REAL NOT NULL DEFAULT 0, subscribers_lost REAL NOT NULL DEFAULT 0,
    like_rate REAL NOT NULL DEFAULT 0, comment_rate REAL NOT NULL DEFAULT 0, share_rate REAL NOT NULL DEFAULT 0,
    engagement_score REAL NOT NULL DEFAULT 0, confidence REAL NOT NULL DEFAULT 0, days_observed INTEGER NOT NULL DEFAULT 0,
    impressions REAL NOT NULL DEFAULT 0, impression_ctr REAL NOT NULL DEFAULT 0,
    avg_view_duration REAL NOT NULL DEFAULT 0, avg_view_percentage REAL NOT NULL DEFAULT 0,
    retention_10 REAL NOT NULL DEFAULT 0, retention_25 REAL NOT NULL DEFAULT 0,
    retention_50 REAL NOT NULL DEFAULT 0, retention_75 REAL NOT NULL DEFAULT 0,
    retention_90 REAL NOT NULL DEFAULT 0, analysis_json TEXT NOT NULL DEFAULT '{}',
    last_day TEXT, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_content_performance_score ON content_performance(engagement_score DESC);
CREATE TABLE IF NOT EXISTS strategy_metrics (
    strategy_key TEXT PRIMARY KEY, strategy_type TEXT NOT NULL, label TEXT NOT NULL, sample_count INTEGER NOT NULL DEFAULT 0,
    total_views REAL NOT NULL DEFAULT 0, avg_views REAL NOT NULL DEFAULT 0, avg_engagement REAL NOT NULL DEFAULT 0,
    avg_like_rate REAL NOT NULL DEFAULT 0, avg_comment_rate REAL NOT NULL DEFAULT 0, avg_share_rate REAL NOT NULL DEFAULT 0,
    avg_impression_ctr REAL NOT NULL DEFAULT 0, avg_view_percentage REAL NOT NULL DEFAULT 0,
    avg_retention_10 REAL NOT NULL DEFAULT 0, avg_retention_25 REAL NOT NULL DEFAULT 0,
    avg_retention_50 REAL NOT NULL DEFAULT 0, avg_retention_75 REAL NOT NULL DEFAULT 0,
    avg_retention_90 REAL NOT NULL DEFAULT 0, confidence REAL NOT NULL DEFAULT 0, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback_recommendations (
    id TEXT PRIMARY KEY, strategy_type TEXT NOT NULL, strategy_key TEXT NOT NULL, label TEXT NOT NULL, action TEXT NOT NULL,
    rationale TEXT NOT NULL, score REAL NOT NULL, sample_count INTEGER NOT NULL,
    confidence REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
    UNIQUE(strategy_type, strategy_key)
);
CREATE TABLE IF NOT EXISTS character_profiles (
 id TEXT PRIMARY KEY, character TEXT NOT NULL, anime TEXT NOT NULL, personality TEXT NOT NULL, story TEXT NOT NULL,
 relationships TEXT NOT NULL DEFAULT '', emotional_state TEXT NOT NULL DEFAULT '', aesthetic TEXT NOT NULL DEFAULT '',
 musical_direction TEXT NOT NULL DEFAULT '', primary_instruments_json TEXT NOT NULL DEFAULT '[]', supporting_instruments_json TEXT NOT NULL DEFAULT '[]', textures_json TEXT NOT NULL DEFAULT '[]', excluded_instruments_json TEXT NOT NULL DEFAULT '[]', tags_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(character, anime)
);
CREATE TABLE IF NOT EXISTS songs (
 id TEXT PRIMARY KEY, content_id TEXT NOT NULL UNIQUE, title TEXT NOT NULL, character TEXT NOT NULL, anime TEXT NOT NULL,
 lyrics TEXT NOT NULL, prompt TEXT NOT NULL, duration_seconds REAL NOT NULL, provider_id TEXT, audio_asset_id TEXT,
 status TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS longform_videos (
 id TEXT PRIMARY KEY, song_id TEXT REFERENCES songs(id) ON DELETE CASCADE, content_id TEXT NOT NULL UNIQUE,
 video_path TEXT NOT NULL, duration_seconds REAL NOT NULL, status TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS compilations (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, output_path TEXT NOT NULL, duration_seconds REAL, status TEXT NOT NULL,
 metadata_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS youtube_playlists (
 id TEXT PRIMARY KEY, youtube_playlist_id TEXT UNIQUE, title TEXT NOT NULL,
 description TEXT NOT NULL DEFAULT '', privacy_status TEXT NOT NULL DEFAULT 'private',
 status TEXT NOT NULL, content_ids_json TEXT NOT NULL, error TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS youtube_playlist_items (
 id TEXT PRIMARY KEY, playlist_id TEXT NOT NULL REFERENCES youtube_playlists(id) ON DELETE CASCADE,
 content_item_id TEXT NOT NULL REFERENCES content_items(id), youtube_video_id TEXT NOT NULL,
 position INTEGER NOT NULL, status TEXT NOT NULL, error TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(playlist_id, content_item_id), UNIQUE(playlist_id, youtube_video_id)
);
CREATE INDEX IF NOT EXISTS idx_youtube_playlist_items_playlist ON youtube_playlist_items(playlist_id, position);
"""


def connect(path=None, *, timeout=30, retries=5):
    """Open a configured SQLite connection with bounded recovery from transient I/O errors.

    Resolve the database path once, create its parent directory, and avoid
    changing journal mode on every connection. WAL mode is configured by
    initialize() through SCHEMA, not by concurrent request/worker connections.
    """
    import time

    db_path = Path(path or DEFAULT_DB).expanduser().resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    attempts = max(1, int(retries))
    last_error = None

    for attempt in range(attempts):
        try:
            conn = sqlite3.connect(
                str(db_path),
                timeout=float(timeout),
                isolation_level=None,
            )
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout={int(float(timeout) * 1000)}")
            conn.execute("PRAGMA foreign_keys=ON")
            return conn
        except sqlite3.OperationalError as exc:
            last_error = exc
            message = str(exc).lower()
            transient = (
                "unable to open database file" in message
                or "database is locked" in message
                or "database is busy" in message
            )
            if not transient or attempt + 1 >= attempts:
                raise sqlite3.OperationalError(
                    f"SQLite connection failed for {db_path} "
                    f"(attempt {attempt + 1}/{attempts}): {exc}"
                ) from exc
            time.sleep(min(0.1 * (2 ** attempt), 1.0))

    raise sqlite3.OperationalError(f"SQLite connection failed for {db_path}: {last_error}")


def _ensure_column(conn, table, column, definition):
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def initialize(path=None):
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        # Lightweight migrations for databases created by earlier phases.
        _ensure_column(conn, "schedules", "calendar_monthly", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "jobs", "lease_until", "TEXT")
        _ensure_column(conn, "jobs", "heartbeat_at", "TEXT")
        _ensure_column(conn, "jobs", "compute_class", "TEXT NOT NULL DEFAULT 'light'")
        _ensure_column(conn, "jobs", "worker_id", "TEXT")
        _ensure_column(conn, "jobs", "lease_token", "TEXT")
        _ensure_column(conn, "jobs", "idempotency_key", "TEXT")
        _ensure_column(conn, "character_profiles", "primary_instruments_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "character_profiles", "supporting_instruments_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "character_profiles", "textures_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "character_profiles", "excluded_instruments_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "script_drafts", "source_ids_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "script_drafts", "claims_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "script_drafts", "angle", "TEXT NOT NULL DEFAULT 'recap'")
        _ensure_column(conn, "script_drafts", "spoiler_level", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "script_drafts", "hook", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "script_drafts", "outro", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "script_drafts", "qa_issues_json", "TEXT NOT NULL DEFAULT '[]'")
        for column, definition in {
            "impressions": "REAL NOT NULL DEFAULT 0", "impression_ctr": "REAL NOT NULL DEFAULT 0",
            "avg_view_duration": "REAL NOT NULL DEFAULT 0", "avg_view_percentage": "REAL NOT NULL DEFAULT 0",
            "retention_10": "REAL NOT NULL DEFAULT 0", "retention_25": "REAL NOT NULL DEFAULT 0",
            "retention_50": "REAL NOT NULL DEFAULT 0", "retention_75": "REAL NOT NULL DEFAULT 0",
            "retention_90": "REAL NOT NULL DEFAULT 0", "analysis_json": "TEXT NOT NULL DEFAULT '{}'",
        }.items():
            _ensure_column(conn, "content_performance", column, definition)
        _ensure_column(conn, "feedback_recommendations", "confidence", "REAL NOT NULL DEFAULT 0")
        for column, definition in {
            "avg_impression_ctr": "REAL NOT NULL DEFAULT 0", "avg_view_percentage": "REAL NOT NULL DEFAULT 0",
            "avg_retention_10": "REAL NOT NULL DEFAULT 0", "avg_retention_25": "REAL NOT NULL DEFAULT 0",
            "avg_retention_50": "REAL NOT NULL DEFAULT 0", "avg_retention_75": "REAL NOT NULL DEFAULT 0",
            "avg_retention_90": "REAL NOT NULL DEFAULT 0",
        }.items():
            _ensure_column(conn, "strategy_metrics", column, definition)
        conn.execute("""CREATE TABLE IF NOT EXISTS script_claims (
            id TEXT PRIMARY KEY, script_draft_id TEXT NOT NULL REFERENCES script_drafts(id) ON DELETE CASCADE,
            claim_index INTEGER NOT NULL, claim_text TEXT NOT NULL, source_ids_json TEXT NOT NULL DEFAULT '[]',
            fact_ids_json TEXT NOT NULL DEFAULT '[]', UNIQUE(script_draft_id, claim_index)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_script_claims_draft ON script_claims(script_draft_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_lease ON jobs(status, lease_until)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_compute_nodes_heartbeat ON compute_nodes(last_heartbeat_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_compute ON jobs(status, compute_class, priority DESC, created_at)")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_idempotency ON jobs(idempotency_key) WHERE idempotency_key IS NOT NULL")
        # Idempotency constraints for databases created by earlier phases.
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_assets_type_checksum ON assets(asset_type, checksum) WHERE checksum IS NOT NULL")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_publications_content_platform ON publications(content_item_id, platform)")
