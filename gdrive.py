"""Google Drive helper: OAuth, listar, enviar e baixar modelos."""
import json
import os

from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

BASE = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS = os.path.join(BASE, "credentials.json")
TOKEN = os.path.join(BASE, "token.json")
CONFIG = os.path.join(BASE, "config.json")
DOWNLOADS = os.path.join(BASE, "downloads")

SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/cloud-platform",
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
    return res.get("files", [])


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


def authorized_session():
    """Sessão HTTP autenticada para chamar a API REST do Colab."""
    import google.auth.transport.requests
    c = creds()
    if not c:
        return None
    return google.auth.transport.requests.AuthorizedSession(c)
