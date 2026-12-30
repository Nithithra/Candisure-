"""Speech to text on this computer with Whisper. Audio is processed in memory and never saved."""
import io, os, queue, threading

class Transcriber:
    def __init__(self, save, transcribe=None):
        self.save, self.fn = save, transcribe
        self.jobs, self.thread, self.lock = queue.Queue(maxsize=60), None, threading.Lock()
        self.status = "waiting for audio"

    def start(self):
        with self.lock:
            if not self.thread:
                self.thread = threading.Thread(target=self._run, daemon=True); self.thread.start()

    def add(self, *job):
        self.start()
        try: self.jobs.put_nowait(job)
        except queue.Full: self.status = "computer too slow: set CANDISURE_MODEL to base.en"

    def _load(self):
        from faster_whisper import WhisperModel
        name = os.environ.get("CANDISURE_MODEL", "small.en")
        self.status = f"loading speech model {name} (first time downloads it)"
        model = WhisperModel(name, device="cpu", compute_type="int8")
        def run(data):
            parts, _ = model.transcribe(io.BytesIO(data), language="en", beam_size=3, vad_filter=True, condition_on_previous_text=False)
            return " ".join(p.text.strip() for p in parts)
        self.status = "ready"; print("Speech model ready.", flush=True)
        return run

    def _run(self):
        while True:
            try:
                self.fn = self.fn or self._load(); break
            except Exception as e:
                self.status = f"speech model failed: {e}"[:150]; print(self.status, flush=True)
                self.jobs.get()  # try again when the next audio arrives
        while True:
            sid, cid, at, data = self.jobs.get()
            try:
                text = self.fn(data).strip()
                if text: self.save(sid, cid, at, text[:2000])
                self.status = "working"
            except Exception as e:
                self.status = f"could not transcribe: {e}"[:150]; print(self.status, flush=True)
