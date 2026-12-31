from unittest.mock import MagicMock, patch
import psycopg
import redis
from workplace_ops.durable import dependency_metrics as m

def test_postgres_read_only(monkeypatch):
    monkeypatch.setenv("OPS_NORTH_DSN","unused")
    with patch.object(m.psycopg,"connect") as connect:
        connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value=(2,3,4,5)
        lines=m.postgres("north")
    assert 'workplace_postgres_deadlocks_total{tenant="north"} 5' in lines
    assert "default_transaction_read_only=on" in connect.call_args.kwargs["options"]

def test_postgres_failure(monkeypatch):
    monkeypatch.setenv("OPS_SOUTH_DSN","unused")
    with patch.object(m.psycopg,"connect",side_effect=psycopg.OperationalError):
        assert m.postgres("south")==['workplace_postgres_up{tenant="south"} 0']

def test_redis_failure(monkeypatch):
    monkeypatch.setenv("WORKPLACE_REDIS_URL","redis://queue")
    with patch.object(m.redis.Redis,"from_url",side_effect=redis.ConnectionError):
        assert m.cache()==["workplace_redis_up 0"]
