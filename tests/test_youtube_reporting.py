import json
import pytest
from app.analytics.reporting import aggregate_activity_rows, normalize_reach_rows, normalize_reporting_segments, REPORT_TYPES
from app.analytics.store import AnalyticsStore
from app.database.database import connect, initialize


def test_reporting_activity_rows_aggregate_country_and_subscription_dimensions():
    rows = [
        {"date":"2026-12-10","channel_id":"chan","video_id":"vid","views":"100","engaged_views":"80",
         "likes":"10","comments":"2","shares":"1","watch_time_minutes":"40",
         "average_view_duration_seconds":"24","average_view_duration_percentage":"60",
         "subscribers_gained":"2","subscribers_lost":"0"},
        {"date":"2026-12-10","channel_id":"chan","video_id":"vid","views":"300","engaged_views":"250",
         "likes":"30","comments":"6","shares":"3","watch_time_minutes":"180",
         "average_view_duration_seconds":"36","average_view_duration_percentage":"75",
         "subscribers_gained":"4","subscribers_lost":"1"},
    ]
    result = aggregate_activity_rows(rows, "chan")
    assert len(result) == 1
    item = result[0]
    assert item["views"] == 400
    assert item["engagedViews"] == 330
    assert item["averageViewDuration"] == 33
    assert item["averageViewPercentage"] == 71.25
    assert item["estimatedMinutesWatched"] == 220
    assert item["subscribersGained"] == 6


def test_reporting_reach_rows_map_thumbnail_ctr_fields():
    result = normalize_reach_rows([{
        "date":"2026-12-10","channel_id":"chan","video_id":"vid",
        "video_thumbnail_impressions":"5000","video_thumbnail_impressions_ctr":"0.045",
    }], "chan")
    assert result == [{
        "day":"2026-12-10","video":"vid","impressions":5000.0,
        "impressionClickThroughRate":0.045,
    }]


def test_daily_metrics_merge_reach_data_and_report_imports_are_idempotent(tmp_path, monkeypatch):
    from app.database import database
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "analytics.sqlite3")
    initialize()
    store = AnalyticsStore()
    store.upsert_rows("chan", [{"day":"2026-12-10","video":"vid","views":400,"engagedViews":330}])
    store.upsert_rows("chan", [{"day":"2026-12-10","video":"vid","impressions":5000,"impressionClickThroughRate":0.045}])
    with connect() as conn:
        row = conn.execute("SELECT metrics_json FROM youtube_analytics_daily WHERE channel_id='chan' AND video_id='vid'").fetchone()
    metrics = json.loads(row["metrics_json"])
    assert metrics["views"] == 400
    assert metrics["impressions"] == 5000
    assert metrics["impressionClickThroughRate"] == 0.045
    assert not store.report_imported("report-1")
    store.record_report_import("report-1", "channel_reach_basic_a1", 1)
    assert store.report_imported("report-1")


def test_reporting_reach_ctr_percent_is_normalized_to_fraction():
    result = normalize_reach_rows([{
        "date":"2026-12-10","channel_id":"chan","video_id":"vid",
        "video_thumbnail_impressions":"5000","video_thumbnail_impressions_ctr":"4.5",
    }], "chan")
    assert result[0]["impressionClickThroughRate"] == 0.045


def test_activity_aggregation_preserves_playlist_card_and_annotation_metrics():
    rows = [{
        "date":"2026-12-10","channel_id":"chan","video_id":"vid","views":"100",
        "dislikes":"2","videos_added_to_playlists":"8","videos_removed_from_playlists":"3","card_impressions":"200","card_clicks":"20",
        "card_teaser_impressions":"400","card_teaser_clicks":"40",
        "annotation_impressions":"100","annotation_clickable_impressions":"80",
        "annotation_clicks":"8","annotation_closes":"10",
    }]
    item = aggregate_activity_rows(rows, "chan")[0]
    assert item["dislikes"] == 2
    assert item["videosAddedToPlaylists"] == 8
    assert item["videosRemovedFromPlaylists"] == 3
    assert item["cardClickRate"] == 0.1
    assert item["cardTeaserClickRate"] == 0.1
    assert item["annotationClickThroughRate"] == 0.1
    assert item["annotationCloseRate"] == 0.1


def test_reporting_segment_rows_keep_date_and_dimension_identity(tmp_path, monkeypatch):
    from app.database import database
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "segments.sqlite3")
    initialize()
    rows = normalize_reporting_segments("channel_traffic_source_a3", [{
        "date":"2026-12-10","channel_id":"chan","video_id":"vid",
        "traffic_source_type":"5","traffic_source_detail":"dark anime music",
        "views":"40","watch_time_minutes":"20",
    }], "chan")
    assert len(rows) == 1
    assert rows[0]["segment_type"] == "traffic_source"
    dimensions = json.loads(rows[0]["segment_value"])
    assert dimensions == {"day":"2026-12-10","traffic_source_detail":"dark anime music","traffic_source_type":"5"}
    store = AnalyticsStore()
    assert store.upsert_reporting_segments("chan", rows) == 1
    saved = store.segment_breakdown("chan", "vid", "traffic_source")
    assert len(saved) == 1
    assert json.loads(saved[0]["metrics_json"])["views"] == 40


def test_reporting_jobs_include_discovery_and_conversion_facets():
    required = {
        "channel_traffic_source_a3", "channel_playback_location_a3",
        "channel_device_os_a3", "channel_cards_a1", "channel_end_screens_a2",
        "channel_demographics_a1", "channel_annotations_a2",
        "channel_subtitles_a3", "channel_sharing_service_a2",
        "playlist_basic_a2", "playlist_traffic_source_a2",
    }
    assert required <= set(REPORT_TYPES)


