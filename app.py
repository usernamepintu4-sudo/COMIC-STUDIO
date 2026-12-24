
import os, sys, re, shutil, subprocess, tempfile, threading
from pathlib import Path
import fitz, cv2, numpy as np
from PIL import Image
from PySide6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QLineEdit,QLabel,QComboBox,QSpinBox,QCheckBox,QFileDialog,QPlainTextEdit,QProgressBar)
from PySide6.QtCore import Signal,QObject

class Events(QObject):
    log=Signal(str)
    progress=Signal(int)
    done=Signal()
    failed=Signal(str)

def executable():
    return shutil.which('ffmpeg')

def panels(page, zoom=2):
    pix=page.get_pixmap(matrix=fitz.Matrix(zoom,zoom),alpha=False)
    rgb=np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width,pix.n)[:,:,:3].copy()
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    ink=cv2.threshold(gray,175,255,cv2.THRESH_BINARY_INV)[1]
    ink=cv2.morphologyEx(ink,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_RECT,(13,13)))
    contours,_=cv2.findContours(ink,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    boxes=[]
    for c in contours:
        x,y,w,h=cv2.boundingRect(c)
        if w*h>rgb.shape[0]*rgb.shape[1]*.045 and w>100 and h>100:
            boxes.append((x,y,x+w,y+h))
    boxes.sort(key=lambda b:(round(b[1]/100),b[0]))
    if len(boxes)<2:
        boxes=[(0,0,rgb.shape[1],rgb.shape[0])]
    return rgb,boxes

def ocr(img,lang):
    import pytesseract
    config='--psm 6'
    text=pytesseract.image_to_string(img,lang=lang,config=config)
    return ' '.join(text.split())

def translate(text, code):
    if code=='en': return text
    import argostranslate.translate as tr
    return tr.translate(text,'en',code)

def voice(text,path,rate,voice_hint):
    import pyttsx3
    engine=pyttsx3.init()
    voices=engine.getProperty('voices')
    if voice_hint:
        for v in voices:
            if voice_hint.lower() in (v.name+' '+v.id).lower():
                engine.setProperty('voice',v.id); break
    engine.setProperty('rate',rate)
    engine.save_to_file(text,path)
    engine.runAndWait()
    engine.stop()
    if not os.path.isfile(path) or os.path.getsize(path)<100: raise RuntimeError('Speech engine did not produce audio. Check installed Windows voices.')

def render(src,out,lang,ocr_lang,voice_hint,rate,music,include_page,events):
    ff=executable()
    if not ff: raise RuntimeError('FFmpeg not found. Install FFmpeg and add it to PATH.')
    if not shutil.which('tesseract'): raise RuntimeError('Tesseract OCR not found. Install it and add it to PATH.')
    doc=fitz.open(src)
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp); clips=[]; counter=0
        for i,page in enumerate(doc):
            rgb,boxes=panels(page)
            if include_page: boxes=[(0,0,rgb.shape[1],rgb.shape[0])]+boxes
            for j,(x1,y1,x2,y2) in enumerate(boxes):
                counter+=1
                crop=rgb[y1:y2,x1:x2]
                if crop.size==0: continue
                events.log.emit(f'Page {i+1}/{len(doc)}, panel {j+1}: extracting text')
                raw=ocr(crop,ocr_lang)
                try: narration=translate(raw,lang) if raw else ''
                except Exception as e: raise RuntimeError(f'Translation unavailable: {e}. Install an Argos English → {lang} model.')
                if not narration: narration='...'
                img=tmp/f'{counter}.png'; Image.fromarray(crop).save(img)
                audio=tmp/f'{counter}.wav'
                if raw: voice(narration,str(audio),rate,voice_hint)
                else:
                    subprocess.run([ff,'-y','-f','lavfi','-i','anullsrc=r=44100:cl=mono','-t','3',str(audio)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                import soundfile as sf
                duration=max(3,float(sf.info(str(audio)).duration)+1)
                clip=tmp/f'{counter}.mp4'
                # Scale/crop fills frame; alternating zoom direction.
                zoom='1+0.0007*on' if counter%2 else '1.10-0.0007*on'
                frames=int(duration*30)
                cmd=[ff,'-y','-loop','1','-i',str(img),'-i',str(audio),'-vf',f'scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,zoompan=z=\\'{zoom}\\':x=\\'iw/2-iw/zoom/2\\':y=\\'ih/2-ih/zoom/2\\':d=1:s=1920x1080:fps=30','-t',str(duration),'-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p','-c:a','aac','-shortest',str(clip)]
                subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
                clips.append(clip)
            events.progress.emit(int((i+1)/len(doc)*90))
        if not clips: raise RuntimeError('No usable panels found.')
        listing=tmp/'clips.txt'
        listing.write_text(''.join("file '"+str(p).replace('\\','/')+"'\n" for p in clips),encoding='utf-8')
        joined=tmp/'joined.mp4'
        subprocess.run([ff,'-y','-f','concat','-safe','0','-i',str(listing),'-c','copy',str(joined)],check=True,stderr=subprocess.PIPE)
        if music:
            subprocess.run([ff,'-y','-i',str(joined),'-stream_loop','-1','-i',music,'-filter_complex','[1:a]volume=0.12[m];[0:a][m]amix=inputs=2:duration=first[a]','-map','0:v','-map','[a]','-c:v','copy','-c:a','aac','-shortest',out],check=True,stderr=subprocess.PIPE)
        else: shutil.copy2(joined,out)
    doc.close()

class App(QWidget):
    def __init__(self):
        super().__init__(); self.setWindowTitle('Comic Cinema Studio — Local Edition'); self.resize(760,650)
        v=QVBoxLayout(self); v.addWidget(QLabel('Comic Cinema Studio | PDF → narrated cinematic MP4'))
        self.src=QLineEdit(); self.out=QLineEdit(); self.music=QLineEdit(); self.voice=QLineEdit()
        def row(label,field,button=None):
            h=QHBoxLayout(); h.addWidget(QLabel(label)); h.addWidget(field)
            if button: h.addWidget(button)
            v.addLayout(h)
        def browse(field,save=False):
            p=(QFileDialog.getSaveFileName(self,'Output','','MP4 (*.mp4)')[0] if save else QFileDialog.getOpenFileName(self,'Select file')[0])
            if p: field.setText(p)
        for label,field,save in [('Comic PDF',self.src,False),('Output MP4',self.out,True),('Background music (optional)',self.music,False)]:
            b=QPushButton('Browse'); b.clicked.connect(lambda checked=False,f=field,s=save:browse(f,s)); row(label,field,b)
        self.lang=QComboBox()
        for name,code in [('English','en'),('Kannada','kn'),('Hindi','hi'),('Tamil','ta'),('Telugu','te'),('Malayalam','ml'),('Spanish','es'),('French','fr')]: self.lang.addItem(name,code)
        self.ocr=QComboBox(); self.ocr.addItems(['eng','eng+kan','eng+hin','eng+tam','eng+tel','eng+mal'])
        self.rate=QSpinBox(); self.rate.setRange(80,250); self.rate.setValue(150)
        self.full=QCheckBox('Include full-page shot before panels')
        row('Narration language',self.lang); row('Source OCR language',self.ocr); row('Voice name hint (optional)',self.voice); row('Speech rate',self.rate); v.addWidget(self.full)
        self.go=QPushButton('Generate video'); v.addWidget(self.go)
        self.progress=QProgressBar(); v.addWidget(self.progress)
        self.log=QPlainTextEdit(); self.log.setReadOnly(True); v.addWidget(self.log)
        self.ev=Events(); self.ev.log.connect(self.log.appendPlainText); self.ev.progress.connect(self.progress.setValue); self.ev.failed.connect(self.failure); self.ev.done.connect(self.finished)
        self.go.clicked.connect(self.start)
    def start(self):
        src=self.src.text(); out=self.out.text()
        if not os.path.isfile(src) or not out: self.failure('Choose an existing PDF and output path.'); return
        if not out.lower().endswith('.mp4'): out+='.mp4'
        args=(src,out,self.lang.currentData(),self.ocr.currentText(),self.voice.text(),self.rate.value(),self.music.text(),self.full.isChecked(),self.ev)
        self.go.setEnabled(False); self.progress.setValue(0)
        def run():
            try: render(*args); self.ev.done.emit()
            except Exception as e: self.ev.failed.emit(str(e))
        threading.Thread(target=run,daemon=True).start()
    def failure(self,msg): self.log.appendPlainText('ERROR: '+msg); self.go.setEnabled(True)
    def finished(self): self.progress.setValue(100); self.log.appendPlainText('Finished.'); self.go.setEnabled(True)
if __name__=='__main__':
    app=QApplication(sys.argv); w=App(); w.show(); sys.exit(app.exec())
