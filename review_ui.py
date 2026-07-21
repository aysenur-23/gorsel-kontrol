# -*- coding: utf-8 -*-
"""
Voltekno görsel teyit arayüzü — interaktif review.

Çalıştır:
    python review_ui.py
    → tarayıcıda http://localhost:8765

Özellikler:
  - Excel satırlarını canlı listeler (filtreleme: dolu/eksik/tüm)
  - Her satır kartında: marka + grup + ürün adı + varyant + Drive img preview
  - Üç aksiyon: ✅ Kabul / ❌ Sil / 🔗 Manuel URL
  - Kararlar decisions.json'da biriktirilir
  - "Uygula" → toplu: Drive trash + Excel update
"""
import os
import io
import json
import threading
import webbrowser
from urllib.parse import urlparse, parse_qs

from flask import Flask, jsonify, request, send_file, Response, abort
from openpyxl import load_workbook

import config
import excel_processor
import drive_manager

app = Flask(__name__)

DECISIONS_FILE = os.path.join(config.PROJECT_DIR, "decisions.json")
IMAGE_AUDIT_FILE = os.path.join(config.PROJECT_DIR, "image_audit.json")
GEMINI_AUDIT_FILE = os.path.join(config.PROJECT_DIR, "gemini_audit.json")
ACTIONS_LOG_FILE = os.path.join(config.PROJECT_DIR, "actions_log.json")
APPROVALS_FILE = os.path.join(config.PROJECT_DIR, "approvals.json")
TEXT_EDITS_FILE = os.path.join(config.PROJECT_DIR, "text_edits.json")
_UPLOAD_TMP_DIR = os.path.join(config.PROJECT_DIR, "_ui_upload_tmp")
os.makedirs(_UPLOAD_TMP_DIR, exist_ok=True)


def _load_text_edits() -> dict:
    """row_idx → {"isim": {old,new,ts}, "aciklama": {old,new,ts}}"""
    if os.path.exists(TEXT_EDITS_FILE):
        try:
            with open(TEXT_EDITS_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _save_text_edits(d: dict):
    tmp = TEXT_EDITS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, TEXT_EDITS_FILE)


def _load_approvals() -> dict:
    if os.path.exists(APPROVALS_FILE):
        try:
            with open(APPROVALS_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _save_approvals(d: dict):
    tmp = APPROVALS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, APPROVALS_FILE)


def _load_actions_log() -> dict:
    if os.path.exists(ACTIONS_LOG_FILE):
        try:
            with open(ACTIONS_LOG_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _save_actions_log(d: dict):
    tmp = ACTIONS_LOG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ACTIONS_LOG_FILE)


def _append_action(row_idx: str, action: str, **kwargs):
    """Append action to row's history."""
    import time as _time
    log = _load_actions_log()
    entry = {"action": action, "ts": int(_time.time() * 1000), **kwargs}
    log.setdefault(str(row_idx), []).append(entry)
    # Keep last 20 actions per row
    log[str(row_idx)] = log[str(row_idx)][-20:]
    _save_actions_log(log)
    return entry


def _load_audits() -> tuple[dict, dict]:
    """Drive file_id → audit info."""
    img_audit = {}
    if os.path.exists(IMAGE_AUDIT_FILE):
        with open(IMAGE_AUDIT_FILE, encoding="utf-8") as f:
            img_audit = json.load(f)
    gemini_audit = {}
    if os.path.exists(GEMINI_AUDIT_FILE):
        with open(GEMINI_AUDIT_FILE, encoding="utf-8") as f:
            gemini_audit = json.load(f)
    return img_audit, gemini_audit


def _load_decisions() -> dict:
    if os.path.exists(DECISIONS_FILE):
        with open(DECISIONS_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_decisions(d: dict):
    tmp = DECISIONS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DECISIONS_FILE)


def _drive_id_from_url(url: str) -> str | None:
    """https://drive.google.com/uc?id=XXX → XXX"""
    try:
        q = parse_qs(urlparse(url).query)
        return q.get("id", [None])[0]
    except Exception:
        return None


