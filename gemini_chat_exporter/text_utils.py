"""Shared text normalization helpers."""

from __future__ import annotations

import re
import unicodedata


STOP_WORDS = {
    'a', 'about', 'above', 'after', 'again', 'against', 'all', 'am', 'an', 'and', 'any', 'are', "aren't", 'as', 'at',
    'be', 'because', 'been', 'before', 'being', 'below', 'between', 'both', 'but', 'by', 'can', "can't", 'cannot',
    'could', "couldn't", 'did', "didn't", 'do', 'does', "doesn't", 'doing', 'don', "don't", 'down', 'during', 'each',
    'few', 'for', 'from', 'further', 'had', "hadn't", 'has', "hasn't", 'have', "haven't", 'having', 'he', "he'd",
    "he'll", "he's", 'her', 'here', "here's", 'hers', 'herself', 'him', 'himself', 'his', 'how', "how's", 'i', "i'd",
    "i'll", "i'm", "i've", 'if', 'in', 'into', 'is', "isn't", 'it', "it's", 'its', 'itself', 'let', "let's", 'me',
    'more', 'most', "mustn't", 'my', 'myself', 'no', 'nor', 'not', 'of', 'off', 'on', 'once', 'only', 'or', 'other',
    'ought', 'our', 'ourselves', 'out', 'over', 'own', 'same', 'shan', "shan't", 'she', "she'd", "she'll",
    "she's", 'should', "shouldn't", 'so', 'some', 'such', 'than', 'that', "that's", 'the', 'their', 'theirs', 'them',
    'themselves', 'then', 'there', "there's", 'these', 'they', "they'd", "they'll", "they're", "they've", 'this',
    'those', 'through', 'to', 'too', 'under', 'until', 'up', 'very', 'was', "wasn't", 'we', "we'd", "we'll", "we're",
    "we've", 'were', "weren't", 'what', "what's", 'when', "when's", 'where', "where's", 'which', 'while', 'who',
    "who's", 'whom', 'why', "why's", 'with', "won't", 'would', "wouldn't", 'you', "you'd", "you'll", "you're",
    "you've", 'your', 'yours', 'yourself', 'yourselves', 'gemini', 'apps', 'bard', 'html', 'google', 'please',
    'thank', 'thanks', 'help', 'need', 'want', 'get', 'make', 'know', 'think', 'like', 'use', 'work', 'see', 'say',
    'un', 'uno', 'una', 'il', 'lo', 'la', 'i', 'gli', 'le', 'di', 'del', 'della', 'dello', 'dei', 'degli', 'delle',
    'che', 'e', 'ed', 'o', 'ma', 'per', 'con', 'come', 'quando', 'dove', 'chi', 'quale', 'quali', 'quanto', 'quanti',
    'quante', 'sono', 'sei', 'era', 'erano', 'ha', 'hai', 'ho', 'hanno', 'fatto', 'fare', 'dice', 'dire', 'grazie',
    'favore', 'fammi', 'vedere', 'oggi', 'ieri', 'domani', 'puoi', 'potresti', 'questo', 'questa', 'questi', 'queste',
    'quello', 'quella', 'alcuni', 'alcune', 'altro', 'altri', 'altre', 'cerca', 'cercare'
}


def normalize_tag_candidate(text: str) -> str:
    """Normalize free-form text into a comparable phrase candidate."""
    if not text:
        return ""

    normalized = unicodedata.normalize('NFKD', str(text)).encode('ascii', 'ignore').decode('ascii').lower()
    normalized = normalized.replace('&', ' and ')
    normalized = re.sub(r"[’']", '', normalized)
    normalized = re.sub(r'[^a-z0-9\s\-_/]', ' ', normalized)
    normalized = re.sub(r'\s+', ' ', normalized)
    return normalized.strip(' -_/')


def is_meaningful_tag_candidate(candidate: str) -> bool:
    """Filter out low-signal phrases before converting them into tags."""
    normalized = normalize_tag_candidate(candidate)
    if not normalized or normalized.isdigit():
        return False

    parts = [part for part in re.split(r'[\s\-_/]+', normalized) if part]
    if not parts:
        return False

    informative_parts = [
        part for part in parts
        if len(part) > 2 and not part.isdigit() and part not in STOP_WORDS
    ]
    return bool(informative_parts)


def prompt_token_set(prompt: str) -> set[str]:
    """Build a reduced token set for prompt similarity checks."""
    normalized = normalize_tag_candidate(prompt)
    tokens = [token for token in normalized.split() if len(token) > 2 and token not in STOP_WORDS]
    return set(tokens)
