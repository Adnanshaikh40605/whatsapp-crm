"""Background bulk template sender for the CRM Bulk Sender page."""

from __future__ import annotations

import logging
import os
import threading
import time
from urllib.parse import urlparse

from django.db import close_old_connections
from django.utils import timezone

logger = logging.getLogger(__name__)

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _batch_lock(batch_id: str) -> threading.Lock:
    with _locks_guard:
        lock = _locks.get(batch_id)
        if lock is None:
            lock = threading.Lock()
            _locks[batch_id] = lock
        return lock


def header_format(template) -> str:
    header = template.header if isinstance(template.header, dict) else {}
    return str(header.get("format") or header.get("type") or "").upper()


def is_public_https_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        return False
    if host in {"localhost", "127.0.0.1", "0.0.0.0"} or host.endswith(".local"):
        return False
    return True


def asset_public_url(asset) -> str:
    if not asset or not asset.file:
        return ""
    url = asset.file.url
    if url.startswith("http"):
        return url
    from django.conf import settings

    base = getattr(settings, "PUBLIC_BASE_URL", "") or "https://api.driveronhire.ai"
    return f"{base.rstrip('/')}{url if url.startswith('/') else '/' + url}"


def _asset_usable(asset) -> bool:
    """True when the asset has a cached Meta media id or its file still exists on disk."""
    if not asset:
        return False
    if asset.meta_media_id:
        return True
    try:
        return bool(asset.file) and os.path.isfile(asset.file.path)
    except (ValueError, NotImplementedError):
        return False


def build_bulk_components(template, batch, wa) -> list[dict]:
    from apps.campaigns.meta import body_placeholder_count, resolve_template_body_params
    from apps.campaigns.models import MediaAsset

    components: list[dict] = []
    fmt = header_format(template)
    config = batch.send_config or {}
    media_type = {"IMAGE": "image", "VIDEO": "video", "DOCUMENT": "document"}.get(fmt)
    media_url = (batch.media_url or "").strip()
    filename = (batch.media_filename or "").strip()
    asset_id = config.get("media_asset_id") or ""

    asset = None
    if asset_id:
        asset = MediaAsset.all_objects.filter(id=asset_id, organization_id=batch.organization_id).first()
    elif template.media_asset_id and fmt in {"IMAGE", "VIDEO", "DOCUMENT"} and not media_url:
        asset = template.media_asset

    if asset and media_url and not _asset_usable(asset):
        asset = None  # library file is gone; use the pasted public link instead

    if media_type:
        media_ref: dict = {}
        if asset and asset.file:
            media_id = asset.meta_media_id
            if not media_id and wa and asset.file.path and os.path.isfile(asset.file.path):
                mime = asset.mime_type or {
                    "image": "image/jpeg",
                    "video": "video/mp4",
                    "document": "application/pdf",
                }.get(media_type, "application/octet-stream")
                upload = wa.upload_media_file(asset.file.path, mime)
                media_id = upload.get("id", "") if isinstance(upload, dict) else ""
                if media_id:
                    asset.meta_media_id = media_id
                    asset.save(update_fields=["meta_media_id", "updated_at"])
            if media_id:
                media_ref = {"id": media_id}
            else:
                public = asset_public_url(asset)
                if public:
                    media_ref = {"link": public}
                    media_url = media_url or public
        if not media_ref and media_url:
            media_ref = {"link": media_url}
        if media_ref:
            if media_type == "document" and filename:
                media_ref["filename"] = filename
            components.append({
                "type": "header",
                "parameters": [{"type": media_type, media_type: media_ref}],
            })
    elif fmt == "TEXT":
        header = template.header if isinstance(template.header, dict) else {}
        needed = body_placeholder_count(header.get("text") or "")
        header_params = config.get("header_params") or []
        if needed:
            values = [str(v) for v in header_params][:needed]
            while len(values) < needed:
                values.append("")
            components.append({
                "type": "header",
                "parameters": [{"type": "text", "text": value} for value in values],
            })

    params = resolve_template_body_params(template, batch.body_params or [], fill_missing=False)
    needed_body = body_placeholder_count(template.body)
    if needed_body:
        values = [str(v) for v in (params or [])]
        components.append({
            "type": "body",
            "parameters": [{"type": "text", "text": value} for value in values[:needed_body]],
        })

    button_params = config.get("button_params") or {}
    buttons = template.buttons if isinstance(template.buttons, list) else []
    for index, raw in enumerate(buttons):
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("type") or "").upper()
        url = str(raw.get("url") or "")
        if kind == "URL" and "{{" in url:
            suffix = str(button_params.get(str(index)) or button_params.get(index) or "").strip()
            if not suffix:
                example = raw.get("example")
                if isinstance(example, list) and example:
                    example = example[0]
                example = str(example or "").strip()
                if example and not example.startswith("http"):
                    suffix = example
            if suffix:
                components.append({
                    "type": "button",
                    "sub_type": "url",
                    "index": str(index),
                    "parameters": [{"type": "text", "text": suffix}],
                })

    if template.category == template.Category.AUTHENTICATION and params:
        components.append({
            "type": "button",
            "sub_type": "url",
            "index": "0",
            "parameters": [{"type": "text", "text": str(params[0])}],
        })

    return components


