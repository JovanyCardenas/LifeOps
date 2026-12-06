# Reminder delivery

LifeOps displays reminders in-app by default. Email and browser push are opt-in per account. Quiet hours and digest time use the server's LifeOps time zone.

## Email

Set the following environment variables on the web app and reminder worker.

- `LIFEOPS_EMAIL_DELIVERY_ENABLED=1`
- `LIFEOPS_PUBLIC_URL` set to your LifeOps origin
- `LIFEOPS_EMAIL_HOST`, `LIFEOPS_EMAIL_PORT`, `LIFEOPS_EMAIL_USER`, `LIFEOPS_EMAIL_PASSWORD` and `LIFEOPS_FROM_EMAIL` from your mail provider
- `LIFEOPS_EMAIL_TLS=1` for SMTP with STARTTLS

Messages contain a reminder count and a link to the signed-in inbox.

## Browser push

Install the project requirements. Configure a VAPID key pair through `LIFEOPS_VAPID_PUBLIC_KEY` and `LIFEOPS_VAPID_PRIVATE_KEY`, and a contact URI through `LIFEOPS_VAPID_SUBJECT`. Keep the private key on the server. Browser push requires HTTPS or localhost and permission on each device. Enable the delivery channel in Notifications and select **Enable push on this device**.

## Delivery worker

Schedule `python manage.py deliver_reminders` to run once a minute, or run `python manage.py deliver_reminders --watch` under a service supervisor. Use the same database and configuration as the web application. Sent reminders are tracked by account and channel.