def test_reporting_segment_summary_uses_weighted_rates_and_durations(tmp_path, monkeypatch):
    from app.database import database
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "segment-summary.sqlite3")
    initialize()
    store = AnalyticsStore()
    traffic = normalize_reporting_segments("channel_traffic_source_a3", [
        {"date":"2026-12-10","channel_id":"chan","video_id":"vid",
         "traffic_source_type":"5","traffic_source_detail":"search",
         "views":"10","average_view_duration_seconds":"10",
         "average_view_duration_percentage":"50"},
        {"date":"2026-12-11","channel_id":"chan","video_id":"vid",
         "traffic_source_type":"5","traffic_source_detail":"search",
         "views":"30","average_view_duration_seconds":"30",
         "average_view_duration_percentage":"75"},
    ], "chan")
    reach = normalize_reporting_segments("channel_reach_combined_a1", [
        {"date":"2026-12-10","channel_id":"chan","video_id":"vid",
         "traffic_source_type":"5","device_type":"MOBILE",
         "video_thumbnail_impressions":"100","video_thumbnail_impressions_ctr":"0.1"},
        {"date":"2026-12-11","channel_id":"chan","video_id":"vid",
         "traffic_source_type":"5","device_type":"MOBILE",
         "video_thumbnail_impressions":"300","video_thumbnail_impressions_ctr":"0.2"},
    ], "chan")
    demographics = normalize_reporting_segments("channel_demographics_a1", [
        {"date":"2026-12-10","channel_id":"chan","video_id":"vid",
         "age_group":"18-24","gender":"female","views":"30","views_percentage":"30"},
        {"date":"2026-12-11","channel_id":"chan","video_id":"vid",
         "age_group":"18-24","gender":"female","views":"150","views_percentage":"50"},
        {"date":"2026-12-10","channel_id":"chan","video_id":"vid",
         "age_group":"25-34","gender":"female","views":"70","views_percentage":"70"},
        {"date":"2026-12-11","channel_id":"chan","video_id":"vid",
         "age_group":"25-34","gender":"female","views":"150","views_percentage":"50"},
    ], "chan")
    store.upsert_reporting_segments("chan", traffic + reach + demographics)
    summary = store.reporting_segment_summary("chan", "vid")
    traffic_metrics = summary["traffic_source"][0]["metrics"]
    assert traffic_metrics["views"] == 40
    assert traffic_metrics["average_view_duration_seconds"] == 25
    assert traffic_metrics["average_view_duration_percentage"] == 68.75
    reach_metrics = summary["reach_combined"][0]["metrics"]
    assert reach_metrics["video_thumbnail_impressions"] == 400
    assert reach_metrics["video_thumbnail_impressions_ctr"] == 0.175
    assert next(item for item in summary["demographics"] if item["dimensions"].get("age_group") == "18-24")["metrics"]["views_percentage"] == 45

@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    "http://youtubereporting.googleapis.com/v1/media/report",
    "https://youtubereporting.googleapis.com.evil.example/v1/media/report",
    "https://evil.example/youtubereporting.googleapis.com",
    "https://user:pass@youtubereporting.googleapis.com/v1/media/report",
])
async def test_report_download_rejects_untrusted_url_before_loading_oauth_token(url):
    from app.analytics.reporting import YouTubeReportingClient

    class OAuth:
        called = False
        async def access_token(self):
            self.called = True
            return "sensitive-token"

    oauth = OAuth()
    client = YouTubeReportingClient(oauth=oauth)
    with pytest.raises(ValueError, match="official HTTPS Reporting API host"):
        await client.download_report(url)
    assert oauth.called is False

def test_reporting_activity_ignores_non_finite_numeric_values():
    result = aggregate_activity_rows([{
        "date": "2026-12-10", "channel_id": "chan", "video_id": "vid",
        "views": "NaN", "likes": "Infinity", "watch_time_minutes": "-inf",
        "average_view_duration_seconds": "NaN",
        "average_view_duration_percentage": "Infinity",
    }], "chan")
    assert len(result) == 1
    assert result[0]["views"] == 0
    assert result[0]["likes"] == 0
    assert result[0]["estimatedMinutesWatched"] == 0
    assert result[0]["averageViewDuration"] == 0
    assert result[0]["averageViewPercentage"] == 0

def test_playlist_reporting_rows_are_persisted_and_retrievable(tmp_path, monkeypatch):
    import app.database.database as database
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "playlist-analytics.sqlite3")
    initialize()
    rows = normalize_reporting_segments("playlist_traffic_source_a2", [{
        "date": "2026-12-10", "channel_id": "chan", "playlist_id": "PL123",
        "traffic_source_type": "YT_SEARCH", "traffic_source_detail": "dark fantasy mix",
        "views": "250", "watch_time_minutes": "900",
    }], "chan")
    assert len(rows) == 1
    assert rows[0]["entity_type"] == "playlist"
    assert rows[0]["entity_id"] == "PL123"

    store = AnalyticsStore()
    assert store.upsert_reporting_segments("chan", rows) == 1
    saved = store.playlist_segment_breakdown("chan", "PL123", "playlist_traffic_source")
    assert len(saved) == 1
    assert json.loads(saved[0]["metrics_json"]) == {"views": 250.0, "watch_time_minutes": 900.0}
