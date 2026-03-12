# ViralCut — Полная инструкция по деплою

## Что ты получишь

- Сайт **ViralCut** — красивый интерфейс для твоего бота
- Вставляешь YouTube URL или загружаешь файл → бот нарезает клипы
- Видишь прогресс в реальном времени (живой лог)
- Скачиваешь готовые клипы прямо из браузера
- История всех задач в SQLite базе

---

## Структура проекта

```
viralcut/
├── bot.py                    ← твой бот (не трогаем)
├── requirements.txt          ← зависимости бота
├── web/
│   ├── app.py                ← FastAPI сервер
│   ├── database.py           ← SQLite / SQLAlchemy
│   ├── viralcut.db           ← база данных (создаётся автоматически)
│   ├── uploads/              ← загружаемые видео (временно)
│   ├── outputs/              ← готовые клипы (по папкам job_id)
│   ├── static/
│   │   └── index.html        ← весь фронтенд
│   └── requirements_web.txt  ← доп. зависимости
└── deploy/
    ├── setup.sh              ← автоустановка на сервер
    ├── nginx.conf            ← конфиг Nginx
    ├── viralcut.service      ← systemd сервис
    └── DEPLOY.md             ← эта инструкция
```

---

## Шаг 1 — Выбор сервера

Рекомендую **Hetzner Cloud** — дёшево и быстро.

Нужна конфигурация:
- **CPU:** минимум 4 ядра (для faster-whisper)
- **RAM:** минимум 4 ГБ
- **Диск:** 40 ГБ (видео занимают место)
- **OS:** Ubuntu 22.04 или 24.04

**Рекомендуемые серверы:**

| Хостинг | Сервер | Цена | Подходит |
|---------|--------|------|---------|
| Hetzner | CX31 (4 CPU, 8GB) | ~€8/мес | ✅ Отлично |
| Hetzner | CX21 (2 CPU, 4GB) | ~€5/мес | ✅ Норм |
| DigitalOcean | 4GB Droplet | ~$24/мес | ✅ |
| Linode | Nanode 4GB | ~$24/мес | ✅ |

**Ссылки:**
- Hetzner: https://www.hetzner.com/cloud (рекомендую)
- DigitalOcean: https://www.digitalocean.com

---

## Шаг 2 — Создать сервер

### Hetzner (пример):
1. Зарегистрируйся на hetzner.com
2. Cloud → Projects → Create Server
3. Location: Helsinki или Nuremberg
4. Image: **Ubuntu 22.04**
5. Type: CX31
6. Добавь SSH ключ или запомни root пароль
7. Нажми Create & Buy

---

## Шаг 3 — Подключиться по SSH

```bash
ssh root@YOUR_SERVER_IP
```

---

## Шаг 4 — Загрузить проект на сервер

### Вариант А — через scp (с компьютера):
```bash
# На ТВОЁМ компьютере (не на сервере):
scp -r /путь/к/папке/viralcut root@YOUR_SERVER_IP:/opt/viralcut
```

### Вариант Б — через git:
```bash
# На сервере:
apt-get install -y git
git clone https://github.com/ТВОЙ_РЕПОЗИТОРИЙ /opt/viralcut
```

### Вариант В — вручную через FileZilla (SFTP):
1. Открой FileZilla
2. Host: sftp://YOUR_SERVER_IP
3. Username: root, Password: твой пароль
4. Перетащи папку viralcut в /opt/

---

## Шаг 5 — Автоматическая установка

```bash
# На сервере:
cd /opt/viralcut
chmod +x deploy/setup.sh
bash deploy/setup.sh
```

Скрипт сделает сам:
- Установит Python, ffmpeg, nginx
- Создаст виртуальное окружение
- Установит все зависимости
- Настроит systemd и nginx

---

## Шаг 6 — Вставить API ключ

```bash
nano /etc/systemd/system/viralcut.service
```

Найди строку:
```
Environment=GROQ_API_KEY=ВСТАВЬ_КЛЮЧ_СЮДА
```

