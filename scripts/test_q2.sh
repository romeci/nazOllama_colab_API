#!/bin/bash
exec > /content/test_q2.log 2>&1
set -u
MODEL_URL="https://huggingface.co/onemunanoyo/Ternary-Bonsai-2.5-27B-Abliterated-GGUF/resolve/main/Ternary-Bonsai-2.5-27B-Abliterated-Q2_0.gguf"
MODEL=/content/bonsai25_q2.gguf
ENG_URL="https://github.com/ggml-org/llama.cpp/releases/download/b13584/llama-b13584-bin-ubuntu-cuda-12.8-x64.tar.gz"
CUD_URL="https://github.com/ggml-org/llama.cpp/releases/download/b13584/cudart-llama-b13584-bin-ubuntu-cuda-12.8-x64.tar.gz"

echo "[t1] modelo Q2_0"
SZ=0; [ -f "$MODEL" ] && SZ=$(stat -c%s "$MODEL")
if [ "$SZ" -lt 7600000000 ]; then
  curl -L --fail -C - -o "$MODEL" "$MODEL_URL" || { echo "FALHA download modelo"; exit 1; }
fi

echo "[t2] engine upstream b13584 cuda 12.8"
if [ ! -x /opt/llama-up/llama-server ]; then
  rm -rf /opt/llama-up; mkdir -p /opt/llama-up
  curl -L --fail -o /tmp/up.tar.gz "$ENG_URL" || { echo "FALHA engine"; exit 1; }
  tar -xzf /tmp/up.tar.gz -C /tmp
  D=$(find /tmp -maxdepth 2 -type d -name 'llama-b13584*' | head -1)
  cp -a "$D"/. /opt/llama-up/
  CUD12=$(python - <<'PYEOF'
import importlib.util, os
r = importlib.util.find_spec("nvidia.cuda_runtime")
if r:
    print(os.path.dirname(os.path.dirname(list(r.submodule_search_locations)[0])))
PYEOF
)
  mkdir -p /opt/llama-up/cudart
  if [ -f /opt/llama-up/libggml-cuda.so ] && [ ! -f "$CUD12/nvidia/cuda_runtime/lib/libcudart.so.12" ]; then
    curl -L --fail -o /tmp/cud.tar.gz "$CUD_URL" || true
    tar -xzf /tmp/cud.tar.gz -C /tmp 2>/dev/null || true
    find /tmp -name 'libcudart.so*' -o -name 'libcublas*.so*' | head -10 | xargs -I{} cp -a {} /opt/llama-up/cudart/ 2>/dev/null || true
  fi
  echo "${CUD12}" > /opt/llama-up/.cud12
  chmod +x /opt/llama-up/llama-server
  rm -rf /tmp/up.tar.gz /tmp/cud.tar.gz
fi

echo "[t3] reiniciando llama-server na porta 8000"
pkill -f 'llama-server' 2>/dev/null || true
sleep 2
CUD12=$(cat /opt/llama-up/.cud12 2>/dev/null)
CU_LIB=/opt/llama-up/cudart:/usr/local/cuda/lib64
[ -n "$CUD12" ] && CU_LIB="$CU_LIB:$CUD12/nvidia/cuda_runtime/lib:$CUD12/nvidia/cublas/lib"
export LD_LIBRARY_PATH=/opt/llama-up:$CU_LIB
nohup /opt/llama-up/llama-server \
  -m "$MODEL" --host 127.0.0.1 --port 8000 --alias bonsai2 \
  -ngl 99 -c 65536 -fa on -ctk q4_0 -ctv q4_0 --jinja \
  --temp 0.6 --top-p 0.95 --top-k 20 --presence-penalty 0.0 \
  --repeat-penalty 1.1 --repeat-last-n 512 \
  --chat-template-kwargs '{"reasoning_effort":"medium"}' \
  --parallel 1 --no-webui \
  > /tmp/llama_q2.log 2>&1 &

echo "[t4] aguardando health"
for i in $(seq 1 240); do
  if curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1; then echo "HEALTH_OK em ${i}s"; break; fi
  if ! pgrep -f 'llama-server' >/dev/null 2>&1; then echo "FALHA morreu"; tail -20 /tmp/llama_q2.log; exit 1; fi
  sleep 1
done
curl -sf http://127.0.0.1:8000/health >/dev/null || { echo "FALHA health timeout"; tail -20 /tmp/llama_q2.log; exit 1; }
echo "Q2_READY"
