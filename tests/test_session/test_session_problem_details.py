"""The SDK reads ``detail`` of problem details first, then the old ``error`` (F-APICONTRACT step 10)."""

from __future__ import annotations

import pytest
import requests

from app.session._terrain_session._base import problem_message


class _Resp:
    def __init__(self, body, text="raw", status=400):
        self._body, self.text, self.status_code, self.ok = body, text, status, False
        self.reason, self.url = "Bad Request", "http://x/api"

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.mark.parametrize("body, expected", [
    ({"detail": "from detail", "error": "from error"}, "from detail"),
    ({"error": "old shape"}, "old shape"),
    ({"detail": [{"msg": "x"}]}, "raw"),
    (ValueError("not json"), "raw"),
])
def test_problem_message(body, expected):
    assert problem_message(_Resp(body)) == expected


def test_api_request_raises_http_error_with_the_detail(monkeypatch):
    from app.session._terrain_session._base import _BaseMixin  # noqa: PLC0415

    sess = _BaseMixin.__new__(_BaseMixin)
    monkeypatch.setattr(sess, "_send_request", lambda m, e, **k: ("get", _Resp({"detail": "no such region"}, status=404)))
    with pytest.raises(requests.HTTPError, match="no such region") as exc:
        sess._api_request("get", "/api/regions/x")
    assert exc.value.response.status_code == 404
