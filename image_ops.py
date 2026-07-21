# -*- coding: utf-8 -*-
"""
Atomik görsel operasyonları — UI'dan tetiklenen reddet/ekle/değiştir eylemleri.

Her fonksiyon: Local + Drive + Excel state'lerini birlikte günceller, hata
durumunda mümkün olduğunca rollback yapar.

Fonksiyonlar:
  - add_image_from_url(group_id, url) -> {drive_id, drive_url}
  - reject_image(group_id, drive_id) -> bool
  - replace_image(group_id, old_drive_id, new_url) -> {drive_id, drive_url}
  - get_group_state(group_id) -> dict (UI için anlık durum)
"""

import os
import re
import sys
import json
import tempfile
from urllib.parse import quote, urlparse, parse_qs
import requests

import config
import excel_processor
import drive_manager
from openpyxl import load_workbook


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36")


# ── Helpers ──────────────────────────────────────────────────────────────────

def _safe(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "_", name)


def _drive_id_from_url(url: str) -> str:
    if not url:
        return ""
    m = re.search(r'[?&]id=([A-Za-z0-9_-]+)', url) or re.search(r'/d/([A-Za-z0-9_-]+)', url)
    return m.group(1) if m else ""


def _drive_view(file_id: str) -> str:
    return f"https://drive.google.com/uc?id={file_id}"


def _detect_ext(url: str, content_type: str = "") -> str:
    """Return extension based on URL path or Content-Type."""
    path = urlparse(url).path.lower()
    for e in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        if path.endswith(e):
            return e
    if "png" in content_type:
        return ".png"
    if "webp" in content_type:
        return ".webp"
    if "gif" in content_type:
        return ".gif"
    return ".jpg"


def _download_url(url: str, dest: str, min_bytes: int = 1500) -> bool:
    """Generic URL → local file. Returns True on success."""
    try:
        # Drive view URL'leri için özel handling (uc?id= → direct download)
        if "drive.google.com" in url and "uc?" not in url:
            file_id = _drive_id_from_url(url)
            if file_id:
                url = f"https://drive.google.com/uc?export=download&id={file_id}"

        host = urlparse(url).netloc
        headers = {
            "User-Agent": UA,
            "Referer": f"https://{host}/",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        }
        r = requests.get(url, headers=headers, timeout=20, stream=True, allow_redirects=True)
        if r.status_code != 200:
            return False
        with open(dest, "wb") as f:
            for chunk in r.iter_content(8192):
                f.write(chunk)
        return os.path.getsize(dest) >= min_bytes
    except Exception as e:
        print(f"  [download err] {str(e)[:120]}")
        if os.path.exists(dest):
            try: os.remove(dest)
            except: pass
        return False


def _read_group_excel_state(group_id: str) -> dict:
    """Returns {row_indices, current_url, current_ids, aciklama}."""
    groups = excel_processor.load_product_groups()
    if group_id not in groups:
        return {"row_indices": [], "current_url": "", "current_ids": [], "aciklama": ""}
    rows = groups[group_id]
    row_indices = [r["row_index"] for r in rows]
    current_url = (rows[0].get("resim_url") or "").strip()
    aciklama = (rows[0].get("aciklama") or "").strip()
    current_ids = []
    if "drive.google.com" in current_url:
        for part in current_url.split(";"):
            did = _drive_id_from_url(part.strip())
            if did:
                current_ids.append(did)
    return {
        "row_indices": row_indices,
        "current_url": current_url,
        "current_ids": current_ids,
        "aciklama": aciklama,
        "rows": rows,
    }


def _write_resim_url(row_indices: list[int], new_url: str):
    """Atomik Excel yazımı — temp + os.replace."""
    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active
    for ri in row_indices:
        ws.cell(row=ri, column=config.COL_RESIM_URL).value = new_url if new_url else None
    tmp = config.EXCEL_PATH + ".tmp"
    wb.save(tmp); wb.close()
    os.replace(tmp, config.EXCEL_PATH)


def _meta_path(group_id: str) -> str:
    return os.path.join(config.IMAGES_DIR, _safe(group_id), "_drive_map.json")


