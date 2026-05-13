#!/usr/bin/env python3
"""
🎬 VIRAL CLIPS BOT v4.3
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• Источник: YouTube URL или готовый файл (--file)
• Прогресс-бары на всех этапах
• Word-by-word karaoke субтитры (жёлтое активное слово)
• Llama-70B — умный выбор 5–20 вирусных клипов
• Привязка таймингов к реальным границам слов
• ЗОНАЛЬНЫЙ анализ зонами 90 сек → 100% покрытие видео
• Viral Score 1–10 — топ-клипы идут первыми
• Улучшенный промпт: иерархия типов А/Б/В
• Автоопределение языка (RU / EN)
• Перенос субтитров по ширине (макс 2 строки, ~18 символов)
• Крупные субтитры, поднятые выше центра
• Умный обрез по концу фразы/предложения
• Цикличный режим: после рендера — выбор следующего видео или выход
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""

import os, sys, json, subprocess, argparse, re, time, shutil, threading, warnings
warnings.filterwarnings("ignore")
os.environ.setdefault("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1")
from pathlib import Path
from groq import Groq

# ══════════════════════════════════════════════════════
#  НАСТРОЙКИ
# ══════════════════════════════════════════════════════

CLIP_COUNT   = 20    # Максимум клипов (минимум 5 — жёсткое требование)
MIN_CLIP_SEC = 15
MAX_CLIP_SEC = 55
# ── Пути: используем /data (Railway Volume) если доступно ──
def _resolve_dir(name: str) -> str:
    """
    Если примонтирован Railway Volume (/data), используем его —
    там 5 ГБ постоянного места.
    Иначе падаем обратно на локальные папки.
    """
    data = Path("/data")
    if data.exists() and os.access(str(data), os.W_OK):
        p = data / name
    else:
        p = Path(name)
    p.mkdir(parents=True, exist_ok=True)
    return str(p)

OUTPUT_DIR = _resolve_dir("output")
TEMP_DIR   = _resolve_dir("temp")

def _set_temp_dir(path: str):
    global TEMP_DIR
    TEMP_DIR = path
    os.makedirs(TEMP_DIR, exist_ok=True)

TRANSCRIPT_MAX_CHARS = 60000   # Groq llama-3.3-70b: 128k контекст
ZONE_SIZE_SEC        = 90      # Каждая зона анализа = 90 сек (гарантирует покрытие)
ZONE_OVERLAP_SEC     = 10      # Перекрытие между зонами — не пропускаем стыки
CLIPS_PER_ZONE       = 3       # Клипов запрашиваем из каждой зоны

# ── Субтитры ──────────────────────────────────────────
FONT_SIZE_NORMAL  = 68    # Обычные слова (было 48)
FONT_SIZE_ACTIVE  = 82    # Активное слово (было 62)
SUB_MAX_LINE_CHARS = 18   # Макс символов в строке субтитров — перенос текста
SUB_MAX_LINES      = 2    # Макс строк на экране одновременно
SUB_MARGIN_V       = 500  # Вертикальный отступ снизу (выше = больше число при align=2)

COLOR_ACTIVE  = "&H0000DFFF"   # 🟡 Жёлтый
COLOR_SHOWN   = "&H00FFFFFF"   # ⚪ Белый
COLOR_OUTLINE = "&H00000000"   # ⚫ Обводка
COLOR_SHADOW  = "&HA0000000"   # 🌑 Тень

BOLD         = 1
OUTLINE_SIZE = 4    # Немного толще обводка под крупный шрифт
SHADOW_SIZE  = 1
# Пробуем найти подходящий шрифт в системе (для Linux/Railway)
def _detect_font():
    for f in ["Arial", "DejaVu Sans", "Liberation Sans", "FreeSans"]:
        try:
            r = subprocess.run(["fc-list", f], capture_output=True, text=True)
            if f.lower() in r.stdout.lower():
                return f
        except:
            pass
    return "Sans"

SYSTEM_FONT = _detect_font()
FONT_RU = SYSTEM_FONT
FONT_EN = SYSTEM_FONT

STOP_RU = {
    "и","в","на","не","что","это","как","с","а","но","по","из","к","у","за",
    "то","же","он","она","они","мы","вы","я","от","до","об","при","для","или",
    "так","уже","бы","ли","вот","всё","всего","если","когда","тот","та","те",
    "был","была","были","быть","есть","нет","да","там","здесь","где","тоже",
    "также","ещё","даже","чтобы","потому","со","во","чем","чём","этот","эта",
}
STOP_EN = {
    "the","a","an","and","or","but","in","on","at","to","for","of","with","it",
    "is","are","was","were","be","been","have","has","had","do","does","did",
    "will","would","could","should","may","might","that","this","these","those",
    "i","you","he","she","we","they","my","your","his","her","our","its","not",
    "no","so","if","as","by","from","about","up","out","then","than","too",
    "also","just","all","can","get","got","how","what","when","which","who",
}

# ══════════════════════════════════════════════════════
#  УТИЛИТЫ
# ══════════════════════════════════════════════════════

BAR_WIDTH = 40

def log(msg, emoji="▶"):
    print(f"\n{emoji}  {msg}", flush=True)

def ts(t: float) -> str:
    t  = max(0.0, t)
    h  = int(t // 3600)
    m  = int((t % 3600) // 60)
    s  = int(t % 60)
    cs = int((t % 1) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

def progress_bar(current: float, total: float, label: str = "", width: int = BAR_WIDTH):
    """Рисует прогресс-бар в одну строку."""
    pct   = min(current / total, 1.0) if total > 0 else 0
    done  = int(pct * width)
    bar   = "█" * done + "░" * (width - done)
    pct_s = f"{pct*100:5.1f}%"
    print(f"\r   [{bar}] {pct_s}  {label}", end="", flush=True)

def print_done(label: str = ""):
    bar = "█" * BAR_WIDTH
    print(f"\r   [{bar}] 100.0%  {label}  ✅", flush=True)


class SpinnerThread:
    """Крутящийся спиннер для операций без измеримого прогресса."""
    FRAMES = ["⠋","⠙","⠹","⠸","⠼","⠴","⠦","⠧","⠇","⠏"]

    def __init__(self, label: str):
        self.label   = label
        self._stop   = threading.Event()
        self._thread = threading.Thread(target=self._spin, daemon=True)

    def _spin(self):
        i = 0
        while not self._stop.is_set():
            print(f"\r   {self.FRAMES[i % len(self.FRAMES)]}  {self.label}", end="", flush=True)
            i += 1
            time.sleep(0.1)

    def start(self):
        print()
        self._thread.start()
        return self

    def stop(self, ok=True):
        self._stop.set()
        self._thread.join()
        mark = "✅" if ok else "❌"
        print(f"\r   {mark}  {self.label}                        ", flush=True)


# ══════════════════════════════════════════════════════
#  1. ПРОВЕРКА ЗАВИСИМОСТЕЙ
# ══════════════════════════════════════════════════════

def check_dependencies(need_ytdlp: bool = True):
    log("Проверяю зависимости...", "🔍")
    finder = "where" if sys.platform == "win32" else "which"
    all_ok = True

    # ffmpeg и ffprobe — системные утилиты, проверяем через where/which
    for tool in ["ffmpeg", "ffprobe"]:
        r = subprocess.run([finder, tool], capture_output=True)
        ok = r.returncode == 0
        print(f"   {'✅' if ok else '❌'} {tool}")
        if not ok:
            all_ok = False

    # yt-dlp — Python пакет, проверяем через import
    if need_ytdlp:
        try:
            import yt_dlp
            print(f"   ✅ yt-dlp")
        except ImportError:
            print(f"   ❌ yt-dlp  (запусти: pip install yt-dlp)")
            all_ok = False

    # groq — Python пакет
    try:
        import groq
        print(f"   ✅ groq")
    except ImportError:
        print(f"   ❌ groq  (запусти: pip install groq)")
        all_ok = False

    if not all_ok:
        print(f"\n❌ Установи недостающие пакеты:")
        print(f"   pip install -r requirements.txt")
        print(f"   Затем запусти бот снова.")
        sys.exit(1)


# ══════════════════════════════════════════════════════
#  2. ИСТОЧНИК ВИДЕО
# ══════════════════════════════════════════════════════

def use_local_file(file_path: str) -> str:
    """Копирует/линкует локальный файл в temp/ и возвращает путь."""
    src = Path(file_path)
    if not src.exists():
        print(f"\n❌ Файл не найден: {file_path}")
        sys.exit(1)
    if src.suffix.lower() not in (".mp4", ".mkv", ".webm", ".mov", ".avi"):
        print(f"\n❌ Неподдерживаемый формат: {src.suffix}")
        print("   Поддерживаются: mp4, mkv, webm, mov, avi")
        sys.exit(1)

    os.makedirs(TEMP_DIR, exist_ok=True)
    dst = os.path.join(TEMP_DIR, "video" + src.suffix.lower())

    log(f"Использую файл: {src.name}", "📂")

    # Показываем прогресс копирования
    size = src.stat().st_size
    if size == 0:
        shutil.copy2(str(src), dst)
    else:
        chunk = 1024 * 1024  # 1 МБ
        copied = 0
        with open(str(src), "rb") as fin, open(dst, "wb") as fout:
            while True:
                data = fin.read(chunk)
                if not data:
                    break
                fout.write(data)
                copied += len(data)
                progress_bar(copied, size, f"{copied/1024/1024:.1f} / {size/1024/1024:.1f} МБ")
        print_done("Файл скопирован")

    log(f"Готово: {dst}", "✅")
    return dst


def _get_ytdlp_cmd() -> list:
    """Возвращает правильную команду для запуска yt-dlp на любой системе."""
    import shutil
    # Сначала пробуем прямой вызов
    if shutil.which("yt-dlp"):
        return ["yt-dlp"]
    # Fallback — через Python модуль (работает всегда если pip install сделан)
    return [sys.executable, "-m", "yt_dlp"]


def _run_ytdlp(cmd: list) -> tuple:
    """Запускает yt-dlp, рисует прогресс-бар. Возвращает (success, error_text)."""
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace"
    )
    last_pct = -1
    errors = []
    for line in process.stdout:
        line = line.strip()
        m = re.search(r'\[download\]\s+([\d.]+)%\s+of\s+([\d.]+\s*\S+)', line)
        if m:
            pct  = float(m.group(1))
            size = m.group(2).strip()
            if int(pct) != last_pct:
                progress_bar(pct, 100, size)
                last_pct = int(pct)
        elif "[download] Destination:" in line:
            fname = line.split("Destination:")[-1].strip()
            print(f"\n   📥 {Path(fname).name}")
        elif "ERROR" in line or "error" in line.lower():
            errors.append(line)
    process.wait()
    return process.returncode == 0, "\n".join(errors[-3:])  # последние 3 строки ошибки


def _prepare_cookies() -> str | None:
    """
    Готовит cookies.txt для yt-dlp.
    Порядок:
      1) YT_COOKIES_GZ  — gzip+base64 (компактный, рекомендуется)
      2) YT_COOKIES_B64 — base64 без сжатия
      3) cookies.txt рядом с bot.py
    Возвращает путь к файлу или None.
    """
    import base64, gzip

    bot_dir      = Path(os.path.dirname(os.path.abspath(__file__)))
    cookies_path = bot_dir / "cookies.txt"

    def _write_cookies(raw: str) -> str:
        """Записывает cookies, проверяет формат Netscape и возвращает путь."""
        # Базовая проверка формата
        if "# Netscape HTTP Cookie File" not in raw and ".youtube.com" not in raw:
            print(f"   ⚠️  cookies: подозрительный формат (нет Netscape header или .youtube.com)")
            print(f"   ⚠️  Первые 200 символов: {repr(raw[:200])}")
        cookies_path.write_text(raw, encoding="utf-8")
        lines = [l for l in raw.splitlines() if l.strip() and not l.startswith("#")]
        yt_lines = [l for l in lines if "youtube" in l or "google" in l]
        print(f"   🍪 cookies.txt: {len(lines)} записей, из них YouTube/Google: {len(yt_lines)}, размер: {len(raw)} байт")
        return str(cookies_path)

    # Вариант 1: gzip+base64 (меньше в 3-5 раз → влезает в Railway Variables)
    gz = os.environ.get("YT_COOKIES_GZ", "").strip()
    if gz:
        try:
            raw = gzip.decompress(base64.b64decode(gz)).decode("utf-8")
            print(f"   🍪 cookies из YT_COOKIES_GZ (сжатые, {len(gz)} → {len(raw)} байт)")
            return _write_cookies(raw)
        except Exception as e:
            print(f"   ⚠️  Ошибка YT_COOKIES_GZ: {e}")

    # Вариант 2: base64 без сжатия
    b64 = os.environ.get("YT_COOKIES_B64", "").strip()
    if b64:
        print(f"   🍪 YT_COOKIES_B64 найден, длина строки: {len(b64)} символов")
        try:
            # Railway может обрезать строку — проверяем padding
            missing = len(b64) % 4
            if missing:
                b64 += "=" * (4 - missing)
                print(f"   🍪 Добавлен padding base64: +{4 - missing} символов")
            raw = base64.b64decode(b64).decode("utf-8")
            print(f"   🍪 Декодировано: {len(raw)} байт")
            return _write_cookies(raw)
        except Exception as e:
            print(f"   ⚠️  Ошибка YT_COOKIES_B64: {e}")
            print(f"   ⚠️  Длина b64: {len(b64)}, последние 20 символов: {repr(b64[-20:])}")

    # Вариант 3: файл рядом с bot.py
    if cookies_path.exists() and cookies_path.stat().st_size > 100:
        sz = cookies_path.stat().st_size
        print(f"   🍪 cookies.txt на диске ({sz} байт)")
        return str(cookies_path)

    print("   ℹ️  Cookies не найдены (YT_COOKIES_GZ / YT_COOKIES_B64 / cookies.txt)")
    return None


def _ytdlp_download(opts: dict, url: str) -> bool:
    """Запускает одну попытку скачивания через yt-dlp Python API. Возвращает True если успех."""
    try:
        import yt_dlp as _ytdlp
        with _ytdlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        _find_video_file()   # бросает FileNotFoundError если пусто
        return True
    except Exception:
        return False


def download_video(url: str) -> str:
    """
    Скачивает видео с YouTube.
    Стратегии по убыванию надёжности:
      1) OAuth2 плагин (yt-dlp-youtube-oauth2) — если установлен
      2) Cookies (из Railway env YT_COOKIES_GZ / YT_COOKIES_B64 / файл cookies.txt)
         + каждый player_client
      3) Прямые публичные клиенты (без авторизации)
    """
    import yt_dlp as _ytdlp

    log(f"Скачиваю с YouTube: {url}", "⬇️")
    os.makedirs(TEMP_DIR, exist_ok=True)

    for old_f in Path(TEMP_DIR).glob("video.*"):
        try: old_f.unlink()
        except: pass

    out_tmpl  = os.path.join(TEMP_DIR, "video.%(ext)s")
    proxy_url = os.environ.get("YT_PROXY", "").strip()
    if proxy_url:
        print(f"   🔀 Прокси: {proxy_url}")

    # Cookies из env или файла
    cookies_f = _prepare_cookies()

    # Прогресс-хук
    _last: list = [-1]
    def _phook(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
            done  = d.get("downloaded_bytes", 0)
            if total > 0:
                pct = int(done / total * 100)
                if pct != _last[0]:
                    progress_bar(done, total,
                                 f"{done/1048576:.1f}/{total/1048576:.1f} МБ")
                    _last[0] = pct
        elif d["status"] == "finished":
            print_done("Загрузка завершена")

    FMT_BEST   = ("bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]"
                  "/bestvideo[height<=1080]+bestaudio/best[ext=mp4]/best")
    FMT_SIMPLE = "best[ext=mp4]/best"

    BASE = {
        "outtmpl":              out_tmpl,
        "noplaylist":           True,
        "progress_hooks":       [_phook],
        "merge_output_format":  "mp4",
        "retries":              5,
        "fragment_retries":     5,
        "quiet":                True,
        "no_warnings":          True,
        "socket_timeout":       60,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
        },
    }
    if proxy_url:
        BASE["proxy"] = proxy_url
    if cookies_f:
        BASE["cookiefile"] = cookies_f

    # ─── Список стратегий ────────────────────────────────────
    strategies: list[tuple[str, dict]] = []

    # 1. OAuth2 плагин (yt-dlp-youtube-oauth2) — самый надёжный
    try:
        import yt_dlp_youtube_oauth2  # type: ignore  # noqa
        token_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".oauth2_token.json")
        strategies.append(("oauth2", {
            **BASE,
            "format":   FMT_BEST,
            "username": "oauth2",
            "password": "",
            # плагин сам подхватывает токен из файла если есть
        }))
        print("   🔑 OAuth2 плагин найден — используем в первую очередь")
    except ImportError:
        pass

    # 2. Cookies + разные player_client
    if cookies_f:
        for client, fmt in [
            ("android_vr",  FMT_SIMPLE),
            ("ios",         FMT_SIMPLE),
            ("tv_embedded", FMT_BEST),
            ("web",         FMT_BEST),
        ]:
            strategies.append((f"cookies+{client}", {
                **BASE,
                "format":          fmt,
                "extractor_args":  {"youtube": {"player_client": [client]}},
            }))

    # 3. Публичные клиенты (без авторизации)
    for client, fmt in [
        ("android_vr",                 FMT_SIMPLE),
        ("ios",                        FMT_SIMPLE),
        ("tv_embedded",                FMT_BEST),
        (["android_vr", "tv_embedded"],FMT_SIMPLE),
        ("mweb",                       FMT_BEST),
    ]:
        strategies.append((f"public:{client}", {
            **BASE,
            "format":         fmt,
            "extractor_args": {"youtube": {
                "player_client": [client] if isinstance(client, str) else client,
            }},
        }))

    # ─── Перебираем стратегии ────────────────────────────────
    last_err = "неизвестная ошибка"
    for i, (label, opts) in enumerate(strategies, 1):
        print(f"\n   Попытка {i}/{len(strategies)}: [{label}]...", flush=True)
        try:
            with _ytdlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
            vf = _find_video_file()
            print_done(f"Видео скачано [{label}]")
            return vf
        except _ytdlp.utils.DownloadError as e:
            last_err = str(e).replace("\n", " ").strip()[:280]
            print(f"\n   ⚠️  {last_err[:150]}", flush=True)
        except FileNotFoundError:
            last_err = "файл не найден после загрузки"
            print(f"\n   ⚠️  {last_err}", flush=True)
        except Exception as e:
            last_err = str(e)[:200]
            print(f"\n   ⚠️  {last_err}", flush=True)

    raise RuntimeError(
        "YouTube заблокировал скачивание. "
        "Загрузи видео файлом через вкладку «Файл» (cobalt.tools → MP4). "
        f"Причина: {last_err[:200]}"
    )


def _download_video_interactive(url: str) -> str:
    """Локальный интерактивный режим с меню при ошибке."""
    while True:
        try:
            return download_video(url)
        except RuntimeError as e:
            print(f"\n❌  {e}\n")
            print("   [1] Другая ссылка YouTube")
            print("   [2] Файл на компьютере")
            print("   [3] Выйти\n")
            try:
                choice = input("   Выбор (1/2/3): ").strip()
            except EOFError:
                sys.exit(1)
            if choice == "1":
                try: url = input("   Новая ссылка: ").strip()
                except EOFError: sys.exit(1)
                if not url: sys.exit(1)
            elif choice == "2":
                try: fp = input("   Путь к файлу: ").strip().strip('"')
                except EOFError: sys.exit(1)
                if not fp: sys.exit(1)
                return use_local_file(fp)
            else:
                sys.exit(0)


def _find_video_file() -> str:
    """Находит скачанный видеофайл в temp/"""
    for f in Path(TEMP_DIR).glob("video.*"):
        if f.suffix.lower() in (".mp4", ".mkv", ".webm", ".m4v", ".mov", ".avi", ".ts"):
            log(f"Файл: {f}", "✅")
            return str(f)
    # Если не нашли по расширению — берём любой файл с именем video
    for f in Path(TEMP_DIR).glob("video.*"):
        if f.stat().st_size > 1000:  # больше 1КБ — точно видео
            log(f"Файл: {f}", "✅")
            return str(f)
    raise FileNotFoundError("Видеофайл не найден в temp/")


def get_duration(path: str) -> float:
    r = subprocess.run(
        ["ffprobe","-v","quiet","-print_format","json","-show_format", path],
        capture_output=True, text=True
    )
    return float(json.loads(r.stdout)["format"]["duration"])


# ══════════════════════════════════════════════════════
#  3. ТРАНСКРИПЦИЯ — Groq Whisper API (без локальной модели)
# ══════════════════════════════════════════════════════

GROQ_AUDIO_CHUNK_SEC = 600   # 10 минут на чанк (Groq лимит ~25 МБ)
GROQ_AUDIO_MAX_MB    = 24    # безопасный лимит в МБ


def _extract_audio_chunk(video_path: str, start: float, duration: float,
                         out_path: str) -> float:
    """Извлекает кусок аудио как mp3, возвращает реальную длину."""
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start), "-t", str(duration),
        "-i", video_path,
        "-ar", "16000", "-ac", "1",
        "-b:a", "32k",        # низкий битрейт → маленький файл
        "-map", "a",
        out_path
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not os.path.exists(out_path):
        return 0.0
    return os.path.getsize(out_path) / 1_048_576  # МБ


def _groq_transcribe_chunk(client, audio_path: str) -> dict:
    """Отправляет аудиофайл в Groq Whisper API, возвращает verbose_json."""
    with open(audio_path, "rb") as f:
        result = client.audio.transcriptions.create(
            file=(os.path.basename(audio_path), f),
            model="whisper-large-v3-turbo",
            response_format="verbose_json",
            timestamp_granularities=["word", "segment"],
        )
    return result


def transcribe(video_path: str) -> tuple:
    """Groq Whisper API — транскрипция без локальной модели, без нагрузки на RAM."""
    log("Шаг 1/3 — Транскрипция через Groq Whisper API...", "🎙️")

    duration = get_duration(video_path)
    client   = Groq(api_key=os.environ["GROQ_API_KEY"])

    os.makedirs(TEMP_DIR, exist_ok=True)

    # Разбиваем на чанки по GROQ_AUDIO_CHUNK_SEC
    chunks = []
    t = 0.0
    while t < duration:
        chunk_dur = min(GROQ_AUDIO_CHUNK_SEC, duration - t)
        chunks.append((t, chunk_dur))
        t += chunk_dur

    print(f"   Видео: {int(duration//60)} мин → {len(chunks)} чанков для API\n")

    all_segments = []
    detected_lang = "ru"

    for ci, (chunk_start, chunk_dur) in enumerate(chunks, 1):
        chunk_path = os.path.join(TEMP_DIR, f"chunk_{ci:02d}.mp3")
        spinner = SpinnerThread(f"Чанк {ci}/{len(chunks)}: {int(chunk_start//60):02d}:{int(chunk_start%60):02d}").start()

        try:
            mb = _extract_audio_chunk(video_path, chunk_start, chunk_dur, chunk_path)
            if mb == 0:
                spinner.stop(ok=False)
                print(f"   ⚠️  Чанк {ci} не извлёкся, пропускаем")
                continue

            # Если файл слишком большой — понижаем битрейт
            if mb > GROQ_AUDIO_MAX_MB:
                cmd_reenc = [
                    "ffmpeg", "-y", "-i", chunk_path,
                    "-b:a", "16k", chunk_path + "_small.mp3"
                ]
                subprocess.run(cmd_reenc, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                os.replace(chunk_path + "_small.mp3", chunk_path)

            result = _groq_transcribe_chunk(client, chunk_path)
            spinner.stop(ok=True)

            # Определяем язык по первому чанку
            if ci == 1 and hasattr(result, "language"):
                detected_lang = result.language or "ru"

            # Собираем сегменты со смещением времени
            raw_segs = getattr(result, "segments", None) or []
            for seg in raw_segs:
                seg_start = float(seg.get("start", 0) if isinstance(seg, dict) else seg.start) + chunk_start
                seg_end   = float(seg.get("end",   0) if isinstance(seg, dict) else seg.end)   + chunk_start
                seg_text  = seg.get("text", "") if isinstance(seg, dict) else seg.text

                raw_words = getattr(seg, "words", None) or (seg.get("words") if isinstance(seg, dict) else None) or []
                words = []
                for w in raw_words:
                    ws = float(w.get("start", 0) if isinstance(w, dict) else w.start) + chunk_start
                    we = float(w.get("end",   0) if isinstance(w, dict) else w.end)   + chunk_start
                    wt = w.get("word", "") if isinstance(w, dict) else w.word
                    words.append({"word": wt, "start": ws, "end": we})

                all_segments.append({
                    "start": seg_start,
                    "end":   seg_end,
                    "text":  seg_text,
                    "words": words,
                })

        except Exception as e:
            spinner.stop(ok=False)
            print(f"   ⚠️  Чанк {ci} ошибка: {e}")
        finally:
            try: os.unlink(chunk_path)
            except: pass

        progress_bar(ci, len(chunks), f"{ci}/{len(chunks)} чанков")

    print_done("Транскрипция готова")
    log(f"Язык: {detected_lang.upper()} | Сегментов: {len(all_segments)}", "✅")

    segments = all_segments
    return segments, detected_lang.lower().strip()
# ══════════════════════════════════════════════════════
#  4. GEMINI: вирусные моменты
# ══════════════════════════════════════════════════════

def _snap_start(t: float, segments: list) -> float:
    """
    Привязывает левый край клипа к ближайшему началу слова (радиус ±2 сек).
    Смещаемся только вперёд (не раньше t), чтобы не потерять хук.
    """
    best_t = t
    best_d = float("inf")
    for seg in segments:
        if seg["end"] < t - 2.0 or seg["start"] > t + 2.0:
            continue
        for w in seg.get("words", []):
            wt = float(w.get("start", seg["start"]))
            if wt < t - 0.5:          # не берём слово, которое началось сильно раньше
                continue
            d = abs(wt - t)
            if d < best_d:
                best_d = d
                best_t = wt
    return best_t


def _snap_end(t: float, segments: list, clip_start: float,
              min_dur: float, max_dur: float) -> float:
    """
    Ищет ЛУЧШУЮ точку окончания клипа — приоритет:
      1. Конец предложения (слово с . ! ? в конце) в допустимом диапазоне
      2. Конец Whisper-сегмента (граница паузы)
      3. Конец слова перед паузой ≥ 0.3 сек
      4. Конец любого слова
    Всегда остаётся в диапазоне [clip_start+min_dur, clip_start+max_dur].
    """
    lo = clip_start + min_dur
    hi = clip_start + max_dur

    SENTENCE_END = re.compile(r'[.!?…]+$')

    # Кандидаты: (приоритет, время, дистанция до желаемого t)
    candidates = []

    for seg in segments:
        if seg["end"] < lo or seg["start"] > hi + 1.0:
            continue

        seg_end = float(seg["end"])

        # Слова внутри сегмента
        words = seg.get("words", [])
        for wi, w in enumerate(words):
            we   = float(w.get("end", 0))
            text = w.get("word", "").strip()
            if not (lo <= we <= hi):
                continue

            # Пауза перед следующим словом
            pause = 0.0
            if wi + 1 < len(words):
                next_ws = float(words[wi + 1].get("start", we))
                pause = next_ws - we
            elif lo <= seg_end <= hi:
                pause = 0.5  # конец сегмента = гарантированная пауза

            # Приоритет
            if SENTENCE_END.search(text):
                prio = 1   # конец предложения — лучшее
            elif lo <= seg_end <= hi and abs(we - seg_end) < 0.15:
                prio = 2   # конец Whisper-сегмента
            elif pause >= 0.35:
                prio = 3   # пауза после слова
            else:
                prio = 4   # любой конец слова

            candidates.append((prio, we, abs(we - t)))

        # Конец сегмента без слов
        if not words and lo <= seg_end <= hi:
            candidates.append((2, seg_end, abs(seg_end - t)))

    if not candidates:
        return max(lo, min(t, hi))

    # Сортируем: сначала приоритет, потом близость к желаемому t
    candidates.sort(key=lambda x: (x[0], x[2]))
    return candidates[0][1]


def _build_transcript_with_timestamps(segments: list, max_chars: int = TRANSCRIPT_MAX_CHARS,
                                       time_start: float = 0.0, time_end: float = None) -> str:
    """
    Строит транскрипцию с таймкодом у КАЖДОГО сегмента.
    time_start/time_end — ограничить диапазон (для чанкового анализа).
    При превышении max_chars — равномерная выборка по всему диапазону
    (сохраняем каждый N-й сегмент, но всегда первый и последний).
    """
    lines = []
    for seg in segments:
        s = seg["start"]
        if time_end is not None and s > time_end:
            break
        if s < time_start:
            continue
        m_s  = int(s // 60)
        sec  = s % 60
        lines.append(f"[{m_s:02d}:{int(sec):02d}.{int((sec%1)*10):01d}] {seg['text'].strip()}")

    full = "\n".join(lines)
    if len(full) <= max_chars:
        return full

    # Нужно прореживание — берём равномерно, сохраняя первый и последний
    # Сначала пробуем 5 частей (начало, 3 середины, конец)
    part = max_chars // 5
    chunks = []
    step = (len(full) - part) // 4
    for i in range(5):
        pos = i * step
        chunks.append(full[pos: pos + part])
    return "\n...[фрагмент пропущен]...\n".join(chunks)


def _groq_call(client, model: str, max_tokens: int, temperature: float, prompt: str) -> str | None:
    FALLBACK_MODELS = [
        ("llama-3.3-70b-versatile", max_tokens),
        ("llama-3.1-70b-versatile", max_tokens),
        ("mixtral-8x7b-32768",      max_tokens),
        ("llama-3.1-8b-instant",    min(max_tokens, 4000)),
    ]
    # Если указана конкретная модель — ставим её первой
    ordered = [m for m in FALLBACK_MODELS if m[0] == model] + \
              [m for m in FALLBACK_MODELS if m[0] != model]
    for m_name, m_tok in ordered:
        try:
            r = client.chat.completions.create(
                model=m_name, max_tokens=m_tok, temperature=temperature,
                messages=[{"role": "user", "content": prompt}]
            )
            return r.choices[0].message.content.strip()
        except Exception as e:
            err = str(e)
            if any(x in err for x in ["model_not_found", "decommissioned", "not supported"]):
                continue
            raise
    return None


def _parse_clips_json(raw: str) -> list:
    clean = re.sub(r'```(?:json)?', '', raw).strip().rstrip('`').strip()
    m = re.search(r'\[.*\]', clean, re.DOTALL)
    if not m:
        return []
    text = m.group()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        text = text.rstrip(',').rstrip()
        if not text.endswith(']'):
            text += ']'
        try:
            return json.loads(text)
        except Exception:
            return []


def _analyze_zone(client, segments: list, zone_start: float, zone_end: float,
                  duration: float, lang: str, n_clips: int) -> list:
    """
    Анализирует ОДНУ временну́ю зону и возвращает n_clips клипов строго из неё.
    """
    lang_note = (
        "Видео на русском языке. Все поля JSON пиши СТРОГО НА РУССКОМ."
        if lang == "ru" else
        "Video is in English. Write all JSON fields IN ENGLISH."
    )

    # Транскрипция только этой зоны
    lines = []
    for seg in segments:
        s = seg["start"]
        if s > zone_end + 1.0:
            break
        if s < zone_start - 1.0:
            continue
        m_s = int(s // 60)
        lines.append(f"[{m_s:02d}:{int(s % 60):02d}.{int((s % 1) * 10):01d}] {seg['text'].strip()}")

    if not lines:
        return []

    transcript = "\n".join(lines)
    # Обрезаем если очень длинно
    if len(transcript) > TRANSCRIPT_MAX_CHARS:
        half = TRANSCRIPT_MAX_CHARS // 2
        transcript = transcript[:half] + "\n...[фрагмент]...\n" + transcript[-half:]

    zone_label = f"{int(zone_start//60):02d}:{int(zone_start%60):02d} – {int(zone_end//60):02d}:{int(zone_end%60):02d}"

    prompt = f"""{lang_note}

