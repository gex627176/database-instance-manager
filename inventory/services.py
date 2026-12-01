import socket
from time import perf_counter

from django.conf import settings

from .validators import validate_instance_host


def probe_tcp(instance):
    # Revalidate because an operator may narrow the allowed networks after creation.
    validate_instance_host(instance.host)
    start = perf_counter()
    try:
        with socket.create_connection(
            (instance.host, instance.port), timeout=settings.INSTANCE_CONNECT_TIMEOUT,
        ):
            reachable, error = True, None
    except OSError as exc:
        reachable, error = False, type(exc).__name__
    return {
        "instance_id": instance.pk,
        "host": instance.host,
        "port": instance.port,
        "reachable": reachable,
        "error": error,
        "duration_ms": round((perf_counter() - start) * 1000, 3),
    }
