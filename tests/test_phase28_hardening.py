import asyncio, json
from pathlib import Path
from app.database import database
from app.content.music_catalog import CharacterProfile, CharacterStore, MusicDirector
from app.production.longform import LongformEngine
from app.queue.queue import JobQueue
from app.workflow.handlers import _safe_music_id


def setup(tmp_path):
    database.DEFAULT_DB = tmp_path / 'db.sqlite'
    database.initialize()


def test_explicit_instrumentation_is_honored(tmp_path):
    setup(tmp_path)
    p = CharacterProfile('Custom', 'Anime', 'aggressive', 'battle',
                         primary_instruments=['nylon guitar'],
                         supporting_instruments=['handpan'],
                         textures=['room tone'],
                         excluded_instruments=['synth bass'])
    CharacterStore().upsert(p)
    b = MusicDirector().brief(p)
    assert b['instrumentation']['primary'] == ['nylon guitar']
    assert b['instrumentation']['supporting'] == ['handpan']
    assert b['instrumentation']['textures'] == ['room tone']
    assert b['instrumentation']['excluded'] == ['synth bass']


def test_visualizer_output_name_traversal_is_blocked(tmp_path):
    setup(tmp_path)
    engine = LongformEngine(None, work_dir=tmp_path/'longform')
    for bad in ('../escape.mp4', '..\\escape.mp4', '/tmp/escape.mp4', ''):
        try:
            engine.render_visualizer('safe', 'audio.mp3', image_path='image.png', output_name=bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f'unsafe output accepted: {bad!r}')


def test_music_id_slug_is_path_safe_and_deterministic():
    cid = _safe_music_id('Jujutsu Kaisen / Season 2', 'Gojo Satoru: Awakening')
    assert cid == _safe_music_id('Jujutsu Kaisen / Season 2', 'Gojo Satoru: Awakening')
    assert '/' not in cid and '\\' not in cid and '..' not in cid
    assert cid.startswith('music-')


def test_atomic_content_and_job_creation(tmp_path):
    setup(tmp_path)
    q = JobQueue()
    with database.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute("INSERT INTO content_items(id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,datetime('now'),datetime('now'))",
                     ('music-x','music_longform','X','planned',70,0,'{}'))
        q.enqueue_conn(conn, 'produce_music', {'content_id':'music-x'}, priority=70)
        conn.execute('COMMIT')
    with database.connect() as conn:
        assert conn.execute("SELECT count(*) n FROM content_items WHERE id='music-x'").fetchone()['n'] == 1
        assert conn.execute("SELECT count(*) n FROM jobs WHERE type='produce_music' AND json_extract(payload_json,'$.content_id')='music-x'").fetchone()['n'] == 1


def test_lyrics_resource_usage_carries_content_id(tmp_path):
    setup(tmp_path)
    class R:
        def __init__(self): self.payload=None
        async def execute(self, capability, payload, **kwargs):
            self.payload=payload
            from app.providers.base import ProviderResult
            return 'mock', ProviderResult(output='lyrics', usage=1)
    from app.content.music_pipeline import MusicPipeline
    r=R(); pipe=MusicPipeline(r)
    p=CharacterProfile('A','B','stoic','loss')
    asyncio.run(pipe.generate_lyrics(p,r,content_id='music-b-a',duration=60))
    assert r.payload['content_id']=='music-b-a'


def test_root_version_matches_app():
    import asyncio
    from app.main import root, app
    assert app.version == '0.6.0'
    result = asyncio.run(root())
    assert result['version'] == app.version
