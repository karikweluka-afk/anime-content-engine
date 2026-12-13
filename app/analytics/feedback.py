import json
import math
import os
import uuid
from datetime import datetime, timezone
from app.database.database import connect
from app.analytics.store import AnalyticsStore


def _finite_float(value, default=0.0):
    try:
        result = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _rate(value, views):
    denominator = _finite_float(views)
    return _finite_float(value) / denominator if denominator > 0 else 0.0


def _nearest_retention(rows, target):
    valid = []
    for row in rows:
        value = row.get("relative_retention_performance")
        if value is None:
            continue
        try:
            ratio, performance = float(row["elapsed_ratio"]), float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(ratio) and math.isfinite(performance):
            valid.append((abs(ratio - target), performance))
    return min(valid, default=(0.0, 0.0), key=lambda item: item[0])[1] if valid else 0.0


def _normalized_performance_signal(row):
    """Compare creative cohorts on quality signals, not raw view volume."""
    views = max(0.0, _finite_float(row.get("views")))
    engaged_ratio = min(1.0, max(0.0, _rate(row.get("engaged_views"), views)))
    avg_pct = min(2.0, max(0.0, _finite_float(row.get("avg_view_percentage") ) / 100.0))
    ctr = min(1.0, max(0.0, _finite_float(row.get("impression_ctr"))))
    retention = []
    for field in ("retention_10", "retention_25", "retention_50", "retention_75", "retention_90"):
        if row.get(field) is None:
            continue
        value = _finite_float(row.get(field))
        if value > 0:
            retention.append(min(1.0, value))
    retention_signal = sum(retention) / len(retention) if retention else 0.0
    return (
        1.0
        + 20.0 * min(1.0, max(0.0, _finite_float(row.get("like_rate"))))
        + 30.0 * min(1.0, max(0.0, _finite_float(row.get("comment_rate"))))
        + 40.0 * min(1.0, max(0.0, _finite_float(row.get("share_rate"))))
        + 2.0 * ctr
        + 0.75 * avg_pct
        + engaged_ratio
        + 3.0 * retention_signal
    )


