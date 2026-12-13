"""Daily YouTube Reporting API ingestion for reach and per-video activity."""
import csv
import gzip
import io
import json
import math
from urllib.parse import urlparse
from datetime import datetime, timedelta, timezone
import httpx
from app.youtube.oauth import YouTubeOAuth


BASE_URL = "https://youtubereporting.googleapis.com/v1"
REPORT_TYPES = {
    "channel_basic_a3": "Anime Villain daily video activity and engagement",
    "channel_reach_basic_a1": "Anime Villain video thumbnail reach and CTR",
    "channel_traffic_source_a3": "Anime Villain per-video traffic source details",
    "channel_playback_location_a3": "Anime Villain per-video playback locations",
    "channel_device_os_a3": "Anime Villain per-video device and operating system",
    "channel_cards_a1": "Anime Villain per-video card impressions and clicks",
    "channel_demographics_a1": "Anime Villain per-video audience age and gender mix",
    "channel_annotations_a2": "Anime Villain per-video annotation impressions and clicks",
    "channel_end_screens_a2": "Anime Villain per-video end-screen impressions and clicks",
    "channel_subtitles_a3": "Anime Villain per-video subtitle language usage",
    "channel_sharing_service_a2": "Anime Villain per-video sharing services",
    "channel_combined_a3": "Anime Villain combined traffic, device and playback breakdown",
    "channel_reach_combined_a1": "Anime Villain thumbnail reach by traffic source and device",
    "playlist_basic_a2": "Anime Villain monthly mix playlist activity and saves",
    "playlist_playback_location_a2": "Anime Villain playlist playback locations",
    "playlist_traffic_source_a2": "Anime Villain playlist traffic sources",
    "playlist_device_os_a2": "Anime Villain playlist device and operating system",
    "playlist_combined_a2": "Anime Villain combined playlist traffic, device and playback breakdown",
}

REPORT_SEGMENTS = {
    "channel_traffic_source_a3": ("traffic_source", ("live_or_on_demand", "subscribed_status", "country_code", "traffic_source_type", "traffic_source_detail")),
    "channel_playback_location_a3": ("playback_location", ("live_or_on_demand", "subscribed_status", "country_code", "playback_location_type", "playback_location_detail")),
    "channel_device_os_a3": ("device_os", ("live_or_on_demand", "subscribed_status", "country_code", "device_type", "operating_system")),
    "channel_cards_a1": ("card", ("live_or_on_demand", "subscribed_status", "country_code", "card_type", "card_id")),
    "channel_end_screens_a2": ("end_screen", ("live_or_on_demand", "subscribed_status", "country_code", "end_screen_element_type", "end_screen_element_id")),
    "channel_subtitles_a3": ("subtitle", ("live_or_on_demand", "subscribed_status", "country_code", "subtitle_language", "subtitle_language_autotranslated")),
    "channel_sharing_service_a2": ("sharing_service", ("live_or_on_demand", "subscribed_status", "country_code", "sharing_service")),
    "channel_demographics_a1": ("demographics", ("live_or_on_demand", "subscribed_status", "country_code", "age_group", "gender")),
    "channel_annotations_a2": ("annotation", ("live_or_on_demand", "subscribed_status", "country_code", "annotation_type", "annotation_id")),
    "channel_combined_a3": ("combined", ("live_or_on_demand", "subscribed_status", "country_code", "playback_location_type", "traffic_source_type", "device_type", "operating_system")),
    "channel_reach_combined_a1": ("reach_combined", ("traffic_source_type", "traffic_source_detail", "operating_system", "device_type")),
    "playlist_basic_a2": ("playlist_activity", ("playlist_id", "live_or_on_demand", "subscribed_status", "country_code")),
    "playlist_playback_location_a2": ("playlist_playback_location", ("playlist_id", "live_or_on_demand", "subscribed_status", "country_code", "playback_location_type", "playback_location_detail")),
    "playlist_traffic_source_a2": ("playlist_traffic_source", ("playlist_id", "live_or_on_demand", "subscribed_status", "country_code", "traffic_source_type", "traffic_source_detail")),
    "playlist_device_os_a2": ("playlist_device_os", ("playlist_id", "live_or_on_demand", "subscribed_status", "country_code", "device_type", "operating_system")),
    "playlist_combined_a2": ("playlist_combined", ("playlist_id", "live_or_on_demand", "subscribed_status", "country_code", "playback_location_type", "traffic_source_type", "device_type", "operating_system")),
}


