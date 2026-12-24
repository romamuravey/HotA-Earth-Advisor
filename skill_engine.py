"""Exact HoMM3: HotA secondary skill RNG simulator and optimal BFS/tree planner.

Verified instruction-by-instruction against h3hota HD.exe (0x4DAA71..0x4DB1F0,
0x50C7B0..0x50C7EC) and HotA 1.8.1 runtime hooks (hota.dll).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import AbstractSet, Dict, FrozenSet, List, Optional, Sequence, Tuple


WISDOM_SKILL_ID = 7
EARTH_MAGIC_SKILL_ID = 17
MAGIC_SCHOOL_IDS: Tuple[int, ...] = (14, 15, 16, 17)  # Fire, Air, Water, Earth (order @ 0x679CBC)
MAX_SKILL_SLOTS = 8
MAX_SKILL_LEVEL = 3

MASTERY_SHORT_RU: Dict[int, str] = {
    0: "Нет",
    1: "Баз.",
    2: "Продв.",
    3: "Эксп.",
}

MASTERY_FULL_RU: Dict[int, str] = {
    0: "Нет",
    1: "Базовая",
    2: "Продвинутая",
    3: "Экспертная",
}

# Soft preference penalty for tie-breaking when a new non-target skill slot must be filled.
# Lower = more desirable utility skill; higher = junk skill to avoid if an alternative exists.
SKILL_JUNK_PENALTY: Dict[int, int] = {
    7: 1,   # Wisdom
    17: 1,  # Earth Magic
    15: 2,  # Air Magic
    2: 2,   # Logistics
    16: 3,  # Water Magic
    24: 3,  # Intelligence
    23: 3,  # Armorer
    22: 3,  # Offense
    14: 4,  # Fire Magic
    19: 4,  # Tactics
    25: 4,  # Sorcery
    0: 4,   # Pathfinding
    4: 4,   # Diplomacy
    28: 4,  # Interference
    1: 5,   # Archery
    6: 5,   # Leadership
    9: 5,   # Luck
    12: 5,  # Necromancy
    13: 5,  # Estates
    29: 5,  # Runes
    3: 6,   # Scouting
    18: 6,  # Scholar
    20: 6,  # Artillery
    10: 7,  # Ballistics
    8: 7,   # Mysticism
    26: 7,  # Resistance
    27: 8,  # First Aid
    21: 8,  # Learning
    5: 9,   # Navigation
    11: 10, # Eagle Eye
}


class MsvcRng:
    """Exact replica of HoMM3's MSVC LCG (0x50C7B0 srand / 0x50C7C0 Rand)."""

    __slots__ = ("state",)

    def __init__(self, seed: int) -> None:
        self.state = seed & 0xFFFFFFFF

    def rand(self) -> int:
        self.state = (214013 * self.state + 2531011) & 0xFFFFFFFF
        return (self.state >> 16) & 0x7FFF

    def rand_range(self, lo: int, hi: int) -> int:
        """Replica of 0x50C7C0: returns immediately WITHOUT calling rand() if hi <= lo."""
        if hi == lo:
            return hi
        if hi < lo:
            return lo
        return lo + (self.rand() % (hi - lo + 1))


@dataclass(frozen=True)
class SimHeroState:
    """Immutable hero progression state used for simulation and tree search."""

    level: int
    seed_n: int
    hero_class: int
    wisdom_gain: int
    magic_school_gain: int
    ss_levels: Tuple[int, ...]
    ss_count: int

    @property
    def is_magic_class(self) -> bool:
        return (self.hero_class % 2) == 1

    @property
    def wisdom_period(self) -> int:
        return 3 if self.is_magic_class else 6

    @property
    def magic_period(self) -> int:
        return 3 if self.is_magic_class else 4

    def with_external_skill(self, skill_id: int) -> "SimHeroState":
        """Return state after acquiring 1 level of skill_id from Witch Hut / University."""
        old_lvl = self.ss_levels[skill_id]
        if old_lvl >= MAX_SKILL_LEVEL:
            return self
        if old_lvl == 0 and self.ss_count >= MAX_SKILL_SLOTS:
            return self
        new_levels = list(self.ss_levels)
        new_levels[skill_id] = old_lvl + 1
        return SimHeroState(
            level=self.level,
            seed_n=self.seed_n,
            hero_class=self.hero_class,
            wisdom_gain=self.wisdom_gain,
            magic_school_gain=self.magic_school_gain,
            ss_levels=tuple(new_levels),
            ss_count=self.ss_count + (1 if old_lvl == 0 else 0),
        )


@dataclass(frozen=True)
class LevelUpOffer:
    next_level: int
    left_skill: int          # -1 if no skill offered
    left_new_level: int      # 1..3 (or 0 if -1)
    right_skill: int         # -1 if no skill offered
    right_new_level: int     # 1..3 (or 0 if -1)
    after_left: Optional[SimHeroState]
    after_right: Optional[SimHeroState]


@dataclass(frozen=True)
class RouteStep:
    level: int               # Hero level reached on this step
    chosen_slot: str         # "L" or "R"
    chosen_skill: int
    chosen_new_level: int
    alt_skill: int           # The other slot's skill (-1 if none)
    alt_new_level: int
    is_target_hit: bool = False
    is_current_choice: bool = False
    is_secondary_hit: bool = False


@dataclass(frozen=True)
class SkillRoute:
    target_skill: int
    target_mastery: int      # 1=Basic, 2=Advanced, 3=Expert
    found: bool
    already_achieved: bool
    target_level: Optional[int]
    steps: Tuple[RouteStep, ...]
    new_non_target_slots: int
    junk_penalty: int
    max_depth_searched: int
    secondary_skill: Optional[int] = None
    secondary_levels_gained: int = 0
    is_joint_route: bool = False


