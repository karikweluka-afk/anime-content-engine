"""CUDA-native 2D puppet renderer. No CPU rasterization or encoder fallback."""
from __future__ import annotations
import math, subprocess, tempfile
from pathlib import Path
from app.animation.rigged_2d import normalize_scene

class GPU2DRenderer:
    def __init__(self, *, width=1280, height=720, fps=24, max_scenes=12, device="cuda:0", ffmpeg="ffmpeg"):
        try:
            import torch
        except ImportError as exc:
            raise RuntimeError("GPU animation requires CUDA-enabled PyTorch") from exc
        if not torch.cuda.is_available():
            raise RuntimeError("GPU animation refused: CUDA device unavailable")
        if not str(device).startswith("cuda"):
            raise ValueError("GPU animation requires CUDA")
        self.t=torch; self.device=torch.device(device)
        self.w,self.h,self.fps=int(width),int(height),int(fps); self.max_scenes=int(max_scenes); self.ffmpeg=ffmpeg
        if self.w<320 or self.h<568 or self.w%2 or self.h%2 or not 6<=self.fps<=30:
            raise ValueError("Invalid GPU animation dimensions or frame rate")
        self.y,self.x=torch.meshgrid(torch.arange(self.h,device=self.device,dtype=torch.float32),
            torch.arange(self.w,device=self.device,dtype=torch.float32),indexing="ij")
        self.colors={}
    def color(self,c):
        k=tuple(int(max(0,min(255,v))) for v in c)
        if k not in self.colors: self.colors[k]=self.t.tensor(k,device=self.device,dtype=self.t.float32)
        return self.colors[k]
    def paint(self,m,c): self.frame[m]=self.color(c)
    def rect(self,x1,y1,x2,y2,c):
        self.paint((self.x>=min(x1,x2))&(self.x<=max(x1,x2))&(self.y>=min(y1,y2))&(self.y<=max(y1,y2)),c)
    def circle(self,x,y,r,c,fill=True,thick=4):
        d=self.t.sqrt((self.x-x)**2+(self.y-y)**2)
        self.paint(d<=r if fill else (d>=r-thick)&(d<=r+thick),c)
    def line(self,x1,y1,x2,y2,c,width=5):
        dx,dy=x2-x1,y2-y1
        q=((self.x-x1)*dx+(self.y-y1)*dy)/max(dx*dx+dy*dy,1e-6)
        q=q.clamp(0,1)
        d=self.t.sqrt((self.x-x1-q*dx)**2+(self.y-y1-q*dy)**2)
        self.paint(d<=width/2,c)
    def poly(self,pts,c):
        m=self.t.zeros((self.h,self.w),device=self.device,dtype=self.t.bool)
        for i,(xi,yi) in enumerate(pts):
            xj,yj=pts[i-1]
            m ^= ((yi>self.y)!=(yj>self.y)) & (self.x<(xj-xi)*(self.y-yi)/(yj-yi+1e-7)+xi)
        self.paint(m,c)
    def background(self,kind):
        palettes={"castle":((18,17,29),(49,29,35)),"cathedral":((36,35,48),(111,91,65)),
          "dungeon":((9,12,21),(35,31,42)),"treasury":((32,23,22),(92,59,29)),
          "battlefield":((16,19,30),(68,37,42)),"crypt":((10,16,20),(31,38,43)),
          "village":((25,28,34),(83,65,49)),"forge":((13,13,18),(78,39,26)),
          "war_factory":((10,15,21),(48,53,58)),"siege_engine":((17,17,21),(67,43,32))}
        a,b=palettes.get(kind,palettes["battlefield"])
        ratio=(self.y/max(1,self.h-1)).unsqueeze(-1)
        self.frame=self.color(a).view(1,1,3)*(1-ratio)+self.color(b).view(1,1,3)*ratio
        horizon=self.h*.78; self.rect(0,horizon,self.w,self.h,(20,18,25))
        self.line(0,horizon,self.w,horizon,(91,75,66),max(2,self.w//180))
        for x in (-self.w*.15,self.w*.32,self.w*.79):
            self.rect(x,self.h*.18,x+self.w*.12,horizon,(9,11,18))
            self.poly([(x-self.w*.03,self.h*.20),(x+self.w*.06,self.h*.04),(x+self.w*.17,self.h*.20)],(9,11,18))
        if kind in {"forge","war_factory","siege_engine"}:
            for x,y,r in ((self.w*.16,self.h*.43,self.w*.105),(self.w*.83,self.h*.36,self.w*.13)):
                self.circle(x,y,r,(83,91,99),False,max(3,self.w//55))
                self.circle(x,y,r*.28,(119,62,43),False,max(3,self.w//70))
                for i in range(12):
                    a=i*math.tau/12
                    self.line(x+math.cos(a)*r*.78,y+math.sin(a)*r*.78,
                        x+math.cos(a)*r*1.13,y+math.sin(a)*r*1.13,(83,91,99),max(3,self.w//90))
    def character(self,ch,x,ground,t):
        s=float(ch["scale"]); undead=ch["kind"]=="undead"; action=ch["action"]
        armor=(31,34,42) if undead else (174,177,174); edge=(119,83,150) if undead else (188,158,105)
        bone=(173,165,145); bob=math.sin(t*math.tau*1.5)*7*s
        stride=math.sin(t*math.tau*2)*22*s if action in {"walk","run"} else math.sin(t*math.tau)*4*s
        hip=(x,ground-170*s+bob)
        for sign in (-1,1):
            knee=(x+sign*35*s-stride*.25,ground-85*s+bob); foot=(x+sign*42*s+stride,ground-5*s)
            self.line(*hip,*knee,armor,24*s); self.circle(*knee,13*s,edge)
            self.line(*knee,*foot,bone if undead else armor,18*s); self.circle(*foot,13*s,armor)
        top=ground-335*s+bob
        self.poly([(x-68*s,top),(x-48*s,top-8*s),(x+48*s,top-8*s),(x+68*s,top+55*s),
            (x+48*s,ground-170*s),(x-48*s,ground-170*s)],armor)
        if undead:
            for rib in range(5):
                yy=top+(35+rib*22)*s; self.line(x-42*s,yy,x+42*s,yy+8*s,bone,max(2,5*s))
            self.poly([(x-68*s,top+8*s),(x-125*s,top+75*s),(x-100*s,ground-30*s),(x-45*s,ground-170*s)],(24,20,32))
            self.poly([(x+68*s,top+8*s),(x+125*s,top+75*s),(x+100*s,ground-30*s),(x+45*s,ground-170*s)],(24,20,32))
        hy=ground-390*s+bob*.25
        self.circle(x,hy,48*s,armor)
        self.poly([(x-40*s,hy-24*s),(x-32*s,hy-52*s),(x-15*s,hy-42*s),(x,hy-58*s),
            (x+15*s,hy-42*s),(x+32*s,hy-52*s),(x+40*s,hy-24*s),(x+30*s,hy+28*s),
            (x,hy+48*s),(x-30*s,hy+28*s)],(35,37,44))
        self.poly([(x-32*s,hy-35*s),(x-65*s,hy-92*s),(x-9*s,hy-52*s)],armor)
        self.poly([(x+32*s,hy-35*s),(x+65*s,hy-92*s),(x+9*s,hy-52*s)],armor)
        self.line(x-27*s,hy-5*s,x-8*s,hy-1*s,(174,26,40),max(3,6*s))
        self.line(x+8*s,hy-1*s,x+27*s,hy-5*s,(174,26,40),max(3,6*s))
        sy=ground-320*s+bob; la,ra=-.45,.55
        if action in {"attack","run"}: ra=-1.75+math.sin(t*math.tau*2)*.65; la=.95+math.sin(t*math.tau*2)*.25
        elif action=="cast": ra=-2.65+math.sin(t*2)*.12; la=-1.8
        elif action in {"victory","point"}: ra=-2.55; la=-2.35 if action=="victory" else .65
        hands=[]
        for side,a in ((-1,la),(1,ra)):
            sx=x+side*59*s; ex=sx+math.sin(a)*105*s*.52; ey=sy+math.cos(a)*105*s*.52
            hx=sx+math.sin(a)*105*s; hy2=sy+math.cos(a)*105*s
            self.line(sx,sy,ex,ey,armor,27*s); self.line(ex,ey,hx,hy2,armor,21*s); hands.append((hx,hy2))
        if undead or ch["kind"]=="knight":
            hx,hy2=hands[1]; a=ra-.35; tip=(hx+math.sin(a)*205*s,hy2+math.cos(a)*205*s)
            base=(hx+math.sin(a)*24*s,hy2+math.cos(a)*24*s); px,py=math.cos(a)*29*s,-math.sin(a)*29*s
            self.poly([(base[0]-px,base[1]-py),tip,(base[0]+px,base[1]+py)],(58,63,70))
            self.line(*base,*tip,(190,194,196),max(2,4*s))
            self.line(hx-math.cos(a)*35*s,hy2+math.sin(a)*35*s,
                hx+math.cos(a)*35*s,hy2-math.sin(a)*35*s,edge,10*s)
    def frame_bytes(self,scene,t):
        self.background(scene["background"])
        pos={"left":self.w*.32,"center":self.w*.5,"right":self.w*.68}
        undead=[pos[c["position"]] for c in scene["characters"] if c["kind"]=="undead"]
        holy=[pos[c["position"]] for c in scene["characters"] if c["kind"]!="undead"]
        for i,ch in enumerate(scene["characters"]):
            x=pos[ch["position"]]
            if len(scene["characters"])>1 and ch["position"]=="center": x+=(i-(len(scene["characters"])-1)/2)*self.w*.16
            self.character(ch,x,self.h*.83,t)
        effects=" ".join(scene["effects"]+[scene["action_text"].lower()])
        if any(w in effects for w in ("holy","radiant","divine","judgement","smite")):
            self.circle(holy[0] if holy else self.w*.68,self.h*.43,self.w*(.12+.025*math.sin(t*8)),(255,224,143),False,max(3,self.w//100))
        if any(w in effects for w in ("necrom","soul","grave","decay","violet","curse")):
            self.circle(undead[0] if undead else self.w*.32,self.h*.45,self.w*(.13+.035*math.sin(t*6)),(137,83,190),False,max(3,self.w//90))
        if scene["dialogue"]: self.rect(self.w*.07,self.h*.09,self.w*.93,self.h*.18,(12,12,18))
        if scene["camera"] in {"shake","pan_left","pan_right"}:
            shift=int(math.sin(t*(55 if scene["camera"]=="shake" else math.pi))*self.w*(.009 if scene["camera"]=="shake" else .035))
            self.frame=self.t.roll(self.frame,shifts=shift if scene["camera"]!="pan_left" else -shift,dims=1)
        return self.frame.clamp(0,255).byte().contiguous().cpu().numpy().tobytes()
    def render(self,*,scenes,audio,output,target_seconds=180,subtitle_path=None):
        if not scenes or not isinstance(scenes,(list,tuple)) or len(scenes)>self.max_scenes: raise ValueError(f"GPU animation requires 1-{self.max_scenes} scenes")
        specs=[normalize_scene(s) for s in scenes]; target=float(target_seconds)
        if not math.isfinite(target) or not 5<=target<=180: raise ValueError("Animation duration must be 5-180 seconds")
        audio,output=Path(audio),Path(output)
        if not audio.is_file() or audio.stat().st_size<100: raise ValueError("Animation audio is missing")
        if subtitle_path is not None and not Path(subtitle_path).is_file(): raise ValueError("Subtitle file is missing")
        enc=subprocess.run([self.ffmpeg,"-hide_banner","-encoders"],capture_output=True,text=True)
        if enc.returncode or "h264_nvenc" not in enc.stdout: raise RuntimeError("GPU animation requires h264_nvenc; CPU fallback is disabled")
        output.parent.mkdir(parents=True,exist_ok=True); total=round(target*self.fps)
        weights=[s["duration_seconds"] for s in specs]; counts=[max(1,round(total*w/sum(weights))) for w in weights]
        while sum(counts)>total:
            i=max(range(len(counts)),key=counts.__getitem__)
            if counts[i]>1: counts[i]-=1
            else: break
        while sum(counts)<total: counts[max(range(len(weights)),key=weights.__getitem__)]+=1
        temp=output.with_name(output.stem+".partial"+output.suffix)
        cmd=[self.ffmpeg,"-y","-f","rawvideo","-vcodec","rawvideo","-pix_fmt","rgb24","-s",f"{self.w}x{self.h}",
          "-r",str(self.fps),"-i","-","-i",str(audio),"-map","0:v:0","-map","1:a:0","-shortest",
          "-c:v","h264_nvenc","-preset","p4","-cq","23","-pix_fmt","yuv420p","-c:a","aac","-b:a","160k","-movflags","+faststart"]
        if subtitle_path is not None:
            sub=str(Path(subtitle_path).resolve()).replace("\\","\\\\").replace(":","\\:").replace("'","\\'")
            cmd += ["-vf",f"subtitles=filename='{sub}':force_style='FontName=DejaVu Sans,FontSize=18,Outline=2,Shadow=1,MarginV=110,Alignment=2'"]
        cmd += [str(temp)]
        try:
            with tempfile.TemporaryFile() as err:
                proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=err)
                try:
                    for scene,n in zip(specs,counts):
                        for i in range(n):
                            data=self.frame_bytes(scene,i/max(1,n-1))
                            fade=min(1.0,i/max(1,int(self.fps*.18)),(n-1-i)/max(1,int(self.fps*.18)))
                            if fade<1:
                                tensor=self.t.frombuffer(bytearray(data),dtype=self.t.uint8).to(self.device).view(self.h,self.w,3).float()*fade
                                data=tensor.byte().cpu().numpy().tobytes()
                            proc.stdin.write(data)
                    proc.stdin.close(); code=proc.wait(timeout=max(120,target*12))
                except Exception: proc.kill(); proc.wait(); raise
                if code:
                    err.seek(0); raise RuntimeError("NVENC render failed: "+err.read()[-4000:].decode("utf-8","replace"))
            if not temp.is_file() or temp.stat().st_size<1024: raise RuntimeError("GPU renderer produced empty output")
            temp.replace(output)
        finally: temp.unlink(missing_ok=True)
        return output
