"""
ViralCut — FastAPI backend v2
"""
import os, sys, json, uuid, queue, threading, subprocess, shutil, time, asyncio, re
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

# Support both: running from /app/web/ (docker) and /opt/viralcut/web/ (server)
WEB_DIR  = Path(__file__).parent.resolve()
ROOT_DIR = WEB_DIR.parent.resolve()
sys.path.insert(0, str(WEB_DIR))

from database import init_db, create_job, update_job, append_job_log, get_job, get_expired_jobs

UPLOADS = WEB_DIR / "uploads"
OUTPUTS = WEB_DIR / "outputs"
STATIC  = WEB_DIR / "static"
for d in (UPLOADS, OUTPUTS): d.mkdir(exist_ok=True)

app = FastAPI(title="ViralCut API", version="2.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

_queues: dict[str, queue.Queue] = {}
_q_lock = threading.Lock()
_job_sem = threading.Semaphore(1)


# ── Cleanup ─────────────────────────────────────────────────

def _delete_job_files(job_id: str):
    out_dir = OUTPUTS / job_id
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    for f in UPLOADS.glob(f"{job_id}.*"):
        f.unlink(missing_ok=True)


def _cleanup_loop():
    while True:
        time.sleep(300)
        try:
            for job in get_expired_jobs():
                _delete_job_files(job.id)
                update_job(job.id, status="deleted")
        except Exception as e:
            print(f"[cleanup] {e}")


threading.Thread(target=_cleanup_loop, daemon=True).start()


# ── Parse bot stdout → progress event ───────────────────────

def _parse_step(line: str) -> dict | None:
    l = line.strip()
    if not l: return None

    if "Скачиваю с YouTube" in l or ("download" in l.lower() and "%" in l):
        return {"step": "download"}
    if "Извлекаю аудио" in l:
        return {"step": "audio"}
    if "faster-whisper" in l or "распознаёт речь" in l:
        return {"step": "transcribe", "pct": 0}

    m = re.search(r'(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*сек', l)
    if m:
        cur, total = float(m.group(1)), float(m.group(2))
        if total > 0:
            return {"step": "transcribe", "pct": min(99, int(cur/total*100))}

    zm = re.search(r'Зона\s+(\d+)/(\d+)', l)
    if zm:
        cur, total = int(zm.group(1)), int(zm.group(2))
        return {"step": "analyze", "pct": min(99, int(cur/total*100)),
                "label": f"Зона {cur} из {total}"}

    rm = re.search(r'Рендерю клип\s+(\d+)/(\d+)', l)
    if rm:
        cur, total = int(rm.group(1)), int(rm.group(2))
        return {"step": "render", "pct": min(99, int(cur/total*100)),
                "label": f"Клип {cur} из {total}"}

    if "ВСЁ ГОТОВО" in l:
        return {"step": "done"}
    if ("❌" in l or "Ошибка:" in l) and len(l) < 200:
        return {"step": "error", "msg": l}

    return None


# ── Run job ─────────────────────────────────────────────────

def _run_job(job_id: str, source: str, source_type: str, extra_args: list):
    job_out = OUTPUTS / job_id
    job_out.mkdir(parents=True, exist_ok=True)

    q: queue.Queue = queue.Queue()
    with _q_lock:
        _queues[job_id] = q

    update_job(job_id, status="running")

    groq_key = os.environ.get("GROQ_API_KEY", "")
    if not groq_key:
        update_job(job_id, status="error", error_msg="GROQ_API_KEY не задан")
        q.put({"type": "error", "msg": "GROQ_API_KEY не задан на сервере"})
        q.put({"type": "end"})
        return

    cmd = [sys.executable, str(ROOT_DIR / "bot.py")]
    if source_type == "url":
        cmd.append(source)
    else:
        cmd += ["--file", source]
    cmd += ["--output", str(job_out)] + extra_args

    env = os.environ.copy()
    env["GROQ_API_KEY"] = groq_key

    _job_sem.acquire()
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            env=env, cwd=str(ROOT_DIR)
        )
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            append_job_log(job_id, line)
            print(f"[BOT] {line}", flush=True)
            evt = _parse_step(line)
            if evt:
                q.put({"type": "progress", **evt})

        proc.wait()

        if proc.returncode == 0:
            clips = sorted(job_out.glob("clip_*.mp4"))
            clips_data = [{"name": c.name,
                           "url":  f"/jobs/{job_id}/clips/{c.name}",
                           "size": round(c.stat().st_size/1_048_576, 1)}
                          for c in clips]
            update_job(job_id, status="done", clips_count=len(clips))
            q.put({"type": "done", "clips": clips_data})
        else:
            update_job(job_id, status="error", error_msg="Ошибка обработки")
            q.put({"type": "error", "msg": "Бот завершился с ошибкой. Попробуй снова."})

    except Exception as exc:
        update_job(job_id, status="error", error_msg=str(exc))
        q.put({"type": "error", "msg": str(exc)})
    finally:
        _job_sem.release()
        q.put({"type": "end"})
        def _gc():
            time.sleep(300)
            with _q_lock: _queues.pop(job_id, None)
        threading.Thread(target=_gc, daemon=True).start()


