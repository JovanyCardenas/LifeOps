from django.conf import settings


def may_issue_credentials(user):
    return user.get_username() != "demo" or (settings.DEBUG and not settings.LIFEOPS_ENABLE_DEMO)
