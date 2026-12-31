"""Performance-only HTTP metrics without request identifiers."""
from time import perf_counter
from fastapi import Request, Response
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST


def install(app):
    registry = CollectorRegistry()
    requests = Counter("workplace_http_requests_total", "Completed API requests",
                       ["method", "route", "status"], registry=registry)
    duration = Histogram("workplace_http_request_duration_seconds", "API response duration",
                         ["method", "route"], registry=registry,
                         buckets=(.005,.01,.025,.05,.1,.2,.3,.5,.75,1,2,5,10,30,60))

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        if request.url.hostname == "api" and request.url.path != "/metrics":
            return Response(status_code=400)
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        started = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            method = request.method if request.method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"} else "OTHER"
            requests.labels(method, route, str(status)).inc()
            duration.labels(method, route).observe(perf_counter() - started)
