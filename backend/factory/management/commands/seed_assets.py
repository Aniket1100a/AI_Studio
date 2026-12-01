from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from factory.constants import CAST, CAST_SHEET_BOXES
from factory.models import CharacterAsset


class Command(BaseCommand):
    help = "Seed the 5 locked CharacterAsset records and crop their reference images from the master sheet (idempotent)."

    def handle(self, *args, **opts):
        sheet = Path(settings.ASSETS_DIR) / "reference" / "character_sheet.jpeg"
        out_dir = Path(settings.MEDIA_ROOT) / "characters"
        for name, (trigger, lock) in CAST.items():
            obj, created = CharacterAsset.objects.update_or_create(
                name=name, defaults={"trigger_word": trigger, "visual_lock_prompt": lock, "is_active": True})
            if sheet.exists():
                from PIL import Image
                out_dir.mkdir(parents=True, exist_ok=True)
                dest = out_dir / f"{name.lower()}.png"
                Image.open(sheet).convert("RGB").crop(CAST_SHEET_BOXES[name]).save(dest)
                obj.reference_image.name = f"characters/{dest.name}"
                obj.save(update_fields=["reference_image"])
            self.stdout.write(f"{'created' if created else 'updated'} {obj.name} ({trigger})")
