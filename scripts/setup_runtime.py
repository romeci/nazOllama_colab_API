"""Executado DENTRO do runtime Colab pelo `colab exec` via google-colab-cli.

Instala Ollama, cria o modelo a partir do GGUF no Drive, sobe o proxy
OpenAI-compatible sem senha e o Cloudflare Tunnel, e imprime BASE_URL=...
"""
import os
import re
import shutil
import subprocess
import time

DRIVE = "/content/drive/MyDrive/modelos"
OLLAMA_DIR = DRIVE + "/ollama"
GGUF = DRIVE + "/Huihui-Qwen3.8-27B-Coder390-EfficientThink-abliterated-IQ3_S1.gguf"
HF_URL = (
    "https://huggingface.co/huihui-ai/"
    "Huihui-Qwen3.8-27B-Coder390-EfficientThink-abliterated-GGUF/resolve/main/"
    "Huihui-Qwen3.8-27B-Coder390-EfficientThink-abliterated-IQ3_S1.gguf"
)
TAG = "local:Huihui-Qwen3.8-27B-Coder390-EfficientThink-abliterated-IQ3_S1"


def sh(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)


def http_ok(url):
    import urllib.request
    try:
        urllib.request.urlopen(url, timeout=2)
        return True
    except Exception:
        return False


os.makedirs(OLLAMA_DIR, exist_ok=True)
print("[setup] instalando dependências...")
sh("apt-get -qq update")
sh("apt-get -qq install -y zstd")
if not shutil.which("ollama"):
    r = sh("curl -fsSL https://ollama.com/install.sh | sh")
    print("[setup] ollama install:", r.returncode, r.stdout[-300:], r.stderr[-300:])
if not shutil.which("cloudflared"):
    sh("curl -L --output /usr/local/bin/cloudflared "
       "https://github.com/cloudflare/cloudflared/releases/latest/download/"
       "cloudflared-linux-amd64 && chmod +x /usr/local/bin/cloudflared")
sh("pip -q install fastapi uvicorn httpx")

print("[setup] limpando processos antigos...")
for pat in ["ollama serve", "api_proxy.py", "cloudflared tunnel"]:
    sh("pkill -f '%s'" % pat)
time.sleep(1)

env = {
    **os.environ,
    "OLLAMA_MODELS": OLLAMA_DIR,
    "OLLAMA_HOST": "127.0.0.1:11434",
    "CUDA_VISIBLE_DEVICES": "0",
}

print("[setup] subindo ollama...")
subprocess.Popen(
    ["ollama", "serve"], env=env,
    stdout=open("/tmp/ollama.log", "w"), stderr=subprocess.STDOUT,
)
for _ in range(90):
    if http_ok("http://127.0.0.1:11434/api/tags"):
        break
    time.sleep(1)
else:
    raise RuntimeError("Ollama não subiu: " + open("/tmp/ollama.log").read()[-500:])

print("[setup] criando modelo a partir do GGUF...")
model_path = GGUF
if not os.path.exists(model_path):
    local = "/content/Huihui-Qwen3.8-27B-Coder390-EfficientThink-abliterated-IQ3_S1.gguf"
    expected = 12143609632
    if os.path.exists(local) and os.path.getsize(local) == expected:
        print("[setup] GGUF já presente na VM; pulando download.")
    else:
        print("[setup] Drive sem acesso; baixando da HuggingFace...")
        r = sh("curl -L --fail -C - --output '%s' '%s'" % (local, HF_URL))
        if r.returncode != 0 and not os.path.exists(local):
            raise RuntimeError("download HF falhou: " + r.stderr[-500:])
    model_path = local
mf = OLLAMA_DIR + "/Modelfile.huihui"
with open(mf, "w") as f:
    f.write("FROM " + model_path + "\n")
    f.write("PARAMETER num_ctx 65536\n")
r = subprocess.run(
    ["ollama", "create", TAG, "-f", mf], env=env,
    capture_output=True, text=True, timeout=900,
)
print("[setup] create:", r.returncode, r.stdout[-400:], r.stderr[-400:])
if r.returncode != 0:
    raise RuntimeError("ollama create falhou")

PROXY = '''import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
import uvicorn

UPSTREAM = "http://127.0.0.1:11434"
app = FastAPI()
client = httpx.AsyncClient(timeout=None)

@app.get("/health")
def health():
    return {"ok": True}

@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy(path: str, request: Request):
    url = UPSTREAM + "/" + path
    if request.url.query:
        url += "?" + request.url.query
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in ("host", "authorization", "content-length")}
    req = client.build_request(request.method, url, headers=headers,
                               content=await request.body())
    resp = await client.send(req, stream=True)
    async def gen():
        async for chunk in resp.aiter_bytes():
            yield chunk
        await resp.aclose()
    return StreamingResponse(gen(), status_code=resp.status_code,
                             media_type=resp.headers.get("content-type"))

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
'''
with open("/tmp/api_proxy.py", "w") as f:
    f.write(PROXY)

print("[setup] subindo proxy sem senha...")
subprocess.Popen(
    ["python", "/tmp/api_proxy.py"],
    stdout=open("/tmp/proxy.log", "w"), stderr=subprocess.STDOUT,
)
for _ in range(30):
    if http_ok("http://127.0.0.1:8000/health"):
        break
    time.sleep(1)
else:
    raise RuntimeError("Proxy não subiu: " + open("/tmp/proxy.log").read()[-500:])

print("[setup] abrindo tunnel...")
subprocess.Popen(
    ["cloudflared", "tunnel", "--url", "http://127.0.0.1:8000"],
    stdout=open("/tmp/tunnel.log", "w"), stderr=subprocess.STDOUT,
)
url = None
for _ in range(60):
    m = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com",
                  open("/tmp/tunnel.log").read())
    if m:
        url = m.group(0)
        break
    time.sleep(1)
if not url:
    raise RuntimeError("Tunnel não subiu: " + open("/tmp/tunnel.log").read()[-500:])

base_url = url + "/v1"
with open("/content/base_url.txt", "w") as f:
    f.write(base_url)
print("BASE_URL=" + base_url)
print("[setup] pronto. Mantendo a sessão viva...")
while True:
    time.sleep(60)