@dataclass(frozen=True)
class PendingLevelUpAnalysis:
    """Comparison of Left vs Right picks on a currently open in-game Level-Up dialog."""

    level: int
    left_skill: int
    left_new_level: int
    right_skill: int
    right_new_level: int
    left_basic: Optional[SkillRoute]
    right_basic: Optional[SkillRoute]
    left_expert: Optional[SkillRoute]
    right_expert: Optional[SkillRoute]
    best_basic: SkillRoute
    best_expert: SkillRoute
    recommended_slot_basic: Optional[str]   # "L", "R", or None
    recommended_slot_expert: Optional[str]  # "L", "R", or None
    left_joint: Optional[SkillRoute] = None
    right_joint: Optional[SkillRoute] = None
    best_joint: Optional[SkillRoute] = None
    recommended_slot_joint: Optional[str] = None
    left_is_avoided: bool = False
    right_is_avoided: bool = False


@dataclass(frozen=True)
class WhatIfOption:
    external_skill: int
    route: SkillRoute


def compute_level_seed(next_level: int, seed_n: int) -> int:
    """Exact HoMM3 level-up RNG seed formula (0x4DAA71..0x4DAA9F)."""
    return (214013 * next_level + 156823 * seed_n + 154079) & 0xFFFFFFFF


def _rnd_skill(
    ss_levels: Sequence[int],
    ss_count: int,
    next_level: int,
    wisdom_gain: int,
    magic_school_gain: int,
    wisdom_period: int,
    magic_period: int,
    min_lvl: int,
    max_lvl: int,
    excluded: int,
    class_weights: Sequence[int],
    banned_skills: Sequence[int],
    rng: MsvcRng,
) -> int:
    """Exact replica of HoMM3 / HotA 1.8.1 RndSkill (0x4DAF70..0x4DB1F0)."""
    if ss_count >= MAX_SKILL_SLOTS:
        min_lvl = 1
    if min_lvl >= max_lvl:
        return -1

    num_skills = len(class_weights)

    # 1. Wisdom pity timer (0x4DB01F..0x4DB060)
    if wisdom_gain + wisdom_period <= next_level:
        w_lvl = ss_levels[WISDOM_SKILL_ID]
        if (
            min_lvl <= w_lvl < max_lvl
            and excluded != WISDOM_SKILL_ID
            and banned_skills[WISDOM_SKILL_ID] == 0
        ):
            return WISDOM_SKILL_ID

    # 2. Magic School pity timer (0x4DB061..0x4DB13B)
    if (
        magic_school_gain + magic_period <= next_level
        and excluded not in MAGIC_SCHOOL_IDS
    ):
        total = 0
        eligible: List[Tuple[int, int]] = []
        for s in MAGIC_SCHOOL_IDS:
            lvl = ss_levels[s]
            if min_lvl <= lvl < max_lvl and banned_skills[s] == 0:
                # 0x4DB0C4: if already learned (lvl > 0) weight is 1; else class_weight[s]
                w = 1 if lvl > 0 else class_weights[s]
                if w > 0:
                    eligible.append((s, w))
                    total += w
        if total > 0:
            roll = rng.rand_range(1, total)
            for s, w in eligible:
                roll -= w
                if roll <= 0:
                    return s

    # 3. Normal weighted pool across all skills 0..num_skills-1 (0x4DB13D..0x4DB1EB)
    total = 0
    eligible = []
    for s in range(num_skills):
        lvl = ss_levels[s]
        if min_lvl <= lvl < max_lvl and s != excluded:
            # 0x4DB161..0x4DB17A & 0x4DB1C6:
            # If banned, base weight is 0; if base weight == 0 and lvl > 0, weight becomes 1.
            if banned_skills[s] != 0:
                w = 1 if lvl > 0 else 0
            else:
                w = class_weights[s]
                if w == 0 and lvl > 0:
                    w = 1
            if w > 0:
                eligible.append((s, w))
                total += w

    if total <= 0:
        return -1

    roll = rng.rand_range(1, total)
    for s, w in eligible:
        roll -= w
        if roll <= 0:
            return s
    return -1


def _apply_choice(
    state: SimHeroState,
    next_level: int,
    chosen_skill: int,
    new_wisdom_gain: int,
    new_magic_gain: int,
) -> SimHeroState:
    new_levels = list(state.ss_levels)
    new_count = state.ss_count
    if chosen_skill >= 0:
        old_lvl = new_levels[chosen_skill]
        if old_lvl < MAX_SKILL_LEVEL:
            new_levels[chosen_skill] = old_lvl + 1
            if old_lvl == 0:
                new_count += 1
    return SimHeroState(
        level=next_level,
        seed_n=state.seed_n,
        hero_class=state.hero_class,
        wisdom_gain=new_wisdom_gain,
        magic_school_gain=new_magic_gain,
        ss_levels=tuple(new_levels),
        ss_count=new_count,
    )


