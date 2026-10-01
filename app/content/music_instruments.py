from dataclasses import dataclass, asdict
import re

@dataclass(frozen=True)
class InstrumentationPlan:
    primary: tuple[str, ...]
    supporting: tuple[str, ...]
    textures: tuple[str, ...]
    excluded: tuple[str, ...]
    rationale: str

    def to_dict(self):
        data = asdict(self)
        for key in ("primary", "supporting", "textures", "excluded"):
            data[key] = list(data[key])
        return data

# Personality-first mappings. These are musical roles, not genre prescriptions.
RULES = [
    (("battle-hungry","aggressive","ferocious","violent","reckless","dominant","wrathful"),
     ("distorted electric guitar","aggressive drums","taiko","sub bass"),
     ("brass stabs","low strings"), ("metallic impacts","crowd/war percussion"),
     ("delicate piano","soft acoustic guitar")),
    (("restrained","stoic","disciplined","calm","controlled","reserved"),
     ("piano","cello","low strings"), ("soft percussion","bass clarinet"),
     ("room ambience","bowed textures"), ("bright brass","busy drums")),
    (("tragic","grieving","lonely","isolated","melancholic","haunted"),
     ("piano","cello","viola"), ("soft drums","sub bass"),
     ("distant choir","tape texture"), ("cheerful ukulele","bright brass")),
    (("playful","mischievous","carefree","adventurous","optimistic"),
     ("acoustic guitar","drums","bass"), ("trumpet","marimba"),
     ("handclaps","percussion"), ("funeral organ","extreme distortion")),
    (("arrogant","confident","overwhelming","flamboyant","charismatic"),
     ("synth bass","drums","electric guitar"), ("brass","synth lead"),
     ("glossy pads","impact hits"), ("fragile solo piano","minimal percussion")),
    (("cunning","calculating","strategic","intelligent","manipulative"),
     ("piano","bass clarinet","low strings"), ("electronic percussion","harpsichord"),
     ("clockwork texture","muted synth"), ("festival brass","ukulele")),
    (("determined","resilient","defiant","vengeful","obsessive"),
     ("distorted bass","drums","cello"), ("electric guitar","synth pad"),
     ("riser textures","cinematic impacts"), ("playful marimba","light ukulele")),
    (("grand","regal","godlike","mythic","commanding"),
     ("orchestral brass","low strings","taiko"), ("choir","timpani"),
     ("pipe organ","cinematic synth"), ("tiny plucked ukulele","lo-fi toy sounds")),
]

def _words(*texts):
    return set(re.findall(r"[a-z]+(?:-[a-z]+)?", " ".join(texts).lower()))

def choose_instruments(personality, emotional_state="", aesthetic="", story=""):
    words = _words(personality, emotional_state, aesthetic, story)
    scored=[]
    for idx,(keys,primary,supporting,textures,excluded) in enumerate(RULES):
        score=sum(1 for k in keys if any(part in words for part in k.split()))
        if score: scored.append((score,-idx,primary,supporting,textures,excluded,keys))
    scored.sort(reverse=True)
    selected=scored[:3]
    if not selected:
        primary=("piano","bass","drums")
        supporting=("strings","synth pad")
        textures=("subtle ambient texture","cinematic impact")
        excluded=("extreme genre-specific effects",)
        rationale="Neutral instrumentation because the supplied personality did not strongly match a specific character archetype."
    else:
        # Preserve the strongest personality signal, then borrow complementary roles.
        best=selected[0]
        prim=list(best[2]); supp=list(best[3]); tex=list(best[4]); exc=list(best[5])
        for item in selected[1:]:
            for x in item[3]:
                if x not in supp: supp.append(x)
            for x in item[4]:
                if x not in tex: tex.append(x)
        primary=tuple(prim[:4]); supporting=tuple(supp[:5]); textures=tuple(tex[:4]); excluded=tuple(exc[:5])
        rationale="Chosen from personality/emotional/story signals: " + ", ".join(k for k in best[6])
    return InstrumentationPlan(primary, supporting, textures, excluded, rationale)
