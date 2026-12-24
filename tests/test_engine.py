"""Unit & regression tests for the HotA 1.8.x secondary skill RNG engine and BFS planner."""

from __future__ import annotations

import unittest

from hota_memory import FALLBACK_SKILL_NAMES_RU
from skill_engine import (
    EARTH_MAGIC_SKILL_ID,
    WISDOM_SKILL_ID,
    HeroGoalConfig,
    MsvcRng,
    SimHeroState,
    analyze_pending_level_up,
    analyze_what_if,
    compute_level_seed,
    find_joint_route,
    find_optimal_route,
    predict_level_up,
    should_promote_secondary,
    update_hero_goal_config,
)

# Exact HotA 1.8.1 Warlock (Class 11) 30-skill weight table read from [0x67DCEC]
WARLOCK_WEIGHTS_30 = (
    2, 2, 2, 2, 4, 4, 3, 10, 8, 2,
    6, 8, 0, 5, 5, 2, 2, 5, 8, 1,
    1, 4, 1, 1, 8, 10, 0, 6, 0, 0,
)

# Exact HotA 1.8.1 Knight (Class 0) 30-skill weight table (includes Interference=5)
KNIGHT_WEIGHTS_30 = (
    4, 5, 5, 4, 4, 8, 10, 3, 2, 3,
    8, 2, 0, 6, 1, 3, 4, 2, 1, 7,
    5, 4, 7, 5, 1, 1, 5, 2, 5, 0,
)

# Standard HotA land map bans: Navigation (#5) and Resistance (#26)
BANNED_NO_WATER_HOTA = tuple(1 if i in (5, 26) else 0 for i in range(30))


def _make_ss(pairs):
    arr = [0] * 30
    for sid, lvl in pairs:
        arr[sid] = lvl
    return tuple(arr)


