"""Pure dashboard metrics, checked against hand-calculated values (build plan section 12)."""
import datetime as dt

from app import dashboard as d


def test_growth_needs_two_sessions():
    assert d.overall_growth([]) is None
    assert d.overall_growth([60]) is None


def test_growth_percent():
    assert d.overall_growth([50, 55, 60]) == 20.0          # (60-50)/50
    assert d.overall_growth([80, 60]) == -25.0


def test_moving_average():
    assert d.moving_average([60, 70, 80, 90]) == [60.0, 65.0, 70.0, 80.0]


def test_level_fair_growth_ignores_level_jumps():
    sessions = [{"level": "medium", "overall_score": 80}, {"level": "real", "overall_score": 50},
                {"level": "medium", "overall_score": 88}, {"level": "real", "overall_score": 60}]
    g = d.level_fair_growth(sessions)
    assert g["medium"] == 10.0 and g["real"] == 20.0 and g["beginner"] is None


def test_dimension_delta_skips_unscored():
    first = {"knowledge": 2.5, "delivery": None, "structure": 3.0}
    latest = {"knowledge": 3.5, "delivery": 4.0, "structure": 2.0}
    assert d.dimension_delta(first, latest) == {"knowledge": 1.0, "structure": -1.0}


def test_pace_stability():
    assert d.pace_stability([]) is None
    assert d.pace_stability([120, 150, 200, 90]) == 50.0


def test_topic_mastery_last_three():
    assert d.topic_mastery([1, 2, 3, 4, 5]) == 4.0
    assert d.topic_mastery([None, 3]) == 3.0
    assert d.topic_mastery([]) is None


def test_streak_days():
    today = dt.date(2026, 12, 19)
    ts = lambda day: dt.datetime(2026, 12, day, 12).timestamp()
    assert d.streak_days([ts(19), ts(18), ts(17), ts(15)], today) == 3
    assert d.streak_days([ts(18), ts(17)], today) == 2          # yesterday still counts
    assert d.streak_days([ts(10)], today) == 0


def test_readiness_bands():
    assert d.readiness([]) == "Getting started"
    assert d.readiness([80]) == "Improving"                      # one session is not enough to be "ready"
    assert d.readiness([78, 82]) == "Interview-ready"
    assert d.readiness([40, 78, 82]) == "Improving"                  # last-3 average is 66.7
    assert d.readiness([40, 45]) == "Getting started"


def test_level_recommendation():
    S = lambda lv, sc: {"level": lv, "overall_score": sc}
    assert d.level_recommendation([])["level"] == "beginner"
    assert d.level_recommendation([S("beginner", 82), S("beginner", 86)])["level"] == "medium"
    assert d.level_recommendation([S("real", 40)])["level"] == "medium"
    assert d.level_recommendation([S("medium", 70)])["level"] == "medium"
    assert d.level_recommendation([S("real", 90), S("real", 92)])["level"] == "real"   # already at the top
