import os, yaml
from app.database.database import initialize
from app.providers.manager import ProviderManager
from app.queue.worker import Worker
from app.workflow.handlers import Workflow
from app.youtube.uploader import YouTubeResumableUploader
from app.research.monitor import ReleaseMonitor
from app.research.adapters.official_page import OfficialReleasePageAdapter
from app.research.adapters.rss import RSSReleaseAdapter
from app.research.adapters.viz_catalog import VizCatalogAdapter
from app.research.adapters.manga_plus import MangaPlusTitleAdapter
from app.research.adapters.anilist import AniListAdapter
from app.analytics.youtube import YouTubeAnalyticsClient
from app.analytics.store import AnalyticsStore


def build_monitor(config_path='config/releases.yaml'):
    monitor = ReleaseMonitor()
    cfg = yaml.safe_load(open(config_path, encoding='utf-8')) or {}
    for item in cfg.get('monitors', []):
        adapter = item.get('adapter')
        if adapter == 'official_page':
            common = dict(name=item['name'], medium=item['medium'], series_id=item['series_id'], series_title=item['series_title'])
            monitor.add(OfficialReleasePageAdapter(url=item['url'], **common, event_type=item.get('event_type'), emit_initial=bool(item.get('emit_initial', False))))
        elif adapter == 'rss':
            common = dict(name=item['name'], medium=item['medium'], series_id=item['series_id'], series_title=item['series_title'])
            monitor.add(RSSReleaseAdapter(url=item['url'], **common, event_type=item.get('event_type')))
        elif adapter == 'viz_catalog':
            monitor.add(VizCatalogAdapter(name=item['name'], url=item['url'], series=item.get('series', []), emit_initial=bool(item.get('emit_initial', False)), required_official_sources=int(item.get('required_official_sources', 1))))
        elif adapter == 'manga_plus':
            common = dict(name=item['name'], medium=item['medium'], series_id=item['series_id'], series_title=item['series_title'])
            monitor.add(MangaPlusTitleAdapter(url=item['url'], **common, emit_initial=bool(item.get('emit_initial', False)), required_official_sources=int(item.get('required_official_sources', 1))))
        elif adapter == 'anilist':
            monitor.add(AniListAdapter(
                media_id=int(item['media_id']),
                medium=item['medium'],
                series_id=item.get('series_id'),
                series_title=item.get('series_title'),
                endpoint=item.get('endpoint', 'https://graphql.anilist.co'),
                max_catchup=int(item.get('max_catchup', 10)),
            ))
    return monitor


def build_worker():
    initialize()
    router = ProviderManager().load()
    publisher = None
    if os.getenv('YOUTUBE_REFRESH_TOKEN') or os.path.exists('data/secrets/youtube_token.json'):
        publisher = YouTubeResumableUploader()
    worker = Worker(concurrency=int(os.getenv('WORKER_CONCURRENCY', '1')))
    workflow = Workflow(router, publisher=publisher, monitor=build_monitor(), analytics_client=YouTubeAnalyticsClient(), analytics_store=AnalyticsStore())
    workflow.register(worker)
    return worker
