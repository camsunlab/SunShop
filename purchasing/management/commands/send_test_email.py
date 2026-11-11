"""Check the mail settings in .email by sending a test message.

    python manage.py send_test_email you@cam.ac.uk
    python manage.py send_test_email --purchasers     (everyone in the Purchaser group)
"""
from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError

from purchasing.workflow import purchaser_emails


class Command(BaseCommand):
    help = "Send a test email using the SunShop mail settings."

    def add_arguments(self, parser):
        parser.add_argument("to", nargs="*")
        parser.add_argument("--purchasers", action="store_true", help="Send to everyone in the Purchaser group.")

    def handle(self, *args, to, purchasers, **options):
        to = list(to) + (purchaser_emails() if purchasers else [])
        if not to:
            raise CommandError("Give an email address, or --purchasers.")
        if "smtp" not in settings.EMAIL_BACKEND:
            self.stdout.write(self.style.WARNING("No mail account set up in .email - the message is only printed below."))
        else:
            self.stdout.write(f"Sending via {settings.EMAIL_HOST}:{settings.EMAIL_PORT} as {settings.EMAIL_HOST_USER} ...")
        try:
            send_mail("[SunShop] Test email",
                      "This is a test from SunShop. If you can read this, notification emails are working.",
                      None, to)
        except Exception as e:
            raise CommandError(f"Sending failed: {e}")
        self.stdout.write(self.style.SUCCESS(f"Sent to {', '.join(to)}."))
