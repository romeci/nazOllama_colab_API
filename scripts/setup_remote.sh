#!/bin/bash
# Runtime Bonsai 2 27B (llama.cpp PrismML) — setup destacado no Colab.
# Modelo: Ternary-Bonsai-2-27B-Abliterated-v2-PQ2_0-MTP.gguf (7,66 GB)
# 64K contexto, 100% GPU (-ngl 99), flags do projeto Ternary-Bonsai-2-27B-Docker-Web.
exec > /content/setup.log 2>&1
set -u

ENGINE_URL="https://github.com/PrismML-Eng/llama.cpp/releases/download/prism-b12128-d7b2896/llama-prism-b12128-d7b2896-bin-linux-cuda-12.4-x64.tar.gz"
MODEL_LOCAL="/content/bonsai.gguf"
EXPECTED="7657489696"
SHA256="a4e4c7b578131595c1694354bd6c74d00920df1f5082647a6126899753ebebf8"
PORT=8000

rm -f /content/base_url.txt
pkill -f llama-server 2>/dev/null || true
pkill -f api_proxy.py 2>/dev/null || true
pkill -f cloudflared 2>/dev/null || true
pkill -f 'ollama serve' 2>/dev/null || true
sleep 1

echo "[1/6] motor llama.cpp PrismML"
if [ "$(cat /opt/llama/.ver 2>/dev/null)" != "cuda12.4" ]; then
  mkdir -p /opt/llama
  curl -L --fail -o /tmp/llama.tar.gz "$ENGINE_URL" || { echo "FALHA download motor"; exit 1; }
  tar -xzf /tmp/llama.tar.gz -C /tmp
  D=$(find /tmp -maxdepth 2 -type d -name 'llama-prism-*' | head -1)
  rm -rf /opt/llama; mkdir -p /opt/llama
  cp -a "$D"/. /opt/llama/
  chmod +x /opt/llama/llama-server
  echo "cuda12.4" > /opt/llama/.ver
  rm -rf /tmp/llama.tar.gz "$D"
fi
/opt/llama/llama-server --version 2>&1 | head -2

echo "[2/6] modelo"
HF_URL="https://huggingface.co/BoldingBuilds/Ternary-Bonsai-2-27B-Abliterated-v2-PQ2_0-MTP-GGUF/resolve/main/Ternary-Bonsai-2-27B-Abliterated-v2-PQ2_0-MTP.gguf"
SZ=0; [ -f "$MODEL_LOCAL" ] && SZ=$(stat -c%s "$MODEL_LOCAL")
if [ "$SZ" != "$EXPECTED" ]; then
  if [ -n "${DRIVE_FILE_ID:-}" ]; then
    echo "copiando do Google Drive ($EXPECTED bytes)..."
    curl -L --fail -H "Authorization: Bearer $DRIVE_TOKEN" -o "$MODEL_LOCAL" "https://www.googleapis.com/drive/v3/files/$DRIVE_FILE_ID?alt=media" || { echo "FALHA copia Drive"; exit 1; }
  else
    echo "Drive ainda sem o arquivo; baixando da HuggingFace..."
    curl -L --fail -C - -o "$MODEL_LOCAL" "$HF_URL" || { echo "FALHA download HF"; exit 1; }
  fi
fi
echo "[3/6] conferindo sha256"
GOT=$(sha256sum "$MODEL_LOCAL" | cut -d' ' -f1)
echo "sha256=$GOT"
[ "$GOT" = "$SHA256" ] || echo "AVISO: sha256 diferente (seguindo mesmo assim)"

echo "[4/6] subindo llama-server (64K, -ngl 99)"
CU12=$(python - <<'PYEOF'
import importlib.util, os
r = importlib.util.find_spec("nvidia.cuda_runtime")
c = importlib.util.find_spec("nvidia.cublas")
if r and c:
    p = list(r.submodule_search_locations)[0]
    print(os.path.dirname(os.path.dirname(p)))
PYEOF
)
if [ -z "$CU12" ] || [ ! -f "$CU12/nvidia/cuda_runtime/lib/libcudart.so.12" ]; then
  echo "instalando libs CUDA 12 (pip)..."
  pip -q install nvidia-cuda-runtime-cu12 nvidia-cublas-cu12 || { echo "FALHA pip cuda12"; exit 1; }
  CU12=$(python - <<'PYEOF'
import importlib.util, os
r = importlib.util.find_spec("nvidia.cuda_runtime")
if r:
    p = list(r.submodule_search_locations)[0]
    print(os.path.dirname(os.path.dirname(p)))
PYEOF
)
fi
export LD_LIBRARY_PATH=/opt/llama:$CU12/nvidia/cuda_runtime/lib:$CU12/nvidia/cublas/lib:$LD_LIBRARY_PATH
nohup /opt/llama/llama-server \
  -m "$MODEL_LOCAL" --host 127.0.0.1 --port $PORT --alias bonsai2 \
  -ngl 99 -c 65536 -fa on -ctk q4_0 -ctv q4_0 --jinja \
  --temp 0.6 --top-p 0.95 --top-k 20 --presence-penalty 0.0 \
  --repeat-penalty 1.1 --repeat-last-n 512 \
  --chat-template-kwargs '{"reasoning_effort":"medium"}' \
  --parallel 1 --no-webui \
  --spec-type draft-mtp --spec-draft-n-max 2 \
  > /tmp/llama.log 2>&1 &

echo "[5/6] aguardando /health"
for i in $(seq 1 300); do
  if curl -sf http://127.0.0.1:$PORT/health >/dev/null 2>&1; then
    echo "health ok em ${i}s"
    break
  fi
  if ! pgrep -f llama-server >/dev/null 2>&1; then
    echo "FALHA llama-server morreu"; tail -30 /tmp/llama.log; exit 1
  fi
  sleep 1
done
curl -sf http://127.0.0.1:$PORT/health >/dev/null || { echo "FALHA health"; tail -30 /tmp/llama.log; exit 1; }

echo "[6/6] BASE_URL=http://127.0.0.1:${PORT}/v1"
echo "http://127.0.0.1:${PORT}/v1" > /content/base_url.txt
echo "DONE"
