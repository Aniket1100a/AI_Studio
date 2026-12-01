"""Run: python -m pytest factory/tests -q   (no Django needed for the validator)."""
from factory.services.validators import RuleValidator
from factory.sample_reel import SAMPLE_REEL
from factory.services.validators import RuleValidator as V, count_words, sanitize_tts

GOOD_FB = {
    "clean_title": "Why Cavemen Never Got Cavities",
    "body": "No brush, no paste, and still perfect teeth. The reason is stranger than you think.",
    "cta": "Comment YES or NO: would you chew a twig?",
    "hashtags": ["#history", "#teeth", "#survival"],
}


def scene(n, text, **kw):
    base = {"scene_number": n, "script_text": text, "image_prompt": "a hunter chewing a twig by a fire",
            "characters_present": [], "expression_tag": "FOCUSED_HUNTER", "overlay_text": "", "motion_cue": "ZOOM_IN"}
    base.update(kw)
    return base


def test_sanitize():
    assert sanitize_tts("He waited 35.5 days — maybe (loudly) [sfx]") == "He waited thirty-five point five days maybe"
    assert sanitize_tts("50,000 BC") == "fifty thousand BC"
    assert sanitize_tts("92% miss this") == "ninety-two percent miss this"
    assert sanitize_tts("the 3rd night") == "the third night"


def test_long_form_word_count():
    assert V.validate_scene(scene(10, "Their teeth stayed strong without any brush"), "LONG_16_9").ok  # 7
    assert not V.validate_scene(scene(10, "Too short here"), "LONG_16_9").ok
    assert not V.validate_scene(scene(10, "This line is far too long for one short scene"), "LONG_16_9").ok


def test_numbers_count_as_spoken_words():
    # "35.5" -> "thirty-five point five" = 4 spoken words
    assert count_words(sanitize_tts("35.5")) == 4


def test_cold_names_only_blocked_in_first_five():
    assert not V.validate_scene(scene(3, "Kael found the cave before dawn today"), "LONG_16_9").ok
    assert V.validate_scene(scene(6, "Kael found the cave before dawn today"), "LONG_16_9").ok


def test_packaging_names():
    r = V.check_names_in_packaging("Why Tor Never Bathed", "", {})
    assert not r.ok
    assert V.check_names_in_packaging("Why Nobody Bathed", "a cold river", GOOD_FB).ok


def test_image_prompt_must_be_textless():
    assert not V.validate_scene(scene(8, "Their teeth stayed strong without any brush",
                                      image_prompt="cave wall with a sign that says DANGER"), "LONG_16_9").ok


def test_sample_reel_passes():
    beats = [dict(scene(i + 1, b["script_text"]), **{k: v for k, v in b.items() if k != "script_text"})
             for i, b in enumerate(SAMPLE_REEL)]
    for b in beats:
        assert V.validate_scene(b, "REEL_9_16").ok, V.validate_scene(b, "REEL_9_16").messages()
    assert V.validate_reel_total(beats).ok


def test_reel_trailer_blocked():
    s = scene(10, "Watch the full video in the comments for the rest", motion_cue="ZOOM_IN")
    assert not V.validate_scene(s, "REEL_9_16").ok


def test_fb_metadata():
    assert V.check_fb_metadata(GOOD_FB).ok
    assert "Educational historical animation." in V.build_caption(GOOD_FB)
    assert not V.check_fb_metadata({**GOOD_FB, "body": "Not for kids, an adult topic."}).ok
    assert not V.check_fb_metadata({**GOOD_FB, "hashtags": ["#a", "#b"]}).ok
    assert not V.check_fb_metadata({**GOOD_FB, "hashtags": [f"#t{i}" for i in range(6)]}).ok
    assert not V.check_fb_metadata({**GOOD_FB, "cta": "Tell us what you think"}).ok
    assert not V.check_fb_metadata({**GOOD_FB, "body": "teeth, brush, paste, floss, mint, dentist"}).ok


def test_topic_filter_and_buckets():
    assert not V.check_topic("The Paradox of Ancient Diplomacy", "", "A").ok
    assert not V.check_topic("Why Nobody Smelled", "", "E").ok
    assert V.check_topic("How Cavemen Cleaned Their Teeth", "", "A").ok


def test_repetition():
    existing = [(1, "How Cavemen Cleaned Their Teeth", "tooth cleaning with twigs")]
    assert V.find_repetitions("How Cavemen Cleaned Their Teeth Daily", "", existing)
    assert not V.find_repetitions("Why Cavemen Never Got Lost At Night", "navigation by stars", existing)


def test_safe_zones():
    r = V.reel_safe_rect(1080, 1920)
    assert (r["y0"], r["y1"], r["x1"]) == (288, 1440, 918)
    t = V.thumbnail_safe_rect(1280, 720)
    assert t["x1"] - t["x0"] == 576


# ---- v2 master-prompt laws -------------------------------------------------
def _long(n=300, **over):
    base = {i: {"scene_number": i, "script_text": "Cold wind bites the sleeping hunters tonight", "overlay_text": ""} for i in range(1, n + 1)}
    for k, v in over.items():
        base[int(k[1:])]["script_text"] = v
    return list(base.values())


def test_long_structure_requires_bridge_and_blocks_early_ask():
    r = RuleValidator.check_long_structure(_long(s5="Follow us for more", s22="Follow the Page now"))
    rules = {v.rule for v in r.violations}
    assert "R6-EARLYASK" in rules and "R8-BRIDGE" in rules
    ok = RuleValidator.check_long_structure(_long(
        s22="Follow Primal Blueprint for more", s150="Would you survive? Comment YES or NO",
        s297="Vote now. Option A, the wolf pack.", s299="Or Option B, the frozen lake."))
    assert ok.ok and not ok.violations


def test_bio_and_timestamp_and_puzzle_bridge():
    sc = {"scene_number": 9, "script_text": "Six words are spoken right here", "image_prompt": "Kael (20, hunter) crouches",
          "characters_present": ["KAEL"], "expression_tag": "SHOCK", "motion_cue": "ZOOM_IN", "overlay_text": "AT 04:15"}
    rules = {v.rule for v in RuleValidator.validate_scene(sc, "LONG_16_9").violations}
    assert {"R12-BIO", "R16-TIMESTAMP"} <= rules
    assert not RuleValidator.check_puzzle({"caption": "92% miss it."}).ok
    assert RuleValidator.check_puzzle({"caption": "92% miss it. Follow Primal Blueprint for tomorrow's test!"}).ok