def predict_level_up(
    state: SimHeroState,
    class_weights: Sequence[int],
    banned_skills: Sequence[int],
) -> LevelUpOffer:
    """Predict exact Left and Right secondary skill offers for state.level + 1."""
    next_level = state.level + 1
    seed = compute_level_seed(next_level, state.seed_n)
    rng = MsvcRng(seed)

    # 0x4DAAAF: Primary skill roll (Rand(1, 100)) ALWAYS consumes 1 LCG step
    rng.rand_range(1, 100)

    wis_period = state.wisdom_period
    mag_period = state.magic_period

    # Left slot: try upgrading existing skill [1, 3); fallback to any [0, 3)
    left = _rnd_skill(
        state.ss_levels, state.ss_count, next_level,
        state.wisdom_gain, state.magic_school_gain,
        wis_period, mag_period,
        min_lvl=1, max_lvl=3, excluded=-1,
        class_weights=class_weights, banned_skills=banned_skills, rng=rng,
    )
    if left == -1:
        left = _rnd_skill(
            state.ss_levels, state.ss_count, next_level,
            state.wisdom_gain, state.magic_school_gain,
            wis_period, mag_period,
            min_lvl=0, max_lvl=3, excluded=-1,
            class_weights=class_weights, banned_skills=banned_skills, rng=rng,
        )

    # 0x4DABDB..0x4DABF7: magic_school_gain updates immediately if left is a magic school
    mid_magic_gain = next_level if left in MAGIC_SCHOOL_IDS else state.magic_school_gain

    # Right slot: try new skill [0, 1) excluding left; fallback to any [0, 3) excluding left
    right = _rnd_skill(
        state.ss_levels, state.ss_count, next_level,
        state.wisdom_gain, mid_magic_gain,
        wis_period, mag_period,
        min_lvl=0, max_lvl=1, excluded=left,
        class_weights=class_weights, banned_skills=banned_skills, rng=rng,
    )
    if right == -1:
        right = _rnd_skill(
            state.ss_levels, state.ss_count, next_level,
            state.wisdom_gain, mid_magic_gain,
            wis_period, mag_period,
            min_lvl=0, max_lvl=3, excluded=left,
            class_weights=class_weights, banned_skills=banned_skills, rng=rng,
        )

    # 0x4DAC20..0x4DAC60: post-offer update of both pity timers (even if player doesn't pick them)
    new_wis_gain = next_level if (left == WISDOM_SKILL_ID or right == WISDOM_SKILL_ID) else state.wisdom_gain
    new_mag_gain = (
        next_level
        if (left in MAGIC_SCHOOL_IDS or right in MAGIC_SCHOOL_IDS)
        else state.magic_school_gain
    )

    left_new_lvl = state.ss_levels[left] + 1 if left >= 0 else 0
    right_new_lvl = state.ss_levels[right] + 1 if right >= 0 else 0

    after_left = (
        _apply_choice(state, next_level, left, new_wis_gain, new_mag_gain)
        if left >= 0
        else None
    )
    after_right = (
        _apply_choice(state, next_level, right, new_wis_gain, new_mag_gain)
        if right >= 0
        else None
    )

    return LevelUpOffer(
        next_level=next_level,
        left_skill=left,
        left_new_level=left_new_lvl,
        right_skill=right,
        right_new_level=right_new_lvl,
        after_left=after_left,
        after_right=after_right,
    )


def find_optimal_route(
    initial_state: SimHeroState,
    target_skill: int,
    target_mastery: int,
    class_weights: Sequence[int],
    banned_skills: Sequence[int],
    max_depth: int = 10,
    secondary_skill: Optional[int] = None,
    avoid_skills: AbstractSet[int] = frozenset(),
) -> SkillRoute:
    """BFS over the binary choice tree up to max_depth levels to reach target_skill >= target_mastery.

    Strictly bypasses any branch that picks a skill in avoid_skills (excluding target/secondary).
    Tie-breaks at the minimum level by:
      1. Most levels of secondary_skill picked up along the way (when secondary_skill is set).
      2. Fewest new non-target/non-secondary skill slots occupied along the path.
      3. Lowest junk-skill penalty among newly opened unwanted slots.
      4. Earliest acquisition of Basic target skill along the path.
    """
    if secondary_skill == target_skill:
        secondary_skill = None
    effective_avoid = (
        frozenset(s for s in avoid_skills if s != target_skill and s != secondary_skill)
        if avoid_skills
        else frozenset()
    )

    cur_lvl = initial_state.ss_levels[target_skill]
    if cur_lvl >= target_mastery:
        return SkillRoute(
            target_skill=target_skill,
            target_mastery=target_mastery,
            found=True,
            already_achieved=True,
            target_level=initial_state.level,
            steps=(),
            new_non_target_slots=0,
            junk_penalty=0,
            max_depth_searched=max_depth,
            secondary_skill=secondary_skill,
            secondary_levels_gained=0,
        )

    # Layer-by-layer BFS (each layer = +1 hero level).
    # Deduplicate identical states within the same layer keeping the cleanest path score.
    # Node tuple: (neg_sec_gain, new_other_slots, junk_penalty, basic_hit_level, steps)
    frontier: Dict[SimHeroState, Tuple[int, int, int, int, Tuple[RouteStep, ...]]] = {
        initial_state: (0, 0, 0, initial_state.level if cur_lvl >= 1 else 9999, ())
    }

    for _depth in range(1, max_depth + 1):
        solutions: List[Tuple[int, int, int, int, Tuple[RouteStep, ...]]] = []
        next_frontier: Dict[SimHeroState, Tuple[int, int, int, int, Tuple[RouteStep, ...]]] = {}

        for st, (neg_sec, new_slots, junk_pen, basic_lvl, path) in frontier.items():
            offer = predict_level_up(st, class_weights, banned_skills)

            branches = []
            if offer.left_skill >= 0 and offer.after_left is not None:
                branches.append((
                    "L",
                    offer.left_skill,
                    offer.left_new_level,
                    offer.right_skill,
                    offer.right_new_level,
                    offer.after_left,
                ))
            if offer.right_skill >= 0 and offer.after_right is not None:
                branches.append((
                    "R",
                    offer.right_skill,
                    offer.right_new_level,
                    offer.left_skill,
                    offer.left_new_level,
                    offer.after_right,
                ))

            for slot, sk, new_sk_lvl, alt_sk, alt_lvl, next_st in branches:
                if sk in effective_avoid:
                    continue
                is_hit = (sk == target_skill and new_sk_lvl >= target_mastery)
                is_sec = (secondary_skill is not None and sk == secondary_skill)
                step = RouteStep(
                    level=offer.next_level,
                    chosen_slot=slot,
                    chosen_skill=sk,
                    chosen_new_level=new_sk_lvl,
                    alt_skill=alt_sk,
                    alt_new_level=alt_lvl,
                    is_target_hit=is_hit,
                    is_secondary_hit=is_sec,
                )
                added_slot = (
                    1
                    if (new_sk_lvl == 1 and sk != target_skill and sk != secondary_skill)
                    else 0
                )
                added_pen = SKILL_JUNK_PENALTY.get(sk, 6) if added_slot else 0
                n_neg_sec = neg_sec - (1 if is_sec else 0)
                n_slots = new_slots + added_slot
                n_pen = junk_pen + added_pen
                n_basic = (
                    min(basic_lvl, offer.next_level)
                    if (sk == target_skill and new_sk_lvl >= 1)
                    else basic_lvl
                )
                new_path = path + (step,)

                if is_hit:
                    solutions.append((n_neg_sec, n_slots, n_pen, n_basic, new_path))
                else:
                    prev = next_frontier.get(next_st)
                    score = (n_neg_sec, n_slots, n_pen, n_basic)
                    if prev is None or score < (prev[0], prev[1], prev[2], prev[3]):
                        next_frontier[next_st] = (n_neg_sec, n_slots, n_pen, n_basic, new_path)

        if solutions:
            solutions.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
            best_neg_sec, best_slots, best_pen, _, best_path = solutions[0]
            return SkillRoute(
                target_skill=target_skill,
                target_mastery=target_mastery,
                found=True,
                already_achieved=False,
                target_level=best_path[-1].level,
                steps=best_path,
                new_non_target_slots=best_slots,
                junk_penalty=best_pen,
                max_depth_searched=max_depth,
                secondary_skill=secondary_skill,
                secondary_levels_gained=-best_neg_sec,
            )

        frontier = next_frontier
        if not frontier:
            break

    return SkillRoute(
        target_skill=target_skill,
        target_mastery=target_mastery,
        found=False,
        already_achieved=False,
        target_level=None,
        steps=(),
        new_non_target_slots=0,
        junk_penalty=0,
        max_depth_searched=max_depth,
        secondary_skill=secondary_skill,
        secondary_levels_gained=0,
    )