@app.route("/")
def index():
    response = send_file(
        os.path.join(config.PROJECT_DIR, "templates", "review_ui.html"),
        max_age=0,
    )
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@app.route("/api/rows")
def api_rows():
    """Tüm Excel satırlarını JSON döndür + audit flag'leri + her görsel için Gemini verdict."""
    groups = _load_groups_cached()
    decisions = _load_decisions()
    img_audit, gemini_audit = _load_audits()
    actions_log = _load_actions_log()
    approvals = _load_approvals()
    text_edits = _load_text_edits()
    out = []
    for gid in sorted(groups.keys()):
        rows = groups[gid]
        for r in rows:
            row_idx = str(r["row_index"])
            url = r.get("resim_url", "")
            # Her görsel için ayrı meta — multi-img UI için
            images = []
            if url:
                for u in url.split(";"):
                    u = u.strip()
                    if not u: continue
                    fid_ = _drive_id_from_url(u)
                    if not fid_: continue
                    img_meta = {"file_id": fid_, "url": u, "flags": [], "gemini": None}
                    if fid_ in img_audit:
                        img_meta["flags"] = img_audit[fid_].get("flags", [])
                    if fid_ in gemini_audit:
                        img_meta["gemini"] = gemini_audit[fid_]
                    images.append(img_meta)
            row_log = actions_log.get(row_idx, [])
            last_action = row_log[-1] if row_log else None
            approved_meta = approvals.get(row_idx)
            out.append({
                "row_index": r["row_index"],
                "grup_id": gid,
                "marka": r.get("marka", ""),
                "isim": r.get("isim", ""),
                "aciklama": r.get("aciklama", ""),
                "kategori": r.get("kategori", ""),
                "variant_tip1": r.get("variant_tip1", ""),
                "variant_deger1": r.get("variant_deger1", ""),
                "variant_tip2": r.get("variant_tip2", ""),
                "variant_deger2": r.get("variant_deger2", ""),
                "sku": r.get("sku", ""),
                "barkod": r.get("barkod", ""),
                "satis_fiyati": r.get("satis_fiyati", ""),
                "indirimli_fiyat": r.get("indirimli_fiyat", ""),
                "etiketler": r.get("etiketler", ""),
                "resim_url": url,
                "images": images,
                "decision": decisions.get(row_idx, {}).get("action"),
                "new_url": decisions.get(row_idx, {}).get("new_url", ""),
                "actions_log": row_log[-5:],
                "last_action": last_action,
                "approved": bool(approved_meta),
                "approved_ts": (approved_meta or {}).get("ts"),
                "edits": text_edits.get(row_idx, {}),
            })
    return jsonify(out)


@app.route("/api/decision", methods=["POST"])
def api_decision():
    """Karar kaydet."""
    data = request.get_json()
    row_idx = str(data.get("row_index"))
    action = data.get("action")  # keep | delete | update
    if action not in ("keep", "delete", "update", None):
        return jsonify({"error": "geçersiz action"}), 400
    decisions = _load_decisions()
    if action is None:
        decisions.pop(row_idx, None)
    else:
        decisions[row_idx] = {"action": action}
        if action == "update":
            decisions[row_idx]["new_url"] = data.get("new_url", "")
    _save_decisions(decisions)
    return jsonify({"ok": True, "total_decisions": len(decisions)})


@app.route("/api/decisions")
def api_decisions():
    return jsonify(_load_decisions())


@app.route("/api/apply", methods=["POST"])
def api_apply():
    """Tüm kararları uygula: delete → Drive trash + Excel temizle.
    update → Excel'e yeni URL yaz. keep → no-op."""
    decisions = _load_decisions()
    if not decisions:
        return jsonify({"ok": True, "applied": 0, "msg": "Karar yok"})

    groups = _load_groups_cached()
    row_to_url = {}
    for gid, rows in groups.items():
        for r in rows:
            if r.get("resim_url"):
                row_to_url[str(r["row_index"])] = r["resim_url"]

    svc = drive_manager.get_service()
    log = []
    delete_drive_ids = set()
    excel_updates = {}  # row_idx (int) → new URL veya None

    for row_idx, dec in decisions.items():
        action = dec.get("action")
        ridx = int(row_idx)
        if action == "delete":
            cur = row_to_url.get(row_idx, "")
            if cur:
                # Multi URL (;-separated) — hepsini trash
                for u in cur.split(";"):
                    did = _drive_id_from_url(u.strip())
                    if did:
                        delete_drive_ids.add(did)
            excel_updates[ridx] = None
            log.append(f"DELETE row={row_idx}")
        elif action == "update":
            new_url = dec.get("new_url", "").strip()
            if new_url:
                excel_updates[ridx] = new_url
                log.append(f"UPDATE row={row_idx} → {new_url[:60]}")
        elif action == "keep":
            log.append(f"KEEP row={row_idx}")

    # Drive trash
    trashed = 0
    for did in delete_drive_ids:
        try:
            svc.files().update(fileId=did, body={"trashed": True}).execute()
            trashed += 1
        except Exception as e:
            log.append(f"TRASH FAIL {did}: {e}")

    # Excel update (atomik)
    if excel_updates:
        wb = load_workbook(config.EXCEL_PATH)
        ws = wb.active
        for ridx, val in excel_updates.items():
            ws.cell(row=ridx, column=config.COL_RESIM_URL).value = val
        tmp = config.EXCEL_PATH + ".tmp"
        wb.save(tmp); wb.close()
        os.replace(tmp, config.EXCEL_PATH)

    # Kararları sıfırla (apply edilenler)
    remaining = {k: v for k, v in decisions.items() if v.get("action") not in ("delete", "update", "keep")}
    _save_decisions(remaining)

    return jsonify({
        "ok": True,
        "drive_trashed": trashed,
        "excel_updated_rows": len(excel_updates),
        "log": log[-30:],
    })


