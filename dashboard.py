from flask import Flask, send_from_directory, request, redirect, jsonify
import sqlite3
import pandas as pd
import cv2
import json
import threading
import time
import numpy as np
import os
from collections import defaultdict
from datetime import datetime, timedelta
import monitor
from analytics import analytics_bp

# BASE_DIR = folder tempat dashboard.py ini berada, dipakai supaya folder
# static/ dan snapshots/ selalu ketemu dengan benar, berapa pun cara
# dashboard.py ini dijalankan (double click, python dashboard.py, dari folder lain, dll).
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(
    __name__,
    static_folder=os.path.join(BASE_DIR, "static"),
    static_url_path="/static"
)

# Daftarkan seluruh route analitik (/analytics dan /analytics/<camera_name>)
# yang sekarang berada di file analytics.py
app.register_blueprint(analytics_bp)

# =========================================
# CEK FILE CHART.JS SAAT STARTUP
# =========================================
# Ini supaya kalau file-nya belum ada / salah taruh folder, langsung
# ketahuan di layar terminal saat dashboard.py dijalankan, bukan diam-diam
# gagal dan baru ketahuan pas buka halaman Analitik.
_chart_js_path = os.path.join(BASE_DIR, "static", "vendor", "chart.min.js")
print("=" * 70)
if os.path.isfile(_chart_js_path):
    print(f"[OK] chart.min.js ditemukan di: {_chart_js_path}")
else:
    print("[WARNING] chart.min.js TIDAK DITEMUKAN!")
    print(f"          Flask mencarinya di: {_chart_js_path}")
    print("          Grafik di halaman Analitik tidak akan muncul sampai file ini ada di situ.")
print("=" * 70)

# =========================================
# LOAD CONFIG DARI config.json SAJA
# =========================================
with open("config.json", "r", encoding="utf-8") as f:
    data = json.load(f)
    CONFIG = data["camera"] if isinstance(data, dict) and "camera" in data else data

print(f"[INFO] Total kamera loaded dari config.json: {len(CONFIG)}")

# mapping kamera
camera_region = {}
camera_url = {}

for cam in CONFIG:
    camera_region[cam["name"]] = cam.get("region", "Lainnya")
    camera_url[cam["name"]] = cam["url"]

# folder snapshot
SNAPSHOT_DIR = "snapshots"
os.makedirs(SNAPSHOT_DIR, exist_ok=True)

# =========================================
# DAFTARKAN HALAMAN KELOLA CCTV (TAMBAH + HAPUS)
# =========================================
# CONFIG, camera_region, camera_url dikirim sebagai referensi supaya
# tambah/hapus CCTV di camera_manager.py langsung kelihatan di dashboard
# utama ini juga, tanpa perlu restart server.
from camera_manager import camera_bp, init_camera_manager # type: ignore

init_camera_manager(CONFIG, camera_region, camera_url, SNAPSHOT_DIR)
app.register_blueprint(camera_bp)

# cache waktu snapshot terakhir
last_snapshot_time = {}

# interval update snapshot (5 menit)
SNAPSHOT_INTERVAL = 300  # 300 detik = 5 menit

# =========================================
# AKTIFKAN / NONAKTIFKAN CCTV
# =========================================
@app.route("/toggle_camera/<camera_name>", methods=["POST"])
def toggle_camera(camera_name):
    """
    Membalik status enabled/disabled satu kamera.
    Kamera yang dinonaktifkan tidak akan dicek oleh monitor.py,
    dan tampil sebagai NONAKTIF di dashboard.
    """

    # cari kamera di CONFIG (memori) untuk tahu status barunya
    target = None
    for cam in CONFIG:
        if cam["name"] == camera_name:
            target = cam
            break

    if target is None:
        return jsonify({"success": False, "error": "Kamera tidak ditemukan"}), 404

    new_state = not target.get("enabled", True)
    target["enabled"] = new_state

    # baca ulang file config.json (biar tidak menimpa perubahan lain yang mungkin
    # terjadi bersamaan, misal ada kamera baru ditambahkan) lalu update satu kamera ini
    try:
        with open("config.json", "r", encoding="utf-8") as f:
            data = json.load(f)

        cameras = data["camera"] if isinstance(data, dict) and "camera" in data else data

        for cam in cameras:
            if cam["name"] == camera_name:
                cam["enabled"] = new_state
                break

        with open("config.json", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)

    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

    return jsonify({"success": True, "camera": camera_name, "enabled": new_state})


