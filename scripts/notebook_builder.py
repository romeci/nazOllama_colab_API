"""Monta o notebook oficial do Colab (GPU nas Notebook Settings) que sobe o Bonsai.

O notebook publica a URL da API de volta no Drive para o dashboard ler.
"""


def build(model_name, ctx, hf_url, url_file_id, api_key):
    shell = f"""#!/bin/bash
set -u
exec > /content/bonsai_setup.log 2>&1
echo "[1/5] baixando modelo {model_name}"
[ -s /content/bonsai.gguf ] || curl -L --fail -C - -o /content/bonsai.gguf "{hf_url}"
echo "[2/5] llama.cpp b13584 CUDA 12.8"
if [ ! -x /opt/llama-up/llama-server ]; then
  mkdir -p /opt/llama-up/cudart
  curl -L --fail -o /tmp/up.tar.gz https://github.com/ggml-org/llama.cpp/releases/download/b13584/llama-b13584-bin-ubuntu-cuda-12.8-x64.tar.gz
  tar -xzf /tmp/up.tar.gz -C /tmp
  D=$(find /tmp -maxdepth 2 -type d -name 'llama-b13584*' | head -1)
  cp -a "$D"/. /opt/llama-up/
  curl -L --fail -o /tmp/cud.tar.gz https://github.com/ggml-org/llama.cpp/releases/download/b13584/cudart-llama-b13584-bin-ubuntu-cuda-12.8-x64.tar.gz || true
  mkdir -p /tmp/cudx && tar -xzf /tmp/cud.tar.gz -C /tmp/cudx 2>/dev/null || true
  find /tmp/cudx -name '*.so*' -exec cp -a {{}} /opt/llama-up/cudart/ \\; 2>/dev/null || true
fi
pip -q install nvidia-cuda-runtime-cu12 nvidia-cublas-cu12 2>/dev/null || true
CU12=$(python - <<'PYEOF'
import importlib.util, os
r = importlib.util.find_spec("nvidia.cuda_runtime")
print(os.path.dirname(os.path.dirname(list(r.submodule_search_locations)[0])) if r else "")
PYEOF
)
export LD_LIBRARY_PATH=/opt/llama-up:/opt/llama-up/cudart:/usr/lib64-nvidia:/usr/local/cuda/lib64:$CU12/nvidia/cuda_runtime/lib:$CU12/nvidia/cublas/lib:$LD_LIBRARY_PATH
echo "[3/5] subindo llama-server ({ctx} contexto, -ngl 99)"
nohup /opt/llama-up/llama-server \\
  -m /content/bonsai.gguf --host 127.0.0.1 --port 8000 --alias bonsai2 \\
  -ngl 99 -c {ctx} -fa on -ctk q8_0 -ctv q8_0 --jinja \\
  --api-key {api_key} --parallel 1 --no-webui \\
  > /tmp/llama_nb.log 2>&1 &
for i in $(seq 1 300); do
  curl -sf http://127.0.0.1:8000/health >/dev/null && {{ echo "health ok ${{i}}s"; break; }}
  sleep 1
done
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader
echo "[4/5] tnel publico (cloudflared)"
[ -x /content/cloudflared ] || curl -L --fail -o /content/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
chmod +x /content/cloudflared
nohup /content/cloudflared tunnel --url http://127.0.0.1:8000 --no-autoupdate > /content/cf.log 2>&1 &
for i in $(seq 1 120); do
  U=$(grep -oE 'https://[a-zA-Z0-9-]+\\.trycloudflare\\.com' /content/cf.log | head -1 || true)
  [ -n "$U" ] && {{ echo "$U" > /content/cf_url.txt; break; }}
  sleep 1
done
[ -s /content/cf_url.txt ] || {{ echo "FALHA tunnel"; tail -20 /content/cf.log; exit 1; }}
echo "DONE — URL em /content/cf_url.txt"
"""
    cell = (
        "import subprocess, time, os, json\n"
        "open('/content/setup_bonsai.sh', 'w').write(%r)\n"
        "subprocess.Popen(['bash', '/content/setup_bonsai.sh'], start_new_session=True)\n"
        "print('SETUP BONSAI LANÇADO — acompanhe em /content/bonsai_setup.log')\n"
        "for i in range(900):\n"
        "    if os.path.exists('/content/cf_url.txt') and os.path.getsize('/content/cf_url.txt') > 0:\n"
        "        break\n"
        "    time.sleep(1)\n"
        "else:\n"
        "    raise RuntimeError('timeout: tunnel não publicou URL; veja /content/bonsai_setup.log')\n"
        "from google.colab import auth\n"
        "auth.authenticate_user()\n"
        "from googleapiclient.discovery import build\n"
        "from googleapiclient.http import MediaInMemoryUpload\n"
        "url = open('/content/cf_url.txt').read().strip()\n"
        "data = json.dumps({'url': url, 'key': %r}).encode()\n"
        "svc = build('drive', 'v3')\n"
        "svc.files().update(fileId=%r, media_body=MediaInMemoryUpload(data, 'application/json')).execute()\n"
        "print('URL PUBLICADA:', url)\n"
    ) % (shell, api_key, url_file_id)
    return {
        "cells": [
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "# Bonsai 2 · T4 16 GB\n",
                    "Caminho oficial: **Ambiente de execução → Alterar tipo de ambiente → GPU (T4)**.\n",
                    "Depois conecte e execute a célula abaixo. O dashboard grava a URL no OpenCode automaticamente.\n",
                ],
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [cell],
            },
        ],
        "metadata": {
            "accelerator": "GPU",
            "colab": {"provenance": [], "name": "Bonsai 2 · T4 16 GB"},
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        },
        "nbformat": 4,
        "nbformat_minor": 0,
    }
