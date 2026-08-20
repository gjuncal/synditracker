from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations

__all__ = ["connect", "apply_migrations"]
