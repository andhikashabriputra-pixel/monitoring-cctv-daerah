from flask import Blueprint, request
import sqlite3
import json
from collections import defaultdict
from datetime import datetime, timedelta

analytics_bp = Blueprint("analytics", __name__)

# =========================================
# LOAD CONFIG SENDIRI (independen dari dashboard.py)
# =========================================
with open("config.json", "r", encoding="utf-8") as f:
    _data = json.load(f)
    CONFIG = _data["camera"] if isinstance(_data, dict) and "camera" in _data else _data

camera_region = {cam["name"]: cam.get("region", "Lainnya") for cam in CONFIG}


# =========================================
# ANALITIK TRAFIK PER CCTV
# =========================================
def get_analytics_summary(days=7):
    """
    Ringkasan trafik tiap kamera dalam N hari terakhir:
    uptime %, rata-rata FPS, rata-rata waktu connect, total reconnect, dll.
    """
    conn = sqlite3.connect("monitor.db")
    conn.row_factory = sqlite3.Row

    try:
        batas = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")

        query = """
            SELECT
                camera,
                region,
                COUNT(*) AS total,
                SUM(CASE WHEN status='ONLINE'   THEN 1 ELSE 0 END) AS online,
                SUM(CASE WHEN status='UNSTABLE' THEN 1 ELSE 0 END) AS unstable,
                SUM(CASE WHEN status='OFFLINE'  THEN 1 ELSE 0 END) AS offline,
                SUM(CASE WHEN status='ERROR'    THEN 1 ELSE 0 END) AS error,
                AVG(CASE WHEN status='ONLINE' THEN fps END) AS avg_fps,
                AVG(connect_time) AS avg_connect,
                SUM(reconnect) AS total_reconnect,
                MAX(time) AS last_check
            FROM log
            WHERE time >= ?
            GROUP BY camera
        """

        rows = conn.execute(query, (batas,)).fetchall()

        result = {}
        for row in rows:
            d = dict(row)
            total = d["total"] or 0
            d["uptime_pct"] = round((d["online"] / total) * 100, 1) if total else 0.0
            d["avg_fps"] = round(d["avg_fps"], 2) if d["avg_fps"] is not None else 0.0
            d["avg_connect"] = round(d["avg_connect"], 2) if d["avg_connect"] is not None else 0.0
            d["total_reconnect"] = d["total_reconnect"] or 0
            result[d["camera"]] = d

        return result

    except Exception as e:
        print("[ANALYTICS ERROR]", e)
        return {}
    finally:
        conn.close()


def get_camera_history_series(camera_name, days=7, limit=500):
    """
    Deret waktu (time, fps, connect_time, status) untuk satu kamera,
    dipakai untuk grafik tren.
    """
    conn = sqlite3.connect("monitor.db")
    conn.row_factory = sqlite3.Row

    try:
        batas = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")

        rows = conn.execute("""
            SELECT time, fps, connect_time, status, reconnect
            FROM log
            WHERE camera = ? AND time >= ?
            ORDER BY time ASC
            LIMIT ?
        """, (camera_name, batas, limit)).fetchall()

        return [dict(r) for r in rows]

    except Exception as e:
        print("[ANALYTICS HISTORY ERROR]", e)
        return []
    finally:
        conn.close()


