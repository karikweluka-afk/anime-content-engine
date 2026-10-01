from dataclasses import dataclass, asdict


@dataclass
class VideoMetadata:
    title: str
    description: str
    tags: list[str]
    privacy: str = "private"
    category_id: str = "24"
    made_for_kids: bool = False
    contains_synthetic_media: bool = False

    def to_dict(self):
        return asdict(self)
