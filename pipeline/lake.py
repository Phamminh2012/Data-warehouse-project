"""Shared IO: Bronze (raw JSON in S3), Silver (PyIceberg writes), Gold (Trino SQL)."""
import json
import os
import re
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


class NonRetryable(RuntimeError):
    """A failure that retrying cannot fix (quota, bad key, failed data quality). The DAGs fail without retry."""


SECRET_ENV = ("AV_API_KEY", "FRED_API_KEY", "TELEGRAM_BOT_TOKEN")


def redact(text: str) -> str:
    """Remove our keys from anything that reaches a log or an alert. The known values are replaced first,
    because a provider may quote the key back in its own error text rather than in a URL: Alpha Vantage
    answers an exhausted quota with "we have detected your API key as <KEY>". The apikey= pattern stays
    as a second line of defence for a key that is not in the environment."""
    for name in SECRET_ENV:
        secret = os.environ.get(name, "").strip()
        if len(secret) >= 8:  # short values would match ordinary words
            text = text.replace(secret, "***")
    return re.sub(r"(api_?key=)[^&\s'\"]+", r"\1***", text, flags=re.I)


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


def _files(prefix: str) -> list[str]:
    sel = fs.FileSelector(f"{BUCKET}/{prefix}", recursive=True, allow_not_found=True)
    return [i.path.removeprefix(f"{BUCKET}/") for i in _s3().get_file_info(sel) if i.type == fs.FileType.File]


def mark_complete(source: str, load_date: str) -> None:
    """Written last by each extract: Silver only reads loads that finished."""
    put_json(f"bronze/{source}/_complete/{load_date}.json", {"load_date": load_date})


def mark_existing_complete() -> None:
    """One-time upgrade: trust every load that existed before completion markers were introduced."""
    for source in ("alpha_vantage", "sec", "fred"):
        for d in {p.split("load_date=")[1].split("/")[0] for p in _files(f"bronze/{source}") if "load_date=" in p}:
            mark_complete(source, d)


def bronze_files(prefix: str) -> list[tuple[str, str, str]]:
    """All (load_date, key, path) under bronze/<prefix> from complete loads only, oldest load first."""
    done = {Path(p).stem for p in _files(f"bronze/{prefix.split('/')[0]}/_complete")}
    out = []
    for path in _files(f"bronze/{prefix}"):
        load_date = path.split("load_date=")[1].split("/")[0]
        if load_date in done:
            out.append((load_date, Path(path).stem, path))
    return sorted(out)


def latest_bronze(prefix: str) -> dict[str, str]:
    """key -> path of the newest complete load of that key."""
    return {key: path for _, key, path in bronze_files(prefix)}


def backup(dest: str) -> None:
    """Copy the whole bucket (Bronze history + Iceberg data/metadata) to a local folder. See backup.sh."""
    fs.copy_files(BUCKET, dest, source_filesystem=_s3(), destination_filesystem=fs.LocalFileSystem())


def restore(src: str) -> None:
    ensure_bucket()
    fs.copy_files(src, BUCKET, source_filesystem=fs.LocalFileSystem(), destination_filesystem=_s3())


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


def snapshots(tables: list[str]) -> dict[str, int | None]:
    """Current snapshot of each 'schema.table' (None if it does not exist yet), to roll back to."""
    out = {}
    for t in tables:
        schema, name = t.split(".")
        try:
            rows = trino_query(f'SELECT snapshot_id FROM iceberg.{schema}."{name}$refs" WHERE name = \'main\'')
            out[t] = rows[0][0] if rows else None
        except Exception:  # table does not exist yet
            out[t] = None
    return out


def rollback(snaps: dict[str, int | None]) -> None:
    """Restore the data of each table to its snapshot. Iceberg keeps the newest schema, so a column added by
    the rolled-back write reads as NULL. Tables that did not exist before are left as they are."""
    for t, snap in snaps.items():
        if snap is not None:
            trino_query(f"ALTER TABLE iceberg.{t} EXECUTE rollback_to_snapshot({snap})")


def run_sql_file(path: Path) -> None:
    for stmt in path.read_text().split(";"):
        if any(line.strip() and not line.strip().startswith("--") for line in stmt.splitlines()):
            trino_query(stmt)
