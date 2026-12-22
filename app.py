"""Dashboard Bonsai 2 — somente dados reais (Colab, VM, Drive, API)."""
import json
import os
import secrets
import subprocess
import sys
import threading
import time

import requests
from flask import Flask, jsonify, render_template, request

import colabctl
import gdrive

BASE = os.path.dirname(os.path.abspath(__file__))
JOBF = os.path.join(BASE, "job.json")
UPLOG = os.path.join(BASE, "upload.log")
NBSTATE = os.path.join(BASE, "notebook_state.json")
NB_NAME = "bonsai2_gpu.ipynb"
NB_URL_FILE = "bonsai2_api.json"
NB_HF = ("https://huggingface.co/onemunanoyo/Ternary-Bonsai-2.5-27B-Abliterated-GGUF/"
         "resolve/main/Ternary-Bonsai-2.5-27B-Abliterated-Q2_0.gguf")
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
    if os.path.exists(NBSTATE):
        try:
            out["notebook"] = json.load(open(NBSTATE))
        except Exception:
            out["notebook"] = {}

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


def notebook_poll_loop(key, url, nb_id):
    """Espera o notebook publicar a URL da API no Drive e grava no OpenCode."""
    state = {"phase": "aguardando execução da célula", "url": url, "nb_id": nb_id,
             "api_url": None, "error": None}

    def save(**kw):
        state.update(kw)
        try:
            with open(NBSTATE, "w") as f:
                json.dump(state, f)
        except Exception:
            pass

    save()
    for i in range(1440):  # até 2h, checando a cada 5s
        try:
            raw = gdrive.read_file(NB_URL_FILE)
            if raw:
                d = json.loads(raw)
                if d.get("url") and d.get("key"):
                    endpoint = d["url"].rstrip("/") + "/v1"
                    try:
                        cfg = json.load(open(OPENCODE_CFG))
                        cfg["providers"]["colab"]["settings"]["baseURL"] = endpoint
                        cfg["providers"]["colab"]["settings"]["apiKey"] = d["key"]
                        with open(OPENCODE_CFG, "w") as f:
                            json.dump(cfg, f, indent=2)
                    except Exception as e:
                        save(error="opencode: " + str(e)[:120])
                    with open(os.path.join(BASE, "runtime_state.json"), "w") as f:
                        json.dump({"base_url": endpoint}, f)
                    job_set(state="done", phase="pronto (notebook)", url=endpoint, error=None)
                    save(phase="pronto — OpenCode configurado", api_url=endpoint)
                    return
        except Exception:
            pass
        if i % 12 == 0:
            save(phase="aguardando execução da célula", verificacao=i // 12 + 1)
        time.sleep(5)
    save(phase="timeout", error="notebook não publicou URL em 2h")
    job_set(state="error", error="timeout: notebook não publicou a URL", phase="erro")


@app.route("/api/notebook", methods=["POST"])
def notebook():
    """Cria o notebook com GPU no Drive, abre no navegador e acompanha a URL."""
    cfg = gdrive.load_config()
    key = secrets.token_urlsafe(24)
    try:
        if not gdrive.file_id(NB_URL_FILE):
            gdrive.put_file(NB_URL_FILE, b"{}")
        url_id = gdrive.file_id(NB_URL_FILE)
        sys.path.insert(0, os.path.join(BASE, "scripts"))
        import notebook_builder
        nb = notebook_builder.build(
            cfg.get("model", ""), int(cfg.get("context", 65536)), NB_HF, url_id, key
        )
        nb_id = gdrive.file_id(NB_NAME)
        nb_id = gdrive.put_file(NB_NAME, json.dumps(nb).encode(), file_id=nb_id)
        url = "https://colab.research.google.com/drive/" + nb_id
        subprocess.run(["open", url], check=False)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:300]}), 500
    with open(NBSTATE, "w") as f:
        json.dump({"phase": "notebook aberto — clique em Conectar e execute a célula",
                   "url": url, "nb_id": nb_id}, f)
    threading.Thread(target=notebook_poll_loop, args=(key, url, nb_id), daemon=True).start()
    return jsonify({"ok": True, "url": url})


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
        try:
            subprocess.run([PY, script, "--once"], cwd=BASE,
                           capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            return jsonify({"ok": False, "error": "tentativa expirou (120s)"})
        log = os.path.join(BASE, "autostart.log")
        tail = open(log).read().strip().splitlines()[-1] if os.path.exists(log) else ""
        return jsonify({"ok": True, "result": tail})
    return jsonify({"ok": False, "error": "ação inválida"}), 400


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8099, debug=False, threaded=True)