def find_joint_route(
    initial_state: SimHeroState,
    target_skill: int,
    secondary_skill: int,
    class_weights: Sequence[int],
    banned_skills: Sequence[int],
    max_depth: int = 10,
    avoid_skills: AbstractSet[int] = frozenset(),
) -> SkillRoute:
    """BFS for the shortest path acquiring BOTH Basic target_skill AND Basic secondary_skill,
    strictly bypassing any skill in avoid_skills."""
    effective_avoid = (
        frozenset(s for s in avoid_skills if s != target_skill and s != secondary_skill)
        if avoid_skills
        else frozenset()
    )
    has_p = initial_state.ss_levels[target_skill] >= 1
    has_s = initial_state.ss_levels[secondary_skill] >= 1
    if has_p and has_s:
        return SkillRoute(
            target_skill=target_skill,
            target_mastery=1,
            found=True,
            already_achieved=True,
            target_level=initial_state.level,
            steps=(),
            new_non_target_slots=0,
            junk_penalty=0,
            max_depth_searched=max_depth,
            secondary_skill=secondary_skill,
            secondary_levels_gained=0,
            is_joint_route=True,
        )

    # Node: (new_other_slots, junk_penalty, primary_hit_lvl, neg_sec_gain, steps)
    frontier: Dict[SimHeroState, Tuple[int, int, int, int, Tuple[RouteStep, ...]]] = {
        initial_state: (0, 0, initial_state.level if has_p else 9999, 0, ())
    }

    for _depth in range(1, max_depth + 1):
        solutions: List[Tuple[int, int, int, int, Tuple[RouteStep, ...]]] = []
        next_frontier: Dict[SimHeroState, Tuple[int, int, int, int, Tuple[RouteStep, ...]]] = {}

        for st, (new_slots, junk_pen, prim_lvl, neg_sec, path) in frontier.items():
            offer = predict_level_up(st, class_weights, banned_skills)

            branches = []
            if offer.left_skill >= 0 and offer.after_left is not None:
                branches.append((
                    "L",
                    offer.left_skill,
                    offer.left_new_level,
                    offer.right_skill,
                    offer.right_new_level,
                    offer.after_left,
                ))
            if offer.right_skill >= 0 and offer.after_right is not None:
                branches.append((
                    "R",
                    offer.right_skill,
                    offer.right_new_level,
                    offer.left_skill,
                    offer.left_new_level,
                    offer.after_right,
                ))

            for slot, sk, new_sk_lvl, alt_sk, alt_lvl, next_st in branches:
                if sk in effective_avoid:
                    continue
                both_now = (
                    next_st.ss_levels[target_skill] >= 1
                    and next_st.ss_levels[secondary_skill] >= 1
                )
                is_prim_hit = (sk == target_skill and new_sk_lvl == 1)
                is_sec_hit = (sk == secondary_skill)
                step = RouteStep(
                    level=offer.next_level,
                    chosen_slot=slot,
                    chosen_skill=sk,
                    chosen_new_level=new_sk_lvl,
                    alt_skill=alt_sk,
                    alt_new_level=alt_lvl,
                    is_target_hit=both_now or is_prim_hit,
                    is_secondary_hit=is_sec_hit,
                )
                added_slot = (
                    1
                    if (new_sk_lvl == 1 and sk != target_skill and sk != secondary_skill)
                    else 0
                )
                added_pen = SKILL_JUNK_PENALTY.get(sk, 6) if added_slot else 0
                n_slots = new_slots + added_slot
                n_pen = junk_pen + added_pen
                n_prim = min(prim_lvl, offer.next_level) if is_prim_hit else prim_lvl
                n_neg_sec = neg_sec - (1 if is_sec_hit else 0)
                new_path = path + (step,)

                if both_now:
                    solutions.append((n_slots, n_pen, n_prim, n_neg_sec, new_path))
                else:
                    prev = next_frontier.get(next_st)
                    score = (n_slots, n_pen, n_prim, n_neg_sec)
                    if prev is None or score < (prev[0], prev[1], prev[2], prev[3]):
                        next_frontier[next_st] = (n_slots, n_pen, n_prim, n_neg_sec, new_path)

        if solutions:
            solutions.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
            best_slots, best_pen, _, best_neg_sec, best_path = solutions[0]
            return SkillRoute(
                target_skill=target_skill,
                target_mastery=1,
                found=True,
                already_achieved=False,
                target_level=best_path[-1].level,
                steps=best_path,
                new_non_target_slots=best_slots,
                junk_penalty=best_pen,
                max_depth_searched=max_depth,
                secondary_skill=secondary_skill,
                secondary_levels_gained=-best_neg_sec,
                is_joint_route=True,
            )

        frontier = next_frontier
        if not frontier:
            break

    return SkillRoute(
        target_skill=target_skill,
        target_mastery=1,
        found=False,
        already_achieved=False,
        target_level=None,
        steps=(),
        new_non_target_slots=0,
        junk_penalty=0,
        max_depth_searched=max_depth,
        secondary_skill=secondary_skill,
        secondary_levels_gained=0,
        is_joint_route=True,
    )


