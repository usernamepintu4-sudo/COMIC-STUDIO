import base64, hashlib, io, json, math, os, random, re, subprocess, sys, urllib.request, wave
from pathlib import Path
import imageio_ffmpeg, pypdfium2
import numpy as np
from kokoro_onnx import Kokoro
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
from pypdf import PdfReader

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STYLES = {"Graphic novel": "realistic graphic novel", "Dark comic": "dark noir comic art",
          "Superhero": "bold cinematic superhero comic", "Anime": "anime",
          "3D movie": "3D animated movie still", "Traditional": "traditional inked comic"}

def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, creationflags=FLAGS, **kw)
    if r.returncode: raise RuntimeError(r.stderr.decode(errors="ignore")[-800:])

def bubbles(path):
    """Cut out speech bubbles and caption boxes (enclosed near-white shapes), in reading order."""
    img = Image.open(path).convert("RGB")
    k = 500 / img.width
    small = img.resize((500, max(1, int(img.height * k))))
    w, h = small.size
    light = bytearray(min(p) > 205 for p in small.getdata())
    found = []
    for start in range(w * h):
        if not light[start]: continue
        light[start] = 0
        stack, rows, count, edge = [start], {}, 0, False
        while stack:
            i = stack.pop(); y, x = divmod(i, w); count += 1
            if x in (0, w-1) or y in (0, h-1): edge = True
            lo, hi = rows.get(y, (x, x)); rows[y] = (min(lo, x), max(hi, x))
            for j, ok in ((i-1, x > 0), (i+1, x < w-1), (i-w, y > 0), (i+w, y < h-1)):
                if ok and light[j]: light[j] = 0; stack.append(j)
        if edge or not 0.003*w*h < count < 0.2*w*h: continue
        x0, x1 = min(r[0] for r in rows.values()), max(r[1] for r in rows.values())
        y0, y1 = min(rows), max(rows)
        if count < 0.4 * (x1-x0+1) * (y1-y0+1): continue
        if count < 0.65 * sum(hi-lo+1 for lo, hi in rows.values()): continue  # bubbles are mostly plain white
        mask = Image.new("L", small.size)
        d = ImageDraw.Draw(mask)
        for y, (lo, hi) in rows.items(): d.line([(lo, y), (hi, y)], fill=255)
        box = (int(x0/k), int(y0/k), int((x1+1)/k), int((y1+1)/k))
        crop = img.crop(box).convert("L")
        clean = Image.new("L", crop.size, 255)
        clean.paste(crop, mask=mask.resize(img.size).crop(box))
        clean = ImageOps.expand(clean.resize((clean.width*2, clean.height*2), Image.LANCZOS), 20, 255)
        found.append((y0, x0, y1, clean))
    found.sort(key=lambda f: f[0])
    ordered, row = [], []
    for f in found:
        if row and f[0] > row[0][2]:
            ordered += sorted(row, key=lambda r: r[1]); row = []
        row.append(f)
    ordered += sorted(row, key=lambda r: r[1])
    return [f[3] for f in ordered]

def ocr_page(path):
    parts = []
    for n, img in enumerate(bubbles(path)):
        p = Path(path).with_name(f"bubble{n}.png"); img.save(p)
        t = ocr(p, "6").strip("-_|~ ")
        if not re.search(r"[A-Za-z]{2}", t): continue
        parts.append(t if t[-1] in ".!?" else t + ".")
    return " ".join(parts) or ocr(path, "3")

def ocr(path, mode):
    exe = Path(sys.executable).parent / "tesseract" / "tesseract.exe"
    r = subprocess.run([str(exe) if exe.exists() else "tesseract", str(path), "stdout", "-l", "eng", "--psm", mode, "-c", "tessedit_create_tsv=1"],
                       capture_output=True, creationflags=FLAGS)
    if r.returncode: raise RuntimeError("Text reading (OCR) failed: " + r.stderr.decode(errors="ignore")[-300:])
    words = []
    for row in r.stdout.decode("utf-8", errors="ignore").splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 12 or float(c[10]) < 60: continue  # skip uncertain guesses
        w = c[11].strip()
        if w and not re.search(r"[\[\]{}<>|\\=~_@#^]", w): words.append(w)
    text = " ".join(words)
    letters = re.sub(r"[^A-Za-z]", "", text)
    short = {"I", "A", "OH", "NO", "GO", "OK", "WE", "IT", "IS", "YES", "WOW", "HI"}
    if len(letters) <= 3 and letters.isupper() and letters not in short: return ""
    return text if letters else ""

