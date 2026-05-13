"""
ViralCut — FastAPI backend v3
"""
import os, sys, json, uuid, queue, threading, subprocess, shutil, time, asyncio, re
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

WEB_DIR  = Path(__file__).parent.resolve()
ROOT_DIR = WEB_DIR.parent.resolve()
sys.path.insert(0, str(WEB_DIR))

from database import init_db, create_job, update_job, append_job_log, get_job, get_expired_jobs

# Используем Railway Volume (/data) если доступен — там 5 ГБ постоянного места
_DATA = Path("/data") if Path("/data").exists() and os.access("/data", os.W_OK) else WEB_DIR

UPLOADS = _DATA / "uploads"
OUTPUTS = _DATA / "outputs"
STATIC  = WEB_DIR / "static"   # static всегда из образа
for d in (UPLOADS, OUTPUTS): d.mkdir(parents=True, exist_ok=True)

# Логируем куда пишем
print(f"[ViralCut] Storage: {_DATA}  (uploads={UPLOADS}, outputs={OUTPUTS})", flush=True)

app = FastAPI(title="ViralCut API", version="3.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

_queues: dict[str, queue.Queue] = {}
_q_lock  = threading.Lock()
_job_sem = threading.Semaphore(1)


# ── Cleanup ─────────────────────────────────────────────────

def _delete_job_files(job_id: str):
    out_dir = OUTPUTS / job_id
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    temp_dir = _DATA / "temp" / job_id
    if temp_dir.exists():
        shutil.rmtree(temp_dir, ignore_errors=True)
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
            print(f"[cleanup] {e}", flush=True)


threading.Thread(target=_cleanup_loop, daemon=True).start()


# ── Parse bot stdout → SSE progress event ───────────────────

def _parse_step(line: str) -> dict | None:
    l = line.strip()
    if not l:
        return None

    if "Скачиваю с YouTube" in l:
        return {"step": "download", "label": "Скачиваю видео..."}

    if "[download]" in l and "%" in l:
        m = re.search(r'\[download\]\s+([\d.]+)%', l)
        if m:
            pct = min(99, int(float(m.group(1))))
            return {"step": "download", "pct": pct, "label": f"Загрузка {pct}%"}

    if "Транскрипция через Groq" in l or "распознаёт речь" in l:
        return {"step": "transcribe", "pct": 0, "label": "Транскрипция..."}

    m = re.search(r'Чанк\s+(\d+)/(\d+)', l)
    if m:
        cur, total = int(m.group(1)), int(m.group(2))
        pct = min(99, int(cur / total * 100))
        return {"step": "transcribe", "pct": pct, "label": f"Транскрипция {cur}/{total}"}

    zm = re.search(r'Зона\s+(\d+)/(\d+)', l)
    if zm:
        cur, total = int(zm.group(1)), int(zm.group(2))
        pct = min(99, int(cur / total * 100))
        return {"step": "analyze", "pct": pct, "label": f"Анализ зона {cur}/{total}"}

    rm = re.search(r'Рендерю клип\s+(\d+)/(\d+)', l)
    if rm:
        cur, total = int(rm.group(1)), int(rm.group(2))
        pct = min(99, int(cur / total * 100))
        return {"step": "render", "pct": pct, "label": f"Рендер {cur}/{total}"}

    if "ВСЁ ГОТОВО" in l:
        return {"step": "done"}

    if "RuntimeError" in l and "YouTube заблокировал" in l:
        return {"step": "error", "msg": "⛔ YouTube заблокировал скачивание.\n\nЗагрузи видео файлом через вкладку «Файл» (скачай через cobalt.tools или 4K Downloader)."}

    if ("❌" in l or "RuntimeError:" in l) and len(l) < 400:
        return {"step": "error", "msg": l.replace("❌", "").replace("RuntimeError:", "").strip()}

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
        msg = "GROQ_API_KEY не задан на сервере"
        update_job(job_id, status="error", error_msg=msg)
        q.put({"type": "error", "msg": msg})
        q.put({"type": "end"})
        return

    job_temp = _DATA / "temp" / job_id
    job_temp.mkdir(parents=True, exist_ok=True)

    cmd = [sys.executable, str(ROOT_DIR / "bot.py")]
    if source_type == "url":
        cmd.append(source)
    else:
        cmd += ["--file", source]
    cmd += ["--output", str(job_out), "--temp", str(job_temp)] + extra_args

    env = os.environ.copy()
    env["GROQ_API_KEY"] = groq_key
    env["PYTHONUNBUFFERED"] = "1"

    _job_sem.acquire()
    last_error_msg = ""
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            env=env, cwd=str(ROOT_DIR), bufsize=1
        )
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            print(f"[BOT] {line}", flush=True)
            append_job_log(job_id, line)
            evt = _parse_step(line)
            if evt:
                if evt.get("step") == "error":
                    last_error_msg = evt.get("msg", "")
                q.put({"type": "progress", **evt, "line": line})
            else:
                q.put({"type": "log", "line": line})

        proc.wait()

        if proc.returncode == 0:
            clips = sorted(job_out.glob("clip_*.mp4"))
            # Filter out tiny/broken files
            clips = [c for c in clips if c.stat().st_size > 50_000]
            clips_data = [{"name": c.name,
                           "url":  f"/jobs/{job_id}/clips/{c.name}",
                           "size": round(c.stat().st_size / 1_048_576, 1)}
                          for c in clips]
            if clips_data:
                update_job(job_id, status="done", clips_count=len(clips))
                q.put({"type": "done", "clips": clips_data})
            else:
                # Бот завершился без ошибки, но клипы не созданы
                err = last_error_msg or "Клипы не созданы. Проверь логи — возможно ffmpeg упал или места нет."
                update_job(job_id, status="error", error_msg=err)
                q.put({"type": "error", "msg": err})
        else:
            err = last_error_msg or "Бот завершился с ошибкой. Попробуй снова."
            update_job(job_id, status="error", error_msg=err)
            q.put({"type": "error", "msg": err})

    except Exception as exc:
        err = str(exc)
        update_job(job_id, status="error", error_msg=err)
        q.put({"type": "error", "msg": err})
    finally:
        _job_sem.release()
        q.put({"type": "end"})
        def _gc():
            time.sleep(300)
            with _q_lock:
                _queues.pop(job_id, None)
        threading.Thread(target=_gc, daemon=True).start()


