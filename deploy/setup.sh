#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════
#  ViralCut — автоматическая установка на Ubuntu 22.04/24.04
#  Запускать от root: bash setup.sh
# ══════════════════════════════════════════════════════════
set -e

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
ok()   { echo -e "${GREEN}[✓]${NC} $1"; }
warn() { echo -e "${YELLOW}[!]${NC} $1"; }
fail() { echo -e "${RED}[✗] $1${NC}"; exit 1; }

# ── Проверка root ──────────────────────────────────────────
[[ $EUID -ne 0 ]] && fail "Запускай от root: sudo bash setup.sh"

echo ""
echo "══════════════════════════════════════════"
echo "   ViralCut — Server Setup"
echo "══════════════════════════════════════════"
echo ""

# ── Переменные ─────────────────────────────────────────────
APP_DIR="/opt/viralcut"
APP_USER="viralcut"
REPO_URL=""   # оставь пустым — скрипт скопирует текущую папку

# ── Системные пакеты ───────────────────────────────────────
echo "→ Обновляю систему и ставлю зависимости..."
apt-get update -qq
apt-get install -y -qq \
    python3 python3-pip python3-venv python3-dev \
    ffmpeg nginx certbot python3-certbot-nginx \
    git curl wget build-essential \
    libsndfile1 libgomp1
ok "Системные пакеты установлены"

# ── Пользователь ────────────────────────────────────────────
if ! id "$APP_USER" &>/dev/null; then
    useradd -r -s /usr/sbin/nologin -m -d "$APP_DIR" "$APP_USER"
    ok "Пользователь $APP_USER создан"
else
    ok "Пользователь $APP_USER уже существует"
fi

# ── Папка приложения ────────────────────────────────────────
mkdir -p "$APP_DIR"
chown -R "$APP_USER":"$APP_USER" "$APP_DIR"
ok "Папка $APP_DIR готова"

# ── Копируем файлы проекта ──────────────────────────────────
# Скрипт должен запускаться из папки проекта viralcut/
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

echo "→ Копирую проект из $PROJECT_DIR в $APP_DIR..."
rsync -a --exclude='__pycache__' --exclude='*.pyc' --exclude='.git' \
    "$PROJECT_DIR/" "$APP_DIR/"
chown -R "$APP_USER":"$APP_USER" "$APP_DIR"
ok "Файлы скопированы"

# ── Python venv ─────────────────────────────────────────────
echo "→ Создаю Python venv..."
sudo -u "$APP_USER" python3 -m venv "$APP_DIR/venv"
ok "venv создан"

# ── Зависимости: бот ──────────────────────────────────────
echo "→ Устанавливаю зависимости бота (это займёт 1-3 мин)..."
sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install --quiet --upgrade pip
sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install --quiet \
    -r "$APP_DIR/requirements.txt"
ok "Зависимости бота установлены"

# ── Зависимости: веб ──────────────────────────────────────
echo "→ Устанавливаю веб-зависимости..."
sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install --quiet \
    -r "$APP_DIR/web/requirements_web.txt"
ok "Веб-зависимости установлены"

# ── Systemd сервис ───────────────────────────────────────────
echo "→ Настраиваю systemd сервис..."
cp "$SCRIPT_DIR/viralcut.service" /etc/systemd/system/viralcut.service

warn "Не забудь вставить GROQ_API_KEY в /etc/systemd/system/viralcut.service"
warn "  Environment=GROQ_API_KEY=gsk_..."

systemctl daemon-reload
systemctl enable viralcut
ok "Systemd сервис настроен"

# ── Nginx ─────────────────────────────────────────────────
echo "→ Настраиваю Nginx..."
cp "$SCRIPT_DIR/nginx.conf" /etc/nginx/sites-available/viralcut
ln -sf /etc/nginx/sites-available/viralcut /etc/nginx/sites-enabled/viralcut
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
ok "Nginx настроен"

# ── Папки для данных ─────────────────────────────────────────
mkdir -p "$APP_DIR/web/uploads" "$APP_DIR/web/outputs"
chown -R "$APP_USER":"$APP_USER" "$APP_DIR/web"

# ── Запуск ────────────────────────────────────────────────
echo ""
echo "══════════════════════════════════════════"
echo -e "  ${GREEN}Установка завершена!${NC}"
echo "══════════════════════════════════════════"
echo ""
echo "Следующие шаги:"
echo ""
echo "  1. Вставь Groq API ключ:"
echo "     nano /etc/systemd/system/viralcut.service"
echo "     # Найди строку: Environment=GROQ_API_KEY=..."
echo "     systemctl daemon-reload"
echo ""
echo "  2. Замени домен в nginx конфиге:"
echo "     nano /etc/nginx/sites-available/viralcut"
echo "     # Строка: server_name YOUR_DOMAIN.COM;"
echo "     nginx -t && systemctl reload nginx"
echo ""
echo "  3. Запусти приложение:"
echo "     systemctl start viralcut"
echo "     systemctl status viralcut"
echo ""
echo "  4. Получи SSL сертификат (если есть домен):"
echo "     certbot --nginx -d your-domain.com"
echo ""
echo "  5. Открой сайт: http://$(curl -s ifconfig.me 2>/dev/null || echo 'YOUR_SERVER_IP')"
echo ""
