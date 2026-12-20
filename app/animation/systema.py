"""Story and creative checks for the original SYSTEMA ULTIMUM series."""

_CHAPTERS = (
    ("Ash Ledger", (
        "The Warden awakens to a debt recorded in his own handwriting.",
        "A village offers a map in exchange for a memory.",
        "The Administrator announces that the village is outside the map.",
        "The Warden finds a ledger that counts forgotten names.",
        "A witness recognizes the Warden as the ledger's author.",
        "The ledger reveals a second copy beneath the city.",
    )),
    ("The City of Measures", (
        "The city measures citizens by their assigned rank.",
        "A low-ranked guide offers a route through the city.",
        "The Warden discovers that rankings are traded at a market.",
        "The guide refuses to surrender a memory for passage.",
        "The Administrator changes the city's ranking rules.",
        "The city loses its highest rank and opens the archive.",
    )),
    ("The Archive Below", (
        "The archive stores memories as sealed records.",
        "A record recalls the Warden's first contract.",
        "The guide finds a record with a missing ending.",
        "The archive offers a costly exchange of memories.",
        "The Warden chooses which memory to keep.",
        "The recovered ending points toward the silent observatory.",
    )),
    ("The Silent Observatory", (
        "The observatory tracks changes in the System.",
        "A chart shows a future that has already vanished.",
        "The Administrator offers the Warden a revised history.",
        "The guide spots an inconsistency in the chart.",
        "The observatory loses its record of the city.",
        "The Warden copies the chart before it fades.",
    )),
    ("The Last Revision", (
        "The copied chart leads to a hall of revisions.",
        "The Warden learns who authored the original rules.",
        "The guide finds the cost of changing a rule.",
        "The Administrator presents a revision for the Warden to sign.",
        "The Warden tests a small change in the hall.",
        "The change restores a name and exposes a hidden debt.",
    )),
    ("Systema Ultimum", (
        "The debt draws the forgotten names toward the hall.",
        "The guide asks the city to remember its missing citizens.",
        "The Administrator offers to erase the debt for a memory.",
        "The Warden finds the ledger's final entry.",
        "The city chooses which records to restore.",
        "The Warden closes the ledger with one unresolved name.",
    )),
)


def initial_story():
    return {
        "story_version": 3,
        "series_title": "SYSTEMA ULTIMUM",
        "premise": "In Veyr, the Ashen Warden follows a ledger of forgotten names through a world governed by the System.",
        "tone": "Grimdark LitRPG, serious and character-led, with restrained dialogue.",
        "characters": [
            {"name": "Ashen Warden", "role": "protagonist",
             "traits": "Towering undead knight, battered black plate, sealed horned helmet, torn black cloak with dark-red lining."},
            {"name": "Divine Administrator", "role": "System official",
             "traits": "An impersonal figure in pale ceremonial armor with a sealed mask."},
            {"name": "Holy Knight", "role": "local witness",
             "traits": "A masked traveler in weathered ivory plate, initially loyal to the city."},
        ],
        "visual_identity": {
            "palette": "Black iron, bone, ash and restrained crimson",
            "rule": "Every character wears a fully enclosed mask or helmet. No visible faces, skin or eyes.",
            "setting": "Original gothic industrial dark fantasy in Veyr.",
        },
        "chapters": [{"title": title, "episodes": list(beats)} for title, beats in _CHAPTERS],
        "continuity": {"episode_number": 0, "previous_recap": "", "open_threads": ["Who wrote the ledger?"]},
    }


def season_complete(story):
    return (story.get("series_title") == "SYSTEMA ULTIMUM"
            and int((story.get("continuity") or {}).get("episode_number", 0)) >= 36)


def episode_prompt(story):
    number = int(story.get("continuity", {}).get("episode_number", 0)) + 1
    chapters = story.get("chapters") or []
    if not 1 <= number <= 36 or len(chapters) != 6:
        raise ValueError("SYSTEMA ULTIMUM season is complete or its chapter plan is invalid")
    chapter = chapters[(number - 1) // 6]
    beat = chapter["episodes"][(number - 1) % 6]
    return f"""Write episode {number} of SYSTEMA ULTIMUM, an original grimdark LitRPG series set in Veyr.
Chapter: {chapter['title']}. Episode beat: {beat}
Series bible: {__import__('json').dumps(story, ensure_ascii=False)}
Create a 45-60 second vertical story with a visual hook, clear objective, escalation and a meaningful ending.
Use only the named characters in the bible. Preserve prior continuity. Use original settings.
All characters have fully enclosed helmets. Use black iron, bone, ash and restrained crimson.
Return only JSON with title, logline, narration, scenes, character_beats, continuity_update and notes.
Narration should contain 100-150 words. Use 3-7 scenes. Each scene contains visual_prompt,
action, dialogue and animation. Animation contains background (castle, cathedral, dungeon,
treasury, battlefield, crypt, village, forge, war_factory or siege_engine), characters
(name, action, position, emotion), effects and camera. Actions are idle, talk, walk, run,
attack, cast, hit, victory, point or fall. Positions are left, center or right.
Include at least one talking character and one moving character. Dialogue lines must appear
verbatim in narration. continuity_update contains episode_number, previous_recap and open_threads.
"""


def score_episode(data, story):
    if not isinstance(data, dict):
        return {"checks": {"episode_is_object": False}, "score": 0, "passed": False}
    names = {str(c.get("name", "")).lower() for c in story.get("characters", []) if isinstance(c, dict)}
    scenes = data.get("scenes")
    scenes = scenes if isinstance(scenes, list) else []
    narration = str(data.get("narration") or "").strip()
    backgrounds = {"castle", "cathedral", "dungeon", "treasury", "battlefield", "crypt", "village",
                   "forge", "war_factory", "siege_engine"}
    actions = {"idle", "talk", "walk", "run", "attack", "cast", "hit", "victory", "point", "fall"}
    used_actions = set()
    valid_scenes = True
    dialogue = []
    for scene in scenes:
        if not isinstance(scene, dict):
            valid_scenes = False
            continue
        anim = scene.get("animation")
        anim = anim if isinstance(anim, dict) else {}
        chars = anim.get("characters")
        if not isinstance(chars, list):
            chars = []
        valid_scenes &= bool(str(scene.get("visual_prompt") or "").strip()) and anim.get("background") in backgrounds
        valid_scenes &= 1 <= len(chars) <= 4
        for char in chars:
            if not isinstance(char, dict):
                valid_scenes = False
                continue
            action = str(char.get("action") or "").lower()
            used_actions.add(action)
            valid_scenes &= (str(char.get("name") or "").lower() in names and action in actions
                             and char.get("position") in {"left", "center", "right"})
        if scene.get("dialogue"):
            dialogue.append(str(scene["dialogue"]).strip())
    continuity = data.get("continuity_update")
    continuity = continuity if isinstance(continuity, dict) else {}
    checks = {
        "title": bool(str(data.get("title") or "").strip()),
        "narration_length": 80 <= len(narration.split()) <= 180,
        "scene_count": 3 <= len(scenes) <= 7,
        "scene_contract": bool(valid_scenes),
        "dialogue_aligned": bool(dialogue) and all(line.lower() in narration.lower() for line in dialogue),
        "talk": "talk" in used_actions,
        "movement": bool(used_actions & {"walk", "run", "attack", "cast", "hit", "point", "fall", "victory"}),
        "continuity": isinstance(continuity.get("open_threads"), list)
                      and bool(continuity.get("previous_recap")),
    }
    return {"checks": checks, "score": sum(checks.values()), "passed": all(checks.values())}
