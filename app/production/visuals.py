from dataclasses import dataclass, asdict


@dataclass
class VisualShot:
    index: int
    duration: float
    kind: str
    prompt: str
    caption: str = ""

    def to_dict(self):
        return asdict(self)


def build_visual_plan(script, target_seconds=50):
    """Create a deterministic shot plan from a script.

    AI can later enrich prompts, but the base timing/segmentation remains
    deterministic so production does not depend on an AI call.
    """
    text = " ".join(str(script).split())
    words = text.split()
    if not words:
        return []

    shot_count = max(1, min(8, round(target_seconds / 6)))
    chunks = []
    per = max(1, (len(words) + shot_count - 1) // shot_count)
    for i in range(0, len(words), per):
        chunks.append(" ".join(words[i:i + per]))

    duration = target_seconds / len(chunks)
    return [
        VisualShot(
            index=i,
            duration=duration,
            kind="image",
            prompt=f"Vertical anime-inspired editorial visual representing: {chunk}",
            caption=chunk,
        )
        for i, chunk in enumerate(chunks)
    ]