# =========================================
# ANALITIK - RINGKASAN SEMUA KAMERA
# =========================================
@analytics_bp.route("/analytics")
def analytics():

    days = request.args.get("days", "7")
    if days not in ["1", "7", "14", "30"]:
        days = "7"

    summary = get_analytics_summary(days=int(days))
    total_cam_all = len(CONFIG)

    # kelompokkan kamera per wilayah, urutan sama seperti dashboard utama
    region_groups = defaultdict(list)
    for cam in CONFIG:
        region_groups[cam.get("region", "Lainnya")].append(cam)

    preferred_order = ["Bantul", "Kulon Progo", "Gunungkidul", "Sleman", "Yogyakarta", "Public", "Lainnya"]
    ordered_region_groups = {}
    for region in preferred_order:
        if region in region_groups:
            ordered_region_groups[region] = region_groups[region]
    for region, cams in region_groups.items():
        if region not in ordered_region_groups:
            ordered_region_groups[region] = cams

    # hitung rata-rata uptime keseluruhan untuk kartu ringkasan atas
    all_uptimes = [summary[c["name"]]["uptime_pct"] for c in CONFIG if c["name"] in summary]
    avg_uptime_all = round(sum(all_uptimes) / len(all_uptimes), 1) if all_uptimes else 0.0
    total_reconnect_all = sum(summary.get(c["name"], {}).get("total_reconnect", 0) for c in CONFIG)
    cams_with_data = len(all_uptimes)

    # cari kamera paling bermasalah (uptime terendah, minimal ada data)
    worst_cams = sorted(
        [(name, s) for name, s in summary.items() if s["total"] > 0],
        key=lambda x: x[1]["uptime_pct"]
    )[:5]

    worst_html = ""
    if worst_cams:
        for name, s in worst_cams:
            worst_html += f"""
            <tr onclick="window.location='/analytics/{name}?days={days}'">
                <td style="text-align:left;">{name}</td>
                <td>{s['region']}</td>
                <td style="color:var(--red); font-weight:700;">{s['uptime_pct']}%</td>
                <td>{s['total_reconnect']}</td>
            </tr>
            """
    else:
        worst_html = '<tr><td colspan="4">Belum ada data pada rentang waktu ini.</td></tr>'

    # baris tabel utama per kamera
    rows_html = ""
    for region, cams in ordered_region_groups.items():
        rows_html += f'<tr class="region-row"><td colspan="8">{region}</td></tr>'

        for cam in cams:
            name = cam["name"]
            s = summary.get(name)

            if s is None or s["total"] == 0:
                rows_html += f"""
                <tr onclick="window.location='/analytics/{name}?days={days}'">
                    <td style="text-align:left;">{name}</td>
                    <td>-</td>
                    <td>-</td>
                    <td>-</td>
                    <td>-</td>
                    <td>-</td>
                    <td>-</td>
                </tr>
                """
                continue

            uptime = s["uptime_pct"]

            if uptime >= 95:
                uptime_color = "var(--green)"
            elif uptime >= 80:
                uptime_color = "var(--amber)"
            else:
                uptime_color = "var(--red)"

            rows_html += f"""
            <tr onclick="window.location='/analytics/{name}?days={days}'">
                <td style="text-align:left;">{name}</td>
                <td>
                    <div class="uptime-bar">
                        <div class="uptime-fill" style="width:{uptime}%;background:{uptime_color};"></div>
                    </div>
                    <span style="color:{uptime_color};font-weight:700;">{uptime}%</span>
                </td>
                <td>{s['avg_fps']}</td>
                <td>{s['avg_connect']}s</td>
                <td>{s['total_reconnect']}</td>
                <td>{s['total']}</td>
                <td style="font-size:12px;color:var(--text-muted);">{s['last_check']}</td>
            </tr>
            """

    html = f"""
    <html>
    <head>
        <title>Analitik Trafik CCTV</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            :root {{
                --navy-900: #0f172a;
                --navy-700: #1e3a8a;
                --blue-600: #2563eb;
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
                --radius-sm: 8px;
                --shadow-sm: 0 2px 8px rgba(15,23,42,.06);
                --shadow-md: 0 8px 20px rgba(15,23,42,.08);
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

            .header-actions {{ display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }}

            .btn-back {{
                background: rgba(255,255,255,.12);
                color: white;
                padding: 10px 16px;
                border-radius: var(--radius-sm);
                text-decoration: none;
                font-size: 13px;
                font-weight: 600;
            }}

            .btn-back:hover {{ background: rgba(255,255,255,.22); }}

            .range-select select {{
                padding: 8px 12px;
                border-radius: var(--radius-sm);
                border: none;
                font-size: 13px;
                cursor: pointer;
            }}

            .container {{ padding: 28px 32px 48px; }}

            .summary {{
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
                gap: 18px;
                margin-bottom: 32px;
            }}

            .summary-card {{
                background: var(--surface);
                border-radius: var(--radius-lg);
                padding: 20px 22px;
                box-shadow: var(--shadow-sm);
                border-top: 4px solid var(--blue-600);
            }}

            .summary-card h3 {{
                margin: 0;
                color: var(--text-muted);
                font-size: 12.5px;
                font-weight: 600;
                text-transform: uppercase;
                letter-spacing: .04em;
            }}

            .summary-card p {{ margin: 10px 0 0; font-size: 30px; font-weight: 700; line-height: 1; }}

            .section-title {{
                font-size: 20px;
                font-weight: 700;
                color: var(--navy-900);
                margin: 36px 0 16px;
            }}

            .panel {{
                background: var(--surface);
                border-radius: var(--radius-lg);
                box-shadow: var(--shadow-sm);
                overflow: auto;
            }}

            table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}

            thead {{ position: sticky; top: 0; background: var(--navy-700); }}

            th {{ color: white; padding: 12px 10px; font-size: 12.5px; text-align: center; }}

            td {{ padding: 10px; text-align: center; border-bottom: 1px solid var(--border); }}

            tbody tr:not(.region-row) {{ cursor: pointer; }}
            tbody tr:not(.region-row):hover {{ background: #dbeafe; }}

            .region-row td {{
                text-align: left;
                background: #f1f5f9;
                font-weight: 700;
                color: var(--navy-900);
                padding: 8px 12px;
            }}

            .uptime-bar {{
                width: 100%;
                height: 6px;
                background: #e2e8f0;
                border-radius: 4px;
                overflow: hidden;
                margin-bottom: 4px;
            }}

            .uptime-fill {{ height: 100%; border-radius: 4px; }}

            @media (max-width: 768px) {{
                .header {{ padding: 18px 20px; }}
                .container {{ padding: 20px 18px 36px; }}
                .summary {{ grid-template-columns: repeat(2, 1fr); }}
            }}
        </style>
    </head>
    <body>
        <div class="header">
            <div>
                <h1>Analitik Trafik CCTV</h1>
                <p>Ringkasan uptime, FPS, dan koneksi tiap kamera</p>
            </div>
            <div class="header-actions">
                <div class="range-select">
                    <select onchange="window.location='/analytics?days='+this.value">
                        <option value="1" {"selected" if days=="1" else ""}>24 Jam Terakhir</option>
                        <option value="7" {"selected" if days=="7" else ""}>7 Hari Terakhir</option>
                        <option value="14" {"selected" if days=="14" else ""}>14 Hari Terakhir</option>
                        <option value="30" {"selected" if days=="30" else ""}>30 Hari Terakhir</option>
                    </select>
                </div>
                <a href="/" class="btn-back">&larr; Kembali ke Dashboard</a>
            </div>
        </div>

        <div class="container">
            <div class="summary">
                <div class="summary-card">
                    <h3>Kamera Termonitor</h3>
                    <p>{cams_with_data} / {total_cam_all}</p>
                </div>
                <div class="summary-card">
                    <h3>Rata-rata Uptime</h3>
                    <p style="color:{'var(--green)' if avg_uptime_all>=90 else 'var(--amber)' if avg_uptime_all>=75 else 'var(--red)'};">{avg_uptime_all}%</p>
                </div>
                <div class="summary-card">
                    <h3>Total Reconnect</h3>
                    <p style="color:var(--purple);">{total_reconnect_all}</p>
                </div>
            </div>

            <h2 class="section-title">5 Kamera Paling Bermasalah</h2>
            <div class="panel">
                <table>
                    <thead>
                        <tr>
                            <th style="text-align:left;">Kamera</th>
                            <th>Wilayah</th>
                            <th>Uptime</th>
                            <th>Reconnect</th>
                        </tr>
                    </thead>
                    <tbody>
                        {worst_html}
                    </tbody>
                </table>
            </div>

            <h2 class="section-title">Trafik per Kamera</h2>
            <div class="panel">
                <table>
                    <thead>
                        <tr>
                            <th style="text-align:left;">Kamera</th>
                            <th>Uptime</th>
                            <th>Avg FPS</th>
                            <th>Avg Connect</th>
                            <th>Reconnect</th>
                            <th>Total Cek</th>
                            <th>Cek Terakhir</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows_html}
                    </tbody>
                </table>
            </div>
        </div>
    </body>
    </html>
    """
    return html


