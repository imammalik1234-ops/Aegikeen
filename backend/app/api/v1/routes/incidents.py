"""Incident HTTP adapter; human identity/policy must supply a verified principal."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from app.api.schemas import ProblemResponse
from app.db.session import SessionLocal
from app.modules.incidents.contracts import (
    AlertReader,
    IncidentAuthorizationProvider,
    IncidentError,
    IncidentPrincipal,
    UnavailableAlertReader,
    VerifiedHumanIdentity,
)
from app.modules.incidents.service import IncidentService

router = APIRouter(
    prefix="/incidents",
    tags=["incidents"],
    responses={code: {"model": ProblemResponse} for code in (403, 404, 409, 422, 500, 503)},
)


def verified_human_identity() -> VerifiedHumanIdentity:
    """No OIDC implementation is installed; source secrets never authenticate humans."""
    raise IncidentError("HUMAN_IDENTITY_UNAVAILABLE")


def incident_authorization_provider() -> IncidentAuthorizationProvider:
    raise IncidentError("HUMAN_AUTHORIZATION_UNAVAILABLE")


def verified_incident_principal(
    identity: Annotated[VerifiedHumanIdentity, Depends(verified_human_identity)],
    provider: Annotated[IncidentAuthorizationProvider, Depends(incident_authorization_provider)],
) -> IncidentPrincipal:
    if not isinstance(identity, VerifiedHumanIdentity) or not isinstance(identity.user_id, UUID):
        raise IncidentError("INCIDENT_FORBIDDEN")
    principal = provider.authorize(identity)
    if not isinstance(principal, IncidentPrincipal) or principal.user_id != identity.user_id:
        raise IncidentError("INCIDENT_FORBIDDEN")
    return principal


def incident_alert_reader() -> AlertReader:
    return UnavailableAlertReader()


def incident_service(
    alerts: Annotated[AlertReader, Depends(incident_alert_reader)],
) -> IncidentService:
    return IncidentService(SessionLocal, alerts)


type Principal = Annotated[IncidentPrincipal, Depends(verified_incident_principal)]
type Service = Annotated[IncidentService, Depends(incident_service)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateIncident(Input):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    alert_ids: list[UUID] = Field(min_length=1, max_length=100)
    assigned_to_user_id: UUID | None = None


class Versioned(Input):
    expected_version: StrictInt = Field(ge=1)


class Assignment(Versioned):
    assigned_to_user_id: UUID | None


class StatusChange(Versioned):
    status: Literal["open", "investigating", "resolved", "closed"]


class Note(Versioned):
    note: str = Field(min_length=1, max_length=10000)


class LinkAlert(Versioned):
    alert_id: UUID


class IncidentResponse(BaseModel):
    id: UUID
    title: str
    description: str | None
    severity: Literal["info", "low", "medium", "high", "critical"]
    status: Literal["open", "investigating", "resolved", "closed"]
    assigned_to_user_id: UUID | None
    version: int
    created_at: str
    updated_at: str
    resolved_at: str | None
    alert_ids: list[UUID]


class IncidentPage(BaseModel):
    items: list[IncidentResponse]
    next_cursor: str | None


@router.post(
    "",
    status_code=201,
    response_model=IncidentResponse,
    summary="Create an incident from existing verified alerts",
)
def create(body: CreateIncident, principal: Principal, service: Service) -> dict:
    return service.create(
        principal,
        title=body.title,
        description=body.description,
        alert_ids=tuple(body.alert_ids),
        assigned_to_user_id=body.assigned_to_user_id,
    )


@router.get("", response_model=IncidentPage, summary="List incidents with stable cursor pagination")
def list_incidents(
    principal: Principal,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> dict:
    return service.list(principal, limit=limit, cursor=cursor)


@router.get("/{incident_id}", response_model=IncidentResponse)
def detail(incident_id: UUID, principal: Principal, service: Service) -> dict:
    return service.get(principal, incident_id)


@router.get("/{incident_id}/activities")
def activities(
    incident_id: UUID,
    principal: Principal,
    service: Service,
    after_version: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> dict:
    return service.history(principal, incident_id, after_version=after_version, limit=limit)


@router.put("/{incident_id}/assignment", response_model=IncidentResponse)
def assign(incident_id: UUID, body: Assignment, principal: Principal, service: Service) -> dict:
    return service.change(
        principal,
        incident_id,
        expected_version=body.expected_version,
        action="assigned",
        value=body.assigned_to_user_id,
    )


@router.post("/{incident_id}/acknowledge", response_model=IncidentResponse)
def acknowledge(incident_id: UUID, body: Versioned, principal: Principal, service: Service) -> dict:
    return service.change(
        principal, incident_id, expected_version=body.expected_version, action="acknowledged"
    )


@router.put("/{incident_id}/status", response_model=IncidentResponse)
def change_status(
    incident_id: UUID, body: StatusChange, principal: Principal, service: Service
) -> dict:
    return service.change(
        principal,
        incident_id,
        expected_version=body.expected_version,
        action="status_changed",
        value=body.status,
    )


@router.post("/{incident_id}/notes", response_model=IncidentResponse)
def add_note(incident_id: UUID, body: Note, principal: Principal, service: Service) -> dict:
    return service.change(
        principal,
        incident_id,
        expected_version=body.expected_version,
        action="note_added",
        value=body.note,
    )


@router.post("/{incident_id}/alerts", response_model=IncidentResponse)
def link_alert(incident_id: UUID, body: LinkAlert, principal: Principal, service: Service) -> dict:
    return service.change(
        principal,
        incident_id,
        expected_version=body.expected_version,
        action="alert_linked",
        value=body.alert_id,
    )
