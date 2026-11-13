import base64
import hashlib
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from app.modules.sources.errors import SourceCredentialError
from app.modules.sources.tokens import TOKEN_PREFIX, credential_digest, generate_token
from app.modules.sources.validation import normalize_expiry, validate_scopes
from app.modules.sources.values import ALLOWED_CREDENTIAL_SCOPES, EVENTS_INGEST


def test_generation_uses_32_secure_random_bytes_and_the_complete_token_digest(monkeypatch) -> None:
    randomness = Mock(return_value=bytes(range(32)))
    monkeypatch.setattr("app.modules.sources.tokens.secrets.token_bytes", randomness)
    generated = generate_token()
    randomness.assert_called_once_with(32)
    expected = "snt_v1_" + base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
    assert generated.secret == expected and len(generated.secret) == 50
    assert generated.digest == hashlib.sha256(expected.encode("ascii")).digest()
    assert len(generated.digest) == 32
    assert credential_digest(expected) == generated.digest
    assert generated.secret not in repr(generated)


def test_generated_tokens_are_canonical_and_distinct() -> None:
    generated = [generate_token() for _ in range(32)]
    assert len({token.secret for token in generated}) == 32
    for token in generated:
        assert token.secret.startswith(TOKEN_PREFIX)
        assert "=" not in token.secret
        assert len(base64.urlsafe_b64decode(token.secret[len(TOKEN_PREFIX) :] + "=")) == 32
        assert credential_digest(token.secret) == token.digest


@pytest.mark.parametrize(
    "token",
    [
        None,
        True,
        123,
        b"secret",
        "",
        "DO_NOT_ECHO",
        "snt_v2_" + "A" * 43,
        "snt_v1_" + "A" * 42,
        "snt_v1_" + "A" * 44,
        "snt_v1_" + "A" * 43 + "=",
        "snt_v1_" + "/" * 43,
        " snt_v1_" + "A" * 43,
        "snt_v1_" + "A" * 43 + "\n",
        "snt_v1_" + "é" * 43,
        "snt_v1_" + "A" * 42 + "B",
    ],
)
def test_noncanonical_or_malformed_tokens_fail_without_disclosing_input(token) -> None:
    with pytest.raises(SourceCredentialError) as error:
        credential_digest(token)
    assert str(error.value) == "SOURCE_CREDENTIAL_INVALID"
    assert "DO_NOT_ECHO" not in repr(error.value)


@pytest.mark.parametrize(
    "scopes",
    [
        [],
        (),
        None,
        "events:ingest",
        [None],
        [""],
        [" "],
        ["\t\n"],
        ["*"],
        ["events:*"],
        ["admin:all"],
        ["other"],
        [EVENTS_INGEST, EVENTS_INGEST],
        [EVENTS_INGEST, "*"],
        [True],
        [[EVENTS_INGEST]],
        {EVENTS_INGEST: True},
    ],
)
def test_scope_allowlist_rejects_invalid_or_ambiguous_input(scopes) -> None:
    with pytest.raises(SourceCredentialError, match="CREDENTIAL_SCOPES_INVALID"):
        validate_scopes(scopes)


def test_only_the_approved_scope_is_authorized() -> None:
    assert ALLOWED_CREDENTIAL_SCOPES == frozenset({"events:ingest"})
    assert validate_scopes([EVENTS_INGEST]) == frozenset({EVENTS_INGEST})
    assert validate_scopes((EVENTS_INGEST,)) == frozenset({EVENTS_INGEST})


def test_explicit_none_and_aware_expiry_normalization() -> None:
    assert normalize_expiry(None) is None
    aware = datetime(2026, 11, 12, 16, 0, tzinfo=timezone(timedelta(hours=8)))
    normalized = normalize_expiry(aware)
    assert normalized == datetime(2026, 11, 12, 8, 0, tzinfo=UTC)
    assert normalized.tzinfo is UTC


@pytest.mark.parametrize("expiry", [datetime(2026, 11, 12), "2026-11-12T08:00:00Z", 1, True])
def test_expiry_rejects_naive_or_untyped_values(expiry) -> None:
    with pytest.raises(SourceCredentialError, match="CREDENTIAL_EXPIRY_INVALID"):
        normalize_expiry(expiry)
