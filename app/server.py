"""Lecture Summariser: Whisper transcribes on this computer, Claude (your own plan) writes the notes.
Runs on macOS (Apple Silicon, mlx-whisper) and Windows (faster-whisper on the CPU).

Storage mirrors Finder / File Explorer: ~/Documents/Lecture Summariser holds ordinary folders (courses, weeks…);
a folder containing status.txt is one lecture (audio, transcript.txt, notes.md, title.txt).
"""
import glob, json, os, re, shutil, site, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

WINDOWS = os.name == "nt"
if WINDOWS and not sys.flags.utf8_mode:  # notes are full of ρ, ½, Δ: Windows' default text encoding can't write them
    sys.exit(subprocess.call([sys.executable, "-X", "utf8", *sys.argv]))

ROOT = Path(__file__).parent
for sp in glob.glob(str(ROOT / ".venv/lib/python3*/site-packages")):  # the .app runs a bare Python, so add the venv
    site.addsitedir(sp)

DATA = Path(os.environ.get("LECTURE_DATA") or Path.home() / "Documents" / "Lecture Summariser")  # env override is for testing
WHISPER_MODEL = "large-v3-turbo" if WINDOWS else "mlx-community/whisper-large-v3-turbo"
CLAUDE = shutil.which("claude") or str(Path.home() / ".local/bin" / ("claude.exe" if WINDOWS else "claude"))
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}  # no console flashing up behind the app
BIN = "Recycle Bin" if WINDOWS else "Trash"


def ffmpeg():
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    import imageio_ffmpeg  # ships its own ffmpeg, so nothing else needs installing
    return imageio_ffmpeg.get_ffmpeg_exe()
CLAUDE_MODEL = "sonnet"
BUSY = ("queued", "transcribing", "summarising", "recording")
job_lock = threading.Lock()  # one job at a time: Whisper uses a few GB of RAM

# Caveman style, as the user asked: the rules of their "caveman" skill, written out here because the
# background Claude runs without user plugins.
PROMPT = """You are making study notes from a lecture transcript. Write them in caveman style:
short, blunt sentences with small words. No filler, no pleasantries, no hedging, no "the lecturer says".
Drop articles and linking words when the meaning stays clear.

Keep only what a student needs to learn and revise: definitions, laws, equations, numbers, units,
cause and effect, conditions and limits, and examples the lecturer stressed.
Skip greetings, jokes, repetition, tangents and anything off-topic. Skip admin too, except deadlines and
tasks: those go in the Deadlines section.
Caveman grammar, correct science: keep technical terms, symbols, units and equations exact.

Write English markdown, exactly these sections:

# <a short title for the lecture, plain words>
## Summary
3 to 6 short caveman sentences.
## Key points
Bullet list, one idea per bullet, as few words as possible, in lecture order.
## Key terms
Bullet list: **term**: short definition as used in the lecture.
## Deadlines
Bullet list of every deadline, assignment, exam, quiz, reading or thing to bring that the lecturer mentions,
with the date or day exactly as said, e.g. "- **Lab report**: due Friday". If there are none, write only: None.
## Flashcards
8 to 15 cards, each as two lines:
Q: short question
A: short answer

Use only what is in the transcript. The transcript may have speech-recognition errors; fix obvious ones.

Transcript:
"""


class UserError(Exception):
    """A problem the person can fix; its message is shown in the app as is."""


def fmt_time(s):
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def transcript_text(segments):
    return "\n".join(f"[{fmt_time(seg['start'])}] {seg['text'].strip()}" for seg in segments if seg["text"].strip())


ASK_PROMPT = """You are a tutor helping a student with one of their lectures. Below are the lecture's notes and transcript,
the conversation so far, and the student's new question.

Answer the new question directly and briefly, in plain words. No preamble, no filler, no "great question".
Use the lecture first. If you add something that was not in the lecture, mark it with "(not from the lecture)".
Keep equations, symbols and units exact. Format with short paragraphs or bullets and **bold** key terms; no headings.
"""


def run_claude(prompt, timeout):
    # Claude Code headless on the user's own Claude plan; user settings/hooks/MCP off so only the prompt shapes the answer.
    cmd = [CLAUDE, "-p", "--model", CLAUDE_MODEL, "--tools", "", "--no-session-persistence",
           "--setting-sources", "project", "--strict-mcp-config"]
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, cwd=DATA, **NO_WINDOW)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError((r.stdout + r.stderr).strip()[-300:] or "Claude returned nothing")
    return r.stdout.strip()


