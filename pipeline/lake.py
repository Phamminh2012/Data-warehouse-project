"""Shared IO: Bronze (raw JSON in S3), Silver (PyIceberg writes), Gold (Trino SQL)."""
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import pyarrow as pa
from pyarrow import fs

ROOT = Path(__file__).resolve().parent.parent
BUCKET = "lakehouse"
S3_ENDPOINT = os.getenv("S3_ENDPOINT", "http://localhost:9000")
S3_KEY = os.getenv("S3_ACCESS_KEY", "lakeadmin")
S3_SECRET = os.getenv("S3_SECRET_KEY", "lakeadmin123")
CATALOG_URI = os.getenv("CATALOG_URI", "postgresql+psycopg2://lake:lake@localhost:5432/iceberg_catalog")
TRINO_HOST = os.getenv("TRINO_HOST", "localhost")
TRINO_PORT = int(os.getenv("TRINO_PORT", "8080"))


def seed(name: str) -> pd.DataFrame:
    return pd.read_csv(ROOT / "seeds" / f"{name}.csv")


# ---------- Bronze ----------

def _s3() -> fs.S3FileSystem:
    u = urlparse(S3_ENDPOINT)
    return fs.S3FileSystem(access_key=S3_KEY, secret_key=S3_SECRET, endpoint_override=u.netloc,
                           scheme=u.scheme, region="us-east-1", allow_bucket_creation=True)


def ensure_bucket() -> None:
    s3 = _s3()
    if s3.get_file_info(BUCKET).type == fs.FileType.NotFound:
        s3.create_dir(BUCKET)


def put_json(path: str, obj) -> None:
    with _s3().open_output_stream(f"{BUCKET}/{path}") as f:
        f.write(json.dumps(obj).encode())


def get_json(path: str):
    with _s3().open_input_stream(f"{BUCKET}/{path}") as f:
        return json.loads(f.read())


def exists(path: str) -> bool:
    return _s3().get_file_info(f"{BUCKET}/{path}").type != fs.FileType.NotFound


def bronze_files(prefix: str) -> list[tuple[str, str, str]]:
    """All (load_date, key, path) under bronze/<prefix>, oldest load first."""
    sel = fs.FileSelector(f"{BUCKET}/bronze/{prefix}", recursive=True, allow_not_found=True)
    out = []
    for info in _s3().get_file_info(sel):
        if info.type == fs.FileType.File:
            path = info.path.removeprefix(f"{BUCKET}/")
            load_date = path.split("load_date=")[1].split("/")[0]
            out.append((load_date, Path(path).stem, path))
    return sorted(out)


def latest_bronze(prefix: str) -> dict[str, str]:
    """key -> path of the newest load of that key (a key that failed today keeps yesterday's file)."""
    return {key: path for _, key, path in bronze_files(prefix)}


# ---------- Silver ----------

def catalog():
    from pyiceberg.catalog.sql import SqlCatalog
    return SqlCatalog("lakehouse", uri=CATALOG_URI, warehouse=f"s3://{BUCKET}/warehouse", **{
        "s3.endpoint": S3_ENDPOINT, "s3.access-key-id": S3_KEY, "s3.secret-access-key": S3_SECRET,
        "s3.region": "us-east-1", "s3.path-style-access": "true"})


def write_silver(name: str, df: pd.DataFrame) -> None:
    """Full overwrite: Bronze holds complete history per pull, so Silver is rebuilt, and
    every overwrite is a new Iceberg snapshot (time travel / CDC for free)."""
    data = pa.Table.from_pandas(df, preserve_index=False)
    cat = catalog()
    cat.create_namespace_if_not_exists("silver")
    table = cat.create_table_if_not_exists(f"silver.{name}", schema=data.schema)
    with table.update_schema() as update:
        update.union_by_name(data.schema)
    table.overwrite(data)


# ---------- Gold (Trino) ----------

def trino_query(sql: str) -> list[tuple]:
    import trino
    with trino.dbapi.connect(host=TRINO_HOST, port=TRINO_PORT, user="pipeline", catalog="iceberg") as conn:
        cur = conn.cursor()
        cur.execute(sql)
        return cur.fetchall()


def run_sql_file(path: Path) -> None:
    for stmt in path.read_text().split(";"):
        if any(line.strip() and not line.strip().startswith("--") for line in stmt.splitlines()):
            trino_query(stmt)
