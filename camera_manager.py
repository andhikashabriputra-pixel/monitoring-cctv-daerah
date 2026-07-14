"""
camera_manager.py
==================
Modul untuk KELOLA CCTV (tambah + hapus), dipisah dari dashboard.py
supaya file utama tidak makin panjang.

Cara pakai di dashboard.py:

    from camera_manager import camera_bp, init_camera_manager

    init_camera_manager(CONFIG, camera_region, camera_url, SNAPSHOT_DIR)
    app.register_blueprint(camera_bp)

PENTING: CONFIG, camera_region, camera_url dikirim sebagai REFERENSI
(bukan disalin), jadi begitu ada CCTV ditambah/dihapus lewat halaman ini,
dashboard.py (halaman utama) otomatis ikut ter-update tanpa perlu
restart server.

Route yang disediakan (URL SAMA seperti sebelumnya, jadi tombol
"+ Tambah CCTV" di dashboard.py tidak perlu diubah):
    /add_camera                   -> GET  : halaman tambah + daftar CCTV
                                      POST : proses tambah CCTV baru
    /delete_camera/<camera_name>  -> POST : hapus satu CCTV
"""

from flask import Blueprint, request, jsonify, redirect
import json
import os
import sqlite3
from collections import defaultdict

camera_bp = Blueprint("camera_manager", __name__)

CONFIG_PATH = "config.json"
DB_PATH = "monitor.db"

REGION_OPTIONS = ["Bantul", "Yogyakarta", "Sleman", "Gunungkidul", "Kulon Progo", "Public"]
PREFERRED_ORDER = REGION_OPTIONS + ["Lainnya"]

# Diisi lewat init_camera_manager() dari dashboard.py, supaya modul ini
# bekerja di atas OBJECT PYTHON YANG SAMA dengan dashboard.py (list & dict
# yang sama persis di memori), bukan salinan terpisah. Dengan begitu
# perubahan di sini otomatis kelihatan di dashboard.py juga.
_state = {
    "CONFIG": None,
    "camera_region": None,
    "camera_url": None,
    "SNAPSHOT_DIR": "snapshots",
}


def init_camera_manager(config_list, camera_region_map, camera_url_map, snapshot_dir="snapshots"):
    _state["CONFIG"] = config_list
    _state["camera_region"] = camera_region_map
    _state["camera_url"] = camera_url_map
    _state["SNAPSHOT_DIR"] = snapshot_dir


# =========================================
# HELPER BACA / TULIS config.json
# =========================================
def _read_config_raw():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    cameras = data["camera"] if isinstance(data, dict) and "camera" in data else data
    return data, cameras


def _write_config_raw(data):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)