def validate_send_ready(template, media_url: str, media_asset_id: str, body_params: list, button_params: dict) -> str | None:
    from apps.campaigns.meta import body_placeholder_count

    if not template:
        return "Choose an approved template."
    approved = str(template.status or "").lower() == "approved" or str(template.meta_status or "").upper() == "APPROVED"
    if not approved:
        return "This template is not approved yet."
    fmt = header_format(template)
    if fmt in {"IMAGE", "VIDEO", "DOCUMENT"}:
        has_media = bool((media_url or "").strip() or media_asset_id or template.media_asset_id)
        if not has_media:
            return "This template needs header media before it can be sent."
        if media_url and not is_public_https_url(media_url):
            return "Media URL must be a public HTTPS link that WhatsApp can fetch."
        if not (media_url or "").strip():
            from apps.campaigns.models import MediaAsset

            asset = (
                MediaAsset.all_objects.filter(id=media_asset_id).first()
                if media_asset_id
                else template.media_asset
            )
            if asset is not None and not _asset_usable(asset):
                return (
                    "The selected image file is no longer on the server. "
                    "Upload the image again or paste a public image link."
                )
    needed = body_placeholder_count(template.body)
    values = [str(v).strip() for v in (body_params or [])]
    if needed and (len(values) < needed or any(not v for v in values[:needed])):
        return f"Fill all {needed} template variable(s) before sending."
    buttons = template.buttons if isinstance(template.buttons, list) else []
    for index, raw in enumerate(buttons):
        if not isinstance(raw, dict):
            continue
        if str(raw.get("type") or "").upper() == "URL" and "{{" in str(raw.get("url") or ""):
            provided = str((button_params or {}).get(str(index)) or (button_params or {}).get(index) or "").strip()
            example = raw.get("example")
            if isinstance(example, list) and example:
                example = example[0]
            example = str(example or "").strip()
            usable_example = bool(example) and not example.startswith("http")
            if not provided and not usable_example:
                return "This template has a dynamic URL button. Enter the button value before sending."
    return None


def _contact_blocked(organization_id, phone10: str):
    from apps.crm.models import Contact

    contacts = Contact.all_objects.filter(organization_id=organization_id, phone__endswith=phone10)
    for contact in contacts:
        if not contact.is_active:
            return contact, "Contact is inactive or opted out."
        tags = [str(tag).lower() for tag in (contact.tags or [])]
        if any(tag in {"opt-out", "optout", "opted_out", "blocked", "unsubscribed"} for tag in tags):
            return contact, "Contact is opted out or blocked."
        fields = contact.custom_fields or {}
        if fields.get("opted_out") or fields.get("blocked"):
            return contact, "Contact is opted out or blocked."
    return (contacts.first() if contacts else None), ""


