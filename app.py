"""Interface web para gerenciar GPU Colab + modelos no Google Drive."""
import json
import os
import secrets
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta

from flask import Flask, jsonify, render_template, request

import colabctl
import gdrive

BASE = os.path.dirname(os.path.abspath(__file__))
NOTEBOOK = os.path.join(BASE, "notebooks", "colab_gpu_api.ipynb")
CONFIG = os.path.join(BASE, "config.json")
USAGE = os.path.join(BASE, "usage.json")

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET") or secrets.token_hex(32)
UPLOADS = {}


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
    first = (now.replace(day=1) + timedelta(days=32)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    out["quota_reset_at"] = first.isoformat(timespec="seconds")
    return out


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
    return jsonify({
        "connected": connected,
        "config": cfg,
        "runtimes": len(runtimes),
        "usage": usage_info(),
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
    if "api_key" in data:
        cfg["api_key"] = data["api_key"]
    if not cfg.get("api_key"):
        cfg["api_key"] = secrets.token_urlsafe(24)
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
        if "API_KEY = secrets.token_urlsafe(24)" in src:
            cell["source"] = [
                line.replace("API_KEY = secrets.token_urlsafe(24)", "API_KEY = '%s'" % cfg["api_key"])
                for line in cell["source"]
            ]
    out = os.path.join(tempfile.gettempdir(), "colab_gpu_api_configurado.ipynb")
    with open(out, "w") as f:
        json.dump(nb, f)
    return out


@app.route("/api/start", methods=["POST"])
def start():
    cfg = config()
    if not cfg.get("model"):
        return jsonify({"ok": False, "error": "selecione um modelo antes"}), 400
    try:
        path = build_notebook(cfg)
        svc = gdrive.service()
        fid = gdrive.folder_id()
        from googleapiclient.http import MediaFileUpload
        file = svc.files().create(
            body={
                "name": "colab_gpu_api_configurado_%d.ipynb" % int(time.time()),
                "parents": [fid],
            },
            media_body=MediaFileUpload(path),
            fields="id",
        ).execute()
        url = "https://colab.research.google.com/drive/" + file["id"]
        u = load_usage()
        if not u.get("start"):
            u["start"] = datetime.now().isoformat(timespec="seconds")
            save_usage(u)
        open_browser(url)
        return jsonify({"ok": True, "url": url, "model": cfg["model"], "api_key": cfg["api_key"]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/stop", methods=["POST"])
def stop():
    u = load_usage()
    u["start"] = None
    save_usage(u)
    return jsonify(colabctl.stop_all())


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
