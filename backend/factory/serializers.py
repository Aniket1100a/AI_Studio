from rest_framework import serializers

from .constants import VIDEO_FORMATS
from .models import CharacterAsset, Episode, Scene
from .services.validators import RuleValidator, sanitize_tts


class CharacterAssetSerializer(serializers.ModelSerializer):
    class Meta:
        model = CharacterAsset
        fields = "__all__"


class SceneSerializer(serializers.ModelSerializer):
    qc = serializers.SerializerMethodField()

    class Meta:
        model = Scene
        fields = "__all__"
        read_only_fields = [
            "episode", "scene_number", "image_file", "audio_file", "audio_duration",
            "word_timestamps", "rendered_clip", "status",
        ]

    def get_qc(self, obj):
        res = RuleValidator.validate_scene(
            {
                "scene_number": obj.scene_number, "script_text": obj.script_text,
                "image_prompt": obj.image_prompt, "characters_present": obj.characters_present,
                "expression_tag": obj.expression_tag, "overlay_text": obj.overlay_text,
                "motion_cue": obj.motion_cue,
            },
            obj.episode.video_format,
        )
        return res.messages()

    def validate_script_text(self, value):
        # Store TTS-clean text so what the reviewer sees is what gets spoken.
        return sanitize_tts(value)

    def validate(self, attrs):
        # User edits in the Script Review UI are re-checked, but never silently blocked:
        # errors come back with the 400 so the UI can show them.
        merged = {
            "scene_number": self.instance.scene_number if self.instance else None,
            "script_text": attrs.get("script_text", getattr(self.instance, "script_text", "")),
            "image_prompt": attrs.get("image_prompt", getattr(self.instance, "image_prompt", "")),
            "characters_present": attrs.get("characters_present", getattr(self.instance, "characters_present", [])),
            "expression_tag": attrs.get("expression_tag", getattr(self.instance, "expression_tag", "")),
            "overlay_text": attrs.get("overlay_text", getattr(self.instance, "overlay_text", "")),
            "motion_cue": attrs.get("motion_cue", getattr(self.instance, "motion_cue", "")),
        }
        fmt = self.instance.episode.video_format if self.instance else "LONG_16_9"
        res = RuleValidator.validate_scene(merged, fmt)
        if not res.ok:
            raise serializers.ValidationError({"rule_violations": res.messages()})
        return attrs


class EpisodeListSerializer(serializers.ModelSerializer):
    scene_count = serializers.IntegerField(source="scenes.count", read_only=True)

    class Meta:
        model = Episode
        fields = [
            "id", "topic_number", "title", "bucket", "video_format", "target_scene_count",
            "status", "scene_count", "created_at", "fb_post_id",
        ]


class EpisodeDetailSerializer(serializers.ModelSerializer):
    scenes = SceneSerializer(many=True, read_only=True)
    caption_preview = serializers.SerializerMethodField()
    caption_qc = serializers.SerializerMethodField()

    class Meta:
        model = Episode
        fields = "__all__"
        read_only_fields = ["topic_number", "status", "qc_report", "final_video", "fb_post_id"]

    def get_caption_preview(self, obj):
        return RuleValidator.build_caption(obj.fb_metadata) if obj.fb_metadata else ""

    def get_caption_qc(self, obj):
        return RuleValidator.check_fb_metadata(obj.fb_metadata).messages() if obj.fb_metadata else []


class EpisodeCreateSerializer(serializers.ModelSerializer):
    """Episode Creator Form. topic_idea may be blank when the user clicks 'Auto-Pitch'."""

    class Meta:
        model = Episode
        fields = ["id", "topic_idea", "bucket", "video_format", "target_scene_count"]

    def validate(self, attrs):
        cfg = VIDEO_FORMATS[attrs["video_format"]]
        attrs.setdefault("target_scene_count", cfg["min_scenes"] if attrs["video_format"] == "REEL_9_16" else 285)
        if not cfg["min_scenes"] <= attrs["target_scene_count"] <= cfg["max_scenes"]:
            raise serializers.ValidationError(
                {"target_scene_count": f"{attrs['video_format']} needs {cfg['min_scenes']}-{cfg['max_scenes']} scenes."}
            )
        res = RuleValidator.check_topic("", attrs.get("topic_idea", ""), attrs["bucket"])
        if not res.ok:
            raise serializers.ValidationError({"topic_idea": res.messages()})
        return attrs