def _ensure_contact(organization, phone10: str, source_tag: str):
    from apps.crm.models import Contact

    existing = Contact.all_objects.filter(organization=organization, phone__endswith=phone10).first()
    if existing:
        return existing
    tags = [source_tag] if source_tag else []
    # Same phone format as inbound WhatsApp webhooks (91XXXXXXXXXX) so customer
    # replies land in this contact's Live Chat conversation.
    return Contact.all_objects.create(
        organization=organization,
        phone=f"91{phone10}",
        source=Contact.Source.CAMPAIGN,
        tags=tags,
    )


def _render_template_text(template, body_params) -> str:
    import re

    text = str(getattr(template, "body", "") or "")
    values = [str(v) for v in (body_params or [])]

    def repl(match):
        index = int(match.group(1)) - 1
        return values[index] if 0 <= index < len(values) else match.group(0)

    return re.sub(r"\{\{\s*(\d+)\s*\}\}", repl, text)


def _log_inbox_message(batch, phone10: str, wa_id: str) -> None:
    """Show the bulk-sent template in Live Chat so customer replies appear in the same thread."""
    from apps.inbox.message_status import apply_message_status_update, drain_pending_statuses
    from apps.inbox.models import Conversation, Message
    from apps.inbox.realtime import broadcast_outbound_queued

    organization = batch.organization
    from apps.crm.models import Contact

    # Inbound webhooks match contacts by the exact 91XXXXXXXXXX phone, so use the same key.
    contact = Contact.all_objects.filter(organization=organization, phone=f"91{phone10}").first()
    if not contact:
        tags = [batch.source_tag] if batch.source_tag else []
        contact = Contact.all_objects.create(
            organization=organization,
            phone=f"91{phone10}",
            source=Contact.Source.CAMPAIGN,
            tags=tags,
        )
    conversation, _ = Conversation.all_objects.get_or_create(
        organization=organization,
        contact=contact,
        defaults={"status": Conversation.Status.OPEN},
    )
    content = _render_template_text(batch.template, batch.body_params) or f"Template: {batch.template_name}"
    media_url = (batch.media_url or "").strip()
    now = timezone.now()
    message = Message.all_objects.create(
        organization=organization,
        conversation=conversation,
        channel=Message.Channel.WHATSAPP,
        direction=Message.Direction.OUTBOUND,
        message_type=Message.MessageType.TEMPLATE,
        content=content,
        media_url=media_url if media_url.startswith("http") else "",
        template_name=batch.template_name,
        whatsapp_message_id=wa_id,
        status=Message.Status.SENT,
        sent_at=now,
        sender=batch.created_by,
        metadata={
            "template_language": batch.language,
            "bulk_batch_id": str(batch.id),
            "bulk_sender": True,
        },
    )
    conversation.last_message_at = now
    conversation.last_message_preview = content[:255]
    conversation.last_outbound_status = Message.Status.SENT
    conversation.metadata = {
        **(conversation.metadata or {}),
        "last_message_direction": Message.Direction.OUTBOUND,
    }
    conversation.save(update_fields=[
        "last_message_at", "last_message_preview", "last_outbound_status", "metadata", "updated_at",
    ])
    # Apply delivery receipts that arrived before this message row existed.
    drain_pending_statuses(message, broadcast=False)
    try:
        broadcast_outbound_queued(str(organization.id), message, conversation)
    except Exception:
        logger.warning("Bulk inbox broadcast failed", exc_info=True)


def _error_parts(result: dict) -> tuple[str, str]:
    error = result.get("error")
    if not error:
        return "", ""
    if isinstance(error, dict):
        nested = error.get("error") if isinstance(error.get("error"), dict) else error
        code = str(nested.get("code") or nested.get("error_subcode") or "")
        message = str(nested.get("error_user_msg") or nested.get("message") or nested)
        return code[:50], message
    return "", str(error)


