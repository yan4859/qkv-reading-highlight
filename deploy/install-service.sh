#!/usr/bin/env bash
# 在 Linux 上把網頁程式裝成開機自動啟動的服務（systemd）。先用 sync.sh 把程式放過去。
#   deploy/install-service.sh 主機 [程式資料夾] [服務名稱]
# 埠、要不要開給 Tailscale、跑模型前要不要登記，都寫在資料資料夾的 config.json。
set -euo pipefail
HOST="${1:?用法：deploy/install-service.sh 主機 [程式資料夾] [服務名稱]}"
DIR="${2:-reading-highlight}"; NAME="${3:-reading-highlight}"
ssh "$HOST" "DIR=\$HOME/$DIR; sudo tee /etc/systemd/system/$NAME.service >/dev/null <<UNIT
[Unit]
Description=reading-highlight web app
Wants=network-online.target
After=network-online.target tailscaled.service

[Service]
Type=simple
User=\$USER
WorkingDirectory=\$DIR
ExecStart=\$DIR/.venv/bin/python -m reading_highlight.cli serve
Restart=on-failure
RestartSec=5
KillMode=mixed
TimeoutStopSec=40
Environment=PYTHONUNBUFFERED=1 PATH=\$PATH

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload && sudo systemctl enable -q $NAME && sudo systemctl restart $NAME && sleep 3 && systemctl is-active $NAME"
