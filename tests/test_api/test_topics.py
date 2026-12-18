"""Pure tests for the offline recurring-topic extractor."""

from datetime import date, datetime

from services.topics import TopicMeeting, recurring_topics, terms_in


def _m(i, day):
    return TopicMeeting(i, f"Meeting {i}", date(2026, 12, day), datetime(2026, 12, day, 10))


MEETINGS = [_m("m1", 1), _m("m2", 2), _m("m3", 3)]


def test_terms_skip_stopwords_names_and_singularise():
    terms, counts = terms_in("Ali said the players need a new navigation mesh.", frozenset({"ali"}))
    assert "player" in terms and "navigation mesh" in terms
    assert "ali" not in terms and "the" not in terms and "said" not in terms


def test_phrase_shared_by_meetings_ranks_first_and_hides_its_words():
    lines = [
        ("m1", "Regenerate the navigation mesh today."),
        ("m2", "The navigation mesh is still broken."),
        ("m3", "Fix the navigation mesh and the lobby."),
        ("m1", "Lobby disconnects again."),
        ("m3", "Lobby looks fine."),
    ]
    topics = recurring_topics(MEETINGS, lines)
    names = [t["topic"] for t in topics]
    assert names[0] == "navigation mesh"
    assert "navigation" not in names and "mesh" not in names
    assert "lobby" in names
    first = topics[0]
    assert first["meetings_count"] == 3
    assert [m["id"] for m in first["meetings"]] == ["m3", "m2", "m1"]  # newest first
    assert "navigation mesh" in first["meetings"][0]["snippet"].lower()


def test_topic_in_one_meeting_only_is_not_recurring():
    topics = recurring_topics(MEETINGS, [("m1", "Pizza pizza pizza."), ("m2", "Unity engine.")])
    assert topics == []


def test_overlapping_phrases_from_one_sentence_are_merged():
    lines = [(m, "Enemies get stuck behind walls.") for m in ("m1", "m2", "m3")]
    names = [t["topic"] for t in recurring_topics(MEETINGS, lines)]
    assert ("stuck behind" in names) != ("behind wall" in names)