def _route_sort_key(route: SkillRoute) -> Tuple[int, int, int, int, int]:
    if not route.found or route.target_level is None:
        return (999999, 999999, 999999, 999999, 999999)
    basic_lvl = 999999
    for st in route.steps:
        if st.chosen_skill == route.target_skill and st.chosen_new_level >= 1:
            basic_lvl = st.level
            break
    return (
        route.target_level,
        -route.secondary_levels_gained,
        route.new_non_target_slots,
        route.junk_penalty,
        basic_lvl,
    )


def _evaluate_pending_branch(
    state: SimHeroState,
    slot: str,
    chosen_skill: int,
    chosen_new_level: int,
    alt_skill: int,
    alt_new_level: int,
    target_skill: int,
    target_mastery: int,
    class_weights: Sequence[int],
    banned_skills: Sequence[int],
    max_depth: int,
    secondary_skill: Optional[int] = None,
    avoid_skills: AbstractSet[int] = frozenset(),
) -> SkillRoute:
    if secondary_skill == target_skill:
        secondary_skill = None

    if state.ss_levels[target_skill] >= target_mastery:
        return SkillRoute(
            target_skill=target_skill,
            target_mastery=target_mastery,
            found=True,
            already_achieved=True,
            target_level=state.level,
            steps=(),
            new_non_target_slots=0,
            junk_penalty=0,
            max_depth_searched=max_depth,
            secondary_skill=secondary_skill,
        )

    is_hit = chosen_skill == target_skill and chosen_new_level >= target_mastery
    is_sec = secondary_skill is not None and chosen_skill == secondary_skill
    first_step = RouteStep(
        level=state.level,
        chosen_slot=slot,
        chosen_skill=chosen_skill,
        chosen_new_level=chosen_new_level,
        alt_skill=alt_skill,
        alt_new_level=alt_new_level,
        is_target_hit=is_hit,
        is_current_choice=True,
        is_secondary_hit=is_sec,
    )
    added_slot = (
        1
        if (chosen_new_level == 1 and chosen_skill != target_skill and chosen_skill != secondary_skill)
        else 0
    )
    added_pen = SKILL_JUNK_PENALTY.get(chosen_skill, 6) if added_slot else 0
    sec_gain = 1 if is_sec else 0

    if is_hit:
        return SkillRoute(
            target_skill=target_skill,
            target_mastery=target_mastery,
            found=True,
            already_achieved=False,
            target_level=state.level,
            steps=(first_step,),
            new_non_target_slots=0,
            junk_penalty=0,
            max_depth_searched=max_depth,
            secondary_skill=secondary_skill,
            secondary_levels_gained=sec_gain,
        )

    # Apply the chosen skill at the current level (wisdom_gain / magic_school_gain are
    # already updated by HoMM3 before showing the Level-Up dialog).
    post_state = _apply_choice(
        state,
        next_level=state.level,
        chosen_skill=chosen_skill,
        new_wisdom_gain=state.wisdom_gain,
        new_magic_gain=state.magic_school_gain,
    )
    tail = find_optimal_route(
        post_state,
        target_skill=target_skill,
        target_mastery=target_mastery,
        class_weights=class_weights,
        banned_skills=banned_skills,
        max_depth=max(1, max_depth),
        secondary_skill=secondary_skill,
        avoid_skills=avoid_skills,
    )
    if not tail.found:
        return SkillRoute(
            target_skill=target_skill,
            target_mastery=target_mastery,
            found=False,
            already_achieved=False,
            target_level=None,
            steps=(),
            new_non_target_slots=0,
            junk_penalty=0,
            max_depth_searched=max_depth,
            secondary_skill=secondary_skill,
        )

    return SkillRoute(
        target_skill=target_skill,
        target_mastery=target_mastery,
        found=True,
        already_achieved=False,
        target_level=tail.target_level,
        steps=(first_step,) + tail.steps,
        new_non_target_slots=added_slot + tail.new_non_target_slots,
        junk_penalty=added_pen + tail.junk_penalty,
        max_depth_searched=max_depth,
        secondary_skill=secondary_skill,
        secondary_levels_gained=sec_gain + tail.secondary_levels_gained,
    )