def _number(value):
    try:
        number = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def aggregate_activity_rows(rows, channel_id):
    """Collapse country/subscription rows into one daily row per video."""
    grouped = {}
    sum_fields = (
        "views", "engaged_views", "likes", "dislikes", "comments", "shares",
        "watch_time_minutes", "subscribers_gained", "subscribers_lost",
        "videos_added_to_playlists", "videos_removed_from_playlists",
        "card_impressions", "card_teaser_impressions", "card_clicks", "card_teaser_clicks",
        "annotation_impressions", "annotation_clickable_impressions",
        "annotation_closable_impressions", "annotation_clicks", "annotation_closes",
        "red_views", "red_watch_time_minutes",
    )
    for row in rows:
        if row.get("channel_id") and str(row["channel_id"]) != str(channel_id):
            continue
        day, video = str(row.get("date") or ""), str(row.get("video_id") or "")
        if not day or not video:
            continue
        key = (day, video)
        item = grouped.setdefault(key, {
            "day": day, "video": video, **{field: 0.0 for field in sum_fields},
            "_duration_weighted": 0.0, "_percentage_weighted": 0.0,
        })
        views = _number(row.get("views"))
        for field in sum_fields:
            item[field] += _number(row.get(field))
        item["_duration_weighted"] += views * _number(row.get("average_view_duration_seconds"))
        view_percentage = _number(row.get("average_view_duration_percentage"))
        if 0 < view_percentage <= 1:
            view_percentage *= 100
        item["_percentage_weighted"] += views * view_percentage
    output = []
    for item in grouped.values():
        views = item["views"]
        item["averageViewDuration"] = item.pop("_duration_weighted") / views if views else 0.0
        item["averageViewPercentage"] = item.pop("_percentage_weighted") / views if views else 0.0
        item["estimatedMinutesWatched"] = item.pop("watch_time_minutes")
        item["engagedViews"] = item.pop("engaged_views")
        item["subscribersGained"] = item.pop("subscribers_gained")
        item["subscribersLost"] = item.pop("subscribers_lost")
        item["videosAddedToPlaylists"] = item.pop("videos_added_to_playlists")
        item["videosRemovedFromPlaylists"] = item.pop("videos_removed_from_playlists")
        item["redViews"] = item.pop("red_views")
        item["redWatchTimeMinutes"] = item.pop("red_watch_time_minutes")
        item["cardClickRate"] = item["card_clicks"] / item["card_impressions"] if item["card_impressions"] else 0.0
        item["cardTeaserClickRate"] = item["card_teaser_clicks"] / item["card_teaser_impressions"] if item["card_teaser_impressions"] else 0.0
        item["annotationClickThroughRate"] = item["annotation_clicks"] / item["annotation_clickable_impressions"] if item["annotation_clickable_impressions"] else 0.0
        item["annotationCloseRate"] = item["annotation_closes"] / item["annotation_impressions"] if item["annotation_impressions"] else 0.0
        output.append(item)
    return output


def normalize_reach_rows(rows, channel_id):
    output = []
    for row in rows:
        if row.get("channel_id") and str(row["channel_id"]) != str(channel_id):
            continue
        day, video = str(row.get("date") or ""), str(row.get("video_id") or "")
        if not day or not video:
            continue
        ctr = _number(row.get("video_thumbnail_impressions_ctr"))
        if ctr > 1:
            ctr /= 100
        output.append({
            "day": day, "video": video,
            "impressions": _number(row.get("video_thumbnail_impressions")),
            "impressionClickThroughRate": ctr,
        })
    return output


def normalize_reporting_segments(report_type_id, rows, channel_id):
    """Preserve per-video or per-playlist, per-day dimension breakdowns."""
    if report_type_id not in REPORT_SEGMENTS:
        return []
    segment_type, dimension_fields = REPORT_SEGMENTS[report_type_id]
    output = []
    for row in rows:
        if row.get("channel_id") and str(row["channel_id"]) != str(channel_id):
            continue
        day = str(row.get("date") or "")
        video = str(row.get("video_id") or "")
        playlist = str(row.get("playlist_id") or "")
        entity_type = "video" if video else "playlist"
        entity_id = video or playlist
        if not day or not entity_id:
            continue
        dimensions = {
            field: str(row[field]) for field in dimension_fields
            if row.get(field) not in (None, "")
        }
        segment_value = json.dumps({"day": day, **dimensions}, sort_keys=True)
        metrics = {
            key: _number(value)
            for key, value in row.items()
            if key not in {"date", "channel_id", "video_id", "playlist_id", *dimension_fields}
            and value not in (None, "")
        }
        output.append({
            "entity_type": entity_type, "entity_id": entity_id,
            "video": video, "playlist_id": playlist,
            "segment_type": segment_type, "segment_value": segment_value,
            "metrics": metrics,
        })
    return output


