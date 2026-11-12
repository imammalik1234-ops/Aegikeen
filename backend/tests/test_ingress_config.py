"""Static safety checks; CI also starts Nginx and validates its live behavior."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_compose_exposes_only_nginx_for_http() -> None:
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    nginx = compose.split("\n  nginx:\n", 1)[1].split("\n  db:\n", 1)[0]
    api = compose.split("\n  api:\n", 1)[1].split("\n  worker:\n", 1)[0]
    assert "image: nginx:stable-alpine" in nginx
    assert '"8000:80"' in nginx
    assert "/etc/nginx/conf.d/default.conf:ro" in nginx
    assert "    ports:" not in api
    assert '"8000"' in api and "    expose:" in api
    assert "--no-access-log" in api


def test_nginx_body_concurrency_and_log_boundaries() -> None:
    config = (ROOT / "deploy/nginx/default.conf").read_text(encoding="utf-8")
    assert "client_max_body_size 1m;" in config
    assert "proxy_request_buffering on;" in config
    assert "client_body_timeout 30s;" in config
    assert "limit_conn sentinel_per_ip 10;" in config
    assert "proxy_set_header X-Request-ID $request_id;" in config
    assert "error_log /dev/null;" in config.split("server {", 1)[0]
    assert "error_log /dev/null crit;" in config
    access_format = config.split("log_format sentinel ", 1)[1].split(";", 1)[0]
    assert "$uri" in access_format
    logged_variables = set(re.findall(r"\$[a-z_]+", access_format))
    for unsafe in (
        "$request",
        "$request_uri",
        "$args",
        "$query_string",
        "$http_authorization",
        "$request_body",
    ):
        assert unsafe not in logged_variables
    assert "error_page 413 = @request_too_large;" in config
    assert '"code":"REQUEST_TOO_LARGE"' in config
    assert '"request_id":"$request_id"' in config
