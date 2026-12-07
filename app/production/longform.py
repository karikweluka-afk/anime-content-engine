import json, subprocess, uuid
from pathlib import Path
from datetime import datetime, timezone
from app.database.database import connect
from app.production.assets import AssetStore

class LongformEngine:
    def __init__(self, router, work_dir='data/longform', assets=None):
        self.router=router; self.work_dir=Path(work_dir).resolve(); self.assets=assets or AssetStore()
    def _dir(self, content_id):
        cid=str(content_id)
        if not cid or Path(cid).name != cid or any(x in cid for x in '/\\') or cid in {'.','..'}: raise ValueError('Invalid content_id')
        p=(self.work_dir/cid).resolve(); p.relative_to(self.work_dir); p.mkdir(parents=True,exist_ok=True); return p
    def _probe(self, path):
        r=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True,check=True)
        return float(r.stdout.strip())
    async def generate_song(self, content_id, *, title, character, anime, prompt, lyrics, duration=180):
        out=self._dir(content_id)/'song.mp3'
        pid,res=await self.router.execute('music_generation',{'prompt':prompt,'lyrics':lyrics,'duration':duration,'output_path':str(out),'content_id':content_id,'_resource_units':1},commercial_only=True)
        if not out.exists() or out.stat().st_size < 1024: raise RuntimeError('Music provider returned invalid/empty audio')
        actual=self._probe(out)
        generation_meta = dict(res.metadata or {})
        generation_method = generation_meta.get('generation_method', 'ai_music_model')
        instrumental = bool(generation_meta.get('instrumental', False))
        aid=self.assets.register('music',out,license_status='commercial_ok',metadata={'provider_id':pid,'content_id':content_id,'character':character,'anime':anime,'rights_cleared':False,'rights_basis':'character_ip_review_required','third_party_content':True,'third_party_rights_cleared':False,'ai_generated':generation_method != 'original_procedural_synthesis','generation_method':generation_method,'instrumental':instrumental,'ai_realistic':False,**generation_meta})
        now=datetime.now(timezone.utc).isoformat()
        with connect() as c:
            c.execute('''INSERT INTO songs(id,content_id,title,character,anime,lyrics,prompt,duration_seconds,provider_id,audio_asset_id,status,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(content_id) DO UPDATE SET title=excluded.title,lyrics=excluded.lyrics,prompt=excluded.prompt,duration_seconds=excluded.duration_seconds,provider_id=excluded.provider_id,audio_asset_id=excluded.audio_asset_id,status=excluded.status,updated_at=excluded.updated_at''',
                (str(uuid.uuid4()),content_id,title,character,anime,lyrics,prompt,actual,pid,aid,'audio_ready','{}',now,now))
        return {'content_id':content_id,'audio_path':str(out),'duration_seconds':actual,'provider_id':pid,'asset_id':aid}
    async def create_thumbnail(self, content_id, *, prompt):
        out=self._dir(content_id)/'thumbnail.png'
        pid,res=await self.router.execute('image_generation', {'prompt':prompt,'output_path':str(out),'content_id':content_id,'width':1920,'height':1080,'_resource_units':1}, commercial_only=True)
        if not out.exists() or out.stat().st_size < 100: raise RuntimeError('Image provider returned invalid thumbnail')
        aid=self.assets.register('thumbnail',out,license_status='commercial_ok',metadata={'provider_id':pid,'content_id':content_id,'rights_cleared':True,'rights_basis':'provider_commercial_license_verified','third_party_content':False,'third_party_rights_cleared':True,'ai_generated':pid != 'procedural-art','generation_method':'procedural' if pid == 'procedural-art' else 'hosted_image_model','ai_realistic':False})
        return {'path':str(out),'asset_id':aid,'provider_id':pid}

    def render_visualizer(self, content_id, audio_path, *, image_path, title='', output_name='longform.mp4'):
        safe_name=Path(output_name)
        if safe_name.name != str(output_name) or safe_name.name in {'','.','..'} or any(x in str(output_name) for x in '/\\'):
            raise ValueError('Invalid output_name')
        out=self._dir(content_id)/safe_name
        # One artwork image remains on screen for the complete song. The
        # waveform is rendered from the actual audio stream and moves in sync.
        filter_graph = (
            "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,"
            "crop=1920:1080,setsar=1[background];"
            "[1:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            "showwaves=s=1600x220:mode=cline:rate=30:colors=0xE8D9FF,"
            "format=rgba[wave];"
            "[background][wave]overlay=(W-w)/2:H-h-110:shortest=1,"
            "format=yuv420p[vout]"
        )
        cmd=['ffmpeg','-y','-loop','1','-i',str(image_path),'-i',str(audio_path),
             '-filter_complex',filter_graph,'-map','[vout]','-map','1:a:0',
             '-c:v','libx264','-preset','veryfast','-tune','stillimage','-r','30',
             '-c:a','aac','-b:a','192k','-shortest','-movflags','+faststart',str(out)]
        subprocess.run(cmd,check=True,capture_output=True)
        duration=self._probe(out)
        with connect() as c:
            song=c.execute('SELECT id FROM songs WHERE content_id=?',(content_id,)).fetchone()
            sid=song['id'] if song else None
            now=datetime.now(timezone.utc).isoformat()
            c.execute('''INSERT INTO longform_videos(id,song_id,content_id,video_path,duration_seconds,status,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(content_id) DO UPDATE SET video_path=excluded.video_path,duration_seconds=excluded.duration_seconds,status=excluded.status,updated_at=excluded.updated_at''', (str(uuid.uuid4()),sid,content_id,str(out),duration,'rendered','{}',now,now))
        return {'video_path':str(out),'duration_seconds':duration}
    def validate(self, video_path, *, min_seconds=30):
        d=self._probe(video_path); return {'ok':d>=min_seconds,'duration_seconds':d,'errors':[] if d>=min_seconds else ['long-form video is shorter than minimum duration']}

class CompilationEngine:
    def __init__(self, work_dir='data/longform'):
        self.work_dir=Path(work_dir).resolve()
    def _probe(self, path):
        r=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True,check=True)
        return float(r.stdout.strip())
    def compile(self, output_path, videos):
        if not videos: raise ValueError('No videos supplied')
        output=Path(output_path); output.parent.mkdir(parents=True,exist_ok=True)
        concat=output.parent/(output.stem+'.concat.txt')
        concat.write_text(''.join("file '"+str(Path(v).resolve()).replace("'","'\\''")+"'\n" for v in videos),encoding='utf-8')
        subprocess.run(['ffmpeg','-y','-f','concat','-safe','0','-i',str(concat),'-c','copy',str(output)],check=True,capture_output=True)
        duration=self._probe(output)
        now=datetime.now(timezone.utc).isoformat()
        with connect() as c:
            c.execute('INSERT INTO compilations(id,title,output_path,duration_seconds,status,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)', (str(uuid.uuid4()),output.stem,str(output),duration,'rendered',json.dumps({'source_count':len(videos)}),now,now))
        concat.unlink(missing_ok=True); return str(output)
