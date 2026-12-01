from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Max

from .constants import BUCKETS, EXPRESSIONS, MOTION_CUES, VIDEO_FORMATS


class CharacterAsset(models.Model):
    name = models.CharField(max_length=32, unique=True)
    trigger_word = models.CharField(max_length=64, help_text="LoRA trigger token")
    visual_lock_prompt = models.TextField()
    reference_image = models.ImageField(upload_to="characters/", blank=True, null=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Episode(models.Model):
    class Bucket(models.TextChoices):
        A = "A", BUCKETS["A"]
        B = "B", BUCKETS["B"]
        C = "C", BUCKETS["C"]
        D = "D", BUCKETS["D"]

    class VideoFormat(models.TextChoices):
        LONG = "LONG_16_9", "Long-form 16:9"
        REEL = "REEL_9_16", "Reel 9:16"

    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        SCRIPTING = "SCRIPTING"
        QC_FAILED = "QC_FAILED"
        SCRIPT_READY = "SCRIPT_READY", "Script ready for review"  # added: awaiting human approval
        SCRIPT_APPROVED = "SCRIPT_APPROVED"
        GENERATING_MEDIA = "GENERATING_MEDIA"
        MEDIA_READY = "MEDIA_READY"
        RENDERING = "RENDERING"
        READY = "READY"
        PUBLISHED = "PUBLISHED"

    parent = models.ForeignKey("self", null=True, blank=True, related_name="reels", on_delete=models.SET_NULL,
                               help_text="Long episode this standalone Reel was spun off from")
    topic_number = models.PositiveIntegerField(unique=True, editable=False)
    title = models.CharField(max_length=200, blank=True)
    topic_idea = models.TextField()
    bucket = models.CharField(max_length=1, choices=Bucket.choices)
    video_format = models.CharField(max_length=16, choices=VideoFormat.choices)
    target_scene_count = models.PositiveIntegerField()

    story_bible = models.JSONField(default=dict, blank=True)
    thumbnail_prompt = models.TextField(blank=True)
    thumbnail_image = models.ImageField(upload_to="thumbnails/", blank=True, null=True)
    fb_metadata = models.JSONField(default=dict, blank=True)
    yt_metadata = models.JSONField(default=dict, blank=True)
    puzzle_post_data = models.JSONField(default=dict, blank=True)

    final_video = models.FileField(upload_to="episodes/", blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    qc_report = models.JSONField(default=list, blank=True)  # last RuleValidator violations

    fb_post_id = models.CharField(max_length=64, blank=True)
    scheduled_publish_time = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["topic_number"]

    def __str__(self):
        return f"#{self.topic_number} {self.title or self.topic_idea[:40]}"

    @property
    def is_reel(self):
        return self.video_format == self.VideoFormat.REEL

    def clean(self):
        cfg = VIDEO_FORMATS.get(self.video_format)
        if cfg and not (cfg["min_scenes"] <= (self.target_scene_count or 0) <= cfg["max_scenes"]):
            raise ValidationError(
                f"{self.video_format} needs {cfg['min_scenes']}-{cfg['max_scenes']} scenes."
            )

    def save(self, *args, **kwargs):
        if not self.topic_number:
            with transaction.atomic():
                last = Episode.objects.aggregate(m=Max("topic_number"))["m"] or 0
                self.topic_number = last + 1
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)


class Scene(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        GENERATED = "GENERATED"
        FAILED = "FAILED"

    episode = models.ForeignKey(Episode, related_name="scenes", on_delete=models.CASCADE)
    scene_number = models.PositiveIntegerField()
    script_text = models.TextField()
    image_prompt = models.TextField(help_text="Clean visual prompt. No text inside the image.")
    characters_present = models.JSONField(default=list, blank=True)
    expression_tag = models.CharField(max_length=24, choices=[(k, k) for k in EXPRESSIONS])
    overlay_text = models.CharField(max_length=40, blank=True)
    motion_cue = models.CharField(max_length=12, choices=[(m, m) for m in MOTION_CUES], default="ZOOM_IN")
    sfx_tag = models.CharField(max_length=40, blank=True)
    bgm_mood = models.CharField(max_length=40, blank=True)

    image_file = models.ImageField(upload_to="scenes/images/", blank=True, null=True)
    audio_file = models.FileField(upload_to="scenes/audio/", blank=True, null=True)
    audio_duration = models.FloatField(blank=True, null=True)
    word_timestamps = models.JSONField(default=list, blank=True)
    rendered_clip = models.FileField(upload_to="scenes/clips/", blank=True, null=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)

    class Meta:
        ordering = ["episode_id", "scene_number"]
        unique_together = [("episode", "scene_number")]

    def __str__(self):
        return f"{self.episode_id}:{self.scene_number}"