def summarise(transcript):
    return run_claude(PROMPT + transcript, 900)


def deadlines(notes):
    """The bullets of the notes' Deadlines section, without markdown bold."""
    m = re.search(r"^## Deadlines[ \t]*\n(.*?)(?=^## |\Z)", notes, re.M | re.S)
    lines = m.group(1).splitlines() if m else []
    return [l.strip()[2:].replace("**", "").strip() for l in lines if re.match(r"\s*[-*] ", l)]


def write_json(path, data):
    tmp = path.with_name(path.name + ".tmp")  # write then rename, so a crash never leaves half a file
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    tmp.replace(path)


# ---------- storage ----------

def root():
    return DATA.resolve()


def resolve(rel):
    """Turn an id from the page into a path, refusing anything outside the library."""
    p = (root() / (rel or "")).resolve()
    if p != root() and root() not in p.parents or any(x.startswith(".") for x in p.relative_to(root()).parts):
        raise UserError("That item is outside the library.")
    if not p.is_dir():
        raise UserError(f"That item no longer exists. It may have been moved in {'File Explorer' if WINDOWS else 'Finder'}.")
    return p


def rel(p):
    return "" if p == root() else p.relative_to(root()).as_posix()


def read(d, name):
    return (d / name).read_text() if (d / name).exists() else ""


def is_lecture(p):
    return (p / "status.txt").exists()


def children(p):
    return [c for c in p.iterdir() if c.is_dir() and not c.name.startswith(".")]


def all_lectures():
    return [s.parent for s in root().rglob("status.txt") if not any(x.startswith(".") for x in s.relative_to(root()).parts)]


def busy_inside(p):
    found = [p] if is_lecture(p) else [s.parent for s in p.rglob("status.txt")]
    return any(read(d, "status.txt") in BUSY for d in found)


def set_status(d, s):
    if d.exists():  # the lecture may have been moved to the Trash mid-job
        (d / "status.txt").write_text(s)


def lecture_info(d, full=False):
    notes = read(d, "notes.md")
    m = re.search(r"^# (.+)$", notes, re.M)
    info = {"id": rel(d), "kind": "lecture", "folder": rel(d.parent), "created": d.name[:16],
            "title": read(d, "title.txt") or (m.group(1).strip() if m else read(d, "name.txt")) or "Untitled lecture",
            "status": read(d, "status.txt"), "deadlines": len(deadlines(notes))}
    if full:
        info.update(notes=notes, transcript=read(d, "transcript.txt"), chat=json.loads(read(d, "chat.json") or "[]"),
                    audio=info["status"] != "recording" and any(a.stat().st_size for a in d.glob("audio.*")))
    return info


def folder_info(p):
    return {"id": rel(p), "kind": "folder", "name": p.name, "count": len(children(p))}


def clean_name(name):
    # The same rules on both systems, so a library copied between a Mac and a PC still works.
    name = (name or "").strip()
    if (not name or name.startswith(".") or name.endswith(".") or len(name) > 80 or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name)):
        raise UserError('Folder names can\'t be empty, start or end with a dot, or contain < > : " / \\ | ? or *.')
    return name


def unique(parent, name):
    out, n = parent / name, 2
    while out.exists():
        out, n = parent / f"{name} {n}", n + 1
    return out


def new_lecture(folder, name, ext):
    d = unique(folder, time.strftime("%Y-%m-%d_%H-%M-%S"))
    d.mkdir()
    (d / f"audio{ext}").touch()
    (d / "name.txt").write_text(name)
    return d


def trash(p):
    from send2trash import send2trash
    try:
        send2trash(str(p))
    except OSError as e:
        raise UserError(f"Couldn't move it to the {BIN}: {e}")


# ---------- jobs ----------

def process(d):
    with job_lock:
        try:
            if not d.exists():
                return
            audio = next(d.glob("audio.*"))
            if (d / "recorded").exists():
                remux(audio)
                (d / "recorded").unlink()
            if not (d / "transcript.txt").exists():
                set_status(d, "transcribing")
                (d / "transcript.txt").write_text(transcript_text(transcribe(audio)))
            set_status(d, "summarising")
            (d / "notes.md").write_text(summarise((d / "transcript.txt").read_text()))
            set_status(d, "done")
        except Exception as e:
            set_status(d, f"error: {e}")


