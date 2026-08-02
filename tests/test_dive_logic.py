"""Tests for frontend/dive_logic.py — pure edge-dive decision helpers.

No Qt / live2d imports — the module is deliberately stdlib-only so the
logic is testable without an OpenGL context.
"""

import random

from frontend.dive_logic import (
    EDGES,
    OFFSCREEN_MARGIN,
    ease_in_out,
    edge_rotation,
    entry_geometry,
    exit_position,
    lerp,
    pick_exit_edge,
    pick_reentry_edge,
    random_dive_delay,
    random_offscreen_duration,
)

# Window 300x200 sitting near the middle of a 1920x1080 screen.
SCREEN = (0.0, 0.0, 1920.0, 1080.0)


class TestRandomDiveDelay:
    def test_within_bounds(self):
        rng = random.Random(3)
        for _ in range(100):
            d = random_dive_delay(300.0, 1200.0, rng)
            assert 300.0 <= d <= 1200.0

    def test_swapped_bounds_tolerated(self):
        d = random_dive_delay(1200.0, 300.0, random.Random(3))
        assert 300.0 <= d <= 1200.0

    def test_deterministic_with_seed(self):
        assert random_dive_delay(1.0, 5.0, random.Random(9)) == random_dive_delay(
            1.0, 5.0, random.Random(9)
        )


class TestRandomOffscreenDuration:
    def test_within_bounds(self):
        rng = random.Random(4)
        for _ in range(100):
            d = random_offscreen_duration(15.0, 60.0, rng)
            assert 15.0 <= d <= 60.0

    def test_swapped_bounds_tolerated(self):
        d = random_offscreen_duration(60.0, 15.0, random.Random(4))
        assert 15.0 <= d <= 60.0

    def test_deterministic_with_seed(self):
        assert random_offscreen_duration(1.0, 5.0, random.Random(9)) == random_offscreen_duration(
            1.0, 5.0, random.Random(9)
        )


class TestPickReentryEdge:
    def test_always_one_of_four_edges(self):
        rng = random.Random(5)
        for _ in range(100):
            assert pick_reentry_edge(rng) in EDGES

    def test_deterministic_with_seed(self):
        assert pick_reentry_edge(random.Random(7)) == pick_reentry_edge(random.Random(7))


class TestPickExitEdge:
    def test_picks_nearest_edge(self):
        # Window near the left border → runs off the left edge
        assert pick_exit_edge((20.0, 400.0, 300.0, 200.0), SCREEN) == "left"
        # Near the bottom border → bottom
        assert pick_exit_edge((800.0, 950.0, 300.0, 200.0), SCREEN) == "bottom"
        # Near the right border → right
        assert pick_exit_edge((1700.0, 400.0, 300.0, 200.0), SCREEN) == "right"
        # Near the top border → top
        assert pick_exit_edge((800.0, 10.0, 300.0, 200.0), SCREEN) == "top"

    def test_window_straddling_border_picks_that_side(self):
        # Half off the bottom edge — the clamped 0 distance makes bottom win
        assert pick_exit_edge((800.0, 1000.0, 300.0, 200.0), SCREEN) == "bottom"

    def test_tie_breaks_at_random_but_valid(self):
        # Dead center — all distances equal; every pick must still be an edge
        rng = random.Random(11)
        center = ((1920 - 300) / 2, (1080 - 200) / 2, 300.0, 200.0)
        for _ in range(100):
            assert pick_exit_edge(center, SCREEN, rng) in EDGES

    def test_deterministic_with_seed(self):
        rect = (20.0, 400.0, 300.0, 200.0)
        assert pick_exit_edge(rect, SCREEN, random.Random(2)) == pick_exit_edge(
            rect, SCREEN, random.Random(2)
        )


class TestEdgeRotation:
    def test_head_aims_at_screen_center(self):
        assert edge_rotation("left") == 90.0  # head right
        assert edge_rotation("right") == -90.0  # head left
        assert edge_rotation("top") == 180.0  # head down
        assert edge_rotation("bottom") == 0.0  # head up — already upright