_excel_lock = threading.Lock()

# --- Excel in-memory cache (mtime ile invalidate) --------------------------
# Amaç: her /api/rows, /api/stats ve hücre okuma çağrısında 813KB'lık workbook'u
# baştan parse etmemek. Dosya diskte değişince (mtime) cache otomatik yenilenir.
_groups_cache = {"mtime": None, "data": None}   # load_product_groups() sonucu
_wb_cache = {"mtime": None, "wb": None}         # yazılabilir openpyxl workbook


def _excel_mtime():
    try:
        return os.path.getmtime(config.EXCEL_PATH)
    except OSError:
        return None


def _load_groups_cached() -> dict:
    """excel_processor.load_product_groups() — mtime cache'li.
    Dosya değişmediyse belleğe alınmış sonucu döndürür (parse yok)."""
    mtime = _excel_mtime()
    if _groups_cache["data"] is not None and _groups_cache["mtime"] == mtime:
        return _groups_cache["data"]
    data = excel_processor.load_product_groups(include_ungrouped=True)
    _groups_cache["mtime"] = mtime
    _groups_cache["data"] = data
    return data


def _read_excel_cell(row_idx: int) -> str:
    """Excel'den tek hücre (resim_url) oku — cache üzerinden, workbook parse etmeden."""
    groups = _load_groups_cached()
    for rows in groups.values():
        for r in rows:
            if r["row_index"] == row_idx:
                return r.get("resim_url", "")
    return ""


def _write_excel_cell(row_idx: int, value: str, column: int = config.COL_RESIM_URL):
    """Excel hücreye atomik yaz (.tmp + replace) + retry + thread-safe lock.
    Yazılabilir workbook bellekte tutulur → her yazmada baştan parse yok, sadece save.
    column: hangi sütun (varsayılan resim URL; isim/açıklama için de kullanılır)."""
    import time as _time
    with _excel_lock:
        # Bellekteki wb'yi kullan; dosya dışarıdan değiştiyse (mtime) yeniden yükle.
        mtime = _excel_mtime()
        wb = _wb_cache["wb"]
        if wb is None or _wb_cache["mtime"] != mtime:
            wb = load_workbook(config.EXCEL_PATH)
            _wb_cache["wb"] = wb
        ws = wb.active
        ws.cell(row=row_idx, column=column).value = value
        tmp = config.EXCEL_PATH + ".tmp"
        wb.save(tmp)
        # Retry replace — Windows file lock'una karşı
        last_err = None
        for attempt in range(8):
            try:
                os.replace(tmp, config.EXCEL_PATH)
                # Cache'leri güncelle: bellekteki wb artık disktekiyle aynı.
                _wb_cache["mtime"] = _excel_mtime()
                _groups_cache["mtime"] = None  # groups cache'i bir sonraki okumada yenilensin
                return
            except PermissionError as e:
                last_err = e
                wait = 0.2 * (2 ** attempt)  # 0.2, 0.4, 0.8, 1.6, 3.2, 6.4...
                _time.sleep(min(wait, 3.0))
        # 8 denemede de olmazsa tmp dosyayı sil ve hata fırlat
        try: os.remove(tmp)
        except Exception: pass
        raise last_err


