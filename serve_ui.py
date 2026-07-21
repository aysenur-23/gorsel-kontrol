# -*- coding: utf-8 -*-
"""
Voltekno İnceleme UI — Flask backend.

Çalıştır:
    python serve_ui.py
    → http://localhost:5000

Endpoint'ler:
  GET  /                          — review/index.html üret + sun
  GET  /static/*                  — local image servisi (downloaded_images/)
  POST /api/group/<gid>/add       — body: {url} → add_image_from_url
  POST /api/group/<gid>/reject    — body: {drive_id} → reject_image
  POST /api/group/<gid>/replace   — body: {old_drive_id, new_url}
  GET  /api/group/<gid>/state     — UI sync için
  POST /api/regenerate            — review/index.html'i yeniden üret
"""
import os
import sys
import json
from flask import Flask, request, jsonify, send_from_directory, redirect

# UTF-8 stdout
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import config
import review_report
import image_ops


app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False


@app.route("/")
def index():
    """review/index.html'i her seferinde yeniden üret + sun (en güncel)."""
    review_report.generate_report()
    return send_from_directory(os.path.join(config.PROJECT_DIR, "review"), "index.html")


@app.route("/downloaded_images/<path:filename>")
def serve_local_image(filename):
    """Local görsellere doğrudan erişim (downloaded_images/{gid}/img_X.jpg)."""
    return send_from_directory(config.IMAGES_DIR, filename)


@app.route("/api/group/<gid>/state")
def api_group_state(gid):
    return jsonify(image_ops.get_group_state(gid))


@app.route("/api/group/<gid>/add", methods=["POST"])
def api_add_image(gid):
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"ok": False, "error": "URL boş"}), 400
    result = image_ops.add_image_from_url(gid, url)
    return jsonify(result), (200 if result.get("ok") else 500)


@app.route("/api/group/<gid>/reject", methods=["POST"])
def api_reject_image(gid):
    data = request.get_json(silent=True) or {}
    drive_id = (data.get("drive_id") or "").strip()
    if not drive_id:
        return jsonify({"ok": False, "error": "drive_id boş"}), 400
    result = image_ops.reject_image(gid, drive_id)
    return jsonify(result), (200 if result.get("ok") else 500)


@app.route("/api/group/<gid>/replace", methods=["POST"])
def api_replace_image(gid):
    data = request.get_json(silent=True) or {}
    old = (data.get("old_drive_id") or "").strip()
    new_url = (data.get("new_url") or "").strip()
    if not old or not new_url:
        return jsonify({"ok": False, "error": "old_drive_id ve new_url gerekli"}), 400
    result = image_ops.replace_image(gid, old, new_url)
    return jsonify(result), (200 if result.get("ok") else 500)


@app.route("/api/regenerate", methods=["POST"])
def api_regenerate():
    out = review_report.generate_report()
    return jsonify({"ok": True, "out": out})


if __name__ == "__main__":
    print("=" * 60)
    print(" Voltekno İnceleme UI")
    print("=" * 60)
    print(f" Tarayıcıdan: http://localhost:5000")
    print(f" Excel: {config.EXCEL_PATH}")
    print(f" Görseller: {config.IMAGES_DIR}")
    print("=" * 60)
    app.run(host="0.0.0.0", port=5000, debug=False)
