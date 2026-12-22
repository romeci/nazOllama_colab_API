"""Servidor de status em tempo real dentro da VM (porta 8002). stdlib pura."""
import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer


def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def status():
    gpu = sh("nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw --format=csv,noheader")
    procs = sh("nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader")
    log = ""
    for p in ("/content/setup.log", "/tmp/llama_q2.log", "/tmp/ollama_b.log"):
        if os.path.exists(p):
            try:
                log += "== " + p + " ==\n" + open(p, errors="replace").read()[-1200:] + "\n"
            except Exception:
                pass
    return {"gpu": gpu, "procs": procs, "log": log[-2500:]}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps(status()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8002), H).serve_forever()
