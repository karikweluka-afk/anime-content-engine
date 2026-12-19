import hashlib, json, subprocess, uuid
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
from datetime import datetime, timezone
from app.database.database import connect
from app.production.assets import AssetStore

_WAVEFORM_STYLES = (
    {"mode": "cline", "color": "0xE8D9FF", "width": 1600, "height": 220},
    {"mode": "p2p", "color": "0x7FE7D2", "width": 1680, "height": 190},
    {"mode": "bar", "color": "0xFFC67A", "width": 1500, "height": 250},
    {"mode": "line", "color": "0xFF7A9E", "width": 1720, "height": 180},
    {"mode": "point", "color": "0x8DBBFF", "width": 1560, "height": 230},
)


def waveform_style_for(content_id):
    """Choose a stable waveform treatment per song to avoid identical visuals."""
    digest = hashlib.sha256(str(content_id).encode("utf-8")).digest()
    return dict(_WAVEFORM_STYLES[digest[0] % len(_WAVEFORM_STYLES)])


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
    async def generate_song(self, content_id, *, title, character, anime, prompt, lyrics, duration=180, original_work=False):
        out=self._dir(content_id)/'song.mp3'
        pid,res=await self.router.execute('music_generation',{'prompt':prompt,'lyrics':lyrics,'duration':duration,'output_path':str(out),'content_id':content_id,'_resource_units':1},commercial_only=True)
        if not out.exists() or out.stat().st_size < 1024: raise RuntimeError('Music provider returned invalid/empty audio')
        actual=self._probe(out)
        generation_meta = dict(res.metadata or {})
        generation_method = generation_meta.get('generation_method', 'ai_music_model')
        instrumental = bool(generation_meta.get('instrumental', False))
        original_procedural = bool(original_work) and generation_method == "original_procedural_synthesis"
        rights_basis = "original_work_and_original_procedural_synthesis" if original_procedural else "provider_or_character_rights_review_required"
        aid=self.assets.register('music',out,license_status='commercial_ok',metadata={'provider_id':pid,'content_id':content_id,'character':character,'anime':anime,'rights_cleared':original_procedural,'rights_basis':rights_basis,'third_party_content':not original_procedural,'third_party_rights_cleared':False,'ai_generated':generation_method != 'original_procedural_synthesis','generation_method':generation_method,'instrumental':instrumental,'ai_realistic':False,**generation_meta})
        now=datetime.now(timezone.utc).isoformat()
        with connect() as c:
            c.execute('''INSERT INTO songs(id,content_id,title,character,anime,lyrics,prompt,duration_seconds,provider_id,audio_asset_id,status,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(content_id) DO UPDATE SET title=excluded.title,lyrics=excluded.lyrics,prompt=excluded.prompt,duration_seconds=excluded.duration_seconds,provider_id=excluded.provider_id,audio_asset_id=excluded.audio_asset_id,status=excluded.status,updated_at=excluded.updated_at''',
                (str(uuid.uuid4()),content_id,title,character,anime,lyrics,prompt,actual,pid,aid,'audio_ready','{}',now,now))
        return {'content_id':content_id,'audio_path':str(out),'duration_seconds':actual,'provider_id':pid,'asset_id':aid}
    async def create_thumbnail(self, content_id, *, prompt, title="Anime Villain", subtitle=""):
        out = self._dir(content_id) / "thumbnail.png"
        provider_id, _ = await self.router.execute(
            "image_generation",
            {"prompt": prompt, "output_path": str(out), "content_id": content_id,
             "width": 1920, "height": 1080, "_resource_units": 1},
            commercial_only=True,
        )
        if not out.exists() or out.stat().st_size < 100:
            raise RuntimeError("Image provider returned invalid thumbnail")
        local_original = provider_id == "procedural-art"
        rights = {
            "rights_cleared": local_original,
            "rights_basis": "original_local_procedural_art" if local_original else "provider_license_review_required",
            "third_party_content": not local_original,
            "third_party_rights_cleared": local_original,
            "ai_generated": not local_original,
            "generation_method": "procedural" if local_original else "hosted_image_model",
            "ai_realistic": False,
        }
        # This is the actual full-frame artwork used as the music-video
        # background, not a YouTube cover image. Keep its semantic asset type
        # distinct so the visualizer rights gate can inspect it correctly.
        asset_id = self.assets.register(
            "image", out, license_status="commercial_ok",
            metadata={"provider_id": provider_id, "content_id": content_id,
                      "asset_role": "music_video_background", **rights},
        )

        # Separate YouTube cover derivative: the actual music video still uses
        # exactly one unmodified background image for its entire duration.
        youtube_thumbnail = self._dir(content_id) / "youtube-thumbnail.jpg"
        with Image.open(out) as source:
            canvas = source.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
        overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        for y in range(390, 720):
            alpha = int(105 + (y - 390) * 0.38)
            draw.line((0, y, 1280, y), fill=(5, 5, 12, min(225, alpha)))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay)
        draw = ImageDraw.Draw(canvas)
        font_paths = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ]
        def load_font(size):
            for font_path in font_paths:
                try:
                    return ImageFont.truetype(font_path, size)
                except OSError:
                    continue
            return ImageFont.load_default()
        brand_font = load_font(26)
        title_text = " ".join(str(title or "Anime Villain").split())[:100]
        title_size = 62
        title_font = load_font(title_size)
        def wrap_title(font):
            lines, current = [], ""
            for word in title_text.split():
                candidate = (current + " " + word).strip()
                if current and draw.textlength(candidate, font=font) > 1130:
                    lines.append(current)
                    current = word
                else:
                    current = candidate
            if current:
                lines.append(current)
            if len(lines) > 2:
                lines = lines[:2]
                lines[-1] = lines[-1].rstrip(" .") + "…"
            return lines
        title_lines = wrap_title(title_font)
        while title_size > 36 and any(draw.textlength(line, font=title_font) > 1130 for line in title_lines):
            title_size -= 4
            title_font = load_font(title_size)
            title_lines = wrap_title(title_font)
        draw.rounded_rectangle((64, 58, 330, 112), radius=12, fill=(8, 8, 16, 205))
        draw.text((82, 70), "ANIME VILLAIN", font=brand_font, fill=(255, 255, 255, 255))
        draw.multiline_text((64, 485), "\n".join(title_lines), font=title_font,
                            fill=(255, 255, 255, 255), stroke_width=2,
                            stroke_fill=(0, 0, 0, 190), spacing=8)
        if subtitle:
            draw.text((68, 645), " ".join(str(subtitle).split())[:70],
                      font=load_font(28), fill=(225, 218, 255, 255))
        canvas.convert("RGB").save(youtube_thumbnail, "JPEG", quality=88, optimize=True)
        if youtube_thumbnail.stat().st_size > 2 * 1024 * 1024:
            canvas.convert("RGB").save(youtube_thumbnail, "JPEG", quality=78, optimize=True)
        youtube_asset_id = self.assets.register(
            "thumbnail", youtube_thumbnail, license_status="commercial_ok",
            metadata={"provider_id": provider_id, "content_id": content_id,
                      "asset_role": "youtube_thumbnail", **rights},
        )
        return {
            "path": str(out), "asset_id": asset_id, "provider_id": provider_id,
            "youtube_thumbnail_path": str(youtube_thumbnail),
            "youtube_thumbnail_asset_id": youtube_asset_id,
        }

    def render_visualizer(self, content_id, audio_path, *, image_path, title='', output_name='longform.mp4'):
        safe_name=Path(output_name)
        if safe_name.name != str(output_name) or safe_name.name in {'','.','..'} or any(x in str(output_name) for x in '/\\'):
            raise ValueError('Invalid output_name')
        out=self._dir(content_id)/safe_name
        image_path = Path(image_path)
        audio_path = Path(audio_path)
        if not image_path.is_file() or image_path.stat().st_size < 100:
            raise ValueError("A valid single artwork image is required for the visualizer")
        if not audio_path.is_file() or audio_path.stat().st_size < 1024:
            raise ValueError("A valid song audio file is required for the visualizer")
        # Keep one artwork image for the full song, but vary waveform shape,
        # colour and scale deterministically between songs. The signal remains
        # audio-reactive and is derived from the actual track.
        waveform = waveform_style_for(content_id)
        filter_graph = (
            "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,"
            "crop=1920:1080,setsar=1[background];"
            "[1:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"showwaves=s={waveform['width']}x{waveform['height']}:"
            f"mode={waveform['mode']}:rate=30:colors={waveform['color']},"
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
            assets = c.execute(
                "SELECT asset_type,license_status,metadata_json FROM assets"
            ).fetchall()
            song=c.execute('SELECT id FROM songs WHERE content_id=?',(content_id,)).fetchone()
            sid=song['id'] if song else None
            now=datetime.now(timezone.utc).isoformat()
        source_assets = []
        for asset in assets:
            try:
                asset_meta = json.loads(asset['metadata_json'] or '{}')
            except (TypeError, ValueError):
                continue
            if asset_meta.get('content_id') == content_id and asset['asset_type'] in {'music','image'}:
                source_assets.append((asset, asset_meta))
        rights_cleared = (
            {asset['asset_type'] for asset, _ in source_assets} >= {'music','image'}
            and all(asset['license_status'] == 'commercial_ok' and meta.get('rights_cleared') is True
                    for asset, meta in source_assets)
        )
        self.assets.register(
            'video', out,
            license_status='commercial_ok' if rights_cleared else 'requires_review',
            metadata={
                'content_id': content_id, 'waveform': waveform,
                'background_image_count': 1,
                'third_party_content': not rights_cleared,
                'rights_cleared': rights_cleared,
            },
        )
        with connect() as c:
            c.execute('''INSERT INTO longform_videos(id,song_id,content_id,video_path,duration_seconds,status,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(content_id) DO UPDATE SET video_path=excluded.video_path,duration_seconds=excluded.duration_seconds,status=excluded.status,updated_at=excluded.updated_at''', (str(uuid.uuid4()),sid,content_id,str(out),duration,'rendered',json.dumps({'waveform':waveform,'rights_cleared':rights_cleared},sort_keys=True),now,now))
        return {'video_path':str(out),'duration_seconds':duration,'waveform':waveform,'rights_cleared':rights_cleared}
    def validate(self, video_path, *, min_seconds=30):
        d = self._probe(video_path)
        errors = []
        if d < min_seconds:
            errors.append('long-form video is shorter than minimum duration')
        probe = subprocess.run(
            ['ffprobe','-v','error','-show_entries','stream=codec_type,width,height',
             '-of','json',str(video_path)],
            capture_output=True,text=True,check=True,
        )
        streams = json.loads(probe.stdout).get('streams', [])
        videos = [s for s in streams if s.get('codec_type') == 'video']
        audios = [s for s in streams if s.get('codec_type') == 'audio']
        if len(videos) != 1:
            errors.append('long-form visualizer must contain exactly one video stream')
        elif int(videos[0].get('width', 0)) <= int(videos[0].get('height', 0)):
            errors.append('long-form music video must use landscape orientation')
        if not audios:
            errors.append('long-form music video has no audio stream')
        return {'ok':not errors,'duration_seconds':d,'errors':errors}

class CompilationEngine:
    def __init__(self, work_dir='data/longform'):
        self.work_dir=Path(work_dir).resolve()
    def _probe(self, path):
        r=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True,check=True)
        return float(r.stdout.strip())
    def compile(self, output_path, videos, *, target_seconds=None):
        if not videos:
            raise ValueError('No videos supplied')
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        sources = [Path(v).resolve() for v in videos]
        if any(not p.is_file() for p in sources):
            raise ValueError("Every compilation source must exist")
        concat = output.parent / (output.stem + '.concat.txt')
        playlist = list(sources)
        if target_seconds is not None:
            target_seconds = int(target_seconds)
            if not 1800 <= target_seconds <= 3600:
                raise ValueError("Music mix duration must be between 1800 and 3600 seconds")
            durations = [self._probe(p) for p in sources]
            if any(d <= 0 for d in durations):
                raise ValueError("A source video has an invalid duration")
            total = sum(durations)
            index = 0
            while total < target_seconds:
                playlist.append(sources[index % len(sources)])
                total += durations[index % len(sources)]
                index += 1
                if index > 500:
                    raise ValueError("Unable to construct a bounded mix from the supplied releases")
        concat.write_text(''.join("file '" + str(p).replace("'", "'\\''") + "'\n" for p in playlist), encoding='utf-8')
        try:
            if target_seconds is None:
                cmd = ['ffmpeg','-y','-f','concat','-safe','0','-i',str(concat),'-c','copy',str(output)]
            else:
                cmd = ['ffmpeg','-y','-v','error','-f','concat','-safe','0','-i',str(concat),
                       '-t',str(target_seconds),'-c:v','libx264','-preset','veryfast',
                       '-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(output)]
            subprocess.run(cmd,check=True,capture_output=True,timeout=max(900,(target_seconds or 600)*2))
            duration = self._probe(output)
            if target_seconds is not None and not target_seconds - 2 <= duration <= target_seconds + 2:
                output.unlink(missing_ok=True)
                raise RuntimeError(f"Rendered mix duration {duration:.1f}s is outside target {target_seconds}s")
            now = datetime.now(timezone.utc).isoformat()
            with connect() as c:
                c.execute('INSERT INTO compilations(id,title,output_path,duration_seconds,status,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                          (str(uuid.uuid4()),output.stem,str(output),duration,'rendered',
                           json.dumps({'source_count':len(videos),'playlist_count':len(playlist),'target_seconds':target_seconds}),now,now))
        finally:
            concat.unlink(missing_ok=True)
        return str(output)

    def compile_audio_mix(self, output_path, audio_paths, *, target_seconds=1800):
        """Build a continuous 30–60 minute audio mix from approved song files.

        Tracks are repeated in the supplied order as needed and the final pass
        is trimmed to the requested duration. Audio is re-encoded consistently
        rather than stream-copied, so differing source codecs do not break the
        mix.
        """
        target_seconds = int(target_seconds)
        if not 1800 <= target_seconds <= 3600:
            raise ValueError("Music mix duration must be between 1800 and 3600 seconds")
        sources = [Path(p).resolve() for p in audio_paths]
        if len(sources) < 2 or any(not p.is_file() or p.stat().st_size < 1024 for p in sources):
            raise ValueError("A music mix requires at least two valid audio files")
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        durations = [self._probe(p) for p in sources]
        if any(d <= 0 for d in durations):
            raise ValueError("A source track has an invalid duration")
        playlist = []
        total = 0.0
        index = 0
        while total < target_seconds:
            playlist.append(sources[index % len(sources)])
            total += durations[index % len(sources)]
            index += 1
            if index > 500:
                raise ValueError("Unable to construct a bounded mix from the supplied tracks")
        concat = output.parent / (output.stem + ".audio-concat.txt")
        def quote(path):
            return str(path).replace("'", "'\\''")
        concat.write_text("".join(f"file '{quote(p)}'\n" for p in playlist), encoding="utf-8")
        try:
            subprocess.run(
                ['ffmpeg','-y','-v','error','-f','concat','-safe','0','-i',str(concat),
                 '-t',str(target_seconds),'-af','loudnorm=I=-14:TP=-1.0:LRA=11',
                 '-c:a','aac','-b:a','192k','-ar','44100',str(output)],
                check=True,capture_output=True,timeout=max(900,target_seconds*2),
            )
        finally:
            concat.unlink(missing_ok=True)
        actual = self._probe(output)
        if not target_seconds - 2 <= actual <= target_seconds + 2:
            output.unlink(missing_ok=True)
            raise RuntimeError(f"Rendered mix duration {actual:.1f}s is outside target {target_seconds}s")
        return {"audio_path": str(output), "duration_seconds": actual, "source_count": len(sources),
                "playlist_count": len(playlist)}
