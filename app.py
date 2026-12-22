"""Interface web para gerenciar GPU Colab + modelos no Google Drive."""
import json
import os
import secrets
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta

import requests

from flask import Flask, jsonify, render_template, request

import colabctl
import gdrive

BASE = os.path.dirname(os.path.abspath(__file__))
NOTEBOOK = os.path.join(BASE, "notebooks", "colab_gpu_api.ipynb")
CONFIG = os.path.join(BASE, "config.json")
USAGE = os.path.join(BASE, "usage.json")
JOBS_FILE = os.path.join(BASE, "jobs.json")
OPENCODE_CONFIG = "/Users/dev/.config/opencode/opencode.json"

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.secret_key = os.environ.get("FLASK_SECRET") or secrets.token_hex(32)
UPLOADS = {}
START_JOBS = {}
USAGE_CACHE = {"ts": 0, "data": {}}


def load_jobs():
    if os.path.exists(JOBS_FILE):
        with open(JOBS_FILE) as f:
            return json.load(f)
    return {}


def save_jobs(jobs):
    with open(JOBS_FILE, "w") as f:
        json.dump(jobs, f, indent=2)


_j = load_jobs()
for _v in _j.values():
    if _v.get("state") == "running":
        _v["state"] = "error"
        _v["error"] = "serviço reiniciado; clique em Ligar novamente"
save_jobs(_j)


def config():
    return gdrive.load_config()


def save_config(cfg):
    gdrive.save_config(cfg)


@app.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


def load_usage():
    if os.path.exists(USAGE):
        with open(USAGE) as f:
            return json.load(f)
    return {"start": None, "limit_hours": 12}


def save_usage(u):
    with open(USAGE, "w") as f:
        json.dump(u, f, indent=2)


def cached_quota():
    if time.time() - USAGE_CACHE["ts"] > 60:
        try:
            USAGE_CACHE["data"] = colabctl.usage()
        except Exception:
            pass
        USAGE_CACHE["ts"] = time.time()
    return USAGE_CACHE["data"]


def usage_info():
    u = load_usage()
    now = datetime.now()
    limit_h = float(u.get("limit_hours", 12))
    out = {
        "limit_hours": limit_h,
        "note": "Estimativa local: a API do Colab não expõe o saldo de compute units.",
    }
    if u.get("start"):
        start = datetime.fromisoformat(u["start"])
        elapsed = max(0, (now - start).total_seconds())
        remaining = max(0, limit_h * 3600 - elapsed)
        out.update({
            "running": True,
            "start": u["start"],
            "elapsed": int(elapsed),
            "remaining": int(remaining),
            "session_reset_at": (start + timedelta(hours=limit_h)).isoformat(timespec="seconds"),
        })
    else:
        out.update({
            "running": False,
            "start": None,
            "elapsed": 0,
            "remaining": int(limit_h * 3600),
            "session_reset_at": None,
        })
    out["quota_reset_at"] = None
    out["quota_note"] = (
        "Compute units não resetam dia 1: expiram 90 dias após cada depósito, "
        "e o depósito mensal segue a data da sua assinatura."
    )
    return out


def sync_cli_auth():
    """Reusa o token Google do app na CLI do Colab (sem abrir navegador)."""
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        vals = {}
        env_file = os.path.join(base, ".env")
        if os.path.exists(env_file):
            for line in open(env_file):
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    vals[k] = v.strip('"').strip("'")
        cid = vals.get("GOOGLE_ONE_API_AUTH_CLIENT_ID")
        secret = vals.get("GOOGLE_ONE_API_AUTH_CLIENT_SECRET")
        if not cid or not secret or not os.path.exists(gdrive.TOKEN):
            return
        with open(gdrive.TOKEN) as f:
            tok = json.load(f)
        refresh = tok.get("refresh_token")
        if not refresh:
            return
        adc = {
            "client_id": cid,
            "client_secret": secret,
            "refresh_token": refresh,
            "type": "authorized_user",
        }
        p = os.path.expanduser("~/.config/gcloud/application_default_credentials.json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            json.dump(adc, f)
        cfg = {
            "installed": {
                "client_id": cid,
                "client_secret": secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        }
        with open(os.path.expanduser("~/.colab-cli-oauth-config.json"), "w") as f:
            json.dump(cfg, f)
    except Exception:
        pass


sync_cli_auth()


def open_browser(url):
    try:
        subprocess.run(["open", url], check=False)
    except Exception:
        pass


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status")
def status():
    cfg = config()
    connected = gdrive.creds() is not None
    runtimes = []
    if connected:
        r = colabctl.runtimes()
        runtimes = r.get("runtimes", []) if isinstance(r, dict) else []
    endpoint = colabctl.load_state().get("base_url")
    gpu = {"status": None, "models": [], "latency_ms": None}
    if endpoint:
        base = endpoint[:-3] if endpoint.endswith("/v1") else endpoint
        t0 = time.time()
        try:
            r = requests.get(base + "/health", timeout=5)
            gpu["status"] = r.status_code
            gpu["latency_ms"] = int((time.time() - t0) * 1000)
            m = requests.get(base + "/v1/models", timeout=5).json()
            gpu["models"] = m.get("data", [])
        except Exception as e:
            gpu["error"] = str(e)[:150]
        try:
            st = requests.get("http://127.0.0.1:8124/status", timeout=5).json()
            gpu["vm"] = st
        except Exception:
            pass
    log_tail = ""
    log_path = os.path.join(BASE, "setup.log")
    if os.path.exists(log_path):
        with open(log_path) as f:
            log_tail = f.read()[-1500:]
    if gpu.get("vm", {}).get("log"):
        log_tail = gpu["vm"]["log"][-1500:]

    return jsonify({
        "connected": connected,
        "config": cfg,
        "runtimes": len(runtimes),
        "usage": usage_info(),
        "quota": cached_quota(),
        "upload_log": (open(os.path.join(BASE, "upload.log")).read().strip() if os.path.exists(os.path.join(BASE, "upload.log")) else ""),
        "endpoint": endpoint,
        "gpu": gpu,
        "log": log_tail,
        "starting": any(v.get("state") == "running" for v in load_jobs().values()),
    })


@app.route("/api/auth", methods=["POST"])
def auth():
    # Desktop app: o próprio google-auth abre o navegador e escuta no loopback.
    try:
        gdrive.run_oauth()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/models")
def models():
    try:
        return jsonify({"ok": True, "files": gdrive.list_models()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/upload", methods=["POST"])
def upload():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "nenhum arquivo"}), 400
    tmp = os.path.join(tempfile.gettempdir(), f.filename)
    f.save(tmp)
    try:
        file = gdrive.upload(tmp)
        return jsonify({"ok": True, "file": file})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


@app.route("/api/upload_url", methods=["POST"])
def upload_from_url():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    name = (data.get("name") or "").strip()
    if not url or not name:
        return jsonify({"ok": False, "error": "informe URL e nome"}), 400
    job = secrets.token_hex(4)
    state = {"state": "running", "bytes": 0, "total": None, "error": None, "file": None}
    UPLOADS[job] = state

    def work():
        def progress(done, total):
            state["bytes"] = done
            state["total"] = total
        try:
            state["file"] = gdrive.upload_url(url, name, progress)
            state["state"] = "done"
        except Exception as e:
            state["state"] = "error"
            state["error"] = str(e)

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"ok": True, "job": job})