@app.route("/api/image/delete", methods=["POST"])
def api_image_delete():
    """Belirli bir file_id'yi Drive'dan trash + Excel hücreden çıkar.
    body: {row_index, file_id}
    """
    data = request.get_json() or {}
    row_idx = data.get("row_index")
    fid = data.get("file_id")
    if not row_idx or not fid:
        return jsonify({"error": "row_index ve file_id gerekli"}), 400
    try:
        ridx = int(row_idx)
    except (TypeError, ValueError):
        return jsonify({"error": "geçersiz row_index"}), 400

    # Excel'den ilgili URL'i çıkar
    current = _read_excel_cell(ridx)
    urls = [u.strip() for u in current.split(";") if u.strip()]
    kept = [u for u in urls if _drive_id_from_url(u) != fid]
    new_value = ";".join(kept) if kept else ""

    drive_ok = False
    drive_err = None
    try:
        svc = drive_manager.get_service()
        svc.files().update(fileId=fid, body={"trashed": True}).execute()
        drive_ok = True
    except Exception as e:
        drive_err = str(e)[:200]

    excel_changed = (new_value != current)
    if excel_changed:
        _write_excel_cell(ridx, new_value)

    _append_action(ridx, "delete", file_id=fid,
                   drive_ok=drive_ok, excel_changed=excel_changed,
                   error=drive_err)

    return jsonify({
        "ok": drive_ok or excel_changed,
        "drive_trashed": drive_ok,
        "excel_changed": excel_changed,
        "new_value": new_value,
        "error": drive_err,
    })


@app.route("/api/image/add_url", methods=["POST"])
def api_image_add_url():
    """URL'den görsel indir → Drive'a yükle → Excel'e ekle.
    body: {row_index, url, replace?: bool}
    replace=true ise mevcut hücreyi overwrite eder ve eski Drive dosyalarını trash atar.
    """
    import requests as _rq
    import re as _re
    import time as _time
    data = request.get_json() or {}
    row_idx = data.get("row_index")
    src_url = (data.get("url") or "").strip()
    replace = bool(data.get("replace"))
    if not row_idx or not src_url:
        return jsonify({"error": "row_index ve url gerekli"}), 400
    try:
        ridx = int(row_idx)
    except (TypeError, ValueError):
        return jsonify({"error": "geçersiz row_index"}), 400

    # 1) Download
    try:
        # Referer bazı CDN'lerin hotlink korumasını aşar (403 → 200).
        from urllib.parse import urlparse as _up
        _pu = _up(src_url)
        _headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
            "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
            "Referer": f"{_pu.scheme}://{_pu.netloc}/",
        }
        r = _rq.get(src_url, timeout=20, allow_redirects=True, headers=_headers)
        ctype = r.headers.get("Content-Type", "")
        if r.status_code != 200 or len(r.content) < 1000:
            msg = f"İndirme başarısız: status={r.status_code}, size={len(r.content)}, type={ctype}"
            print(f"  [add_url 400] {msg} — {src_url[:120]}")
            return jsonify({"error": msg}), 400
        if "image" not in ctype and not r.content[:12].strip().startswith(
                (b"\x89PNG", b"\xff\xd8", b"RIFF", b"GIF8")):
            # HTML hata sayfası / login sayfası indirdik — görsel değil.
            msg = f"Görsel değil (Content-Type={ctype or 'yok'}). Doğrudan resim linki gir."
            print(f"  [add_url 400] {msg} — {src_url[:120]}")
            return jsonify({"error": msg}), 400
        data_bytes = r.content
    except Exception as e:
        import traceback as _tb
        print(f"  [add_url indirme hatası] {src_url[:120]}\n{_tb.format_exc()}")
        return jsonify({"error": f"İndirme hatası: {e}"}), 400

    # 2) Dosya uzantısını belirle
    head = data_bytes[:12]
    if head[:4] == b"\x89PNG": ext = ".png"
    elif head[:3] == b"\xff\xd8\xff": ext = ".jpg"
    elif head[:4] == b"RIFF" and b"WEBP" in head: ext = ".webp"
    elif head[:6] in (b"GIF87a", b"GIF89a"): ext = ".gif"
    else:
        m = _re.search(r"\.(jpg|jpeg|png|webp|gif)(?:\?|$)", src_url.lower())
        ext = "." + m.group(1) if m else ".jpg"

    # 3) Local tmp + Drive upload
    fname = f"ui_row{ridx}_{int(_time.time())}{ext}"
    tmp_path = os.path.join(_UPLOAD_TMP_DIR, fname)
    try:
        with open(tmp_path, "wb") as f:
            f.write(data_bytes)
        drive_url = drive_manager.upload_image(tmp_path, fname)
    except Exception as e:
        import traceback as _tb
        print(f"  [add_url Drive yükleme hatası] row={ridx} {src_url[:120]}\n{_tb.format_exc()}")
        return jsonify({"error": f"Drive yükleme hatası: {str(e)[:200]}"}), 500

    # 4) Excel update
    current = _read_excel_cell(ridx)
    trashed_old = []
    if replace and current:
        # Eski Drive dosyalarını trash at
        svc = drive_manager.get_service()
        for u in current.split(";"):
            old_fid = _drive_id_from_url(u.strip())
            if old_fid:
                try:
                    svc.files().update(fileId=old_fid, body={"trashed": True}).execute()
                    trashed_old.append(old_fid)
                except Exception:
                    pass
        new_value = drive_url
    else:
        new_value = (current + ";" + drive_url) if current else drive_url
    _write_excel_cell(ridx, new_value)

    new_fid = _drive_id_from_url(drive_url)
    _append_action(ridx, "add_url", file_id=new_fid, url=drive_url,
                   source=src_url[:200], replaced=trashed_old)

    return jsonify({
        "ok": True, "drive_url": drive_url, "file_id": new_fid,
        "new_value": new_value, "trashed_old": trashed_old,
    })