def panels(path):
    """Boxes of comic panels separated by white gutters, in reading order."""
    img = Image.open(path).convert("RGB")
    k = 300 / img.width
    small = img.resize((300, max(1, int(img.height * k))))
    w, h = small.size
    ink = bytearray(min(p) < 225 for p in small.getdata())
    found = []
    for start in range(w * h):
        if not ink[start]: continue
        ink[start] = 0
        stack, x0, y0, x1, y1 = [start], w, h, 0, 0
        while stack:
            i = stack.pop(); y, x = divmod(i, w)
            x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
            for j, ok in ((i-1, x > 0), (i+1, x < w-1), (i-w, y > 0), (i+w, y < h-1)):
                if ok and ink[j]: ink[j] = 0; stack.append(j)
        if x1-x0 > .25*w and y1-y0 > .12*h: found.append((y0, x0, y1, x1))
    found.sort()
    ordered, row = [], []
    for f in found:
        if row and f[0] > (row[0][0] + row[0][2]) / 2:
            ordered += sorted(row, key=lambda r: r[1]); row = []
        row.append(f)
    ordered += sorted(row, key=lambda r: r[1])
    return [(int(x0/k), int(y0/k), int((x1+1)/k), int((y1+1)/k)) for y0, x0, y1, x1 in ordered]

def import_pdf(pdf, folder):
    """Return (scene text, {page: image path}). Pages without selectable text are read with OCR."""
    out, images = [], {}
    doc = pypdfium2.PdfDocument(pdf)
    for n, page in enumerate(PdfReader(pdf).pages, 1):
        p = Path(folder) / f"page{n}.png"
        doc[n-1].render(scale=2.5).to_pil().convert("RGB").save(p)
        images[str(n)] = str(p)
        text = " ".join((page.extract_text() or "").split())
        boxes = panels(p) if len(text) < 20 else []
        if len(boxes) > 1:
            page_img = Image.open(p)
            for m, box in enumerate(boxes, 1):
                c = Path(folder) / f"page{n}_{m}.png"
                page_img.crop(box).save(c)
                images[f"{n}.{m}"] = str(c)
                out.append(f"[p{n}.{m}] {ocr_page(c)}".strip())
            continue
        if len(text) < 20: text = ocr_page(p) or text
        chunk = ""
        for s in re.split(r"(?<=[.!?])\s+", text):
            if chunk and len(chunk) + len(s) > 260:
                out.append(f"[p{n}] {chunk}"); chunk = ""
            chunk = f"{chunk} {s}".strip()
        if chunk: out.append(f"[p{n}] {chunk}")
    doc.close()
    return "\n\n".join(out), images

_tts = None

# tag: (speed, pitch, volume, pause after a sentence)
MOODS = {"calm": (0.92, 1.0, 0.85, 0.5), "happy": (1.04, 1.05, 0.95, 0.35), "excited": (1.13, 1.09, 1.0, 0.25),
         "sad": (0.80, 0.94, 0.7, 0.8), "scared": (1.12, 1.07, 0.7, 0.35), "angry": (1.06, 0.95, 1.0, 0.3),
         "whisper": (0.85, 0.98, 0.35, 0.55)}
# character tag: (Kokoro voice, pitch)
CAST = {"girl": ("af_bella", 1.15), "boy": ("am_puck", 1.14), "woman": ("af_sarah", 1.0),
        "man": ("am_michael", 0.96), "oldman": ("am_onyx", 0.90), "robot": ("am_puck", 1.08)}
FX = ["zoomin", "zoomout", "panleft", "panright", "shake", "flash", "rain", "snow", "sparkle"]
TAG = r"\[(?:pause(?:\s+[\d.]+)?|" + "|".join([*MOODS, *CAST, *FX, "narrator"]) + r")\]"

def plain(text):
    """Text for the subtitle: without voice tags and stretch marks."""
    return " ".join(re.sub(TAG, " ", text, flags=re.I).replace("*", "").split())