Ты — топовый видеоредактор для TikTok / YouTube Shorts / Instagram Reels.

ЗАДАЧА: найди РОВНО {n_clips} лучших момента для вирусных клипов.
Клипы ДОЛЖНЫ быть внутри зоны {zone_label}. Это жёсткое требование.
Если в этой зоне нет {n_clips} отличных моментов — всё равно верни {n_clips} лучших из доступных.

ТРАНСКРИПЦИЯ зоны {zone_label}:
{transcript}

━━━ ИЕРАРХИЯ ВИРУСНОСТИ ━━━
🥇 ТИП А — «Крючок» (максимально виральный):
   • Неожиданный факт / разоблачение: «На самом деле...», «Никто не знает, что...»
   • Провокационное / спорное заявление
   • Эмоциональный пик: смех, шок, злость, вдохновение
   • Поворот: «Я думал X, но оказалось Y»
🥈 ТИП Б — «Ценность»:
   • Конкретный совет / лайфхак с числами
   • Пошаговая инструкция, метод
   • Сравнение с чётким выводом
🥉 ТИП В — «Контекст»:
   • Сильная цитата / афоризм
   • Объяснение сложного через простое

━━━ АНАТОМИЯ ИДЕАЛЬНОГО КЛИПА ━━━
• НАЧАЛО (start): первое слово хука — зритель НЕ должен скроллить
• КОНЕЦ (end): ПОСЛЕ последнего слова законченной мысли
• Длина {MIN_CLIP_SEC}–{MAX_CLIP_SEC} сек. НЕ обрывай на полуслове!
  - 15–22 сек → один факт/панч без воды
  - 23–35 сек → история с дугой: завязка→конфликт→вывод
  - 36–{MAX_CLIP_SEC} сек → развёрнутый аргумент или 2–3 связанных мысли

