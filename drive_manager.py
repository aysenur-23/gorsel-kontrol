import os
import json
import socket
import time
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
import config

SCOPES = ["https://www.googleapis.com/auth/drive"]

_service = None
_folder_id = None


def get_service():
    global _service
    if _service:
        return _service

    creds = None
    if os.path.exists(config.TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(config.TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(config.CREDENTIALS_FILE):
                raise FileNotFoundError(
                    f"credentials.json bulunamadı: {config.CREDENTIALS_FILE}\n"
                    "Google Cloud Console'dan indirip bu klasöre koyun."
                )
            flow = InstalledAppFlow.from_client_secrets_file(config.CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(config.TOKEN_FILE, "w") as f:
            f.write(creds.to_json())

    _service = build("drive", "v3", credentials=creds)
    return _service


def get_or_create_folder(folder_name: str) -> str:
    global _folder_id
    if _folder_id:
        return _folder_id

    service = get_service()
    query = f"name='{folder_name}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    results = service.files().list(q=query, fields="files(id, name)").execute()
    files = results.get("files", [])

    if files:
        _folder_id = files[0]["id"]
    else:
        metadata = {
            "name": folder_name,
            "mimeType": "application/vnd.google-apps.folder",
        }
        folder = service.files().create(body=metadata, fields="id").execute()
        _folder_id = folder["id"]
        print(f"Drive klasörü oluşturuldu: '{folder_name}' (ID: {_folder_id})")

    return _folder_id


def _retry_call(fn, what: str, attempts: int = 3):
    """Wrap a Drive API call with exponential backoff (5s, 10s, 20s)."""
    last_exc = None
    for i in range(attempts):
        try:
            return fn()
        except (HttpError, socket.error, ConnectionError) as e:
            last_exc = e
            if i == attempts - 1:
                break
            wait = 5 * (2 ** i)
            print(f"  Drive {what} hatası, {wait}s sonra yeniden ({i+1}/{attempts}): {str(e)[:80]}")
            time.sleep(wait)
    raise last_exc


def upload_image(local_path: str, filename: str) -> str:
    """Upload image to Drive, return direct view link.

    Overwrite semantics: any existing files with the same name in the target
    folder are trashed first so a re-run replaces stale uploads instead of
    silently returning the old (possibly wrong) file_id.
    """
    service = get_service()
    folder_id = get_or_create_folder(config.DRIVE_FOLDER_NAME)

    # Trash any existing files with this name in the folder
    safe_name = filename.replace("'", "\\'")
    query = f"name='{safe_name}' and '{folder_id}' in parents and trashed=false"
    existing = _retry_call(
        lambda: service.files().list(q=query, fields="files(id, name)").execute(),
        "duplicate-check",
    ).get("files", [])
    for old in existing:
        try:
            _retry_call(
                lambda fid=old["id"]: service.files().update(
                    fileId=fid, body={"trashed": True}
                ).execute(),
                "trash-old",
            )
        except Exception as e:
            print(f"  Eski Drive dosyası ({filename}) trash atılamadı: {e}")

    file_metadata = {"name": filename, "parents": [folder_id]}
    media = MediaFileUpload(local_path, resumable=True)
    file = _retry_call(
        lambda: service.files().create(
            body=file_metadata, media_body=media, fields="id"
        ).execute(),
        "upload",
    )
    file_id = file["id"]

    # Make publicly accessible
    _retry_call(
        lambda: service.permissions().create(
            fileId=file_id,
            body={"type": "anyone", "role": "reader"},
        ).execute(),
        "permission",
    )

    return f"https://drive.google.com/uc?id={file_id}"


def upload_images_for_group(group_id: str, local_paths: list[str]) -> list[str]:
    """Upload multiple images for a product group, return list of Drive links."""
    links = []
    for i, path in enumerate(local_paths):
        ext = os.path.splitext(path)[1] or ".jpg"
        filename = f"{group_id}_{i+1}{ext}"
        try:
            link = upload_image(path, filename)
            links.append(link)
        except Exception as e:
            print(f"  Yükleme hatası ({filename}): {e}")
    return links
