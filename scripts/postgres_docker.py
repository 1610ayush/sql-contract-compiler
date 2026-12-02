"""A throwaway `postgres:16` in Docker, driven by `docker exec … psql --csv`; no Python driver needed."""
import csv
import io
import re
import shutil
import subprocess
import time
from pathlib import Path

IMAGE = "postgres:16"
NULL = "<NULL>"  # psql prints NULL and '' the same way in CSV, so NULL gets a marker no test value uses
SPEC_SQL = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "spec_data.sql"


class PostgresError(Exception):
    """psql exited non-zero; the message is Postgres's own error text."""


def spec_sql() -> str:
    """The spec DDL with `DOUBLE` renamed for Postgres; the fixture itself stays byte-for-byte."""
    text, renamed = re.subn(r"\bDOUBLE\b", "DOUBLE PRECISION", SPEC_SQL.read_text())
    if renamed != 1:
        raise RuntimeError(f"expected exactly one DOUBLE column in the spec DDL, found {renamed}")
    return text


def docker_running() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=15).returncode == 0
    except subprocess.TimeoutExpired:
        return False


class Postgres:
    def __init__(self, container: str):
        self.container = container

    @classmethod
    def start(cls, container: str) -> "Postgres":
        """Start the container and wait for TCP: the image's init server is socket-only, so TCP means init is done."""
        subprocess.run(["docker", "run", "-d", "--rm", "--name", container, "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                        IMAGE], check=True, capture_output=True, timeout=300)
        for _ in range(120):
            ready = subprocess.run(["docker", "exec", container, "psql", "-h", "127.0.0.1", "-U", "postgres",
                                    "-c", "SELECT 1"], capture_output=True)
            if ready.returncode == 0:
                return cls(container)
            time.sleep(0.5)
        stop(container)
        raise RuntimeError(f"{IMAGE} did not become ready")

    def psql(self, sql: str, database: str = "postgres") -> str:
        cmd = ["docker", "exec", "-i", self.container, "psql", "-U", "postgres", "-d", database, "-X", "-q",
               "--csv", "-v", "ON_ERROR_STOP=1", "-P", f"null={NULL}"]
        done = subprocess.run(cmd, input=sql, capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            raise PostgresError(done.stderr.strip())
        return done.stdout


def stop(container: str) -> None:
    subprocess.run(["docker", "rm", "-f", container], capture_output=True)


def cell(text: str):
    """CSV text -> Python value (NULL marker, t/f, numbers)."""
    if text == NULL:
        return None
    if text in ("t", "f"):
        return text == "t"
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.\d*(e[-+]?\d+)?|-?\d+e[-+]?\d+", text):
        return float(text)
    return text


def parse(output: str) -> tuple[list[str], list[tuple]] | None:
    """None for a statement with no result set (an INSERT prints nothing under `psql -q`)."""
    if not output:
        return None
    header, *rows = list(csv.reader(io.StringIO(output)))
    return header, [tuple(cell(c) for c in row) for row in rows]
