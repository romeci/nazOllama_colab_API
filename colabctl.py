"""Controle do Colab: REST API (runtimes) e google-colab-cli (execução headless)."""
import json
import os
import re
import subprocess
import time

import gdrive

BASE = "https://colaboratory.googleapis.com/v1beta"
ROOT = os.path.dirname(os.path.abspath(__file__))
COLAB = os.path.expanduser("~/.local/bin/colab")
REMOTE_SCRIPT = os.path.join(ROOT, "scripts", "setup_runtime.py")
SESSION = "gpuapi"
STATE = os.path.join(ROOT, "runtime_state.json")


# ---------- REST API (assignments) ----------

def _get(path):
    s = gdrive.authorized_session()
    if not s:
        return {"error": "Google não conectado"}
    r = s.get(BASE + path, timeout=30)
    try:
        return r.json()
    except Exception:
        return {"error": r.text[:300], "status": r.status_code}


def specs():
    return _get("/runtimespecs")


def runtimes():
    return _get("/runtimes")


def delete_runtime(name):
    s = gdrive.authorized_session()
    if not s:
        return {"error": "Google não conectado"}
    r = s.delete(BASE + "/runtimes/" + name, timeout=30)
    return {"status": r.status_code, "text": r.text[:300]}


def stop_all():
    res = runtimes()
    names = [r.get("name") for r in res.get("runtimes", []) if r.get("name")]
    out = []
    for n in names:
        out.append(delete_runtime(n))
    return {"deletados": len(out), "resultados": out}


# ---------- google-colab-cli (headless) ----------

def cli(*args, timeout=600):
    env = {**os.environ}
    env["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.expanduser(
        "~/.config/gcloud/application_default_credentials.json"
    )
    cmd = [COLAB, "--auth", "adc", *args]
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, env=env, timeout=timeout
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 1, "", "colab CLI não encontrado")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 1, "", "timeout")


def load_state():
    if os.path.exists(STATE):
        with open(STATE) as f:
            return json.load(f)
    return {"base_url": None}


def save_state(s):
    with open(STATE, "w") as f:
        json.dump(s, f, indent=2)


def cli_stop_all_sessions():
    """Encerra TODAS as sessões da CLI, inclusive as criadas sem nome."""
    r = cli("sessions", timeout=120)
    text = (r.stdout or "") + (r.stderr or "")
    names = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and "]" in line:
            name = line.split("]", 1)[1].split("|", 1)[0].strip()
            if name and name.lower() not in ("no active sessions found on server.",):
                names.append(name)
    for n in names:
        cli("stop", "-s", n, timeout=180)
    return names


def _session_ready():
    r = cli("status", "-s", SESSION, timeout=120)
    text = (r.stdout or "") + (r.stderr or "")
    # Qualquer estado (READY, IDLE ou BUSY) significa que a VM existe.
    # Reaproveitá-la evita reinstalar e rebaixar o modelo de 12 GB.
    return SESSION in text and "not found" not in text.lower()


def start():
    """Reaproveita o runtime T4 (sem desligar a VM) e sobe tudo por API."""
    old = load_state().get("pid")
    if old:
        try:
            os.kill(old, 15)
        except Exception:
            pass
    stop_all()
    if _session_ready():
        # Mantém a VM (e o GGUF já baixado); mata só a execução anterior.
        cli("restart-kernel", "-s", SESSION, timeout=180)
    else:
        cli_stop_all_sessions()
        r = cli("new", "-s", SESSION, "--gpu", "T4", timeout=300)
        output = (r.stdout or "") + (r.stderr or "")
        if "READY" not in output:
            raise RuntimeError("colab new falhou: " + output[-500:])
    state = load_state()
    state["base_url"] = None
    state["pid"] = None
    save_state(state)

    # Sem drivemount: ele abre página de autorização toda vez e não é necessário,
    # o modelo é baixado da HuggingFace direto na VM.
    # Execução de longa duração: mantém o kernel vivo e os processos filhos ativos.
    env = {**os.environ}
    env["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.expanduser(
        "~/.config/gcloud/application_default_credentials.json"
    )
    extra = []
    try:
        files = gdrive.list_models()
        fid = next((f["id"] for f in files if f["name"].lower().endswith(".gguf")), None)
        c = gdrive.creds()
        if fid and c:
            if not c.valid and c.refresh_token:
                from google.auth.transport.requests import Request
                c.refresh(Request())
            ctx = config().get("context", 65536)
            extra = ["--env", "DRIVE_TOKEN=" + c.token, "--env", "DRIVE_FILE_ID=" + fid,
                     "--env", "CTX=" + str(ctx)]
    except Exception:
        pass

    log = open(os.path.join(ROOT, "setup.log"), "w")
    proc = subprocess.Popen(
        [COLAB, "--auth", "adc", "exec", "-s", SESSION,
         "-f", REMOTE_SCRIPT, "--timeout", "0"] + extra,
        stdout=log, stderr=subprocess.STDOUT, env=env,
    )
    state = load_state()
    state["pid"] = proc.pid
    save_state(state)

    log_path = os.path.join(ROOT, "setup.log")
    for _ in range(300):  # até ~25 min
        time.sleep(2)
        try:
            text = open(log_path).read()
        except Exception:
            continue
        m = re.search(r"BASE_URL=(\S+)", text)
        if m:
            state = load_state()
            state["base_url"] = m.group(1)
            save_state(state)
            return state["base_url"]
        if proc.poll() is not None:
            raise RuntimeError("exec terminou antes da URL: " + text[-800:])
    raise RuntimeError("setup não entregou a BASE_URL a tempo; veja setup.log")


def stop():
    state = load_state()
    pid = state.get("pid")
    if pid:
        try:
            os.kill(pid, 15)
        except Exception:
            pass
    r = cli("stop", "-s", SESSION, timeout=180)
    rest = stop_all()
    state = load_state()
    state["base_url"] = None
    state["pid"] = None
    save_state(state)
    local_url = os.path.join(ROOT, "base_url.txt")
    if os.path.exists(local_url):
        os.remove(local_url)
    return {
        "cli": (r.stdout or "")[-300:],
        "deletados": rest.get("deletados", 0),
    }


def usage():
    r = cli("usage", timeout=120)
    text = (r.stdout or "") + (r.stderr or "")
    out = {}
    m = re.search(r"balance:\s*([\d.]+)\s*compute units", text)
    if m:
        out["balance"] = float(m.group(1))
    m = re.search(r"rate:\s*([\d.]+)/hr", text)
    if m:
        out["rate"] = float(m.group(1))
    m = re.search(r"assignments:\s*(\d+)", text)
    if m:
        out["assignments"] = int(m.group(1))
    out["raw"] = text.strip()[:300]
    return out
