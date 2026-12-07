"""Canonical mix taxonomy and deterministic profile classification.

Genre assignment is metadata-driven. It never calls an LLM, so classification
cannot consume provider quota or change between worker restarts.
"""
import re

GENRES = {
    "sad": {"label": "Sad Music", "terms": ("sad", "grief", "loss", "lonely", "loneliness", "melancholy", "mourning", "pain", "tragic", "sorrow")},
    "heartbreak": {"label": "Heartbreak Music", "terms": ("heartbreak", "breakup", "broken heart", "betrayal", "separation", "lost love", "unrequited")},
    "chill": {"label": "Chill Music", "terms": ("chill", "relaxed", "laid back", "mellow", "easygoing", "calm")},
    "lo_fi": {"label": "Lo-Fi Music", "terms": ("lo-fi", "lo fi", "lofi", "vinyl", "dusty", "tape hiss", "study beats")},
    "ambient": {"label": "Ambient Music", "terms": ("ambient", "atmospheric", "soundscape", "drone", "ethereal", "spacious")},
    "focus": {"label": "Focus Music", "terms": ("focus", "concentration", "study", "deep work", "productive", "instrumental study")},
    "sleep": {"label": "Sleep Music", "terms": ("sleep", "bedtime", "lullaby", "soothing", "meditation", "relaxation")},
    "romantic": {"label": "Romantic Music", "terms": ("romantic", "romance", "love", "devotion", "tender", "intimacy")},
    "nostalgic": {"label": "Nostalgic Music", "terms": ("nostalgia", "nostalgic", "memories", "reminiscent", "bittersweet", "longing")},
    "party": {"label": "Party Music", "terms": ("party", "celebration", "dance", "club", "hype", "festive", "rave", "turn up")},
    "motivation": {"label": "Motivation Music", "terms": ("motivation", "motivational", "resilience", "overcome", "determination", "triumph", "inspiring", "perseverance", "ambition")},
    "workout": {"label": "Workout Music", "terms": ("workout", "training", "gym", "fitness", "intense", "aggressive", "power", "high energy", "heavy drums", "adrenaline")},
    "phonk": {"label": "Phonk Music", "terms": ("phonk", "drift phonk", "cowbell", "memphis rap", "distorted bass")},
    "trap": {"label": "Trap Music", "terms": ("trap", "808", "hi hats", "hi-hats", "triplet hats", "trap drums")},
    "hip_hop": {"label": "Hip-Hop Music", "terms": ("hip-hop", "hip hop", "boom bap", "rap beat", "hiphop")},
    "rap": {"label": "Rap Music", "terms": ("rap", "rapper", "rapping", "bars", "flow", "freestyle")},
    "rock": {"label": "Rock Music", "terms": ("rock", "guitar riffs", "alternative rock", "punk", "grunge")},
    "metal": {"label": "Metal Music", "terms": ("metal", "heavy metal", "metalcore", "death metal", "screamo", "breakdown")},
    "orchestral": {"label": "Orchestral Music", "terms": ("orchestral", "symphonic", "strings", "violin", "cello", "brass ensemble")},
    "cinematic": {"label": "Cinematic Music", "terms": ("cinematic", "soundtrack", "score", "trailer", "epic", "dramatic", "film score")},
    "electronic": {"label": "Electronic Music", "terms": ("electronic", "edm", "synthwave", "techno", "house", "trance", "dubstep", "dnb", "drum and bass")},
    "horror": {"label": "Horror Music", "terms": ("horror", "ominous", "dread", "haunting", "eerie", "suspense", "terror")},
    "dark": {"label": "Dark Music", "terms": ("dark", "menacing", "sinister", "brooding", "vengeful", "grim", "villain")},
    "adventure": {"label": "Adventure Music", "terms": ("adventure", "journey", "exploration", "quest", "discovery", "travel")},
    "fantasy": {"label": "Fantasy Music", "terms": ("fantasy", "magical", "mythical", "enchanted", "arcane", "legend")},
    "jazz": {"label": "Jazz Music", "terms": ("jazz", "swing", "bebop", "blues", "saxophone", "improvisation")},
    "afrobeat": {"label": "Afrobeat Music", "terms": ("afrobeat", "afrobeats", "afropop", "amapiano", "afro fusion")},
    "reggae": {"label": "Reggae Music", "terms": ("reggae", "dancehall", "dub reggae", "ska")},
    "pop": {"label": "Pop Music", "terms": ("pop", "synth pop", "electropop", "catchy hook", "mainstream")},
    "acoustic": {"label": "Acoustic Music", "terms": ("acoustic", "unplugged", "acoustic guitar", "fingerstyle", "folk")},
    "r_and_b": {"label": "R&B Music", "terms": ("r&b", "r and b", "rhythm and blues", "neo soul", "contemporary r&b")},
    "soul": {"label": "Soul Music", "terms": ("soul", "soulful", "motown", "vocal soul")},
    "drill": {"label": "Drill Music", "terms": ("drill", "uk drill", "ny drill", "jersey drill")},
    "country": {"label": "Country Music", "terms": ("country", "bluegrass", "americana", "country guitar")},
    "funk": {"label": "Funk Music", "terms": ("funk", "funky", "groove", "groovy bass")},
    "disco": {"label": "Disco Music", "terms": ("disco", "nu-disco", "four on the floor")},
    "reggaeton": {"label": "Reggaeton Music", "terms": ("reggaeton", "dembow", "latin urban")},
    "classical": {"label": "Classical Music", "terms": ("classical", "piano sonata", "baroque", "concerto", "chamber music")},
    "other": {"label": "Other Anime Music", "terms": ()},
}

