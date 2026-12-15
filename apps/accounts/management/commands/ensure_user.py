from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.organizations.models import Organization, OrganizationMembership

User = get_user_model()


class Command(BaseCommand):
    help = "Create or update a login user and attach them to active organizations"

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--password", required=True)
        parser.add_argument("--email", default="")
        parser.add_argument("--staff", action="store_true", default=False)
        parser.add_argument(
            "--role",
            default=OrganizationMembership.Role.ADMIN,
            choices=[c[0] for c in OrganizationMembership.Role.choices],
        )

    def handle(self, *args, **options):
        username = (options["username"] or "").strip()
        password = options["password"] or ""
        if not username or not password:
            raise CommandError("username and password are required")

        email = (options["email"] or f"{username}@driveronhire.ai").strip().lower()
        user = User.objects.filter(username__iexact=username).first()
        created = False
        if user is None:
            user = User(username=username, email=email)
            created = True

        user.username = username
        if not user.email:
            user.email = email
        user.set_password(password)
        user.is_active = True
        if options["staff"]:
            user.is_staff = True
        user.save()

        orgs = list(Organization.objects.filter(is_active=True).order_by("created_at"))
        if not orgs:
            self.stdout.write(self.style.WARNING("No active organizations found"))
        else:
            for i, org in enumerate(orgs):
                OrganizationMembership.objects.update_or_create(
                    organization=org,
                    user=user,
                    defaults={
                        "role": options["role"],
                        "is_active": True,
                        "is_default": i == 0,
                    },
                )

        action = "Created" if created else "Updated"
        self.stdout.write(
            self.style.SUCCESS(
                f"{action} user '{user.username}' with access to {len(orgs)} org(s)"
            )
        )
