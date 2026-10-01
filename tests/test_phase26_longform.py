import asyncio, math, struct, wave
from pathlib import Path
from app.database import database
from app.content.music_catalog import CharacterProfile, CharacterStore, MusicDirector
from app.content.music_pipeline import MusicPipeline
from app.production.longform import LongformEngine, CompilationEngine
from app.providers.base import ProviderResult

class FakeRouter:
    async def execute(self, capability, payload, **kwargs):
        if capability == 'text_generation':
            return 'fake-llm', ProviderResult(output='[Verse]\nI walk through the night\n[Chorus]\nI carry the fight',usage=1)
        out=Path(payload['output_path'])
        out.parent.mkdir(parents=True,exist_ok=True)
        if capability == 'music_generation':
            sr=44100; seconds=2
            with wave.open(str(out),'wb') as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
                for i in range(sr*seconds):
                    v=int(9000*math.sin(2*math.pi*220*i/sr)); w.writeframes(struct.pack('<h',v))
        elif capability == 'image_generation':
            import subprocess
            subprocess.run(['ffmpeg','-y','-f','lavfi','-i','color=gray:s=320x180','-frames:v','1',str(out)],check=True,capture_output=True)
        return 'fake', ProviderResult(output=str(out),usage=1)

def setup_db(tmp_path):
    database.DEFAULT_DB=tmp_path/'db.sqlite'; database.initialize()

def test_character_profile_upsert_and_brief(tmp_path):
    setup_db(tmp_path)
    store=CharacterStore(); p=CharacterProfile('Kenpachi','Bleach','battle-hungry','seeks stronger fights',emotional_state='exhilarated',aesthetic='violent steel',musical_direction='distorted 808s, aggressive percussion')
    pid=store.upsert(p); assert pid; assert store.get('Kenpachi','Bleach')['emotional_state']=='exhilarated'
    b=MusicDirector().brief(p); assert 'Kenpachi' in b['theme']; assert b['duration_seconds']==180

def test_song_generation_persists_valid_audio(tmp_path):
    setup_db(tmp_path); router=FakeRouter(); engine=LongformEngine(router,work_dir=tmp_path/'longform')
    async def run(): return await engine.generate_song('song-1',title='Kenpachi',character='Kenpachi',anime='Bleach',prompt='aggressive',lyrics='fight',duration=2)
    r=asyncio.run(run()); assert Path(r['audio_path']).exists(); assert r['duration_seconds']>1.5
    with database.connect() as c: assert c.execute('select count(*) n from songs').fetchone()['n']==1

def test_thumbnail_and_visualizer_and_compilation(tmp_path):
    setup_db(tmp_path); router=FakeRouter(); engine=LongformEngine(router,work_dir=tmp_path/'longform')
    async def make():
        song=await engine.generate_song('song-2',title='Track',character='A',anime='X',prompt='dark',lyrics='lyrics',duration=2)
        thumb=await engine.create_thumbnail('song-2',prompt='dark anime-inspired album artwork')
        return song,thumb
    song,thumb=asyncio.run(make()); assert Path(thumb['path']).exists()
    video=engine.render_visualizer('song-2',song['audio_path'],image_path=thumb['path']); assert Path(video['video_path']).exists(); assert video['duration_seconds']>1.5
    assert engine.validate(video['video_path'],min_seconds=1)['ok']
    comp=CompilationEngine(tmp_path/'longform').compile(tmp_path/'mix.mp4',[video['video_path'],video['video_path']]); assert Path(comp).exists()
    with database.connect() as c: assert c.execute('select count(*) n from compilations').fetchone()['n']==1

def test_music_pipeline_generates_lyrics(tmp_path):
    setup_db(tmp_path); router=FakeRouter(); pipe=MusicPipeline(router)
    p=CharacterProfile('Itachi','Naruto','restrained','sacrifice and loss',emotional_state='grief',aesthetic='moonlit shadows',musical_direction='atmospheric bells and sparse drums')
    async def run(): return await pipe.generate_lyrics(p,router,duration=90)
    lyrics=asyncio.run(run()); assert '[Chorus]' in lyrics

def test_music_content_id_is_persistent(tmp_path):
    setup_db(tmp_path); router=FakeRouter(); pipe=MusicPipeline(router)
    p=CharacterProfile('Guts','Berserk','grim','survival',emotional_state='rage',aesthetic='iron and ash',musical_direction='heavy drums')
    async def run(): return await pipe.create_song(p,lyrics='original',title='Guts',duration=2,content_id='music-berserk-guts')
    r=asyncio.run(run()); assert r['content_id']=='music-berserk-guts'
    with database.connect() as c:
        row=c.execute('select content_id from songs').fetchone(); assert row['content_id']=='music-berserk-guts'

def test_concurrent_longform_song_generation(tmp_path):
    setup_db(tmp_path); router=FakeRouter(); engine=LongformEngine(router,work_dir=tmp_path/'longform')
    async def run():
        return await asyncio.gather(*[engine.generate_song(f'song-{i}',title=f'T{i}',character=f'C{i}',anime='A',prompt='p',lyrics='l',duration=2) for i in range(10)])
    results=asyncio.run(run()); assert len(results)==10; assert all(Path(x['audio_path']).exists() for x in results)
    with database.connect() as c: assert c.execute('select count(*) n from songs').fetchone()['n']==10
