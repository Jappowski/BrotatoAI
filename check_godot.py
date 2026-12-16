import socket
import subprocess
import sys
from pathlib import Path
from receiver import ADDRESS, frames, describe

with socket.socket() as server:
    server.bind(ADDRESS)
    server.listen(1)
    server.settimeout(8)
    proc = subprocess.Popen([sys.argv[1], "--no-window", "--path", str(Path(__file__).parent),
                             "-s", "res://tests/fixture.gd"])
    try:
        conn, _ = server.accept()
        with conn:
            conn.settimeout(5)
            rows = list(frames(conn))
        assert len(rows) >= 5
        for row in rows:
            assert row["wave"] == 3 and row["state"] == "wave"
            assert len(row["enemies"]) == 2
            assert row["enemies"][1]["x"] == 10
            assert row["players"][0]["hp"] == 18
            assert row["players"][0]["max_hp"] == 25
        print(len(rows), describe(rows[-1]))
    finally:
        if proc.poll() is None:
            proc.terminate()
