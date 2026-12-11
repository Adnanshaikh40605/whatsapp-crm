import django.db.models.deletion
import django.utils.timezone
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("campaigns", "0007_ecard_tracking"),
        ("organizations", "0006_organization_access_password"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="BulkSendBatch",
            fields=[
                ("created_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=255)),
                ("template_name", models.CharField(blank=True, max_length=255)),
                ("language", models.CharField(default="en_US", max_length=10)),
                ("media_url", models.CharField(blank=True, max_length=1000)),
                ("media_filename", models.CharField(blank=True, max_length=255)),
                ("source_tag", models.CharField(blank=True, max_length=100)),
                ("body_params", models.JSONField(blank=True, default=list)),
                ("send_config", models.JSONField(blank=True, default=dict)),
                ("delay_ms", models.PositiveIntegerField(default=400)),
                ("total_input", models.PositiveIntegerField(default=0)),
                ("valid_count", models.PositiveIntegerField(default=0)),
                ("duplicate_removed", models.PositiveIntegerField(default=0)),
                ("invalid_removed", models.PositiveIntegerField(default=0)),
                ("sent_count", models.PositiveIntegerField(default=0)),
                ("failed_count", models.PositiveIntegerField(default=0)),
                ("skipped_count", models.PositiveIntegerField(default=0)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("running", "Running"), ("paused", "Paused"), ("stopped", "Stopped"), ("completed", "Completed")], default="draft", max_length=20)),
                ("is_test", models.BooleanField(default=False)),
                ("last_error", models.TextField(blank=True)),
                ("campaign", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="bulk_batches", to="campaigns.campaign")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="bulk_send_batches", to=settings.AUTH_USER_MODEL)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="%(class)ss", to="organizations.organization")),
                ("template", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="bulk_batches", to="campaigns.whatsapptemplate")),
            ],
            options={
                "indexes": [
                    models.Index(fields=["organization", "-created_at"], name="campaigns_b_organiz_bulk_idx"),
                    models.Index(fields=["organization", "status"], name="campaigns_b_organiz_stat_idx"),
                ],
            },
        ),
        migrations.CreateModel(
            name="BulkSendRecipient",
            fields=[
                ("created_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("phone", models.CharField(db_index=True, max_length=20)),
                ("status", models.CharField(choices=[("queued", "Queued"), ("accepted", "Accepted"), ("sent", "Sent"), ("delivered", "Delivered"), ("read", "Read"), ("failed", "Failed"), ("skipped", "Skipped")], default="queued", max_length=20)),
                ("whatsapp_message_id", models.CharField(blank=True, db_index=True, max_length=255)),
                ("error_code", models.CharField(blank=True, max_length=50)),
                ("error_message", models.TextField(blank=True)),
                ("batch", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="recipients", to="campaigns.bulksendbatch")),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="%(class)ss", to="organizations.organization")),
            ],
            options={
                "unique_together": {("batch", "phone")},
                "indexes": [
                    models.Index(fields=["organization", "batch", "status"], name="campaigns_b_organiz_rcpt_idx"),
                    models.Index(fields=["whatsapp_message_id"], name="campaigns_b_whatsap_rcpt_idx"),
                ],
            },
        ),
    ]
