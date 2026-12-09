#!/usr/bin/env bash
# Run on your Mac from the bot folder:  ./deploy.sh
# Copies the folder to the Debian server and (re)builds the Docker container there.
set -euo pipefail

SERVER="yevhenii@192.168.0.61"   # <-- EDIT
REMOTE_DIR="ecoflow"                        # relative to the home dir on the server

if [ ! -f requirements.txt ]; then
  echo "requirements.txt not found. Create it first (e.g. 'pip freeze > requirements.txt' inside .venv)."
  exit 1
fi
if [ ! -f .env ]; then
  echo ".env not found. Copy .env.example to .env and fill it in."
  exit 1
fi

echo "==> Copying files to $SERVER:~/$REMOTE_DIR"
COPYFILE_DISABLE=1 tar -czf - \
  --exclude='.venv' --exclude='*/.venv' \
  --exclude='__pycache__' --exclude='*/__pycache__' \
  --exclude='*.pyc' \
  --exclude='.git' --exclude='*/.git' \
  --exclude='quota_all.json' \
  --exclude='./data' --exclude='./deye_raw' --exclude='./watch' \
  --exclude='.telegram_chats.json' --exclude='.alert_state.json' \
  --exclude='.telegram_chat_id' --exclude='.dashboard_message_id' \
  --exclude='.pytest_cache' \
  . | ssh "$SERVER" "mkdir -p ~/$REMOTE_DIR && tar -xzf - -C ~/$REMOTE_DIR"

echo "==> Keeping subscriptions: copy them out of the old container on the first deploy with ./data"
ssh -t "$SERVER" "cd ~/$REMOTE_DIR && mkdir -p data && chmod 700 data && \
  if [ ! -f data/.telegram_chats.json ] && sudo docker ps -a --format '{{.Names}}' | grep -qx ecoflow-bot; then \
    sudo docker cp ecoflow-bot:/app/.telegram_chats.json data/.telegram_chats.json 2>/dev/null && \
    sudo chown \$(id -u):\$(id -g) data/.telegram_chats.json && chmod 600 data/.telegram_chats.json && \
    echo 'Subscriptions copied to data/'; \
  fi; true"

echo "==> Securing .env and starting the container"
ssh -t "$SERVER" "cd ~/$REMOTE_DIR && chmod 600 .env && sudo docker compose up -d --build && sudo docker compose ps"

echo "==> Done. Logs: ssh -t $SERVER 'cd ~/$REMOTE_DIR && sudo docker compose logs -f'"
