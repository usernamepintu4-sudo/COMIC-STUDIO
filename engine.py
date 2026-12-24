import base64, hashlib, io, json, os, re, subprocess, sys, urllib.request, wave
from pathlib import Path
import imageio_ffmpeg, pypdfium2
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
from pypdf import PdfReader

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STYLES = {"Graphic novel": "realistic graphic novel", "Dark comic": "dark noir comic art",
          "Superhero": "bold cinematic superhero comic", "Anime": "anime",
          "3D movie": "3D animated movie still", "Traditional": "traditional inked comic"}

def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, creationflags=FLAGS, **kw)
    if r.returncode: raise RuntimeError(r.stderr.decode(errors="ignore")[-800:])

def ocr(path):
    exe = Path(sys.executable).parent / "tesseract" / "tesseract.exe"
    r = subprocess.run([str(exe) if exe.exists() else "tesseract", str(path), "stdout", "-l", "eng"],
                       capture_output=True, creationflags=FLAGS)
    if r.returncode: raise RuntimeError("Text reading (OCR) failed: " + r.stderr.decode(errors="ignore")[-300:])
    lines = r.stdout.decode("utf-8", errors="ignore").splitlines()
    return " ".join(l.strip() for l in lines if re.search(r"[A-Za-z]{2}", l))

def import_pdf(pdf, folder):
    """Return (scene text, {page: image path}). Pages without selectable text are read with OCR."""
    out, images = [], {}
    doc = pypdfium2.PdfDocument(pdf)
    for n, page in enumerate(PdfReader(pdf).pages, 1):
        p = Path(folder) / f"page{n}.png"
        doc[n-1].render(scale=2.5).to_pil().convert("RGB").save(p)
        images[str(n)] = str(p)
        text = " ".join((page.extract_text() or "").split())
        if len(text) < 20: text = ocr(p) or text
        chunk = ""
        for s in re.split(r"(?<=[.!?])\s+", text):
            if chunk and len(chunk) + len(s) > 260:
                out.append(f"[p{n}] {chunk}"); chunk = ""
            chunk = f"{chunk} {s}".strip()
        if chunk: out.append(f"[p{n}] {chunk}")
    doc.close()
    return "\n\n".join(out), images

def speak(text, wav, voice, rate):
    if os.name != "nt":  # development only: silence
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(bytes(88200))
        return
    txt = Path(wav).with_suffix(".txt"); txt.write_text(text, encoding="utf-8")
    ps = ("Add-Type -AssemblyName System.Speech;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
          "$s.SelectVoiceByHints($env:V);$s.Rate=[int]$env:R;$s.SetOutputToWaveFile($env:O);"
          "$s.Speak([IO.File]::ReadAllText($env:T,[Text.Encoding]::UTF8));$s.Dispose()")
    run(["powershell", "-NoProfile", "-Command", ps],
        env={**os.environ, "V": voice, "R": str(rate), "O": str(wav), "T": str(txt)})

def ai_image(prompt, url):
    body = json.dumps({"prompt": prompt, "seed": 1234, "width": 768, "height": 432, "steps": 25}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/sdapi/v1/txt2img", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=1800) as r:
        return Image.open(io.BytesIO(base64.b64decode(json.load(r)["images"][0])))

def font(size):
    for f in ("Nirmala.ttc", "Nirmala.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try: return ImageFont.truetype(f, size)
        except OSError: pass
    return ImageFont.load_default()

def caption(text, size, path):
    w, h = size; layer = Image.new("RGBA", size); d = ImageDraw.Draw(layer); f = font(h//28)
    lines, line = [], ""
    for word in text.split():
        t = f"{line} {word}".strip()
        if line and d.textlength(t, font=f) > w*.86: lines.append(line); line = word
        else: line = t
    lines.append(line); lh = h//22; top = h - lh*len(lines) - h//18
    d.rectangle([w*.05, top-10, w*.95, top+lh*len(lines)+10], (0, 0, 0, 190))
    for i, l in enumerate(lines): d.text((w*.07, top+i*lh), l, font=f, fill="white")
    layer.save(path)

def render(project, out, progress=lambda m: None, stop=lambda: False):
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    work = Path(out).with_suffix(".cache"); work.mkdir(exist_ok=True)
    size = (1920, 1080) if project.get("res") == "1080p" else (1280, 720)
    blocks = [b.strip() for b in project["scenes"].split("\n\n") if b.strip()]
    if not blocks: raise ValueError("No scenes to render. Import a PDF with selectable text.")
    clips = []
    for i, block in enumerate(blocks):
        if stop(): raise RuntimeError("Cancelled. Export again to resume.")
        progress(f"Scene {i+1}/{len(blocks)}")
        m = re.match(r"\[p(\d+)\]\s*", block)
        page, text = (m[1], block[m.end():]) if m else ("", block)
        src = project.get("images", {}).get(page)
        key = hashlib.sha1(json.dumps([block, src, size] + [project.get(k) for k in
              ("style", "characters", "sd", "voice", "rate")]).encode()).hexdigest()[:16]
        clip = work / f"{key}.mp4"; clips.append(clip)
        if clip.exists(): continue
        if project.get("sd"):
            cast = [c for c in project.get("characters", "").splitlines()
                    if c.split(":")[0].strip() and c.split(":")[0].strip().lower() in text.lower()]
            img = ai_image(f"{STYLES[project.get('style', 'Graphic novel')]}, {'; '.join(cast)}, {text}", project["sd"])
        elif src: img = Image.open(src)
        else: img = Image.new("RGB", size, (25, 30, 55))
        img = img.convert("RGB")
        back = ImageOps.fit(img, size).filter(ImageFilter.GaussianBlur(25))
        fg = ImageOps.contain(img, size); back.paste(fg, ((size[0]-fg.width)//2, (size[1]-fg.height)//2))
        pic, cap, wav = (work / f"{key}{e}" for e in (".png", "_c.png", ".wav"))
        back.save(pic); caption(text, size, cap)
        speak(text, wav, project.get("voice", "Female"), project.get("rate", 0))
        with wave.open(str(wav)) as a: dur = a.getnframes()/a.getframerate() + .5
        n = int(dur*25) + 1; z = "min(zoom+0.0006,1.15)" if i % 2 == 0 else f"1.15-0.15*on/{n}"
        tmp = work / f"{key}.part.mp4"
        run([ff, "-y", "-i", str(pic), "-i", str(cap), "-i", str(wav), "-filter_complex",
             f"[0]scale={size[0]*2}:-2,zoompan=z='{z}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={n}:s={size[0]}x{size[1]}:fps=25[v];[v][1]overlay,format=yuv420p[o]",
             "-map", "[o]", "-map", "2:a", "-af", "apad", "-t", f"{dur:.2f}", "-c:v", "libx264", "-preset", "veryfast",
             "-c:a", "aac", "-ar", "44100", "-ac", "2", str(tmp)])
        tmp.replace(clip)
    lst = work / "list.txt"; lst.write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    joined = work / "joined.mp4"
    run([ff, "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])
    if project.get("music"):
        run([ff, "-y", "-i", str(joined), "-stream_loop", "-1", "-i", project["music"], "-filter_complex",
             "[1:a]volume=0.15[m];[0:a][m]amix=inputs=2:duration=first[a]", "-map", "0:v", "-map", "[a]",
             "-c:v", "copy", "-c:a", "aac", str(out)])
    else: joined.replace(out)
    progress("Done")
