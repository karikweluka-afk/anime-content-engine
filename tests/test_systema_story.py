import json
import tempfile
import unittest
from pathlib import Path

from app.animation.comedy_series import episode_prompt, load_story, score_episode
from app.animation.systema import initial_story, season_complete


class SystemaStoryTests(unittest.TestCase):
    def test_completed_season_stops_scheduling(self):
        story = initial_story()
        self.assertFalse(season_complete(story))
        story["continuity"]["episode_number"] = 36
        self.assertTrue(season_complete(story))
        story["series_title"] = "DEAD SERVER"
        self.assertFalse(season_complete(story))
    def test_new_story_is_separate_and_existing_file_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "systema_ultimum_story.json"
            story = load_story(path)
            self.assertEqual(story["series_title"], "SYSTEMA ULTIMUM")
            story["continuity"]["episode_number"] = 4
            path.write_text(json.dumps(story), encoding="utf-8")
            self.assertEqual(load_story(path)["continuity"]["episode_number"], 4)

    def test_prompt_uses_current_chapter_and_stops_at_season_end(self):
        story = initial_story()
        story["continuity"]["episode_number"] = 6
        self.assertIn("The City of Measures", episode_prompt(story))
        story["continuity"]["episode_number"] = 36
        with self.assertRaises(ValueError):
            episode_prompt(story)

    def test_scene_contract_and_dialogue(self):
        story = initial_story()
        scene = {
            "visual_prompt": "An ash-covered hall",
            "dialogue": "The ledger remembers.",
            "animation": {"background": "crypt", "characters": [
                {"name": "Ashen Warden", "action": "talk", "position": "left"},
                {"name": "Holy Knight", "action": "walk", "position": "right"},
            ]},
        }
        episode = {
            "title": "The Ledger",
            "narration": "The ledger remembers. " + "The Warden follows the fading record through the hall. " * 10,
            "scenes": [scene.copy() for _ in range(3)],
            "continuity_update": {"previous_recap": "The ledger opened.", "open_threads": ["The debt"]},
        }
        self.assertTrue(score_episode(episode, story)["passed"])
        episode["narration"] = episode["narration"].replace("The ledger remembers.", "A record opens.")
        self.assertFalse(score_episode(episode, story)["passed"])
        episode["narration"] = "The ledger remembers. " + "The Warden follows the fading record through the hall. " * 10
        scene["animation"]["characters"][0]["name"] = "Unknown"
        self.assertFalse(score_episode(episode, story)["passed"])


if __name__ == "__main__":
    unittest.main()
