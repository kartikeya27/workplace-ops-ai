"""Read-only, performance-project dependency probes."""
import os
from pathlib import Path
from time import time
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import psycopg
import redis
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

def postgres(tenant):
    label = f'tenant="{tenant}"'
    start = perf_counter()
    try:
        with psycopg.connect(os.environ["OPS_" + tenant.upper() + "_DSN"],
                             connect_timeout=2, options="-c default_transaction_read_only=on -c statement_timeout=2000") as db:
            row = db.execute("SELECT numbackends,xact_commit,xact_rollback,deadlocks FROM pg_stat_database WHERE datname=current_database()").fetchone()
        return [f'workplace_postgres_up{{{label}}} 1',
                f'workplace_postgres_probe_seconds{{{label}}} {perf_counter()-start}'] + [
            f'workplace_postgres_{name}{{{label}}} {value}'
            for name,value in zip(("connections","commits_total","rollbacks_total","deadlocks_total"),row)]
    except psycopg.Error:
        return [f'workplace_postgres_up{{{label}}} 0']

def cache():
    start = perf_counter()
    try:
        with redis.Redis.from_url(os.environ["WORKPLACE_REDIS_URL"], socket_connect_timeout=2, socket_timeout=2) as client:
            info = client.info()
        return ["workplace_redis_up 1", f"workplace_redis_probe_seconds {perf_counter()-start}"] + [
            f"workplace_redis_{name} {info[key]}" for name,key in (
                ("memory_bytes","used_memory"),("clients","connected_clients"),
                ("commands_total","total_commands_processed"),("operations_per_second","instantaneous_ops_per_sec"))]
    except redis.RedisError:
        return ["workplace_redis_up 0"]

@app.get("/metrics", response_class=PlainTextResponse)
def metrics():
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(postgres,t) for t in ("north","south")] + [pool.submit(cache)]
        lines = [line for future in futures for line in future.result()]
    snapshot = Path("/resource-snapshot/metrics.prom")
    try:
        if 0 <= time() - snapshot.stat().st_mtime <= 60:
            lines.extend(snapshot.read_text().splitlines())
            lines.append("workplace_resource_snapshot_up 1")
        else:
            lines.append("workplace_resource_snapshot_up 0")
    except OSError:
        lines.append("workplace_resource_snapshot_up 0")
    return PlainTextResponse("\n".join(lines)+"\n", media_type="text/plain; version=0.0.4")
