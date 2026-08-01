"""Tests for frontend/resize_logic.py — free-resize size math.

No Qt / live2d imports — the module is deliberately stdlib-only so the
logic is testable without an OpenGL context.
"""

from frontend.resize_logic import (
    clamped_dimensions,
    handle_dimensions,
    scale_dimensions,
)


class TestClampedDimensions:
    def test_inside_bounds_unchanged(self):
        assert clamped_dimensions(400, 400, 100, 2000, 1500) == (400, 400)

    def test_smaller_than_min_scaled_up_keeping_aspect(self):
        w, h = clamped_dimensions(80, 120, 100, 2000, 1500)
        assert min(w, h) >= 100
        assert abs(h / w - 120 / 80) < 0.01

    def test_wider_than_max_scaled_down_keeping_aspect(self):
        w, h = clamped_dimensions(3000, 1000, 100, 2000, 1500)
        assert w <= 2000 and h <= 1500
        assert abs(h / w - 1000 / 3000) < 0.01

    def test_taller_than_max_scaled_down_keeping_aspect(self):
        w, h = clamped_dimensions(500, 3000, 100, 2000, 1500)
        assert w <= 2000 and h <= 1500
        assert abs(h / w - 3000 / 500) < 0.01

    def test_invalid_sizes_returned_unchanged(self):
        assert clamped_dimensions(0, 400, 100, 2000, 1500) == (0, 400)
        assert clamped_dimensions(-5, 400, 100, 2000, 1500) == (-5, 400)


class TestScaleDimensions:
    def test_enlarge(self):
        w, h = scale_dimensions(400, 400, 1.5, 100, 2000, 1500)
        assert (w, h) == (600, 600)

    def test_shrink(self):
        w, h = scale_dimensions(400, 400, 0.5, 100, 2000, 1500)
        assert (w, h) == (200, 200)

    def test_shrink_clamped_at_min(self):
        w, h = scale_dimensions(400, 400, 0.1, 100, 2000, 1500)
        assert min(w, h) >= 100
        assert abs(h / w - 1.0) < 0.01

    def test_grow_clamped_at_max(self):
        w, h = scale_dimensions(400, 300, 10.0, 100, 2000, 1200)
        assert w <= 2000 and h <= 1200
        assert abs(h / w - 0.75) < 0.01

    def test_aspect_ratio_preserved(self):
        w, h = scale_dimensions(800, 600, 1.3, 100, 2000, 1500)
        assert abs(h / w - 0.75) < 0.01


class TestHandleDimensions:
    def test_width_follows_input(self):
        w, h = handle_dimensions(400, 300, 600, 100, 2000, 1500)
        assert (w, h) == (600, 450)

    def test_shrink_below_min_clamped(self):
        w, h = handle_dimensions(400, 300, 50, 100, 2000, 1500)
        assert min(w, h) >= 100
        assert abs(h / w - 0.75) < 0.01

    def test_grow_beyond_max_clamped(self):
        w, h = handle_dimensions(400, 300, 5000, 100, 2000, 1500)
        assert w <= 2000 and h <= 1500
        assert abs(h / w - 0.75) < 0.01

    def test_aspect_ratio_preserved(self):
        w, h = handle_dimensions(800, 1000, 1000, 100, 2000, 2000)
        assert abs(h / w - 1.25) < 0.01

    def test_degenerate_zero_width_tolerated(self):
        w, h = handle_dimensions(0, 0, 300, 100, 2000, 1500)
        assert (w, h) == (300, 300)
