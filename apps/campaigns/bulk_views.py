import csv
import io

from django.http import HttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated

from apps.campaigns.bulk_numbers import numbers_from_upload, normalize_indian_mobile, validate_numbers
from apps.campaigns.bulk_sender import (
    header_format,
    resume_stale_running,
    start_batch_worker,
    validate_send_ready,
)
from apps.campaigns.models import BulkSendBatch, BulkSendRecipient, Campaign, WhatsAppTemplate
from apps.core.exceptions import APIResponse
from apps.core.permissions import IsOrganizationMember
from apps.core.whatsapp_service import WhatsAppService


def _org(request):
    return getattr(request, "organization", None)


def _batch_payload(batch, include_rows=True):
    recipients = list(
        BulkSendRecipient.all_objects.filter(batch=batch).order_by("created_at").values(
            "id", "phone", "status", "whatsapp_message_id", "error_code", "error_message", "updated_at"
        )
    ) if include_rows else []
    queued = sum(1 for row in recipients if row["status"] == BulkSendRecipient.Status.QUEUED) if include_rows else 0
    delivered = sum(
        1 for row in recipients
        if row["status"] in {BulkSendRecipient.Status.DELIVERED, BulkSendRecipient.Status.READ}
    ) if include_rows else 0
    rows = []
    for row in recipients:
        phone = row["phone"]
        rows.append({
            "id": str(row["id"]),
            "phone": phone if str(phone).startswith("+") else f"+{phone}" if str(phone).startswith("91") else f"+91{phone}",
            "status": row["status"],
            "message_id": row["whatsapp_message_id"],
            "error_code": row["error_code"],
            "error": row["error_message"],
            "updated_at": row["updated_at"].isoformat() if row["updated_at"] else "",
        })
    return {
        "id": str(batch.id),
        "batchName": batch.name,
        "templateName": batch.template_name,
        "language": batch.language,
        "mediaUrl": batch.media_url,
        "status": batch.status,
        "isTest": batch.is_test,
        "totalInput": batch.total_input,
        "validCount": batch.valid_count,
        "duplicateRemoved": batch.duplicate_removed,
        "invalidRemoved": batch.invalid_removed,
        "sentCount": batch.sent_count,
        "failedCount": batch.failed_count,
        "skippedCount": batch.skipped_count,
        "queuedCount": queued,
        "deliveredCount": delivered,
        "lastError": batch.last_error,
        "campaignId": str(batch.campaign_id) if batch.campaign_id else "",
        "createdAt": batch.created_at.isoformat() if batch.created_at else "",
        "results": rows,
    }


