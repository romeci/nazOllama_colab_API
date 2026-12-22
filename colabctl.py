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
REMOTE_SH = os.path.join(ROOT, "scripts", "setup_remote.sh")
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


SSH_KEY = os.path.expanduser("~/.ssh/id_ed25519_colab")
SSH_LOCAL_PORT = 8123


def _ssh_tunnel():
    """Garante o tunel SSH local (localhost:8123 -> VM:8000), sem Cloudflare."""
    import subprocess as sp
    pid = load_state().get("ssh_pid")
    if pid:
        try:
            os.kill(pid, 0)
            return
        except Exception:
            pass
    proxy = "%s --auth adc ssh -s %s -i %s --proxy-mode" % (COLAB, SESSION, SSH_KEY)
    cmd = ["ssh", "-i", SSH_KEY, "-o", "StrictHostKeyChecking=no",
           "-o", "UserKnownHostsFile=/dev/null", "-o", "ExitOnForwardFailure=yes",
           "-o", "ServerAliveInterval=30",
           "-o", "ProxyCommand=" + proxy,
           "-N", "-L", "%d:127.0.0.1:8000" % SSH_LOCAL_PORT,
           "-L", "8124:127.0.0.1:8002", "root@colab"]
    proc = sp.Popen(cmd, stdout=open(os.path.join(ROOT, "ssh_tunnel.log"), "w"),
                    stderr=sp.STDOUT, stdin=sp.DEVNULL, start_new_session=True)
    time.sleep(3)
    state = load_state()
    state["ssh_pid"] = proc.pid
    save_state(state)


def start(on_phase=None):
    """Dispara o setup do Bonsai (llama-server) destacado e acompanha por chamadas curtas."""
    say = on_phase or (lambda p: None)
    say("verificando sessão Colab")
    if not _session_ready():
        stop_all()
        cli_stop_all_sessions()
        allocated = False
        last = ""
        for attempt in range(10):
            say("alocando T4 (tentativa %d)" % (attempt + 1))
            r = cli("new", "-s", SESSION, "--gpu", "T4", timeout=300)
            output = (r.stdout or "") + (r.stderr or "")
            last = output.strip()[-300:]
            if "READY" in output:
                allocated = True
                break
            if "503" not in output:
                break
            time.sleep(20)
        if not allocated:
            raise RuntimeError("colab new falhou: " + last)
    state = load_state()
    state["base_url"] = None
    save_state(state)

    cfg = gdrive.load_config()
    files = gdrive.list_models()
    want = cfg.get("model", "")
    gguf = next((f for f in files if f["name"] == want), None)
    if gguf is None:
        # ainda nao subiu para o Drive: a VM baixa da HuggingFace
        gguf = {"id": "", "name": want}
    c = gdrive.creds()
    if not c:
        raise RuntimeError("token Google indisponivel")
    if not c.valid and c.refresh_token:
        from google.auth.transport.requests import Request
        c.refresh(Request())

    say("enviando scripts para a VM")
    cli("upload", "-s", SESSION, REMOTE_SH, "/content/setup_remote.sh", timeout=120)
    cli("upload", "-s", SESSION, os.path.join(ROOT, "scripts", "status_server.py"), "/content/status_server.py", timeout=60)

    def q(v):
        return "'" + str(v).replace("'", "'\\''") + "'"

    env_lines = [
        "DRIVE_TOKEN=" + q(c.token),
        "DRIVE_FILE_ID=" + q(gguf["id"]),
    ]
    env_text = "export " + "\nexport ".join(env_lines) + "\n"
    body = (
        "import subprocess\n"
        "open('/content/setup_env.sh','w').write(%r)\n"
        "subprocess.Popen(['bash','-lc','source /content/setup_env.sh; nohup bash /content/setup_remote.sh >/dev/null 2>&1 &'], start_new_session=True)\n"
        "print('LAUNCHED')\n"
    ) % env_text
    say("iniciando setup na VM")
    r = subprocess.run([COLAB, "--auth", "adc", "exec", "-s", SESSION],
                       input=body, capture_output=True, text=True, timeout=120)
    if "LAUNCHED" not in (r.stdout or ""):
        raise RuntimeError("launcher falhou: " + (r.stdout + r.stderr)[-500:])

    poll = ("import os\n"
            "p='/content/base_url.txt'\n"
            "print('BASE_URL=' + open(p).read().strip() if os.path.exists(p) else 'PENDING')\n"
            "print(open('/content/setup.log').read()[-400:] if os.path.exists('/content/setup.log') else '')\n")
    log_path = os.path.join(ROOT, "setup.log")
    say("aguardando modelo 64K na GPU")
    for _ in range(120):
        time.sleep(10)
        try:
            pr = subprocess.run([COLAB, "--auth", "adc", "exec", "-s", SESSION, "--timeout", "0"],
                                input=poll, capture_output=True, text=True, timeout=45)
        except subprocess.TimeoutExpired:
            continue
        out = (pr.stdout or "")
        with open(log_path, "w") as f:
            f.write(out[-2000:])
        m = re.search(r"BASE_URL=(\S+)", out)
        if m:
            say("abrindo túnel SSH")
            _ssh_tunnel()
            url = "http://127.0.0.1:%d/v1" % SSH_LOCAL_PORT
            state = load_state()
            state["base_url"] = url
            save_state(state)
            return url
        if "FALHA" in out:
            raise RuntimeError("setup falhou: " + out[-600:])
    raise RuntimeError("timeout aguardando setup")


def stop():
    state = load_state()
    for k in ("pid", "ssh_pid"):
        pid = state.get(k)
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
    state["ssh_pid"] = None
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
