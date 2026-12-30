from unittest.mock import MagicMock, patch
import psycopg
from workplace_ops.durable.ops_metrics import collect


def test_unavailable_ledger_does_not_report_false_zero():
    with patch("workplace_ops.durable.ops_metrics.psycopg.connect", side_effect=psycopg.OperationalError):
        assert collect("unused", "north") == ['workplace_ledger_up{tenant="north"} 0']


def test_aggregate_metrics():
    with patch("workplace_ops.durable.ops_metrics.psycopg.connect") as connect:
        db = connect.return_value.__enter__.return_value
        results = [MagicMock() for _ in range(4)]
        results[0].fetchall.return_value = [("synchronized", 3)]
        results[1].fetchall.return_value = [("complete", 5)]
        results[2].fetchall.return_value = [("retry", 11)]
        results[3].fetchone.return_value = (0,)
        db.execute.side_effect = results
        lines = collect("unused", "north")
        assert 'workplace_erp_records{tenant="north",state="synchronized"} 3' in lines
        assert 'workplace_erp_records{tenant="north",state="pending"} 0' in lines
        assert 'workplace_erp_audit_events{tenant="north",action="retry"} 11' in lines
        assert 'workplace_ledger_up{tenant="north"} 1' in lines
        assert "default_transaction_read_only=on" in connect.call_args.kwargs["options"]
