from pathlib import Path
import os

from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', 'dev-only-change-me')
DEBUG = os.getenv('DJANGO_DEBUG', '1') == '1'
ALLOWED_HOSTS = [h for h in os.getenv('DJANGO_ALLOWED_HOSTS', '127.0.0.1,localhost').split(',') if h]

# Optional HTTPS access through the local Tailscale Serve proxy in development.
if DEBUG:
    tailnet_host = dotenv_values(BASE_DIR / ".env", interpolate=False).get(
        "LIFEOPS_DEV_TAILSCALE_HOST"
    )
    if tailnet_host and tailnet_host.endswith(".ts.net"):
        ALLOWED_HOSTS.append(tailnet_host)
        CSRF_TRUSTED_ORIGINS = [f"https://{tailnet_host}"]

INSTALLED_APPS = [
    'django.contrib.admin','django.contrib.auth','django.contrib.contenttypes',
    'django.contrib.sessions','django.contrib.messages','django.contrib.staticfiles','core',
]
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware','django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware','django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'core.site_controls.SiteControlMiddleware','django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]
ROOT_URLCONF = 'config.urls'
TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': [],
    'APP_DIRS': True,
    'OPTIONS': {'context_processors': [
        'django.template.context_processors.request','django.contrib.auth.context_processors.auth',
        'django.contrib.messages.context_processors.messages',
        'core.navigation.sidebar_context',
        'core.site_controls.site_context',
    ]},
}]
WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3','NAME': BASE_DIR / 'db.sqlite3'}}
AUTH_PASSWORD_VALIDATORS = []
LANGUAGE_CODE='en-us'
TIME_ZONE='America/Los_Angeles'
USE_I18N=True
USE_TZ=True
LIFEOPS_ENABLE_DEMO = (
    DEBUG and os.getenv("LIFEOPS_ENABLE_DEMO", "0") == "1"
)
STATIC_URL='static/'
STATIC_ROOT=BASE_DIR/'staticfiles'
DEFAULT_AUTO_FIELD='django.db.models.BigAutoField'
LOGIN_URL='login'
LOGIN_REDIRECT_URL='dashboard'
LOGOUT_REDIRECT_URL='landing'


EMAIL_BACKEND = os.getenv("LIFEOPS_EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.getenv("LIFEOPS_EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("LIFEOPS_EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("LIFEOPS_EMAIL_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("LIFEOPS_EMAIL_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("LIFEOPS_EMAIL_TLS", "1") == "1"
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = os.getenv("LIFEOPS_FROM_EMAIL", "lifeops@localhost")
LIFEOPS_EMAIL_DELIVERY_ENABLED = os.getenv("LIFEOPS_EMAIL_DELIVERY_ENABLED") == "1"
LIFEOPS_VAPID_PUBLIC_KEY = os.getenv("LIFEOPS_VAPID_PUBLIC_KEY", "")
LIFEOPS_VAPID_PRIVATE_KEY = os.getenv("LIFEOPS_VAPID_PRIVATE_KEY", "")
LIFEOPS_VAPID_SUBJECT = os.getenv("LIFEOPS_VAPID_SUBJECT", "")
LIFEOPS_PUBLIC_URL = os.getenv("LIFEOPS_PUBLIC_URL", "").rstrip("/")