# =========================================
# HALAMAN KELOLA CCTV (TAMBAH + DAFTAR + HAPUS)
# =========================================
@camera_bp.route("/add_camera", methods=["GET", "POST"])
def add_camera():

    error_message = None

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        region = request.form.get("region", "").strip()
        url = request.form.get("url", "").strip()

        if not name or not region or not url:
            error_message = "Semua kolom wajib diisi."
        else:
            data, cameras = _read_config_raw()

            if any(cam["name"].lower() == name.lower() for cam in cameras):
                error_message = f'Nama CCTV "{name}" sudah dipakai. Gunakan nama lain.'
            else:
                new_cam = {"name": name, "region": region, "url": url, "enabled": True}
                cameras.append(new_cam)
                _write_config_raw(data)

                # sinkronkan ke state yang dipakai dashboard.py (referensi yang sama)
                if _state["CONFIG"] is not None:
                    _state["CONFIG"].append(new_cam)
                    _state["camera_region"][name] = region
                    _state["camera_url"][name] = url

                return redirect(f"/add_camera?added={name}")

    # ============ Ambil daftar CCTV terbaru untuk ditampilkan ============
    _, cameras = _read_config_raw()

    region_groups = defaultdict(list)
    for cam in cameras:
        region_groups[cam.get("region", "Lainnya")].append(cam)

    ordered_regions = [r for r in PREFERRED_ORDER if r in region_groups]
    for r in region_groups:
        if r not in ordered_regions:
            ordered_regions.append(r)

    list_html = ""
    if not cameras:
        list_html = '<p class="empty-notice">Belum ada CCTV yang terdaftar.</p>'
    else:
        for region in ordered_regions:
            list_html += f'<div class="region-label">{region}</div>'
            for cam in region_groups[region]:
                cam_name = cam["name"]
                enabled = cam.get("enabled", True)
                badge = (
                    '<span class="status-pill on">Aktif</span>'
                    if enabled else
                    '<span class="status-pill off">Nonaktif</span>'
                )
                list_html += f"""
                <div class="camera-row">
                    <div class="camera-row-info">
                        <div class="camera-row-name">{cam_name}</div>
                        <div class="camera-row-url">{cam['url']}</div>
                    </div>
                    {badge}
                    <button
                        type="button"
                        class="btn-delete"
                        onclick="deleteCamera('{cam_name}')"
                    >Hapus</button>
                </div>
                """

    error_html = f'<div class="error-box">{error_message}</div>' if error_message else ""

    region_options_html = "".join(f"<option>{r}</option>" for r in REGION_OPTIONS)

    # Nama kamera yang baru ditambah/dihapus (dari redirect), dipakai untuk
    # menampilkan toast otomatis begitu halaman ini dimuat.
    added_name = request.args.get("added", "")
    deleted_name = request.args.get("deleted", "")
    added_name_json = json.dumps(added_name)
    deleted_name_json = json.dumps(deleted_name)

    html = f"""
    <html>
    <head>
        <title>Kelola CCTV</title>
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
                --red: #dc2626;
                --radius-lg: 16px;
                --radius-sm: 8px;
                --shadow-sm: 0 2px 8px rgba(15, 23, 42, .06);
                --shadow-md: 0 8px 20px rgba(15, 23, 42, .08);
            }}

            * {{ box-sizing: border-box; }}

            body {{
                margin: 0;
                font-family: "Segoe UI", Tahoma, Geneva, Verdana, sans-serif;
                background: var(--bg);
                color: var(--text);
            }}

            .header {{
                background: linear-gradient(90deg, var(--navy-900), var(--navy-700));
                color: white;
                padding: 24px 32px;
                box-shadow: var(--shadow-md);
                display: flex;
                justify-content: space-between;
                align-items: center;
                flex-wrap: wrap;
                gap: 16px;
            }}

            .header h1 {{ margin: 0; font-size: 24px; font-weight: 700; }}
            .header p {{ margin: 6px 0 0; color: #cbd5f5; font-size: 13px; }}

            .btn-back {{
                background: rgba(255, 255, 255, .12);
                color: white;
                padding: 10px 16px;
                border-radius: var(--radius-sm);
                text-decoration: none;
                font-size: 13px;
                font-weight: 600;
            }}

            .btn-back:hover {{ background: rgba(255, 255, 255, .22); }}

            .container {{ padding: 28px 32px 48px; }}

            .grid {{
                display: grid;
                grid-template-columns: 380px 1fr;
                gap: 22px;
                align-items: start;
            }}

            .panel {{
                background: var(--surface);
                border-radius: var(--radius-lg);
                box-shadow: var(--shadow-sm);
                padding: 24px;
            }}

            .panel h2 {{
                margin: 0 0 18px;
                font-size: 17px;
                color: var(--navy-900);
            }}

            label {{
                font-weight: 600;
                font-size: 13px;
                display: block;
                margin-top: 14px;
                color: var(--text);
            }}

            input, select {{
                width: 100%;
                padding: 10px 12px;
                margin-top: 6px;
                border: 1px solid var(--border);
                border-radius: var(--radius-sm);
                font-size: 14px;
                font-family: inherit;
            }}

            input:focus, select:focus {{
                outline: none;
                border-color: var(--blue-600);
            }}

            button[type="submit"] {{
                width: 100%;
                margin-top: 22px;
                padding: 12px;
                border: none;
                border-radius: var(--radius-sm);
                background: var(--blue-600);
                color: white;
                font-size: 15px;
                font-weight: 600;
                cursor: pointer;
                transition: background .2s ease;
            }}

            button[type="submit"]:hover {{ background: var(--blue-700); }}

            .error-box {{
                margin-top: 16px;
                background: #fef2f2;
                border: 1px solid #fecaca;
                color: var(--red);
                padding: 10px 14px;
                border-radius: var(--radius-sm);
                font-size: 13px;
            }}

            .empty-notice {{
                color: var(--text-muted);
                font-size: 13.5px;
            }}

            .region-label {{
                font-size: 12.5px;
                font-weight: 700;
                text-transform: uppercase;
                letter-spacing: .04em;
                color: var(--text-muted);
                margin: 18px 0 8px;
            }}

            .region-label:first-child {{ margin-top: 0; }}

            .camera-row {{
                display: flex;
                align-items: center;
                gap: 12px;
                padding: 12px 14px;
                border: 1px solid var(--border);
                border-radius: var(--radius-sm);
                margin-bottom: 8px;
            }}

            .camera-row-info {{ flex: 1; min-width: 0; }}

            .camera-row-name {{
                font-weight: 600;
                font-size: 14px;
                color: var(--navy-900);
            }}

            .camera-row-url {{
                font-size: 12px;
                color: var(--text-muted);
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
            }}

            .status-pill {{
                flex-shrink: 0;
                font-size: 11px;
                font-weight: 700;
                text-transform: uppercase;
                padding: 4px 10px;
                border-radius: 20px;
                color: white;
            }}

            .status-pill.on {{ background: var(--green); }}
            .status-pill.off {{ background: #94a3b8; }}

            .btn-delete {{
                flex-shrink: 0;
                background: var(--red);
                color: white;
                border: none;
                padding: 8px 14px;
                border-radius: var(--radius-sm);
                font-size: 12.5px;
                font-weight: 600;
                cursor: pointer;
                transition: background .2s ease;
            }}

            .btn-delete:hover {{ background: #b91c1c; }}
            .btn-delete:disabled {{ opacity: .6; cursor: default; }}

            .list-scroll {{
                max-height: 640px;
                overflow-y: auto;
                padding-right: 4px;
            }}

            @media (max-width: 900px) {{
                .grid {{ grid-template-columns: 1fr; }}
            }}

            @media (max-width: 768px) {{
                .header {{ padding: 18px 20px; }}
                .container {{ padding: 20px 18px 36px; }}
                .camera-row {{ flex-wrap: wrap; }}
            }}
        </style>
    </head>
    <body>
        <div class="header">
            <div>
                <h1>Kelola CCTV</h1>
                <p>Tambah CCTV baru atau hapus yang sudah tidak dipakai</p>
            </div>
            <a href="/" class="btn-back">&larr; Kembali ke Dashboard</a>
        </div>

        <div class="container">
            <div class="grid">
                <div class="panel">
                    <h2>Tambah CCTV Baru</h2>

                    {error_html}

                    <form method="POST" action="/add_camera">
                        <label>Nama CCTV</label>
                        <input
                            type="text"
                            name="name"
                            required
                            placeholder="Contoh : CCTV Malioboro"
                        >

                        <label>Region</label>
                        <select name="region" required>
                            <option value="">-- Pilih Region --</option>
                            {region_options_html}
                        </select>

                        <label>RTMP URL</label>
                        <input
                            type="text"
                            name="url"
                            required
                            placeholder="rtmp://..."
                        >

                        <button type="submit">Simpan CCTV</button>
                    </form>
                </div>

                <div class="panel">
                    <h2>Daftar CCTV ({len(cameras)})</h2>
                    <div class="list-scroll">
                        {list_html}
                    </div>
                </div>
            </div>
        </div>

        <script>
            // Tampilkan toast otomatis (tanpa perlu klik OK) kalau halaman ini
            // dibuka setelah proses tambah/hapus CCTV berhasil.
            (function () {{
                const addedName = {added_name_json};
                const deletedName = {deleted_name_json};

                if (addedName) {{
                    UIToast('CCTV "' + addedName + '" berhasil ditambahkan.', 'success');
                }}
                if (deletedName) {{
                    UIToast('CCTV "' + deletedName + '" berhasil dihapus.', 'success');
                }}

                // bersihkan ?added=...&deleted=... dari URL biar kalau di-refresh
                // toast-nya tidak muncul lagi berulang-ulang
                if (addedName || deletedName) {{
                    const cleanUrl = window.location.pathname;
                    window.history.replaceState({{}}, '', cleanUrl);
                }}
            }})();

            async function deleteCamera(name) {{
                const confirmed = await UIConfirm(
                    'Hapus CCTV ini?',
                    'CCTV "' + name + '" akan dihapus.\\nHistori datanya juga akan ikut terhapus dan tidak bisa dikembalikan.',
                    {{ confirmLabel: 'Ya, Hapus', cancelLabel: 'Batal', danger: true }}
                );

                if (!confirmed) {{
                    return;
                }}

                const btn = event.target;
                btn.disabled = true;
                btn.textContent = 'Menghapus...';

                fetch('/delete_camera/' + encodeURIComponent(name), {{ method: 'POST' }})
                    .then(res => res.json())
                    .then(data => {{
                        if (data.success) {{
                            window.location.href = '/add_camera?deleted=' + encodeURIComponent(name);
                        }} else {{
                            UIToast('Gagal menghapus: ' + (data.error || 'unknown error'), 'error');
                            btn.disabled = false;
                            btn.textContent = 'Hapus';
                        }}
                    }})
                    .catch(err => {{
                        UIToast('Gagal menghubungi server: ' + err, 'error');
                        btn.disabled = false;
                        btn.textContent = 'Hapus';
                    }});
            }}
        </script>
    </body>
    </html>
    """
    return html


