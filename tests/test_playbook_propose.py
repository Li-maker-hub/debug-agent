import json
import tempfile
import unittest
from pathlib import Path

from scripts import playbook_propose


class PlaybookProposeTests(unittest.TestCase):
    def test_generates_validated_draft_and_apply_only_touches_allowed_fields(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            skills = root / "skills"
            (skills / "programming_solver").mkdir(parents=True)
            src_skill = Path(__file__).resolve().parent.parent / "skills" / "programming_solver"
            for name in ("playbook.md", "skill.json"):
                (skills / "programming_solver" / name).write_text(
                    (src_skill / name).read_text(encoding="utf-8"), encoding="utf-8"
                )
            miner = root / "miner.json"
            miner.write_text(
                json.dumps({
                    "aggregate": {
                        "runs": 1, "tasks": 10, "passed": 8, "failed": 2,
                        "failure_counts": {"wrong_answer": 2},
                        "top_features": [["mode:sandbox_blocked", 2], ["tool:run_python:sandbox_blocked", 2]],
                    },
                    "runs": [{
                        "label": "synthetic", "n": 10, "failed": 2, "success_rate": 0.8,
                        "failure_counts": {"wrong_answer": 2},
                    }],
                }),
                encoding="utf-8",
            )
            res = playbook_propose.generate(
                miner, skills, root / "proposals", name="sandbox_guard",
                index=1, timestamp="20260101_000000", apply_skill=True,
            )
            self.assertEqual(res["target_skill"], "programming_solver")
            self.assertTrue(Path(res["proposal_path"]).exists())
            draft = Path(res["draft_playbook_path"]).read_text(encoding="utf-8")
            self.assertIn("sandboxed command", draft)
            self.assertNotRegex(draft, r"h2?_[a-z]\d+")
            meta = json.loads((skills / "programming_solver" / "skill.json").read_text(encoding="utf-8"))
            self.assertIn("Do not paste sandbox/permission/tool error messages", meta["anti_patterns"])
            self.assertIn("sandboxed command", (skills / "programming_solver" / "playbook.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()