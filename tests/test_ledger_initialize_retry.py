from unittest.mock import Mock, patch

import psycopg
import pytest

from workplace_ops.durable.ledger import Ledger


def test_initialize_retries_deadlock():
    ledger = Ledger("unused")
    ledger._initialize_once = Mock(side_effect=[psycopg.errors.DeadlockDetected(), None])
    with patch("workplace_ops.durable.ledger.time.sleep") as sleep:
        ledger.initialize()
    assert ledger._initialize_once.call_count == 2
    sleep.assert_called_once_with(0.25)


def test_initialize_deadlock_is_bounded():
    ledger = Ledger("unused")
    ledger._initialize_once = Mock(side_effect=psycopg.errors.DeadlockDetected())
    with patch("workplace_ops.durable.ledger.time.sleep") as sleep:
        with pytest.raises(psycopg.errors.DeadlockDetected):
            ledger.initialize()
    assert ledger._initialize_once.call_count == 5
    assert sleep.call_count == 4


def test_initialize_does_not_retry_other_errors():
    ledger = Ledger("unused")
    ledger._initialize_once = Mock(side_effect=RuntimeError("wrong tenant"))
    with pytest.raises(RuntimeError):
        ledger.initialize()
    assert ledger._initialize_once.call_count == 1
