import cv2
import json
import time
import sqlite3
import threading
from datetime import datetime, timedelta
from database import save

# =========================================
# LOAD CONFIG
# =========================================
with open("config.json", "r", encoding="utf-8") as f:
    config = json.load(f)

# =========================================
# PENGATURAN
# =========================================
CHECK_DURATION = 5      # detik membaca stream
LOOP_DELAY = 5          # jeda antar monitoring
MIN_FPS_STABLE = 5      # minimal fps dianggap stabil

# =========================================
# HAPUS HISTORI >14 HARI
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

            print("=" * 60)
            print(f"[CLEANUP] {deleted} data lama berhasil dihapus.")
            print("=" * 60)

        except Exception as e:
            print("[CLEANUP ERROR]", e)

        # ulang setiap 24 jam
        time.sleep(86400)


# =========================================
# CEK SATU STREAM
# =========================================
def check_stream(cam):

    name = cam["name"]
    url = cam["url"]
    region = cam.get("region", "Lainnya")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    print(f"\n[{now}] Cek {name} ({region})")

    status = "OFFLINE"
    reconnect = 1
    fps = 0.0
    connect_time = 0.0
    cap = None

    try:

        # ============================
        # Buka Stream
        # ============================
        t0 = time.time()
        cap = cv2.VideoCapture(url)
        connect_time = round(time.time() - t0, 2)

        if not cap.isOpened():

            status = "OFFLINE"

            save((
                now,
                region,
                name,
                connect_time,
                fps,
                status,
                reconnect
            ))

            print(f"{region} | {name} | OFFLINE")
            return

        # ============================
        # Hitung FPS
        # ============================
        start = time.time()

        frame_count = 0
        fail_count = 0

        while time.time() - start < CHECK_DURATION:

            ret, frame = cap.read()

            if ret and frame is not None:
                frame_count += 1
            else:
                fail_count += 1
                time.sleep(0.1)

        elapsed = time.time() - start

        fps = round(frame_count / elapsed, 2)

        # ============================
        # Status
        # ============================
        if frame_count == 0:
            status = "OFFLINE"
            reconnect = 1

        elif fail_count > 0:
            status = "UNSTABLE"
            reconnect = 1

        elif fps < MIN_FPS_STABLE:
            status = "UNSTABLE"
            reconnect = 1

        else:
            status = "ONLINE"
            reconnect = 0

        save((
            now,
            region,
            name,
            connect_time,
            fps,
            status,
            reconnect
        ))

        print(
            f"{region} | {name} | {status} | "
            f"FPS={fps} | Connect={connect_time}s | "
            f"Fail={fail_count}"
        )

    except Exception as e:

        print(f"{region} | {name} | ERROR | {e}")

        try:
            save((
                now,
                region,
                name,
                -1,
                0,
                "ERROR",
                1
            ))
        except:
            pass

    finally:

        if cap is not None:
            cap.release()


# =========================================
# MONITOR WORKER
# =========================================
def monitor_worker():

    print("=" * 70)
    print("MONITORING CCTV RTMP DIMULAI")
    print("=" * 70)

    while True:

        for cam in config["camera"]:
            check_stream(cam)

        print(f"\nMenunggu {LOOP_DELAY} detik...\n")

        time.sleep(LOOP_DELAY)


# =========================================
# START
# =========================================
if __name__ == "__main__":

    # Cleanup database
    cleanup_thread = threading.Thread(
        target=cleanup_history,
        daemon=True
    )
    cleanup_thread.start()

    # Monitoring
    monitor_worker()