def _get_batch(request, batch_id):
    return BulkSendBatch.all_objects.filter(id=batch_id, organization=request.organization).first()


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
def bulk_status(request):
    org = request.organization
    wa = WhatsAppService(org)
    live = bool(wa.is_configured)
    return APIResponse.success({
        "live": live,
        "whatsappApiStatus": "LIVE" if live else "not configured",
        "phoneNumberId": org.whatsapp_phone_number_id or "",
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
def bulk_templates(request):
    qs = WhatsAppTemplate.objects.filter(organization=request.organization).order_by("name", "language")
    status = (request.query_params.get("status") or "APPROVED").upper()
    items = []
    for template in qs:
        approved = str(template.status).lower() == "approved" or str(template.meta_status or "").upper() == "APPROVED"
        if status == "APPROVED" and not approved:
            continue
        items.append({
            "id": str(template.id),
            "name": template.name,
            "language": template.language,
            "category": template.category,
            "status": template.status,
            "meta_status": template.meta_status,
            "header": template.header or {},
            "body": template.body,
            "footer": template.footer,
            "buttons": template.buttons or [],
            "variables": template.variables or [],
            "media_asset": str(template.media_asset_id) if template.media_asset_id else "",
            "headerFormat": header_format(template),
        })
    return APIResponse.success(items)


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
@parser_classes([JSONParser, MultiPartParser, FormParser])
def bulk_validate_numbers(request):
    text = request.data.get("numbersText") or request.data.get("text") or ""
    upload = request.FILES.get("file")
    if upload:
        try:
            text = f"{text}\n{numbers_from_upload(upload.name, upload.read())}"
        except Exception as exc:
            return APIResponse.error(f"Could not read that file: {exc}")
    result = validate_numbers(str(text))
    result["cleanedText"] = "\n".join(result["display"])
    return APIResponse.success(result)


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
def bulk_list(request):
    batches = BulkSendBatch.all_objects.filter(organization=request.organization).order_by("-created_at")[:30]
    return APIResponse.success([_batch_payload(batch, include_rows=False) for batch in batches])


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
def bulk_send(request):
    org = request.organization
    data = request.data
    batch_name = str(data.get("batchName") or data.get("batch_name") or "").strip()
    if not batch_name:
        return APIResponse.error("Campaign name is required.")

    template_id = data.get("templateId") or data.get("template_id")
    template_name = str(data.get("templateName") or data.get("template_name") or "").strip()
    language = str(data.get("language") or "").strip()
    template = None
    if template_id:
        template = WhatsAppTemplate.objects.filter(organization=org, id=template_id).first()
    if not template and template_name:
        qs = WhatsAppTemplate.objects.filter(organization=org, name=template_name)
        if language:
            template = qs.filter(language=language).first() or qs.first()
        else:
            template = qs.filter(status="approved").first() or qs.first()
    if not template:
        return APIResponse.error("Choose an approved template.")

    language = language or template.language or "en"
    body_params = data.get("bodyParams") or data.get("body_params") or []
    if not isinstance(body_params, list):
        body_params = []
    header_media = data.get("headerMedia") or data.get("header_media") or {}
    if not isinstance(header_media, dict):
        header_media = {}
    media_url = str(header_media.get("url") or data.get("mediaUrl") or "").strip()
    filename = str(header_media.get("filename") or data.get("filename") or "").strip()
    media_asset_id = str(header_media.get("mediaAssetId") or header_media.get("media_asset_id") or data.get("mediaAssetId") or "").strip()
    button_params = data.get("buttonParams") or data.get("button_params") or {}
    if not isinstance(button_params, dict):
        button_params = {}
    header_params = data.get("headerParams") or []

    problem = validate_send_ready(template, media_url, media_asset_id, body_params, button_params)
    if problem:
        return APIResponse.error(problem)

    wa = WhatsAppService(org)
    if not wa.is_configured:
        return APIResponse.error("WhatsApp API is not LIVE for this workspace. Connect WhatsApp before sending.")

    test_only = bool(data.get("testOnly") or data.get("test_only"))
    numbers_text = str(data.get("numbersText") or data.get("numbers_text") or "")
    if test_only:
        test_number = str(data.get("testNumber") or data.get("test_number") or "").strip()
        normalized = normalize_indian_mobile(test_number)
        if not normalized:
            return APIResponse.error("Enter a valid Indian test number.")
        parsed = validate_numbers(normalized)
    else:
        parsed = validate_numbers(numbers_text)
    if not parsed["valid"]:
        return APIResponse.error("Add at least one valid Indian mobile number.")

    delay_ms = data.get("delayMs", data.get("delay_ms", 400))
    try:
        delay_ms = int(delay_ms)
    except (TypeError, ValueError):
        delay_ms = 400
    delay_ms = max(0, min(delay_ms, 10000))
    source_tag = str(data.get("sourceTag") or data.get("source_tag") or data.get("leadSource") or "").strip()[:100]

    campaign = Campaign.all_objects.create(
        organization=org,
        name=batch_name if not test_only else f"{batch_name} (test)",
        campaign_type=Campaign.CampaignType.BROADCAST,
        template=template,
        status=Campaign.Status.RUNNING,
        audience_filter={"source": "bulk-sender", "tag": source_tag},
        total_recipients=parsed["valid_count"],
        created_by=request.user if request.user.is_authenticated else None,
        message_content=f"Bulk template {template.name}",
    )
    batch = BulkSendBatch.all_objects.create(
        organization=org,
        name=batch_name,
        template=template,
        template_name=template.name,
        language=language,
        media_url=media_url,
        media_filename=filename,
        source_tag=source_tag,
        body_params=[str(v) for v in body_params],
        send_config={
            "media_asset_id": media_asset_id,
            "button_params": button_params,
            "header_params": header_params if isinstance(header_params, list) else [],
            "header_type": str(header_media.get("type") or header_format(template)),
        },
        delay_ms=delay_ms,
        total_input=parsed["total_input"],
        valid_count=parsed["valid_count"],
        duplicate_removed=parsed["duplicate_removed"],
        invalid_removed=parsed["invalid_removed"],
        status=BulkSendBatch.Status.RUNNING,
        is_test=test_only,
        campaign=campaign,
        created_by=request.user if request.user.is_authenticated else None,
    )
    BulkSendRecipient.all_objects.bulk_create([
        BulkSendRecipient(
            organization=org,
            batch=batch,
            phone=number,
            status=BulkSendRecipient.Status.QUEUED,
        )
        for number in parsed["valid"]
    ])
    start_batch_worker(str(batch.id))
    return APIResponse.success(_batch_payload(batch), message="Bulk send started")


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
def bulk_detail(request, batch_id):
    batch = _get_batch(request, batch_id)
    if not batch:
        return APIResponse.error("Batch not found.", status_code=404)
    resume_stale_running(batch)
    batch.refresh_from_db()
    return APIResponse.success(_batch_payload(batch))


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
def bulk_pause(request, batch_id):
    batch = _get_batch(request, batch_id)
    if not batch:
        return APIResponse.error("Batch not found.", status_code=404)
    if batch.status != BulkSendBatch.Status.RUNNING:
        return APIResponse.error("Only a running batch can be paused.")
    batch.status = BulkSendBatch.Status.PAUSED
    batch.save(update_fields=["status", "updated_at"])
    if batch.campaign_id:
        Campaign.all_objects.filter(id=batch.campaign_id).update(status=Campaign.Status.PAUSED, updated_at=timezone.now())
    return APIResponse.success(_batch_payload(batch), message="Paused")


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
def bulk_resume(request, batch_id):
    batch = _get_batch(request, batch_id)
    if not batch:
        return APIResponse.error("Batch not found.", status_code=404)
    if batch.status != BulkSendBatch.Status.PAUSED:
        return APIResponse.error("Only a paused batch can be resumed.")
    batch.status = BulkSendBatch.Status.RUNNING
    batch.save(update_fields=["status", "updated_at"])
    start_batch_worker(str(batch.id))
    return APIResponse.success(_batch_payload(batch), message="Resumed")


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
def bulk_stop(request, batch_id):
    batch = _get_batch(request, batch_id)
    if not batch:
        return APIResponse.error("Batch not found.", status_code=404)
    if batch.status not in {BulkSendBatch.Status.RUNNING, BulkSendBatch.Status.PAUSED}:
        return APIResponse.error("This batch is not running.")
    batch.status = BulkSendBatch.Status.STOPPED
    batch.save(update_fields=["status", "updated_at"])
    if batch.status == BulkSendBatch.Status.STOPPED:
        BulkSendRecipient.all_objects.filter(batch=batch, status=BulkSendRecipient.Status.QUEUED).update(
            status=BulkSendRecipient.Status.SKIPPED,
            error_message="Stopped before send",
            updated_at=timezone.now(),
        )
    if batch.campaign_id:
        Campaign.all_objects.filter(id=batch.campaign_id).update(status=Campaign.Status.CANCELLED, updated_at=timezone.now())
    batch.refresh_from_db()
    return APIResponse.success(_batch_payload(batch), message="Stopped")


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsOrganizationMember])
def bulk_failed_csv(request, batch_id):
    batch = _get_batch(request, batch_id)
    if not batch:
        return APIResponse.error("Batch not found.", status_code=404)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["phone", "status", "error_code", "error"])
    failed = BulkSendRecipient.all_objects.filter(
        batch=batch,
        status__in=[BulkSendRecipient.Status.FAILED, BulkSendRecipient.Status.SKIPPED],
    ).order_by("created_at")
    for row in failed:
        writer.writerow([f"+91{row.phone[-10:]}", row.status, row.error_code, row.error_message])
    response = HttpResponse(buffer.getvalue(), content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{batch.name}-failed.csv"'
    return response
