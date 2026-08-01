"""Tests for frontend/sleep_logic.py — pure sleep-feature decision helpers.

No Qt / live2d imports — the module is deliberately stdlib-only so the
logic is testable without an OpenGL context.
"""

import random

from frontend.sleep_logic import (
    decide_sleep,
    find_eye_param_ids,
    pick_expression,
    pick_group,
    pick_idle_group,
    pick_sleep_entry_group,
    pick_sleep_expression,
    pick_wake_group,
    random_sleep_duration,
)


class TestDecideSleep:
    def test_probability_zero_never_sleeps(self):
        assert decide_sleep(0.0, random.Random(42)) is False

    def test_probability_one_always_sleeps(self):
        assert decide_sleep(1.0, random.Random(42)) is True

    def test_deterministic_with_seed(self):
        rng = random.Random(7)
        assert decide_sleep(0.5, rng) == decide_sleep(0.5, random.Random(7))

    def test_probability_out_of_range_clamped(self):
        assert decide_sleep(-1.0, random.Random(1)) is False
        assert decide_sleep(2.0, random.Random(1)) is True


class TestRandomSleepDuration:
    def test_within_bounds(self):
        rng = random.Random(3)
        for _ in range(100):
            d = random_sleep_duration(15.0, 180.0, rng)
            assert 15.0 <= d <= 180.0

    def test_swapped_bounds_tolerated(self):
        rng = random.Random(3)
        d = random_sleep_duration(180.0, 15.0, rng)
        assert 15.0 <= d <= 180.0

    def test_deterministic_with_seed(self):
        rng = random.Random(9)
        assert random_sleep_duration(1.0, 5.0, rng) == random_sleep_duration(1.0, 5.0, random.Random(9))


class TestPickGroup:
    def test_first_matching_candidate(self):
        assert pick_group({"smile01": 1, "wink01": 2}, ["surprised01", "smile01"]) == "smile01"

    def test_no_match_returns_none(self):
        assert pick_group({"smile01": 1}, ["surprised01"]) is None

    def test_empty_groups_returns_none(self):
        assert pick_group({}, ["surprised01"]) is None


class TestPickIdleGroup:
    def test_prefers_idle_substring(self):
        groups = {"smile01": 1, "idle01": 1, "sad01": 1}
        assert pick_idle_group(groups) == "idle01"

    def test_falls_back_to_any_group(self):
        assert pick_idle_group({"smile01": 1}) == "smile01"

    def test_empty_groups_returns_none(self):
        assert pick_idle_group({}) is None


class TestPickSleepEntryGroup:
    def test_prefers_nf_prefix(self):
        groups = {"idle01": 1, "nf01": 1, "nf_left01": 1}
        assert pick_sleep_entry_group(groups) == "nf01"

    def test_falls_back_to_idle_then_any(self):
        assert pick_sleep_entry_group({"smile01": 1, "idle01": 1}) == "idle01"
        assert pick_sleep_entry_group({"smile01": 1}) == "smile01"

    def test_empty_groups_returns_none(self):
        assert pick_sleep_entry_group({}) is None


class TestPickWakeGroup:
    def test_prefers_surprised01(self):
        groups = {"smile01": 1, "surprised01": 1}
        assert pick_wake_group(groups) == "surprised01"

    def test_falls_back_to_wink_kandou_smile(self):
        assert pick_wake_group({"smile01": 1}) == "smile01"
        assert pick_wake_group({"kandou01": 1, "smile01": 1}) == "kandou01"
        assert pick_wake_group({"wink01": 1, "smile01": 1}) == "wink01"

    def test_any_group_as_last_resort(self):
        assert pick_wake_group({"cry01": 1}) == "cry01"

    def test_empty_groups_returns_none(self):
        assert pick_wake_group({}) is None


class TestPickExpression:
    def test_present_returns_name(self):
        assert pick_expression(["sleep01", "default"], "sleep01") == "sleep01"

    def test_absent_returns_none(self):
        assert pick_expression(["default"], "sleep01") is None

    def test_empty_returns_none(self):
        assert pick_expression([], "sleep01") is None


class TestFindEyeParamIds:
    def test_cubism2_all_caps_pair(self):
        params = ["PARAM_BODY_ANGLE_Z", "PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN"]
        assert find_eye_param_ids(params) == ["PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN"]

    def test_cubism3_camelcase_pair(self):
        params = ["ParamBodyAngleZ", "ParamEyeLOpen", "ParamEyeROpen"]
        assert find_eye_param_ids(params) == ["ParamEyeLOpen", "ParamEyeROpen"]

    def test_converted_v3_keeps_v2_names(self):
        # v3 renderer model that kept its v2 ids (editor conversion)
        params = ["ParamEyeLOpen", "PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN"]
        assert find_eye_param_ids(params) == ["PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN"]

    def test_case_insensitive_variant(self):
        # Oddball exporter casing must still land on the pair
        params = ["ParamBodyAngleZ", "paramEyeLOpen", "ParamEyeRopen"]
        assert find_eye_param_ids(params) == ["paramEyeLOpen", "ParamEyeRopen"]

    def test_single_shared_eye_param(self):
        # Simplified models drive both eyes from one param
        assert find_eye_param_ids(["ParamEyeLOpen"]) == ["ParamEyeLOpen"]
        assert find_eye_param_ids(["PARAM_EYE_L_OPEN"]) == ["PARAM_EYE_L_OPEN"]

    def test_no_eye_params_returns_empty(self):
        assert find_eye_param_ids(["ParamBodyAngleZ", "ParamMouthForm"]) == []

    def test_empty_params_returns_empty(self):
        assert find_eye_param_ids([]) == []


class TestPickSleepExpression:
    def test_prefers_sleep01(self):
        assert pick_sleep_expression(["default", "sleep", "sleep01"]) == "sleep01"

    def test_falls_back_to_sleep_then_sleeping(self):
        assert pick_sleep_expression(["default", "sleep"]) == "sleep"
        assert pick_sleep_expression(["default", "sleeping"]) == "sleeping"

    def test_case_insensitive(self):
        assert pick_sleep_expression(["default", "Sleep"]) == "Sleep"

    def test_returns_actual_id(self):
        assert pick_sleep_expression(["Sleep01"]) == "Sleep01"

    def test_none_registered_returns_none(self):
        assert pick_sleep_expression(["default", "smile"]) is None
        assert pick_sleep_expression([]) is None