@app.route("/api/image/add_file", methods=["POST"])
def api_image_add_file():
    """Multipart upload: bir dosyayı row'a ekle.
    form: row_index, file (binary), replace? (string '1')
    """
    import time as _time
    row_idx = request.form.get("row_index")
    replace = request.form.get("replace") == "1"
    f = request.files.get("file")
    if not row_idx or not f:
        return jsonify({"error": "row_index ve file gerekli"}), 400
    try:
        ridx = int(row_idx)
    except (TypeError, ValueError):
        return jsonify({"error": "geçersiz row_index"}), 400

    # Dosya uzantısı
    orig_name = f.filename or "upload"
    ext = os.path.splitext(orig_name)[1].lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        ext = ".jpg"
    fname = f"ui_row{ridx}_{int(_time.time())}{ext}"
    tmp_path = os.path.join(_UPLOAD_TMP_DIR, fname)
    f.save(tmp_path)
    if os.path.getsize(tmp_path) < 500:
        return jsonify({"error": "Dosya çok küçük (<500B)"}), 400

    try:
        drive_url = drive_manager.upload_image(tmp_path, fname)
    except Exception as e:
        import traceback as _tb
        print(f"  [add_file Drive yükleme hatası] row={ridx} {orig_name[:80]}\n{_tb.format_exc()}")
        return jsonify({"error": f"Drive yükleme hatası: {str(e)[:200]}"}), 500

    current = _read_excel_cell(ridx)
    trashed_old = []
    if replace and current:
        svc = drive_manager.get_service()
        for u in current.split(";"):
            old_fid = _drive_id_from_url(u.strip())
            if old_fid:
                try:
                    svc.files().update(fileId=old_fid, body={"trashed": True}).execute()
                    trashed_old.append(old_fid)
                except Exception:
                    pass
        new_value = drive_url
    else:
        new_value = (current + ";" + drive_url) if current else drive_url
    _write_excel_cell(ridx, new_value)

    new_fid = _drive_id_from_url(drive_url)
    _append_action(ridx, "add_file", file_id=new_fid, url=drive_url,
                   source=orig_name[:120], replaced=trashed_old)

    return jsonify({
        "ok": True, "drive_url": drive_url, "file_id": new_fid,
        "new_value": new_value, "trashed_old": trashed_old,
    })