# =========================================
# DATABASE HELPER
# =========================================
def get_latest_status_map():
    """
    Ambil status terbaru tiap kamera dari monitor.db
    """
    conn = sqlite3.connect("monitor.db")
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    query = """
    SELECT l1.*
    FROM log l1
    INNER JOIN (
        SELECT camera, MAX(time) AS max_time
        FROM log
        GROUP BY camera
    ) l2
    ON l1.camera = l2.camera AND l1.time = l2.max_time
    """

    try:
        rows = cur.execute(query).fetchall()
        result = {}
        for row in rows:
            result[row["camera"]] = dict(row)
        return result
    except Exception as e:
        print("DB read error:", e)
        return {}
    finally:
        conn.close()


def get_history_df(limit=300):
    conn = sqlite3.connect("monitor.db")
    try:
        df = pd.read_sql(f"""
            SELECT time, region, camera, connect_time, fps, status, reconnect
            FROM log
            ORDER BY time DESC
            LIMIT {limit}
        """, conn)
    except Exception:
        df = pd.DataFrame(columns=["time", "region", "camera", "connect_time", "fps", "status", "reconnect"])
    finally:
        conn.close()
    return df



# =========================================
# HAPUS HISTORI LEBIH DARI 14 HARI
# =========================================
def cleanup_history():
    while True:
        try:
            conn = sqlite3.connect("monitor.db")
            cur = conn.cursor()

            batas = (
                datetime.now() - timedelta(days=14)
            ).strftime("%Y-%m-%d %H:%M:%S")

            cur.execute(
                "DELETE FROM log WHERE time < ?",
                (batas,)
            )

            deleted = cur.rowcount

            conn.commit()
            conn.close()

            print(f"[CLEANUP] {deleted} data histori dihapus (>14 hari)")

        except Exception as e:
            print("[CLEANUP ERROR]", e)

        # Jalankan lagi setelah 24 jam
        time.sleep(86400)

# =========================================
# PLACEHOLDER SNAPSHOT
# =========================================
def build_placeholder(camera_name, status="OFFLINE"):
    """
    Buat gambar placeholder jika snapshot tidak tersedia.
    """
    blank = np.zeros((270, 480, 3), dtype=np.uint8)

    if status == "ONLINE":
        text = f"{camera_name} - NO SNAPSHOT"
        color = (0, 255, 255)   # kuning
    elif status == "UNSTABLE":
        text = f"{camera_name} - UNSTABLE"
        color = (0, 255, 255)
    elif status == "ERROR":
        text = f"{camera_name} - ERROR"
        color = (0, 0, 255)
    else:
        text = f"{camera_name} - OFFLINE"
        color = (0, 0, 255)

    cv2.putText(blank, text, (20, 135),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)

    return blank


# =========================================
# SIMPAN SNAPSHOT KAMERA
# =========================================
def save_snapshot(camera_name, frame, status="ONLINE"):
    """
    Simpan frame ke folder snapshots/
    """
    path = os.path.join(SNAPSHOT_DIR, f"{camera_name}.jpg")

    if frame is None:
        frame = build_placeholder(camera_name, status)

    cv2.imwrite(path, frame)


