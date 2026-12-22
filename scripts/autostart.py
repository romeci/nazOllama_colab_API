"""Auto-heal: espera a T4 ficar disponível no Colab e sobe tudo sozinho.

Roda fora do dashboard (processo independente). A cada 60s tenta alocar a T4;
quando consegue, executa o setup remoto + túnel SSH via colabctl.start().
"""
import os
import re
import subprocess
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

COLAB = os.path.expanduser("~/.local/bin/colab")
LOG = os.path.join(ROOT, "autostart.log")
NEXT = os.path.join(ROOT, "autostart_next.json")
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


def assign_outcome():
    """Lê o código real devolvido pelo backend no log do CLI oficial."""
    p = os.path.expanduser("~/.config/colab-cli/colab.log")
    try:
        with open(p, errors="replace") as f:
            f.seek(max(0, os.path.getsize(p) - 60000))
            tail = f.read()
        m = re.findall(r'\{"endpoint":"","sub":(\d+),"subTier":(\d+),"outcome":(\d+)[^}]*\}', tail)
        if m:
            sub, _tier, outcome = m[-1]
            return "sub=%s, outcome=%s (limite de uso de GPU do Colab)" % (sub, outcome)
    except Exception:
        pass
    return ""


def attempt():
    """Uma tentativa. Retorna True se a T4 foi obtida e o setup terminou."""
    if api_up():
        log("API já está ativa — nada a fazer")
        return True
    out = allocate()
    ok = "READY" in out
    if not ok:
        # uma alocação pode ter vencido no servidor mesmo com erro no cliente
        if "gpuapi" in sessions():
            ok = True
            log("assignment encontrada no servidor (reconciliada)")
    if not ok:
        outcome = assign_outcome()
        tail = "HTTP 503 " + (outcome or " ".join(out.strip().splitlines()[-1:])[:100])
        log("T4 indisponível: " + tail)
        return False
    log("T4 ALOCADA — iniciando setup remoto")
    try:
        import colabctl
        colabctl.start(on_phase=lambda p: log("setup: " + p))
        log("SETUP CONCLUÍDO — API pronta em localhost:8123")
        return True
    except Exception as e:
        log("setup falhou: " + str(e)[:200])
        return False


def write_next(ts, delay, fails):
    import json
    try:
        with open(NEXT, "w") as f:
            json.dump({"next_ts": ts, "delay": delay, "fails": fails}, f)
    except Exception:
        pass


def main(once=False):
    fails = 0
    if not once:
        log("auto-heal iniciado (backoff progressivo: 60s → 15min)")
    while True:
        if attempt():
            write_next(None, 0, 0)
            if once:
                return
            log("API ativa — encerrando auto-heal")
            return
        if once:
            return
        fails += 1
        # Colab limita a frequência de alocação/reset de VM; insistir rápido
        # só atrasa a liberação. A cada falha, espera o dobro (teto 15 min).
        delay = min(60 * (2 ** min(fails - 1, 5)), 1800)
        write_next(time.time() + delay, delay, fails)
        log("próxima tentativa em %ds (falhas seguidas: %d)" % (delay, fails))
        time.sleep(delay)


if __name__ == "__main__":
    once = "--once" in sys.argv
    if not once:
        open(LOG, "w").close()
    main(once=once)
