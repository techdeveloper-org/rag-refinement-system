"""Self-serve accounts: signup, login, API keys, membership (ADR-0007).

Modules:
    identity: password hashing, access/refresh tokens, one-time tokens.
    store:    the persistence port and its SQLAlchemy implementation.
    service:  the business rules (signup, login, key lifecycle, invitations).

The HTTP surface lives in ``backend/app/api/accounts.py``; metering lives in
``backend/app/metering``. Nothing here logs passwords, tokens or full emails.
"""

from __future__ import annotations

__all__: list[str] = []