class TestHotASkillEngine(unittest.TestCase):
    def test_seed_formula_and_lcg_no_roll_on_singleton(self) -> None:
        seed = compute_level_seed(next_level=7, seed_n=53)
        self.assertEqual(seed, (214013 * 7 + 156823 * 53 + 154079) & 0xFFFFFFFF)

        rng = MsvcRng(seed)
        before = rng.state
        # HoMM3 0x50C7C0 returns immediately without advancing LCG when hi <= lo
        self.assertEqual(rng.rand_range(1, 1), 1)
        self.assertEqual(rng.state, before)
        self.assertEqual(rng.rand_range(3, 1), 3)
        self.assertEqual(rng.state, before)

        val = rng.rand_range(1, 100)
        self.assertTrue(1 <= val <= 100)
        self.assertNotEqual(rng.state, before)

    def test_live_verified_jeddite_6_consecutive_levels(self) -> None:
        """Regression test verified 6/6 live against HotA 1.8.1 (Jeddite, N=53, Lvl 6->12)."""
        state = SimHeroState(
            level=6,
            seed_n=53,
            hero_class=11,  # Warlock (Magic)
            wisdom_gain=3,
            magic_school_gain=5,
            ss_levels=_make_ss([(7, 3), (18, 1), (25, 3)]),  # Exp Wis, Bas Scholar, Exp Sorcery
            ss_count=3,
        )

        # Level 7: Left = Scholar (Adv, #18), Right = Intelligence (Bas, #24)
        off7 = predict_level_up(state, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA)
        self.assertEqual((off7.left_skill, off7.left_new_level), (18, 2))
        self.assertEqual((off7.right_skill, off7.right_new_level), (24, 1))
        assert off7.after_left is not None

        # Level 8 (choose Left on 7): Left = Scholar (Exp, #18), Right = Earth Magic (Bas, #17)
        off8 = predict_level_up(off7.after_left, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA)
        self.assertEqual((off8.left_skill, off8.left_new_level), (18, 3))
        self.assertEqual((off8.right_skill, off8.right_new_level), (17, 1))
        assert off8.after_right is not None
        self.assertEqual(off8.after_right.magic_school_gain, 8)

        # Level 9 (choose Right on 8): Left = Earth Magic (Adv, #17), Right = Mysticism (Bas, #8)
        off9 = predict_level_up(off8.after_right, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA)
        self.assertEqual((off9.left_skill, off9.left_new_level), (17, 2))
        self.assertEqual((off9.right_skill, off9.right_new_level), (8, 1))
        assert off9.after_left is not None

        # Level 10 (choose Left on 9): Left = Scholar (Exp, #18), Right = Leadership (Bas, #6)
        off10 = predict_level_up(off9.after_left, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA)
        self.assertEqual((off10.left_skill, off10.left_new_level), (18, 3))
        self.assertEqual((off10.right_skill, off10.right_new_level), (6, 1))
        assert off10.after_left is not None

        # Level 11 (choose Left on 10): Left = Earth Magic (Exp, #17), Right = Pathfinding (Bas, #0)
        off11 = predict_level_up(off10.after_left, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA)
        self.assertEqual((off11.left_skill, off11.left_new_level), (17, 3))
        self.assertEqual((off11.right_skill, off11.right_new_level), (0, 1))
        assert off11.after_left is not None

        # Level 12 (all 4 skills Expert -> both slots fall back to NEW skills!):
        # Left = Intelligence (Bas, #24), Right = Estates (Bas, #13)
        off12 = predict_level_up(off11.after_left, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA)
        self.assertEqual((off12.left_skill, off12.left_new_level), (24, 1))
        self.assertEqual((off12.right_skill, off12.right_new_level), (13, 1))

    def test_bfs_finds_optimal_basic_and_expert_earth_magic(self) -> None:
        state = SimHeroState(
            level=6,
            seed_n=53,
            hero_class=11,
            wisdom_gain=3,
            magic_school_gain=5,
            ss_levels=_make_ss([(7, 3), (18, 1), (25, 3)]),
            ss_count=3,
        )

        basic = find_optimal_route(
            state, EARTH_MAGIC_SKILL_ID, 1, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA, max_depth=10
        )
        self.assertTrue(basic.found)
        self.assertEqual(basic.target_level, 8)
        self.assertEqual([s.chosen_slot for s in basic.steps], ["L", "R"])

        expert = find_optimal_route(
            state, EARTH_MAGIC_SKILL_ID, 3, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA, max_depth=10
        )
        self.assertTrue(expert.found)
        self.assertEqual(expert.target_level, 11)
        self.assertEqual(expert.new_non_target_slots, 0)
        self.assertEqual([s.chosen_slot for s in expert.steps], ["L", "R", "L", "L", "L"])

    def test_wisdom_pity_timer_and_reset_even_when_declined(self) -> None:
        # Magic class (period 3), wisdom_gain=0, level=2 -> next_level=3 triggers Wisdom pity!
        state = SimHeroState(
            level=2,
            seed_n=10,
            hero_class=11,
            wisdom_gain=0,
            magic_school_gain=2,
            ss_levels=_make_ss([(18, 1)]),  # Only Scholar (no Wisdom yet)
            ss_count=1,
        )
        off = predict_level_up(state, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA)
        self.assertEqual(off.right_skill, WISDOM_SKILL_ID)
        assert off.after_left is not None
        # Even if player picks Left (declining Wisdom), wisdom_gain resets to 3!
        self.assertEqual(off.after_left.wisdom_gain, 3)

    def test_full_8_slots_offers_two_upgrades(self) -> None:
        state = SimHeroState(
            level=10,
            seed_n=42,
            hero_class=0,  # Knight
            wisdom_gain=10,
            magic_school_gain=10,
            ss_levels=_make_ss([
                (0, 1), (1, 1), (2, 1), (6, 1), (19, 1), (22, 1), (23, 1), (28, 1)
            ]),
            ss_count=8,
        )
        off = predict_level_up(state, KNIGHT_WEIGHTS_30, BANNED_NO_WATER_HOTA)
        self.assertEqual(off.left_new_level, 2)
        self.assertEqual(off.right_new_level, 2)
        self.assertNotEqual(off.left_skill, off.right_skill)

    def test_banned_skill_never_offered_new_but_upgradable_if_owned(self) -> None:
        # Navigation (#5) is banned, hero already has Basic Navigation (#5) as ONLY upgradable skill
        state = SimHeroState(
            level=2,
            seed_n=77,
            hero_class=0,
            wisdom_gain=2,
            magic_school_gain=2,
            ss_levels=_make_ss([(5, 1)]),
            ss_count=1,
        )
        off = predict_level_up(state, KNIGHT_WEIGHTS_30, BANNED_NO_WATER_HOTA)
        self.assertEqual(off.left_skill, 5)
        self.assertEqual(off.left_new_level, 2)
        self.assertNotEqual(off.right_skill, 5)
        self.assertNotEqual(off.right_skill, 26)

    def test_what_if_analysis_finds_unlock_options(self) -> None:
        # Pick a Knight with a seed where Earth Magic is rare and verify What-If returns valid routes
        state = SimHeroState(
            level=1,
            seed_n=7,
            hero_class=0,
            wisdom_gain=1,
            magic_school_gain=1,
            ss_levels=_make_ss([(6, 1)]),
            ss_count=1,
        )
        opts = analyze_what_if(
            state, EARTH_MAGIC_SKILL_ID, KNIGHT_WEIGHTS_30, BANNED_NO_WATER_HOTA, max_depth=8
        )
        self.assertTrue(len(opts) > 0)
        # First option should be sorted by earliest target_level
        for a, b in zip(opts, opts[1:]):
            self.assertLessEqual(a.route.target_level, b.route.target_level)
        # Verify the returned route is genuinely valid from the hypothetical +1 state
        best = opts[0]
        hyp = state.with_external_skill(best.external_skill)
        cur = hyp
        for step in best.route.steps:
            off = predict_level_up(cur, KNIGHT_WEIGHTS_30, BANNED_NO_WATER_HOTA)
            if step.chosen_slot == "L":
                self.assertEqual(off.left_skill, step.chosen_skill)
                assert off.after_left is not None
                cur = off.after_left
            else:
                self.assertEqual(off.right_skill, step.chosen_skill)
                assert off.after_right is not None
                cur = off.after_right
        self.assertGreaterEqual(cur.ss_levels[EARTH_MAGIC_SKILL_ID], 1)

    def test_pending_level_up_dialog_evaluates_both_slots_accurately(self) -> None:
        """Live scenario: Jeddite N=89 mid-Level-Up dialog at Lvl 3 (Water Magic vs Sorcery)."""
        # In memory while LevelUpDlg is open: level=3, magic_school_gain=3 already updated,
        # but neither Water Magic (#16) nor Sorcery (#25) has been added to ss_levels yet.
        state_mid_dialog = SimHeroState(
            level=3,
            seed_n=89,
            hero_class=11,
            wisdom_gain=2,
            magic_school_gain=3,
            ss_levels=_make_ss([(7, 3)]),
            ss_count=1,
        )
        analysis = analyze_pending_level_up(
            state_mid_dialog,
            left_skill=16,   # Water Magic (Basic)
            left_new_level=1,
            right_skill=25,  # Sorcery (Basic)
            right_new_level=1,
            target_skill=EARTH_MAGIC_SKILL_ID,
            class_weights=WARLOCK_WEIGHTS_30,
            banned_skills=BANNED_NO_WATER_HOTA,
            max_depth=10,
        )
        self.assertEqual(analysis.recommended_slot_basic, "L")
        self.assertEqual(analysis.recommended_slot_expert, "L")
        self.assertEqual(analysis.best_basic.target_level, 4)
        self.assertEqual(analysis.best_expert.target_level, 8)
        self.assertTrue(analysis.best_basic.steps[0].is_current_choice)
        self.assertEqual(analysis.best_basic.steps[0].level, 3)
        self.assertEqual(analysis.best_basic.steps[0].chosen_slot, "L")
        self.assertIsNotNone(analysis.right_basic)
        assert analysis.right_basic is not None
        self.assertEqual(analysis.right_basic.target_level, 7)

        # Direct hit on the currently open dialog (Earth Magic offered right now in Right slot!)
        direct = analyze_pending_level_up(
            state_mid_dialog,
            left_skill=16,
            left_new_level=1,
            right_skill=EARTH_MAGIC_SKILL_ID,
            right_new_level=1,
            target_skill=EARTH_MAGIC_SKILL_ID,
            class_weights=WARLOCK_WEIGHTS_30,
            banned_skills=BANNED_NO_WATER_HOTA,
            max_depth=10,
        )
        self.assertEqual(direct.recommended_slot_basic, "R")
        self.assertEqual(direct.best_basic.target_level, 3)
        self.assertEqual(len(direct.best_basic.steps), 1)
        self.assertTrue(direct.best_basic.steps[0].is_current_choice)
        self.assertTrue(direct.best_basic.steps[0].is_target_hit)

    def test_secondary_target_joint_route_and_tiebreak(self) -> None:
        # Jeddite N=53 at Lvl 6: Earth Magic (#17) + Air Magic (#15)
        state = SimHeroState(
            level=6,
            seed_n=53,
            hero_class=11,
            wisdom_gain=3,
            magic_school_gain=5,
            ss_levels=_make_ss([(7, 3), (18, 1), (25, 3)]),
            ss_count=3,
        )
        joint = find_joint_route(
            state, EARTH_MAGIC_SKILL_ID, 15, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA, max_depth=10
        )
        self.assertTrue(joint.found)
        self.assertTrue(joint.is_joint_route)
        # Replay joint route step-by-step and verify BOTH Earth (#17) and Air (#15) are learned
        cur = state
        for st in joint.steps:
            off = predict_level_up(cur, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA)
            if st.chosen_slot == "L":
                self.assertEqual(off.left_skill, st.chosen_skill)
                assert off.after_left is not None
                cur = off.after_left
            else:
                self.assertEqual(off.right_skill, st.chosen_skill)
                assert off.after_right is not None
                cur = off.after_right
        self.assertGreaterEqual(cur.ss_levels[EARTH_MAGIC_SKILL_ID], 1)
        self.assertGreaterEqual(cur.ss_levels[15], 1)

        # Pending dialog with secondary target computes joint routes for both slots
        state_mid = SimHeroState(
            level=3,
            seed_n=89,
            hero_class=11,
            wisdom_gain=2,
            magic_school_gain=3,
            ss_levels=_make_ss([(7, 3)]),
            ss_count=1,
        )
        analysis = analyze_pending_level_up(
            state_mid,
            left_skill=16,
            left_new_level=1,
            right_skill=25,
            right_new_level=1,
            target_skill=EARTH_MAGIC_SKILL_ID,
            class_weights=WARLOCK_WEIGHTS_30,
            banned_skills=BANNED_NO_WATER_HOTA,
            max_depth=10,
            secondary_skill=15,  # Air Magic
        )
        self.assertIsNotNone(analysis.best_joint)
        assert analysis.best_joint is not None
        self.assertTrue(analysis.best_joint.is_joint_route)
        # Choosing Water Magic (#16) as secondary shouldn't count Water Magic as an unwanted extra slot
        analysis_water_sec = analyze_pending_level_up(
            state_mid,
            left_skill=16,
            left_new_level=1,
            right_skill=25,
            right_new_level=1,
            target_skill=EARTH_MAGIC_SKILL_ID,
            class_weights=WARLOCK_WEIGHTS_30,
            banned_skills=BANNED_NO_WATER_HOTA,
            max_depth=10,
            secondary_skill=16,  # Water Magic
        )
        self.assertEqual(analysis_water_sec.best_basic.new_non_target_slots, 0)
        self.assertEqual(analysis_water_sec.best_basic.secondary_levels_gained, 1)

    def test_auto_promotion_secondary_to_primary(self) -> None:
        # Promote on Basic (threshold=1)
        self.assertTrue(should_promote_secondary(0, 1, secondary_skill=15, promote_threshold=1))
        self.assertFalse(should_promote_secondary(1, 1, secondary_skill=15, promote_threshold=1))
        self.assertFalse(should_promote_secondary(1, 2, secondary_skill=15, promote_threshold=1))
        self.assertFalse(should_promote_secondary(None, 1, secondary_skill=15, promote_threshold=1))
        self.assertFalse(should_promote_secondary(0, 1, secondary_skill=None, promote_threshold=1))

        # Promote on Expert (threshold=3)
        self.assertFalse(should_promote_secondary(0, 1, secondary_skill=15, promote_threshold=3))
        self.assertFalse(should_promote_secondary(1, 2, secondary_skill=15, promote_threshold=3))
        self.assertTrue(should_promote_secondary(2, 3, secondary_skill=15, promote_threshold=3))
        self.assertFalse(should_promote_secondary(3, 3, secondary_skill=15, promote_threshold=3))

    def test_per_hero_independent_goal_configs(self) -> None:
        # Hero A (Jeddite) and Hero B (Darkstorn) both start wanting Earth + Air
        cfg_jeddite = HeroGoalConfig(
            primary_skill=EARTH_MAGIC_SKILL_ID,
            secondary_skill=15,
            promote_threshold=1,
            route_mode="joint",
            last_primary_level=0,
        )
        cfg_darkstorn = HeroGoalConfig(
            primary_skill=EARTH_MAGIC_SKILL_ID,
            secondary_skill=15,
            promote_threshold=1,
            route_mode="joint",
            last_primary_level=0,
        )

        # Jeddite obtains Basic Earth Magic -> promotes Air to Primary, clears Secondary, switches off 'joint'
        promoted_j = update_hero_goal_config(
            cfg_jeddite, _make_ss([(7, 3), (EARTH_MAGIC_SKILL_ID, 1)]), FALLBACK_SKILL_NAMES_RU
        )
        # Darkstorn does NOT have Earth Magic yet -> remains unchanged
        promoted_d = update_hero_goal_config(
            cfg_darkstorn, _make_ss([(7, 1), (21, 1)]), FALLBACK_SKILL_NAMES_RU
        )

        self.assertTrue(promoted_j)
        self.assertFalse(promoted_d)

        self.assertEqual(cfg_jeddite.primary_skill, 15)
        self.assertIsNone(cfg_jeddite.secondary_skill)
        self.assertEqual(cfg_jeddite.route_mode, "basic")
        self.assertIsNotNone(cfg_jeddite.promotion_notice)

        self.assertEqual(cfg_darkstorn.primary_skill, EARTH_MAGIC_SKILL_ID)
        self.assertEqual(cfg_darkstorn.secondary_skill, 15)
        self.assertEqual(cfg_darkstorn.route_mode, "joint")
        self.assertIsNone(cfg_darkstorn.promotion_notice)

    def test_avoid_skills_strictly_bypassed_in_routes_and_level_up_dialog(self) -> None:
        # Darkstorn N=231 at Lvl 4 normally picks Intelligence (#24) on Lvl 5 -> Earth on Lvl 9.
        # If we exclude Intelligence (#24), BFS MUST find a route bypassing #24 completely!
        state = SimHeroState(
            level=4,
            seed_n=231,
            hero_class=11,
            wisdom_gain=3,
            magic_school_gain=3,
            ss_levels=_make_ss([(7, 3), (8, 1), (21, 1)]),
            ss_count=3,
        )
        raw_route = find_optimal_route(
            state, EARTH_MAGIC_SKILL_ID, 1, WARLOCK_WEIGHTS_30, BANNED_NO_WATER_HOTA, max_depth=10
        )
        self.assertTrue(raw_route.found)
        self.assertIn(24, [st.chosen_skill for st in raw_route.steps])

        avoid = frozenset({24, 19, 11})  # Intelligence, Tactics, Eagle Eye
        bypass_route = find_optimal_route(
            state,
            EARTH_MAGIC_SKILL_ID,
            1,
            WARLOCK_WEIGHTS_30,
            BANNED_NO_WATER_HOTA,
            max_depth=10,
            avoid_skills=avoid,
        )
        if bypass_route.found:
            for st in bypass_route.steps:
                self.assertNotIn(st.chosen_skill, avoid)

        # Joint route must also never pick any avoided skill
        joint_bypass = find_joint_route(
            state,
            EARTH_MAGIC_SKILL_ID,
            15,
            WARLOCK_WEIGHTS_30,
            BANNED_NO_WATER_HOTA,
            max_depth=10,
            avoid_skills=avoid,
        )
        if joint_bypass.found:
            for st in joint_bypass.steps:
                self.assertNotIn(st.chosen_skill, avoid)

        # Pending Level-Up dialog: if Left (#16 Water Magic) is avoided and Right (#25 Sorcery) is allowed,
        # advisor must NOT recommend Left and must recommend Right instead!
        state_mid = SimHeroState(
            level=3,
            seed_n=89,
            hero_class=11,
            wisdom_gain=2,
            magic_school_gain=3,
            ss_levels=_make_ss([(7, 3)]),
            ss_count=1,
        )
        a_avoid_left = analyze_pending_level_up(
            state_mid,
            left_skill=16,
            left_new_level=1,
            right_skill=25,
            right_new_level=1,
            target_skill=EARTH_MAGIC_SKILL_ID,
            class_weights=WARLOCK_WEIGHTS_30,
            banned_skills=BANNED_NO_WATER_HOTA,
            max_depth=10,
            avoid_skills=frozenset({16}),
        )
        self.assertTrue(a_avoid_left.left_is_avoided)
        self.assertFalse(a_avoid_left.right_is_avoided)
        self.assertEqual(a_avoid_left.recommended_slot_basic, "R")
        # Even along the Right branch, the Lvl 6 Water Magic (#16) path is bypassed -> clean Lvl 9 route!
        self.assertTrue(a_avoid_left.best_basic.found)
        self.assertEqual(a_avoid_left.best_basic.target_level, 9)
        for st in a_avoid_left.best_basic.steps:
            self.assertNotIn(st.chosen_skill, {16})

        # If BOTH offered slots are avoided, fall back cleanly to the lesser evil (Left = Lvl 4)
        a_avoid_both = analyze_pending_level_up(
            state_mid,
            left_skill=16,
            left_new_level=1,
            right_skill=25,
            right_new_level=1,
            target_skill=EARTH_MAGIC_SKILL_ID,
            class_weights=WARLOCK_WEIGHTS_30,
            banned_skills=BANNED_NO_WATER_HOTA,
            max_depth=10,
            avoid_skills=frozenset({16, 25}),
        )
        self.assertTrue(a_avoid_both.left_is_avoided)
        self.assertTrue(a_avoid_both.right_is_avoided)
        self.assertEqual(a_avoid_both.recommended_slot_basic, "L")

        # What-If must not suggest avoided skills either
        what_if_opts = analyze_what_if(
            state,
            EARTH_MAGIC_SKILL_ID,
            WARLOCK_WEIGHTS_30,
            BANNED_NO_WATER_HOTA,
            max_depth=8,
            avoid_skills=avoid,
        )
        for opt in what_if_opts:
            self.assertNotIn(opt.external_skill, avoid)
            for st in opt.route.steps:
                self.assertNotIn(st.chosen_skill, avoid)


if __name__ == "__main__":
    unittest.main()
