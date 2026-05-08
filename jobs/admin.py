from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from django.utils.timesince import timesince
from .models import AIModel, Job, JobFile


@admin.register(AIModel)
class AIModelAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "task_type", "is_active", "is_public", "job_count")
    list_filter = ("is_active", "is_public", "task_type", "created_at")
    search_fields = ("name", "slug", "description")
    prepopulated_fields = {"slug": ("name",)}
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        ("Basic Info", {"fields": ("name", "slug", "description")}),
        ("Configuration", {"fields": ("task_type",)}),
        ("Status", {"fields": ("is_active", "is_public")}),
        ("Timestamps", {"fields": ("created_at", "updated_at")}),
    )

    def job_count(self, obj):
        count = obj.jobs.count()
        return format_html(
            '<span style="background-color: #417690; color: white; padding: 3px 9px; border-radius: 3px;">{}</span>',
            count
        )
    job_count.short_description = "Jobs"


class JobFileInline(admin.TabularInline):
    model = JobFile
    extra = 0
    readonly_fields = ("file_type", "storage_path", "stored_name", "original_name", "mime_type", "size_bytes", "sha256_hash", "created_at")
    can_delete = False
    fields = ("file_type", "storage_path", "mime_type", "size_bytes", "sha256_hash", "is_temporary", "expires_at")


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "ai_model_name",
        "status_colored",
        "processing_time",
        "queue_name",
        "created_when",
    )
    list_filter = ("status", "ai_model", "queue_name", "created_at", "updated_at")
    search_fields = ("id", "ai_model__name", "error_message")
    readonly_fields = (
        "id",
        "ai_model",
        "status",
        "input_filename",
        "output_filename",
        "error_message",
        "queue_name",
        "started_at",
        "finished_at",
        "created_at",
        "updated_at",
        "display_processing_time",
    )
    date_hierarchy = "created_at"
    inlines = [JobFileInline]

    fieldsets = (
        ("Job Info", {"fields": ("id", "ai_model", "status")}),
        (
            "Files",
            {"fields": ("input_filename", "output_filename")},
        ),
        (
            "Processing",
            {
                "fields": (
                    "queue_name",
                    "parameters_json",
                    "display_processing_time",
                    "started_at",
                    "finished_at",
                    "expires_at",
                )
            },
        ),
        ("Error Handling", {"fields": ("error_message",)}),
        ("Timestamps", {"fields": ("created_at", "updated_at")}),
    )

    def ai_model_name(self, obj):
        return obj.ai_model.name
    ai_model_name.short_description = "AI Model"

    def status_colored(self, obj):
        colors = {
            Job.Status.QUEUED: "#FFA500",
            Job.Status.PROCESSING: "#0066CC",
            Job.Status.COMPLETED: "#28a745",
            Job.Status.FAILED: "#dc3545",
            Job.Status.EXPIRED: "#6c757d",
        }
        color = colors.get(obj.status, "#999999")
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 9px; border-radius: 3px;">{}</span>',
            color,
            obj.get_status_display(),
        )
    status_colored.short_description = "Status"

    def processing_time(self, obj):
        if obj.processing_time_ms:
            seconds = obj.processing_time_ms / 1000
            return f"{seconds:.2f}s"
        return "-"
    processing_time.short_description = "Processing Time"

    def created_when(self, obj):
        return format_html(
            '<span title="{}">{}</span>',
            obj.created_at.isoformat(),
            timesince(obj.created_at),
        )
    created_when.short_description = "Created"

    def display_processing_time(self, obj):
        if obj.processing_time_ms:
            seconds = obj.processing_time_ms / 1000
            return f"{seconds:.2f} seconds ({obj.processing_time_ms} ms)"
        elif obj.status == Job.Status.PROCESSING:
            return "Currently processing..."
        return "-"
    display_processing_time.short_description = "Processing Time"

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(JobFile)
class JobFileAdmin(admin.ModelAdmin):
    list_display = ("id", "file_type", "job_id", "mime_type", "size_display", "is_temporary", "created_at")
    list_filter = ("file_type", "mime_type", "is_temporary", "created_at")
    search_fields = ("job__id", "storage_path", "original_name", "stored_name")
    readonly_fields = (
        "job",
        "file_type",
        "storage_path",
        "stored_name",
        "original_name",
        "mime_type",
        "size_bytes",
        "sha256_hash",
        "created_at",
        "updated_at",
    )

    fieldsets = (
        ("File Info", {"fields": ("job", "file_type", "original_name", "stored_name")}),
        (
            "Storage",
            {"fields": ("storage_path", "mime_type", "size_bytes", "sha256_hash")},
        ),
        ("Status", {"fields": ("is_temporary", "expires_at")}),
        ("Timestamps", {"fields": ("created_at", "updated_at")}),
    )

    def size_display(self, obj):
        if obj.size_bytes:
            mb = obj.size_bytes / (1024 * 1024)
            return f"{mb:.2f} MB"
        return "-"
    size_display.short_description = "Size"

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