def transcribe(audio):
    """Segments as [{"start": seconds, "text": ...}]."""
    if WINDOWS:
        # shortcut: CPU only (int8); an NVIDIA GPU would be ~5x faster but needs CUDA libraries installed.
        from faster_whisper import WhisperModel
        segments, _ = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8").transcribe(str(audio), vad_filter=True)
        return [{"start": s.start, "text": s.text} for s in segments]
    import mlx_whisper
    return mlx_whisper.transcribe(str(audio), path_or_hf_repo=WHISPER_MODEL)["segments"]


def remux(audio):
    """In-app recordings are written in 5 s pieces and have no seek index; copy them into a normal file so the player can seek."""
    out = audio.with_name("remux" + audio.suffix)
    try:
        r = subprocess.run([ffmpeg(), "-y", "-v", "error", "-i", str(audio), "-c", "copy", str(out)], capture_output=True, **NO_WINDOW)
        if r.returncode == 0 and out.exists() and out.stat().st_size:
            return out.replace(audio)
    except Exception:  # no ffmpeg, or (Windows) the player has the file open
        pass
    out.unlink(missing_ok=True)  # the original still transcribes fine; only seeking suffers


def start_job(d):
    set_status(d, "queued")
    threading.Thread(target=process, args=(d,), daemon=True).start()


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    def send(self, code, data, ctype="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body_to(self, f):
        left = int(self.headers.get("Content-Length") or 0)
        while left > 0:  # stream to disk; lecture videos can be GBs
            chunk = self.rfile.read(min(left, 1 << 20))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)

    def send_file(self, path):
        """Serve a file with HTTP Range support, which the audio player needs to seek."""
        size, code = path.stat().st_size, 200
        start, end = 0, size - 1
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if m and (m[1] or m[2]):
            start, end = (int(m[1]), int(m[2]) if m[2] else size - 1) if m[1] else (max(0, size - int(m[2])), size - 1)
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", AUDIO_TYPES.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the player dropped this request to seek elsewhere

    def handle_api(self, method):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if method == "GET" and url.path == "/":
            return self.send(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
        if method == "GET" and url.path == "/api/audio":
            try:
                return self.send_file(next(resolve(q.get("id")).glob("audio.*")))
            except (UserError, StopIteration):
                return self.send(404, {"error": "This lecture has no audio."})
        try:
            body = {}
            if method == "POST" and self.headers.get("Content-Type") == "application/json":
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            result = self.api(method, url.path, q, body)
            return self.send(200, result if result is not None else {"ok": True})
        except UserError as e:
            return self.send(400, {"error": str(e)})
        except KeyError:
            return self.send(404, {"error": "Not found"})

    def api(self, method, path, q, body):
        route = (method, path)
        if route == ("GET", "/api/list"):
            p = resolve(q.get("folder"))
            if is_lecture(p):
                raise UserError("That's a lecture, not a folder.")
            kids = children(p)
            return {"folder": rel(p), "courses": [folder_info(c) for c in sorted(children(root()), key=lambda c: c.name.lower()) if not is_lecture(c)],
                    "folders": [folder_info(c) for c in sorted(kids, key=lambda c: c.name.lower()) if not is_lecture(c)],
                    "lectures": sorted((lecture_info(c) for c in kids if is_lecture(c)), key=lambda x: x["created"], reverse=True)}
        if route == ("GET", "/api/search"):
            term = q.get("q", "").lower()
            hits = [lecture_info(d) for d in all_lectures() if term in lecture_info(d)["title"].lower()
                    or term in read(d, "transcript.txt").lower() or term in read(d, "notes.md").lower()]
            return {"lectures": sorted(hits, key=lambda x: x["created"], reverse=True)}  # shortcut: reads every file per search; fine for hundreds of lectures
        if route == ("GET", "/api/lecture"):
            d = resolve(q.get("id"))
            if not is_lecture(d):
                raise UserError("That's a folder, not a lecture.")
            return lecture_info(d, full=True)
        if route == ("POST", "/api/folder"):
            parent = resolve(body.get("parent"))
            if is_lecture(parent):
                raise UserError("Folders can't go inside a lecture.")
            p = unique(parent, clean_name(body.get("name") or "New folder"))
            p.mkdir()
            return folder_info(p)
        if route == ("POST", "/api/rename"):
            p = resolve(body.get("id"))
            if p == root():
                raise UserError("The library itself can't be renamed.")
            if is_lecture(p):
                (p / "title.txt").write_text(body.get("name", "").strip()[:200] or "Untitled lecture")
                return lecture_info(p)
            name = clean_name(body.get("name"))
            if name != p.name:
                if (p.parent / name).exists():
                    raise UserError(f"There's already an item called “{name}” here.")
                if busy_inside(p):
                    raise UserError("Wait until the lectures in this folder finish processing, then rename it.")
                p = p.rename(p.parent / name)
            return folder_info(p)
        if route == ("POST", "/api/move"):
            p, to = resolve(body.get("id")), resolve(body.get("to"))
            if p == root() or is_lecture(to) or to == p or p in to.parents:
                raise UserError("It can't go there.")
            if to == p.parent:
                return None
            if (to / p.name).exists():
                raise UserError(f"There's already an item called “{p.name}” in that folder.")
            if busy_inside(p):
                raise UserError("Wait until processing finishes, then move it.")
            p.rename(to / p.name)
            return None
        if route == ("POST", "/api/trash"):
            p = resolve(body.get("id"))
            if p == root():
                raise UserError(f"The library itself can't be moved to the {BIN}.")
            if busy_inside(p):
                raise UserError("Stop the recording or wait for processing to finish first.")
            TRASH(p)
            return None
        if route in (("POST", "/api/upload"), ("POST", "/api/record")):
            folder = resolve(q.get("folder"))
            name = q.get("name", "Recording.webm")
            ext = Path(name).suffix.lower()
            if not re.fullmatch(r"\.[a-z0-9]{1,5}", ext):
                raise UserError("That file has no audio or video extension, like .mp3 or .m4a.")
            d = new_lecture(folder, Path(name).stem, ext)
            if path == "/api/upload":
                with open(next(d.glob("audio.*")), "wb") as f:
                    self.body_to(f)
                start_job(d)
            else:
                set_status(d, "recording")
                (d / "recorded").touch()
            return lecture_info(d)
        if route == ("POST", "/api/chunk"):
            d = resolve(q.get("id"))
            if read(d, "status.txt") != "recording":
                raise UserError("This recording has already stopped.")
            with open(next(d.glob("audio.*")), "ab") as f:  # each chunk hits disk at once, so a quit loses ≤5 s
                self.body_to(f)
            return None
        if route in (("POST", "/api/stop"), ("POST", "/api/resummarise")):
            d = resolve(body.get("id"))
            if not is_lecture(d) or (read(d, "status.txt") in BUSY and read(d, "status.txt") != "recording"):
                raise UserError("It's already being processed.")
            start_job(d)
            return None
        if route == ("GET", "/api/todos"):
            return {"todos": json.loads(read(root(), "todo.json") or "[]")}
        if route == ("POST", "/api/todos"):
            todos = body.get("todos")
            if not isinstance(todos, list) or len(todos) > 5000:
                raise UserError("The to-do list couldn't be saved.")
            clean = []
            for t in todos:
                text = str(t.get("text", "")).strip()[:500] if isinstance(t, dict) else ""
                if text:
                    clean.append({"id": str(t.get("id", ""))[:40] or str(time.time_ns()), "text": text, "done": bool(t.get("done")),
                                  "lecture": str(t.get("lecture") or "")[:400], "from": str(t.get("from") or "")[:200]})
            write_json(root() / "todo.json", clean)
            return {"todos": clean}
        if route == ("POST", "/api/ask"):
            d, question = resolve(body.get("id")), str(body.get("question") or "").strip()[:4000]
            if not is_lecture(d) or not question:
                raise UserError("Type a question first.")
            chat = json.loads(read(d, "chat.json") or "[]")
            history = "\n\n".join(f"Student: {c['q']}\nTutor: {c['a']}" for c in chat[-10:]) or "(none)"
            prompt = (f"{ASK_PROMPT}\nNOTES:\n{read(d, 'notes.md')}\n\nTRANSCRIPT:\n{read(d, 'transcript.txt')}\n\n"
                      f"CONVERSATION SO FAR:\n{history}\n\nNEW QUESTION:\n{question}")
            try:
                answer = run_claude(prompt, 300)
            except Exception as e:
                raise UserError(f"Claude couldn't answer: {e}")
            entry = {"q": question, "a": answer, "at": time.strftime("%Y-%m-%d %H:%M")}
            if d.exists():
                write_json(d / "chat.json", json.loads(read(d, "chat.json") or "[]") + [entry])
            return entry
        if route == ("POST", "/api/chat/clear"):
            (resolve(body.get("id")) / "chat.json").unlink(missing_ok=True)
            return None
        raise KeyError(path)

    def do_GET(self):
        self.handle_api("GET")

    def do_POST(self):
        self.handle_api("POST")

    def log_message(self, *a):
        pass


TRASH = trash
AUDIO_TYPES = {".m4a": "audio/mp4", ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".mp3": "audio/mpeg",
               ".wav": "audio/wav", ".aif": "audio/aiff", ".aiff": "audio/aiff", ".webm": "audio/webm", ".ogg": "audio/ogg",
               ".opus": "audio/ogg", ".flac": "audio/flac", ".aac": "audio/aac", ".mkv": "video/x-matroska"}


class Api:
    """Called from the page as window.pywebview.api.*; only exists inside the app window."""

    def save_notes(self, lid):
        import webview
        d = resolve(lid)
        if not (d / "notes.md").exists():
            return False
        name = re.sub(r'[\\/:*?"<>|]', "", lecture_info(d)["title"]) or "notes"
        path = webview.windows[0].create_file_dialog(webview.FileDialog.SAVE, save_filename=name + ".md")
        if path:
            Path(path if isinstance(path, str) else path[0]).write_text(read(d, "notes.md"))
        return bool(path)

    def show_in_finder(self, lid):
        p = str(resolve(lid))
        subprocess.run(f'explorer /select,"{p}"' if WINDOWS else ["open", "-R", p])


def serve(port=0):
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "courses.json").unlink(missing_ok=True)  # left over from the earlier, flat version
    for d in all_lectures():  # resume jobs and recordings cut off by a quit
        if read(d, "status.txt") in BUSY:
            start_job(d)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


