"""Dashboard Bonsai 2 — somente dados reais (Colab, VM, Drive, API)."""
import json
import os
import secrets
import subprocess
import threading
import time

import requests
from flask import Flask, jsonify, render_template, request

import colabctl
import gdrive

BASE = os.path.dirname(os.path.abspath(__file__))
JOBF = os.path.join(BASE, "job.json")
UPLOG = os.path.join(BASE, "upload.log")
API = "http://127.0.0.1:8123"
VMS = "http://127.0.0.1:8124"
OPENCODE_CFG = "/Users/dev/.config/opencode/opencode.json"
PY = os.path.join(BASE, "venv", "bin", "python")

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
LOCK = threading.Lock()
CACHE = {"t": 0, "v": None}


def job_get():
    if os.path.exists(JOBF):
        with open(JOBF) as f:
            return json.load(f)
    return {"state": "idle"}


def job_set(**kw):
    j = job_get()
    j.update(kw)
    with open(JOBF, "w") as f:
        json.dump(j, f)


# se o dashboard reiniciou no meio de um job, ele nao está mais rodando
if job_get().get("state") == "running":
    job_set(state="error", error="dashboard reiniciou durante a operação; clique em Ligar novamente")


def _http_json(url, timeout=3):
    try:
        r = requests.get(url, timeout=timeout)
        return r.status_code, (r.json() if "json" in r.headers.get("content-type", "") else None)
    except Exception:
        return None, None


def read_upload():
    if not os.path.exists(UPLOG):
        return None
    try:
        t = open(UPLOG).read().strip()
    except Exception:
        return None
    if not t:
        return None
    if " DONE " in t:
        return {"text": t, "done": True}
    parts = t.rsplit(" ", 1)
    if len(parts) == 2 and "/" in parts[1]:
        try:
            a, b = parts[1].split("/")
            return {"name": parts[0], "bytes": int(a), "total": int(b), "done": False}
        except Exception:
            pass
    if t.endswith(" starting"):
        return {"text": t, "done": False}
    return {"text": t, "done": False}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/state")
def state():
    now = time.time()
    cfg = gdrive.load_config()
    out = {"config": {"model": cfg.get("model"), "context": cfg.get("context", 65536)}, "job": job_get()}

    try:
        files = gdrive.list_models()
        out["drive"] = [{"name": f["name"], "size": int(f.get("size", 0))} for f in files]
    except Exception as e:
        out["drive"] = []
        out["drive_error"] = str(e)[:120]

    code, _ = _http_json(API + "/health", 2)
    out["api"] = {"up": code == 200}
    if code == 200:
        _, models = _http_json(API + "/v1/models", 2)
        out["api"]["models"] = [m.get("id") for m in (models or {}).get("data", [])]

    vcode, vm = _http_json(VMS + "/status", 2)
    out["vm"] = vm if vcode == 200 else None

    out["upload"] = read_upload()

    aup = os.path.join(BASE, "autostart.log")
    nxt = os.path.join(BASE, "autostart_next.json")
    info = {}
    if os.path.exists(nxt):
        try:
            info = json.load(open(nxt))
        except Exception:
            pass
    out["autostart"] = {
        "running": bool(subprocess.run(["pgrep", "-f", "scripts/autostart.py"],
                                       capture_output=True).stdout.strip()),
        "log": open(aup).read().strip().splitlines()[-6:] if os.path.exists(aup) else [],
        "next_ts": info.get("next_ts"),
        "delay": info.get("delay", 0),
        "fails": info.get("fails", 0),
    }

    if now - CACHE["t"] > 15:
        try:
            r = colabctl.runtimes()
            CACHE["v"] = len(r.get("runtimes", [])) if isinstance(r, dict) else 0
        except Exception:
            CACHE["v"] = None
        CACHE["t"] = now
    out["sessions"] = CACHE["v"]
    out["tunnel_pid"] = colabctl.load_state().get("ssh_pid")
    return jsonify(out)


@app.route("/api/start", methods=["POST"])
def start():
    if job_get().get("state") == "running":
        return jsonify({"ok": False, "error": "já existe uma operação em andamento"}), 409
    job_set(state="running", error=None, phase="iniciando", started=time.time())

    def work():
        try:
            url = colabctl.start(on_phase=lambda p: job_set(phase=p))
            job_set(state="done", phase="pronto", url=url)
            try:
                d = json.load(open(OPENCODE_CFG))
                d["providers"]["colab"]["settings"]["baseURL"] = url
                json.dump(d, open(OPENCODE_CFG, "w"), indent=2)
            except Exception:
                pass
        except Exception as e:
            job_set(state="error", error=str(e)[:500], phase="erro")

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/stop", methods=["POST"])
def stop():
    if job_get().get("state") == "running":
        return jsonify({"ok": False, "error": "operação em andamento"}), 409
    job_set(state="running", error=None, phase="desligando")
    try:
        colabctl.stop()
        job_set(state="idle", phase="desligado", error=None)
    except Exception as e:
        job_set(state="error", error=str(e)[:500])
    return jsonify({"ok": True})


@app.route("/api/upload", methods=["POST"])
def upload():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    name = (data.get("name") or "").strip()
    if not url or not name:
        return jsonify({"ok": False, "error": "informe URL e nome"}), 400
    log = open(UPLOG, "w")
    log.write(name + " starting\n")
    log.close()
    with open(os.path.join(BASE, "upload_nohup.log"), "w") as errf:
        subprocess.Popen([PY, os.path.join(BASE, "scripts", "upload_drive.py"), url, name],
                         stdout=errf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True, cwd=BASE)
    return jsonify({"ok": True})


@app.route("/api/select", methods=["POST"])
def select():
    data = request.get_json(silent=True) or {}
    model = (data.get("model") or "").strip()
    if not model:
        return jsonify({"ok": False, "error": "modelo vazio"}), 400
    cfg = gdrive.load_config()
    cfg["model"] = model
    gdrive.save_config(cfg)
    return jsonify({"ok": True})


@app.route("/api/context", methods=["POST"])
def context():
    data = request.get_json(silent=True) or {}
    try:
        ctx = int(data.get("context"))
        assert 2048 <= ctx <= 262144
    except Exception:
        return jsonify({"ok": False, "error": "contexto inválido (2048–262144)"}), 400
    cfg = gdrive.load_config()
    cfg["context"] = ctx
    gdrive.save_config(cfg)
    return jsonify({"ok": True})


@app.route("/api/autoheal", methods=["POST"])
def autoheal():
    """Controla o loop de tentativa da T4, tudo pelo dashboard."""
    data = request.get_json(silent=True) or {}
    action = (data.get("action") or "").strip()
    script = os.path.join(BASE, "scripts", "autostart.py")

    def running():
        return bool(subprocess.run(["pgrep", "-f", "scripts/autostart.py"],
                                   capture_output=True).stdout.strip())

    if action == "start":
        if running():
            return jsonify({"ok": True, "already": True})
        with open(os.path.join(BASE, "autostart_nohup.log"), "w") as errf:
            subprocess.Popen([PY, script], stdout=errf, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True, cwd=BASE)
        return jsonify({"ok": True})
    if action == "stop":
        subprocess.run(["pkill", "-f", "scripts/autostart.py"], capture_output=True)
        return jsonify({"ok": True})
    if action == "try":
        threading.Thread(
            target=lambda: subprocess.run([PY, script, "--once"], cwd=BASE,
                                          capture_output=True),
            daemon=True,
        ).start()
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "ação inválida"}), 400


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8099, debug=False, threaded=True)