class TestExitPosition:
    def test_window_fully_outside_screen(self):
        win = (800.0, 400.0, 300.0, 200.0)
        for edge in EDGES:
            x, y = exit_position(win, SCREEN, edge)
            sx, sy, sw, sh = SCREEN
            if edge == "left":
                assert x + 300.0 < sx
            elif edge == "right":
                assert x > sx + sw
            elif edge == "top":
                assert y + 200.0 < sy
            else:
                assert y > sy + sh

    def test_keeps_cross_edge_coordinate(self):
        win = (800.0, 400.0, 300.0, 200.0)
        # Straight horizontal run-off for left/right
        assert exit_position(win, SCREEN, "left") == (
            -300.0 - OFFSCREEN_MARGIN, 400.0,
        )
        assert exit_position(win, SCREEN, "right") == (
            1920.0 + OFFSCREEN_MARGIN, 400.0,
        )
        # Straight vertical run-off for top/bottom
        assert exit_position(win, SCREEN, "top") == (
            800.0, -200.0 - OFFSCREEN_MARGIN,
        )
        assert exit_position(win, SCREEN, "bottom") == (
            800.0, 1080.0 + OFFSCREEN_MARGIN,
        )


class TestEntryGeometry:
    def test_start_fully_outside_and_aligned_with_target(self):
        rng = random.Random(13)
        win = (800.0, 400.0, 300.0, 200.0)
        for edge in EDGES:
            start, target = entry_geometry(win, SCREEN, edge, rng)
            sx, sy, sw, sh = SCREEN
            if edge == "left":
                assert start[0] + 300.0 < sx and start[1] == target[1]
            elif edge == "right":
                assert start[0] > sx + sw and start[1] == target[1]
            elif edge == "top":
                assert start[1] + 200.0 < sy and start[0] == target[0]
            else:
                assert start[1] > sy + sh and start[0] == target[0]

    def test_target_fully_inside_screen(self):
        rng = random.Random(13)
        win = (800.0, 400.0, 300.0, 200.0)
        for edge in EDGES:
            _, target = entry_geometry(win, SCREEN, edge, rng)
            sx, sy, sw, sh = SCREEN
            assert sx <= target[0] <= sx + sw - 300.0
            assert sy <= target[1] <= sy + sh - 200.0

    def test_target_depth_limited(self):
        # Depth along the edge axis is at most 40% of the available span
        rng = random.Random(13)
        win = (800.0, 400.0, 300.0, 200.0)
        for _ in range(100):
            _, target = entry_geometry(win, SCREEN, "left", rng)
            assert 0.0 <= target[0] <= (1920.0 - 300.0) * 0.4
            _, target = entry_geometry(win, SCREEN, "top", rng)
            assert 0.0 <= target[1] <= (1080.0 - 200.0) * 0.4

    def test_deterministic_with_seed(self):
        win = (800.0, 400.0, 300.0, 200.0)
        assert entry_geometry(win, SCREEN, "left", random.Random(6)) == entry_geometry(
            win, SCREEN, "left", random.Random(6)
        )


class TestInterpolation:
    def test_lerp_basic(self):
        assert lerp(0.0, 90.0, 0.5) == 45.0
        assert lerp(10.0, 20.0, 0.0) == 10.0
        assert lerp(10.0, 20.0, 1.0) == 20.0

    def test_ease_in_out_endpoints(self):
        assert ease_in_out(0.0) == 0.0
        assert ease_in_out(1.0) == 1.0
        assert ease_in_out(-0.5) == 0.0  # clamped
        assert ease_in_out(1.5) == 1.0  # clamped

    def test_ease_in_out_midpoint(self):
        assert ease_in_out(0.5) == 0.5  # smoothstep(0.5) = 0.5

    def test_ease_in_out_is_symmetric_and_monotonic(self):
        prev = -0.001
        for i in range(11):
            t = i / 10.0
            v = ease_in_out(t)
            assert v >= prev  # monotonic non-decreasing
            assert abs(v - (1.0 - ease_in_out(1.0 - t))) < 1e-9  # symmetric
            prev = v
