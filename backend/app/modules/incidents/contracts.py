"""Explicit handoffs from human authorization and Fuad's alert persistence.

No request body, header, role name, or source credential may construct a principal.
The OIDC/policy adapter must verify identity, select active membership, evaluate
permissions, and bind the grant to that membership's current role. Services
recheck that binding in their own transaction. This module defines no role policy.
"""

from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy.orm import Session

from app.modules.identity.values import MembershipRole

type IncidentPermission = Literal["incidents:read", "incidents:write"]
SEVERITIES = ("info", "low", "medium", "high", "critical")


class IncidentError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class IncidentPrincipal:
    organization_id: UUID
    user_id: UUID
    membership_role: MembershipRole
    permissions: frozenset[IncidentPermission]

    def __post_init__(self) -> None:
        if not isinstance(self.organization_id, UUID) or not isinstance(self.user_id, UUID):
            raise TypeError("Verified identities must be UUIDs")
        if self.membership_role not in {"owner", "admin", "analyst", "viewer"}:
            raise ValueError("An existing membership role is required")
        if not isinstance(self.permissions, frozenset) or not self.permissions <= {
            "incidents:read",
            "incidents:write",
        }:
            raise ValueError("Explicit immutable permission grants are required")


@dataclass(frozen=True)
class AlertReference:
    organization_id: UUID
    alert_id: UUID
    severity: str


@dataclass(frozen=True)
class VerifiedHumanIdentity:
    """Upstream OIDC handoff after issuer/audience/signature/claims verification.

    This value represents authentication only, and confers no incident access.
    """

    user_id: UUID


class IncidentAuthorizationProvider(Protocol):
    def authorize(self, identity: VerifiedHumanIdentity) -> IncidentPrincipal:
        """Evaluate approved policy and verified membership; deny absent grants."""
        ...


class AlertReader(Protocol):
    def require_alerts(
        self, session: Session, organization_id: UUID, alert_ids: tuple[UUID, ...]
    ) -> tuple[AlertReference, ...]:
        """Load and lock live alerts in THIS transaction, or reject all references.

        Fuad's adapter must scope every read by organization and hold references
        stable until commit. It must not commit/rollback or use another session.
        Missing/cross-tenant IDs must raise ALERT_NOT_FOUND without disclosure.
        """
        ...


class UnavailableAlertReader:
    def require_alerts(
        self, session: Session, organization_id: UUID, alert_ids: tuple[UUID, ...]
    ) -> tuple[AlertReference, ...]:
        raise IncidentError("ALERT_INTEGRATION_UNAVAILABLE")
