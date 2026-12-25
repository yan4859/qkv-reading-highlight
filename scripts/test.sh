#!/usr/bin/env bash
# 全部測試，一個檔案一個行程、同時跑（最多 JOBS 個）。用法：scripts/test.sh [跑幾次]
cd "$(dirname "$0")/.."
PY="${PY:-.venv/bin/python}"; JOBS="${JOBS:-5}"; OUT="$(mktemp -d)"; bad=0
for round in $(seq "${1:-1}"); do
  t0=$SECONDS
  ls tests/test_*.py | xargs -P "$JOBS" -I{} sh -c '"$0" -m pytest -q -rs "$1" > "$2/$(basename "$1").txt" 2>&1; echo "$? $1" >> "$2/codes.$3"' "$PY" {} "$OUT" "$round"
  n=$(grep -hoE '^[0-9]+ passed|[0-9]+ passed' "$OUT"/*.txt | awk '{s+=$1} END {print s+0}')
  fail=$(grep -cv '^0 ' "$OUT/codes.$round"); skip=$(grep -hc '^SKIPPED' "$OUT"/*.txt | awk '{s+=$1} END {print s+0}')
  echo "第 $round 次：通過 $n、跳過 $skip、失敗的檔 $fail（$((SECONDS - t0)) 秒）"
  grep -v '^0 ' "$OUT/codes.$round" | while read -r _ f; do echo "== $f"; tail -40 "$OUT/$(basename "$f").txt"; done
  grep -h '^SKIPPED' "$OUT"/*.txt
  [ "$fail" = 0 ] || bad=1
done
rm -rf "$OUT"; exit $bad