def _evaluate_pending_joint_branch(
    state: SimHeroState,
    slot: str,
    chosen_skill: int,
    chosen_new_level: int,
    alt_skill: int,
    alt_new_level: int,
    target_skill: int,
    secondary_skill: int,
    class_weights: Sequence[int],
    banned_skills: Sequence[int],
    max_depth: int,
    avoid_skills: AbstractSet[int] = frozenset(),
) -> SkillRoute:
    if state.ss_levels[target_skill] >= 1 and state.ss_levels[secondary_skill] >= 1:
        return SkillRoute(
            target_skill=target_skill,
            target_mastery=1,
            found=True,
            already_achieved=True,
            target_level=state.level,
            steps=(),
            new_non_target_slots=0,
            junk_penalty=0,
            max_depth_searched=max_depth,
            secondary_skill=secondary_skill,
            is_joint_route=True,
        )

    post_state = _apply_choice(
        state,
        next_level=state.level,
        chosen_skill=chosen_skill,
        new_wisdom_gain=state.wisdom_gain,
        new_magic_gain=state.magic_school_gain,
    )
    both_now = (
        post_state.ss_levels[target_skill] >= 1
        and post_state.ss_levels[secondary_skill] >= 1
    )
    is_prim_hit = chosen_skill == target_skill and chosen_new_level == 1
    is_sec = chosen_skill == secondary_skill
    first_step = RouteStep(
        level=state.level,
        chosen_slot=slot,
        chosen_skill=chosen_skill,
        chosen_new_level=chosen_new_level,
        alt_skill=alt_skill,
        alt_new_level=alt_new_level,
        is_target_hit=both_now or is_prim_hit,
        is_current_choice=True,
        is_secondary_hit=is_sec,
    )
    added_slot = (
        1
        if (chosen_new_level == 1 and chosen_skill != target_skill and chosen_skill != secondary_skill)
        else 0
    )
    added_pen = SKILL_JUNK_PENALTY.get(chosen_skill, 6) if added_slot else 0
    sec_gain = 1 if is_sec else 0

    if both_now:
        return SkillRoute(
            target_skill=target_skill,
            target_mastery=1,
            found=True,
            already_achieved=False,
            target_level=state.level,
            steps=(first_step,),
            new_non_target_slots=added_slot,
            junk_penalty=added_pen,
            max_depth_searched=max_depth,
            secondary_skill=secondary_skill,
            secondary_levels_gained=sec_gain,
            is_joint_route=True,
        )

    tail = find_joint_route(
        post_state,
        target_skill=target_skill,
        secondary_skill=secondary_skill,
        class_weights=class_weights,
        banned_skills=banned_skills,
        max_depth=max(1, max_depth),
        avoid_skills=avoid_skills,
    )
    if not tail.found:
        return SkillRoute(
            target_skill=target_skill,
            target_mastery=1,
            found=False,
            already_achieved=False,
            target_level=None,
            steps=(),
            new_non_target_slots=0,
            junk_penalty=0,
            max_depth_searched=max_depth,
            secondary_skill=secondary_skill,
            is_joint_route=True,
        )

    return SkillRoute(
        target_skill=target_skill,
        target_mastery=1,
        found=True,
        already_achieved=False,
        target_level=tail.target_level,
        steps=(first_step,) + tail.steps,
        new_non_target_slots=added_slot + tail.new_non_target_slots,
        junk_penalty=added_pen + tail.junk_penalty,
        max_depth_searched=max_depth,
        secondary_skill=secondary_skill,
        secondary_levels_gained=sec_gain + tail.secondary_levels_gained,
        is_joint_route=True,
    )


