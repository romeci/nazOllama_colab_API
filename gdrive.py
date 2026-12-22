"""Google Drive helper: OAuth, listar, enviar e baixar modelos."""
import json
import os

import requests
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload, MediaInMemoryUpload

BASE = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS = os.path.join(BASE, "credentials.json")
TOKEN = os.path.join(BASE, "token.json")
CONFIG = os.path.join(BASE, "config.json")
DOWNLOADS = os.path.join(BASE, "downloads")

SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/colaboratory",
]
FOLDER_NAME = "modelos"


def load_config():
    if os.path.exists(CONFIG):
        with open(CONFIG) as f:
            return json.load(f)
    return {}


def save_config(cfg):
    with open(CONFIG, "w") as f:
        json.dump(cfg, f, indent=2)


def creds():
    if not os.path.exists(TOKEN):
        return None
    from google.oauth2.credentials import Credentials
    c = Credentials.from_authorized_user_file(TOKEN, SCOPES)
    if c and c.expired and c.refresh_token:
        c.refresh(Request())
        with open(TOKEN, "w") as f:
            f.write(c.to_json())
    return c if c and c.valid else None


def _flow():
    """Cliente Desktop app: sem redirect URI fixo (loopback é automático)."""
    if os.path.exists(CREDENTIALS):
        return InstalledAppFlow.from_client_secrets_file(CREDENTIALS, scopes=SCOPES)
    cid = os.environ.get("GOOGLE_ONE_API_AUTH_CLIENT_ID")
    secret = os.environ.get("GOOGLE_ONE_API_AUTH_CLIENT_SECRET")
    if not cid or not secret:
        raise RuntimeError(
            "Defina GOOGLE_ONE_API_AUTH_CLIENT_ID e GOOGLE_ONE_API_AUTH_CLIENT_SECRET "
            "no .env (ou credentials.json na raiz)"
        )
    cfg = {
        "installed": {
            "client_id": cid,
            "client_secret": secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    return InstalledAppFlow.from_client_config(cfg, scopes=SCOPES)


def run_oauth():
    """Fluxo padrão de app desktop: abre o navegador e escuta em loopback.

    Não cadastra nem informa URL: o google-auth-oauthlib escolhe uma porta
    livre em 127.0.0.1 e usa http://localhost:<porta>/ como redirect.
    """
    flow = _flow()
    creds = flow.run_local_server(
        port=0,
        prompt="consent",
        access_type="offline",
        open_browser=True,
    )
    with open(TOKEN, "w") as f:
        f.write(creds.to_json())
    return True


def service():
    c = creds()
    if not c:
        return None
    return build("drive", "v3", credentials=c, cache_discovery=False)


def folder_id():
    cfg = load_config()
    if cfg.get("drive_folder_id"):
        return cfg["drive_folder_id"]
    svc = service()
    if not svc:
        return None
    res = svc.files().list(
        q=f"name='{FOLDER_NAME}' and mimeType='application/vnd.google-apps.folder' and trashed=false",
        fields="files(id)",
    ).execute()
    files = res.get("files", [])
    if files:
        fid = files[0]["id"]
    else:
        fid = svc.files().create(
            body={"name": FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"},
            fields="id",
        ).execute()["id"]
    cfg["drive_folder_id"] = fid
    save_config(cfg)
    return fid


def list_models():
    svc = service()
    fid = folder_id()
    if not svc or not fid:
        return []
    res = svc.files().list(
        q=f"'{fid}' in parents and trashed=false",
        fields="files(id,name,size,mimeType,modifiedTime)",
        pageSize=200,
        orderBy="modifiedTime desc",
    ).execute()
    exts = (".gguf", ".safetensors", ".bin", ".ggml", ".onnx", ".pt", ".ckpt", ".model")
    return [
        f for f in res.get("files", [])
        if f.get("mimeType") != "application/vnd.google-apps.folder"
        and f["name"].lower().endswith(exts)
    ]


def upload(local_path):
    svc = service()
    fid = folder_id()
    if not svc or not fid:
        raise RuntimeError("Google não conectado")
    name = os.path.basename(local_path)
    media = MediaFileUpload(local_path, resumable=True)
    request = svc.files().create(
        body={"name": name, "parents": [fid]}, media_body=media, fields="id,name,size"
    )
    response = None
    while response is None:
        _, response = request.next_chunk()
    return response


def download(file_id, name):
    svc = service()
    if not svc:
        raise RuntimeError("Google não conectado")
    os.makedirs(DOWNLOADS, exist_ok=True)
    out = os.path.join(DOWNLOADS, os.path.basename(name))
    request = svc.files().get_media(fileId=file_id)
    with open(out, "wb") as fh:
        dl = MediaIoBaseDownload(fh, request, chunksize=8 * 1024 * 1024)
        done = False
        while not done:
            _, done = dl.next_chunk()
    return out


def upload_url(url, name, progress=None):
    """Stream de uma URL (ex.: HuggingFace) direto para o Drive, sem arquivo local."""
    import requests as _rq

    c = creds()
    if not c:
        raise RuntimeError("Google não conectado")
    fid = folder_id()
    chunk_size = 8 * 1024 * 1024

    total = None
    try:
        head = _rq.head(url, allow_redirects=True, timeout=60)
        if head.headers.get("Content-Length"):
            total = int(head.headers["Content-Length"])
    except Exception:
        pass

    meta = {"name": name, "parents": [fid]}
    headers = {
        "Authorization": "Bearer " + c.token,
        "Content-Type": "application/json; charset=UTF-8",
    }
    if total:
        headers["X-Upload-Content-Length"] = str(total)
    r = _rq.post(
        "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable",
        headers=headers, data=json.dumps(meta), timeout=60,
    )
    r.raise_for_status()
    session_url = r.headers["Location"]

    done = 0
    with _rq.get(url, stream=True, timeout=(60, 300)) as resp:
        resp.raise_for_status()
        if total is None and resp.headers.get("Content-Length"):
            total = int(resp.headers["Content-Length"])
        for chunk in resp.iter_content(chunk_size):
            if not chunk:
                continue
            end = done + len(chunk) - 1
            put_headers = {
                "Authorization": "Bearer " + c.token,
                "Content-Type": "application/octet-stream",
                "Content-Range": "bytes %d-%d/%s" % (done, end, total if total else "*"),
            }
            pr = _rq.put(session_url, headers=put_headers, data=chunk, timeout=(60, 300))
            if pr.status_code in (200, 201):
                done += len(chunk)
                if progress:
                    progress(done, total or done)
                return pr.json()
            if pr.status_code != 308:
                raise RuntimeError("upload HTTP %s: %s" % (pr.status_code, pr.text[:200]))
            done += len(chunk)
            if progress:
                progress(done, total or done)
    raise RuntimeError("upload terminou sem confirmação")


def put_file(name, data, mime="application/json", file_id=None):
    """Cria (ou atualiza) um arquivo de texto no Drive. Retorna o file id."""
    svc = service()
    fid = folder_id()
    if not svc or not fid:
        raise RuntimeError("Google não conectado")
    media = MediaInMemoryUpload(data if isinstance(data, bytes) else data.encode(), mime)
    if file_id:
        return svc.files().update(fileId=file_id, media_body=media, fields="id").execute()["id"]
    return svc.files().create(
        body={"name": name, "parents": [fid]}, media_body=media, fields="id"
    ).execute()["id"]


def file_id(name):
    """ID do arquivo mais recente com esse nome na pasta de modelos."""
    svc = service()
    fid = folder_id()
    if not svc or not fid:
        return None
    res = svc.files().list(
        q=f"'{fid}' in parents and name='{name}' and trashed=false",
        fields="files(id)", pageSize=1, orderBy="modifiedTime desc",
    ).execute()
    files = res.get("files", [])
    return files[0]["id"] if files else None


def read_file(name):
    """Lê um arquivo de texto do Drive pelo nome (o mais recente)."""
    svc = service()
    fid = folder_id()
    if not svc or not fid:
        return None
    res = svc.files().list(
        q=f"'{fid}' in parents and name='{name}' and trashed=false",
        fields="files(id)", pageSize=1,
    ).execute()
    files = res.get("files", [])
    if not files:
        return None
    return svc.files().get_media(fileId=files[0]["id"]).execute().decode(errors="replace")


def authorized_session():
    """Sessão HTTP autenticada para chamar a API REST do Colab."""
    import google.auth.transport.requests
    c = creds()
    if not c:
        return None
    return google.auth.transport.requests.AuthorizedSession(c)
