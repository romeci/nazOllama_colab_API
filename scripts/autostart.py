"""Auto-heal: espera a T4 ficar disponível no Colab e sobe tudo sozinho.

Roda fora do dashboard (processo independente). A cada 60s tenta alocar a T4;
quando consegue, executa o setup remoto + túnel SSH via colabctl.start().
"""
import os
import subprocess
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

COLAB = os.path.expanduser("~/.local/bin/colab")
LOG = os.path.join(ROOT, "autostart.log")
ENV = dict(os.environ)
ENV["COLAB_CLI_REQUEST_TIMEOUT"] = "30"
ENV["COLAB_CLI_ASSIGN_RETRIES"] = "0"
ENV["COLAB_CLI_RETRY_BACKOFF"] = "1"


def log(msg):
    line = "[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg)
    with open(LOG, "a") as f:
        f.write(line + "\n")
    print(line, flush=True)


def api_up():
    try:
        import requests
        return requests.get("http://127.0.0.1:8123/health", timeout=2).status_code == 200
    except Exception:
        return False


def sessions():
    try:
        r = subprocess.run([COLAB, "--auth", "adc", "sessions"],
                           capture_output=True, text=True, timeout=40, env=ENV)
        return (r.stdout or "") + (r.stderr or "")
    except Exception:
        return ""


def allocate():
    try:
        r = subprocess.run([COLAB, "--auth", "adc", "new", "-s", "gpuapi", "--gpu", "T4"],
                           capture_output=True, text=True, timeout=90, env=ENV)
        return (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return "timeout/erro: " + str(e)[:120]


def main():
    log("auto-heal iniciado (T4 a cada 60s)")
    while True:
        if api_up():
            log("API já está ativa — encerrando auto-heal")
            return
        out = allocate()
        ok = "READY" in out
        if not ok:
            # uma alocação pode ter vencido no servidor mesmo com erro no cliente
            if "gpuapi" in sessions():
                ok = True
                log("assignment encontrada no servidor (reconciliada)")
        if ok:
            log("T4 ALOCADA — iniciando setup remoto")
            try:
                import colabctl
                colabctl.start(on_phase=lambda p: log("setup: " + p))
                log("SETUP CONCLUÍDO — API pronta em localhost:8123")
                return
            except Exception as e:
                log("setup falhou: " + str(e)[:200])
                log("recomeçando loop de alocação")
        else:
            tail = " ".join(out.strip().splitlines()[-1:])[:120]
            log("T4 indisponível: " + tail)
        time.sleep(60)


if __name__ == "__main__":
    open(LOG, "w").close()
    main()
