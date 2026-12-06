from django.apps import AppConfig
class CoreConfig(AppConfig):
    default_auto_field='django.db.models.BigAutoField'
    name='core'

    def ready(self):
        from . import account_tools  # noqa: F401
