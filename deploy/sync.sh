#!/usr/bin/env bash
# 把程式同步到另一台電腦，並在那邊建好 Python 環境。
#   deploy/sync.sh 主機 [那邊的程式資料夾] [那邊的資料資料夾]
# 只同步程式；資料資料夾不會動到（程式資料夾裡的 data 捷徑指向它）。
set -euo pipefail
HOST="${1:?用法：deploy/sync.sh 主機 [程式資料夾] [資料資料夾]}"
DIR="${2:-reading-highlight}"
DATA="${3:-$DIR-data}"
cd "$(dirname "$0")/.."
rsync -a --delete \
  --exclude .git --exclude .venv --exclude /data --exclude __pycache__ --exclude .pytest_cache --exclude /dist --exclude /macos/build \
  ./ "$HOST":"$DIR"/
ssh "$HOST" "set -e
  mkdir -p ~/$DATA
  [ -L ~/$DIR/data ] || ln -s ~/$DATA ~/$DIR/data
  cd ~/$DIR && PATH=\$HOME/.local/bin:\$PATH uv sync -q --frozen"
echo "synced to $HOST:~/$DIR"