def analyze_pending_level_up(
    state: SimHeroState,
    left_skill: int,
    left_new_level: int,
    right_skill: int,
    right_new_level: int,
    target_skill: int,
    class_weights: Sequence[int],
    banned_skills: Sequence[int],
    max_depth: int = 10,
    secondary_skill: Optional[int] = None,
    avoid_skills: AbstractSet[int] = frozenset(),
) -> PendingLevelUpAnalysis:
    """Evaluate Left vs Right choices while the in-game Level-Up dialog is open."""
    if secondary_skill == target_skill:
        secondary_skill = None
    effective_avoid = (
        frozenset(s for s in avoid_skills if s != target_skill and s != secondary_skill)
        if avoid_skills
        else frozenset()
    )
    left_is_avoided = left_skill >= 0 and left_skill in effective_avoid
    right_is_avoided = right_skill >= 0 and right_skill in effective_avoid

    left_basic = (
        _evaluate_pending_branch(
            state, "L", left_skill, left_new_level, right_skill, right_new_level,
            target_skill, 1, class_weights, banned_skills, max_depth, secondary_skill, effective_avoid,
        )
        if left_skill >= 0
        else None
    )
    right_basic = (
        _evaluate_pending_branch(
            state, "R", right_skill, right_new_level, left_skill, left_new_level,
            target_skill, 1, class_weights, banned_skills, max_depth, secondary_skill, effective_avoid,
        )
        if right_skill >= 0
        else None
    )
    left_expert = (
        _evaluate_pending_branch(
            state, "L", left_skill, left_new_level, right_skill, right_new_level,
            target_skill, 3, class_weights, banned_skills, max_depth, secondary_skill, effective_avoid,
        )
        if left_skill >= 0
        else None
    )
    right_expert = (
        _evaluate_pending_branch(
            state, "R", right_skill, right_new_level, left_skill, left_new_level,
            target_skill, 3, class_weights, banned_skills, max_depth, secondary_skill, effective_avoid,
        )
        if right_skill >= 0
        else None
    )

    def _pick_best(
        r_l: Optional[SkillRoute], r_r: Optional[SkillRoute], mastery: int, is_joint: bool = False
    ) -> Tuple[SkillRoute, Optional[str]]:
        empty = SkillRoute(
            target_skill=target_skill,
            target_mastery=mastery,
            found=False,
            already_achieved=False,
            target_level=None,
            steps=(),
            new_non_target_slots=0,
            junk_penalty=0,
            max_depth_searched=max_depth,
            secondary_skill=secondary_skill,
            is_joint_route=is_joint,
        )
        if r_l is not None and r_l.already_achieved:
            return r_l, None
        if r_r is not None and r_r.already_achieved:
            return r_r, None

        # Respect avoid_skills strictly when at least one offered slot is allowed.
        # If BOTH slots are avoided, fall back to choosing the lesser evil.
        both_avoided = (
            (left_skill < 0 or left_is_avoided) and (right_skill < 0 or right_is_avoided)
        )
        cand_l = r_l if (r_l is not None and (both_avoided or not left_is_avoided)) else None
        cand_r = r_r if (r_r is not None and (both_avoided or not right_is_avoided)) else None

        if cand_l is not None and cand_r is not None:
            if not cand_l.found and not cand_r.found:
                return empty, None
            if _route_sort_key(cand_l) <= _route_sort_key(cand_r):
                return cand_l, "L" if cand_l.found else None
            return cand_r, "R" if cand_r.found else None
        if cand_l is not None:
            return (cand_l, "L") if cand_l.found else (empty, None)
        if cand_r is not None:
            return (cand_r, "R") if cand_r.found else (empty, None)
        return empty, None

    best_basic, rec_basic = _pick_best(left_basic, right_basic, 1)
    best_expert, rec_expert = _pick_best(left_expert, right_expert, 3)

    left_joint: Optional[SkillRoute] = None
    right_joint: Optional[SkillRoute] = None
    best_joint: Optional[SkillRoute] = None
    rec_joint: Optional[str] = None
    if secondary_skill is not None:
        left_joint = (
            _evaluate_pending_joint_branch(
                state, "L", left_skill, left_new_level, right_skill, right_new_level,
                target_skill, secondary_skill, class_weights, banned_skills, max_depth, effective_avoid,
            )
            if left_skill >= 0
            else None
        )
        right_joint = (
            _evaluate_pending_joint_branch(
                state, "R", right_skill, right_new_level, left_skill, left_new_level,
                target_skill, secondary_skill, class_weights, banned_skills, max_depth, effective_avoid,
            )
            if right_skill >= 0
            else None
        )
        best_joint, rec_joint = _pick_best(left_joint, right_joint, 1, is_joint=True)

    return PendingLevelUpAnalysis(
        level=state.level,
        left_skill=left_skill,
        left_new_level=left_new_level,
        right_skill=right_skill,
        right_new_level=right_new_level,
        left_basic=left_basic,
        right_basic=right_basic,
        left_expert=left_expert,
        right_expert=right_expert,
        best_basic=best_basic,
        best_expert=best_expert,
        recommended_slot_basic=rec_basic,
        recommended_slot_expert=rec_expert,
        left_joint=left_joint,
        right_joint=right_joint,
        best_joint=best_joint,
        recommended_slot_joint=rec_joint,
        left_is_avoided=left_is_avoided,
        right_is_avoided=right_is_avoided,
    )


def analyze_what_if(
    initial_state: SimHeroState,
    target_skill: int,
    class_weights: Sequence[int],
    banned_skills: Sequence[int],
    max_depth: int = 10,
    avoid_skills: AbstractSet[int] = frozenset(),
) -> List[WhatIfOption]:
    """Bonus 'What If' analysis: simulate learning +1 external skill (Witch Hut / University)
    and find which external skills unlock Basic target_skill earliest (respecting avoid_skills)."""
    if initial_state.ss_levels[target_skill] >= 1:
        return []
    if initial_state.ss_count >= MAX_SKILL_SLOTS:
        return []

    effective_avoid = frozenset(s for s in avoid_skills if s != target_skill)
    options: List[WhatIfOption] = []
    num_skills = len(class_weights)
    for ext_skill in range(num_skills):
        if ext_skill == target_skill:
            continue
        if ext_skill in effective_avoid:
            continue
        if initial_state.ss_levels[ext_skill] > 0:
            continue
        if banned_skills[ext_skill] != 0:
            continue
        hyp_state = initial_state.with_external_skill(ext_skill)
        route = find_optimal_route(
            hyp_state,
            target_skill=target_skill,
            target_mastery=1,
            class_weights=class_weights,
            banned_skills=banned_skills,
            max_depth=max_depth,
            avoid_skills=effective_avoid,
        )
        if route.found and route.target_level is not None:
            options.append(WhatIfOption(external_skill=ext_skill, route=route))

    options.sort(
        key=lambda o: (
            o.route.target_level if o.route.target_level is not None else 9999,
            o.route.new_non_target_slots,
            SKILL_JUNK_PENALTY.get(o.external_skill, 6),
            o.external_skill,
        )
    )
    return options


def format_skill_name(skill_id: int, skill_names: Sequence[str]) -> str:
    if skill_id < 0 or skill_id >= len(skill_names):
        return "—"
    return skill_names[skill_id]