@app.route("/api/upload_status/<job>")
def upload_status(job):
    return jsonify(UPLOADS.get(job, {"state": "unknown"}))


@app.route("/api/download", methods=["POST"])
def download():
    data = request.get_json(silent=True) or {}
    try:
        path = gdrive.download(data.get("id", ""), data.get("name", "modelo"))
        return jsonify({"ok": True, "path": path})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/config", methods=["POST"])
def update_config():
    data = request.get_json(silent=True) or {}
    cfg = config()
    if "model" in data:
        cfg["model"] = data["model"]
    if "context" in data:
        try:
            cfg["context"] = int(data["context"])
        except (TypeError, ValueError):
            pass
    save_config(cfg)
    return jsonify({"ok": True, "config": cfg})


def build_notebook(cfg):
    with open(NOTEBOOK) as f:
        nb = json.load(f)
    for cell in nb["cells"]:
        src = "".join(cell.get("source", []))
        if "MODELO = " in src:
            cell["source"] = [
                line.replace("MODELO = 'qwen2.5:7b'", "MODELO = '%s'" % cfg["model"])
                for line in cell["source"]
            ]
    out = os.path.join(tempfile.gettempdir(), "colab_gpu_api_configurado.ipynb")
    with open(out, "w") as f:
        json.dump(nb, f)
    return out


@app.route("/api/start", methods=["POST"])
def start():
    job = secrets.token_hex(4)
    state = {"state": "running", "error": None, "url": None}
    jobs = load_jobs()
    jobs[job] = state
    save_jobs(jobs)

    def work():
        try:
            u = load_usage()
            u["start"] = datetime.now().isoformat(timespec="seconds")
            save_usage(u)
            state["url"] = colabctl.start()
            try:
                with open(OPENCODE_CONFIG) as f:
                    oc = json.load(f)
                oc["providers"]["colab"]["settings"]["baseURL"] = state["url"]
                with open(OPENCODE_CONFIG, "w") as f:
                    json.dump(oc, f, indent=2)
            except Exception:
                pass
            state["state"] = "done"
        except Exception as e:
            state["state"] = "error"
            state["error"] = str(e)
        j = load_jobs()
        j[job] = state
        save_jobs(j)

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"ok": True, "job": job})


@app.route("/api/start_status/<job>")
def start_status(job):
    return jsonify(load_jobs().get(job, {"state": "unknown"}))


@app.route("/api/stop", methods=["POST"])
def stop():
    u = load_usage()
    u["start"] = None
    save_usage(u)
    return jsonify(colabctl.stop())


@app.route("/api/usage", methods=["POST"])
def set_usage():
    data = request.get_json(silent=True) or {}
    u = load_usage()
    try:
        u["limit_hours"] = float(data.get("limit_hours", 12))
    except (TypeError, ValueError):
        pass
    if "start" in data:
        u["start"] = data.get("start")
    save_usage(u)
    return jsonify({"ok": True, "usage": usage_info()})


if __name__ == "__main__":
    os.makedirs(os.path.join(BASE, "downloads"), exist_ok=True)
    app.run(host="127.0.0.1", port=8099, debug=False)
