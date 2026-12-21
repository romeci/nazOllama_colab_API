#!/bin/bash
# Setup destacado no runtime Colab. Roda em background e registra progresso em /content/setup.log
exec > /content/setup.log 2>&1
set -u
echo "[1/7] dependencias"
which zstd >/dev/null 2>&1 || (apt-get -qq update && apt-get -qq install -y zstd)
which ollama >/dev/null 2>&1 || curl -fsSL https://ollama.com/install.sh | sh
if ! which cloudflared >/dev/null 2>&1; then
  curl -L -o /usr/local/bin/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
  chmod +x /usr/local/bin/cloudflared
fi
python -c "import fastapi, uvicorn, httpx" 2>/dev/null || pip -q install fastapi uvicorn httpx
rm -f /content/base_url.txt
pkill -f 'ollama serve' 2>/dev/null || true
pkill -f api_proxy.py 2>/dev/null || true
pkill -f cloudflared 2>/dev/null || true

echo "[2/7] ollama"
export OLLAMA_MODELS="$OLLAMA_DIR"
export OLLAMA_HOST=127.0.0.1:11434
export CUDA_VISIBLE_DEVICES=0
export OLLAMA_KEEP_ALIVE=24h
nohup ollama serve >/tmp/ollama.log 2>&1 &
for i in $(seq 1 90); do curl -sf http://127.0.0.1:11434/api/tags >/dev/null && break; sleep 1; done
curl -sf http://127.0.0.1:11434/api/tags >/dev/null || { echo "FALHA ollama"; exit 1; }

echo "[3/7] modelo"
LOCAL=/content/model.gguf
SZ=0; [ -f "$LOCAL" ] && SZ=$(stat -c%s "$LOCAL")
if [ "$SZ" != "$EXPECTED" ]; then
  echo "copiando do Drive ($EXPECTED bytes)..."
  curl -L --fail -H "Authorization: Bearer $DRIVE_TOKEN" -o "$LOCAL" "https://www.googleapis.com/drive/v3/files/$DRIVE_FILE_ID?alt=media"
fi
printf 'FROM %s\nPARAMETER num_ctx %s\n' "$LOCAL" "$CTX" > /content/Modelfile
ollama create "$TAG" -f /content/Modelfile || { echo "FALHA create"; exit 1; }

echo "[4/7] proxy"
cat > /tmp/api_proxy.py <<'PYEOF'
import asyncio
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
    if request.method == "GET" or b"stream" not in body or b"true" not in body:
        resp = await client.send(req)
        return Response(content=resp.content, status_code=resp.status_code,
                        media_type=resp.headers.get("content-type"))
    async def gen():
        send_task = asyncio.create_task(client.send(req, stream=True))
        while not send_task.done():
            yield ": keepalive\n\n"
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
        asyncio.create_task(pump())
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=15)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue
            if item is None:
                break
            yield item
    return StreamingResponse(gen(), status_code=200, media_type="text/event-stream")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
PYEOF
nohup python /tmp/api_proxy.py >/tmp/proxy.log 2>&1 &
for i in $(seq 1 30); do curl -sf http://127.0.0.1:8000/health >/dev/null && break; sleep 1; done
curl -sf http://127.0.0.1:8000/health >/dev/null || { echo "FALHA proxy"; cat /tmp/proxy.log; exit 1; }

echo "[5/7] tunnel"
nohup cloudflared tunnel --url http://127.0.0.1:8000 >/tmp/tunnel.log 2>&1 &
URL=""
for i in $(seq 1 60); do
  URL=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' /tmp/tunnel.log | head -1)
  [ -n "$URL" ] && break
  sleep 1
done
[ -z "$URL" ] && { echo "FALHA tunnel"; cat /tmp/tunnel.log; exit 1; }
echo "${URL}/v1" > /content/base_url.txt
echo "[6/7] BASE_URL=${URL}/v1"
echo "[7/7] DONE"
