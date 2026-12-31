"""Database tables. Import every table here so Alembic can see it."""

from support_triage.models.base import Base
from support_triage.models.policies import PolicySection
from support_triage.models.tickets import Message, RoutingDecision, Ticket

__all__ = ["Base", "Message", "PolicySection", "RoutingDecision", "Ticket"]