@dataclass
class HeroGoalConfig:
    """Per-hero goal configuration remembered independently during the session."""

    primary_skill: int = EARTH_MAGIC_SKILL_ID
    secondary_skill: Optional[int] = None
    promote_threshold: int = 1        # 1 = Basic, 3 = Expert
    route_mode: str = "basic"         # "basic", "expert", or "joint"
    avoid_skills: FrozenSet[int] = frozenset()
    last_primary_level: Optional[int] = None
    promotion_notice: Optional[str] = None


# Convenient default avoid presets (editable per hero in GUI)
PRESET_AVOID_MAGE: FrozenSet[int] = frozenset({
    1,   # Archery
    5,   # Navigation
    10,  # Ballistics
    11,  # Eagle Eye
    19,  # Tactics
    20,  # Artillery
    21,  # Learning
    27,  # First Aid
})

PRESET_AVOID_MIGHT: FrozenSet[int] = frozenset({
    5,   # Navigation
    8,   # Mysticism
    11,  # Eagle Eye
    18,  # Scholar
    21,  # Learning
    25,  # Sorcery
    27,  # First Aid
})


def should_promote_secondary(
    prev_primary_level: Optional[int],
    cur_primary_level: int,
    secondary_skill: Optional[int],
    promote_threshold: int = 1,
) -> bool:
    """Return True when the hero just crossed promote_threshold (1=Basic, 3=Expert)
    on the primary skill and a secondary target is waiting to take over."""
    if secondary_skill is None or prev_primary_level is None:
        return False
    return prev_primary_level < promote_threshold <= cur_primary_level


def update_hero_goal_config(
    cfg: HeroGoalConfig,
    ss_levels: Sequence[int],
    skill_names: Sequence[str],
) -> bool:
    """Update a single hero's goal state against its current secondary skills.

    Returns True if secondary_skill was promoted to primary_skill for this hero.
    """
    if not (0 <= cfg.primary_skill < len(ss_levels)):
        return False
    cur_lvl = ss_levels[cfg.primary_skill]
    promoted = False
    if should_promote_secondary(
        cfg.last_primary_level,
        cur_lvl,
        cfg.secondary_skill,
        cfg.promote_threshold,
    ):
        old_nm = format_skill_name(cfg.primary_skill, skill_names)
        new_id = cfg.secondary_skill
        assert new_id is not None
        new_nm = format_skill_name(new_id, skill_names)
        cfg.primary_skill = new_id
        cfg.secondary_skill = None
        if cfg.route_mode == "joint":
            cfg.route_mode = "expert" if (new_id < len(ss_levels) and ss_levels[new_id] >= 1) else "basic"
        cfg.promotion_notice = (
            f"↪ «{old_nm}» получена → «{new_nm}» стала главной целью (вторичная очищена)."
        )
        cfg.last_primary_level = ss_levels[new_id] if new_id < len(ss_levels) else 0
        promoted = True
    else:
        cfg.last_primary_level = cur_lvl
    return promoted


def format_route_lines(route: SkillRoute, skill_names: Sequence[str]) -> List[str]:
    """Format a SkillRoute into clear Russian step-by-step instructions."""
    target_nm = format_skill_name(route.target_skill, skill_names)
    sec_nm = (
        format_skill_name(route.secondary_skill, skill_names)
        if route.secondary_skill is not None
        else ""
    )
    mastery_word = MASTERY_FULL_RU.get(route.target_mastery, "")
    if route.already_achieved:
        if route.is_joint_route and sec_nm:
            return [f"Оба навыка («{target_nm}» и «{sec_nm}») уже получены на Ур. {route.target_level}!"]
        return [f"Навык «{target_nm}» ({mastery_word}) уже получен на Ур. {route.target_level}!"]
    if not route.found:
        if route.is_joint_route and sec_nm:
            return [
                f"Связка «{target_nm}» + «{sec_nm}» не собирается за ближайшие {route.max_depth_searched} уровней."
            ]
        return [
            f"Навык «{target_nm}» ({mastery_word}) не выпадает за ближайшие {route.max_depth_searched} уровней."
        ]

    lines: List[str] = []
    for step in route.steps:
        slot_ru = "Левый" if step.chosen_slot == "L" else "Правый"
        sk_nm = format_skill_name(step.chosen_skill, skill_names)
        sk_m = MASTERY_SHORT_RU.get(step.chosen_new_level, "")
        alt_nm = format_skill_name(step.alt_skill, skill_names)
        alt_m = MASTERY_SHORT_RU.get(step.alt_new_level, "")
        sec_tag = " [ВТОР. ЦЕЛЬ]" if step.is_secondary_hit else ""
        alt_part = f" (альтернатива: {alt_nm} ({alt_m}))" if step.alt_skill >= 0 else ""

        if step.is_current_choice:
            if step.is_target_hit:
                slot_case = "ЛЕВЫЙ СЛОТ" if step.chosen_slot == "L" else "ПРАВЫЙ СЛОТ"
                lines.append(
                    f"► Ур. {step.level} (СЕЙЧАС): БЕРИ [{slot_case}] — {sk_nm.upper()} ({sk_m})!{alt_part}"
                )
            else:
                lines.append(
                    f"► Ур. {step.level} (СЕЙЧАС): выбери [{slot_ru}] — {sk_nm} ({sk_m}){sec_tag}{alt_part}"
                )
        elif step.is_target_hit:
            slot_case = "Левый слот" if step.chosen_slot == "L" else "Правый слот"
            lines.append(
                f"Ур. {step.level}: ВЫПАДЕТ {sk_nm.upper()} ({sk_m}){sec_tag} [{slot_case}]!"
                + (f"  (альтернатива: {alt_nm} ({alt_m}))" if step.alt_skill >= 0 else "")
            )
        else:
            lines.append(
                f"Ур. {step.level}: выбери [{slot_ru}] — {sk_nm} ({sk_m}){sec_tag}{alt_part}"
            )
    return lines
