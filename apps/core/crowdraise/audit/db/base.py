"""The PostgreSQL backend of Django, plus one step before COMMIT. Django has no hook there."""

from django.db import DatabaseError
from django.db.backends.postgresql import base


class DatabaseWrapper(base.DatabaseWrapper):
    appends_audit_at_commit = True

    def _commit(self) -> None:
        from crowdraise.audit import services  # needs the app registry, which loads after the backend

        try:
            services.append_pending(self)
        except DatabaseError:
            raise  # `atomic` rolls back
        except Exception:
            self.rollback()  # `atomic` does so only for a `DatabaseError`
            raise
        super()._commit()  # type: ignore[misc]  # private, so not in the stubs