# ── Endpoints ────────────────────────────────────────────────

@app.on_event("startup")
def startup():
    init_db()


@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))


@app.post("/jobs/from-url")
async def create_from_url(
    url:         str = Form(...),
    clips:       int = Form(20),
    min_sec:     int = Form(15),
    max_sec:     int = Form(55),
    prev_job_id: str = Form(""),
):
    url = url.strip()
    if not url:
        raise HTTPException(400, "URL пустой")
    if prev_job_id:
        _delete_job_files(prev_job_id)
        update_job(prev_job_id, status="deleted")
    job_id = uuid.uuid4().hex
    create_job(job_id, source=url, source_type="url", output_dir=str(OUTPUTS / job_id))
    extra = ["--clips", str(clips), "--min-sec", str(min_sec), "--max-sec", str(max_sec)]
    threading.Thread(target=_run_job, args=(job_id, url, "url", extra), daemon=True).start()
    return {"job_id": job_id}


@app.post("/jobs/from-file")
async def create_from_file(
    video:       UploadFile = File(...),
    clips:       int        = Form(20),
    min_sec:     int        = Form(15),
    max_sec:     int        = Form(55),
    prev_job_id: str        = Form(""),
):
    ext = Path(video.filename or "video.mp4").suffix.lower()
    if ext not in (".mp4", ".mkv", ".webm", ".mov", ".avi"):
        raise HTTPException(400, f"Формат {ext} не поддерживается. Нужен: mp4, mkv, webm, mov, avi")

    if prev_job_id:
        _delete_job_files(prev_job_id)
        update_job(prev_job_id, status="deleted")

    job_id  = uuid.uuid4().hex
    up_path = UPLOADS / f"{job_id}{ext}"

    # Стримовая запись — не держим весь файл в памяти
    try:
        with open(up_path, "wb") as f:
            while True:
                chunk = await video.read(8 * 1024 * 1024)  # 8 МБ чанки для ускорения
                if not chunk:
                    break
                f.write(chunk)
    except Exception as e:
        if up_path.exists():
            up_path.unlink()
        raise HTTPException(500, f"Ошибка загрузки файла: {e}")

    file_size = up_path.stat().st_size
    if file_size < 10_000:
        up_path.unlink()
        raise HTTPException(400, "Файл слишком маленький или пустой")

    create_job(job_id, source=str(up_path), source_type="file", output_dir=str(OUTPUTS / job_id))
    extra = ["--clips", str(clips), "--min-sec", str(min_sec), "--max-sec", str(max_sec)]
    threading.Thread(target=_run_job, args=(job_id, str(up_path), "file", extra), daemon=True).start()
    return {"job_id": job_id, "size_mb": round(file_size / 1_048_576, 1)}


