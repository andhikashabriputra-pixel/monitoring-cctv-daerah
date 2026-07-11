import sqlite3

DB_NAME = "monitor.db"

def init_db():
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            time TEXT,
            region TEXT,
            camera TEXT,
            connect_time REAL,
            fps REAL,
            status TEXT,
            reconnect INTEGER
        )
    """)

    conn.commit()
    conn.close()

def save(row):
    """
    row format:
    (time, region, camera, connect_time, fps, status, reconnect)
    """
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()

    cur.execute("""
        INSERT INTO log (time, region, camera, connect_time, fps, status, reconnect)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, row)

    conn.commit()
    conn.close()


# otomatis buat tabel saat file diimport
init_db()