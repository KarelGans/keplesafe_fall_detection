"""CNF-3 and docs/REQUIREMENTS.md §5.5: how answers are classified. The same phrases as the phone
test server's self-test, plus the rules from the requirements."""
import pytest

from keplesafe.parser import classify

PHRASES = [
    ("I'm OK", "asking", "ok"),
    ("I'm fine, thank you", "asking", "ok"),
    ("I'm alright", "asking", "ok"),
    ("I didn't fall", "asking", "ok"),
    ("No, I didn't fall", "asking", "ok"),
    ("I don't need help, I'm fine", "asking", "ok"),
    ("help", "asking", "help"),
    ("help me please", "asking", "help"),
    ("I'm hurt", "asking", "help"),
    ("it hurts", "asking", "help"),
    ("I'm not OK", "asking", "help"),
    ("not fine", "asking", "help"),
    ("I can't get up", "asking", "help"),
    ("my hip hurts", "asking", "help"),
    ("I'm OK but my hip hurts", "asking", "help"),  # help words win
    ("call an ambulance", "asking", "help"),
    ("I fell but I'm OK", "asking", "fell_ok"),
    ("I fell, I'm fine", "asking", "fell_ok"),
    ("I fell", "asking", "unclear"),
    ("banana", "asking", "unclear"),
    ("", "asking", "unclear"),
    ("yes", "get_up", "yes"),
    ("yes I can", "get_up", "yes"),
    ("I'm up", "get_up", "yes"),
    ("I can", "get_up", "yes"),
    ("no", "get_up", "no"),
    ("I can't", "get_up", "no"),
    ("no, help me", "get_up", "help"),
    ("maybe", "get_up", "unclear"),
]


@pytest.mark.parametrize("text,state,expected", PHRASES)
def test_phrases(text, state, expected):
    assert classify(text, state) == expected


def test_a_doubtful_ok_does_not_count_but_a_doubtful_help_does():
    assert classify("I'm OK", "asking", confidence=0.2) == "unclear"
    assert classify("help", "asking", confidence=0.2) == "help"
    assert classify("yes", "get_up", confidence=0.2) == "unclear"
    assert classify("no", "get_up", confidence=0.2) == "no"


def test_unknown_confidence_is_not_held_against_the_answer():
    assert classify("I'm OK", "asking", confidence=None) == "ok"
    assert classify("I'm OK", "asking", confidence=0) == "ok"