@app.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404)

    async def generate() -> AsyncGenerator[str, None]:
        def send(obj: dict) -> str:
            return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

        # Если уже завершена, отправляем финальный статус и лог
        if job.status in ("done", "error", "deleted"):
            if job.status == "done":
                clips = [c for c in sorted((OUTPUTS / job_id).glob("clip_*.mp4"))
                         if c.stat().st_size > 50_000]
                clips_data = [{"name": c.name,
                                "url":  f"/jobs/{job_id}/clips/{c.name}",
                                "size": round(c.stat().st_size / 1_048_576, 1)}
                               for c in clips]
                yield send({"type": "done", "clips": clips_data, "log": job.log})
            else:
                yield send({"type": "error", "msg": job.error_msg or "Ошибка", "log": job.log})
            return

        # Ждём очередь или ловим текущий статус
        q = None
        for _ in range(120):
            q = _queues.get(job_id)
            if q:
                break
            # Если пока ждем очередь, задача успела упасть/завершиться
            job_refresh = get_job(job_id)
            if job_refresh and job_refresh.status in ("done", "error"):
                if job_refresh.status == "done":
                    yield send({"type": "done", "log": job_refresh.log})
                else:
                    yield send({"type": "error", "msg": job_refresh.error_msg, "log": job_refresh.log})
                return
            await asyncio.sleep(0.5)

        if not q:
            yield send({"type": "error", "msg": "Задача не запустилась. Попробуй снова."})
            return

        while True:
            if await request.is_disconnected():
                break
            try:
                evt = q.get(timeout=1)
            except queue.Empty:
                yield send({"type": "ping"})
                continue

            if evt.get("type") == "end":
                break

            # Добавляем лог в каждое событие, если нужно для real-time отображения
            # Или просто посылаем строку лога отдельно
            yield send(evt)
            if evt.get("type") in ("done", "error"):
                break

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}
    )


@app.get("/jobs/{job_id}/status")
async def job_status(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404)
    return {
        "id":         job.id,
        "status":     job.status,
        "clips_count": job.clips_count,
        "expires_at": job.expires_at.isoformat() if job.expires_at else None,
    }


@app.get("/jobs/{job_id}/clips/{filename}")
async def get_clip(job_id: str, filename: str):
    # Security: prevent path traversal
    if ".." in filename or "/" in filename:
        raise HTTPException(400)
    p = OUTPUTS / job_id / filename
    if not p.exists():
        raise HTTPException(404, "Клип не найден или удалён")
    return FileResponse(
        str(p), media_type="video/mp4",
        filename=filename,
        headers={"Accept-Ranges": "bytes"}
    )


@app.delete("/jobs/{job_id}")
async def delete_job(job_id: str):
    _delete_job_files(job_id)
    update_job(job_id, status="deleted")
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app:app", host="0.0.0.0", port=port,
                workers=1, limit_concurrency=10,
                timeout_keep_alive=300)
