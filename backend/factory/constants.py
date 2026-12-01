"""Locked brand identity for Primal Blueprint. Never generate ad-hoc variants of these."""

STYLE_LOCK = (
    "2d flat vector art, minimalistic stickman cartoon style, pure white face with simple black dot eyes and simple mouth, "
    "black stick figure arms and legs, pure white hands, thick solid black outlines, flat solid warm earthy colors, "
    "no shading, no gradients, clean vector illustration, prehistoric background, parchment paper texture aesthetic"
)

# Crop boxes (left, top, right, bottom) of each character on assets/reference/character_sheet.jpeg (1535x876).
CAST_SHEET_BOXES = {
    "KAEL": (50, 230, 320, 820), "LYRA": (370, 260, 580, 820), "TOR": (610, 240, 890, 820),
    "OREN": (920, 270, 1240, 825), "KAYA": (1270, 235, 1470, 825),
}

# name -> (LoRA trigger word, locked visual description)
CAST = {
    "KAEL": (
        "pbkael",
        "young beardless male, messy dark hair, brown fur tunic with tied rope belt, fur-wrapped boots",
    ),
    "LYRA": (
        "pblyra",
        "young female, long dark hair in two braids, light brown hide dress with shell and bone trim",
    ),
    "TOR": (
        "pbtor",
        "mid-age broad-shouldered male, short brown beard, heavy grey fur pelt over shoulders, "
        "brown tunic, fur boots",
    ),
    "OREN": (
        "pboren",
        "elder male, bald head, long full white beard, brown fur-trimmed cloak, holding a carved wooden staff",
    ),
    "KAYA": (
        "pbkaya",
        "elder female, grey hair tied in a bun with a bone pin, spotted animal-hide shawl over brown dress",
    ),
}

# expression tag -> prompt fragment injected into the image prompt
EXPRESSIONS = {  # fragments mirror assets/reference/expression_sheet.jpeg
    "SAD_CRYING": "sad crying face, downturned brows, blue tears streaming, deep frown",
    "SCARED_TERRIFIED": "terrified face, wide round eyes with tiny pupils, sweat drops flying, wavy trembling mouth",
    "CONFUSED": "confused face, one raised eyebrow, wavy squiggle mouth, small question mark floating nearby",
    "ANGRY_FURIOUS": "furious angry face tinted red, slanted brows, gritted teeth, steam puffs from the head",
    "EXHAUSTED_TIRED": "exhausted face, heavy dark eye bags, droopy half-closed eyes, small zzz and a sweat drop",
    "LAUGHING_HYSTERICAL": "hysterical laughing face, eyes squeezed into closed arrows, huge open mouth, tears of joy",
    "JOYFUL": "joyful face, closed happy curved eyes, gentle wide smile",
    "SHOCK": "shocked face, wide round eyes with small pupils, open mouth, one big sweat drop",
    "FREEZING_BONE_PAIN": "freezing face tinted icy blue, chattering teeth, wincing eyes, shivering in bone-deep pain",
    "FOCUSED_HUNTER": "focused hunter face, sharp angled brows, narrowed eyes, flat determined mouth",
    "SMIRK_CLEVER": "clever smirk, one brow raised, half-lidded eyes, one-sided grin",
}

MOTION_CUES = ["ZOOM_IN", "ZOOM_OUT", "PAN_LEFT", "PAN_RIGHT", "STATIC"]

BUCKETS = {
    "A": "Hygiene / Body",
    "B": "Dating / Privacy",
    "C": "Daily Logistics / Predators",
    "D": "DNA / Body Glitches",
}

VIDEO_FORMATS = {
    "LONG_16_9": {"min_scenes": 270, "max_scenes": 300, "size": (1920, 1080)},
    "REEL_9_16": {"min_scenes": 10, "max_scenes": 10, "size": (1080, 1920)},
}

FB_DISCLAIMER = "Educational historical animation."