def _load_meta(group_id: str) -> dict:
    """Returns {drive_id: local_filename}."""
    p = _meta_path(group_id)
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_meta(group_id: str, mapping: dict):
    p = _meta_path(group_id)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(mapping, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def _register_phash(group_id: str, local_path: str):
    """Yeni görselin pHash'ini cache'e kaydet (cross-group duplicate guard)."""
    try:
        import image_finder as IF
        IF._phash_load_cache()
        IF._phash_register_accepted(group_id, [local_path])
    except Exception as e:
        print(f"  [phash register err] {str(e)[:120]}")


# ── Public API ────────────────────────────────────────────────────────────────

def get_group_state(group_id: str) -> dict:
    """UI'a anlık durumu döndürür."""
    state = _read_group_excel_state(group_id)
    if not state.get("rows"):
        return {"ok": False, "error": f"Group not found: {group_id}"}

    first = state["rows"][0]
    local_dir = os.path.join(config.IMAGES_DIR, _safe(group_id))
    local_files = []
    if os.path.isdir(local_dir):
        local_files = sorted(
            f for f in os.listdir(local_dir)
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
        )
    return {
        "ok": True,
        "group_id": group_id,
        "isim": first.get("isim", ""),
        "marka": first.get("marka", ""),
        "kategori": first.get("kategori", ""),
        "row_count": len(state["row_indices"]),
        "drive_ids": state["current_ids"],
        "drive_urls": [_drive_view(d) for d in state["current_ids"]],
        "local_files": local_files,
        "aciklama_preview": state["aciklama"][:200],
    }


def add_image_from_url(group_id: str, url: str) -> dict:
    """
    Verilen URL'den görseli indir → Drive'a yükle → Excel'in Resim URL'sine
    `;` ile ekle. Her adımın sonucunu detaylı döndürür.

    Returns: {
      ok, error?,
      steps: {
        validate, download, drive, excel, phash, meta
      },
      drive_id, drive_url, local_path
    }

    Rollback davranışı:
      - Download fail → return early
      - Drive upload fail → local dosya silinir
      - Excel write fail → Drive dosyası trashlanır + local silinir
    """
    steps: dict = {
        "validate": {"ok": False, "msg": ""},
        "download": {"ok": False, "msg": "—"},
        "drive": {"ok": False, "msg": "—"},
        "excel": {"ok": False, "msg": "—"},
        "meta": {"ok": False, "msg": "—"},
        "phash": {"ok": False, "msg": "—"},
    }

    def _fail(error: str) -> dict:
        return {"ok": False, "error": error, "steps": steps}

    # ── 0. Validate ──────────────────────────────────────────────────────────
    if not url or not url.startswith(("http://", "https://")):
        steps["validate"]["msg"] = "URL http/https ile başlamalı"
        return _fail("Geçersiz URL")

    state = _read_group_excel_state(group_id)
    if not state.get("rows"):
        steps["validate"]["msg"] = f"Grup yok: {group_id}"
        return _fail(f"Grup bulunamadı: {group_id}")
    steps["validate"] = {"ok": True, "msg": f"Grup OK ({len(state['row_indices'])} satır)"}

    local_dir = os.path.join(config.IMAGES_DIR, _safe(group_id))
    os.makedirs(local_dir, exist_ok=True)
    existing = [f for f in os.listdir(local_dir)
                if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))]
    idx = len(existing) + 1
    ext = _detect_ext(url)
    dest = os.path.join(local_dir, f"manual_{idx}{ext}")

    # ── 1. İndir ─────────────────────────────────────────────────────────────
    if not _download_url(url, dest):
        steps["download"]["msg"] = "URL'den indirilemedi (HTTP fail veya boş yanıt)"
        return _fail("Görsel indirilemedi")
    size_kb = round(os.path.getsize(dest) / 1024, 1)
    steps["download"] = {
        "ok": True,
        "msg": f"İndirildi → {os.path.basename(dest)} ({size_kb} KB)",
        "local_path": dest,
        "size_kb": size_kb,
    }

    # ── 2. Drive'a yükle ─────────────────────────────────────────────────────
    drive_url = ""
    drive_id = ""
    try:
        filename = f"{group_id}_manual_{idx}{ext}"
        drive_url = drive_manager.upload_image(dest, filename)
        drive_id = _drive_id_from_url(drive_url)
        if not drive_id:
            raise ValueError("Drive ID parse edilemedi")
        steps["drive"] = {
            "ok": True,
            "msg": f"Drive'a yüklendi → {drive_id}",
            "drive_id": drive_id,
            "drive_url": drive_url,
        }
    except Exception as e:
        steps["drive"]["msg"] = f"Drive upload hatası: {str(e)[:120]}"
        # Rollback: local sil
        try: os.remove(dest)
        except: pass
        return _fail(f"Drive upload hatası: {e}")

    # ── 3. Excel'i güncelle ──────────────────────────────────────────────────
    current = state["current_url"]
    new_url = (current + ";" + drive_url) if current else drive_url
    try:
        _write_resim_url(state["row_indices"], new_url)
        steps["excel"] = {
            "ok": True,
            "msg": f"Excel'e eklendi ({len(state['row_indices'])} satır güncellendi)",
            "row_indices": state["row_indices"],
            "new_url": new_url,
        }
    except Exception as e:
        steps["excel"]["msg"] = f"Excel yazım hatası: {str(e)[:120]}"
        # Rollback: Drive trash + local sil
        try:
            svc = drive_manager.get_service()
            svc.files().update(fileId=drive_id, body={"trashed": True}).execute()
        except Exception:
            pass
        try: os.remove(dest)
        except: pass
        return _fail(f"Excel yazım hatası: {e}")

    # ── 4. Drive ID → local filename mapping ─────────────────────────────────
    try:
        meta = _load_meta(group_id)
        meta[drive_id] = os.path.basename(dest)
        _save_meta(group_id, meta)
        steps["meta"] = {"ok": True, "msg": "Drive↔Local mapping kaydedildi"}
    except Exception as e:
        steps["meta"]["msg"] = f"Mapping yazım uyarısı: {str(e)[:80]} (kritik değil)"

    # ── 5. pHash cache'e kaydet ──────────────────────────────────────────────
    try:
        _register_phash(group_id, dest)
        steps["phash"] = {"ok": True, "msg": "pHash cache'e eklendi (duplicate guard)"}
    except Exception as e:
        steps["phash"]["msg"] = f"pHash uyarısı: {str(e)[:80]} (kritik değil)"

    return {
        "ok": True,
        "drive_id": drive_id,
        "drive_url": drive_url,
        "local_path": dest,
        "steps": steps,
        "message": f"Eklendi: {drive_id}",
    }


