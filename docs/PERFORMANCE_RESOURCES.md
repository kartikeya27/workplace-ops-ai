# Local resource collection

Run from the repository root: `python -m scripts.performance_resources --watch`.
The foreground host process selects running containers by exact Compose project
and an explicit service allowlist. It reads cgroup v2 files via docker exec,
without privileged containers or Docker socket mounts. Stop with Ctrl-C.
The dependency exporter reads an atomic snapshot from a read-only directory
mount. Snapshots older than 60 seconds are omitted and availability is zero.
Start the collector once before recreating the dependency exporter to create
the snapshot directory. Do not run multiple collectors concurrently.
CPU is expressed in cores; unlimited local cgroup limits are omitted, not zero.
Working set is an approximation. Collection adds short-lived exec processes;
measure overhead before load testing. Unsupported or stopped services report
availability zero. Worker and ERP timing remain a separate increment.
