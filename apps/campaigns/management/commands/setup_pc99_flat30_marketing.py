"""Create and submit the PestControl99 "Flat 30% OFF" marketing template.

Header IMAGE + body with one name variable + Book Now (URL) + Call Now (phone).
The header image ships in static/promo/pc99_flat30_offer.jpg and is also served at
  https://api.driveronhire.ai/static/promo/pc99_flat30_offer.jpg
(use that URL as the media URL in Bulk Sender).

Usage:
  python manage.py setup_pc99_flat30_marketing "Pest Control"
  python manage.py setup_pc99_flat30_marketing "Pest Control" --dry-run
"""

from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError

from apps.campaigns.meta import MetaTemplateService
from apps.campaigns.models import MediaAsset, WhatsAppTemplate
from apps.core.models import set_current_organization
from apps.organizations.models import Organization

TEMPLATE_NAME = "pc99_flat_30_off_offer"
LANGUAGE = "en_US"
IMAGE_NAME = "pc99_flat30_offer.jpg"
BOOK_URL = "https://www.pestcontrol99.com/"
PHONE = "+918080748282"
EXAMPLE_NAME = "Rahul"

BODY = (
    "A Special 30% OFF Just for You!\n\n"
    "Hello {{1}}, still looking for pest control?\n\n"
    "Enjoy 30% OFF on professional pest control services from PestControl99.com.\n\n"
    "Licensed Company | Service Warranty*\n\n"
    "Book Now or Call Now. Available 24×7."
)
FOOTER = "*Service warranty terms apply"


class Command(BaseCommand):
    help = "Create and submit the pc99_flat_30_off_offer MARKETING template (image + Book Now + Call Now)"

    def add_arguments(self, parser):
        parser.add_argument("org_name", type=str, nargs="?", default="Pest Control")
        parser.add_argument("--dry-run", action="store_true", help="Print the Meta payload only")

    def handle(self, *args, **options):
        org = (
            Organization.objects.filter(name__icontains=options["org_name"].strip(), is_active=True)
            .order_by("name")
            .first()
        )
        if not org:
            raise CommandError(f"Organization not found for: {options['org_name']}")
        set_current_organization(org)

        image_path = Path(settings.BASE_DIR) / "static" / "promo" / IMAGE_NAME
        if not image_path.is_file():
            raise CommandError(f"Image not found: {image_path}")

        asset, _ = MediaAsset.objects.update_or_create(
            organization=org,
            name="pc99_flat30_offer_header",
            defaults={"asset_type": "image", "mime_type": "image/jpeg"},
        )
        asset.meta_media_id = ""
        asset.file.save(IMAGE_NAME, ContentFile(image_path.read_bytes()), save=True)

        buttons = [
            {"type": "URL", "text": "Book Now", "url": BOOK_URL},
            {"type": "PHONE_NUMBER", "text": "Call Now", "phone_number": PHONE},
        ]
        components = [
            {"type": "HEADER", "format": "IMAGE"},
            {"type": "BODY", "text": BODY, "example": {"body_text": [[EXAMPLE_NAME]]}},
            {"type": "FOOTER", "text": FOOTER},
            {"type": "BUTTONS", "buttons": buttons},
        ]

        tpl, created = WhatsAppTemplate.objects.update_or_create(
            organization=org,
            name=TEMPLATE_NAME,
            language=LANGUAGE,
            defaults={
                "category": WhatsAppTemplate.Category.MARKETING,
                "status": WhatsAppTemplate.Status.DRAFT,
                "meta_status": "",
                "whatsapp_template_id": "",
                "rejected_reason": "",
                "header": {"type": "HEADER", "format": "IMAGE"},
                "body": BODY,
                "footer": FOOTER,
                "buttons": buttons,
                "variables": [EXAMPLE_NAME],
                "components": components,
                "examples": {"body_text": [[EXAMPLE_NAME]]},
                "media_asset": asset,
                "template_type": "standard",
            },
        )
        self.stdout.write(
            self.style.SUCCESS(f"{'Created' if created else 'Updated'} local template {TEMPLATE_NAME}")
        )

        meta = MetaTemplateService(org)
        if options["dry_run"]:
            import json

            self.stdout.write(json.dumps(meta._build_payload(tpl), indent=2, ensure_ascii=False))
            return

        existing = (
            WhatsAppTemplate.objects.filter(organization=org, name=TEMPLATE_NAME, language=LANGUAGE)
            .exclude(whatsapp_template_id="")
            .first()
        )
        if existing and existing.status in {
            WhatsAppTemplate.Status.APPROVED,
            WhatsAppTemplate.Status.PENDING,
        }:
            self.stdout.write(f"Already on Meta with status {existing.status}; not resubmitting.")
        else:
            attach = meta.attach_header_media(tpl, str(image_path))
            if attach.get("error"):
                raise CommandError(f"Header upload failed: {attach['error']}")
            result = meta.create_template(tpl)
            if result.get("error"):
                raise CommandError(f"Meta submit error: {result['error']}")
            self.stdout.write(
                self.style.SUCCESS(
                    f"Submitted — id={result.get('id')} status={result.get('status')} "
                    f"category={result.get('category')}"
                )
            )

        meta.sync_templates()
        tpl.refresh_from_db()
        self.stdout.write(
            f"Final: status={tpl.status} meta={tpl.meta_status} category={tpl.category} "
            f"id={tpl.whatsapp_template_id}"
        )
