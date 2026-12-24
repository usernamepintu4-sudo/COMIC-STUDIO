import json, sys, tempfile, threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import engine

NAME = "Cinematic Comic Studio V2"

def main():
    root = tk.Tk(); root.title(NAME); root.geometry("980x680")
    data = Path.home() / "ComicStudio"; data.mkdir(exist_ok=True)
    images, status, stop, busy = {}, tk.StringVar(value="Import a PDF to begin."), threading.Event(), [False]
    state = {"msg": None, "error": None}
    bar, opts = ttk.Frame(root, padding=6), ttk.Frame(root, padding=6)
    bar.pack(fill="x"); opts.pack(fill="x")
    def choice(label, values):
        v = tk.StringVar(value=values[0]); ttk.Label(opts, text=label).pack(side="left", padx=4)
        ttk.Combobox(opts, textvariable=v, values=values, width=14, state="readonly").pack(side="left")
        return v
    style = choice("AI style", list(engine.STYLES)); voice = choice("Voice", ["Female", "Male"])
    res = choice("Size", ["720p", "1080p"])
    rate, sd, music = tk.IntVar(), tk.StringVar(), tk.StringVar()
    ttk.Label(opts, text="Speed").pack(side="left", padx=4)
    ttk.Spinbox(opts, from_=-10, to=10, textvariable=rate, width=4).pack(side="left")
    row = ttk.Frame(root, padding=6); row.pack(fill="x")
    ttk.Label(row, text="Local Stable Diffusion URL (optional)").pack(side="left")
    ttk.Entry(row, textvariable=sd, width=30).pack(side="left", padx=6)
    ttk.Label(root, text="Characters, one per line (Name: face, hair, clothes)").pack(anchor="w", padx=6)
    cast = tk.Text(root, height=5); cast.pack(fill="x", padx=6)
    ttk.Label(root, text="Storyboard: edit freely, blank line between scenes, [p3] uses the picture from page 3").pack(anchor="w", padx=6)
    scenes = tk.Text(root, wrap="word", undo=True); scenes.pack(fill="both", expand=True, padx=6)
    ttk.Label(root, textvariable=status, padding=6).pack(anchor="w")

    def project():
        return dict(scenes=scenes.get("1.0", "end").strip(), characters=cast.get("1.0", "end").strip(),
                    images=dict(images), style=style.get(), voice=voice.get(), res=res.get(),
                    rate=rate.get(), sd=sd.get().strip(), music=music.get())
    def job(fn, done):
        if busy[0]: return
        busy[0] = True; stop.clear(); result = {}
        def work():
            try: result["v"] = fn()
            except Exception as e: result["e"] = str(e)
        t = threading.Thread(target=work, daemon=True); t.start()
        def poll():
            if state["msg"]: status.set(state["msg"])
            if t.is_alive(): return root.after(200, poll)
            busy[0] = False; state["msg"] = None
            if "e" in result: status.set("Stopped."); messagebox.showerror(NAME, result["e"])
            else: done(result["v"])
        poll()
    def fill(p):
        for box, key in ((scenes, "scenes"), (cast, "characters")):
            box.delete("1.0", "end"); box.insert("1.0", p.get(key, ""))
    def imp():
        f = filedialog.askopenfilename(filetypes=[("PDF", "*.pdf")])
        if not f or busy[0]: return
        folder = tempfile.mkdtemp(dir=data)
        def done(v):
            images.clear(); images.update(v[1]); fill({"scenes": v[0], "characters": cast.get("1.0", "end").strip()})
            status.set("Imported. Check the storyboard." if v[0] else "No selectable text (scanned PDF?).")
        status.set("Reading PDF..."); job(lambda: engine.import_pdf(f, folder), done)
    def save(path=None):
        path = path or filedialog.asksaveasfilename(defaultextension=".ccs", filetypes=[("Project", "*.ccs")])
        if path: Path(path).write_text(json.dumps(project()), encoding="utf-8")
    def load():
        f = filedialog.askopenfilename(filetypes=[("Project", "*.ccs")])
        if not f: return
        p = json.loads(Path(f).read_text(encoding="utf-8")); fill(p)
        images.clear(); images.update(p.get("images", {}))
        for v, k in ((style, "style"), (voice, "voice"), (res, "res"), (rate, "rate"), (sd, "sd"), (music, "music")):
            v.set(p.get(k, v.get()))
    def export():
        out = filedialog.asksaveasfilename(defaultextension=".mp4", filetypes=[("MP4", "*.mp4")])
        if not out or busy[0]: return
        p = project(); save(data / "autosave.ccs")
        job(lambda: engine.render(p, out, lambda m: state.update(msg=m), stop.is_set),
            lambda _: status.set(f"Saved {out}"))
    for label, cmd in (("Import PDF", imp), ("Open", load), ("Save", save),
                       ("Music", lambda: music.set(filedialog.askopenfilename(filetypes=[("Audio", "*.mp3 *.wav *.m4a")]))),
                       ("Export video", export), ("Cancel", stop.set)):
        ttk.Button(bar, text=label, command=cmd).pack(side="left", padx=3)
    root.mainloop()

if __name__ == "__main__":
    if "--selftest" in sys.argv:
        d = Path(tempfile.mkdtemp())
        engine.render({"scenes": "Mira opened the door.\n\nThe night was silent."}, d / "test.mp4")
        sys.exit(0 if (d / "test.mp4").stat().st_size > 1000 else 1)
    main()
