"""Chip rendering for every recipe. The vegetation recipe's band list has only two of
B04/B03/B02, which used to return a two-band frame that crashed the PNG encoder — and
no alert of the flagship recipe could ever be raised. This is the regression suite for
that: display_bands must hand back exactly three bands per recipe, and render must
produce three valid PNGs for each."""
import io

import numpy as np
from PIL import Image

from snitch import chips
from snitch.recipes import REGISTRY


def test_display_bands_is_always_exactly_three():
    for rid, recipe in REGISTRY.items():
        bands = chips.display_bands(recipe)
        assert len(bands) == 3, f"{rid}: display_bands returned {bands}"
        assert len(set(bands)) >= 1


def test_optical_alerts_are_shown_in_true_colour_and_burns_in_infrared():
    for rid, recipe in REGISTRY.items():
        if recipe["sensor"] == "S2":
            assert chips.display_bands(recipe) == (
                chips.BURN if rid == "burn_severity_optical" else chips.RGB), rid


def test_true_colour_uses_one_range_that_leaves_room_for_bare_ground():
    forest = {"B04": 0.02, "B03": 0.04, "B02": 0.02}
    data = {b: np.full((32, 32), v, "float32") for b, v in forest.items()}
    stretch = chips.stretch_from(data)
    assert len(set(stretch.values())) == 1 and chips.usable_stretch(stretch, chips.RGB)
    def colour(ground):
        cut = {b: np.full((4, 4), v, "float32") for b, v in ground.items()}
        return chips._rgb(cut, stretch)[0, 0]
    r, g, b = colour(forest)
    assert g > r >= b and g > 60, "forest is green, and not black"
    r, g, b = colour({"B04": 0.18, "B03": 0.12, "B02": 0.08})
    assert 255 > r > g > b, "bare soil is brown, and not burnt out"
    # The way pictures used to be stretched, one narrow range per band.
    assert not chips.usable_stretch({b: (0.01, 0.05) for b in chips.RGB}, chips.RGB)


def test_a_picture_without_a_band_shows_the_others():
    data = {"VV": np.full((8, 8), 0.1, "float32"), "VH": np.full((8, 8), 0.0, "float32")}
    stretch = chips.stretch_from(data, ("VV", "VH", "VV"))
    assert stretch["VH"] == (-25.0, 0.0)            # nothing recorded
    assert chips._rgb(data, stretch, ("VV", "VH", "VV")).shape == (8, 8, 3)


def test_every_recipe_renders_before_after_overlay_pngs():
    for rid, recipe in REGISTRY.items():
        bands = chips.display_bands(recipe)
        rng = np.random.default_rng(len(bands))
        data = {b: (rng.random((32, 32)) * 0.6).astype("float32") for b in bands}
        stretch = chips.stretch_from(data, bands)
        mask = np.zeros((32, 32), bool)
        mask[8:16, 8:16] = True
        pngs = chips.render(data, data, mask, stretch,
                            "2025-01-01", "2025-06-01", bands)
        assert set(pngs) == {"before", "after", "overlay"}, rid
        for name, (blob, facts) in pngs.items():
            assert blob[:8] == b"\x89PNG\r\n\x1a\n", f"{rid}/{name} is not a PNG"
            assert facts["taken"] == ("2025-01-01" if name == "before" else "2025-06-01")
            w, h = facts["size"]
            size = Image.open(io.BytesIO(blob)).size
            assert size[0] == w and size[1] > h, "the caption lies below the picture"


def test_gaps_too_small_to_be_seen_through_the_line_are_not_drawn():
    """A clearing came with six hundred of them, and red specks hid the bare ground."""
    def red(mask):
        ground = Image.new("RGB", (512, 512), (120, 90, 60))
        return (np.array(chips._outline(ground, mask)) == chips.OUTLINE).all(-1)
    mask = np.zeros((128, 128), bool)
    mask[20:100, 20:100] = True
    plain, gaps = red(mask), mask.copy()
    gaps[30, 30:90:4] = False                       # one pixel each: four by four when drawn
    assert (red(gaps) == plain).all()
    gaps[50:60, 50:60] = False
    seen = red(gaps)
    assert seen[200:240, 200:240].any() and not seen[210:230, 210:230].any(), "a real one is"
    assert red(~mask).any() and not red(np.ones((128, 128), bool)).any()