@app.route("/api/description/image", methods=["POST"])
def api_description_image():
    """Upload an image for use inside a product description.

    Unlike /api/image/add_file, this endpoint does not modify the product
    gallery column. The returned public URL is inserted into description HTML
    by the editor and persisted when the description is saved.
    """
    import time as _time

    row_idx = request.form.get("row_index")
    uploaded = request.files.get("file")
    if not row_idx or not uploaded:
        return jsonify({"error": "row_index ve file gerekli"}), 400
    try:
        ridx = int(row_idx)
    except (TypeError, ValueError):
        return jsonify({"error": "gecersiz row_index"}), 400

    original_name = uploaded.filename or "description-image"
    ext = os.path.splitext(original_name)[1].lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        return jsonify({"error": "Sadece JPG, PNG, WEBP veya GIF yuklenebilir"}), 400

    filename = f"desc_row{ridx}_{int(_time.time() * 1000)}{ext}"
    tmp_path = os.path.join(_UPLOAD_TMP_DIR, filename)
    uploaded.save(tmp_path)
    file_size = os.path.getsize(tmp_path)
    if file_size < 500:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return jsonify({"error": "Dosya cok kucuk (<500B)"}), 400
    if file_size > 12 * 1024 * 1024:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return jsonify({"error": "Dosya 12 MB sinirini asiyor"}), 400

    try:
        drive_url = drive_manager.upload_image(tmp_path, filename)
    except Exception as exc:
        return jsonify({"error": f"Drive yukleme hatasi: {str(exc)[:200]}"}), 500
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    file_id = _drive_id_from_url(drive_url)
    return jsonify({
        "ok": True,
        "url": drive_url,
        "file_id": file_id,
        "preview_url": f"/api/img/{file_id}" if file_id else drive_url,
    })


@app.route("/api/image/reorder", methods=["POST"])
def api_image_reorder():
    """Excel hücresindeki URL'leri verilen file_id sırasına göre yeniden dizer.
    body: {row_index, file_ids: [fid1, fid2, ...]}
    file_ids listesinde olmayan URL'ler (file_id eşleşmeyen, eski format)
    sona eklenir.
    """
    data = request.get_json() or {}
    row_idx = data.get("row_index")
    new_order = data.get("file_ids") or []
    if not row_idx or not isinstance(new_order, list):
        return jsonify({"error": "row_index ve file_ids (list) gerekli"}), 400
    try:
        ridx = int(row_idx)
    except (TypeError, ValueError):
        return jsonify({"error": "geçersiz row_index"}), 400

    current = _read_excel_cell(ridx)
    if not current:
        return jsonify({"error": "hücre boş"}), 400

    # Mevcut URL'leri file_id → url map'ine çevir
    id_to_url = {}
    extras = []
    for u in current.split(";"):
        u = u.strip()
        if not u: continue
        fid = _drive_id_from_url(u)
        if fid:
            id_to_url[fid] = u
        else:
            extras.append(u)

    # Yeni sırada yaz, listedeki olmayan id'ler sona
    ordered = []
    used = set()
    for fid in new_order:
        if fid in id_to_url:
            ordered.append(id_to_url[fid])
            used.add(fid)
    for fid, u in id_to_url.items():
        if fid not in used:
            ordered.append(u)
    ordered.extend(extras)
    new_value = ";".join(ordered)

    if new_value != current:
        _write_excel_cell(ridx, new_value)
        _append_action(ridx, "reorder", order=new_order)

    return jsonify({"ok": True, "new_value": new_value, "changed": new_value != current})


@app.route("/api/row/approve", methods=["POST"])
def api_row_approve():
    """Satırı onayla / onayı kaldır.
    body: {row_index, approved: bool}"""
    import time as _time
    data = request.get_json() or {}
    row_idx = data.get("row_index")
    approved = bool(data.get("approved"))
    if not row_idx:
        return jsonify({"error": "row_index gerekli"}), 400
    ridx = str(row_idx)
    approvals = _load_approvals()
    if approved:
        approvals[ridx] = {"approved": True, "ts": int(_time.time() * 1000)}
        _append_action(ridx, "approve")
    else:
        approvals.pop(ridx, None)
        _append_action(ridx, "unapprove")
    _save_approvals(approvals)
    return jsonify({"ok": True, "approved": approved,
                    "total_approved": len(approvals)})


@app.route("/api/approvals")
def api_approvals():
    return jsonify(_load_approvals())


# Metin alanı → Excel sütunu eşlemesi (düzenlenebilir alanlar)
_TEXT_FIELDS = {
    "isim": config.COL_ISIM,        # ürün adı
    "aciklama": config.COL_ACIKLAMA, # açıklama
}


