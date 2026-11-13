"""Tenant-scoped incident transactions with explicit grants and version fencing."""

import base64
import json
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.modules.identity.models import Membership, User
from app.modules.incidents.contracts import (
    SEVERITIES,
    AlertReader,
    IncidentError,
    IncidentPermission,
    IncidentPrincipal,
    UnavailableAlertReader,
)
from app.modules.incidents.models import Incident, IncidentActivity, IncidentAlert
from app.modules.organizations.models import Organization

TRANSITIONS = {
    "open": {"investigating", "resolved"},
    "investigating": {"resolved"},
    "resolved": {"open", "closed"},
    "closed": {"open"},
}


def timestamp(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


class IncidentService:
    def __init__(self, sessions: sessionmaker[Session], alerts: AlertReader | None = None) -> None:
        self.sessions = sessions
        self.alerts = alerts if alerts is not None else UnavailableAlertReader()

    @staticmethod
    def _authorize(session: Session, principal: IncidentPrincipal, permission: IncidentPermission):
        if not isinstance(principal, IncidentPrincipal) or permission not in principal.permissions:
            raise IncidentError("INCIDENT_FORBIDDEN")
        organization = session.scalar(
            select(Organization)
            .where(Organization.id == principal.organization_id)
            .with_for_update(read=True)
        )
        user = session.scalar(
            select(User).where(User.id == principal.user_id).with_for_update(read=True)
        )
        membership = session.scalar(
            select(Membership)
            .where(
                Membership.organization_id == principal.organization_id,
                Membership.user_id == principal.user_id,
            )
            .with_for_update(read=True)
        )
        if (
            organization is None
            or organization.status != "active"
            or user is None
            or user.status != "active"
            or membership is None
            or membership.status != "active"
            or membership.role != principal.membership_role
        ):
            raise IncidentError("INCIDENT_FORBIDDEN")

    @staticmethod
    def _incident(session: Session, principal: IncidentPrincipal, incident_id: UUID) -> Incident:
        incident = session.scalar(
            select(Incident)
            .where(
                Incident.organization_id == principal.organization_id, Incident.id == incident_id
            )
            .with_for_update()
        )
        if incident is None:
            raise IncidentError("INCIDENT_NOT_FOUND")
        return incident

    @staticmethod
    def _assignee(session: Session, organization_id: UUID, user_id: UUID | None) -> None:
        if user_id is None:
            return
        membership = session.scalar(
            select(Membership)
            .where(
                Membership.organization_id == organization_id,
                Membership.user_id == user_id,
                Membership.status == "active",
            )
            .with_for_update(read=True)
        )
        user = session.scalar(select(User).where(User.id == user_id).with_for_update(read=True))
        if membership is None or user is None or user.status != "active":
            raise IncidentError("INCIDENT_ASSIGNEE_INVALID")

    def _alerts(self, session: Session, organization_id: UUID, ids: tuple[UUID, ...]):
        if (
            not 1 <= len(ids) <= 100
            or len(set(ids)) != len(ids)
            or any(not isinstance(i, UUID) for i in ids)
        ):
            raise IncidentError("INCIDENT_INVALID")
        references = self.alerts.require_alerts(session, organization_id, ids)
        if (
            len(references) != len(ids)
            or {r.alert_id for r in references} != set(ids)
            or any(
                r.organization_id != organization_id or r.severity not in SEVERITIES
                for r in references
            )
        ):
            raise IncidentError("ALERT_NOT_FOUND")
        return references

    @staticmethod
    def _activity(session, principal, incident, action, details):
        session.add(
            IncidentActivity(
                organization_id=principal.organization_id,
                incident_id=incident.id,
                actor_user_id=principal.user_id,
                version=incident.version,
                action=action,
                details=details,
            )
        )

    @staticmethod
    def _view(session: Session, incident: Incident) -> dict:
        links = session.scalars(
            select(IncidentAlert.alert_id)
            .where(
                IncidentAlert.organization_id == incident.organization_id,
                IncidentAlert.incident_id == incident.id,
            )
            .order_by(IncidentAlert.alert_id)
        ).all()
        return {
            "id": str(incident.id),
            "title": incident.title,
            "description": incident.description,
            "severity": incident.severity,
            "status": incident.status,
            "assigned_to_user_id": str(incident.assigned_to_user_id)
            if incident.assigned_to_user_id
            else None,
            "version": incident.version,
            "created_at": timestamp(incident.created_at),
            "updated_at": timestamp(incident.updated_at),
            "resolved_at": timestamp(incident.resolved_at),
            "alert_ids": [str(i) for i in links],
        }

    def create(
        self,
        principal: IncidentPrincipal,
        *,
        title: str,
        alert_ids: tuple[UUID, ...],
        description: str | None = None,
        assigned_to_user_id: UUID | None = None,
    ) -> dict:
        if (
            not isinstance(title, str)
            or not title.strip()
            or len(title) > 200
            or (
                description is not None
                and (not isinstance(description, str) or len(description) > 10000)
            )
        ):
            raise IncidentError("INCIDENT_INVALID")
        try:
            with self.sessions() as session, session.begin():
                self._authorize(session, principal, "incidents:write")
                self._assignee(session, principal.organization_id, assigned_to_user_id)
                refs = self._alerts(session, principal.organization_id, alert_ids)
                incident = Incident(
                    organization_id=principal.organization_id,
                    title=title.strip(),
                    description=description,
                    severity=max((r.severity for r in refs), key=SEVERITIES.index),
                    status="open",
                    assigned_to_user_id=assigned_to_user_id,
                    version=1,
                )
                session.add(incident)
                session.flush()
                session.add_all(
                    [
                        IncidentAlert(
                            organization_id=principal.organization_id,
                            incident_id=incident.id,
                            alert_id=i,
                            linked_by_user_id=principal.user_id,
                        )
                        for i in alert_ids
                    ]
                )
                self._activity(
                    session,
                    principal,
                    incident,
                    "created",
                    {
                        "alert_ids": [str(i) for i in alert_ids],
                        "assigned_to_user_id": str(assigned_to_user_id)
                        if assigned_to_user_id
                        else None,
                    },
                )
                session.flush()
                result = self._view(session, incident)
            return result
        except SQLAlchemyError:
            raise IncidentError("INCIDENT_UNAVAILABLE") from None

    def change(
        self,
        principal: IncidentPrincipal,
        incident_id: UUID,
        *,
        expected_version: int,
        action: str,
        value: object = None,
    ) -> dict:
        if type(expected_version) is not int or expected_version < 1:
            raise IncidentError("INCIDENT_INVALID")
        try:
            with self.sessions() as session, session.begin():
                self._authorize(session, principal, "incidents:write")
                incident = self._incident(session, principal, incident_id)
                if incident.version != expected_version:
                    raise IncidentError("INCIDENT_VERSION_CONFLICT")
                details: dict = {}
                activity = action
                if action == "assigned":
                    if value is not None and not isinstance(value, UUID):
                        raise IncidentError("INCIDENT_INVALID")
                    self._assignee(session, principal.organization_id, value)
                    details = {
                        "previous_user_id": str(incident.assigned_to_user_id)
                        if incident.assigned_to_user_id
                        else None,
                        "assigned_to_user_id": str(value) if value else None,
                    }
                    incident.assigned_to_user_id = value
                elif action in {"acknowledged", "status_changed"}:
                    target = "investigating" if action == "acknowledged" else value
                    if not isinstance(target, str) or target not in TRANSITIONS[incident.status]:
                        raise IncidentError("INCIDENT_TRANSITION_INVALID")
                    details = {"from": incident.status, "to": target}
                    incident.status = target
                    if target == "resolved":
                        incident.resolved_at = datetime.now(UTC)
                    elif target not in {"closed"}:
                        incident.resolved_at = None
                elif action == "note_added":
                    if not isinstance(value, str) or not value.strip() or len(value) > 10000:
                        raise IncidentError("INCIDENT_INVALID")
                    details = {"note": value}
                elif action == "alert_linked":
                    if not isinstance(value, UUID):
                        raise IncidentError("INCIDENT_INVALID")
                    refs = self._alerts(session, principal.organization_id, (value,))
                    if session.get(IncidentAlert, (principal.organization_id, incident.id, value)):
                        raise IncidentError("INCIDENT_ALERT_ALREADY_LINKED")
                    session.add(
                        IncidentAlert(
                            organization_id=principal.organization_id,
                            incident_id=incident.id,
                            alert_id=value,
                            linked_by_user_id=principal.user_id,
                        )
                    )
                    incident.severity = max(
                        (incident.severity, refs[0].severity), key=SEVERITIES.index
                    )
                    details = {"alert_id": str(value)}
                else:
                    raise IncidentError("INCIDENT_INVALID")
                incident.version += 1
                incident.updated_at = datetime.now(UTC)
                self._activity(session, principal, incident, activity, details)
                session.flush()
                result = self._view(session, incident)
            return result
        except SQLAlchemyError:
            raise IncidentError("INCIDENT_UNAVAILABLE") from None

    def get(self, principal: IncidentPrincipal, incident_id: UUID) -> dict:
        try:
            with self.sessions() as session, session.begin():
                self._authorize(session, principal, "incidents:read")
                return self._view(session, self._incident(session, principal, incident_id))
        except SQLAlchemyError:
            raise IncidentError("INCIDENT_UNAVAILABLE") from None

    def list(
        self, principal: IncidentPrincipal, *, limit: int = 50, cursor: str | None = None
    ) -> dict:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise IncidentError("INCIDENT_INVALID")
        try:
            with self.sessions() as session, session.begin():
                self._authorize(session, principal, "incidents:read")
                query = select(Incident).where(
                    Incident.organization_id == principal.organization_id
                )
                if cursor:
                    try:
                        if len(cursor) > 256:
                            raise ValueError
                        at, identity = json.loads(
                            base64.b64decode(cursor, altchars=b"-_", validate=True)
                        )
                        if not isinstance(at, str) or not isinstance(identity, str):
                            raise ValueError
                        at = datetime.fromisoformat(at)
                        if at.tzinfo is None:
                            raise ValueError
                        query = query.where(
                            tuple_(Incident.created_at, Incident.id) > (at, UUID(identity))
                        )
                    except (ValueError, TypeError, KeyError):
                        raise IncidentError("INCIDENT_INVALID") from None
                rows = session.scalars(
                    query.order_by(Incident.created_at, Incident.id).limit(limit + 1)
                ).all()
                next_cursor = None
                if len(rows) > limit:
                    last = rows[limit - 1]
                    next_cursor = base64.urlsafe_b64encode(
                        json.dumps([timestamp(last.created_at), str(last.id)]).encode()
                    ).decode()
                return {
                    "items": [self._view(session, row) for row in rows[:limit]],
                    "next_cursor": next_cursor,
                }
        except SQLAlchemyError:
            raise IncidentError("INCIDENT_UNAVAILABLE") from None

    def history(
        self,
        principal: IncidentPrincipal,
        incident_id: UUID,
        *,
        after_version: int = 0,
        limit: int = 100,
    ) -> dict:
        if (
            type(after_version) is not int
            or after_version < 0
            or type(limit) is not int
            or not 1 <= limit <= 100
        ):
            raise IncidentError("INCIDENT_INVALID")
        try:
            with self.sessions() as session, session.begin():
                self._authorize(session, principal, "incidents:read")
                self._incident(session, principal, incident_id)
                rows = session.scalars(
                    select(IncidentActivity)
                    .where(
                        IncidentActivity.organization_id == principal.organization_id,
                        IncidentActivity.incident_id == incident_id,
                        IncidentActivity.version > after_version,
                    )
                    .order_by(IncidentActivity.version)
                    .limit(limit + 1)
                ).all()
                return {
                    "items": [
                        {
                            "id": str(r.id),
                            "actor_user_id": str(r.actor_user_id) if r.actor_user_id else None,
                            "action": r.action,
                            "details": r.details,
                            "version": r.version,
                            "created_at": timestamp(r.created_at),
                        }
                        for r in rows[:limit]
                    ],
                    "next_after_version": rows[limit - 1].version if len(rows) > limit else None,
                }
        except SQLAlchemyError:
            raise IncidentError("INCIDENT_UNAVAILABLE") from None
