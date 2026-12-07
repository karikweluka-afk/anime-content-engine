from datetime import date, timedelta
import httpx
from app.youtube.oauth import YouTubeOAuth

class YouTubeAnalyticsClient:
    URL = 'https://youtubeanalytics.googleapis.com/v2/reports'
    def __init__(self, oauth=None, timeout=60):
        self.oauth = oauth or YouTubeOAuth()
        self.timeout = timeout

    async def query_video_view_counts(self, video_ids):
        """Return public lifetime view counts for up to 50 YouTube videos per request."""
        ids = [str(item) for item in video_ids if item]
        if not ids:
            return []
        if len(ids) > 50:
            raise ValueError("YouTube videos.list accepts at most 50 video IDs per request")
        token = await self.oauth.access_token()
        headers = {"Authorization": f"Bearer {token}"}
        params = {"part": "statistics", "id": ",".join(ids), "maxResults": "50"}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get("https://www.googleapis.com/youtube/v3/videos",
                                        params=params, headers=headers)
        if response.status_code >= 400:
            raise RuntimeError(f"YouTube video statistics query failed: {response.status_code} {response.text[:1000]}")
        return [
            {"video": item.get("id"), "views": item.get("statistics", {}).get("viewCount", "0")}
            for item in response.json().get("items", [])
        ]

    async def query_video_views(self, channel_id, start_date=None, end_date=None, video_ids=None):
        """Return per-video view totals for a bounded period, sorted highest first."""
        end = end_date or (date.today() - timedelta(days=1))
        start = start_date or (end - timedelta(days=89))
        token = await self.oauth.access_token()
        params = {
            "ids": f"channel=={channel_id}",
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "metrics": "views",
            "dimensions": "video",
            "sort": "-views",
            "maxResults": "200",
        }
        if video_ids:
            ids = [str(item) for item in video_ids if item]
            if ids:
                params["filters"] = "video==" + ",".join(ids)
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(self.URL, params=params, headers=headers)
        if response.status_code >= 400:
            raise RuntimeError(f"YouTube Analytics views query failed: {response.status_code} {response.text[:1000]}")
        data = response.json()
        columns = [h["name"] for h in data.get("columnHeaders", [])]
        return [dict(zip(columns, row)) for row in data.get("rows", [])]

    async def query_video_daily(self, channel_id, start_date=None, end_date=None):
        end = end_date or (date.today() - timedelta(days=1))
        start = start_date or end
        token = await self.oauth.access_token()
        params = {
            'ids': f'channel=={channel_id}',
            'startDate': start.isoformat(),
            'endDate': end.isoformat(),
            'metrics': 'views,likes,comments,shares,averageViewDuration,estimatedMinutesWatched,subscribersGained,subscribersLost,engagedViews',
            'dimensions': 'day,video',
            'sort': '-views',
            'maxResults': '200',
        }
        headers = {'Authorization': f'Bearer {token}'}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(self.URL, params=params, headers=headers)
        if response.status_code >= 400:
            raise RuntimeError(f'YouTube Analytics query failed: {response.status_code} {response.text[:1000]}')
        data = response.json()
        headers_out = [h['name'] for h in data.get('columnHeaders', [])]
        return [dict(zip(headers_out, row)) for row in data.get('rows', [])]
