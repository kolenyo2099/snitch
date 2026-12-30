"""The text of an alert. It is most of what a message says, so it is checked word by word."""
import pytest

from snitch import explain

BASE = dict(compared="the image of 2026-12-22 with what was normal here from 2024-10-30 to "
            "2026-11-14", changed_area_m2=1_820_000, aoi_area_m2=3_982_000, n_components=1,
            largest_component_m2=1_820_000, score=9.0, history=[1.0, 2.0, 3.0],
            valid_fraction=1.0, caveats=[],
            direction={"ndvi": -0.51, "nbr": -0.66, "green": -0.876})


def test_what_changed_comes_first_and_what_it_rests_on_after_it():
    assert explain.explain(**BASE, lead="First sighting.") == (
        "First sighting. 182 hectares (45.7% of the site) changed, in a single patch. It looks "
        "like vegetation that was cut down, burnt or dried up: 88% of its usual green is gone, NDVI "
        "fell by 0.51, NBR fell by 0.66. Compared: the image of 2026-12-22 with what was normal "
        "here from 2024-10-30 to 2026-11-14. This is the strongest change on 4 dates at this site. "
        "100% of the site could be seen that day.")


@pytest.mark.parametrize("direction, words", [
    ({"ndvi": -0.2, "nbr": 0.0}, "It looks like less green vegetation: NDVI fell by 0.20."),
    # Below what bare ground shows: burnt ground can have less than nothing left.
    ({"ndvi": -0.5, "nbr": -0.9, "green": -1.2},
     "It looks like vegetation that was cut down, burnt or dried up: 100% of its usual green is "
     "gone, NDVI fell by 0.50, NBR fell by 0.90."),
    ({"ndbi": 0.02, "brightness": 0.1}, "NDBI rose by 0.02, visible brightness rose by 0.10."),
    ({"vh_db": -6.04}, "It looks like open water, or ground that has turned smooth: the radar "
                       "echo (VH) fell by 6.0 dB."),
    ({"vv_db": 0.5}, "The radar echo (VV) rose by 0.5 dB."),
    ({"vv_forest_db": -2.2, "vh_forest_db": -2.4}, "It looks like felled trees: the radar echo "
                                                   "fell by 2.2 dB (VV) and 2.4 dB (VH)."),
    ({"vv_forest_db": -1.3, "vh_forest_db": 0.4}, "The radar echo fell by 1.3 dB (VV) and rose by "
                                                  "0.4 dB (VH)."),
    ({"backscatter": "decrease"}, "It looks like felled trees: the radar echo fell to what this "
                                  "method expects of disturbed ground."),
    ({"water_extent": "decrease", "fraction": -0.31}, "The water surface is 31% smaller than "
                                                      "usual at this time of year."),
    ({"water_extent": "same", "fraction": 0.0}, "In total the water surface is as large as usual "
                                                "for this time of year."),
    ({"loewner": "increase"}, "The radar echo grew in both channels on most of that ground, as it "
                              "does when buildings, vehicles or rough ground appear."),
    ({"loewner": "indefinite"}, "The two radar channels did not move together, so it stays open "
                                "what kind of change this is."),
    ({"something_new": 1.0}, ""),
])
def test_every_kind_of_measurement_has_its_own_words(direction, words):
    text = explain.explain(**{**BASE, "direction": direction})
    assert text.split("in a single patch. ")[1].split("Compared:")[0].strip() == words


def test_what_makes_it_less_sure_stands_in_the_text():
    text = explain.explain(**{**BASE, "n_components": 3, "largest_component_m2": 9_000,
                              "valid_fraction": 0.829, "history": [],
                              "caveats": ["LOW_VALID_FRACTION", "DETECTOR_ASSUMPTION"]},
                           notes=["What is normal here was learned from only 5 images; 8 are "
                                  "recommended."])
    assert "changed, in 3 patches, the largest 9,000 m²." in text
    assert text.endswith(
        "This is the first date scored at this site. 82% of the site could be seen that day. "
        "Part of the site was hidden that day, so the change may be larger than shown. What is "
        "normal here was learned from only 5 images; 8 are recommended.")


def test_what_was_seen_is_said_of_the_ground_that_is_judged():
    seen = "100% of the {} could be seen that day."
    for scoreable, ground in ((1.0, "site"), (0.995, "site"), (0.1, "ground this method judges")):
        assert explain.explain(**BASE, scoreable=scoreable).endswith(seen.format(ground))


@pytest.mark.parametrize("score, words", [
    (1e-12, "This is the strongest change on 4 dates at this site."),
    (1e-6, "This is the 2nd strongest on 4 dates at this site."),
    (0.9, "This is the weakest change on 4 dates at this site.")])
def test_the_smallest_probability_is_the_strongest_change(score, words):
    assert words in explain.explain(**{**BASE, "score": score, "history": [1e-9, 0.2, 0.5]},
                                    polarity="lower_is_more_change")


@pytest.mark.parametrize("entries", [explain.CAVEATS, explain.DIAGNOSTICS])
def test_no_text_speaks_the_language_of_the_code(entries):
    for code, texts in entries.items():
        for text in texts:
            assert not any(word in text for word in (
                "baseline", "target date", "acquisition", "observation", "AOI", "pixel",
                "backscatter", "fallback", "_")), f"{code}: {text}"
