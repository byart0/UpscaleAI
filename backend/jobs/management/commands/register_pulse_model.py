from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from jobs.models import AIModel


PULSE_MODEL_SLUG = "pulse-fast-2x"
PULSE_MODEL_DEFAULTS = {
    "name": "PULSE Fast 2x",
    "description": "CPU-based 2x photo upscaling with Phips/PULSE Fast.",
    "task_type": "upscale",
    "is_active": True,
    "is_public": True,
}


class Command(BaseCommand):
    help = "Create or activate the public PULSE Fast 2x model using its stable slug."

    def add_arguments(self, parser):
        parser.add_argument(
            "--source-slug",
            help=(
                "Optionally promote an existing PULSE model record with this slug "
                "instead of creating a new record."
            ),
        )

    @transaction.atomic
    def handle(self, *args, **options):
        model = AIModel.objects.filter(slug=PULSE_MODEL_SLUG).first()
        created = False

        if model is None and options["source_slug"]:
            model = AIModel.objects.filter(slug=options["source_slug"]).first()
            if model is None:
                raise CommandError(
                    f"No AI model exists with source slug {options['source_slug']!r}."
                )
            model.slug = PULSE_MODEL_SLUG
        elif model is None:
            model = AIModel(slug=PULSE_MODEL_SLUG)
            created = True

        if not created and model.task_type not in ("", "upscale"):
            raise CommandError(
                f"Slug {PULSE_MODEL_SLUG!r} belongs to an incompatible "
                f"task type {model.task_type!r}; no model records were changed."
            )

        for field, value in PULSE_MODEL_DEFAULTS.items():
            setattr(model, field, value)
        model.save()

        action = "Created" if created else "Registered"
        self.stdout.write(
            self.style.SUCCESS(
                f"{action} {model.name} with slug {model.slug!r} "
                f"(database ID {model.pk}, active and public)."
            )
        )