━━━ ФОРМАТ — ТОЛЬКО JSON массив, без markdown ━━━
[
  {{
    "start": 45.2,
    "end": 78.5,
    "title": "цепляющее название (3–6 слов)",
    "hook": "первые слова клипа которые цепляют",
    "why_viral": "тип А/Б/В + конкретная причина",
    "viral_score": 8
  }}
]"""

    raw = _groq_call(client, "llama-3.3-70b-versatile", 4000, 0.35, prompt)
    if not raw:
        return []
    return _parse_clips_json(raw)


def _validate_clips(clips_raw: list, segments: list, duration: float,
                    used_ranges: list) -> list:
    """Привязывает тайминги к границам слов, проверяет длину и перекрытия."""
    valid = []
    for c in clips_raw:
        try:
            s_raw = float(c["start"])
            e_raw = float(c["end"])
        except (KeyError, ValueError, TypeError):
            continue
        if e_raw < s_raw:
            s_raw, e_raw = e_raw, s_raw

        s = _snap_start(s_raw, segments)
        desired_dur = max(MIN_CLIP_SEC, min(e_raw - s_raw, MAX_CLIP_SEC))
        e = _snap_end(t=s + desired_dur, segments=segments,
                      clip_start=s, min_dur=MIN_CLIP_SEC, max_dur=MAX_CLIP_SEC)
        e = min(e, duration - 0.3)

        if e - s < MIN_CLIP_SEC * 0.85 or e <= s:
            continue
        if any(s < ue and e > us for us, ue in used_ranges):
            continue

        c["start"] = round(s, 2)
        c["end"]   = round(e, 2)
        valid.append(c)
        used_ranges.append((s, e))
    return valid


def find_viral_moments(segments: list, duration: float, lang: str) -> list:
    log("Шаг 3/3 — Llama-70B (Groq) ищет вирусные моменты по зонам...", "🤖")

    client = Groq(api_key=os.environ["GROQ_API_KEY"])

    # ── Строим зоны: каждые ZONE_SIZE_SEC секунд с перекрытием ──
    zones = []
    t = 0.0
    while t < duration:
        z_end = min(t + ZONE_SIZE_SEC, duration)
        zones.append((t, z_end))
        if z_end >= duration:
            break
        t += ZONE_SIZE_SEC - ZONE_OVERLAP_SEC

    # Сколько клипов просить из каждой зоны (с запасом, чтобы после фильтрации хватило)
    # Целевое кол-во = CLIP_COUNT, просим с коэффициентом 1.5 для надёжности
    target_total = CLIP_COUNT
    clips_per_zone = max(CLIPS_PER_ZONE, -(-target_total // len(zones)))  # ceiling div
    # +50% запрос чтобы после отсева перекрытий хватило
    ask_per_zone = max(2, int(clips_per_zone * 1.5))

    print(f"   Видео: {int(duration//60)} мин {int(duration%60)} сек → {len(zones)} зон по {ZONE_SIZE_SEC//60}:{ZONE_SIZE_SEC%60:02d} мин")
    print(f"   Запрашиваю {ask_per_zone} клипа из каждой зоны → ожидаю ~{ask_per_zone*len(zones)} кандидатов → отберём лучшие {target_total}\n")

    all_raw = []
    for i, (zs, ze) in enumerate(zones, 1):
        label = f"{int(zs//60):02d}:{int(zs%60):02d}–{int(ze//60):02d}:{int(ze%60):02d}"
        spinner = SpinnerThread(f"Зона {i}/{len(zones)} [{label}]").start()
        try:
            zone_clips = _analyze_zone(client, segments, zs, ze, duration, lang, ask_per_zone)
            spinner.stop(ok=True)
            print(f"   ↳ Найдено {len(zone_clips)} кандидатов")
            all_raw.extend(zone_clips)
        except Exception as e:
            spinner.stop(ok=False)
            print(f"   ⚠️  Зона {i} не удалась: {e}")

    # ── Валидируем все кандидаты ──
    used_ranges: list = []
    # Сортируем по viral_score перед валидацией — лучшие побеждают в конфликтах
    all_raw.sort(key=lambda x: -float(x.get("viral_score", 5)))
    valid = _validate_clips(all_raw, segments, duration, used_ranges)

    # ── Retry: если всё ещё мало клипов ──
    min_clips = 5
    if len(valid) < min_clips:
        log(f"Получено {len(valid)} клипов, запрашиваю ещё...", "⚠️")
        existing = ", ".join(f"{c['start']:.0f}–{c['end']:.0f}s" for c in valid)
        needed   = min_clips - len(valid)
        lang_note = ("Видео на русском языке. Все поля JSON пиши СТРОГО НА РУССКОМ."
                     if lang == "ru" else "Video is in English. Write all JSON fields IN ENGLISH.")
        retry_tr  = _build_transcript_with_timestamps(segments)
        retry_prompt = (
            f"{lang_note}\n\nУже найдены клипы: [{existing}]\n"
            f"Нужно ещё {needed} клипов. НЕ пересекайся с уже найденными.\n\n"
            f"ТРАНСКРИПЦИЯ:\n{retry_tr}\n\n"
            f"Длина {MIN_CLIP_SEC}–{MAX_CLIP_SEC} сек. Конец строго после последней фразы.\n"
            f"Верни ТОЛЬКО JSON-массив:\n"
            '[{"start":0.0,"end":0.0,"title":"","hook":"","why_viral":"","viral_score":5}]'
        )
        spinner2 = SpinnerThread("Groq ищет дополнительные клипы...").start()
        try:
            raw2 = _groq_call(client, "llama-3.3-70b-versatile", 6000, 0.6, retry_prompt)
            spinner2.stop(ok=True)
            if raw2:
                extra = _parse_clips_json(raw2)
                valid += _validate_clips(extra, segments, duration, used_ranges)
        except Exception as e:
            spinner2.stop(ok=False)
            print(f"   ⚠️  Retry не удался: {e}")

    # ── Финальная сортировка: топ по viral_score, ограничиваем CLIP_COUNT ──
    valid.sort(key=lambda x: -float(x.get("viral_score", 5)))
    valid = valid[:CLIP_COUNT]
    # Пересортируем по времени для отчёта
    valid_by_time = sorted(valid, key=lambda x: x["start"])

    log(f"Найдено {len(valid)} вирусных клипов (топ по viral score):", "✅")
    for i, c in enumerate(valid_by_time, 1):
        ss  = f"{int(c['start']//60):02d}:{int(c['start']%60):02d}"
        se  = f"{int(c['end']//60):02d}:{int(c['end']%60):02d}"
        dur = c['end'] - c['start']
        score = c.get('viral_score', '?')
        print(f"   {i}. [{ss}–{se}] {dur:.0f}с  🔥{score}/10  «{c['title']}»")
        print(f"      💡 {c.get('why_viral', '')}")

    if len(valid) < min_clips:
        print(f"\n   ⚠️  Получилось только {len(valid)} клипов.")
        print(f"       Видео слишком короткое или контент однородный.")

    # Рендерим в порядке времени
    return valid_by_time


# ══════════════════════════════════════════════════════
#  5. ASS СУБТИТРЫ (word-by-word karaoke)
# ══════════════════════════════════════════════════════

def pick_key_word(words: list, lang: str) -> int:
    stop = STOP_RU if lang == "ru" else STOP_EN
    best_i, best_len = 0, 0
    for i, w in enumerate(words):
        clean = re.sub(r'[^\w]', '', w).lower()
        if clean not in stop and len(clean) > best_len:
            best_i, best_len = i, len(clean)
    return best_i


def collect_word_timings(segments: list, clip_start: float, clip_end: float) -> list:
    result = []
    for seg in segments:
        if seg["end"] <= clip_start or seg["start"] >= clip_end:
            continue
        seg_s = max(seg["start"], clip_start)
        seg_e = min(seg["end"],   clip_end)
        raw_words = seg.get("words")
        if raw_words:
            for w in raw_words:
                word = w.get("word", "").strip()
                if not word:
                    continue
                ws = float(w.get("start", seg_s))
                we = float(w.get("end",   ws + 0.25))
                ws_c = max(ws, clip_start) - clip_start
                we_c = min(we, clip_end)   - clip_start
                if we_c > ws_c:
                    result.append((word, ws_c, we_c))
        else:
            words = [x for x in seg["text"].strip().split() if x]
            if not words:
                continue
            chunk = (seg_e - seg_s) / len(words)
            base  = seg_s - clip_start
            for i, word in enumerate(words):
                result.append((word, base + i * chunk, base + (i+1)*chunk))
    return result


def _split_into_display_lines(words_with_times: list) -> list[list]:
    """
    Разбивает список слов на «строки отображения» так, чтобы:
      - каждая строка не превышала SUB_MAX_LINE_CHARS символов,
      - одновременно на экране максимум SUB_MAX_LINES строк.
    Возвращает список групп: каждая группа = list of (word, t0, t1).
    Группа = одна «фраза» которую видит зритель (1 или 2 строки).
    """
    # Шаг 1: разбить слова на физические строки по ширине
    raw_lines: list[list] = []
    cur_line:  list       = []
    cur_len = 0

    for item in words_with_times:
        word = item[0]
        w_len = len(word) + (1 if cur_len > 0 else 0)  # +1 за пробел
        if cur_len + w_len > SUB_MAX_LINE_CHARS and cur_line:
            raw_lines.append(cur_line)
            cur_line = [item]
            cur_len  = len(word)
        else:
            cur_line.append(item)
            cur_len += w_len

    if cur_line:
        raw_lines.append(cur_line)

    # Шаг 2: объединяем строки в группы по SUB_MAX_LINES
    groups: list[list] = []
    for i in range(0, len(raw_lines), SUB_MAX_LINES):
        group_lines = raw_lines[i: i + SUB_MAX_LINES]
        group_words = [item for line in group_lines for item in line]
        groups.append(group_words)

    return groups


def build_ass(segments: list, clip_start: float, clip_end: float, lang: str) -> str:
    font = FONT_RU if lang == "ru" else FONT_EN

    # MarginV = расстояние от низа экрана (alignment=2 = bottom-center)
    # Чем больше — тем выше субтитры
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Normal,{font},{FONT_SIZE_NORMAL},"
        f"{COLOR_SHOWN},&H000000FF,{COLOR_OUTLINE},{COLOR_SHADOW},"
        f"{BOLD},0,0,0,100,100,0,0,1,"
        f"{OUTLINE_SIZE},{SHADOW_SIZE},2,60,60,{SUB_MARGIN_V},1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    all_timings = collect_word_timings(segments, clip_start, clip_end)
    if not all_timings:
        return header

    # Разбиваем на группы (фразы-страницы)
    groups = _split_into_display_lines(all_timings)

    stop = STOP_RU if lang == "ru" else STOP_EN
    ass_lines = []

    for group in groups:
        # Время показа группы: от старта первого слова до конца последнего
        group_t0 = group[0][1]
        group_t1 = group[-1][2]

        # Находим главное слово (самое значимое) в группе для доп. увеличения
        best_i, best_len = 0, 0
        for gi, (w, _, _) in enumerate(group):
            clean = re.sub(r'[^\w]', '', w).lower()
            if clean not in stop and len(clean) > best_len:
                best_i, best_len = gi, len(clean)

        # Строим строки группы для разметки
        # Нам нужно знать, какие слова в какой физической строке
        # Пересобираем разбивку только внутри группы
        sub_lines: list[list] = []
        cur_line: list = []
        cur_len = 0
        for item in group:
            word = item[0]
            w_len = len(word) + (1 if cur_len > 0 else 0)
            if cur_len + w_len > SUB_MAX_LINE_CHARS and cur_line:
                sub_lines.append(cur_line)
                cur_line = [item]
                cur_len  = len(word)
            else:
                cur_line.append(item)
                cur_len += w_len
        if cur_line:
            sub_lines.append(cur_line)

        # Для каждого слова в группе генерируем диалог-строку
        for wi, (word, t0, t1) in enumerate(group):
            # Собираем полный текст строки как ASS с подсветкой текущего слова
            # Идём по sub_lines, внутри каждой строки — слова
            parts = []
            global_idx = 0  # индекс текущего слова в плоском списке group
            for li, sub_line in enumerate(sub_lines):
                if li > 0:
                    parts.append("\\N")  # перенос строки в ASS
                for sli, (sw, _, _) in enumerate(sub_line):
                    gidx = sum(len(sl) for sl in sub_lines[:li]) + sli
                    if gidx < wi:
                        # уже произнесено
                        parts.append(
                            "{\\c" + COLOR_SHOWN +
                            "\\fs" + str(FONT_SIZE_NORMAL) +
                            "\\b" + str(BOLD) + "}" +
                            sw + ("{\\r}" if sli == len(sub_line) - 1 else "")
                        )
                        if sli < len(sub_line) - 1:
                            parts.append(" ")
                    elif gidx == wi:
                        # активное слово
                        size = FONT_SIZE_ACTIVE + (6 if gidx == best_i else 0)
                        parts.append(
                            "{\\c" + COLOR_ACTIVE +
                            "\\fs" + str(size) +
                            "\\b1}" +
                            sw + "{\\r}"
                        )
                        if sli < len(sub_line) - 1:
                            parts.append(" ")
                    else:
                        # ещё не произнесено — не показываем (прозрачный)
                        parts.append(
                            "{\\alpha&HFF&}" + sw + "{\\r}"
                        )
                        if sli < len(sub_line) - 1:
                            parts.append(" ")

            text = "".join(parts)
            ass_lines.append(
                f"Dialogue: 0,{ts(t0)},{ts(t1)},Normal,,0,0,0,,{text}"
            )

    return header + "\n".join(ass_lines) + "\n"


# ══════════════════════════════════════════════════════
#  6. РЕНДЕР КЛИПА с прогресс-баром FFmpeg
# ══════════════════════════════════════════════════════

def render_clip(video_path: str, clip: dict, segments: list, idx: int, lang: str, total_clips: int = 20) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(TEMP_DIR,   exist_ok=True)

    safe  = re.sub(r'[^\w\s-]', '', clip["title"])[:38].strip().replace(' ', '_')
    name  = f"clip_{idx:02d}_{safe}"
    ass_p = os.path.join(TEMP_DIR,   f"{name}.ass")
    out_p = os.path.join(OUTPUT_DIR, f"{name}.mp4")

    start = clip["start"]
    dur   = clip["end"] - clip["start"]

    log(f"Рендерю клип {idx}/{total_clips}: «{clip['title']}»  ({dur:.0f} сек)", "🎬")

    with open(ass_p, "w", encoding="utf-8") as f:
        f.write(build_ass(segments, clip["start"], clip["end"], lang))

    # Экранирование пути для ffmpeg filtergraph (Linux и Windows)
    # ffmpeg требует: обратные слеши → прямые, двоеточия → \:, пробелы → \ 
    def _esc_ass(p: str) -> str:
        p = os.path.abspath(p)
        if sys.platform == "win32":
            p = p.replace("\\", "/")
            # Windows: экранируем только букву диска C: → C\:
            if re.match(r'^[A-Za-z]:', p):
                p = p[0] + "\\:" + p[2:]
            # Дополнительно экранируем запятые и пробелы для фильтра ass
            p = p.replace(",", "\\,")
            p = p.replace(" ", "\\ ")
        else:
            # Linux: экранируем двоеточия, запятые и пробелы
            p = p.replace("\\", "/")
            p = p.replace(":", "\\:")
            p = p.replace(",", "\\,")
            p = p.replace(" ", "\\ ")
        return p

    ass_escaped = _esc_ass(ass_p)

    def _run_ffmpeg(vf_filter: str) -> tuple[int, list[str]]:
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(start), "-t", str(dur),
            "-i",  video_path,
            "-vf", vf_filter,
            "-c:v", "libx264", "-preset", "fast", "-crf", "22",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats",
            out_p
        ]
        errs = []
        import threading as _th
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        def _re():
            for l in proc.stderr: errs.append(l.rstrip())
        t = _th.Thread(target=_re, daemon=True); t.start()
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("out_time_ms="):
                try:
                    ms = int(line.split("=")[1])
                    cur = ms / 1_000_000
                    progress_bar(cur, dur, f"{cur:.1f} / {dur:.1f} сек")
                except ValueError:
                    pass
        proc.wait(); t.join(timeout=2)
        return proc.returncode, errs

    def _real_error(lines: list[str]) -> str:
        """Извлекает реальные строки ошибок из stderr ffmpeg."""
        ERROR_WORDS = (
            "Error", "error", "Invalid", "No such", "failed", "Cannot",
            "Unable", "Unknown filter", "No space", "disk", "write",
            "corrupt", "muxing", "codec not", "Conversion failed",
        )
        bad = [l for l in lines if any(w in l for w in ERROR_WORDS)]
        if bad:
            return "\n".join(bad[-5:])
        # Fallback: первые строки после "ffmpeg version" header
        useful = [l for l in lines if l and not l.startswith("  ") and "ffmpeg version" not in l
                  and "built with" not in l and "configuration" not in l and "lib" not in l[:6]]
        return "\n".join(useful[-5:]) if useful else "\n".join(lines[-5:])

    def _disk_free_mb() -> float:
        import shutil as _sh
        s = _sh.disk_usage(OUTPUT_DIR)
        return s.free / 1_048_576

    # Проверяем место на диске перед рендером
    free_mb = _disk_free_mb()
    print(f"   💾 Свободно на диске: {free_mb:.0f} МБ")
    if free_mb < 150:
        raise RuntimeError(
            f"Мало места на диске ({free_mb:.0f} МБ). "
            f"Клип {idx} пропущен."
        )

    SAFE_SCALE = "scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920"

    # Выбираем CRF в зависимости от свободного места
    crf = "26" if free_mb < 400 else "22"

    def _run_ffmpeg_crf(vf_filter: str, audio_br: str = "128k") -> tuple[int, list[str]]:
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(start), "-t", str(dur),
            "-i",  video_path,
            "-vf", vf_filter,
            "-c:v", "libx264", "-preset", "fast", "-crf", crf,
            "-c:a", "aac", "-b:a", audio_br,
            "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats",
            out_p
        ]
        errs = []
        import threading as _th
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        def _re():
            for l in proc.stderr: errs.append(l.rstrip())
        t = _th.Thread(target=_re, daemon=True); t.start()
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("out_time_ms="):
                try:
                    ms = int(line.split("=")[1])
                    cur = ms / 1_000_000
                    progress_bar(cur, dur, f"{cur:.1f} / {dur:.1f} сек")
                except ValueError:
                    pass
        proc.wait(); t.join(timeout=3)
        return proc.returncode, errs

    MIN_SIZE = max(5_000, int(dur * 200))  # минимум ~200 байт/сек

    # Попытка 1: с субтитрами
    print(f"   $ ffmpeg  [scale/crop → subtitles → encode]  crf={crf}\n")
    rc, errs = _run_ffmpeg_crf(f"{SAFE_SCALE},ass={ass_escaped}")

    # Попытка 2: без субтитров
    if rc != 0 or not os.path.exists(out_p) or os.path.getsize(out_p) < MIN_SIZE:
        real_err = _real_error(errs)
        if "No space" in real_err or "disk" in real_err.lower():
            raise RuntimeError(f"Нет места на диске! Клип {idx} пропущен. Свободно: {_disk_free_mb():.0f} МБ")
        print(f"\n   ⚠️  Субтитры упали → рендерю без субтитров\n   [{real_err[:120]}]\n")
        if os.path.exists(out_p):
            os.unlink(out_p)
        rc, errs = _run_ffmpeg_crf(SAFE_SCALE)

    if rc != 0 or not os.path.exists(out_p) or os.path.getsize(out_p) < MIN_SIZE:
        real_err = _real_error(errs)
        sz = os.path.getsize(out_p) if os.path.exists(out_p) else 0
        msg = (f"Нет места на диске! Свободно: {_disk_free_mb():.0f} МБ"
               if ("No space" in real_err or "disk" in real_err.lower())
               else f"FFmpeg failed clip {idx} (size={sz}b rc={rc}): {real_err[-200:]}")
        print(f"\n❌ FFmpeg ошибка на клипе {idx}: {msg}")
        raise RuntimeError(msg)

    # Удаляем ASS сразу — освобождаем место
    try:
        if os.path.exists(ass_p):
            os.unlink(ass_p)
    except Exception:
        pass

    sz_mb = os.path.getsize(out_p) / 1_048_576
    print_done(f"clip_{idx:02d} готов  ({sz_mb:.1f} МБ,  диск свободен: {_disk_free_mb():.0f} МБ)")
    log(f"💾 {out_p}", "✅")
    return out_p


# ══════════════════════════════════════════════════════
#  7. ОТЧЁТ
# ══════════════════════════════════════════════════════

def save_report(clips: list, files: list, lang: str):
    path = os.path.join(OUTPUT_DIR, "report.txt")
    flag = "🇷🇺 Русский" if lang == "ru" else "🇬🇧 English"
    with open(path, "w", encoding="utf-8") as f:
        f.write("═"*58 + "\n  🎬 VIRAL CLIPS BOT v3 — ОТЧЁТ\n")
        f.write(f"  Язык: {flag}\n" + "═"*58 + "\n\n")
        for i, (clip, fp) in enumerate(zip(clips, files), 1):
            ss  = f"{int(clip['start']//60):02d}:{int(clip['start']%60):02d}"
            se  = f"{int(clip['end']//60):02d}:{int(clip['end']%60):02d}"
            dur = clip['end'] - clip['start']
            f.write(f"Клип {i}: {clip['title']}\n")
            f.write(f"  Тайминг:   {ss} → {se}  ({dur:.0f} сек)\n")
            f.write(f"  Длина:     {clip.get('duration_reason','—')}\n")
            f.write(f"  Хук:       {clip.get('hook','—')}\n")
            f.write(f"  🔥 Почему: {clip.get('why_viral','—')}\n")
            f.write(f"  Файл:      {fp}\n\n")
    print(f"\n📄 Отчёт: {path}")


# ══════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════

def _ask_next_video() -> tuple[str, bool] | None:
    """
    Показывает меню после завершения обработки.
    Возвращает (source, is_file) или None если выход.
    """
    print("\n" + "─"*58)
    print("  Что делаем дальше?")
    print()
    print("    1 — Обработать новый YouTube URL")
    print("    2 — Обработать файл на компьютере")
    print("    3 — Выйти")
    print("─"*58)

    while True:
        choice = input("  Выбор (1/2/3): ").strip()
        if choice == "1":
            url = input("  YouTube URL: ").strip()
            if not url:
                print("  Ссылка не введена, попробуй снова.")
                continue
            return url, False
        elif choice == "2":
            print("  TIP: перетащи файл в это окно — путь вставится автоматически!")
            path = input("  Путь к файлу: ").strip().strip('"')
            if not path:
                print("  Путь не введён, попробуй снова.")
                continue
            if not os.path.exists(path):
                print(f"  ❌ Файл не найден: {path}")
                continue
            return path, True
        elif choice == "3":
            return None
        else:
            print("  Введи 1, 2 или 3.")


def _process_one(video_path: str, lang_override: str | None = None) -> None:
    """Транскрипция + поиск клипов + рендер для одного видео."""
    global OUTPUT_DIR, CLIP_COUNT, MIN_CLIP_SEC, MAX_CLIP_SEC

    duration = get_duration(video_path)
    log(f"Длина видео: {int(duration//60)} мин {int(duration%60)} сек", "📏")

    segments, lang = transcribe(video_path)
    if lang_override:
        lang = lang_override
    lang_name = "Русский 🇷🇺" if lang == "ru" else f"{lang.upper()} 🌐"
    log(f"Язык: {lang_name}", "🗣️")

    clips = find_viral_moments(segments, duration, lang)
    if not clips:
        print("\n⚠️  Llama не нашёл подходящих моментов.")
        return

    # ── Очищаем temp от аудио-чанков перед рендером (видео нужно для ffmpeg) ──
    import shutil as _sh
    for pat in ("chunk_*.mp3", "chunk_*.wav", "chunk_*.m4a", "*.ass"):
        for f in Path(TEMP_DIR).glob(pat):
            try: f.unlink()
            except: pass
    free_before = _sh.disk_usage(OUTPUT_DIR).free / 1_048_576
    log(f"Свободно перед рендером: {free_before:.0f} МБ", "💾")

    output_files = []
    failed = 0
    total = len(clips[:CLIP_COUNT])
    for i, clip in enumerate(clips[:CLIP_COUNT], 1):
        try:
            fp = render_clip(video_path, clip, segments, i, lang, total_clips=total)
            output_files.append(fp)
        except Exception as e:
            failed += 1
            print(f"\n   ⚠️  Клип {i} пропущен: {e}")
            # Если кончилось место — прекращаем, не пробуем остальные
            if "место" in str(e).lower() or "space" in str(e).lower():
                print("   ⛔ Прекращаю рендер — нет места на диске")
                break
            continue

    if not output_files:
        raise RuntimeError("Все клипы упали при рендере — смотри ошибки выше")
    if failed:
        print(f"\n   ⚠️  Пропущено клипов: {failed} из {total}")

    save_report(clips[:CLIP_COUNT], output_files, lang)

    # ── Полная очистка temp ──
    try:
        shutil.rmtree(TEMP_DIR, ignore_errors=True)
        os.makedirs(TEMP_DIR, exist_ok=True)
        log("Папка temp очищена", "🧹")
    except Exception as e:
        print(f"   ⚠️  Не удалось очистить temp: {e}")

    print("\n" + "═"*58)
    print("  ✅  ВСЁ ГОТОВО!")
    print("═"*58)
    for fp in output_files:
        print(f"  🎬 {fp}")
    abs_out = os.path.abspath(OUTPUT_DIR)
    print(f"\n  📁 Папка с клипами: {abs_out}")

    # Открываем папку в проводнике (Windows/Mac/Linux)
    try:
        if sys.platform == "win32":
            os.startfile(abs_out)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", abs_out])
        else:
            subprocess.Popen(["xdg-open", abs_out])
    except Exception:
        pass


def main():
    global CLIP_COUNT, MIN_CLIP_SEC, MAX_CLIP_SEC, OUTPUT_DIR

    parser = argparse.ArgumentParser(
        description="🎬 Viral Clips Bot v4.3",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Примеры использования:
  python bot.py https://www.youtube.com/watch?v=XXXXX
  python bot.py --file C:\\Videos\\myvideo.mp4
  python bot.py --file C:\\Videos\\myvideo.mp4 --clips 10
        """
    )

    source = parser.add_mutually_exclusive_group(required=False)
    source.add_argument("url",    nargs="?", default=None, help="YouTube ссылка")
    source.add_argument("--file", dest="file",             help="Путь к локальному файлу")

    parser.add_argument("--clips",   type=int, default=CLIP_COUNT,   help=f"Кол-во клипов (def {CLIP_COUNT})")
    parser.add_argument("--min-sec", type=int, default=MIN_CLIP_SEC, help=f"Мин. длина сек (def {MIN_CLIP_SEC})")
    parser.add_argument("--max-sec", type=int, default=MAX_CLIP_SEC, help=f"Макс. длина сек (def {MAX_CLIP_SEC})")
    parser.add_argument("--output",  default=OUTPUT_DIR,             help="Папка вывода")
    parser.add_argument("--temp",    default=None,                   help="Папка временных файлов")
    parser.add_argument("--server",  action="store_true",            help="Серверный режим — без интерактивных меню")

    args = parser.parse_args()

    CLIP_COUNT   = args.clips
    MIN_CLIP_SEC = args.min_sec
    MAX_CLIP_SEC = args.max_sec
    OUTPUT_DIR   = args.output
    if args.temp:
        _set_temp_dir(args.temp)

    # Серверный режим: stdin не tty (subprocess) или флаг --server
    server_mode = getattr(args, "server", False) or not sys.stdin.isatty()

    if not os.environ.get("GROQ_API_KEY"):
        print("\n❌ Нет GROQ_API_KEY!")
        print("   Получить БЕСПЛАТНО: console.groq.com → API Keys")
        sys.exit(1)

    print("\n" + "═"*58)
    print("  🎬  VIRAL CLIPS BOT  v4.3")
    print("  word-by-word karaoke | auto-lang | Llama-70B | зональный анализ")
    print("═"*58)

    os.makedirs(TEMP_DIR,   exist_ok=True)
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # ── Определяем первый источник (из аргументов или интерактивно) ──
    first_url  = args.url
    first_file = args.file

    if not first_url and not first_file:
        if server_mode:
            print("\n❌ Нет источника видео (URL или --file)")
            sys.exit(1)
        # Запущен без аргументов — спрашиваем
        result = _ask_next_video()
        if result is None:
            print("\n  До свидания! 👋")
            return
        src, is_file = result
        if is_file:
            first_file = src
        else:
            first_url = src

    # ── Проверка зависимостей один раз ──
    check_dependencies(need_ytdlp=bool(first_url))

    # ── Главный цикл ──
    current_url  = first_url
    current_file = first_file

    while True:
        try:
            print(f"\n  Источник: {'📂 Файл' if current_file else '▶️  YouTube'}")
            print(f"  {'Файл' if current_file else 'URL'}:     {current_file or current_url}")
            print(f"  Клипов:   до {CLIP_COUNT}  |  Длина: {MIN_CLIP_SEC}–{MAX_CLIP_SEC} сек")
            print(f"  Вывод:    {OUTPUT_DIR}/")
            print("─"*58)

            if current_file:
                video_path = use_local_file(current_file)
            else:
                video_path = download_video(current_url)

            _process_one(video_path)

        except KeyboardInterrupt:
            print("\n\n⛔ Прервано")
            break
        except SystemExit:
            raise
        except Exception as e:
            print(f"\n\n❌ Ошибка: {e}")
            import traceback; traceback.print_exc()
            if server_mode:
                sys.exit(1)  # ← сигнал app.py что задача упала

        # ── Меню следующего видео ──
        if server_mode:
            break
        result = _ask_next_video()
        if result is None:
            print("\n  До свидания! 👋\n")
            break

        src, is_file = result
        if is_file:
            current_file = src
            current_url  = None
        else:
            current_url  = src
            current_file = None


if __name__ == "__main__":
    main()