ALIASES = {
    "sad_music": "sad", "party_music": "party", "motivation_music": "motivation",
    "motivational": "motivation", "workout_music": "workout", "gym": "workout",
    "lofi": "lo_fi", "lo_fi_music": "lo_fi", "hiphop": "hip_hop",
    "hip_hop_music": "hip_hop", "edm": "electronic", "soundtrack": "cinematic",
    "ost": "cinematic", "afrobeats": "afrobeat", "randb": "r_and_b", "randb_music": "r_and_b",
}


def normalize_genre(value):
    genre = str(value or "").strip().lower().replace("&", "and")
    genre = re.sub(r"[\s-]+", "_", genre)
    genre = ALIASES.get(genre, genre)
    if genre not in GENRES:
        raise ValueError(f"Unsupported music genre '{value}'. Choose one of: {', '.join(GENRES)}")
    return genre


def _contains_term(text, term):
    # Word boundaries avoid false positives such as "love" inside "gloves".
    pattern = r"(?<![a-z0-9])" + re.escape(term.lower()).replace(r"\ ", r"\s+") + r"(?![a-z0-9])"
    return re.search(pattern, text) is not None


def classify_profile_genres(tags=None, emotional_state="", personality="", story="", musical_direction="", aesthetic=""):
    """Return all well-supported categories; explicit genre tags take precedence."""
    tags = tags or []
    explicit = []
    for tag in tags:
        raw = str(tag).strip().lower()
        if raw.startswith("genre:"):
            genre = normalize_genre(raw.split(":", 1)[1])
            if genre != "other" and genre not in explicit:
                explicit.append(genre)
    if explicit:
        return explicit

    fields = [
        (str(" ".join(str(x) for x in tags)), 3),
        (str(musical_direction or ""), 3),
        (str(emotional_state or ""), 2),
        (str(aesthetic or ""), 2),
        (str(personality or ""), 1),
        (str(story or ""), 1),
    ]
    scores = {genre: 0 for genre in GENRES if genre != "other"}
    for text, weight in fields:
        lowered = text.lower()
        for genre, spec in GENRES.items():
            if genre != "other":
                scores[genre] += weight * sum(1 for term in spec["terms"] if _contains_term(lowered, term))
    best_score = max(scores.values(), default=0)
    if best_score <= 0:
        return ["other"]
    # Keep close, meaningful secondary categories (e.g. sad + phonk), but
    # discard weak incidental word matches. Stable taxonomy order breaks ties.
    threshold = max(2, best_score * 0.7)
    return [
        genre for genre, score in sorted(scores.items(), key=lambda item: (-item[1], list(scores).index(item[0])))
        if score >= threshold
    ]


def classify_profile_genre(tags=None, emotional_state="", personality="", story="", musical_direction="", aesthetic=""):
    """Return the primary category for legacy callers."""
    return classify_profile_genres(
        tags, emotional_state, personality, story, musical_direction, aesthetic
    )[0]