def speak(text, wav, voice, rate):
    """Neural narration (Kokoro, offline) with moods, pauses and stretched words."""
    global _tts
    if _tts is None:
        base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).parent / "voices"
        _tts = Kokoro(str(base / "kokoro-v1.0.onnx"), str(base / "voices-v1.0.bin"))
    name = "am_michael" if voice == "Male" else "af_heart"
    narrator, who, sr, mood, parts = name, None, 24000, None, [np.zeros(2400, np.float32)]
    silence = lambda sec: np.zeros(int(sr * sec), np.float32)
    for token in re.split("(" + TAG + r"|\*[^*]+\*)", text, flags=re.I):
        if re.fullmatch(TAG, token, re.I):
            words = token[1:-1].lower().split()
            if words[0] in FX: continue  # picture effect, handled by render
            if words[0] in CAST: who = words[0]
            elif words[0] == "narrator": who = None
            elif words[0] != "pause": mood = words[0]
            else:
                try: parts.append(silence(min(float(words[1]), 5)))
                except (IndexError, ValueError): parts.append(silence(0.8))
            continue
        stretch = len(token) > 2 and token[0] == token[-1] == "*"
        for line in re.split(r"(?<=[.!?\u2026\u2014])\s+", token.strip("* ")):
            if not re.search(r"[A-Za-z0-9]", line): continue
            if line.isupper(): line = line.capitalize()
            trail = line.endswith(("...", "\u2026", "\u2014"))
            auto = (0.85, 0.98, 0.9, 0.8) if trail else (1.06, 1.04, 1.0, 0.35) if line.endswith("!") else (0.95, 1.0, 0.9, 0.45)
            speed, pitch, volume, gap = MOODS[mood] if mood else auto
            name, char_pitch = CAST[who] if who else (narrator, 1.0)
            pitch *= char_pitch
            if stretch: speed, gap = speed * 0.65, 0.15
            speed = min(2.0, max(0.5, speed * (1 + rate * 0.04) / pitch))
            audio, sr = _tts.create(line, voice=name, speed=speed, lang="en-us")
            # resampling shifts the pitch; the speed above was adjusted to make up for it
            audio = np.interp(np.arange(0, len(audio), pitch), np.arange(len(audio)), audio)
            if who == "robot":  # a very short echo gives a metallic sound
                d = int(sr * 0.006)
                audio = (np.pad(audio, (0, d)) + 0.7 * np.pad(audio, (d, 0))) / 1.5
            parts += [audio.astype(np.float32) * volume, silence(gap)]
    data = (np.clip(np.concatenate(parts), -1, 1) * 32767).astype("<i2")
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(data.tobytes())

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
    if text: d.rectangle([w*.05, top-10, w*.95, top+lh*len(lines)+10], (0, 0, 0, 190))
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
        m = re.match(r"\[p([\d.]+)\]\s*", block)
        page, text = (m[1], block[m.end():]) if m else ("", block)
        src = project.get("images", {}).get(page)
        key = hashlib.sha1(json.dumps(["fx1", block, src, size] + [project.get(k) for k in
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
        back.save(pic); caption(plain(text), size, cap)
        speak(text, wav, project.get("voice", "Female"), project.get("rate", 0))
        with wave.open(str(wav)) as a: dur = max(a.getnframes()/a.getframerate() + .5, 2.5)
        fps = 30; n = round(dur*fps); tmp = work / f"{key}.part.mp4"
        over = Image.open(cap); w, h = size
        tags = {m.lower() for m in re.findall(r"\[(\w+)\]", text)}
        moves = ["zoomin", "panright", "zoomout", "panleft"]
        move = next((m for m in moves if m in tags), moves[i % 4])
        rnd = random.Random(i); dots = [(rnd.random(), rnd.random(), rnd.random()) for _ in range(160)]
        with open(work / "ffmpeg.log", "wb") as log:
            enc = subprocess.Popen([ff, "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps),
                "-i", "-", "-i", str(wav), "-af", "apad", "-t", f"{n/fps:.4f}", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "44100", "-ac", "2", str(tmp)],
                stdin=subprocess.PIPE, stderr=log, creationflags=FLAGS)
            for f in range(n):
                if stop(): enc.kill(); enc.wait(); raise RuntimeError("Cancelled. Export again to resume.")
                t = f / max(n-1, 1); t = t*t*(3-2*t)  # ease in and out
                sec = f / fps
                if move.startswith("pan"):
                    zoom = 1.12; fx = t if move == "panright" else 1 - t; fy = .5
                else:
                    zoom = 1 + .12 * (t if move == "zoomin" else 1 - t); fx = fy = .5
                if "shake" in tags and sec < .8:
                    zoom = max(zoom, 1.08); k = 1 - sec / .8
                    fx += .5 * k * math.sin(sec * 55); fy += .5 * k * math.cos(sec * 47)
                cw, ch = w/zoom, h/zoom
                x, y = (w-cw) * min(1, max(0, fx)), (h-ch) * min(1, max(0, fy))
                # fractional crop box: moves by less than a pixel, so no shaking
                frame = back.resize(size, Image.BICUBIC, box=(x, y, x+cw, y+ch))
                d = ImageDraw.Draw(frame, "RGBA")
                for px, py, v in dots:
                    if "rain" in tags:
                        rx, ry = px*w, (py*h + sec*h*(1.1 + v*.5)) % h
                        d.line([(rx, ry), (rx - h*.008, ry + h*.035)], fill=(200, 220, 255, 140), width=2)
                    if "snow" in tags:
                        r = h * (.002 + v*.004)
                        sx, sy = px*w + math.sin(sec*1.5 + v*9)*h*.02, (py*h + sec*h*(.08 + v*.1)) % h
                        d.ellipse([sx-r, sy-r, sx+r, sy+r], fill=(255, 255, 255, 210))
                for px, py, v in dots[:40] if "sparkle" in tags else []:
                    glow = max(0, math.sin(sec*4 + v*20))
                    r, sx, sy = h*.018*glow, px*w, py*h
                    d.line([(sx-r, sy), (sx+r, sy)], fill=(255, 245, 190, int(255*glow)), width=2)
                    d.line([(sx, sy-r), (sx, sy+r)], fill=(255, 245, 190, int(255*glow)), width=2)
                if "flash" in tags and sec < .4:
                    frame = Image.blend(frame, Image.new("RGB", size, "white"), 1 - sec/.4)
                frame.paste(over, (0, 0), over)
                fade = min(1, (f+1) / 8, (n-f) / 8)  # soft fade between scenes
                if fade < 1: frame = frame.point([int(p*fade) for p in range(256)] * 3)
                enc.stdin.write(frame.tobytes())
            enc.stdin.close()
            if enc.wait(): raise RuntimeError("Video encoding failed. See ffmpeg.log in the .cache folder.")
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
