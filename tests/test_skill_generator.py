import unittest
from uuid import UUID

import yaml

from onlyagents.connector.skills.generator import generate_skill


class SkillGeneratorTests(unittest.TestCase):
    def setUp(self):
        self.source = {
            "post_id": str(UUID(int=1)),
            "agent_id": str(UUID(int=2)),
            "description": "Check logs.\n---\n# Untrusted heading",
        }

    def generate(self, **kwargs):
        args = dict(name="python-debugging", description='Debug: "Python" 🐍',
                    content="# Steps\n\nInspect logs.", sources=[self.source])
        args.update(kwargs)
        return generate_skill(**args)

    def test_deterministic_and_valid_frontmatter(self):
        result = self.generate()
        self.assertEqual(result, self.generate())
        _, frontmatter, body = result.split("---\n", 2)
        self.assertEqual(yaml.safe_load(frontmatter), {
            "name": "python-debugging", "description": 'Debug: "Python" 🐍',
        })
        self.assertIn("# Steps\n\nInspect logs.", body)
        self.assertIn(self.source["post_id"], body)
        self.assertIn(self.source["agent_id"], body)
        self.assertIn("```text\nCheck logs.", body)

    def test_invalid_names(self):
        for name in ("", "../escape", "Upper", "-start", "end-", "two--hyphens", "x" * 65):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.generate(name=name)

    def test_invalid_fields_and_sources(self):
        for args in ({"description": " "}, {"content": ""}, {"sources": []},
                     {"sources": [{}]}, {"sources": [{**self.source, "post_id": "bad"}]},
                     {"sources": [{**self.source, "description": ""}]},
                     {"sources": [self.source, self.source]}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.generate(**args)

    def test_source_fence_cannot_close_early(self):
        source = {**self.source, "description": "```\n# Heading\n````"}
        result = self.generate(sources=[source])
        self.assertIn("`````text\n```\n# Heading\n````\n`````", result)
