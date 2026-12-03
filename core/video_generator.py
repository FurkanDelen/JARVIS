import os,sys,json,shutil,subprocess,tempfile,re
from pathlib import Path
from typing import List,Optional

try:
    from PIL import Image,ImageDraw,ImageFont
    PILLOW_OK=True
except:
    PILLOW_OK=False

OUTPUT_DIR=Path(__file__).parent.parent/"workspace"/"videos"
FRAME_W,FRAME_H,FPS=1280,720,24
FONT_PATH="C:/Windows/Fonts/arial.ttf"
FONT_FALLBACK="C:/Windows/Fonts/tahoma.ttf"
SCENE_COLORS=[(30,30,60),(20,60,40),(60,20,20),(40,20,60),(20,40,60)]
ACCENT_COLORS=[(100,180,255),(100,255,180),(255,150,100),(200,150,255),(150,220,255)]

def find_ffmpeg():
    f=shutil.which("ffmpeg")
    if f: return f
    candidates=[
        str(Path.home() / "ffmpeg" / "ffmpeg-7.1-essentials_build" / "bin" / "ffmpeg.exe"),
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\FFmpeg\bin\ffmpeg.exe",
    ]
    for c in candidates:
        if Path(c).exists(): return c
    return None

def check_dependencies():
    errs=[]
    if not PILLOW_OK: errs.append("Pillow eksik: pip install Pillow")
    if not find_ffmpeg(): errs.append("FFmpeg bulunamadi")
    if errs: raise RuntimeError("\n".join(errs))
    return find_ffmpeg()

class ScriptGenerator:
    def generate(self,topic,scene_count=5):
        try:
            s=self._ollama(topic,scene_count)
            if s: return s
        except: pass
        return self._template(topic,scene_count)

    def _ollama(self,topic,n):
        import urllib.request
        prompt=f'"{topic}" konusu icin {n} sahnelik Turkce video senaryosu yaz. Sadece JSON: [{{"title":"...","text":"max 100 karakter","duration_s":8}}]'
        payload=json.dumps({"model":"qwen2.5:7b-instruct-q4_K_M","prompt":prompt,"stream":False,"options":{"temperature":0.7,"num_predict":600}}).encode()
        req=urllib.request.Request("http://localhost:11434/api/generate",data=payload,headers={"Content-Type":"application/json"})
        with urllib.request.urlopen(req,timeout=60) as r:
            text=json.loads(r.read().decode()).get("response","")
        m=re.search(r'\[.*?\]',text,re.DOTALL)
        if m: return json.loads(m.group(0))[:n]
        return []

    def _template(self,topic,n):
        t=[
            {"title":f"Giris: {topic}","text":f"{topic} hakkinda bilgi edinmek icin hazir misiniz?","duration_s":6},
            {"title":"Tanim","text":f"{topic} gunumuzde onemli bir kavramdir.","duration_s":8},
            {"title":"Detaylar","text":f"{topic} konusunu anlamak icin temel kavramlara bakalim.","duration_s":8},
            {"title":"Onemli Noktalar","text":f"{topic} ile ilgili bilmeniz gereken noktalar.","duration_s":8},
            {"title":"Sonuc","text":f"{topic} hakkinda daha fazla bilgi icin arastirmayi surdurun!","duration_s":6},
        ]
        return t[:n]