@app.route("/api/row/edit_text", methods=["POST"])
def api_row_edit_text():
    """Ürün adı (isim) veya açıklama (aciklama) düzenle → Excel'e yaz.
    body: {row_index, field: 'isim'|'aciklama', value}
    İlk düzenlemede orijinal değer text_edits.json'a saklanır (geri alma/diff için)."""
    import time as _time
    data = request.get_json() or {}
    row_idx = data.get("row_index")
    field = data.get("field")
    value = data.get("value")
    if not row_idx or field not in _TEXT_FIELDS or value is None:
        return jsonify({"error": "row_index, geçerli field ve value gerekli"}), 400
    try:
        ridx = int(row_idx)
    except (TypeError, ValueError):
        return jsonify({"error": "geçersiz row_index"}), 400
    value = str(value).strip()

    # Mevcut (diskteki) değeri cache'ten oku — orijinali saklamak için
    groups = _load_groups_cached()
    cur = ""
    for rows in groups.values():
        for r in rows:
            if r["row_index"] == ridx:
                cur = r.get("isim" if field == "isim" else "aciklama", "")
                break
    if value == cur:
        return jsonify({"ok": True, "changed": False, "value": value})

    edits = _load_text_edits()
    rec = edits.setdefault(str(ridx), {})
    if field not in rec:
        rec[field] = {"old": cur, "new": value, "ts": int(_time.time() * 1000)}
    else:
        rec[field]["new"] = value
        rec[field]["ts"] = int(_time.time() * 1000)
    _save_text_edits(edits)

    _write_excel_cell(ridx, value, column=_TEXT_FIELDS[field])
    _append_action(ridx, "edit_" + field, old=cur[:200], new=value[:200])

    return jsonify({"ok": True, "changed": True, "value": value,
                    "old": rec[field]["old"]})


@app.route("/api/export/approved", methods=["POST", "GET"])
def api_export_approved():
    """Sadece onaylanmış satırlardan oluşan bir Excel oluştur ve dosya yolunu döndür.
    GET → ön-bakış (sayım), POST → gerçek üretim + download URL.
    """
    import time as _time
    approvals = _load_approvals()
    if not approvals:
        return jsonify({"error": "Henüz onaylanmış satır yok", "count": 0}), 400

    approved_row_indexes = {int(k) for k in approvals.keys()}

    if request.method == "GET":
        # Sadece sayım
        return jsonify({"approved_count": len(approved_row_indexes)})

    # Yeni workbook üret
    from openpyxl import load_workbook, Workbook
    src = load_workbook(config.EXCEL_PATH)
    src_ws = src.active

    dst = Workbook()
    dst_ws = dst.active
    dst_ws.title = src_ws.title

    # Header satırını her zaman kopyala
    for col_idx in range(1, src_ws.max_column + 1):
        cell = src_ws.cell(row=1, column=col_idx)
        dst_ws.cell(row=1, column=col_idx).value = cell.value

    # Onaylı satırları kopyala
    dst_row = 2
    copied = 0
    for r in range(2, src_ws.max_row + 1):
        if r not in approved_row_indexes:
            continue
        for col_idx in range(1, src_ws.max_column + 1):
            dst_ws.cell(row=dst_row, column=col_idx).value = src_ws.cell(
                row=r, column=col_idx).value
        dst_row += 1
        copied += 1

    # Kaydet
    ts = _time.strftime("%Y-%m-%d_%H%M")
    out_dir = os.path.join(config.PROJECT_DIR, "exports")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"ikas_onayli_{ts}.xlsx")
    dst.save(out_path)
    src.close(); dst.close()

    return jsonify({
        "ok": True,
        "approved_count": copied,
        "path": out_path,
        "filename": os.path.basename(out_path),
        "download_url": f"/api/export/download/{os.path.basename(out_path)}",
    })