# =========================================
# AMBIL 1 FRAME DARI STREAM
# =========================================
def capture_snapshot(camera_name, cam_url):
    """
    Ambil 1 frame dari stream RTMP lalu simpan sebagai JPG.
    """
    latest_status_map = get_latest_status_map()
    cam_status = latest_status_map.get(camera_name, {}).get("status", "OFFLINE")

    cap = None
    try:
        print(f"[SNAPSHOT] Ambil snapshot: {camera_name}")
        cap = cv2.VideoCapture(cam_url)

        if not cap.isOpened():
            print(f"[SNAPSHOT] Gagal buka stream {camera_name}")
            save_snapshot(camera_name, None, cam_status)
            return

        ret, frame = cap.read()

        if not ret or frame is None:
            print(f"[SNAPSHOT] Gagal baca frame {camera_name}")
            save_snapshot(camera_name, None, cam_status)
            return

        # resize biar ringan
        frame = cv2.resize(frame, (480, 270))
        save_snapshot(camera_name, frame, cam_status)
        print(f"[SNAPSHOT] OK: {camera_name}")

    except Exception as e:
        print(f"[SNAPSHOT ERROR] {camera_name}: {e}")
        save_snapshot(camera_name, None, "ERROR")

    finally:
        if cap is not None:
            cap.release()


# =========================================
# WORKER SNAPSHOT BACKGROUND
# =========================================
def snapshot_worker():
    """
    Loop background untuk update snapshot semua kamera tiap 5 menit.
    """
    global last_snapshot_time

    while True:
        print("=" * 60)
        print("[SNAPSHOT WORKER] Mulai update snapshot semua kamera...")
        print("=" * 60)

        for cam in CONFIG:
            name = cam["name"]
            url = cam["url"]

            try:
                capture_snapshot(name, url)
                last_snapshot_time[name] = time.time()
            except Exception as e:
                print(f"[WORKER ERROR] {name}: {e}")

            # jeda kecil antar kamera biar tidak terlalu berat
            time.sleep(1)

        print(f"[SNAPSHOT WORKER] Selesai. Tunggu {SNAPSHOT_INTERVAL} detik...\n")
        time.sleep(SNAPSHOT_INTERVAL)


# =========================================
# START MONITOR WORKER
# =========================================
monitor_thread = threading.Thread(
    target=monitor.monitor_worker,
    daemon=True
)
monitor_thread.start()

# =========================================
# START SNAPSHOT WORKER
# =========================================
snapshot_thread = threading.Thread(
    target=snapshot_worker,
    daemon=True
)
snapshot_thread.start()

# =========================================
# START CLEANUP HISTORY WORKER
# =========================================
cleanup_thread = threading.Thread(
    target=cleanup_history,
    daemon=True
)
cleanup_thread.start()


# =========================================
# ROUTE SNAPSHOT IMAGE
# =========================================
@app.route("/snapshot/<camera_name>")
def snapshot_image(camera_name):
    filename = f"{camera_name}.jpg"
    return send_from_directory(SNAPSHOT_DIR, filename)