class YouTubeReportingClient:
    def __init__(self, oauth=None, timeout=90):
        self.oauth = oauth or YouTubeOAuth()
        self.timeout = timeout

    async def _request_json(self, method, url, *, params=None, json_body=None):
        token = await self.oauth.access_token()
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            response = await client.request(
                method, url, params=params, json=json_body,
                headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code >= 400:
            raise RuntimeError(f"YouTube Reporting API {method} failed: {response.status_code} {response.text[:800]}")
        return response.json()

    async def list_jobs(self):
        data = await self._request_json("GET", f"{BASE_URL}/jobs", params={"includeSystemManaged": "false", "pageSize": "200"})
        return data.get("jobs", [])

    async def create_job(self, report_type_id):
        return await self._request_json(
            "POST", f"{BASE_URL}/jobs",
            json_body={"reportTypeId": report_type_id, "name": REPORT_TYPES[report_type_id]},
        )

    async def list_reports(self, job_id, *, start_time=None, end_time=None):
        params = {"pageSize": "200"}
        if start_time:
            params["startTimeAtOrAfter"] = start_time
        if end_time:
            params["startTimeBefore"] = end_time
        reports, page_token = [], None
        while True:
            if page_token:
                params["pageToken"] = page_token
            data = await self._request_json("GET", f"{BASE_URL}/jobs/{job_id}/reports", params=params)
            reports.extend(data.get("reports", []))
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return reports

    async def download_report(self, url):
        parsed = urlparse(str(url))
        if (
            parsed.scheme != "https"
            or parsed.hostname != "youtubereporting.googleapis.com"
            or parsed.port not in (None, 443)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise ValueError("YouTube report download URL must use the official HTTPS Reporting API host")

        token = await self.oauth.access_token()
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            response = await client.get(
                url, headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "gzip"}
            )
        if response.status_code >= 400:
            raise RuntimeError(f"YouTube report download failed: {response.status_code} {response.text[:500]}")
        content = response.content
        if content[:2] == b"\x1f\x8b":
            content = gzip.decompress(content)
        return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))

    async def sync_channel_reports(self, channel_id, store, *, lookback_days=35):
        jobs = await self.list_jobs()
        by_type = {job.get("reportTypeId"): job for job in jobs}
        created, downloaded, daily_rows, reach_rows, segment_rows = [], 0, 0, 0, 0
        errors = []
        now = datetime.now(timezone.utc)
        start = (now - timedelta(days=lookback_days)).isoformat().replace("+00:00", "Z")
        end = now.isoformat().replace("+00:00", "Z")
        for report_type, name in REPORT_TYPES.items():
            try:
                job = by_type.get(report_type)
                if not job:
                    await self.create_job(report_type)
                    created.append(report_type)
                    continue
                reports = await self.list_reports(job["id"], start_time=start, end_time=end)
                for report in reports:
                    report_id = report.get("id")
                    download_url = report.get("downloadUrl")
                    if not report_id or not download_url or store.report_imported(report_id):
                        continue
                    rows = await self.download_report(download_url)
                    if report_type == "channel_basic_a3":
                        normalized = aggregate_activity_rows(rows, channel_id)
                        daily_rows += store.upsert_rows(channel_id, normalized)
                    elif report_type == "channel_reach_basic_a1":
                        normalized = normalize_reach_rows(rows, channel_id)
                        reach_rows += store.upsert_rows(channel_id, normalized)
                    elif report_type in REPORT_SEGMENTS:
                        normalized = normalize_reporting_segments(report_type, rows, channel_id)
                        segment_rows += store.upsert_reporting_segments(channel_id, normalized)
                    store.record_report_import(report_id, report_type, len(rows))
                    downloaded += 1
            except Exception as exc:
                errors.append({"report_type": report_type, "error": str(exc)[:500]})
        return {
            "jobs_created": created, "reports_downloaded": downloaded,
            "daily_rows": daily_rows, "reach_rows": reach_rows,
            "segment_rows": segment_rows, "errors": errors,
            "pending_initial_reports": bool(created),
        }