def _refresh_counts(batch):
    from apps.campaigns.models import BulkSendRecipient, Campaign, CampaignRecipient

    qs = BulkSendRecipient.all_objects.filter(batch=batch)
    sent = qs.filter(status__in=[
        BulkSendRecipient.Status.ACCEPTED,
        BulkSendRecipient.Status.SENT,
        BulkSendRecipient.Status.DELIVERED,
        BulkSendRecipient.Status.READ,
    ]).count()
    failed = qs.filter(status=BulkSendRecipient.Status.FAILED).count()
    skipped = qs.filter(status=BulkSendRecipient.Status.SKIPPED).count()
    batch.sent_count = sent
    batch.failed_count = failed
    batch.skipped_count = skipped
    batch.save(update_fields=["sent_count", "failed_count", "skipped_count", "updated_at"])
    if batch.campaign_id:
        campaign = Campaign.all_objects.filter(id=batch.campaign_id).first()
        if campaign:
            delivered = qs.filter(status__in=[
                BulkSendRecipient.Status.DELIVERED,
                BulkSendRecipient.Status.READ,
            ]).count()
            read = qs.filter(status=BulkSendRecipient.Status.READ).count()
            campaign.sent_count = sent
            campaign.failed_count = failed
            campaign.delivered_count = delivered
            campaign.read_count = read
            campaign.total_recipients = batch.valid_count
            if batch.status == batch.Status.RUNNING:
                campaign.status = Campaign.Status.RUNNING
            elif batch.status == batch.Status.PAUSED:
                campaign.status = Campaign.Status.PAUSED
            elif batch.status == batch.Status.STOPPED:
                campaign.status = Campaign.Status.CANCELLED
            elif batch.status == batch.Status.COMPLETED:
                campaign.status = Campaign.Status.COMPLETED
            campaign.save()
            for recipient in qs.exclude(status=BulkSendRecipient.Status.QUEUED):
                contact = _ensure_contact(batch.organization, recipient.phone[-10:], batch.source_tag)
                row, _ = CampaignRecipient.all_objects.get_or_create(
                    organization=batch.organization,
                    campaign=campaign,
                    contact=contact,
                )
                mapping = {
                    BulkSendRecipient.Status.FAILED: CampaignRecipient.Status.FAILED,
                    BulkSendRecipient.Status.DELIVERED: CampaignRecipient.Status.DELIVERED,
                    BulkSendRecipient.Status.READ: CampaignRecipient.Status.READ,
                    BulkSendRecipient.Status.SKIPPED: CampaignRecipient.Status.FAILED,
                }
                row.status = mapping.get(recipient.status, CampaignRecipient.Status.SENT)
                row.whatsapp_message_id = recipient.whatsapp_message_id
                row.error_message = recipient.error_message
                row.failure_code = recipient.error_code
                if recipient.status != BulkSendRecipient.Status.QUEUED:
                    row.sent_at = row.sent_at or timezone.now()
                row.save()


