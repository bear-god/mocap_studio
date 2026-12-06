#!/usr/bin/env bash
# fetch_parallel.sh — HTTP Range 分块并行下载 + 组装 + sha256 校验
#
# 为什么需要它：本机国际线路单连接只有 6–10 KB/s，而系统代理对并行连接近乎线性叠加，
# 所以慢速境外资产（Pi4 / SMPL-H）必须分块并行才能在一个小时内拿完。
# 出处与实测记录：.scratch/video-to-glb-v1/research/resource-channels.md §6
#
# 用法：
#   URL=https://... SIZE=1995767812 OUT=/path/file.safetensors \
#   SHA256=fefacac1... CHUNK=524288 CONC=64 ./scripts/fetch_parallel.sh
#
# 特性：
#   - 断点续传：完整的分块留在 $PARTS，重跑只补缺失/损坏的块
#   - 幂等：$OUT 已存在且 sha256 匹配则直接返回 0
#   - 每块独立校验长度并重试 5 次，失败不写半成品
#   - 组装先写 $OUT.tmp 再 mv，避免半截文件被下游误用
set -euo pipefail

: "${URL:?需要 URL}" "${SIZE:?需要 SIZE（字节）}" "${OUT:?需要 OUT}"
CHUNK="${CHUNK:-524288}"
CONC="${CONC:-32}"
PARTS="${PARTS:-${OUT}.parts}"
RETRIES="${RETRIES:-5}"

sha_ok() {
  [ -f "$OUT" ] || return 1
  [ "$(stat -c%s "$OUT" 2>/dev/null || echo 0)" = "$SIZE" ] || return 1
  if [ -n "${SHA256:-}" ]; then
    echo "$SHA256  $OUT" | sha256sum -c --status - || return 1
  fi
  return 0
}

if sha_ok; then
  echo "[fetch] 已存在且校验通过，跳过：$OUT"
  exit 0
fi

mkdir -p "$PARTS" "$(dirname "$OUT")"
N=$(( (SIZE + CHUNK - 1) / CHUNK ))
echo "[fetch] 总大小 $SIZE B，分块 $N × $CHUNK B，并发 $CONC，目标 $OUT"

chunk() {
  local i=$1
  local off=$(( i * CHUNK )) end=$(( i * CHUNK + CHUNK - 1 ))
  [ "$end" -ge "$SIZE" ] && end=$(( SIZE - 1 ))
  local want=$(( end - off + 1 ))
  local f; f=$(printf '%s/%06d.part' "$PARTS" "$i")
  if [ -f "$f" ] && [ "$(stat -c%s "$f")" = "$want" ]; then return 0; fi
  local a
  for a in $(seq 1 "$RETRIES"); do
    if curl -sSL --fail --connect-timeout 30 --max-time 1800 \
         -r "${off}-${end}" "$URL" -o "$f.tmp" 2>/dev/null \
       && [ "$(stat -c%s "$f.tmp" 2>/dev/null || echo 0)" = "$want" ]; then
      mv "$f.tmp" "$f"
      return 0
    fi
    rm -f "$f.tmp"
    sleep $(( a * 2 ))
  done
  echo "FAILED chunk $i (offset $off)" >&2
  return 1
}
export -f chunk
export CHUNK SIZE PARTS URL RETRIES

# 心跳：后台每 30 秒报一次已完成块数，便于观察长任务
(
  while true; do
    sleep 30
    done_n=$(find "$PARTS" -name '*.part' -type f 2>/dev/null | wc -l)
    echo "[fetch] 进度 ${done_n}/${N} 块 ($(( done_n * 100 / N ))%)"
  done
) &
HEARTBEAT=$!
trap 'kill "$HEARTBEAT" 2>/dev/null || true' EXIT

seq 0 $(( N - 1 )) | xargs -P "$CONC" -n 1 bash -c 'chunk "$@"' _

kill "$HEARTBEAT" 2>/dev/null || true
trap - EXIT

missing=$(find "$PARTS" -name '*.part' -type f | wc -l)
if [ "$missing" -ne "$N" ]; then
  echo "[fetch] 错误：只有 $missing/$N 块，未组装" >&2
  exit 1
fi

echo "[fetch] 组装 $OUT"
find "$PARTS" -name '*.part' -type f | sort | xargs cat > "$OUT.tmp"
mv "$OUT.tmp" "$OUT"

if [ -n "${SHA256:-}" ]; then
  echo "$SHA256  $OUT" | sha256sum -c -
  echo "[fetch] 校验通过"
else
  echo "[fetch] 完成（未提供 SHA256，跳过校验）"
fi
echo "[fetch] 可清理分块目录：$PARTS"