# =========================================
# DASHBOARD
# =========================================
@app.route("/")
def home():

    # Auto refresh (dalam detik). Boleh custom, dibatasi 10 detik - 6 jam
    # supaya tidak disalahgunakan / lupa ketik dan bikin server kebanjiran request.
    REFRESH_MIN_SEC = 10
    REFRESH_MAX_SEC = 6 * 60 * 60

    refresh_raw = request.args.get("refresh", "300")
    try:
        refresh_sec = int(float(refresh_raw))
    except (TypeError, ValueError):
        refresh_sec = 300

    refresh_sec = max(REFRESH_MIN_SEC, min(REFRESH_MAX_SEC, refresh_sec))
    refresh = str(refresh_sec)

    REFRESH_PRESETS = ["60", "180", "300", "600", "900", "1800"]
    is_preset_refresh = refresh in REFRESH_PRESETS

    if refresh_sec % 60 == 0:
        refresh_minutes_display = str(refresh_sec // 60)
    else:
        refresh_minutes_display = f"{refresh_sec / 60:.2f}".rstrip("0").rstrip(".")

    # Ambil status terbaru dari DB
    latest_status_map = get_latest_status_map()

    # Ambil histori monitoring
    df = get_history_df(limit=300)

    # Kelompokkan kamera per wilayah
    region_groups = defaultdict(list)
    for cam in CONFIG:
        region = cam.get("region", "Lainnya")
        region_groups[region].append(cam)

    # Urutan wilayah
    preferred_order = [
        "Bantul",
        "Kulon Progo",
        "Gunungkidul",
        "Sleman",
        "Yogyakarta",
        "Public",
        "Lainnya"
    ]

    ordered_region_groups = {}
    for region in preferred_order:
        if region in region_groups:
            ordered_region_groups[region] = region_groups[region]

    for region, cams in region_groups.items():
        if region not in ordered_region_groups:
            ordered_region_groups[region] = cams

    # Hitung summary berdasarkan status terbaru
    total_cam = len(CONFIG)
    online_count = 0
    offline_count = 0
    unstable_count = 0
    error_count = 0
    disabled_count = 0

    for cam in CONFIG:
        name = cam["name"]

        if not cam.get("enabled", True):
            disabled_count += 1
            continue

        status = latest_status_map.get(name, {}).get("status", "OFFLINE")

        if status == "ONLINE":
            online_count += 1
        elif status == "UNSTABLE":
            unstable_count += 1
        elif status == "ERROR":
            error_count += 1
        else:
            offline_count += 1

    # =========================================
    # CCTV SECTION PER WILAYAH
    # =========================================
    cctv_sections = ""

    for region, cams in ordered_region_groups.items():
        cctv_sections += f'<div class="region-block"><h2>{region}</h2><div class="camera-grid">'

        for cam in cams:
            name = cam["name"]
            cam_enabled = cam.get("enabled", True)

            latest = latest_status_map.get(name, {})
            status = latest.get("status", "OFFLINE")
            fps = latest.get("fps", 0)
            connect_time = latest.get("connect_time", 0)

            snapshot_path = os.path.join(SNAPSHOT_DIR, f"{name}.jpg")
            snapshot_exists = os.path.exists(snapshot_path)

            # Ambil waktu snapshot terakhir
            if snapshot_exists:
                last_time = time.strftime(
                    "%Y-%m-%d %H:%M:%S",
                    time.localtime(os.path.getmtime(snapshot_path))
                )
            else:
                last_time = "-"

            # warna & label badge status
            if not cam_enabled:
                badge_label = "NONAKTIF"
                badge_color = "#94a3b8"
            elif status == "ONLINE":
                badge_label = status
                badge_color = "#16a34a"
            elif status == "UNSTABLE":
                badge_label = status
                badge_color = "#f59e0b"
            elif status == "ERROR":
                badge_label = status
                badge_color = "#7c3aed"
            else:
                badge_label = status
                badge_color = "#dc2626"

            # tambahkan cache busting supaya browser ambil gambar terbaru
            snapshot_url = f"/snapshot/{name}?t={int(os.path.getmtime(snapshot_path))}" if snapshot_exists else ""

            if snapshot_exists:
                img_html = f'<img src="{snapshot_url}" alt="{name}">'
            else:
                img_html = f'<div class="no-image">Snapshot belum tersedia</div>'

            card_class = "camera-card" + (" disabled" if not cam_enabled else "")
            toggle_label = "Aktifkan" if not cam_enabled else "Nonaktifkan"
            toggle_class = "btn-toggle btn-enable" if not cam_enabled else "btn-toggle btn-disable"

            cctv_sections += f"""
            <div class="{card_class}" id="card-{name}">
                <div class="card-header">
                    <div>
                        <h3>{name}</h3>

                        <div class="meta">
                            FPS : {fps}
                        </div>

                        <div class="meta">
                            Connect : {connect_time}s
                        </div>

                        <div class="meta">
                            Last Snapshot : {last_time}
                        </div>

                    </div>

                    <span class="status-badge" style="background:{badge_color};">
                        {badge_label}
                    </span>
                </div>

                {img_html}

                <div class="card-footer">
                    <a class="card-analytics-link" href="/analytics/{name}">Lihat Analitik &rarr;</a>
                    <button type="button" class="{toggle_class}" onclick="toggleCamera('{name}')">{toggle_label}</button>
                </div>

            </div>
            """

        cctv_sections += "</div></div>"

    # =========================================
    # HISTORY TABLE
    # =========================================
    if df.empty:
        history_html = "<p>Belum ada data histori monitoring.</p>"
    else:
        # Tambahkan icon pada status
        df["status"] = df["status"].replace({
            "ONLINE": "🟢 ONLINE",
            "OFFLINE": "🔴 OFFLINE",
            "UNSTABLE": "🟠 UNSTABLE",
            "ERROR": "🟣 ERROR"
        })

        history_html = df.to_html(
            index=False,
            classes="history-table",
            border=0
        )

    # =========================================
    # HTML PAGE
    # =========================================
    html = f"""
    <html>
    <head>
        <title>Dashboard Monitoring CCTV</title>
        <meta http-equiv="refresh" content="{refresh}">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <link rel="stylesheet" href="/static/css/ui.css">
        <script src="/static/js/ui.js"></script>
        <style>
            :root {{
                --navy-900: #0f172a;
                --navy-700: #1e3a8a;
                --blue-600: #2563eb;
                --blue-700: #1d4ed8;
                --bg: #eef2f7;
                --surface: #ffffff;
                --text: #0f172a;
                --text-muted: #64748b;
                --border: #e2e8f0;
                --green: #16a34a;
                --amber: #f59e0b;
                --red: #dc2626;
                --purple: #7c3aed;
                --radius-lg: 16px;
                --radius-md: 12px;
                --radius-sm: 8px;
                --shadow-sm: 0 2px 8px rgba(15, 23, 42, .06);
                --shadow-md: 0 8px 20px rgba(15, 23, 42, .08);
                --shadow-lg: 0 14px 30px rgba(15, 23, 42, .14);
            }}

            * {{ box-sizing: border-box; }}

            body {{
                margin: 0;
                font-family: "Segoe UI", Tahoma, Geneva, Verdana, sans-serif;
                background: var(--bg);
                color: var(--text);
                -webkit-font-smoothing: antialiased;
            }}

            /* ============ HEADER ============ */

            .header {{
                background: linear-gradient(90deg, var(--navy-900), var(--navy-700));
                color: white;
                padding: 24px 32px;
                box-shadow: var(--shadow-md);
            }}

            .header-top {{
                display: flex;
                justify-content: space-between;
                align-items: center;
                flex-wrap: wrap;
                gap: 16px;
            }}

            .header h1 {{
                margin: 0;
                font-size: 26px;
                font-weight: 700;
                letter-spacing: -.01em;
            }}

            .header p {{
                margin: 6px 0 0;
                color: #cbd5f5;
                font-size: 14px;
            }}

            .btn-add {{
                background: #22c55e;
                color: white;
                padding: 11px 18px;
                border-radius: var(--radius-sm);
                text-decoration: none;
                font-weight: 600;
                font-size: 14px;
                white-space: nowrap;
                transition: background .2s ease;
            }}

            .btn-add:hover {{ background: #16a34a; }}

            .btn-analytics {{
                background: rgba(255, 255, 255, .12);
                color: white;
                padding: 11px 18px;
                border-radius: var(--radius-sm);
                text-decoration: none;
                font-weight: 600;
                font-size: 14px;
                white-space: nowrap;
                transition: background .2s ease;
            }}

            .btn-analytics:hover {{ background: rgba(255, 255, 255, .22); }}

            .header-actions {{
                display: flex;
                align-items: center;
                gap: 10px;
                flex-wrap: wrap;
                background: rgba(255, 255, 255, .08);
                border: 1px solid rgba(255, 255, 255, .14);
                padding: 10px;
                border-radius: 14px;
            }}

            .refresh-select {{
                display: flex;
                align-items: center;
                gap: 8px;
                background: rgba(255, 255, 255, .12);
                padding: 6px 6px 6px 14px;
                border-radius: var(--radius-sm);
            }}

            .refresh-select label {{
                font-size: 13px;
                color: #e2e8f0;
                white-space: nowrap;
            }}

            .refresh-select select {{
                padding: 8px 12px;
                border-radius: 6px;
                border: none;
                font-size: 13px;
                cursor: pointer;
                background: white;
                color: var(--text);
            }}

            .custom-refresh-box {{
                display: flex;
                align-items: center;
                gap: 6px;
            }}

            .custom-refresh-box input {{
                width: 64px;
                padding: 7px 8px;
                border-radius: 6px;
                border: none;
                font-size: 13px;
                text-align: center;
            }}

            .custom-refresh-box span {{
                font-size: 12.5px;
                color: #e2e8f0;
            }}

            .custom-refresh-box button {{
                background: #22c55e;
                color: white;
                border: none;
                padding: 7px 12px;
                border-radius: 6px;
                font-size: 12.5px;
                font-weight: 600;
                cursor: pointer;
                white-space: nowrap;
            }}

            .custom-refresh-box button:hover {{ background: #16a34a; }}

            /* ============ CONTAINER ============ */

            .container {{ padding: 28px 32px 48px; }}

            /* ============ SUMMARY ============ */

            .summary {{
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
                gap: 18px;
                margin-bottom: 40px;
            }}

            .summary-card {{
                background: var(--surface);
                border-radius: var(--radius-lg);
                padding: 20px 22px;
                box-shadow: var(--shadow-sm);
                border-top: 4px solid var(--blue-600);
                transition: transform .2s ease, box-shadow .2s ease;
            }}

            .summary-card:hover {{
                transform: translateY(-4px);
                box-shadow: var(--shadow-md);
            }}

            .summary-card h3 {{
                margin: 0;
                color: var(--text-muted);
                font-size: 13px;
                font-weight: 600;
                text-transform: uppercase;
                letter-spacing: .04em;
            }}

            .summary-card p {{
                margin: 10px 0 0;
                font-size: 32px;
                font-weight: 700;
                line-height: 1;
            }}

            /* ============ SECTION TITLE ============ */

            .section-title {{
                margin: 0 0 20px;
                font-size: 22px;
                font-weight: 700;
                color: var(--navy-900);
            }}

            .section-title.spaced {{ margin-top: 48px; }}

            /* ============ REGION ============ */

            .region-block {{ margin-bottom: 38px; }}

            .region-block h2 {{
                margin: 0 0 16px;
                padding-left: 14px;
                border-left: 5px solid var(--blue-600);
                font-size: 18px;
                color: var(--navy-900);
            }}

            /* ============ CAMERA GRID / CARD ============ */

            .camera-grid {{
                display: grid;
                grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
                gap: 20px;
            }}

            .camera-card {{
                background: var(--surface);
                border-radius: var(--radius-lg);
                overflow: hidden;
                box-shadow: var(--shadow-sm);
                transition: transform .2s ease, box-shadow .2s ease;
                display: flex;
                flex-direction: column;
            }}

            .camera-card:hover {{
                transform: translateY(-4px);
                box-shadow: var(--shadow-lg);
            }}

            .card-header {{
                display: flex;
                justify-content: space-between;
                align-items: flex-start;
                gap: 10px;
                padding: 16px 18px;
                background: #f8fafc;
                border-bottom: 1px solid var(--border);
            }}

            .card-header h3 {{
                margin: 0;
                font-size: 16px;
                color: var(--navy-900);
                line-height: 1.3;
            }}

            .meta {{
                font-size: 12.5px;
                color: var(--text-muted);
                margin-top: 4px;
            }}

            .status-badge {{
                flex-shrink: 0;
                color: white;
                padding: 6px 12px;
                border-radius: 20px;
                font-size: 11px;
                font-weight: 700;
                letter-spacing: .03em;
                text-transform: uppercase;
            }}

            .camera-card img {{
                width: 100%;
                height: 200px;
                object-fit: cover;
                background: #0f172a;
                display: block;
            }}

            .no-image {{
                width: 100%;
                height: 200px;
                background: var(--navy-900);
                color: #94a3b8;
                display: flex;
                align-items: center;
                justify-content: center;
                font-size: 13px;
                text-align: center;
                padding: 0 20px;
            }}

            /* ============ KAMERA NONAKTIF ============ */

            .camera-card.disabled {{ opacity: .7; }}

            .camera-card.disabled img,
            .camera-card.disabled .no-image {{
                filter: grayscale(1) brightness(.7);
            }}

            /* ============ FOOTER KARTU ============ */

            .card-footer {{
                display: flex;
                align-items: stretch;
                border-top: 1px solid var(--border);
                background: #f8fafc;
            }}

            .card-analytics-link {{
                flex: 1;
                display: flex;
                align-items: center;
                justify-content: center;
                padding: 10px;
                font-size: 13px;
                font-weight: 600;
                color: var(--blue-600);
                text-decoration: none;
            }}

            .card-analytics-link:hover {{ background: #eef2f7; }}

            .btn-toggle {{
                flex-shrink: 0;
                border: none;
                border-left: 1px solid var(--border);
                padding: 10px 16px;
                font-size: 12.5px;
                font-weight: 700;
                cursor: pointer;
                color: white;
                transition: filter .15s ease;
            }}

            .btn-toggle:hover {{ filter: brightness(1.08); }}

            .btn-toggle.btn-disable {{ background: var(--red); }}
            .btn-toggle.btn-enable {{ background: var(--green); }}

            /* ============ HISTORY TABLE ============ */

            .history-wrapper {{
                margin-top: 4px;
                background: var(--surface);
                border-radius: var(--radius-lg);
                overflow: auto;
                max-height: 550px;
                box-shadow: var(--shadow-sm);
            }}

            .history-table {{
                width: 100%;
                border-collapse: collapse;
                font-size: 13.5px;
            }}

            .history-table thead {{
                position: sticky;
                top: 0;
                background: var(--navy-700);
                z-index: 1;
            }}

            .history-table th {{
                color: white;
                padding: 12px 10px;
                font-size: 13px;
                font-weight: 600;
                text-align: center;
            }}

            .history-table td {{
                padding: 10px;
                text-align: center;
                border-bottom: 1px solid var(--border);
                color: #334155;
            }}

            .history-table tr:nth-child(even) {{ background: #f8fafc; }}
            .history-table tr:hover {{ background: #dbeafe; }}

            /* ============ RESPONSIVE ============ */

            @media (max-width: 768px) {{
                .header {{ padding: 18px 20px; }}
                .header h1 {{ font-size: 21px; }}
                .header-top {{ flex-direction: column; align-items: flex-start; }}
                .header-actions {{ width: 100%; }}
                .refresh-select {{ width: 100%; justify-content: space-between; }}
                .container {{ padding: 20px 18px 36px; }}
                .camera-grid {{ grid-template-columns: 1fr; }}
                .summary {{ grid-template-columns: repeat(2, 1fr); }}
            }}
        </style>
    </head>
    <body>
        <div class="header">
            <div class="header-top">
                <div>
                    <h1>Dashboard Monitoring CCTV</h1>
                    <p>Monitoring CCTV DIY</p>
                </div>

                <div class="header-actions">
                    <a href="/analytics" class="btn-analytics">Analitik Trafik</a>
                    <a href="/add_camera" class="btn-add">+ Tambah CCTV</a>

                    <div class="refresh-select">
                        <label>Refresh :</label>
                        <select id="refreshPreset" onchange="handleRefreshChange(this.value)">
                            <option value="60" {"selected" if refresh=="60" else ""}>1 Menit</option>
                            <option value="180" {"selected" if refresh=="180" else ""}>3 Menit</option>
                            <option value="300" {"selected" if refresh=="300" else ""}>5 Menit</option>
                            <option value="600" {"selected" if refresh=="600" else ""}>10 Menit</option>
                            <option value="900" {"selected" if refresh=="900" else ""}>15 Menit</option>
                            <option value="1800" {"selected" if refresh=="1800" else ""}>30 Menit</option>
                            <option value="custom" {"selected" if not is_preset_refresh else ""}>Custom&hellip;</option>
                        </select>

                        <div id="customRefreshBox" class="custom-refresh-box" style="display:{'flex' if not is_preset_refresh else 'none'};">
                            <input
                                type="number"
                                id="customRefreshInput"
                                min="0.2"
                                step="0.1"
                                value="{refresh_minutes_display}"
                                placeholder="Menit"
                                onkeydown="if(event.key==='Enter'){{applyCustomRefresh();}}"
                            >
                            <span>menit</span>
                            <button type="button" onclick="applyCustomRefresh()">Set</button>
                        </div>
                    </div>
                </div>
            </div>
        </div>

        <div class="container">
            <div class="summary">
                <div class="summary-card">
                    <h3>Total Kamera</h3>
                    <p>{total_cam}</p>
                </div>
                <div class="summary-card">
                    <h3>Online</h3>
                    <p style="color:var(--green);">{online_count}</p>
                </div>
                <div class="summary-card">
                    <h3>Unstable</h3>
                    <p style="color:var(--amber);">{unstable_count}</p>
                </div>
                <div class="summary-card">
                    <h3>Offline</h3>
                    <p style="color:var(--red);">{offline_count}</p>
                </div>
                <div class="summary-card">
                    <h3>Error</h3>
                    <p style="color:var(--purple);">{error_count}</p>
                </div>
                <div class="summary-card">
                    <h3>Nonaktif</h3>
                    <p style="color:#94a3b8;">{disabled_count}</p>
                </div>
            </div>

            <h2 class="section-title">CCTV Snapshot per Wilayah</h2>
            {cctv_sections}

            <h2 class="section-title spaced">Histori Monitoring</h2>
            <div class="history-wrapper">
                {history_html}
            </div>
        </div>

        <script>
            function handleRefreshChange(value) {{
                if (value === 'custom') {{
                    document.getElementById('customRefreshBox').style.display = 'flex';
                    document.getElementById('customRefreshInput').focus();
                    return;
                }}
                window.location = '/?refresh=' + value;
            }}

            function applyCustomRefresh() {{
                const input = document.getElementById('customRefreshInput');
                const minutes = parseFloat(input.value);

                if (!minutes || minutes <= 0) {{
                    UIToast('Masukkan jumlah menit yang valid (lebih dari 0).', 'error');
                    return;
                }}

                const seconds = Math.round(minutes * 60);
                window.location = '/?refresh=' + seconds;
            }}

            function toggleCamera(name) {{
                const btn = event.target;
                btn.disabled = true;
                btn.textContent = '...';

                fetch('/toggle_camera/' + encodeURIComponent(name), {{ method: 'POST' }})
                    .then(res => res.json())
                    .then(data => {{
                        if (data.success) {{
                            window.location.reload();
                        }} else {{
                            UIToast('Gagal mengubah status: ' + (data.error || 'unknown error'), 'error');
                            btn.disabled = false;
                        }}
                    }})
                    .catch(err => {{
                        UIToast('Gagal menghubungi server: ' + err, 'error');
                        btn.disabled = false;
                    }});
            }}
        </script>
    </body>
    </html>
    """
    return html


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)