Замени `ВСТАВЬ_КЛЮЧ_СЮДА` на свой ключ с https://console.groq.com

Сохрани (Ctrl+O, Enter, Ctrl+X) и примени:
```bash
systemctl daemon-reload
systemctl start viralcut
systemctl status viralcut
```

---

## Шаг 7 — Настроить домен (опционально)

Если у тебя есть домен:

1. В настройках DNS добавь A-запись:
   ```
   @ → YOUR_SERVER_IP
   ```

2. Обнови nginx конфиг:
   ```bash
   nano /etc/nginx/sites-available/viralcut
   # Замени YOUR_DOMAIN.COM на твой домен
   ```

3. Перезапусти nginx:
   ```bash
   nginx -t && systemctl reload nginx
   ```

4. Получи бесплатный SSL (Let's Encrypt):
   ```bash
   certbot --nginx -d your-domain.com
   ```
   Certbot сам обновит nginx конфиг для HTTPS.

---

## Шаг 8 — Проверить что всё работает

```bash
# Статус сервиса:
systemctl status viralcut

# Логи в реальном времени:
journalctl -u viralcut -f

# Открой в браузере:
# http://YOUR_SERVER_IP  или  https://your-domain.com
```

---

## Полезные команды

```bash
# Перезапустить приложение:
systemctl restart viralcut

# Посмотреть логи:
journalctl -u viralcut -n 100

# Обновить проект (если используешь git):
cd /opt/viralcut && git pull
systemctl restart viralcut

# Размер базы и клипов:
du -sh /opt/viralcut/web/viralcut.db
du -sh /opt/viralcut/web/outputs/

# Очистить старые клипы (старше 7 дней):
find /opt/viralcut/web/outputs -mtime +7 -name "*.mp4" -delete
```

---

## Где что хранится

| Путь | Что |
|------|-----|
| `/opt/viralcut/web/viralcut.db` | База данных SQLite (история задач) |
| `/opt/viralcut/web/outputs/JOB_ID/` | Готовые клипы по задачам |
| `/opt/viralcut/web/uploads/` | Загруженные видео (временно) |
| `/etc/systemd/system/viralcut.service` | Конфиг сервиса (API ключ) |
| `/etc/nginx/sites-available/viralcut` | Конфиг Nginx |

---

## Если что-то не работает

**Сервис не стартует:**
```bash
journalctl -u viralcut -n 50
# Ищи строки с ERROR
```

**Nginx 502 Bad Gateway:**
```bash
systemctl status viralcut
# Проверь, запущен ли uvicorn на порту 8000
```

**Бот не видит ffmpeg:**
```bash
which ffmpeg
# Должен вернуть /usr/bin/ffmpeg
```

**Groq API ошибка:**
```bash
# Проверь ключ:
grep GROQ /etc/systemd/system/viralcut.service
```

**Загрузка большого файла зависает:**
```bash
# Проверь client_max_body_size в nginx конфиге
nano /etc/nginx/sites-available/viralcut
# Параметр: client_max_body_size 4096M;
```

---

## Запуск локально (для тестирования)

```bash
cd viralcut/web
pip install -r requirements_web.txt
export GROQ_API_KEY=gsk_...
python app.py
# Открой http://localhost:8000
```

---

## База данных

SQLite файл `viralcut.db` хранит таблицу `jobs`:

| Поле | Тип | Описание |
|------|-----|----------|
| id | String | UUID задачи |
| source | String | URL или путь к файлу |
| source_type | String | "url" или "file" |
| status | String | pending/running/done/error |
| clips_count | Integer | Количество клипов |
| created_at | DateTime | Когда создана |
| finished_at | DateTime | Когда завершена |
| error_msg | Text | Текст ошибки если есть |
| output_dir | String | Путь к папке с клипами |
| log | Text | Полный лог выполнения |

Посмотреть базу:
```bash
apt install sqlite3
sqlite3 /opt/viralcut/web/viralcut.db
.tables
SELECT id, status, clips_count, created_at FROM jobs ORDER BY created_at DESC LIMIT 10;
.quit
```
