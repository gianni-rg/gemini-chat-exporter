import unittest

from gemini_chat_exporter.config import AppConfig
from gemini_chat_exporter.titles import extract_chat_title, generate_candidate_conversation_title


class TitleTests(unittest.TestCase):
    def test_extract_chat_title_strips_common_prefixes(self) -> None:
        title = extract_chat_title({'title': 'Prompted How do I clean this up?'})

        self.assertEqual('How do I clean this up?', title)

    def test_generate_candidate_conversation_title_prefers_code_aware_titles(self) -> None:
        config = AppConfig()
        title = generate_candidate_conversation_title(
            config,
            [{'title': 'def build_report(data): return data', 'safeHtmlItem': ''}],
            lambda text, cfg: [],
            lambda text, cfg: [],
        )

        self.assertEqual('Python Build Report', title)

    def test_generate_candidate_conversation_title_uses_phrase_candidate_when_available(self) -> None:
        config = AppConfig()
        title = generate_candidate_conversation_title(
            config,
            [{'title': 'How do I improve python packaging?', 'safeHtmlItem': ''}],
            lambda text, cfg: ['python packaging'],
            lambda text, cfg: [],
        )

        self.assertEqual('Python Packaging', title)


if __name__ == '__main__':
    unittest.main()
