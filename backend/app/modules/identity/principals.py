"""Trusted authorization-layer handoff; constructing this type does not authorize a user."""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class AuthorizedSourceManagementPrincipal:
    """Produced only after upstream source-management authorization.

    Never construct from request data, a raw user ID, or an authorization boolean.
    Credential services additionally recheck the current organization membership.
    This type deliberately defines no role-to-permission mapping.
    """

    organization_id: UUID
    user_id: UUID

    def __post_init__(self) -> None:
        if not isinstance(self.organization_id, UUID) or not isinstance(self.user_id, UUID):
            raise TypeError("An authorized management principal requires UUID identities")