# =========================================
# ANALITIK - DETAIL PER KAMERA
# =========================================
@analytics_bp.route("/analytics/<camera_name>")
def analytics_detail(camera_name):

    days = request.args.get("days", "7")
    if days not in ["1", "7", "14", "30"]:
        days = "7"

    region = camera_region.get(camera_name, "Lainnya")

    summary = get_analytics_summary(days=int(days))
    stat = summary.get(camera_name, {})

    total = stat.get("total", 0)
    online = stat.get("online", 0)
    unstable = stat.get("unstable", 0)
    offline = stat.get("offline", 0)
    error = stat.get("error", 0)
    uptime = stat.get("uptime_pct", 0.0)
    avg_fps = stat.get("avg_fps", 0.0)
    avg_connect = stat.get("avg_connect", 0.0)
    total_reconnect = stat.get("total_reconnect", 0)
    last_check = stat.get("last_check", "-")

    series = get_camera_history_series(camera_name, days=int(days), limit=500)

    labels_json = json.dumps([row["time"] for row in series])
    fps_json = json.dumps([row["fps"] for row in series])
    connect_json = json.dumps([row["connect_time"] for row in series])

    status_colors = {"ONLINE": "#16a34a", "UNSTABLE": "#f59e0b", "OFFLINE": "#dc2626", "ERROR": "#7c3aed"}

    if uptime >= 95:
        uptime_color = "var(--green)"
    elif uptime >= 80:
        uptime_color = "var(--amber)"
    else:
        uptime_color = "var(--red)"

    if total == 0:
        empty_notice = "<p style='color:var(--text-muted);'>Belum ada data monitoring untuk kamera ini pada rentang waktu yang dipilih.</p>"
    else:
        empty_notice = ""

    html = f"""
    <html>
    <head>
        <title>Analitik - {camera_name}</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <script src="/static/vendor/chart.min.js"></script>
        <style>
            :root {{
                --navy-900: #0f172a;
                --navy-700: #1e3a8a;
                --blue-600: #2563eb;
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
                --radius-sm: 8px;
                --shadow-sm: 0 2px 8px rgba(15,23,42,.06);
                --shadow-md: 0 8px 20px rgba(15,23,42,.08);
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

            .header h1 {{ margin: 0; font-size: 22px; font-weight: 700; }}
            .header p {{ margin: 6px 0 0; color: #cbd5f5; font-size: 13px; }}

            .header-actions {{ display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }}

            .btn-back {{
                background: rgba(255,255,255,.12);
                color: white;
                padding: 10px 16px;
                border-radius: var(--radius-sm);
                text-decoration: none;
                font-size: 13px;
                font-weight: 600;
            }}

            .btn-back:hover {{ background: rgba(255,255,255,.22); }}

            .range-select select {{
                padding: 8px 12px;
                border-radius: var(--radius-sm);
                border: none;
                font-size: 13px;
                cursor: pointer;
            }}

            .container {{ padding: 28px 32px 48px; }}

            .summary {{
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
                gap: 18px;
                margin-bottom: 32px;
            }}

            .summary-card {{
                background: var(--surface);
                border-radius: var(--radius-lg);
                padding: 18px 20px;
                box-shadow: var(--shadow-sm);
                border-top: 4px solid var(--blue-600);
            }}

            .summary-card h3 {{
                margin: 0;
                color: var(--text-muted);
                font-size: 12px;
                font-weight: 600;
                text-transform: uppercase;
                letter-spacing: .04em;
            }}

            .summary-card p {{ margin: 8px 0 0; font-size: 26px; font-weight: 700; line-height: 1; }}

            .section-title {{ font-size: 18px; font-weight: 700; color: var(--navy-900); margin: 32px 0 16px; }}

            .chart-grid {{
                display: grid;
                grid-template-columns: 2fr 1fr;
                gap: 20px;
            }}

            .panel {{
                background: var(--surface);
                border-radius: var(--radius-lg);
                box-shadow: var(--shadow-sm);
                padding: 20px;
            }}

            .panel h3 {{ margin: 0 0 14px; font-size: 14px; color: var(--navy-900); }}

            @media (max-width: 900px) {{
                .chart-grid {{ grid-template-columns: 1fr; }}
            }}

            @media (max-width: 768px) {{
                .header {{ padding: 18px 20px; }}
                .container {{ padding: 20px 18px 36px; }}
                .summary {{ grid-template-columns: repeat(2, 1fr); }}
            }}
        </style>
    </head>
    <body>
        <div class="header">
            <div>
                <h1>{camera_name}</h1>
                <p>Wilayah : {region} &middot; Cek terakhir : {last_check}</p>
            </div>
            <div class="header-actions">
                <div class="range-select">
                    <select onchange="window.location='/analytics/{camera_name}?days='+this.value">
                        <option value="1" {"selected" if days=="1" else ""}>24 Jam Terakhir</option>
                        <option value="7" {"selected" if days=="7" else ""}>7 Hari Terakhir</option>
                        <option value="14" {"selected" if days=="14" else ""}>14 Hari Terakhir</option>
                        <option value="30" {"selected" if days=="30" else ""}>30 Hari Terakhir</option>
                    </select>
                </div>
                <a href="/analytics?days={days}" class="btn-back">&larr; Kembali ke Analitik</a>
            </div>
        </div>

        <div class="container">
            {empty_notice}

            <div class="summary">
                <div class="summary-card">
                    <h3>Uptime</h3>
                    <p style="color:{uptime_color};">{uptime}%</p>
                </div>
                <div class="summary-card">
                    <h3>Rata-rata FPS</h3>
                    <p>{avg_fps}</p>
                </div>
                <div class="summary-card">
                    <h3>Rata-rata Connect</h3>
                    <p>{avg_connect}s</p>
                </div>
                <div class="summary-card">
                    <h3>Total Reconnect</h3>
                    <p style="color:var(--purple);">{total_reconnect}</p>
                </div>
                <div class="summary-card">
                    <h3>Total Pengecekan</h3>
                    <p>{total}</p>
                </div>
            </div>

            <h2 class="section-title">Tren Trafik</h2>
            <div class="chart-grid">
                <div class="panel">
                    <h3>FPS &amp; Waktu Connect dari Waktu ke Waktu</h3>
                    <canvas id="trendChart" height="110"></canvas>
                </div>
                <div class="panel">
                    <h3>Distribusi Status</h3>
                    <canvas id="statusChart" height="180"></canvas>
                </div>
            </div>
        </div>

        <script>
            const labels = {labels_json};
            const fpsData = {fps_json};
            const connectData = {connect_json};

            if (typeof Chart === 'undefined') {{
                // Chart.js gagal dimuat (biasanya karena file static/vendor/chart.min.js
                // belum ada di folder project). Tampilkan pesan supaya jelas, bukan kosong diam-diam.
                const notice = '<div style="padding:24px;text-align:center;color:#dc2626;font-size:13px;">'
                    + 'Grafik gagal dimuat: file <code>static/vendor/chart.min.js</code> tidak ditemukan.<br>'
                    + 'Pastikan folder <code>static/vendor/</code> ada di samping <code>dashboard.py</code>.'
                    + '</div>';
                document.getElementById('trendChart').outerHTML = notice;
                document.getElementById('statusChart').outerHTML = notice;
            }} else {{

            new Chart(document.getElementById('trendChart'), {{
                type: 'line',
                data: {{
                    labels: labels,
                    datasets: [
                        {{
                            label: 'FPS',
                            data: fpsData,
                            borderColor: '#2563eb',
                            backgroundColor: 'rgba(37,99,235,.08)',
                            tension: 0.25,
                            pointRadius: 0,
                            yAxisID: 'y'
                        }},
                        {{
                            label: 'Connect Time (s)',
                            data: connectData,
                            borderColor: '#f59e0b',
                            backgroundColor: 'rgba(245,158,11,.08)',
                            tension: 0.25,
                            pointRadius: 0,
                            yAxisID: 'y1'
                        }}
                    ]
                }},
                options: {{
                    responsive: true,
                    interaction: {{ mode: 'index', intersect: false }},
                    scales: {{
                        x: {{ display: labels.length <= 40, ticks: {{ maxRotation: 0, autoSkip: true }} }},
                        y: {{ type: 'linear', position: 'left', title: {{ display: true, text: 'FPS' }} }},
                        y1: {{ type: 'linear', position: 'right', title: {{ display: true, text: 'Detik' }}, grid: {{ drawOnChartArea: false }} }}
                    }},
                    plugins: {{ legend: {{ position: 'bottom' }} }}
                }}
            }});

            new Chart(document.getElementById('statusChart'), {{
                type: 'doughnut',
                data: {{
                    labels: ['Online', 'Unstable', 'Offline', 'Error'],
                    datasets: [{{
                        data: [{online}, {unstable}, {offline}, {error}],
                        backgroundColor: ['#16a34a', '#f59e0b', '#dc2626', '#7c3aed']
                    }}]
                }},
                options: {{
                    responsive: true,
                    plugins: {{ legend: {{ position: 'bottom' }} }}
                }}
            }});

            }}
        </script>
    </body>
    </html>
    """
    return html