def speak(text, path):
    """Synthesise a test lecture with the system voice: `say` on macOS, SAPI on Windows."""
    if WINDOWS:
        ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              f"$s.SetOutputToWaveFile('{path}'); $s.Speak([Console]::In.ReadToEnd()); $s.Dispose()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], input=text, text=True, check=True)
    else:
        subprocess.run(["say", "-o", str(path), text], check=True)


def selftest(full=True, claude=True):
    """API checks plus one real lecture (system voice → Whisper → Claude), in a throwaway library."""
    import urllib.request, urllib.error
    global DATA, TRASH
    DATA, TRASH = Path(tempfile.mkdtemp()), shutil.rmtree  # don't fill the real Trash with test files
    base = serve()

    def call(path, body=None, raw=None, ok=True):
        data, headers = raw, {}
        if body is not None:
            data, headers = json.dumps(body).encode(), {"Content-Type": "application/json"}
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path.replace(" ", "%20"), data, headers, method="POST" if data is not None else "GET")) as r:
                assert ok, f"{path} should have failed"
                return json.load(r)
        except urllib.error.HTTPError as e:
            assert not ok, f"{path}: {e.read()}"
            return json.load(e)

    assert fmt_time(65) == "01:05" and fmt_time(3725) == "1:02:05"
    assert transcript_text([{"start": 3, "text": " Hi "}, {"start": 9, "text": " "}]) == "[00:03] Hi"
    thermo = call("/api/folder", {"parent": "", "name": "Thermo"})["id"]
    week = call("/api/folder", {"parent": thermo})["id"]
    assert week == "Thermo/New folder"
    assert call("/api/folder", {"parent": thermo})["id"] == "Thermo/New folder 2"
    week = call("/api/rename", {"id": week, "name": "Week 1"})["id"]
    call("/api/rename", {"id": "Thermo/New folder 2", "name": "Week 1"}, ok=False)  # name taken
    call("/api/folder", {"parent": "", "name": "a/b"}, ok=False)
    call("/api/list?folder=../..", ok=False)  # outside the library
    rec = call(f"/api/record?folder={week}&name=Rec.webm", raw=b"")["id"]
    call(f"/api/chunk?id={rec}", raw=b"abc")
    call(f"/api/chunk?id={rec}", raw=b"def")
    assert (DATA / rec / "audio.webm").read_bytes() == b"abcdef", "chunks not appended in order"
    for rng, want, code in (("bytes=2-3", b"cd", 206), ("bytes=4-", b"ef", 206), ("bytes=-2", b"ef", 206), ("", b"abcdef", 200)):
        with urllib.request.urlopen(urllib.request.Request(f"{base}/api/audio?id={rec.replace(' ', '%20')}", headers={"Range": rng} if rng else {})) as r:
            assert (r.status, r.read()) == (code, want), f"range {rng!r} wrong"
    call("/api/move", {"id": week, "to": ""}, ok=False)  # busy: still recording
    (DATA / rec / "status.txt").write_text("done")
    assert call("/api/rename", {"id": rec, "name": "First law"})["title"] == "First law"
    call("/api/move", {"id": thermo, "to": week}, ok=False)  # into itself
    call("/api/move", {"id": week, "to": ""})
    lst = call("/api/list?folder=Week 1")
    assert [x["title"] for x in lst["lectures"]] == ["First law"] and [c["name"] for c in lst["courses"]] == ["Thermo", "Week 1"]
    assert call("/api/search?q=first")["lectures"][0]["folder"] == "Week 1"
    call("/api/trash", {"id": "Week 1"})
    assert call("/api/list?folder=")["courses"] == [{"id": "Thermo", "kind": "folder", "name": "Thermo", "count": 1}]
    assert deadlines("## Deadlines\n- **Lab**: Fri\n- Quiz Tue\n\n## Flashcards\n- not this") == ["Lab: Fri", "Quiz Tue"]
    assert deadlines("## Deadlines\nNone.\n## Flashcards") == [] and deadlines("") == []
    saved = call("/api/todos", {"todos": [{"text": " Lab report ", "lecture": "Thermo"}, {"text": "  "}, "junk"]})["todos"]
    assert [(t["text"], t["done"], t["lecture"], t["from"]) for t in saved] == [("Lab report", False, "Thermo", "")], saved
    assert call("/api/todos")["todos"] == saved
    call("/api/todos", {"todos": "nope"}, ok=False)
    for bad in ["CON", "a?b", "x.", 'q"', "a|b"]:
        try:
            clean_name(bad); raise AssertionError(bad)
        except UserError:
            pass
    assert clean_name(" Thermo 2 ") == "Thermo 2"
    print("API OK")
    if not full:
        return shutil.rmtree(DATA)

    d = DATA / "selftest"
    d.mkdir()
    audio = d / ("audio.wav" if WINDOWS else "audio.aiff")
    speak("Today we cover Bernoulli's equation. Along a streamline, pressure plus half rho v squared "
          "plus rho g h stays constant, for steady, incompressible, frictionless flow. "
          "So where the fluid speeds up, the pressure drops. That is why a venturi meter works.", audio)
    if not claude:  # CI has no Claude sign-in: check transcription only
        (d / "status.txt").write_text("queued")
        (d / "transcript.txt").write_text(transcript_text(transcribe(audio)))
        print(read(d, "transcript.txt"))
        assert "bernoulli" in read(d, "transcript.txt").lower(), "transcript is wrong"
        shutil.rmtree(DATA)
        return print("\nSELFTEST OK (without Claude)")
    process(d)
    status, notes = read(d, "status.txt"), read(d, "notes.md")
    reply = call("/api/ask", {"id": "selftest", "question": "In one sentence: why does pressure drop where the fluid speeds up?"})
    print("Q&A:", reply["a"][:200])
    assert reply["a"] and json.loads(read(d, "chat.json"))[0]["q"].startswith("In one sentence"), "chat not saved"
    print(read(d, "transcript.txt"), "\n\n", notes[:300], "…")
    shutil.rmtree(DATA)
    assert status == "done", status
    assert "## Flashcards" in notes and "Q:" in notes, "notes missing flashcards"
    assert "## Deadlines" in notes, "notes missing the Deadlines section"
    print("\nSELFTEST OK")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest(full="--quick" not in sys.argv, claude="--no-claude" not in sys.argv)
    elif "--browser" in sys.argv:  # for development: open the page in a normal browser instead
        print("Running at", serve(8765))
        threading.Event().wait()
    else:
        import webview
        webview.create_window("Lecture Summariser", serve() + "/?native=1", width=1240, height=820,
                              min_size=(860, 560), js_api=Api(), vibrancy=not WINDOWS)
        if WINDOWS:  # its own taskbar entry and icon, instead of Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LectureSummariser")
        webview.start(icon=str(ROOT / "icon.ico") if WINDOWS else None)
