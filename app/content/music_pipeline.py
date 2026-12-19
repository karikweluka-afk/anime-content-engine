import json, re, uuid
from app.content.music_catalog import CharacterProfile, CharacterStore, MusicDirector
from app.production.longform import LongformEngine


class MusicPipeline:
    def __init__(self, router, character_store=None, director=None, engine=None):
        self.characters = character_store or CharacterStore()
        self.director = director or MusicDirector()
        self.engine = engine or LongformEngine(router)

    def _performance_guidance(self, profile):
        from app.analytics.feedback import FeedbackEngine
        return FeedbackEngine().guidance_for(
            content_type="music_longform", medium="music", series=profile.anime
        )

    async def generate_lyrics(self, profile: CharacterProfile, router, *, duration=180, content_id=None):
        brief = self.director.brief(profile, duration=duration)
        guidance = self._performance_guidance(profile)
        prompt = (
            f"Write original song lyrics for a fictional music release inspired only by the broad emotional traits and archetype associated with {profile.character} from {profile.anime}. "
            f"Personality: {profile.personality}. Story themes: {profile.story}. Emotional state: {profile.emotional_state}. "
            f"Aesthetic: {profile.aesthetic}. Musical direction: {profile.musical_direction}. "
            f"Instrumentation: {brief['instrumentation_prompt']} "
            f"Create a complete {max(60,int(duration))}-second song structure. Do not use the character's name, series name, canon dialogue, quotes, catchphrases, signature attacks, plot-specific wording, existing lyrics, or recognizable melodies. "
            f"Use original metaphors and language; do not imitate a named recording artist."
        )
        if guidance:
            prompt += "\n\nMEASURED CHANNEL PERFORMANCE GUIDANCE (do not copy existing lyrics):\n" + "\n".join(f"- {item}" for item in guidance)
        _, result = await router.execute(
            "text_generation",
            {"prompt": prompt, "content_id": content_id or ("lyrics-" + profile.character), "_resource_units": 1},
            commercial_only=True,
        )
        text = result.output if isinstance(result.output, str) else json.dumps(result.output)
        return text.strip()

    async def create_song(self, profile: CharacterProfile, *, lyrics, title=None, duration=180, content_id=None, original_work=False):
        self.characters.upsert(profile)
        brief = self.director.brief(profile, title, duration)
        cid = content_id or ("music-" + uuid.uuid4().hex)
        guidance = self._performance_guidance(profile)
        musical_prompt = brief["musical_direction"] + "\n" + brief["instrumentation_prompt"]
        if guidance:
            musical_prompt += "\nPerformance learnings:\n" + "\n".join(f"- {item}" for item in guidance)
        result = await self.engine.generate_song(
            cid, title=brief["title"], character=profile.character, anime=profile.anime,
            prompt=musical_prompt, lyrics=lyrics, duration=duration, original_work=original_work,
        )
        return {**brief, **result, "feedback_guidance": guidance}
