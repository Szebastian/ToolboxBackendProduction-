import pytest
from fastapi import Request
from fastapi.exceptions import HTTPException

from src.shared_kernel.infrastructure.security import rate_limit


def _request(path: str) -> Request:
    return Request({
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [],
        "client": ("192.0.2.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
        "query_string": b"",
    })


def test_rate_limit_is_isolated_by_endpoint():
    rate_limit._registros.clear()
    request_a = _request("/auth/admin-demo/solicitar-pin")
    request_b = _request("/auth/registro")

    try:
        rate_limit.limitar(request_a, maximo=1)
        rate_limit.limitar(request_b, maximo=1)

        with pytest.raises(HTTPException) as error:
            rate_limit.limitar(request_a, maximo=1)
        assert error.value.status_code == 429
    finally:
        rate_limit._registros.clear()
