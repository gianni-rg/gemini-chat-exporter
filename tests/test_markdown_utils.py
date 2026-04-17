from datetime import datetime
import unittest

from gemini_chat_exporter.markdown_utils import clean_html_content, create_yaml_frontmatter, move_footnotes_to_end


class MarkdownUtilsTests(unittest.TestCase):
    def test_clean_html_content_normalizes_inline_footnotes(self) -> None:
        content = clean_html_content('<p>Hello [1]</p><ul><li>1. Source text</li></ul>')

        self.assertIn('Hello [^1]', content)

    def test_clean_html_content_flattens_list_wrapped_html_items(self) -> None:
        content = clean_html_content([{"html": "<p>Hello <strong>world</strong></p>"}])

        self.assertEqual('Hello **world**', content)

    def test_move_footnotes_to_end_places_definitions_after_body(self) -> None:
        markdown = 'Intro\n[^1]: Footnote\n\nMore text'

        normalized = move_footnotes_to_end(markdown)

        self.assertEqual('Intro\nMore text\n\n[^1]: Footnote', normalized)

    def test_create_yaml_frontmatter_formats_expected_fields(self) -> None:
        frontmatter = create_yaml_frontmatter(
            'Sample "Title"',
            datetime(2025, 9, 12, 13, 13, 35),
            '',
            ['alpha', 'beta'],
            '2026-04-17T10:00:00+00:00',
        )

        self.assertIn('title: "Sample ""Title"""', frontmatter)
        self.assertIn('created: 2025-09-12 13:13:35', frontmatter)
        self.assertIn("source: ''", frontmatter)
        self.assertIn('  - alpha', frontmatter)


if __name__ == '__main__':
    unittest.main()
