from core.fsm import State
from core.stats import PetStats
from tests.conftest import MockCanvas
from ui.canvas_renderer import CanvasRenderer, blend_hex_color
from ui.qt_renderer import get_qt_mood_color


def test_mood_tinting_preserves_base_color_within_15_percent():
    """Verify user-selected base_color remains dominant with <=15% mood tint."""
    canvas = MockCanvas()
    renderer = CanvasRenderer(canvas, 140, 140)
    stats = PetStats()
    base = "#FFB6C1"  # (255, 182, 193)

    idle_color = renderer.get_color(State.IDLE, stats, auto_color=False, base_color=base)
    assert idle_color == base

    sleep_color = renderer.get_color(State.SLEEPING, stats, auto_color=False, base_color=base)
    assert sleep_color != base

    # Check channel delta is <= 15% of 255 (~39)
    br, bg, bb = 255, 182, 193
    sr = int(sleep_color[1:3], 16)
    sg = int(sleep_color[3:5], 16)
    sb = int(sleep_color[5:7], 16)
    assert abs(sr - br) <= 40
    assert abs(sg - bg) <= 40
    assert abs(sb - bb) <= 40


def test_blend_hex_color_bounds():
    assert blend_hex_color("#000000", "#FFFFFF", 0.0) == "#000000"
    assert blend_hex_color("#000000", "#FFFFFF", 1.0) == "#ffffff"


def test_qt_prototype_import_and_mood_color():
    """Verify ui.qt_renderer imports cleanly and computes mood tints (both static and auto)."""
    tinted = get_qt_mood_color("#FFB6C1", State.FOCUS, auto_color=False)
    assert tinted.startswith("#")
    assert len(tinted) == 7

    auto_tinted = get_qt_mood_color("#FFB6C1", State.IDLE, auto_color=True, color_hue=0.5)
    assert auto_tinted.startswith("#")
    assert len(auto_tinted) == 7
