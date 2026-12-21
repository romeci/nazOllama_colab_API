"""Controle dos runtimes do Colab via Colab REST API (v1beta)."""
import gdrive

BASE = "https://colaboratory.googleapis.com/v1beta"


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
