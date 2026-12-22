#!/bin/bash
# Runtime Bonsai 2.5 27B (Abliterated, Q2_0) em llama.cpp oficial b13584 (CUDA 12.8), 64K, T4.
# Q2_0 = packing suportado pelo llama.cpp upstream (sem depender dos kernels PrismML).
exec > /content/setup.log 2>&1
set -u

ENG_URL="https://github.com/ggml-org/llama.cpp/releases/download/b13584/llama-b13584-bin-ubuntu-cuda-12.8-x64.tar.gz"
CUD_URL="https://github.com/ggml-org/llama.cpp/releases/download/b13584/cudart-llama-b13584-bin-ubuntu-cuda-12.8-x64.tar.gz"
MODEL=/content/bonsai.gguf
MODEL_NAME="Ternary-Bonsai-2.5-27B-Abliterated-Q2_0.gguf"
HF_URL="https://huggingface.co/onemunanoyo/Ternary-Bonsai-2.5-27B-Abliterated-GGUF/resolve/main/Ternary-Bonsai-2.5-27B-Abliterated-Q2_0.gguf"
EXPECTED=7669900000

pkill -f llama-server 2>/dev/null || true
pkill -f 'ollama serve' 2>/dev/null || true
pkill -f status_server.py 2>/dev/null || true
pkill -f cloudflared 2>/dev/null || true
sleep 1

echo "[1/6] motor llama.cpp upstream b13584 (CUDA 12.8)"
if [ ! -x /opt/llama-up/llama-server ]; then
  rm -rf /opt/llama-up; mkdir -p /opt/llama-up/cudart
  curl -L --fail -o /tmp/up.tar.gz "$ENG_URL" || { echo "FALHA engine"; exit 1; }
  tar -xzf /tmp/up.tar.gz -C /tmp
  D=$(find /tmp -maxdepth 2 -type d -name 'llama-b13584*' | head -1)
  cp -a "$D"/. /opt/llama-up/
  rm -rf "$D" /tmp/up.tar.gz
  curl -L --fail -o /tmp/cud.tar.gz "$CUD_URL" || true
  mkdir -p /tmp/cudx && tar -xzf /tmp/cud.tar.gz -C /tmp/cudx 2>/dev/null || true
  find /tmp/cudx -name '*.so*' -exec cp -a {} /opt/llama-up/cudart/ \; 2>/dev/null || true
  rm -rf /tmp/cud.tar.gz /tmp/cudx
  [ -x /opt/llama-up/llama-server ] || { echo "FALHA extrair engine"; exit 1; }
fi

echo "[2/6] modelo $MODEL_NAME"
SZ=0; [ -f "$MODEL" ] && SZ=$(stat -c%s "$MODEL")
if [ "$SZ" -lt 7500000000 ]; then
  if [ -n "${DRIVE_FILE_ID:-}" ]; then
    echo "copiando do Google Drive..."
    curl -L --fail -H "Authorization: Bearer $DRIVE_TOKEN" -o "$MODEL" "https://www.googleapis.com/drive/v3/files/$DRIVE_FILE_ID?alt=media" || { echo "FALHA copia Drive"; exit 1; }
  else
    echo "baixando da HuggingFace..."
    curl -L --fail -C - -o "$MODEL" "$HF_URL" || { echo "FALHA download"; exit 1; }
  fi
fi

echo "[3/6] libs CUDA (pip + sistema)"
pip -q install nvidia-cuda-runtime-cu12 nvidia-cublas-cu12 2>/dev/null || true
CU12=$(python - <<'PYEOF'
import importlib.util, os
r = importlib.util.find_spec("nvidia.cuda_runtime")
if r:
    print(os.path.dirname(os.path.dirname(list(r.submodule_search_locations)[0])))
PYEOF
)
export LD_LIBRARY_PATH=/opt/llama-up:/opt/llama-up/cudart:/usr/lib64-nvidia:/usr/local/cuda/lib64:$CU12/nvidia/cuda_runtime/lib:$CU12/nvidia/cublas/lib:$LD_LIBRARY_PATH
MISS=$(ldd /opt/llama-up/libggml-cuda.so | grep -c 'not found' || true)
echo "libs faltando: $MISS"
[ "$MISS" = "0" ] || { echo "FALHA libs CUDA"; ldd /opt/llama-up/libggml-cuda.so | grep 'not found'; exit 1; }

echo "[4/6] subindo llama-server (64K, -ngl 99)"
nohup /opt/llama-up/llama-server \
  -m "$MODEL" --host 127.0.0.1 --port 8000 --alias bonsai2 \
  -ngl 99 -c ${CTX:-131072} -fa on -ctk q8_0 -ctv q8_0 --jinja \
  --temp 0.6 --top-p 0.95 --top-k 20 --presence-penalty 0.0 \
  --repeat-penalty 1.1 --repeat-last-n 512 \
  --chat-template-kwargs '{"reasoning_effort":"medium"}' \
  --parallel 1 --no-webui \
  > /tmp/llama.log 2>&1 &

echo "[5/6] aguardando /health"
for i in $(seq 1 300); do
  curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1 && { echo "health ok em ${i}s"; break; }
  pgrep -f 'llama-server' >/dev/null 2>&1 || { echo "FALHA llama-server morreu"; tail -20 /tmp/llama.log; exit 1; }
  sleep 1
done
curl -sf http://127.0.0.1:8000/health >/dev/null || { echo "FALHA health timeout"; tail -20 /tmp/llama.log; exit 1; }
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader

if [ -f /content/status_server.py ]; then
  nohup python /content/status_server.py > /tmp/status_server.log 2>&1 &
fi

echo "[6/6] BASE_URL=http://127.0.0.1:8000/v1"
echo "http://127.0.0.1:8000/v1" > /content/base_url.txt
echo "DONE"
