from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.campaigns.bulk_views import (
    bulk_detail,
    bulk_failed_csv,
    bulk_list,
    bulk_pause,
    bulk_resume,
    bulk_send,
    bulk_status,
    bulk_stop,
    bulk_templates,
    bulk_validate_numbers,
)
from apps.campaigns.views import CampaignViewSet, MediaAssetViewSet, WhatsAppTemplateViewSet

router = DefaultRouter()
router.register("media", MediaAssetViewSet, basename="media-asset")
router.register("templates", WhatsAppTemplateViewSet, basename="template")
router.register("", CampaignViewSet, basename="campaign")

urlpatterns = [
    path("bulk/status/", bulk_status, name="bulk-status"),
    path("bulk/templates/", bulk_templates, name="bulk-templates"),
    path("bulk/validate-numbers/", bulk_validate_numbers, name="bulk-validate-numbers"),
    path("bulk/send/", bulk_send, name="bulk-send"),
    path("bulk/", bulk_list, name="bulk-list"),
    path("bulk/<uuid:batch_id>/", bulk_detail, name="bulk-detail"),
    path("bulk/<uuid:batch_id>/pause/", bulk_pause, name="bulk-pause"),
    path("bulk/<uuid:batch_id>/resume/", bulk_resume, name="bulk-resume"),
    path("bulk/<uuid:batch_id>/stop/", bulk_stop, name="bulk-stop"),
    path("bulk/<uuid:batch_id>/failed.csv", bulk_failed_csv, name="bulk-failed-csv"),
    path("", include(router.urls)),
]
