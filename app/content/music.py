from dataclasses import dataclass, asdict


@dataclass
class CharacterMusicProfile:
    character: str
    anime: str
    personality: str
    story: str
    relationships: str = ""
    emotional_state: str = ""
    aesthetic: str = ""
    musical_direction: str = ""
    primary_instruments: list[str] | None = None
    supporting_instruments: list[str] | None = None
    textures: list[str] | None = None
    excluded_instruments: list[str] | None = None

    def to_dict(self):
        return asdict(self)


@dataclass
class SongBrief:
    title: str
    character: str
    theme: str
    lyrics_direction: str
    musical_direction: str
    instrumentation: dict | None = None
    instrumentation_prompt: str = ""
    duration_seconds: int = 180

    def to_dict(self):
        return asdict(self)
