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
print("[setup] verificando dependências...")
if not shutil.which("zstd"):
    sh("apt-get -qq update && apt-get -qq install -y zstd")
if not shutil.which("ollama"):
    r = sh("curl -fsSL https://ollama.com/install.sh | sh")
    print("[setup] ollama install:", r.returncode, r.stdout[-300:], r.stderr[-300:])
if not shutil.which("cloudflared"):
    sh("curl -L --output /usr/local/bin/cloudflared "
       "https://github.com/cloudflare/cloudflared/releases/latest/download/"
       "cloudflared-linux-amd64 && chmod +x /usr/local/bin/cloudflared")
try:
    import fastapi, uvicorn, httpx
except ImportError:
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
    stdin=subprocess.DEVNULL, start_new_session=True,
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
        token = os.environ.get("DRIVE_TOKEN", "")
        fid = os.environ.get("DRIVE_FILE_ID", "")
        if token and fid:
            print("[setup] baixando do Google Drive...")
            url = "https://www.googleapis.com/drive/v3/files/%s?alt=media" % fid
            r = sh("curl -L --fail -H 'Authorization: Bearer %s' --output '%s' '%s'" % (token, local, url))
        else:
            print("[setup] baixando da HuggingFace...")
            r = sh("curl -L --fail -C - --output '%s' '%s'" % (local, HF_URL))
        if r.returncode != 0 and not os.path.exists(local):
            raise RuntimeError("download falhou: " + r.stderr[-500:])
    model_path = local
mf = OLLAMA_DIR + "/Modelfile.huihui"
with open(mf, "w") as f:
    f.write("FROM " + model_path + "\n")
    f.write("PARAMETER num_ctx %s\n" % os.environ.get("CTX", "65536"))
r = subprocess.run(
    ["ollama", "create", TAG, "-f", mf], env=env,
    capture_output=True, text=True, timeout=900,
)
print("[setup] create:", r.returncode, r.stdout[-400:], r.stderr[-400:])
if r.returncode != 0:
    raise RuntimeError("ollama create falhou")

PROXY = '''import asyncio
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse, Response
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
    body = await request.body()
    req = client.build_request(request.method, url, headers=headers, content=body)

    # Requisições normais (/models, /api/ps, /api/tags) são JSON simples.
    if request.method == "GET" or b'stream' not in body or b"true" not in body:
        resp = await client.send(req, stream=True)
        content = await resp.aread()
        await resp.aclose()
        return Response(content=content, status_code=resp.status_code,
                        media_type=resp.headers.get("content-type"))

    async def gen():
        # O Ollama só envia headers após processar o prompt; mantém a conexão viva.
        send_task = asyncio.create_task(client.send(req, stream=True))
        while not send_task.done():
            yield ": keepalive\\n\\n"
            await asyncio.sleep(10)
        resp = await send_task
        queue = asyncio.Queue()
        async def pump():
            try:
                async for chunk in resp.aiter_bytes():
                    await queue.put(chunk)
            finally:
                await queue.put(None)
                await resp.aclose()
        task = asyncio.create_task(pump())
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=15)
            except asyncio.TimeoutError:
                yield ": keepalive\\n\\n"
                continue
            if item is None:
                break
            yield item
        await task

    return StreamingResponse(gen(), status_code=200, media_type="text/event-stream")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
'''
with open("/tmp/api_proxy.py", "w") as f:
    f.write(PROXY)

print("[setup] subindo proxy sem senha...")
subprocess.Popen(
    ["python", "/tmp/api_proxy.py"],
    stdout=open("/tmp/proxy.log", "w"), stderr=subprocess.STDOUT,
    stdin=subprocess.DEVNULL, start_new_session=True,
)
for _ in range(30):
    if http_ok("http://127.0.0.1:8000/health"):
        break
    time.sleep(1)
else:
    raise RuntimeError("Proxy não subiu: " + open("/tmp/proxy.log").read()[-500:])

print("[setup] abrindo tunnel (localtunnel)...")
subprocess.Popen(
    ["npx", "-y", "localtunnel", "--port", "8000"],
    stdout=open("/tmp/tunnel.log", "w"), stderr=subprocess.STDOUT,
    stdin=subprocess.DEVNULL, start_new_session=True,
)
url = None
for _ in range(60):
    m = re.search(r"https://[a-zA-Z0-9-]+\.loca\.lt",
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
print("[setup] pronto. Serviços em segundo plano.")
