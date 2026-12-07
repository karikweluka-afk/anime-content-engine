"""Canonical music genres and deterministic profile classification."""

GENRES = {
    "sad": {
        "label": "Sad Music",
        "terms": ("sad", "grief", "loss", "lonely", "loneliness", "heartbreak", "melancholy", "depressed", "mourning", "emotional", "pain", "tragic"),
    },
    "party": {
        "label": "Party Music",
        "terms": ("party", "celebration", "dance", "club", "hype", "fun", "festive", "energetic", "upbeat", "rave"),
    },
    "motivation": {
        "label": "Motivation Music",
        "terms": ("motivation", "motivational", "resilience", "overcome", "determination", "triumph", "inspiring", "inspiration", "perseverance", "ambition"),
    },
    "workout": {
        "label": "Workout Music",
        "terms": ("workout", "training", "gym", "fitness", "intense", "aggressive", "power", "high energy", "heavy drums", "adrenaline"),
    },
}


def normalize_genre(value):
    genre = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {"sad_music": "sad", "party_music": "party", "motivation_music": "motivation",
               "motivational": "motivation", "workout_music": "workout", "gym": "workout"}
    genre = aliases.get(genre, genre)
    if genre not in GENRES:
        raise ValueError(f"Unsupported music genre '{value}'. Choose one of: {', '.join(GENRES)}")
    return genre


def classify_profile_genre(tags=None, emotional_state="", personality="", story="", musical_direction=""):
    """Honor an explicit genre:<name> tag; otherwise use deterministic keyword scoring."""
    tags = tags or []
    for tag in tags:
        raw = str(tag).strip().lower()
        if raw.startswith("genre:"):
            return normalize_genre(raw.split(":", 1)[1])
    text = " ".join([str(x or "") for x in [*tags, emotional_state, personality, story, musical_direction]]).lower()
    scores = {
        genre: sum(1 for term in spec["terms"] if term in text)
        for genre, spec in GENRES.items()
    }
    if not any(scores.values()):
        return "motivation"
    # Stable tie-break follows this explicit priority order.
    return max(("sad", "party", "motivation", "workout"), key=lambda genre: scores[genre])