# ── Endpoints ────────────────────────────────────────────────

@app.on_event("startup")
def startup(): init_db()

@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))

@app.post("/jobs/from-url")
async def create_from_url(
    url: str = Form(...), clips: int = Form(20),
    min_sec: int = Form(15), max_sec: int = Form(55),
    prev_job_id: str = Form(""),
):
    if not url.strip(): raise HTTPException(400, "URL пустой")
    if prev_job_id:
        _delete_job_files(prev_job_id)
        update_job(prev_job_id, status="deleted")
    job_id = uuid.uuid4().hex
    create_job(job_id, source=url, source_type="url", output_dir=str(OUTPUTS/job_id))
    extra = ["--clips", str(clips), "--min-sec", str(min_sec), "--max-sec", str(max_sec)]
    threading.Thread(target=_run_job, args=(job_id, url, "url", extra), daemon=True).start()
    return {"job_id": job_id}

@app.post("/jobs/from-file")
async def create_from_file(
    video: UploadFile = File(...), clips: int = Form(20),
    min_sec: int = Form(15), max_sec: int = Form(55),
    prev_job_id: str = Form(""),
):
    ext = Path(video.filename).suffix.lower()
    if ext not in (".mp4",".mkv",".webm",".mov",".avi"):
        raise HTTPException(400, f"Формат {ext} не поддерживается")
    if prev_job_id:
        _delete_job_files(prev_job_id)
        update_job(prev_job_id, status="deleted")
    job_id  = uuid.uuid4().hex
    up_path = UPLOADS / f"{job_id}{ext}"
    up_path.write_bytes(await video.read())
    create_job(job_id, source=str(up_path), source_type="file", output_dir=str(OUTPUTS/job_id))
    extra = ["--clips", str(clips), "--min-sec", str(min_sec), "--max-sec", str(max_sec)]
    threading.Thread(target=_run_job, args=(job_id, str(up_path), "file", extra), daemon=True).start()
    return {"job_id": job_id}

@app.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request):
    job = get_job(job_id)
    if not job: raise HTTPException(404)

    async def generate() -> AsyncGenerator[str, None]:
        def send(obj): return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

        if job.status in ("done", "error", "deleted"):
            if job.status == "done":
                clips = sorted((OUTPUTS/job_id).glob("clip_*.mp4"))
                clips_data = [{"name": c.name, "url": f"/jobs/{job_id}/clips/{c.name}",
                                "size": round(c.stat().st_size/1_048_576, 1)} for c in clips]
                yield send({"type": "done", "clips": clips_data})
            else:
                yield send({"type": "error", "msg": job.error_msg or "Ошибка"})
            return

        q = None
        for _ in range(120):
            q = _queues.get(job_id)
            if q: break
            await asyncio.sleep(0.5)
        if not q:
            yield send({"type": "error", "msg": "Задача не запустилась"})
            return

        while True:
            if await request.is_disconnected(): break
            try:
                evt = q.get(timeout=1)
            except queue.Empty:
                yield send({"type": "ping"})
                continue
            if evt.get("type") == "end": break
            yield send(evt)
            if evt.get("type") in ("done", "error"): break

    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no",
                                      "Connection": "keep-alive"})

@app.get("/jobs/{job_id}/status")
async def job_status(job_id: str):
    job = get_job(job_id)
    if not job: raise HTTPException(404)
    return {"id": job.id, "status": job.status, "clips_count": job.clips_count,
            "expires_at": job.expires_at.isoformat() if job.expires_at else None}

@app.get("/jobs/{job_id}/clips/{filename}")
async def get_clip(job_id: str, filename: str):
    p = OUTPUTS / job_id / filename
    if not p.exists(): raise HTTPException(404, "Клип не найден или удалён")
    return FileResponse(str(p), media_type="video/mp4", filename=filename,
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

@app.delete("/jobs/{job_id}")
async def delete_job(job_id: str):
    _delete_job_files(job_id)
    update_job(job_id, status="deleted")
    return {"ok": True}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=False)