class SceneRenderer:
    def __init__(self):
        self.f_title=self._font(48)
        self.f_text=self._font(32)
        self.f_small=self._font(22)

    def _font(self,size):
        for p in [FONT_PATH,FONT_FALLBACK]:
            try: return ImageFont.truetype(p,size)
            except: pass
        return ImageFont.load_default()

    def render_scene_frames(self,scene,idx,out_dir,fps=FPS):
        total=int(scene.get("duration_s",8)*fps)
        bg=SCENE_COLORS[idx%len(SCENE_COLORS)]
        ac=ACCENT_COLORS[idx%len(ACCENT_COLORS)]
        frames=[]
        for i in range(total):
            t=i/total
            img=self._frame(scene,idx,t,bg,ac)
            p=out_dir/f"s{idx:03d}f{i:05d}.png"
            img.save(str(p))
            frames.append(p)
        return frames

    def _frame(self,scene,idx,t,bg,ac):
        img=Image.new("RGB",(FRAME_W,FRAME_H),bg)
        draw=ImageDraw.Draw(img)
        for y in range(0,FRAME_H,4):
            r2=y/FRAME_H
            c=(int(bg[0]*(1-r2*0.3)),int(bg[1]*(1-r2*0.3)),min(255,int(bg[2]+50*r2)))
            draw.line([(0,y),(FRAME_W,y)],fill=c)
        for x in range(0,FRAME_W,80):
            a=int(15+10*abs(((x/80+t*2)%2)-1))
            draw.line([(x,0),(x,FRAME_H)],fill=(ac[0]//3,ac[1]//3,ac[2]//3))
        draw.ellipse([15,15,65,65],fill=ac)
        draw.text((28,25),str(idx+1),fill=(0,0,0),font=self.f_small)
        self._tc(draw,scene.get("title",""),FRAME_H//3,self.f_title,ac,min(1.0,t*5))
        ta=min(1.0,max(0,(t-0.2)/0.25))
        ty=int(FRAME_H//2+60+(1-ta)*80)
        self._tc(draw,scene.get("text",""),ty,self.f_text,(220,220,220),ta)
        draw.rectangle([0,FRAME_H-8,int(FRAME_W*t),FRAME_H],fill=ac)
        draw.rectangle([0,FRAME_H-55,FRAME_W,FRAME_H-10],fill=(0,0,0))
        self._tc(draw,scene.get("text",""),FRAME_H-40,self.f_small,(255,255,255),1.0)
        return img

    def _tc(self,draw,text,y,font,color,alpha=1.0,max_w=FRAME_W-80):
        if not text or alpha<=0: return
        c=(int(color[0]*alpha),int(color[1]*alpha),int(color[2]*alpha))
        words=text.split()
        lines,cur=[],""
        for w in words:
            t2=(cur+" "+w).strip()
            try: bw=draw.textbbox((0,0),t2,font=font)[2]
            except: bw=len(t2)*18
            if bw<=max_w: cur=t2
            else:
                if cur: lines.append(cur)
                cur=w
        if cur: lines.append(cur)
        try: lh=draw.textbbox((0,0),"Ag",font=font)[3]+6
        except: lh=36
        sy=y-len(lines)*lh//2
        for i,line in enumerate(lines):
            try: bw=draw.textbbox((0,0),line,font=font)[2]
            except: bw=len(line)*18
            draw.text(((FRAME_W-bw)//2,sy+i*lh),line,fill=c,font=font)


class VideoAssembler:
    def __init__(self):
        self.ffmpeg=find_ffmpeg()
        if not self.ffmpeg: raise RuntimeError("FFmpeg bulunamadi!")

    def assemble(self,frame_dir,output_path,fps=FPS):
        output_path.parent.mkdir(parents=True,exist_ok=True)
        frames=sorted(frame_dir.glob("s*f*.png"))
        if not frames: raise RuntimeError("Frame bulunamadi!")
        lf=frame_dir/"frames.txt"
        with open(lf,"w") as f:
            for fr in frames:
                f.write(f"file '{fr.as_posix()}'\n")
                f.write(f"duration {1/fps:.6f}\n")
        cmd=[self.ffmpeg,"-y","-f","concat","-safe","0","-i",str(lf),
             "-vf",f"fps={fps},scale={FRAME_W}:{FRAME_H}",
             "-c:v","libx264","-preset","fast","-crf","23","-pix_fmt","yuv420p",str(output_path)]
        r=subprocess.run(cmd,capture_output=True,text=True)
        if r.returncode!=0: raise RuntimeError(f"FFmpeg hata:\n{r.stderr[-600:]}")
        return output_path


def generate_video(topic,output_name=None,scene_count=5):
    check_dependencies()
    if not output_name:
        import time
        safe=re.sub(r'[^\w]','_',topic)[:25]
        output_name=f"{safe}_{int(time.time())}.mp4"
    output_path=OUTPUT_DIR/output_name
    OUTPUT_DIR.mkdir(parents=True,exist_ok=True)
    print(f"Konu: {topic}")
    scenes=ScriptGenerator().generate(topic,scene_count)
    print(f"{len(scenes)} sahne olusturuldu")
    (OUTPUT_DIR/output_name.replace('.mp4','_script.json')).write_text(
        json.dumps(scenes,ensure_ascii=False,indent=2),encoding='utf-8')
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path=Path(tmp)
        renderer=SceneRenderer()
        tf=0
        for i,scene in enumerate(scenes):
            print(f"  Sahne {i+1}/{len(scenes)}: {scene.get('title','')[:40]}")
            tf+=len(renderer.render_scene_frames(scene,i,tmp_path))
        print(f"  {tf} frame uretildi, video birlestiriliyor...")
        result=VideoAssembler().assemble(tmp_path,output_path)
    mb=result.stat().st_size/1024/1024
    print(f"Tamamlandi: {result} ({mb:.1f} MB)")
    return result


if __name__=="__main__":
    topic=" ".join(sys.argv[1:]) if len(sys.argv)>1 else "Python programlama dili nedir"
    try:
        p=generate_video(topic,scene_count=3)
        print(f"Basarili: {p}")
    except Exception as e:
        print(f"Hata: {e}")
        import traceback; traceback.print_exc()
        sys.exit(1)
