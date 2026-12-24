"""Entry point for the HotA Read-Only Secondary Skill Advisor.

Usage:
  python main.py                     # Launch compact always-on-top GUI
  python main.py --cli               # Print live memory snapshot & routes to stdout
  python main.py --cli --hero 91     # Inspect a specific hero ID
  python main.py --cli --skill 17    # Target skill ID (default 17 = Earth Magic)
"""

from __future__ import annotations

import argparse
import sys

from advisor_gui import hero_to_sim_state, run_gui
from hota_memory import HotAMemoryError, HotAMemoryReader
from skill_engine import (
    EARTH_MAGIC_SKILL_ID,
    MASTERY_SHORT_RU,
    analyze_pending_level_up,
    analyze_what_if,
    find_joint_route,
    find_optimal_route,
    format_route_lines,
    format_skill_name,
    predict_level_up,
)


def run_cli(
    hero_id_filter: int | None,
    target_skill: int,
    secondary_skill: int | None,
    avoid_skills: frozenset[int],
    depth: int,
    show_all: bool,
) -> int:
    try:
        with HotAMemoryReader() as reader:
            snap = reader.read_snapshot()
    except HotAMemoryError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    turn_note = " [AI TURN]" if snap.is_enemy_turn else ""
    print(f"Connected: {snap.process_name} (PID {snap.pid}), Player={snap.active_player_id}{turn_note}, Active hero={snap.active_hero_id}")
    banned_names = [
        f"{snap.skill_names[i]}(#{i})" for i, b in enumerate(snap.banned_skills) if b != 0
    ]
    print(f"Banned skills on map ({len(banned_names)}): {', '.join(banned_names) or 'none'}")

    heroes = snap.allied_heroes if show_all else snap.player_heroes
    if hero_id_filter is not None:
        heroes = tuple(h for h in snap.allied_heroes if h.hero_id == hero_id_filter)
        if not heroes:
            print(f"[ERROR] Hero ID {hero_id_filter} not found among allied heroes.", file=sys.stderr)
            return 1

    target_nm = format_skill_name(target_skill, snap.skill_names)
    sec_id = secondary_skill if secondary_skill != target_skill else None
    sec_nm = format_skill_name(sec_id, snap.skill_names) if sec_id is not None else ""
    for h in heroes:
        cls = snap.hero_classes[h.hero_class]
        sim = hero_to_sim_state(h)
        star = " [ACTIVE]" if h.is_active else ""
        print("=" * 72)
        print(
            f"Hero #{h.hero_id}: {h.name}{star} | Class={h.class_name} ({'Magic' if cls.is_magic_class else 'Might'}) "
            f"| Lvl={h.level} | Exp={h.experience} | N={h.seed_n} | WisGain={h.wisdom_gain} | MagGain={h.magic_school_gain}"
        )
        skills_str = ", ".join(
            f"{snap.skill_names[i]}({MASTERY_SHORT_RU[lvl]})"
            for i, lvl in enumerate(h.ss_levels)
            if lvl > 0
        )
        print(f"Skills ({h.ss_count}/8): {skills_str or 'none'}")

        pending_lu = (
            snap.active_level_up
            if (snap.active_level_up is not None and snap.active_level_up.hero_id == h.hero_id)
            else None
        )
        joint = None
        if pending_lu is not None:
            l_nm = format_skill_name(pending_lu.left_skill, snap.skill_names)
            r_nm = format_skill_name(pending_lu.right_skill, snap.skill_names)
            print(
                f"*** LEVEL-UP DIALOG OPEN (Lvl {h.level}): "
                f"[Left] {l_nm} ({MASTERY_SHORT_RU.get(pending_lu.left_new_level, '-')}) | "
                f"[Right] {r_nm} ({MASTERY_SHORT_RU.get(pending_lu.right_new_level, '-')}) ***"
            )
            analysis = analyze_pending_level_up(
                sim,
                left_skill=pending_lu.left_skill,
                left_new_level=pending_lu.left_new_level,
                right_skill=pending_lu.right_skill,
                right_new_level=pending_lu.right_new_level,
                target_skill=target_skill,
                class_weights=cls.weights,
                banned_skills=snap.banned_skills,
                max_depth=depth,
                secondary_skill=sec_id,
                avoid_skills=avoid_skills,
            )
            basic = analysis.best_basic
            expert = analysis.best_expert
            joint = analysis.best_joint
        else:
            nxt = predict_level_up(sim, cls.weights, snap.banned_skills)
            l_nm = format_skill_name(nxt.left_skill, snap.skill_names)
            r_nm = format_skill_name(nxt.right_skill, snap.skill_names)
            print(
                f"Next Level (Lvl {nxt.next_level}): "
                f"[Left] {l_nm} ({MASTERY_SHORT_RU.get(nxt.left_new_level, '-')}) | "
                f"[Right] {r_nm} ({MASTERY_SHORT_RU.get(nxt.right_new_level, '-')})"
            )
            basic = find_optimal_route(
                sim, target_skill, 1, cls.weights, snap.banned_skills,
                max_depth=depth, secondary_skill=sec_id, avoid_skills=avoid_skills,
            )
            expert = find_optimal_route(
                sim, target_skill, 3, cls.weights, snap.banned_skills,
                max_depth=depth, secondary_skill=sec_id, avoid_skills=avoid_skills,
            )
            if sec_id is not None:
                joint = find_joint_route(
                    sim, target_skill, sec_id, cls.weights, snap.banned_skills,
                    max_depth=depth, avoid_skills=avoid_skills,
                )

        print(f"\n  [Shortest -> Basic {target_nm}]:")
        for line in format_route_lines(basic, snap.skill_names):
            print(f"    {line}")

        print(f"\n  [Shortest -> Expert {target_nm}] (+{expert.new_non_target_slots} extra slots):")
        for line in format_route_lines(expert, snap.skill_names):
            print(f"    {line}")

        if sec_id is not None and joint is not None:
            print(f"\n  [Joint -> {target_nm} + {sec_nm}]:")
            for line in format_route_lines(joint, snap.skill_names):
                print(f"    {line}")

        if pending_lu is None and h.ss_levels[target_skill] == 0 and (
            not basic.found or (basic.target_level is not None and basic.target_level - h.level > 6)
        ):
            opts = analyze_what_if(
                sim, target_skill, cls.weights, snap.banned_skills,
                max_depth=depth, avoid_skills=avoid_skills,
            )
            print(f"\n  [What-If (+1 external skill -> Basic {target_nm})]:")
            for opt in opts[:5]:
                ext_nm = format_skill_name(opt.external_skill, snap.skill_names)
                print(f"    +{ext_nm} -> Lvl {opt.route.target_level}")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="HoMM3 HotA Read-Only Secondary Skill Advisor")
    parser.add_argument("--cli", action="store_true", help="Run in CLI mode instead of GUI")
    parser.add_argument("--hero", type=int, default=None, help="Hero ID to inspect (CLI mode)")
    parser.add_argument(
        "--skill",
        type=int,
        default=EARTH_MAGIC_SKILL_ID,
        help="Target secondary skill ID (default: 17 = Earth Magic)",
    )
    parser.add_argument(
        "--secondary",
        type=int,
        default=None,
        help="Optional secondary target skill ID (e.g. 15 = Air Magic)",
    )
    parser.add_argument(
        "--avoid",
        type=str,
        default="",
        help="Comma-separated skill IDs to avoid picking (e.g. 11,19,20,27)",
    )
    parser.add_argument("--depth", type=int, default=10, help="Search depth in levels (default: 10)")
    parser.add_argument("--all", "--allies", dest="all", action="store_true", help="Include allied players' heroes (CLI mode, never enemies)")
    args = parser.parse_args()

    avoid_set = frozenset(
        int(tok.strip()) for tok in args.avoid.split(",") if tok.strip().isdigit()
    )

    if args.cli:
        return run_cli(args.hero, args.skill, args.secondary, avoid_set, args.depth, args.all)

    run_gui()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
