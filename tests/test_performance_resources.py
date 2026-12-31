from scripts.performance_resources import render
import pytest

RAW = """=== cpu.stat
usage_usec 1000000
throttled_usec 2000
nr_throttled 2
=== cpu.max
max 100000
=== memory.current
1000
=== memory.max
max
=== memory.events
oom 0
oom_kill 0
=== memory.stat
inactive_file 100
"""

def test_unlimited_resources():
    result = "\n".join(render("api", RAW))
    assert 'workplace_resource_cpu_seconds_total{service="api"} 1.0' in result
    assert 'workplace_resource_memory_working_set_bytes{service="api"} 900' in result
    assert 'workplace_resource_memory_limit_configured{service="api"} 0' in result
    assert "memory_limit_bytes" not in result

def test_finite_resources():
    result = "\n".join(render("worker", RAW.replace("max 100000", "200000 100000").replace("memory.max\nmax", "memory.max\n2000")))
    assert 'workplace_resource_cpu_limit_cores{service="worker"} 2.0' in result
    assert 'workplace_resource_memory_limit_bytes{service="worker"} 2000' in result

def test_unknown_service():
    with pytest.raises(ValueError):
        render("unrelated", RAW)