@app.route("/api/export/full", methods=["GET"])
def api_export_full():
    """Güncel Excel'in TAMAMINI indir — yapılan tüm değişikliklerle
    (görsel ekleme/silme/sıralama + isim/açıklama düzenleme hepsi dosyaya işli).
    Linke erişen herkes indirebilir."""
    import time as _time
    if not os.path.exists(config.EXCEL_PATH):
        abort(404)
    ts = _time.strftime("%Y-%m-%d_%H%M")
    dl_name = f"voltekno_guncel_{ts}.xlsx"
    return send_file(config.EXCEL_PATH, as_attachment=True,
                     download_name=dl_name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/changes")
def api_changes():
    """Tüm satırlardaki aksiyonları tek kronolojik akışa düzleştir + özet sayaçlar.
    Değişiklik geçmişi paneli için: + eklenen, − silinen, düzenlenen, onaylanan."""
    log = _load_actions_log()
    groups = _load_groups_cached()
    # row_index → kısa ürün etiketi
    label = {}
    for rows in groups.values():
        for r in rows:
            label[str(r["row_index"])] = {
                "isim": (r.get("isim") or "").strip()[:70],
                "marka": (r.get("marka") or "").strip(),
                "grup_id": r.get("grup_id", ""),
            }
    feed = []
    counts = {"add": 0, "delete": 0, "edit": 0, "approve": 0, "reorder": 0}
    for ridx, entries in log.items():
        for e in entries:
            a = e.get("action", "")
            if a in ("add_url", "add_file"):
                counts["add"] += 1
            elif a == "delete":
                counts["delete"] += 1
            elif a.startswith("edit_"):
                counts["edit"] += 1
            elif a == "approve":
                counts["approve"] += 1
            elif a == "reorder":
                counts["reorder"] += 1
            feed.append({
                "row_index": int(ridx),
                "action": a,
                "ts": e.get("ts", 0),
                "old": e.get("old", ""),
                "new": e.get("new", ""),
                "source": e.get("source", ""),
                "label": label.get(ridx, {}),
            })
    feed.sort(key=lambda x: x["ts"], reverse=True)
    return jsonify({"counts": counts, "feed": feed[:400], "total": len(feed)})


@app.route("/api/export/download/<filename>")
def api_export_download(filename: str):
    """Üretilmiş onaylı Excel'i indir."""
    # Güvenlik: sadece exports klasöründen ve .xlsx
    if "/" in filename or "\\" in filename or ".." in filename:
        abort(400)
    if not filename.endswith(".xlsx"):
        abort(400)
    p = os.path.join(config.PROJECT_DIR, "exports", filename)
    if not os.path.exists(p):
        abort(404)
    return send_file(p, as_attachment=True,
                     download_name=filename,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/log")
def api_log_all():
    return jsonify(_load_actions_log())


@app.route("/api/log/<int:row_index>")
def api_log_row(row_index: int):
    log = _load_actions_log()
    return jsonify(log.get(str(row_index), []))


_IMG_CACHE_DIR = os.path.join(config.PROJECT_DIR, "_img_cache")
os.makedirs(_IMG_CACHE_DIR, exist_ok=True)


@app.route("/api/img/<file_id>")
def api_img(file_id: str):
    """Drive'dan thumbnail çek (requests + local cache).
    Adblocker / CSP / hotlink koruması bypass + hızlı tekrar yükleme."""
    import requests as _rq
    if not file_id or not file_id.replace("-", "").replace("_", "").isalnum():
        abort(400)
    cache_path = os.path.join(_IMG_CACHE_DIR, f"{file_id}.bin")
    if not os.path.exists(cache_path) or os.path.getsize(cache_path) == 0:
        try:
            url = f"https://drive.google.com/thumbnail?id={file_id}&sz=w800"
            r = _rq.get(url, timeout=15, allow_redirects=True,
                        headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200 or len(r.content) < 1000:
                abort(404)
            tmp = cache_path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(r.content)
            os.replace(tmp, cache_path)
        except Exception as e:
            print(f"  [img proxy] {file_id}: {e}")
            abort(404)
    return send_file(cache_path, mimetype="image/jpeg",
                     max_age=86400)


@app.route("/api/stats")
def api_stats():
    groups = _load_groups_cached()
    total = sum(len(rows) for rows in groups.values())
    filled = sum(1 for rows in groups.values() for r in rows if r.get("resim_url"))
    decisions = _load_decisions()
    by_action = {"keep": 0, "delete": 0, "update": 0}
    for d in decisions.values():
        a = d.get("action")
        if a in by_action:
            by_action[a] += 1
    approvals = _load_approvals()
    return jsonify({
        "total_rows": total,
        "filled": filled,
        "empty": total - filled,
        "pending_decisions": len(decisions),
        "by_action": by_action,
        "approved": len(approvals),
    })


if __name__ == "__main__":
    os.makedirs(os.path.join(config.PROJECT_DIR, "templates"), exist_ok=True)
    print(">>> Voltekno Review UI")
    print(">>> Tarayıcıda aç: http://localhost:8765")
    print()

    # webbrowser.open headless ortamlarda crash edebilir — try/except içinde
    try:
        def _open():
            import time
            time.sleep(1.5)
            try: webbrowser.open("http://localhost:8765")
            except Exception: pass
        threading.Thread(target=_open, daemon=True).start()
    except Exception:
        pass

    app.run(host="127.0.0.1", port=8765, debug=False, use_reloader=False)
