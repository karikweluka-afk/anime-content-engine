"""YouTube Analytics API client with per-video retention and discovery reports."""
from datetime import date, timedelta
import httpx
from app.youtube.oauth import YouTubeOAuth


class YouTubeAnalyticsClient:
    URL = "https://youtubeanalytics.googleapis.com/v2/reports"

    def __init__(self, oauth=None, timeout=60):
        self.oauth = oauth or YouTubeOAuth()
        self.timeout = timeout

    async def _report(self, params):
        token = await self.oauth.access_token()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(self.URL, params=params,
                                        headers={"Authorization": f"Bearer {token}"})
        if response.status_code >= 400:
            raise RuntimeError(
                f"YouTube Analytics query failed: {response.status_code} {response.text[:1000]}"
            )
        data = response.json()
        columns = [item["name"] for item in data.get("columnHeaders", [])]
        return [dict(zip(columns, row)) for row in data.get("rows", [])]

    async def query_video_view_counts(self, video_ids):
        """Return public lifetime view counts for up to 50 video IDs."""
        ids = [str(item) for item in video_ids if item]
        if not ids:
            return []
        if len(ids) > 50:
            raise ValueError("YouTube videos.list accepts at most 50 video IDs per request")
        token = await self.oauth.access_token()
        params = {"part": "statistics", "id": ",".join(ids), "maxResults": "50"}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                "https://www.googleapis.com/youtube/v3/videos", params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code >= 400:
            raise RuntimeError(
                f"YouTube video statistics query failed: {response.status_code} {response.text[:1000]}"
            )
        return [
            {"video": item.get("id"), "views": item.get("statistics", {}).get("viewCount", "0")}
            for item in response.json().get("items", [])
        ]

    async def query_video_views(self, channel_id, start_date=None, end_date=None, video_ids=None):
        end = end_date or (date.today() - timedelta(days=1))
        start = start_date or (end - timedelta(days=89))
        params = {
            "ids": f"channel=={channel_id}", "startDate": start.isoformat(),
            "endDate": end.isoformat(), "metrics": "views", "dimensions": "video",
            "sort": "-views", "maxResults": "200",
        }
        if video_ids:
            ids = [str(item) for item in video_ids if item]
            if ids:
                params["filters"] = "video==" + ",".join(ids)
        return await self._report(params)

    async def query_video_daily(self, channel_id, start_date=None, end_date=None):
        """Daily per-video metrics, chunked to stay within the 200-row report limit."""
        end = end_date or (date.today() - timedelta(days=1))
        start = start_date or (end - timedelta(days=27))
        days = max(1, (end - start).days + 1)
        # The API's time-based report permits video as a multi-value filter;
        # when that filter contains several IDs, video can also be a dimension.
        top_videos = await self.query_video_views(channel_id, start_date=start, end_date=end)
        video_ids = [str(row.get("video")) for row in top_videos if row.get("video")][:50]
        if not video_ids:
            return []
        batch_size = max(1, min(7, 190 // days))
        params_base = {
            "ids": f"channel=={channel_id}", "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "metrics": (
                "views,engagedViews,likes,comments,shares,averageViewDuration,"
                "averageViewPercentage,estimatedMinutesWatched,subscribersGained,subscribersLost"
            ),
            "dimensions": "day,video", "maxResults": "200",
        }
        rows = []
        for offset in range(0, len(video_ids), batch_size):
            params = dict(params_base)
            params["filters"] = "video==" + ",".join(video_ids[offset:offset + batch_size])
            rows.extend(await self._report(params))
        return rows

    async def query_video_retention(self, channel_id, video_id, start_date=None, end_date=None):
        """Return the elapsed-video-time retention curve for one video."""
        end = end_date or (date.today() - timedelta(days=1))
        start = start_date or (end - timedelta(days=27))
        params = {
            "ids": f"channel=={channel_id}", "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "dimensions": "elapsedVideoTimeRatio",
            "metrics": (
                "audienceWatchRatio,relativeRetentionPerformance,startedWatching,"
                "stoppedWatching,totalSegmentImpressions"
            ),
            "filters": f"video=={video_id}", "maxResults": "200",
        }
        return await self._report(params)

    async def query_video_discovery(self, channel_id, video_id, start_date=None, end_date=None):
        """Break down a video's views and watch time by YouTube traffic source."""
        end = end_date or (date.today() - timedelta(days=1))
        start = start_date or (end - timedelta(days=27))
        params = {
            "ids": f"channel=={channel_id}", "startDate": start.isoformat(),
            "endDate": end.isoformat(), "dimensions": "insightTrafficSourceType",
            "metrics": "views,estimatedMinutesWatched",
            "filters": f"video=={video_id}", "maxResults": "50",
        }
        return await self._report(params)


    async def query_video_audience(self, channel_id, video_id, start_date=None, end_date=None):
        """Split video performance between subscribed and unsubscribed viewers."""
        end = end_date or (date.today() - timedelta(days=1))
        start = start_date or (end - timedelta(days=27))
        return await self._report({
            "ids": f"channel=={channel_id}", "startDate": start.isoformat(),
            "endDate": end.isoformat(), "dimensions": "subscribedStatus",
            "metrics": "engagedViews,views,likes,shares,estimatedMinutesWatched,averageViewDuration,averageViewPercentage",
            "filters": f"video=={video_id}", "maxResults": "10",
        })

    async def query_video_geography(self, channel_id, video_id, start_date=None, end_date=None):
        """Return country-level aggregate views and watch time for one video."""
        end = end_date or (date.today() - timedelta(days=1))
        start = start_date or (end - timedelta(days=27))
        return await self._report({
            "ids": f"channel=={channel_id}", "startDate": start.isoformat(),
            "endDate": end.isoformat(), "dimensions": "country",
            "metrics": "engagedViews,views,estimatedMinutesWatched",
            "filters": f"video=={video_id}", "maxResults": "200",
        })

    async def query_video_device(self, channel_id, video_id, start_date=None, end_date=None):
        """Return device-level aggregate views and watch time for one video."""
        end = end_date or (date.today() - timedelta(days=1))
        start = start_date or (end - timedelta(days=27))
        return await self._report({
            "ids": f"channel=={channel_id}", "startDate": start.isoformat(),
            "endDate": end.isoformat(), "dimensions": "deviceType",
            "metrics": "engagedViews,views,estimatedMinutesWatched",
            "filters": f"video=={video_id}", "maxResults": "10",
        })
