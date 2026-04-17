import unittest
from unittest import mock

from gemini_chat_exporter.config import AppConfig
from gemini_chat_exporter import tagging


class TaggingTests(unittest.TestCase):
    def setUp(self) -> None:
        tagging._SPACY_NLP = None
        tagging._SPACY_MODEL_LOAD_FAILED = False

    def test_slugify_filename_normalizes_unicode_and_limits_length(self) -> None:
        value = tagging.slugify_filename("Caffè déjà vu " + ("abc " * 80))

        self.assertNotIn("è", value)
        self.assertLessEqual(len(value), 150)

    def test_sanitize_tag_preserves_path_segments_and_rejects_numeric_start(self) -> None:
        self.assertEqual("python/packaging", tagging.sanitize_tag("Python/Packaging"))
        self.assertEqual("", tagging.sanitize_tag("123 start"))

    def test_should_use_title_for_tag_extraction_rejects_activity_titles(self) -> None:
        self.assertFalse(tagging.should_use_title_for_tag_extraction("Hai utilizzato una funzionalita speciale"))
        self.assertTrue(tagging.should_use_title_for_tag_extraction("Python packaging notes"))

    def test_is_excluded_tag_rejects_known_prefixes_parts_and_fragments(self) -> None:
        self.assertTrue(tagging.is_excluded_tag("hai-utilizzato-foo"))
        self.assertTrue(tagging.is_excluded_tag("example/http/topic"))
        self.assertTrue(tagging.is_excluded_tag("foo-funzionalita-dellassistente-bar"))

    def test_extract_keywords_fallback_filters_stopwords_digits_and_short_tokens(self) -> None:
        tags = tagging.extract_keywords_fallback("the python build build 12 ai packaging", AppConfig())

        self.assertEqual(["build", "python", "packaging"], tags[:3])

    def test_build_tag_analysis_text_prioritizes_title_when_allowed(self) -> None:
        text = tagging.build_tag_analysis_text("Body text", "Useful Title")

        self.assertEqual("Useful Title\nBody text", text)

    def test_rank_tag_candidates_weights_phrases_higher_than_single_words(self) -> None:
        ranked = tagging.rank_tag_candidates(["python packaging", "python"], 5, 2)

        self.assertEqual(5, ranked["python-packaging"])
        self.assertEqual(2, ranked["python"])

    def test_select_top_ranked_tags_prefers_phrase_tags_before_single_words(self) -> None:
        ranked = tagging.Counter({"python-packaging": 5, "release/notes": 4, "python": 3, "build": 2})
        config = AppConfig(max_keywords_per_note=3, max_single_word_tags=1)

        self.assertEqual(
            ["python-packaging", "release/notes", "python"],
            tagging.select_top_ranked_tags(ranked, config),
        )

    def test_extract_keywords_returns_ranked_candidates_before_fallback(self) -> None:
        with mock.patch.object(
            tagging,
            "extract_keyphrases_with_yake",
            return_value=["python packaging"],
        ), mock.patch.object(tagging, "extract_noun_phrases_with_spacy", return_value=[]):
            tags = tagging.extract_keywords(AppConfig(), "body text", "")

        self.assertEqual(["python-packaging"], tags)

    def test_extract_keywords_falls_back_when_ranked_candidates_empty(self) -> None:
        with mock.patch.object(tagging, "extract_keyphrases_with_yake", return_value=[]), mock.patch.object(
            tagging,
            "extract_noun_phrases_with_spacy",
            return_value=[],
        ):
            tags = tagging.extract_keywords(AppConfig(), "python packaging build", "")

        self.assertIn("python", tags)

    def test_extract_noun_phrases_with_spacy_returns_empty_when_disabled_or_missing(self) -> None:
        self.assertEqual(
            [],
            tagging.extract_noun_phrases_with_spacy("text", AppConfig(enable_spacy_noun_phrases=False)),
        )

    def test_get_spacy_nlp_marks_model_load_failed_after_oserror(self) -> None:
        fake_spacy = mock.Mock()
        fake_spacy.load.side_effect = OSError("missing")

        with mock.patch.object(tagging, "spacy", fake_spacy):
            result = tagging.get_spacy_nlp(AppConfig(enable_spacy_noun_phrases=True))

        self.assertIsNone(result)
        self.assertTrue(tagging._SPACY_MODEL_LOAD_FAILED)


if __name__ == "__main__":
    unittest.main()
