from datetime import date, timedelta
import pytest
from app.analytics.youtube import YouTubeAnalyticsClient


@pytest.mark.asyncio
async def test_daily_analytics_chunks_video_filter_to_respect_report_row_limit():
    client = YouTubeAnalyticsClient(oauth=object())
    ids = [f"video-{i}" for i in range(15)]
    calls = []

    async def top_videos(channel_id, start_date=None, end_date=None):
        assert channel_id == "channel-1"
        return [{"video": item, "views": 100-i} for i, item in enumerate(ids)]

    async def report(params):
        calls.append(params)
        return [{"day": params["startDate"], "video": params["filters"].split("==", 1)[1].split(",")[0], "views": 1}]

    client.query_video_views = top_videos
    client._report = report
    end = date(2026, 12, 10)
    rows = await client.query_video_daily("channel-1", start_date=end-timedelta(days=27), end_date=end)

    assert len(calls) == 3
    assert len(rows) == 3
    assert all(call["dimensions"] == "day,video" for call in calls)
    assert all(call["maxResults"] == "200" for call in calls)
    assert all(len(call["filters"].split("==", 1)[1].split(",")) <= 6 for call in calls)
    assert all("impressions" not in call["metrics"] for call in calls)


@pytest.mark.asyncio
async def test_retention_query_is_per_video_and_uses_supported_curve_metrics():
    client = YouTubeAnalyticsClient(oauth=object())
    seen = {}

    async def report(params):
        seen.update(params)
        return [{"elapsedVideoTimeRatio": "0.5", "relativeRetentionPerformance": 0.8}]

    client._report = report
    rows = await client.query_video_retention("channel-1", "video-1")
    assert seen["ids"] == "channel==channel-1"
    assert seen["dimensions"] == "elapsedVideoTimeRatio"
    assert seen["filters"] == "video==video-1"
    assert "relativeRetentionPerformance" in seen["metrics"]
    assert rows[0]["relativeRetentionPerformance"] == 0.8