class FeedbackEngine:
    """Deterministic performance analysis with independent reach, retention and engagement signals."""
    def __init__(self, min_samples=3):
        self.min_samples = max(1, int(min_samples))
        self.store = AnalyticsStore()
        self.min_confidence = min(
            1.0, max(0.0, _finite_float(os.getenv("FEEDBACK_MIN_CONFIDENCE", "0.25"), 0.25))
        )

    def rebuild_content_performance(self, channel_id=None):
        params = []
        where = ""
        if channel_id:
            where = " AND a.channel_id=?"
            params.append(channel_id)
        with connect() as conn:
            rows = conn.execute(f"""SELECT p.content_item_id, p.external_id, a.channel_id,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.views') AS REAL),0)) views,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.likes') AS REAL),0)) likes,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.comments') AS REAL),0)) comments,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.shares') AS REAL),0)) shares,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.engagedViews') AS REAL),0)) engaged_views,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.estimatedMinutesWatched') AS REAL),0)) watch_minutes,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.subscribersGained') AS REAL),0)) subscribers_gained,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.subscribersLost') AS REAL),0)) subscribers_lost,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.impressions') AS REAL),0)) impressions,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.views') AS REAL),0) *
                        COALESCE(CAST(json_extract(a.metrics_json,'$.averageViewDuration') AS REAL),0)) /
                        NULLIF(SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.views') AS REAL),0)),0) avg_view_duration,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.views') AS REAL),0) *
                        COALESCE(CAST(json_extract(a.metrics_json,'$.averageViewPercentage') AS REAL),0)) /
                        NULLIF(SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.views') AS REAL),0)),0) avg_view_percentage,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.impressions') AS REAL),0) *
                        COALESCE(CAST(json_extract(a.metrics_json,'$.impressionClickThroughRate') AS REAL),0)) /
                        NULLIF(SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.impressions') AS REAL),0)),0) impression_ctr,
                    COUNT(DISTINCT a.day) days_observed, MAX(a.day) last_day
                FROM publications p JOIN youtube_analytics_daily a ON a.video_id=p.external_id
                WHERE p.platform='youtube' AND p.status='published' {where}
                GROUP BY p.content_item_id,p.external_id,a.channel_id""", params).fetchall()
            now = datetime.now(timezone.utc).isoformat()
            detail_tables = {r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            for row in rows:
                d = dict(row)
                views = d["views"] or 0
                lr, cr, sr = _rate(d["likes"], views), _rate(d["comments"], views), _rate(d["shares"], views)
                retention_rows, discovery = [], []
                if "youtube_analytics_retention" in detail_tables:
                    retention_rows = [dict(x) for x in conn.execute(
                        "SELECT * FROM youtube_analytics_retention WHERE channel_id=? AND video_id=?",
                        (d["channel_id"], d["external_id"])).fetchall()]
                if "youtube_analytics_discovery" in detail_tables:
                    discovery = [dict(x) for x in conn.execute(
                        "SELECT * FROM youtube_analytics_discovery WHERE channel_id=? AND video_id=? ORDER BY views DESC",
                        (d["channel_id"], d["external_id"])).fetchall()]
                ret10, ret25, ret50, ret75, ret90 = (
                    _nearest_retention(retention_rows, point) for point in (.10, .25, .50, .75, .90)
                )
                ctr = _finite_float(d["impression_ctr"])
                avg_pct = _finite_float(d["avg_view_percentage"])
                engaged_ratio = min(1.0, max(0.0, _rate(d["engaged_views"], views)))
                # Composite is a ranking aid, not a prediction of YouTube distribution.
                score = (max(0, views) ** .5) * (
                    1 + 20*lr + 30*cr + 40*sr + 2*ctr
                    + .75*min(2.0, max(0.0, avg_pct/100.0)) + 1.0*engaged_ratio
                    + .75*ret10 + .75*ret25 + 1.25*ret50 + .75*ret75 + .75*ret90
                )
                confidence = min(1.0, (d["days_observed"] or 0)/3.0)
                if not retention_rows:
                    confidence *= .85
                segments = []
                if "youtube_analytics_segments" in detail_tables:
                    segments = [dict(x) for x in conn.execute(
                        "SELECT * FROM youtube_analytics_segments WHERE channel_id=? AND video_id=? ORDER BY segment_type,segment_value",
                        (d["channel_id"], d["external_id"])).fetchall()]
                    for segment in segments:
                        segment["metrics"] = json.loads(segment.pop("metrics_json") or "{}")
                analysis = {
                    "reach": {"views": views, "impressions": d["impressions"] or 0, "impression_ctr": ctr},
                    "watch": {"minutes": d["watch_minutes"] or 0, "average_view_duration": d["avg_view_duration"] or 0,
                              "average_view_percentage": avg_pct, "engaged_view_ratio_proxy": engaged_ratio,
                              "retention_at_10_percent": ret10, "retention_at_25_percent": ret25,
                              "retention_at_50_percent": ret50, "retention_at_75_percent": ret75,
                              "retention_at_90_percent": ret90, "retention_points": len(retention_rows)},
                    "engagement": {"likes": d["likes"], "comments": d["comments"], "shares": d["shares"],
                                   "like_rate": lr, "comment_rate": cr, "share_rate": sr,
                                   "subscribers_gained": d["subscribers_gained"], "subscribers_lost": d["subscribers_lost"]},
                    "discovery": discovery, "audience_segments": segments,
                    "retention_curve": [{
                        "elapsed_ratio": point["elapsed_ratio"],
                        "audience_watch_ratio": point.get("audience_watch_ratio"),
                        "relative_retention_performance": point.get("relative_retention_performance"),
                        "started_watching": point.get("started_watching"),
                        "stopped_watching": point.get("stopped_watching"),
                        "segment_impressions": point.get("segment_impressions"),
                    } for point in sorted(retention_rows, key=lambda x: x["elapsed_ratio"])],
                    "score_note": "Composite ranking aid; compare within format and traffic-source cohorts, not a platform ranking prediction."
                }
                conn.execute("""INSERT INTO content_performance
                    (content_id,video_id,channel_id,views,likes,comments,shares,engaged_views,watch_minutes,
                     subscribers_gained,subscribers_lost,like_rate,comment_rate,share_rate,engagement_score,
                     confidence,days_observed,impressions,impression_ctr,avg_view_duration,avg_view_percentage,
                     retention_10,retention_25,retention_50,retention_75,retention_90,
                     analysis_json,last_day,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(content_id) DO UPDATE SET
                    video_id=excluded.video_id,channel_id=excluded.channel_id,views=excluded.views,
                    likes=excluded.likes,comments=excluded.comments,shares=excluded.shares,
                    engaged_views=excluded.engaged_views,watch_minutes=excluded.watch_minutes,
                    subscribers_gained=excluded.subscribers_gained,subscribers_lost=excluded.subscribers_lost,
                    like_rate=excluded.like_rate,comment_rate=excluded.comment_rate,share_rate=excluded.share_rate,
                    engagement_score=excluded.engagement_score,confidence=excluded.confidence,
                    days_observed=excluded.days_observed,impressions=excluded.impressions,
                    impression_ctr=excluded.impression_ctr,avg_view_duration=excluded.avg_view_duration,
                    avg_view_percentage=excluded.avg_view_percentage,retention_10=excluded.retention_10,
                    retention_25=excluded.retention_25,retention_50=excluded.retention_50,
                    retention_75=excluded.retention_75,retention_90=excluded.retention_90,
                    analysis_json=excluded.analysis_json,
                    last_day=excluded.last_day,updated_at=excluded.updated_at""",
                    (d["content_item_id"],d["external_id"],d["channel_id"],views,d["likes"],d["comments"],d["shares"],
                     d["engaged_views"],d["watch_minutes"],d["subscribers_gained"],d["subscribers_lost"],
                     lr,cr,sr,score,confidence,d["days_observed"],d["impressions"] or 0,ctr,
                     d["avg_view_duration"] or 0,avg_pct,ret10,ret25,ret50,ret75,ret90,
                     json.dumps(analysis,sort_keys=True),d["last_day"],now))
            return len(rows)

    def rebuild_strategy_metrics(self):
        with connect() as conn:
            rows = conn.execute("""SELECT cp.*,c.type,c.metadata_json,e.series_title,e.medium
                FROM content_performance cp JOIN content_items c ON c.id=cp.content_id
                LEFT JOIN release_events e ON e.id=c.source_event_id""").fetchall()
            buckets = {}
            for row in rows:
                d = dict(row)
                meta = json.loads(d.get("metadata_json") or "{}")
                music_meta = meta.get("music") if isinstance(meta.get("music"), dict) else {}
                inferred_medium = d.get("medium") or meta.get("medium") or (
                    "music" if d["type"] == "music_longform" else
                    "original" if d["type"] == "animated_comedy_short" else "unknown"
                )
                inferred_series = (
                    d.get("series_title") or meta.get("series_title") or
                    meta.get("series") or music_meta.get("anime") or "unknown"
                )
                keys = [
                    ("format", d["type"]),
                    ("medium", inferred_medium),
                    ("series", inferred_series),
                ]
                episode = meta.get("episode") if isinstance(meta.get("episode"), dict) else {}
                scene_characters, scene_themes, scene_tropes = [], [], []
                scene_factions, scene_abilities, scene_actions, scene_backgrounds = [], [], [], []
                faction_map = {
                    "ruin": "undead", "morrow": "undead", "vex": "undead",
                    "radiant champion": "holy_order", "grand inquisitor": "holy_order",
                    "saint aurelia": "holy_order", "holy knight": "holy_order",
                    "princess": "royalty",
                }
                scenes = episode.get("scenes") if isinstance(episode.get("scenes"), list) else []
                episode_characters = episode.get("characters") if isinstance(episode.get("characters"), list) else []
                for scene in scenes:
                    if not isinstance(scene, dict):
                        continue
                    animation = scene.get("animation") if isinstance(scene.get("animation"), dict) else {}
                    scene_characters.extend(scene.get("characters") if isinstance(scene.get("characters"), list) else [])
                    scene_characters.extend(animation.get("characters") if isinstance(animation.get("characters"), list) else [])
                    scene_themes.extend(scene.get("themes") if isinstance(scene.get("themes"), list) else [])
                    scene_tropes.extend(scene.get("tropes") if isinstance(scene.get("tropes"), list) else [])
                    scene_themes.extend([scene.get("theme")] if scene.get("theme") else [])
                    scene_tropes.extend([scene.get("trope")] if scene.get("trope") else [])
                    scene_backgrounds.extend([animation.get("background") or scene.get("background")] if (animation.get("background") or scene.get("background")) else [])
                    for character in animation.get("characters", []) if isinstance(animation.get("characters"), list) else []:
                        if isinstance(character, dict):
                            name = str(character.get("name") or "").strip()
                            if name:
                                faction = character.get("faction") or faction_map.get(name.casefold())
                                if faction:
                                    scene_factions.append(faction)
                                if character.get("ability"):
                                    scene_abilities.append(character["ability"])
                                if character.get("action"):
                                    scene_actions.append(character["action"])
                    effects = animation.get("faction_effects") or scene.get("effects") or []
                    if isinstance(effects, list):
                        for effect in effects:
                            if isinstance(effect, dict):
                                feature = effect.get("ability") or effect.get("name") or effect.get("type")
                            else:
                                feature = effect
                            if feature:
                                scene_abilities.append(feature)
                scene_characters.extend(episode_characters)
                feature_groups = [
                    ("hook_type", meta.get("script_hook_type") or episode.get("hook_type")),
                    ("title_pattern", meta.get("script_title_pattern")),
                    ("angle", meta.get("script_angle") or episode.get("angle")),
                    ("character", meta.get("character") or music_meta.get("character") or episode.get("lead_character") or scene_characters),
                    ("theme", meta.get("theme") or episode.get("theme") or music_meta.get("emotional_state") or music_meta.get("aesthetic") or scene_themes),
                    ("trope", meta.get("trope") or episode.get("trope") or scene_tropes),
                    ("story_arc", meta.get("story_arc") or episode.get("story_arc")),
                    ("faction", scene_factions),
                    ("ability", scene_abilities),
                    ("animation_action", scene_actions),
                    ("background", scene_backgrounds),
                ]
                for kind, feature in feature_groups:
                    values = feature if isinstance(feature, list) else [feature]
                    for value in values[:6]:
                        if isinstance(value, dict):
                            value = value.get("name") or value.get("label") or value.get("value")
                        if value:
                            keys.append((kind, f"{d['type']}|{str(value).strip()}"))
                production_meta = meta.get("production") if isinstance(meta.get("production"), dict) else {}
                duration = production_meta.get("duration_seconds") or meta.get("estimated_seconds")
                if duration is not None:
                    seconds = _finite_float(duration, -1.0)
                    if seconds > 0:
                        bucket = "0-30s" if seconds <= 30 else "31-60s" if seconds <= 60 else "61-180s" if seconds <= 180 else "180s+"
                        keys.append(("duration", f"{d['type']}|{bucket}"))
                keys = list(dict.fromkeys(keys))
                for kind, label in keys:
                    key = f"{kind}:{label}"
                    bucket = buckets.setdefault((kind,key), {
                        "label":label,"n":0,"views":0,"eng":0,"lr":0,"cr":0,"sr":0,
                        "ctr":0,"view_pct":0,"ret10":0,"ret25":0,"ret50":0,"ret75":0,"ret90":0,"confidence":0,
                    })
                    bucket["n"] += 1
                    bucket["views"] += d["views"]
                    bucket["confidence"] += _finite_float(d.get("confidence"))
                    bucket["eng"] += _normalized_performance_signal(d)
                    for field, column in [("lr","like_rate"),("cr","comment_rate"),("sr","share_rate"),
                                          ("ctr","impression_ctr"),("view_pct","avg_view_percentage"),
                                          ("ret10","retention_10"),("ret25","retention_25"),
                                          ("ret50","retention_50"),("ret75","retention_75"),
                                          ("ret90","retention_90")]:
                        bucket[field] += d[column]
            now = datetime.now(timezone.utc).isoformat()
            for (kind,key), bucket in buckets.items():
                n = bucket["n"]
                conn.execute("""INSERT INTO strategy_metrics
                    (strategy_key,strategy_type,label,sample_count,total_views,avg_views,avg_engagement,
                     avg_like_rate,avg_comment_rate,avg_share_rate,avg_impression_ctr,avg_view_percentage,
                     avg_retention_10,avg_retention_25,avg_retention_50,avg_retention_75,
                     avg_retention_90,confidence,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(strategy_key) DO UPDATE SET sample_count=excluded.sample_count,
                    total_views=excluded.total_views,avg_views=excluded.avg_views,
                    avg_engagement=excluded.avg_engagement,avg_like_rate=excluded.avg_like_rate,
                    avg_comment_rate=excluded.avg_comment_rate,avg_share_rate=excluded.avg_share_rate,
                    avg_impression_ctr=excluded.avg_impression_ctr,avg_view_percentage=excluded.avg_view_percentage,
                    avg_retention_10=excluded.avg_retention_10,avg_retention_25=excluded.avg_retention_25,
                    avg_retention_50=excluded.avg_retention_50,avg_retention_75=excluded.avg_retention_75,
                    avg_retention_90=excluded.avg_retention_90,confidence=excluded.confidence,updated_at=excluded.updated_at""",
                    (key,kind,bucket["label"],n,bucket["views"],bucket["views"]/n,bucket["eng"]/n,
                     bucket["lr"]/n,bucket["cr"]/n,bucket["sr"]/n,bucket["ctr"]/n,
                     bucket["view_pct"]/n,bucket["ret10"]/n,bucket["ret25"]/n,bucket["ret50"]/n,
                     bucket["ret75"]/n,bucket["ret90"]/n,bucket["confidence"]/n,now))
            return len(buckets)

    def generate_recommendations(self):
        with connect() as conn:
            rows = conn.execute("SELECT * FROM strategy_metrics WHERE sample_count>=?",(self.min_samples,)).fetchall()
            if not rows:
                return 0
            now = datetime.now(timezone.utc).isoformat()
            count = 0
            for row in rows:
                baseline = conn.execute(
                    "SELECT AVG(avg_engagement) v FROM strategy_metrics WHERE sample_count>=? AND strategy_type=?",
                    (self.min_samples, row["strategy_type"])).fetchone()["v"] or 0
                relative_score = row["avg_engagement"]/(baseline or 1.0)
                confidence = max(0.0, min(1.0, float(row["confidence"] or 0)))
                score = 1.0 + (relative_score - 1.0) * confidence
                action = "maintain" if confidence < self.min_confidence else (
                    "increase_exposure" if score >= 1.15 else
                    ("reduce_exposure" if score <= .85 else "maintain")
                )
                rationale = (
                    f"{row['sample_count']} observed items; composite score {row['avg_engagement']:.3f} "
                    f"versus cohort baseline {baseline:.3f}; average impressions CTR "
                    f"{row['avg_impression_ctr']:.3f}, average view percentage {row['avg_view_percentage']:.1f}%, "
                    f"retention indices at 10/25/50/75/90%: {row['avg_retention_10']:.3f}/"
                    f"{row['avg_retention_25']:.3f}/{row['avg_retention_50']:.3f}/"
                    f"{row['avg_retention_75']:.3f}/{row['avg_retention_90']:.3f}. "
                    "Use the per-video analysis_json to isolate the weak or strong component."
                )
                conn.execute("""INSERT INTO feedback_recommendations
                    (id,strategy_type,strategy_key,label,action,rationale,score,sample_count,confidence,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(strategy_type,strategy_key) DO UPDATE SET
                    label=excluded.label,action=excluded.action,rationale=excluded.rationale,
                    score=excluded.score,sample_count=excluded.sample_count,confidence=excluded.confidence,
                    created_at=excluded.created_at""",
                    (str(uuid.uuid4()),row["strategy_type"],row["strategy_key"],row["label"],
                     action,rationale,score,row["sample_count"],confidence,now))
                count += 1
            return count

    def report(self, channel_id=None, limit=100, offset=0):
        limit = max(1, min(1000, int(limit)))
        offset = max(0, int(offset))
        with connect() as conn:
            channel_filter = """(? IS NULL OR
                CASE WHEN json_valid(p.metadata_json) THEN json_extract(p.metadata_json,'$.channel_id') END IS NULL
                OR CASE WHEN json_valid(p.metadata_json) THEN json_extract(p.metadata_json,'$.channel_id') END=?)"""
            total_videos = conn.execute(
                f"""SELECT COUNT(DISTINCT p.external_id) FROM publications p
                WHERE p.platform='youtube' AND p.status IN ('published','complete','completed')
                  AND p.external_id IS NOT NULL AND {channel_filter}""",
                (channel_id, channel_id),
            ).fetchone()[0]
            rows = conn.execute(f"""SELECT cp.*,c.id AS item_content_id,
                p.external_id AS published_video_id,p.published_at AS publication_published_at,
                c.title,c.type,c.metadata_json
                FROM publications p JOIN content_items c ON c.id=p.content_item_id
                LEFT JOIN content_performance cp ON cp.content_id=c.id
                  AND (? IS NULL OR cp.channel_id=?)
                WHERE p.platform='youtube' AND p.status IN ('published','complete','completed')
                  AND p.external_id IS NOT NULL AND {channel_filter}
                ORDER BY COALESCE(cp.views,0) DESC, COALESCE(cp.last_day,p.published_at) DESC
                LIMIT ? OFFSET ?""",
                (channel_id, channel_id, channel_id, channel_id, limit, offset)).fetchall()
            strategies = conn.execute("""SELECT * FROM strategy_metrics
                WHERE sample_count>=? ORDER BY avg_engagement DESC""",
                (self.min_samples,)).fetchall()
        videos = []
        for row in rows:
            item = dict(row)
            item["content_id"] = item.get("content_id") or item.get("item_content_id")
            item["video_id"] = item.get("video_id") or item.get("published_video_id")
            for metric in (
                "views", "likes", "comments", "shares", "engaged_views",
                "watch_minutes", "avg_view_duration", "avg_view_percentage",
                "like_rate", "comment_rate", "share_rate", "engagement_score",
                "subscribers_gained", "subscribers_lost", "days_observed",
                "impressions", "impression_ctr",
                "retention_10", "retention_25", "retention_50", "retention_75",
                "retention_90", "confidence", "duration_seconds",
            ):
                item[metric] = float(item.get(metric) or 0)
            detail = json.loads(item.get("analysis_json") or "{}")
            meta = json.loads(item.get("metadata_json") or "{}")
            episode = meta.get("episode") if isinstance(meta.get("episode"), dict) else {}
            music_meta = meta.get("music") if isinstance(meta.get("music"), dict) else {}
            characters, themes, tropes, factions, abilities, actions, backgrounds = set(), set(), set(), set(), set(), set(), set()
            faction_map = {
                "ruin": "undead", "morrow": "undead", "vex": "undead",
                "radiant champion": "holy_order", "grand inquisitor": "holy_order",
                "saint aurelia": "holy_order", "holy knight": "holy_order",
                "princess": "royalty",
            }
            report_scenes = episode.get("scenes") if isinstance(episode.get("scenes"), list) else []
            for scene in report_scenes:
                if not isinstance(scene, dict):
                    continue
                animation = scene.get("animation") if isinstance(scene.get("animation"), dict) else {}
                scene_characters = []
                for source_characters in (scene.get("characters"), animation.get("characters")):
                    if isinstance(source_characters, list):
                        scene_characters.extend(source_characters)
                for character in scene_characters:
                    if isinstance(character, dict):
                        name = str(character.get("name") or "").strip()
                        faction = character.get("faction")
                        ability = character.get("ability")
                        action = character.get("action")
                    else:
                        name = str(character or "").strip()
                        faction = ability = action = None
                    if not name:
                        continue
                    characters.add(name)
                    faction = faction or faction_map.get(name.casefold())
                    if faction:
                        factions.add(str(faction))
                    if ability:
                        abilities.add(str(ability))
                    if action:
                        actions.add(str(action))
                if scene.get("theme"):
                    themes.add(str(scene["theme"]))
                scene_theme_values = scene.get("themes") or []
                if isinstance(scene_theme_values, str):
                    scene_theme_values = [scene_theme_values]
                for value in scene_theme_values:
                    if value:
                        themes.add(str(value))
                scene_trope_values = scene.get("tropes") or []
                if isinstance(scene_trope_values, str):
                    scene_trope_values = [scene_trope_values]
                if scene.get("trope"):
                    scene_trope_values.append(scene["trope"])
                for value in scene_trope_values:
                    if value:
                        tropes.add(str(value))
                background = animation.get("background") or scene.get("background")
                if background:
                    backgrounds.add(str(background))
                effects = animation.get("faction_effects")
                if not isinstance(effects, list):
                    effects = []
                for effect in effects:
                    if isinstance(effect, dict):
                        ability = effect.get("ability") or effect.get("name") or effect.get("type")
                    else:
                        ability = effect
                    if ability:
                        abilities.add(str(ability))
            episode_characters = episode.get("characters") or []
            if not isinstance(episode_characters, list):
                episode_characters = [episode_characters]
            for value in episode_characters:
                name = value.get("name") if isinstance(value, dict) else value
                if name:
                    characters.add(str(name))
            episode_themes = episode.get("themes") or []
            if isinstance(episode_themes, str):
                episode_themes = [episode_themes]
            if episode.get("theme"):
                episode_themes.append(episode["theme"])
            for value in episode_themes:
                if value:
                    themes.add(str(value))
            episode_tropes = episode.get("tropes") or []
            if isinstance(episode_tropes, str):
                episode_tropes = [episode_tropes]
            if episode.get("trope"):
                episode_tropes.append(episode["trope"])
            tropes.update(str(value) for value in episode_tropes if value)
            meta_character_values = meta.get("character")
            if not isinstance(meta_character_values, list):
                meta_character_values = [meta_character_values]
            for value in meta_character_values:
                if value:
                    characters.add(str(value))
            if music_meta.get("character"):
                characters.add(str(music_meta["character"]))
            meta_theme_values = meta.get("theme")
            if not isinstance(meta_theme_values, list):
                meta_theme_values = [meta_theme_values]
            for value in meta_theme_values:
                if value:
                    themes.add(str(value))
            daily_activity = self.store.daily_rows_for_video(channel_id, item["video_id"])
            reporting_segments = self.store.reporting_segment_summary(
                channel_id, item["video_id"], limit_per_type=5,
            )
            videos.append({
                "content_id": item["content_id"], "video_id": item["video_id"],
                "title": item["title"], "format": item["type"],
                "published_at": item.get("publication_published_at"),
                "series": meta.get("series") or meta.get("series_title") or item.get("series_title") or music_meta.get("anime"),
                "medium": meta.get("medium") or item.get("medium") or ("music" if item["type"] == "music_longform" else "original" if item["type"] == "animated_comedy_short" else "unknown"),
                "episode_number": meta.get("episode_number"),
                "characters": sorted(characters), "themes": sorted(themes), "tropes": sorted(tropes),
                "factions": sorted(factions), "abilities": sorted(abilities),
                "animation_actions": sorted(actions), "backgrounds": sorted(backgrounds),
                "trope": meta.get("trope") or episode.get("trope") or (sorted(tropes)[0] if tropes else None),
                "story_arc": meta.get("story_arc") or episode.get("story_arc"),
                "hook_type": meta.get("script_hook_type"), "title_pattern": meta.get("script_title_pattern"),
                "script_angle": meta.get("script_angle"),
                "views": item["views"],
                "watch_minutes": item["watch_minutes"], "average_view_duration": item["avg_view_duration"],
                "average_view_percentage": item["avg_view_percentage"],
                "engaged_view_ratio_proxy": _rate(item["engaged_views"], item["views"]),
                "impressions": item["impressions"],
                "impression_ctr": item["impression_ctr"] if item["impressions"] else None,
                "impression_ctr_percent": (item["impression_ctr"] * 100) if item["impressions"] else None,
                "like_rate": item["like_rate"], "comment_rate": item["comment_rate"],
                "share_rate": item["share_rate"], "subscribers_gained": item["subscribers_gained"],
                "subscribers_lost": item["subscribers_lost"],
                "retention": {str(point): item[f"retention_{point}"] for point in (10,25,50,75,90)},
                "daily_activity": daily_activity,
                "reporting_segments": reporting_segments,
                "analysis": detail,
            })
        insights = []
        with_retention = [v for v in videos if v["analysis"].get("watch",{}).get("retention_points",0)]
        if videos:
            insights.append(f"Highest-viewed video: {videos[0]['title']} ({videos[0]['views']:.0f} views).")
        if with_retention:
            weakest_hook = min(with_retention, key=lambda v:v["retention"]["10"])
            weakest_mid = min(with_retention, key=lambda v:v["retention"]["50"])
            weakest_end = min(with_retention, key=lambda v:v["retention"]["90"])
            insights.append(f"Weakest opening relative-retention index: {weakest_hook['title']} ({weakest_hook['retention']['10']:.3f} at 10%).")
            insights.append(f"Weakest midpoint relative-retention index: {weakest_mid['title']} ({weakest_mid['retention']['50']:.3f} at 50%).")
            insights.append(f"Weakest ending relative-retention index: {weakest_end['title']} ({weakest_end['retention']['90']:.3f} at 90%).")
            view_median = sorted(v["views"] for v in videos)[len(videos)//2]
            ret_median = sorted(v["retention"]["50"] for v in with_retention)[len(with_retention)//2]
            mismatch = [v for v in with_retention if v["views"] >= view_median and v["retention"]["50"] < ret_median]
            if mismatch:
                insights.append(f"Packaging/distribution is getting views but the midpoint retention is below the channel median on {mismatch[0]['title']}; align the opening promise with the actual story.")
            underexposed = [v for v in with_retention if v["views"] < view_median and v["retention"]["50"] >= ret_median]
            if underexposed:
                insights.append(f"{underexposed[0]['title']} retains better than the median but has fewer views; test topic selection and title framing before changing its story structure.")
        else:
            insights.append("No per-video retention curves are available yet; the collector must run and YouTube must have enough data to return them.")
        ctr_coverage = sum(1 for v in videos if v["impressions"] and v["impression_ctr"] is not None)
        longform_ctr = [v for v in videos if "short" not in str(v["format"]).lower()
                        and v["impressions"] > 0 and v["impression_ctr"] is not None]
        if len(longform_ctr) >= 3:
            median_ctr = sorted(v["impression_ctr"] for v in longform_ctr)[len(longform_ctr)//2]
            median_impressions = sorted(v["impressions"] for v in longform_ctr)[len(longform_ctr)//2]
            weak_packaging = [v for v in longform_ctr if v["impressions"] >= median_impressions
                              and v["impression_ctr"] < median_ctr]
            if weak_packaging:
                insights.append(f"{weak_packaging[0]['title']} has above-median thumbnail impressions but below-median CTR; test its title/cover promise before changing the track.")
            strong_packaging = [v for v in longform_ctr if v["impression_ctr"] >= median_ctr
                                and v["retention"]["50"] and v["retention"]["50"] < .9]
            if strong_packaging:
                insights.append(f"{strong_packaging[0]['title']} earns clicks but has weaker midpoint relative retention; align the opening section with the title/cover promise.")
        elif ctr_coverage:
            insights.append("Thumbnail CTR data exists, but there are too few long-form videos for a reliable packaging comparison.")
        else:
            insights.append("Thumbnail CTR is not available yet; confirm the YouTube Reporting API reach job is active and allow its daily report to arrive.")
        insights.append("Thumbnail CTR measures eligible thumbnail impressions, not Shorts-feed swipe behaviour. Engaged-view ratio is only a proxy for Shorts opening performance, not the exact Studio 'chose to view' / swipe-away metric.")
        next_offset = offset + len(videos) if offset + len(videos) < total_videos else None
        return {
            "video_count": len(videos), "total_videos": int(total_videos),
            "limit": limit, "offset": offset, "next_offset": next_offset,
            "videos": videos, "insights": insights,
            "metric_coverage": {
                "retention_curve_videos": len(with_retention),
                "impression_ctr_videos": ctr_coverage,
                "videos_with_watch_percentage": sum(1 for v in videos if v["average_view_percentage"]),
                "videos_with_daily_activity": sum(1 for v in videos if v["daily_activity"]),
                "videos_with_discovery_sources": sum(1 for v in videos if v["analysis"].get("discovery")),
                "videos_with_audience_segments": sum(1 for v in videos if v["analysis"].get("audience_segments")),
                "videos_with_traffic_sources": sum(1 for v in videos if v["reporting_segments"].get("traffic_source")),
                "videos_with_playback_locations": sum(1 for v in videos if v["reporting_segments"].get("playback_location")),
                "videos_with_device_os": sum(1 for v in videos if v["reporting_segments"].get("device_os")),
                "videos_with_cards": sum(1 for v in videos if v["reporting_segments"].get("card")),
                "videos_with_end_screens": sum(1 for v in videos if v["reporting_segments"].get("end_screen")),
                "videos_with_demographics": sum(1 for v in videos if v["reporting_segments"].get("demographics")),
                "videos_with_sharing_service": sum(1 for v in videos if v["reporting_segments"].get("sharing_service")),
                "videos_with_subtitles": sum(1 for v in videos if v["reporting_segments"].get("subtitle")),
                "videos_with_annotations": sum(1 for v in videos if v["reporting_segments"].get("annotation")),
                "videos_with_playlist_activity": sum(1 for v in videos if v["reporting_segments"].get("playlist_activity")),
            },
            "strategy_cohorts": [dict(row) for row in strategies],
        }

    def guidance_for(self, *, content_type=None, medium=None, series=None):
        keys = []
        if content_type:
            keys.append("format:" + str(content_type))
        if medium:
            keys.append("medium:" + str(medium))
        if series:
            keys.append("series:" + str(series))
        directives = []
        with connect() as conn:
            rows = []
            if keys:
                rows = conn.execute(
                    "SELECT * FROM strategy_metrics WHERE strategy_key IN (" + ",".join("?" for _ in keys) + ")",
                    keys).fetchall()
            for row in rows:
                if row["sample_count"] < self.min_samples:
                    continue
                basis = f"{row['strategy_key']} (n={row['sample_count']})"
                if row["avg_retention_10"] and row["avg_retention_10"] < .90:
                    directives.append(f"Strengthen the first beat and show the conflict immediately; this cohort's 10% relative-retention index is {row['avg_retention_10']:.2f} ({basis}).")
                if row["avg_retention_50"] and row["avg_retention_50"] < .90:
                    directives.append(f"Introduce a meaningful reveal, reversal or action before the midpoint; its 50% relative-retention index is {row['avg_retention_50']:.2f} ({basis}).")
                if row["avg_retention_90"] and row["avg_retention_90"] < .90:
                    directives.append(f"Pay off the central promise before the final beat and remove repeated outro material; its 90% relative-retention index is {row['avg_retention_90']:.2f} ({basis}).")
                if "short" in str(content_type or "").lower() and row["avg_view_percentage"] and row["avg_view_percentage"] < 65:
                    directives.append(f"Compress exposition and pauses; average viewed percentage is {row['avg_view_percentage']:.1f}% ({basis}).")
                if row["avg_share_rate"] < .003:
                    directives.append(f"Build a more memorable twist, line or visual payoff that viewers may want to share ({basis}).")
                if (content_type and "short" not in str(content_type).lower()
                        and row["strategy_type"] == "format" and row["avg_impression_ctr"]):
                    baseline = conn.execute(
                        """SELECT COUNT(DISTINCT cp.content_id) n,
                           SUM(cp.impression_ctr*cp.impressions)/NULLIF(SUM(cp.impressions),0) ctr
                           FROM content_performance cp JOIN content_items ci ON ci.id=cp.content_id
                           WHERE cp.impressions>0 AND cp.impression_ctr>0
                           AND ci.type NOT LIKE '%short%'""",
                    ).fetchone()
                    if baseline["n"] >= self.min_samples and baseline["ctr"] and row["avg_impression_ctr"] < baseline["ctr"] * .90:
                        directives.append(
                            f"Test a clearer long-form title and a simpler, higher-contrast cover; "
                            f"this format's thumbnail CTR is {row['avg_impression_ctr']:.3f} versus "
                            f"{baseline['ctr']:.3f} channel long-form average ({basis})."
                        )
            # Test the best-performing hook, title and angle patterns within the
            # same format, but preserve exploration rather than cloning winners.
            for strategy_type in ("hook_type", "title_pattern", "angle", "duration", "character", "theme", "trope", "story_arc", "faction", "ability", "animation_action", "background"):
                if content_type:
                    candidates = conn.execute(
                        """SELECT * FROM strategy_metrics WHERE strategy_type=? AND sample_count>=?
                           AND confidence>=? AND label LIKE ? ORDER BY avg_engagement DESC LIMIT 5""",
                        (strategy_type, self.min_samples, self.min_confidence, str(content_type) + "|%")).fetchall()
                else:
                    candidates = conn.execute(
                        "SELECT * FROM strategy_metrics WHERE strategy_type=? AND sample_count>=? AND confidence>=? ORDER BY avg_engagement DESC LIMIT 5",
                        (strategy_type, self.min_samples, self.min_confidence)).fetchall()
                if len(candidates) >= 2:
                    baseline = sum(float(item["avg_engagement"]) for item in candidates) / len(candidates)
                    winner = candidates[0]
                    if baseline and float(winner["avg_engagement"]) >= baseline * 1.05:
                        feature = str(winner["label"]).split("|", 1)[-1]
                        directives.append(
                            f"Test the better-performing {strategy_type.replace('_',' ')} pattern '{feature}' as one variant; "
                            f"it leads its comparison cohort by at least 5% (n={winner['sample_count']}). Do not reuse wording verbatim."
                        )
        return list(dict.fromkeys(directives))[:8]

    def run(self, channel_id=None):
        content_rows = self.rebuild_content_performance(channel_id)
        strategies = self.rebuild_strategy_metrics()
        recommendations = self.generate_recommendations()
        return {
            "content_rows": content_rows, "strategies": strategies,
            "recommendations": recommendations, "report": self.report(channel_id),
        }

    def recommendations(self, limit=50):
        with connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM feedback_recommendations ORDER BY score DESC,sample_count DESC LIMIT ?",
                (int(limit),)).fetchall()]