# =========================================
# HAPUS SATU CCTV
# =========================================
@camera_bp.route("/delete_camera/<camera_name>", methods=["POST"])
def delete_camera(camera_name):
    try:
        data, cameras = _read_config_raw()

        new_cameras = [c for c in cameras if c["name"] != camera_name]

        if len(new_cameras) == len(cameras):
            return jsonify({"success": False, "error": "Kamera tidak ditemukan"}), 404

        if isinstance(data, dict) and "camera" in data:
            data["camera"] = new_cameras
        else:
            data = new_cameras

        _write_config_raw(data)

        # sinkronkan ke state yang dipakai dashboard.py (referensi yang sama,
        # jadi halaman dashboard utama langsung ikut update tanpa restart)
        if _state["CONFIG"] is not None:
            _state["CONFIG"][:] = [c for c in _state["CONFIG"] if c["name"] != camera_name]
            _state["camera_region"].pop(camera_name, None)
            _state["camera_url"].pop(camera_name, None)

        # hapus file snapshot kamera ini kalau ada
        try:
            snap_path = os.path.join(_state["SNAPSHOT_DIR"], f"{camera_name}.jpg")
            if os.path.isfile(snap_path):
                os.remove(snap_path)
        except Exception as e:
            print(f"[DELETE CAMERA] Gagal hapus file snapshot {camera_name}: {e}")

        # hapus histori monitoring kamera ini dari database
        try:
            conn = sqlite3.connect(DB_PATH)
            conn.execute("DELETE FROM log WHERE camera = ?", (camera_name,))
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[DELETE CAMERA] Gagal hapus histori log {camera_name}: {e}")

        return jsonify({"success": True, "camera": camera_name})

    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500