def process_batch(batch_id: str):
    from apps.campaigns.models import BulkSendBatch, BulkSendRecipient
    from apps.core.whatsapp_service import WhatsAppService

    close_old_connections()
    lock = _batch_lock(str(batch_id))
    if not lock.acquire(blocking=False):
        return
    try:
        batch = BulkSendBatch.all_objects.select_related("template", "organization").filter(id=batch_id).first()
        if not batch or not batch.template:
            return
        wa = WhatsAppService(batch.organization)
        if not wa.is_configured:
            batch.status = BulkSendBatch.Status.STOPPED
            batch.last_error = "WhatsApp API is not configured for this workspace."
            batch.save(update_fields=["status", "last_error", "updated_at"])
            return
        try:
            components = build_bulk_components(batch.template, batch, wa)
        except Exception as exc:
            logger.exception("Bulk sender could not build template components")
            batch.status = BulkSendBatch.Status.STOPPED
            batch.last_error = str(exc)
            batch.save(update_fields=["status", "last_error", "updated_at"])
            return

        while True:
            batch.refresh_from_db()
            if batch.status == BulkSendBatch.Status.PAUSED:
                return
            if batch.status == BulkSendBatch.Status.STOPPED:
                BulkSendRecipient.all_objects.filter(
                    batch=batch, status=BulkSendRecipient.Status.QUEUED
                ).update(status=BulkSendRecipient.Status.SKIPPED, error_message="Stopped before send", updated_at=timezone.now())
                _refresh_counts(batch)
                return
            if batch.status != BulkSendBatch.Status.RUNNING:
                return

            recipient = (
                BulkSendRecipient.all_objects.filter(batch=batch, status=BulkSendRecipient.Status.QUEUED)
                .order_by("created_at")
                .first()
            )
            if not recipient:
                batch.status = BulkSendBatch.Status.COMPLETED
                batch.save(update_fields=["status", "updated_at"])
                _refresh_counts(batch)
                return

            phone10 = recipient.phone[-10:]
            contact, reason = _contact_blocked(batch.organization_id, phone10)
            if reason:
                recipient.status = BulkSendRecipient.Status.SKIPPED
                recipient.error_message = reason
                recipient.save(update_fields=["status", "error_message", "updated_at"])
                _refresh_counts(batch)
                continue

            to = f"91{phone10}"
            result = wa.send_template(to, batch.template_name, batch.language, components or None)
            if result.get("simulated"):
                recipient.status = BulkSendRecipient.Status.FAILED
                recipient.error_message = "WhatsApp API is not configured for this workspace."
                recipient.save()
            elif result.get("error"):
                code, message = _error_parts(result)
                recipient.status = BulkSendRecipient.Status.FAILED
                recipient.error_code = code
                recipient.error_message = message[:2000]
                recipient.save()
            else:
                wa_id = ""
                messages = result.get("messages") or []
                if messages:
                    wa_id = messages[0].get("id", "")
                recipient.status = BulkSendRecipient.Status.ACCEPTED
                recipient.whatsapp_message_id = wa_id
                recipient.error_message = ""
                recipient.save()
                if contact:
                    contact.last_contacted_at = timezone.now()
                    contact.save(update_fields=["last_contacted_at", "updated_at"])
                try:
                    _log_inbox_message(batch, phone10, wa_id)
                except Exception:
                    logger.exception("Bulk sender could not log message to Live Chat")

            _refresh_counts(batch)
            delay = max(0, min(int(batch.delay_ms or 400), 10000)) / 1000
            if delay:
                time.sleep(delay)
    except Exception:
        logger.exception("Bulk batch %s failed", batch_id)
        try:
            from apps.campaigns.models import BulkSendBatch

            BulkSendBatch.all_objects.filter(id=batch_id, status=BulkSendBatch.Status.RUNNING).update(
                last_error="Bulk send stopped because of an unexpected error.",
                updated_at=timezone.now(),
            )
        except Exception:
            logger.exception("Could not record bulk batch failure")
    finally:
        lock.release()
        close_old_connections()


def start_batch_worker(batch_id: str):
    thread = threading.Thread(target=process_batch, args=(str(batch_id),), daemon=True, name=f"bulk-send-{batch_id}")
    thread.start()
    return thread


def resume_stale_running(batch):
    """Restart a running batch if the worker is gone and recipients are still queued."""
    from apps.campaigns.models import BulkSendBatch, BulkSendRecipient

    if batch.status != BulkSendBatch.Status.RUNNING:
        return
    lock = _batch_lock(str(batch.id))
    if lock.locked():
        return
    if BulkSendRecipient.all_objects.filter(batch=batch, status=BulkSendRecipient.Status.QUEUED).exists():
        start_batch_worker(str(batch.id))


def apply_bulk_status(wa_id: str, msg_status: str, errors=None):
    from apps.campaigns.models import BulkSendRecipient

    if not wa_id:
        return
    recipient = BulkSendRecipient.all_objects.filter(whatsapp_message_id=wa_id).first()
    if not recipient:
        return
    if msg_status == "sent" and recipient.status in {BulkSendRecipient.Status.ACCEPTED, BulkSendRecipient.Status.QUEUED}:
        recipient.status = BulkSendRecipient.Status.SENT
    elif msg_status == "delivered" and recipient.status != BulkSendRecipient.Status.READ:
        recipient.status = BulkSendRecipient.Status.DELIVERED
    elif msg_status == "read":
        recipient.status = BulkSendRecipient.Status.READ
    elif msg_status == "failed":
        recipient.status = BulkSendRecipient.Status.FAILED
        if errors:
            recipient.error_message = str(errors)[:2000]
            if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                recipient.error_code = str(errors[0].get("code") or "")[:50]
    else:
        return
    recipient.save()
    _refresh_counts(recipient.batch)