def reject_image(group_id: str, drive_id: str) -> dict:
    """
    Bir Drive görselini gruptan kaldır:
      - Drive'da trash'le
      - Excel'in Resim URL'sinden çıkar
      - Local'deki ilgili dosyayı (mapping varsa) sil
    """
    steps: dict = {
        "validate": {"ok": False, "msg": ""},
        "drive": {"ok": False, "msg": "—"},
        "excel": {"ok": False, "msg": "—"},
        "local": {"ok": False, "msg": "—"},
    }

    def _fail(error: str) -> dict:
        return {"ok": False, "error": error, "steps": steps}

    if not drive_id:
        steps["validate"]["msg"] = "Drive ID boş"
        return _fail("Drive ID boş")

    state = _read_group_excel_state(group_id)
    if not state.get("rows"):
        steps["validate"]["msg"] = f"Grup yok: {group_id}"
        return _fail(f"Grup bulunamadı: {group_id}")
    if drive_id not in state["current_ids"]:
        steps["validate"]["msg"] = "Drive ID bu grupta değil"
        return _fail("Drive ID bu grupta yok")
    steps["validate"] = {"ok": True, "msg": "Grup ve ID doğrulandı"}

    # 1. Drive trash
    try:
        svc = drive_manager.get_service()
        svc.files().update(fileId=drive_id, body={"trashed": True}).execute()
        steps["drive"] = {"ok": True, "msg": f"Drive'da trash'lendi → {drive_id}"}
    except Exception as e:
        steps["drive"]["msg"] = f"Drive trash uyarısı: {str(e)[:80]} (devam ediliyor)"

    # 2. Excel'den çıkar
    new_ids = [d for d in state["current_ids"] if d != drive_id]
    new_url = ";".join(_drive_view(d) for d in new_ids) if new_ids else ""
    try:
        _write_resim_url(state["row_indices"], new_url)
        steps["excel"] = {
            "ok": True,
            "msg": f"Excel güncellendi ({len(new_ids)} link kaldı)",
        }
    except Exception as e:
        steps["excel"]["msg"] = f"Excel yazım hatası: {str(e)[:80]}"
        return _fail(f"Excel yazım hatası: {e}")

    # 3. Local cleanup
    meta = _load_meta(group_id)
    local_file = meta.pop(drive_id, None)
    local_removed = False
    if local_file:
        local_path = os.path.join(config.IMAGES_DIR, _safe(group_id), local_file)
        if os.path.exists(local_path):
            try:
                os.remove(local_path)
                local_removed = True
                steps["local"] = {"ok": True, "msg": f"Local silindi: {local_file}"}
            except Exception as e:
                steps["local"]["msg"] = f"Local silme hatası: {str(e)[:80]}"
        else:
            steps["local"]["msg"] = "Local dosya zaten yok"
            steps["local"]["ok"] = True
    else:
        steps["local"] = {"ok": True, "msg": "Mapping yok (local'e dokunulmadı)"}
    _save_meta(group_id, meta)

    return {
        "ok": True,
        "message": f"Drive {drive_id} reddedildi" + (" + local silindi" if local_removed else ""),
        "remaining_ids": new_ids,
        "local_removed": local_removed,
        "steps": steps,
    }


def replace_image(group_id: str, old_drive_id: str, new_url: str) -> dict:
    """Eskisini sil + yenisini ekle (atomik gibi)."""
    reject_result = reject_image(group_id, old_drive_id)
    if not reject_result.get("ok"):
        return reject_result
    add_result = add_image_from_url(group_id, new_url)
    if not add_result.get("ok"):
        return {
            "ok": False,
            "error": f"Yenisi eklenemedi: {add_result.get('error')}. Eski Drive zaten silindi.",
        }
    return {
        "ok": True,
        "message": f"Değiştirildi: {old_drive_id} → {add_result['drive_id']}",
        "new_drive_id": add_result["drive_id"],
        "new_drive_url": add_result["drive_url"],
    }
