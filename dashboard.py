from flask import Flask, send_from_directory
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

app = Flask(__name__)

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

# cache waktu snapshot terakhir
last_snapshot_time = {}

# interval update snapshot (5 menit)
SNAPSHOT_INTERVAL = 300  # 300 detik = 5 menit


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

    for cam in CONFIG:
        name = cam["name"]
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

            # warna badge status
            if status == "ONLINE":
                badge_color = "#16a34a"
            elif status == "UNSTABLE":
                badge_color = "#f59e0b"
            elif status == "ERROR":
                badge_color = "#7c3aed"
            else:
                badge_color = "#dc2626"

            # tambahkan cache busting supaya browser ambil gambar terbaru
            snapshot_url = f"/snapshot/{name}?t={int(os.path.getmtime(snapshot_path))}" if snapshot_exists else ""

            if snapshot_exists:
                img_html = f'<img src="{snapshot_url}" alt="{name}">'
            else:
                img_html = f'<div class="no-image">Snapshot belum tersedia</div>'

            cctv_sections += f"""
            <div class="camera-card">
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
                        {status}
                    </span>
                </div>

                {img_html}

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
        <meta http-equiv="refresh" content="300">
        <style>
            body{{
                margin:0;
                font-family:'Segoe UI',Tahoma,Geneva,Verdana,sans-serif;
                background:#eef2f7;
                color:#1e293b;
            }}

            /* ================= HEADER ================= */

            .header{{
                background:linear-gradient(90deg,#0f172a,#1e3a8a);
                color:white;
                padding:22px 35px;
                box-shadow:0 3px 10px rgba(0,0,0,.2);
            }}

            .header h1{{
                margin:0;
                font-size:30px;
                font-weight:700;
            }}

            .header p{{
                margin-top:8px;
                color:#dbeafe;
            }}
            /* ================= CONTAINER ================= */

            .container{{
                padding:30px;
            }}

            /* ================= SUMMARY ================= */

            .summary{{
                display:grid;
                grid-template-columns:repeat(auto-fit,minmax(180px,1fr));
                gap:20px;
                margin-bottom:35px;
            }}

            .summary-card{{

                background:white;

                border-radius:15px;

                padding:20px;

                box-shadow:0 8px 20px rgba(0,0,0,.08);

                transition:.3s;

                border-top:5px solid #2563eb;
            }}

            .summary-card:hover{{

                transform:translateY(-6px);

                box-shadow:0 10px 25px rgba(0,0,0,.15);

            }}

            .summary-card h3{{

                margin:0;

                color:#64748b;

                font-size:15px;

            }}

            .summary-card p{{

                margin-top:15px;

                font-size:36px;

                font-weight:bold;

            }}

            /* ================= TITLE ================= */

            .section-title{{

                margin-top:50px;

                margin-bottom:25px;

                font-size:28px;

                font-weight:700;

                color:#1e293b;

            }}

            /* ================= REGION ================= */

            .region-block{{

                margin-bottom:45px;

            }}

            .region-block h2{{

                margin-bottom:20px;

                padding-left:15px;

                border-left:6px solid #2563eb;

                color:#0f172a;

            }}

            /* ================= GRID ================= */

            .camera-grid{{

                display:grid;

                grid-template-columns:repeat(auto-fill,minmax(340px,1fr));

                gap:25px;

            }}

            /* ================= CARD ================= */

            .camera-card{{

                background:white;

                border-radius:16px;

                overflow:hidden;

                box-shadow:0 6px 15px rgba(0,0,0,.08);

                transition:.3s;

            }}

            .camera-card:hover{{

                transform:translateY(-5px);

                box-shadow:0 12px 25px rgba(0,0,0,.15);

            }}

            /* ================= HEADER CARD ================= */

            .card-header{{

                display:flex;

                justify-content:space-between;

                align-items:flex-start;

                padding:18px;

                background:#f8fafc;

            }}

            .card-header h3{{

                margin:0;

                font-size:18px;

                color:#0f172a;

            }}

            .meta{{

                font-size:13px;

                color:#64748b;

                margin-top:5px;

            }}

            /* ================= BADGE ================= */

            .status-badge{{

                color:white;

                padding:7px 14px;

                border-radius:20px;

                font-size:12px;

                font-weight:bold;

            }}

            /* ================= IMAGE ================= */

            .camera-card img{{

                width:100%;

                height:260px;

                object-fit:cover;

                background:black;

            }}

            .no-image{{

                width:100%;

                height:260px;

                background:#1e293b;

                color:white;

                display:flex;

                align-items:center;

                justify-content:center;

                font-size:15px;

            }}

            /* ================= HISTORY ================= */

            .history-wrapper{{

                margin-top:25px;

                background:white;

                border-radius:15px;

                overflow:hidden;

                box-shadow:0 6px 15px rgba(0,0,0,.08);

            }}

            .history-table{{

                width:100%;

                border-collapse:collapse;

            }}

            .history-table thead{{

                position:sticky;

                top:0;

                background:#1e3a8a;

            }}

            .history-table th{{

                color:white;

                padding:12px;

                font-size:14px;

            }}

            .history-table td{{

                padding:10px;

                text-align:center;

                border-bottom:1px solid #e5e7eb;

            }}

            .history-table tr:nth-child(even){{

                background:#f8fafc;

            }}

            .history-table tr:hover{{

                background:#dbeafe;

            }}

            /* ================= SCROLL ================= */

            .history-wrapper{{

                max-height:550px;

                overflow:auto;

            }}

            /* ================= RESPONSIVE ================= */

            @media(max-width:768px){{

            .header{{

            padding:20px;

            }}

            .header h1{{

            font-size:24px;

            }}

            .camera-grid{{

            grid-template-columns:1fr;

            }}

            .summary{{

            grid-template-columns:repeat(2,1fr);

            }}

            }}
        </style>
    </head>
    <body>
        <div class="header">
            <h1>Dashboard Monitoring CCTV per Wilayah</h1>
            <p>auto refresh setiap 5 menit.</p>
        </div>

        <div class="container">
            <div class="summary">
                <div class="summary-card">
                    <h3>Total Kamera</h3>
                    <p>{total_cam}</p>
                </div>
                <div class="summary-card">
                    <h3>Online</h3>
                    <p style="color:#16a34a;">{online_count}</p>
                </div>
                <div class="summary-card">
                    <h3>Unstable</h3>
                    <p style="color:#f59e0b;">{unstable_count}</p>
                </div>
                <div class="summary-card">
                    <h3>Offline</h3>
                    <p style="color:#dc2626;">{offline_count}</p>
                </div>
                <div class="summary-card">
                    <h3>Error</h3>
                    <p style="color:#7c3aed;">{error_count}</p>
                </div>
            </div>

            <h2 class="section-title">CCTV Snapshot per Wilayah</h2>
            {cctv_sections}

            <h2 class="section-title">Histori Monitoring</h2>
            <div class="history-wrapper">
                {history_html}
            </div>
        </div>
    </body>
    </html>
    """
    return html


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)