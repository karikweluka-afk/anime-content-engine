import json
from datetime import datetime, timezone, timedelta
from app.database.database import connect


class AnalyticsStore:
    def _ensure_detail_tables(self, conn):
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS youtube_analytics_retention (
                channel_id TEXT NOT NULL, video_id TEXT NOT NULL, elapsed_ratio REAL NOT NULL,
                audience_watch_ratio REAL, relative_retention_performance REAL,
                started_watching REAL, stopped_watching REAL, segment_impressions REAL,
                collected_at TEXT NOT NULL,
                PRIMARY KEY(channel_id,video_id,elapsed_ratio)
            );
            CREATE TABLE IF NOT EXISTS youtube_analytics_retention_runs (
                channel_id TEXT NOT NULL, video_id TEXT NOT NULL, status TEXT NOT NULL,
                collected_at TEXT NOT NULL, error TEXT,
                PRIMARY KEY(channel_id,video_id)
            );
            CREATE TABLE IF NOT EXISTS youtube_analytics_discovery (
                channel_id TEXT NOT NULL, video_id TEXT NOT NULL, traffic_source TEXT NOT NULL,
                views REAL NOT NULL DEFAULT 0, watch_minutes REAL NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(channel_id,video_id,traffic_source)
            );
            CREATE TABLE IF NOT EXISTS youtube_analytics_segments (
                channel_id TEXT NOT NULL, video_id TEXT NOT NULL, segment_type TEXT NOT NULL,
                segment_value TEXT NOT NULL, metrics_json TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY(channel_id,video_id,segment_type,segment_value)
            );
            CREATE TABLE IF NOT EXISTS youtube_analytics_playlist_segments (
                channel_id TEXT NOT NULL, playlist_id TEXT NOT NULL, segment_type TEXT NOT NULL,
                segment_value TEXT NOT NULL, metrics_json TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY(channel_id,playlist_id,segment_type,segment_value)
            );
            CREATE TABLE IF NOT EXISTS youtube_analytics_report_imports (
                report_id TEXT PRIMARY KEY, report_type_id TEXT NOT NULL,
                row_count INTEGER NOT NULL DEFAULT 0, imported_at TEXT NOT NULL
            );
        """)

    def upsert_rows(self, channel_id, rows):
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with connect() as conn:
            for row in rows:
                video_id = row.get("video") or ""
                day = row.get("day") or row.get("date") or ""
                if not day:
                    continue
                existing = conn.execute(
                    "SELECT metrics_json FROM youtube_analytics_daily WHERE channel_id=? AND day=? AND video_id=?",
                    (channel_id, day, video_id),
                ).fetchone()
                merged = json.loads(existing["metrics_json"] or "{}") if existing else {}
                normalized = dict(row)
                if "averageViewPercentage" in normalized:
                    try:
                        value = float(normalized["averageViewPercentage"])
                        if 0 < value <= 1:
                            normalized["averageViewPercentage"] = value * 100
                    except (TypeError, ValueError):
                        pass
                if "impressionClickThroughRate" in normalized:
                    try:
                        value = float(normalized["impressionClickThroughRate"])
                        if value > 1:
                            normalized["impressionClickThroughRate"] = value / 100
                    except (TypeError, ValueError):
                        pass
                merged.update(normalized)
                conn.execute("""INSERT INTO youtube_analytics_daily
                    (channel_id,day,video_id,metrics_json,created_at,updated_at)
                    VALUES (?,?,?,?,?,?)
                    ON CONFLICT(channel_id,day,video_id) DO UPDATE SET
                      metrics_json=excluded.metrics_json,updated_at=excluded.updated_at""",
                    (channel_id, day, video_id, json.dumps(merged, sort_keys=True), now, now))
                count += 1
        return count

    def videos_due_for_detail(self, channel_id, *, limit=10, success_hours=24, retry_hours=6):
        """Rotate detailed analytics across every published channel video, not just top-viewed videos."""
        limit = max(0, min(20, int(limit)))
        if not limit:
            return []
        with connect() as conn:
            self._ensure_detail_tables(conn)
            rows = conn.execute(
                """
                WITH candidate_ids AS (
                    SELECT video_id FROM youtube_analytics_daily WHERE channel_id=?
                    UNION
                    SELECT external_id AS video_id FROM publications
                    WHERE platform='youtube' AND status IN ('published','complete','completed')
                      AND external_id IS NOT NULL
                      AND (
                        CASE WHEN json_valid(metadata_json)
                             THEN json_extract(metadata_json,'$.channel_id') END IS NULL
                        OR CASE WHEN json_valid(metadata_json)
                                THEN json_extract(metadata_json,'$.channel_id') END=?
                      )
                ),
                daily_stats AS (
                    SELECT video_id, MAX(day) AS last_day,
                           SUM(CAST(COALESCE(json_extract(metrics_json,'$.views'),0) AS REAL)) AS views
                    FROM youtube_analytics_daily
                    WHERE channel_id=? AND day>=date('now','-90 days')
                    GROUP BY video_id
                ),
                published_dates AS (
                    SELECT external_id AS video_id, MAX(published_at) AS published_at
                    FROM publications
                    WHERE platform='youtube' AND status IN ('published','complete','completed')
                    GROUP BY external_id
                )
                SELECT c.video_id, COALESCE(p.published_at,d.last_day) AS published_at,
                       COALESCE(d.views,0) AS views, r.status, r.collected_at
                FROM candidate_ids c
                LEFT JOIN daily_stats d ON d.video_id=c.video_id
                LEFT JOIN published_dates p ON p.video_id=c.video_id
                LEFT JOIN youtube_analytics_retention_runs r
                  ON r.channel_id=? AND r.video_id=c.video_id
                WHERE r.video_id IS NULL
                   OR (r.status='success' AND datetime(r.collected_at)<=datetime('now',?))
                   OR (r.status!='success' AND datetime(r.collected_at)<=datetime('now',?))
                ORDER BY CASE WHEN r.collected_at IS NULL THEN 0 ELSE 1 END,
                         COALESCE(r.collected_at,'') ASC,
                         COALESCE(p.published_at,d.last_day) DESC,
                         COALESCE(d.views,0) DESC
                LIMIT ?
                """,
                (
                    channel_id, channel_id, channel_id, channel_id,
                    f"-{max(1, int(success_hours))} hours",
                    f"-{max(1, int(retry_hours))} hours",
                    limit,
                ),
            ).fetchall()
        return [dict(row) for row in rows]

    def retention_due(self, channel_id, video_id, *, success_hours=24, retry_hours=6):
        now = datetime.now(timezone.utc)
        with connect() as conn:
            self._ensure_detail_tables(conn)
            row = conn.execute(
                "SELECT status,collected_at FROM youtube_analytics_retention_runs WHERE channel_id=? AND video_id=?",
                (channel_id, video_id),
            ).fetchone()
        if not row:
            return True
        try:
            collected = datetime.fromisoformat(row["collected_at"])
            age = now - collected
        except (TypeError, ValueError):
            return True
        max_age = success_hours if row["status"] == "success" else retry_hours
        return age >= timedelta(hours=max_age)

    def record_retention_run(self, channel_id, video_id, status, error=None):
        now = datetime.now(timezone.utc).isoformat()
        with connect() as conn:
            self._ensure_detail_tables(conn)
            conn.execute("""INSERT INTO youtube_analytics_retention_runs
                (channel_id,video_id,status,collected_at,error) VALUES(?,?,?,?,?)
                ON CONFLICT(channel_id,video_id) DO UPDATE SET
                status=excluded.status,collected_at=excluded.collected_at,error=excluded.error""",
                (channel_id, video_id, status, now, str(error or "")[:1000]))

    def upsert_retention_rows(self, channel_id, video_id, rows):
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with connect() as conn:
            self._ensure_detail_tables(conn)
            for row in rows:
                try:
                    ratio = float(row.get("elapsedVideoTimeRatio"))
                except (TypeError, ValueError):
                    continue
                if not 0 <= ratio <= 1:
                    continue
                conn.execute("""INSERT INTO youtube_analytics_retention
                    (channel_id,video_id,elapsed_ratio,audience_watch_ratio,
                     relative_retention_performance,started_watching,stopped_watching,
                     segment_impressions,collected_at)
                    VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(channel_id,video_id,elapsed_ratio) DO UPDATE SET
                    audience_watch_ratio=excluded.audience_watch_ratio,
                    relative_retention_performance=excluded.relative_retention_performance,
                    started_watching=excluded.started_watching,
                    stopped_watching=excluded.stopped_watching,
                    segment_impressions=excluded.segment_impressions,
                    collected_at=excluded.collected_at""",
                    (channel_id, video_id, ratio, row.get("audienceWatchRatio"),
                     row.get("relativeRetentionPerformance"), row.get("startedWatching"),
                     row.get("stoppedWatching"), row.get("totalSegmentImpressions"), now))
                count += 1
        return count

    def upsert_discovery_rows(self, channel_id, video_id, rows):
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with connect() as conn:
            self._ensure_detail_tables(conn)
            for row in rows:
                source = str(row.get("insightTrafficSourceType") or "UNKNOWN")
                conn.execute("""INSERT INTO youtube_analytics_discovery
                    (channel_id,video_id,traffic_source,views,watch_minutes,updated_at)
                    VALUES(?,?,?,?,?,?)
                    ON CONFLICT(channel_id,video_id,traffic_source) DO UPDATE SET
                    views=excluded.views,watch_minutes=excluded.watch_minutes,updated_at=excluded.updated_at""",
                    (channel_id, video_id, source, float(row.get("views") or 0),
                     float(row.get("estimatedMinutesWatched") or 0), now))
                count += 1
        return count

    def retention_curve(self, channel_id, video_id):
        with connect() as conn:
            self._ensure_detail_tables(conn)
            rows = conn.execute("""SELECT * FROM youtube_analytics_retention
                WHERE channel_id=? AND video_id=? ORDER BY elapsed_ratio""",
                (channel_id, video_id)).fetchall()
        return [dict(row) for row in rows]

    def discovery_breakdown(self, channel_id, video_id):
        with connect() as conn:
            self._ensure_detail_tables(conn)
            rows = conn.execute("""SELECT * FROM youtube_analytics_discovery
                WHERE channel_id=? AND video_id=? ORDER BY views DESC""",
                (channel_id, video_id)).fetchall()
        return [dict(row) for row in rows]

    def latest(self, channel_id, limit=100):
        with connect() as conn:
            rows = conn.execute("""SELECT * FROM youtube_analytics_daily
                WHERE channel_id=? ORDER BY day DESC, video_id LIMIT ?""",
                (channel_id, int(limit))).fetchall()
        return [dict(row) for row in rows]


    def upsert_segments(self, channel_id, video_id, segment_type, rows):
        allowed = {"subscribedStatus", "country", "deviceType"}
        if segment_type not in allowed:
            raise ValueError("Unsupported audience segment type")
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with connect() as conn:
            self._ensure_detail_tables(conn)
            for row in rows:
                value = str(row.get(segment_type) or "UNKNOWN")
                conn.execute("""INSERT INTO youtube_analytics_segments
                    (channel_id,video_id,segment_type,segment_value,metrics_json,updated_at)
                    VALUES(?,?,?,?,?,?)
                    ON CONFLICT(channel_id,video_id,segment_type,segment_value) DO UPDATE SET
                    metrics_json=excluded.metrics_json,updated_at=excluded.updated_at""",
                    (channel_id,video_id,segment_type,value,json.dumps(row,sort_keys=True),now))
                count += 1
        return count

    def upsert_reporting_segments(self, channel_id, rows):
        """Store bulk-report dimension rows without collapsing dates or dimensions."""
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with connect() as conn:
            self._ensure_detail_tables(conn)
            for row in rows:
                segment_type = str(row.get("segment_type") or "")
                segment_value = str(row.get("segment_value") or "")
                entity_type = row.get("entity_type") or "video"
                if not segment_type or not segment_value:
                    continue
                if entity_type == "playlist":
                    playlist_id = str(row.get("playlist_id") or row.get("entity_id") or "")
                    if not playlist_id:
                        continue
                    conn.execute(
                        """INSERT INTO youtube_analytics_playlist_segments
                        (channel_id,playlist_id,segment_type,segment_value,metrics_json,updated_at)
                        VALUES(?,?,?,?,?,?)
                        ON CONFLICT(channel_id,playlist_id,segment_type,segment_value) DO UPDATE SET
                        metrics_json=excluded.metrics_json,updated_at=excluded.updated_at""",
                        (channel_id, playlist_id, segment_type, segment_value,
                         json.dumps(row.get("metrics") or {}, sort_keys=True), now),
                    )
                else:
                    video_id = str(row.get("video") or row.get("entity_id") or "")
                    if not video_id:
                        continue
                    conn.execute(
                        """INSERT INTO youtube_analytics_segments
                        (channel_id,video_id,segment_type,segment_value,metrics_json,updated_at)
                        VALUES(?,?,?,?,?,?)
                        ON CONFLICT(channel_id,video_id,segment_type,segment_value) DO UPDATE SET
                        metrics_json=excluded.metrics_json,updated_at=excluded.updated_at""",
                        (channel_id, video_id, segment_type, segment_value,
                         json.dumps(row.get("metrics") or {}, sort_keys=True), now),
                    )
                count += 1
        return count

    def playlist_segment_breakdown(self, channel_id, playlist_id, segment_type=None):
        with connect() as conn:
            self._ensure_detail_tables(conn)
            if segment_type:
                rows = conn.execute(
                    """SELECT * FROM youtube_analytics_playlist_segments
                    WHERE channel_id=? AND playlist_id=? AND segment_type=?
                    ORDER BY segment_value""", (channel_id, playlist_id, segment_type)
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT * FROM youtube_analytics_playlist_segments
                    WHERE channel_id=? AND playlist_id=?
                    ORDER BY segment_type,segment_value""", (channel_id, playlist_id)
                ).fetchall()
        return [dict(row) for row in rows]

    def segment_breakdown(self, channel_id, video_id, segment_type=None):
        with connect() as conn:
            self._ensure_detail_tables(conn)
            if segment_type:
                rows = conn.execute("""SELECT * FROM youtube_analytics_segments
                    WHERE channel_id=? AND video_id=? AND segment_type=?
                    ORDER BY segment_value""", (channel_id,video_id,segment_type)).fetchall()
            else:
                rows = conn.execute("""SELECT * FROM youtube_analytics_segments
                    WHERE channel_id=? AND video_id=? ORDER BY segment_type,segment_value""",
                    (channel_id,video_id)).fetchall()
        return [dict(row) for row in rows]


    def daily_rows_for_video(self, channel_id, video_id, *, days=60):
        """Return recent raw daily activity metrics for an individual video's report."""
        days = max(1, min(365, int(days)))
        with connect() as conn:
            rows = conn.execute(
                """SELECT day,metrics_json FROM youtube_analytics_daily
                WHERE channel_id=? AND video_id=? AND day>=date('now',?)
                ORDER BY day""",
                (channel_id, video_id, f"-{days} days"),
            ).fetchall()
        output = []
        for row in rows:
            metrics = json.loads(row["metrics_json"] or "{}")
            metrics.setdefault("day", row["day"])
            output.append(metrics)
        return output

    def reporting_segment_summary(self, channel_id, video_id, *, limit_per_type=5):
        """Aggregate daily dimension rows into compact, comparable per-video summaries."""
        grouped = {}
        cutoff = (datetime.now(timezone.utc) - timedelta(days=35)).date().isoformat()
        source_rows = self.segment_breakdown(channel_id, video_id)
        parsed_rows = []
        daily_view_totals = {}
        for row in source_rows:
            try:
                dimensions = json.loads(row.get("segment_value") or "{}")
                metrics = json.loads(row.get("metrics_json") or "{}")
            except (TypeError, ValueError):
                continue
            day = dimensions.get("day")
            if day:
                daily_view_totals[(row["segment_type"], day)] = (
                    daily_view_totals.get((row["segment_type"], day), 0.0)
                    + max(0.0, float(metrics.get("views") or 0))
                )
            parsed_rows.append((row, dimensions, metrics))
        for row, dimensions, metrics in parsed_rows:
            source_day = dimensions.get("day")
            if source_day and source_day < cutoff:
                continue
            dimensions.pop("day", None)
            segment_type = row["segment_type"]
            key = (segment_type, json.dumps(dimensions, sort_keys=True))
            bucket = grouped.setdefault(key, {
                "type": segment_type, "dimensions": dimensions, "days": 0,
                "metrics": {}, "_duration_weighted": 0.0,
                "_percentage_weighted": 0.0, "_ctr_weighted": 0.0,
                "_weighted_percentages": {},
            })
            bucket["days"] += 1
            views = float(metrics.get("views") or 0)
            impressions = float(metrics.get("video_thumbnail_impressions") or 0)
            for name, value in metrics.items():
                if not isinstance(value, (int, float)):
                    continue
                if name in {"average_view_duration_seconds", "average_view_duration_percentage"}:
                    continue
                if name == "video_thumbnail_impressions_ctr":
                    bucket["_ctr_weighted"] += float(value) * impressions
                    continue
                if name == "views_percentage":
                    weight = daily_view_totals.get((segment_type, source_day), 0.0) if source_day else 0.0
                    if weight > 0:
                        pair = bucket["_weighted_percentages"].get(name, [0.0, 0.0])
                        pair[0] += float(value) * weight
                        pair[1] += weight
                        bucket["_weighted_percentages"][name] = pair
                    continue
                bucket["metrics"][name] = bucket["metrics"].get(name, 0.0) + float(value)
            bucket["_duration_weighted"] += views * float(metrics.get("average_view_duration_seconds") or 0)
            bucket["_percentage_weighted"] += views * float(metrics.get("average_view_duration_percentage") or 0)
        output = {}
        sort_metric = {
            "card": "card_clicks", "end_screen": "end_screen_element_clicks",
            "sharing_service": "shares", "reach_combined": "video_thumbnail_impressions",
            "playlist_activity": "playlist_starts",
        }
        for (segment_type, _), bucket in grouped.items():
            metrics = bucket["metrics"]
            views = metrics.get("views", 0.0)
            if views:
                metrics["average_view_duration_seconds"] = bucket["_duration_weighted"] / views
                metrics["average_view_duration_percentage"] = bucket["_percentage_weighted"] / views
            if segment_type == "card":
                metrics["card_click_rate"] = metrics.get("card_clicks", 0.0) / metrics["card_impressions"] if metrics.get("card_impressions") else 0.0
                metrics["card_teaser_click_rate"] = metrics.get("card_teaser_clicks", 0.0) / metrics["card_teaser_impressions"] if metrics.get("card_teaser_impressions") else 0.0
            elif segment_type == "end_screen":
                metrics["end_screen_element_click_rate"] = metrics.get("end_screen_element_clicks", 0.0) / metrics["end_screen_element_impressions"] if metrics.get("end_screen_element_impressions") else 0.0
            elif segment_type == "annotation":
                metrics["annotation_click_through_rate"] = metrics.get("annotation_clicks", 0.0) / metrics["annotation_clickable_impressions"] if metrics.get("annotation_clickable_impressions") else 0.0
                metrics["annotation_close_rate"] = metrics.get("annotation_closes", 0.0) / metrics["annotation_impressions"] if metrics.get("annotation_impressions") else 0.0
            elif segment_type == "reach_combined":
                impressions = metrics.get("video_thumbnail_impressions", 0.0)
                metrics["video_thumbnail_impressions_ctr"] = bucket["_ctr_weighted"] / impressions if impressions else 0.0
            for name, (weighted_total, weight_total) in bucket["_weighted_percentages"].items():
                metrics[name] = weighted_total / weight_total if weight_total else 0.0
            bucket.pop("_duration_weighted", None)
            bucket.pop("_percentage_weighted", None)
            bucket.pop("_ctr_weighted", None)
            bucket.pop("_weighted_percentages", None)
            output.setdefault(segment_type, []).append(bucket)
        for segment_type, items in output.items():
            metric = sort_metric.get(segment_type, "views")
            items.sort(key=lambda item: item["metrics"].get(metric, 0.0), reverse=True)
            output[segment_type] = items[:max(1, min(20, int(limit_per_type)))]
        return output

    def report_imported(self, report_id, *, refresh_hours=72):
        with connect() as conn:
            self._ensure_detail_tables(conn)
            row = conn.execute(
                "SELECT imported_at FROM youtube_analytics_report_imports WHERE report_id=?",
                (str(report_id),),
            ).fetchone()
        if not row:
            return False
        try:
            imported = datetime.fromisoformat(row["imported_at"])
            if imported.tzinfo is None:
                imported = imported.replace(tzinfo=timezone.utc)
            age_hours = (datetime.now(timezone.utc) - imported).total_seconds() / 3600
            return age_hours < max(1, int(refresh_hours))
        except (TypeError, ValueError):
            return False

    def record_report_import(self, report_id, report_type_id, row_count):
        now = datetime.now(timezone.utc).isoformat()
        with connect() as conn:
            self._ensure_detail_tables(conn)
            conn.execute("""INSERT INTO youtube_analytics_report_imports
                (report_id,report_type_id,row_count,imported_at) VALUES(?,?,?,?)
                ON CONFLICT(report_id) DO UPDATE SET
                report_type_id=excluded.report_type_id,row_count=excluded.row_count,
                imported_at=excluded.imported_at""",
                (str(report_id),str(report_type_id),int(row_count),now))

    def top_videos(self, channel_id, *, days=28, limit=10):
        with connect() as conn:
            rows = conn.execute("""SELECT video_id,
                SUM(COALESCE(CAST(json_extract(metrics_json,'$.views') AS REAL),0)) views
                FROM youtube_analytics_daily WHERE channel_id=? AND day>=date('now',?)
                GROUP BY video_id ORDER BY views DESC LIMIT ?""",
                (channel_id, f"-{int(days)} days", int(limit))).fetchall()
        return [{"video_id":row["video_id"],"views":row["views"]} for row in rows]
