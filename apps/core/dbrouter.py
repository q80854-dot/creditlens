class Router:
    """All ORM models live on 'default'. The 'analytics' alias is used only by the
    approved-SQL executor (read-only role) and is never migrated."""

    def db_for_read(self, model, **hints):
        return "default"

    def db_for_write(self, model, **hints):
        return "default"

    def allow_relation(self, obj1, obj2, **hints):
        return True

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        return db == "default"
