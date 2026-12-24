"""Compact always-on-top Tkinter GUI advisor for HoMM3: HotA secondary skills."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Dict, List, Optional, Tuple

from hota_memory import (
    FALLBACK_SKILL_NAMES_RU,
    PLAYER_COLORS_RU,
    ActiveLevelUp,
    GameSnapshot,
    HeroSnapshot,
    HotAMemoryError,
    HotAMemoryReader,
)
from skill_engine import (
    EARTH_MAGIC_SKILL_ID,
    MASTERY_FULL_RU,
    MASTERY_SHORT_RU,
    PRESET_AVOID_MAGE,
    PRESET_AVOID_MIGHT,
    HeroGoalConfig,
    PendingLevelUpAnalysis,
    SimHeroState,
    SkillRoute,
    WhatIfOption,
    analyze_pending_level_up,
    analyze_what_if,
    find_joint_route,
    find_optimal_route,
    format_route_lines,
    format_skill_name,
    predict_level_up,
    update_hero_goal_config,
)

# Dark HoMM3-inspired compact palette
BG_MAIN = "#161922"
BG_CARD = "#1E2230"
BG_INPUT = "#262B3D"
BG_NEXT_NORMAL = "#1B2638"
BORDER_NEXT_NORMAL = "#36517A"
BG_NEXT_LVLUP = "#2D2312"
BORDER_NEXT_LVLUP = "#E5B85C"
FG_TEXT = "#E6E9F2"
FG_MUTED = "#98A2B8"
ACCENT_GOLD = "#E5B85C"
ACCENT_GREEN = "#5AD88A"
ACCENT_CYAN = "#68C4F8"
ACCENT_RED = "#F06B6B"
BORDER_CLR = "#2E354A"

AUTO_REFRESH_MS = 350
WHAT_IF_AUTO_THRESHOLD_LEVELS = 6
SECONDARY_NONE_LABEL = "— Нет —"
PROMOTE_MODE_MAP: Dict[str, int] = {
    "Баз.": 1,
    "Эксп.": 3,
}
PROMOTE_THRESHOLD_TO_LABEL: Dict[int, str] = {1: "Баз.", 3: "Эксп."}
ROUTE_MODE_TITLES: Dict[str, str] = {
    "basic": "До Баз.",
    "expert": "До Эксп.",
    "joint": "Осн.+Втор.",
}


def hero_to_sim_state(hero: HeroSnapshot) -> SimHeroState:
    return SimHeroState(
        level=hero.level,
        seed_n=hero.seed_n,
        hero_class=hero.hero_class,
        wisdom_gain=hero.wisdom_gain,
        magic_school_gain=hero.magic_school_gain,
        ss_levels=hero.ss_levels,
        ss_count=hero.ss_count,
    )


class HotAAdvisorApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("HotA Skill Advisor (Read-Only)")
        self.root.configure(bg=BG_MAIN)

        # Dock compactly near top-right of screen
        win_w, win_h = 500, 740
        scr_w = self.root.winfo_screenwidth()
        x_pos = max(20, scr_w - win_w - 16)
        self.root.geometry(f"{win_w}x{win_h}+{x_pos}+30")
        self.root.minsize(430, 560)

        self.reader = HotAMemoryReader()
        self.snapshot: Optional[GameSnapshot] = None
        self.last_sig: Optional[tuple] = None

        self.topmost_var = tk.BooleanVar(value=True)
        self.autorefresh_var = tk.BooleanVar(value=True)
        self.follow_active_var = tk.BooleanVar(value=True)
        self.show_allies_var = tk.BooleanVar(value=False)
        self.depth_var = tk.IntVar(value=10)
        self.show_what_if = False

        self.selected_hero_id: Optional[int] = None
        self.promote_mode_var = tk.StringVar(value="Баз.")
        self._hero_dropdown_map: Dict[str, int] = {}
        self._skill_dropdown_map: Dict[str, int] = {}
        self._secondary_dropdown_map: Dict[str, Optional[int]] = {}
        # Independent per-hero goal configs persisted across the session, keyed by (hero_id, seed_n)
        self._hero_configs: Dict[Tuple[int, int], HeroGoalConfig] = {}
        self._default_config = HeroGoalConfig()
        self._mode_buttons: Dict[str, tk.Button] = {}

        self._setup_styles()
        self._build_ui()
        self._apply_topmost()

        self.root.bind("<F5>", lambda _e: self.refresh_now(force=True))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.refresh_now(force=True)
        self._schedule_poll()

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Dark.TFrame", background=BG_MAIN)
        style.configure("Card.TFrame", background=BG_CARD)
        style.configure(
            "Dark.TLabel", background=BG_MAIN, foreground=FG_TEXT, font=("Segoe UI", 9)
        )
        style.configure(
            "Card.TLabel", background=BG_CARD, foreground=FG_TEXT, font=("Segoe UI", 9)
        )
        style.configure(
            "Muted.TLabel", background=BG_CARD, foreground=FG_MUTED, font=("Segoe UI", 8)
        )
        style.configure(
            "Title.TLabel",
            background=BG_CARD,
            foreground=ACCENT_GOLD,
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "Dark.TCheckbutton",
            background=BG_MAIN,
            foreground=FG_TEXT,
            font=("Segoe UI", 8),
        )
        style.map("Dark.TCheckbutton", background=[("active", BG_MAIN)])
        style.configure(
            "Accent.TButton",
            background="#2E4A7D",
            foreground="#FFFFFF",
            font=("Segoe UI", 9, "bold"),
            padding=(8, 3),
        )
        style.map("Accent.TButton", background=[("active", "#3B5E9C")])
        style.configure(
            "Subtle.TButton",
            background=BG_INPUT,
            foreground=FG_TEXT,
            font=("Segoe UI", 8),
            padding=(6, 2),
        )
        style.map("Subtle.TButton", background=[("active", "#343C54")])
        style.configure(
            "Dark.TCombobox",
            fieldbackground=BG_INPUT,
            background=BG_INPUT,
            foreground=FG_TEXT,
            arrowcolor=ACCENT_GOLD,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", BG_INPUT)],
            foreground=[("readonly", FG_TEXT)],
        )

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, style="Dark.TFrame", padding=8)
        outer.pack(fill=tk.BOTH, expand=True)

        # --- Top status & actions bar ---
        top_bar = ttk.Frame(outer, style="Dark.TFrame")
        top_bar.pack(fill=tk.X, pady=(0, 6))

        self.status_lbl = tk.Label(
            top_bar,
            text="Поиск процесса h3hota HD.exe...",
            bg=BG_MAIN,
            fg=ACCENT_GOLD,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.status_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        ttk.Button(
            top_bar,
            text="Обновить (F5)",
            style="Accent.TButton",
            command=lambda: self.refresh_now(force=True),
        ).pack(side=tk.RIGHT)

        # --- Options row ---
        opts_bar = ttk.Frame(outer, style="Dark.TFrame")
        opts_bar.pack(fill=tk.X, pady=(0, 6))

        ttk.Checkbutton(
            opts_bar,
            text="Поверх окон",
            variable=self.topmost_var,
            style="Dark.TCheckbutton",
            command=self._apply_topmost,
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Checkbutton(
            opts_bar,
            text="Автообновление",
            variable=self.autorefresh_var,
            style="Dark.TCheckbutton",
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Checkbutton(
            opts_bar,
            text="За активным",
            variable=self.follow_active_var,
            style="Dark.TCheckbutton",
            command=lambda: self.refresh_now(force=True),
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Checkbutton(
            opts_bar,
            text="Союзники",
            variable=self.show_allies_var,
            style="Dark.TCheckbutton",
            command=lambda: self.refresh_now(force=True),
        ).pack(side=tk.LEFT)

        # --- Selectors card (Hero, Target skill, Depth) ---
        sel_card = tk.Frame(outer, bg=BG_CARD, highlightbackground=BORDER_CLR, highlightthickness=1)
        sel_card.pack(fill=tk.X, pady=(0, 6))
        sel_in = tk.Frame(sel_card, bg=BG_CARD, padx=8, pady=6)
        sel_in.pack(fill=tk.X)

        row1 = tk.Frame(sel_in, bg=BG_CARD)
        row1.pack(fill=tk.X, pady=(0, 4))
        tk.Label(row1, text="Герой:", bg=BG_CARD, fg=FG_MUTED, font=("Segoe UI", 9), width=11, anchor="w").pack(side=tk.LEFT)
        self.hero_combo = ttk.Combobox(row1, state="readonly", style="Dark.TCombobox")
        self.hero_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.hero_combo.bind("<<ComboboxSelected>>", self._on_hero_selected)

        row2 = tk.Frame(sel_in, bg=BG_CARD)
        row2.pack(fill=tk.X, pady=(0, 4))
        tk.Label(row2, text="Цель (навык):", bg=BG_CARD, fg=FG_MUTED, font=("Segoe UI", 9), width=11, anchor="w").pack(side=tk.LEFT)
        self.skill_combo = ttk.Combobox(row2, state="readonly", style="Dark.TCombobox")
        self.skill_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.skill_combo.bind("<<ComboboxSelected>>", self._on_skill_selected)

        tk.Label(row2, text="Глуб.:", bg=BG_CARD, fg=FG_MUTED, font=("Segoe UI", 8)).pack(side=tk.LEFT)
        self.depth_spin = tk.Spinbox(
            row2,
            from_=4,
            to=12,
            width=3,
            textvariable=self.depth_var,
            bg=BG_INPUT,
            fg=FG_TEXT,
            insertbackground=FG_TEXT,
            relief=tk.FLAT,
            command=self._recompute_display,
        )
        self.depth_spin.pack(side=tk.LEFT)

        row3 = tk.Frame(sel_in, bg=BG_CARD)
        row3.pack(fill=tk.X, pady=(0, 4))
        tk.Label(row3, text="Втор. цель:", bg=BG_CARD, fg=FG_MUTED, font=("Segoe UI", 9), width=11, anchor="w").pack(side=tk.LEFT)
        self.secondary_combo = ttk.Combobox(row3, state="readonly", style="Dark.TCombobox")
        self.secondary_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.secondary_combo.bind("<<ComboboxSelected>>", self._on_secondary_selected)

        tk.Label(row3, text="Переход:", bg=BG_CARD, fg=FG_MUTED, font=("Segoe UI", 8)).pack(side=tk.LEFT)
        self.promote_combo = ttk.Combobox(
            row3,
            state="readonly",
            width=5,
            values=list(PROMOTE_MODE_MAP.keys()),
            textvariable=self.promote_mode_var,
            style="Dark.TCombobox",
        )
        self.promote_combo.pack(side=tk.LEFT)
        self.promote_combo.bind("<<ComboboxSelected>>", self._on_promote_mode_selected)

        row4 = tk.Frame(sel_in, bg=BG_CARD)
        row4.pack(fill=tk.X)
        tk.Label(row4, text="Исключить:", bg=BG_CARD, fg=FG_MUTED, font=("Segoe UI", 9), width=11, anchor="w").pack(side=tk.LEFT)
        self.avoid_summary_lbl = tk.Label(
            row4,
            text="нет",
            bg=BG_INPUT,
            fg=FG_MUTED,
            font=("Segoe UI", 8),
            anchor="w",
            padx=6,
            pady=2,
        )
        self.avoid_summary_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.avoid_btn = tk.Button(
            row4,
            text="Выбрать...",
            bg=BG_INPUT,
            fg=ACCENT_GOLD,
            activebackground="#343C54",
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            bd=0,
            padx=8,
            pady=2,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
            command=self._open_avoid_dialog,
        )
        self.avoid_btn.pack(side=tk.RIGHT)

        # Populate fallback skills initially
        self._populate_skill_dropdown(FALLBACK_SKILL_NAMES_RU)

        # --- Hero Info card ---
        info_card = tk.Frame(outer, bg=BG_CARD, highlightbackground=BORDER_CLR, highlightthickness=1)
        info_card.pack(fill=tk.X, pady=(0, 6))
        info_in = tk.Frame(info_card, bg=BG_CARD, padx=8, pady=6)
        info_in.pack(fill=tk.X)

        self.hero_header_lbl = tk.Label(
            info_in, text="Герой не выбран", bg=BG_CARD, fg=ACCENT_GOLD,
            font=("Segoe UI", 10, "bold"), anchor="w", justify=tk.LEFT, wraplength=465
        )
        self.hero_header_lbl.pack(fill=tk.X)

        self.hero_meta_lbl = tk.Label(
            info_in, text="Seed N: — | Таймеры: —", bg=BG_CARD, fg=FG_MUTED,
            font=("Consolas", 8), anchor="w", justify=tk.LEFT, wraplength=465
        )
        self.hero_meta_lbl.pack(fill=tk.X, pady=(2, 2))

        self.hero_skills_lbl = tk.Label(
            info_in, text="Навыки: —", bg=BG_CARD, fg=FG_TEXT,
            font=("Segoe UI", 8), anchor="w", justify=tk.LEFT, wraplength=465
        )
        self.hero_skills_lbl.pack(fill=tk.X)

        self.banned_lbl = tk.Label(
            info_in, text="Запрещённые на карте: —", bg=BG_CARD, fg=FG_MUTED,
            font=("Segoe UI", 8), anchor="w", justify=tk.LEFT, wraplength=465
        )
        self.banned_lbl.pack(fill=tk.X, pady=(2, 0))

        # --- Next Level / Live Level-Up Choice card ---
        self.next_card = tk.Frame(
            outer, bg=BG_NEXT_NORMAL, highlightbackground=BORDER_NEXT_NORMAL, highlightthickness=1
        )
        self.next_card.pack(fill=tk.X, pady=(0, 6))
        self.next_in = tk.Frame(self.next_card, bg=BG_NEXT_NORMAL, padx=8, pady=6)
        self.next_in.pack(fill=tk.X)
        self.next_offer_lbl = tk.Label(
            self.next_in,
            text="Следующий уровень: —",
            bg=BG_NEXT_NORMAL,
            fg=ACCENT_CYAN,
            font=("Consolas", 9, "bold"),
            anchor="w",
            justify=tk.LEFT,
            wraplength=465,
        )
        self.next_offer_lbl.pack(fill=tk.X)
        self.lvlup_rec_lbl = tk.Label(
            self.next_in,
            text="",
            bg=BG_NEXT_NORMAL,
            fg=ACCENT_GREEN,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
            justify=tk.LEFT,
            wraplength=465,
        )
        self.lvlup_compare_lbl = tk.Label(
            self.next_in,
            text="",
            bg=BG_NEXT_NORMAL,
            fg=FG_TEXT,
            font=("Consolas", 8),
            anchor="w",
            justify=tk.LEFT,
            wraplength=465,
        )

        # --- Route Output Card with Priority Mode Selector Buttons ---
        out_card = tk.Frame(outer, bg=BG_CARD, highlightbackground=BORDER_CLR, highlightthickness=1)
        out_card.pack(fill=tk.BOTH, expand=True)

        mode_bar = tk.Frame(out_card, bg=BG_CARD, padx=6, pady=6)
        mode_bar.pack(fill=tk.X)

        for mode_key, label in (
            ("basic", "До Баз."),
            ("expert", "До Эксп."),
            ("joint", "Осн.+Втор."),
        ):
            btn = tk.Button(
                mode_bar,
                text=label,
                bg=BG_INPUT,
                fg=FG_TEXT,
                activebackground="#3B5E9C",
                activeforeground="#FFFFFF",
                relief=tk.FLAT,
                bd=0,
                padx=8,
                pady=4,
                font=("Segoe UI", 8, "bold"),
                cursor="hand2",
                command=lambda m=mode_key: self._on_route_mode_selected(m),
            )
            btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
            self._mode_buttons[mode_key] = btn

        self.what_if_btn = tk.Button(
            mode_bar,
            text="Что если",
            bg=BG_INPUT,
            fg=ACCENT_CYAN,
            activebackground="#2E4A7D",
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            bd=0,
            padx=8,
            pady=4,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
            command=self._toggle_what_if,
        )
        self.what_if_btn.pack(side=tk.RIGHT)

        txt_wrap = tk.Frame(out_card, bg=BG_CARD, padx=6)
        txt_wrap.pack(fill=tk.BOTH, expand=True, pady=(0, 6))

        self.output_text = tk.Text(
            txt_wrap,
            bg="#12151E",
            fg=FG_TEXT,
            font=("Consolas", 9),
            wrap=tk.WORD,
            relief=tk.FLAT,
            padx=8,
            pady=6,
            state=tk.DISABLED,
        )
        scroll = ttk.Scrollbar(txt_wrap, orient=tk.VERTICAL, command=self.output_text.yview)
        self.output_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.output_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Text formatting tags
        self.output_text.tag_configure("section", foreground=ACCENT_GOLD, font=("Segoe UI", 9, "bold"))
        self.output_text.tag_configure("hit", foreground=ACCENT_GREEN, font=("Consolas", 9, "bold"))
        self.output_text.tag_configure("now", foreground=ACCENT_GOLD, font=("Consolas", 9, "bold"))
        self.output_text.tag_configure("sec", foreground=ACCENT_CYAN, font=("Consolas", 9, "bold"))
        self.output_text.tag_configure("step", foreground=FG_TEXT, font=("Consolas", 9))
        self.output_text.tag_configure("muted", foreground=FG_MUTED, font=("Consolas", 8))
        self.output_text.tag_configure("warn", foreground=ACCENT_RED, font=("Consolas", 9, "bold"))
        self.output_text.tag_configure("whatif", foreground=ACCENT_CYAN, font=("Consolas", 9, "bold"))

    def _apply_topmost(self) -> None:
        try:
            self.root.wm_attributes("-topmost", bool(self.topmost_var.get()))
        except tk.TclError:
            pass

    def _get_hero_config(self, hero: Optional[HeroSnapshot]) -> HeroGoalConfig:
        """Return (or lazily initialize) the independent session goal config for hero."""
        if hero is None:
            return self._default_config
        key = (hero.hero_id, hero.seed_n)
        cfg = self._hero_configs.get(key)
        if cfg is None:
            init_primary = EARTH_MAGIC_SKILL_ID
            init_lvl = hero.ss_levels[init_primary] if init_primary < len(hero.ss_levels) else 0
            cfg = HeroGoalConfig(
                primary_skill=init_primary,
                secondary_skill=None,
                promote_threshold=1,
                route_mode="expert" if init_lvl == 1 or init_lvl == 2 else "basic",
                last_primary_level=init_lvl,
            )
            self._hero_configs[key] = cfg
        return cfg

    def _populate_skill_dropdown(self, skill_names: Tuple[str, ...]) -> None:
        self._skill_dropdown_map.clear()
        self._secondary_dropdown_map.clear()
        labels: List[str] = []
        sec_labels: List[str] = [SECONDARY_NONE_LABEL]
        self._secondary_dropdown_map[SECONDARY_NONE_LABEL] = None
        for idx, nm in enumerate(skill_names):
            lbl = f"{nm} (#{idx})"
            self._skill_dropdown_map[lbl] = idx
            self._secondary_dropdown_map[lbl] = idx
            labels.append(lbl)
            sec_labels.append(lbl)
        self.skill_combo["values"] = labels
        self.secondary_combo["values"] = sec_labels
        self._sync_controls_from_config(self._get_hero_config(self._get_current_hero()))

    def _sync_controls_from_config(self, cfg: HeroGoalConfig) -> None:
        for lbl, sid in self._skill_dropdown_map.items():
            if sid == cfg.primary_skill:
                self.skill_combo.set(lbl)
                break
        if cfg.secondary_skill is None:
            self.secondary_combo.set(SECONDARY_NONE_LABEL)
        else:
            for lbl, sid in self._secondary_dropdown_map.items():
                if sid == cfg.secondary_skill:
                    self.secondary_combo.set(lbl)
                    break
        self.promote_mode_var.set(PROMOTE_THRESHOLD_TO_LABEL.get(cfg.promote_threshold, "Баз."))
        self._update_avoid_summary(cfg)

    def _update_avoid_summary(self, cfg: HeroGoalConfig) -> None:
        skill_names = (
            self.snapshot.skill_names if self.snapshot is not None else FALLBACK_SKILL_NAMES_RU
        )
        effective = sorted(
            s for s in cfg.avoid_skills if s != cfg.primary_skill and s != cfg.secondary_skill
        )
        if not effective:
            self.avoid_summary_lbl.configure(text="нет", fg=FG_MUTED)
            self.avoid_btn.configure(text="Выбрать...")
            return
        names = [format_skill_name(s, skill_names) for s in effective]
        preview = ", ".join(names[:3])
        if len(names) > 3:
            preview += f" (+{len(names) - 3})"
        self.avoid_summary_lbl.configure(text=preview, fg=ACCENT_RED)
        self.avoid_btn.configure(text=f"Выбрать ({len(effective)})")

    def _open_avoid_dialog(self) -> None:
        hero = self._get_current_hero()
        cfg = self._get_hero_config(hero)
        skill_names = (
            self.snapshot.skill_names if self.snapshot is not None else FALLBACK_SKILL_NAMES_RU
        )
        banned = (
            self.snapshot.banned_skills
            if self.snapshot is not None
            else tuple(0 for _ in range(len(skill_names)))
        )

        dlg = tk.Toplevel(self.root)
        hero_title = f" — {hero.name}" if hero is not None else ""
        dlg.title(f"Исключить навыки{hero_title}")
        dlg.configure(bg=BG_MAIN)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        try:
            dlg.wm_attributes("-topmost", bool(self.topmost_var.get()))
        except tk.TclError:
            pass

        # Position cleanly near main window
        rx = self.root.winfo_rootx()
        ry = self.root.winfo_rooty()
        dlg.geometry(f"+{max(10, rx - 30)}+{max(10, ry + 40)}")

        wrap = tk.Frame(dlg, bg=BG_MAIN, padx=10, pady=8)
        wrap.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            wrap,
            text="Отметьте навыки, которые НЕ брать при поиске маршрута:",
            bg=BG_MAIN,
            fg=ACCENT_GOLD,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))

        # Quick presets row
        preset_bar = tk.Frame(wrap, bg=BG_MAIN)
        preset_bar.pack(fill=tk.X, pady=(0, 8))

        vars_by_id: Dict[int, tk.BooleanVar] = {}
        protected = {cfg.primary_skill}
        if cfg.secondary_skill is not None:
            protected.add(cfg.secondary_skill)

        def _apply_preset(preset_set) -> None:
            for sid, var in vars_by_id.items():
                if sid in protected:
                    var.set(False)
                else:
                    var.set(sid in preset_set)

        for p_lbl, p_set in (
            ("Для мага", PRESET_AVOID_MAGE),
            ("Для воина", PRESET_AVOID_MIGHT),
            ("Очистить", frozenset()),
        ):
            tk.Button(
                preset_bar,
                text=p_lbl,
                bg=BG_INPUT,
                fg=FG_TEXT,
                activebackground="#343C54",
                activeforeground="#FFFFFF",
                relief=tk.FLAT,
                bd=0,
                padx=8,
                pady=3,
                font=("Segoe UI", 8, "bold"),
                cursor="hand2",
                command=lambda s=p_set: _apply_preset(s),
            ).pack(side=tk.LEFT, padx=(0, 5))

        # 3-column checkbox grid for all 30 skills
        grid_card = tk.Frame(
            wrap, bg=BG_CARD, highlightbackground=BORDER_CLR, highlightthickness=1, padx=8, pady=6
        )
        grid_card.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        cols = 3
        rows_per_col = (len(skill_names) + cols - 1) // cols
        for idx, nm in enumerate(skill_names):
            col = idx // rows_per_col
            row = idx % rows_per_col
            is_prot = idx in protected
            is_map_banned = idx < len(banned) and banned[idx] != 0
            v = tk.BooleanVar(value=(idx in cfg.avoid_skills and not is_prot))
            vars_by_id[idx] = v

            suffix = ""
            fg_clr = FG_TEXT
            if idx == cfg.primary_skill:
                suffix = " [цель]"
                fg_clr = ACCENT_GREEN
            elif idx == cfg.secondary_skill:
                suffix = " [втор.]"
                fg_clr = ACCENT_CYAN
            elif is_map_banned:
                suffix = " [бан]"
                fg_clr = FG_MUTED

            cb = tk.Checkbutton(
                grid_card,
                text=f"{nm}{suffix}",
                variable=v,
                bg=BG_CARD,
                fg=fg_clr,
                selectcolor=BG_INPUT,
                activebackground=BG_CARD,
                activeforeground=FG_TEXT,
                font=("Segoe UI", 8),
                anchor="w",
                state=tk.DISABLED if is_prot else tk.NORMAL,
                disabledforeground=fg_clr,
            )
            cb.grid(row=row, column=col, sticky="w", padx=(0, 10), pady=1)

        # Action buttons row
        btn_bar = tk.Frame(wrap, bg=BG_MAIN)
        btn_bar.pack(fill=tk.X)

        def _collect() -> frozenset:
            return frozenset(sid for sid, var in vars_by_id.items() if var.get() and sid not in protected)

        def _save_current() -> None:
            cfg.avoid_skills = _collect()
            self._update_avoid_summary(cfg)
            self._recompute_display()
            dlg.destroy()

        def _save_all_heroes() -> None:
            chosen = _collect()
            cfg.avoid_skills = chosen
            if self.snapshot is not None:
                for h in self.snapshot.allied_heroes:
                    h_cfg = self._get_hero_config(h)
                    h_prot = {h_cfg.primary_skill}
                    if h_cfg.secondary_skill is not None:
                        h_prot.add(h_cfg.secondary_skill)
                    h_cfg.avoid_skills = frozenset(s for s in chosen if s not in h_prot)
            self._update_avoid_summary(cfg)
            self._recompute_display()
            dlg.destroy()

        tk.Button(
            btn_bar,
            text="Применить",
            bg="#2E4A7D",
            fg="#FFFFFF",
            activebackground="#3B5E9C",
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            bd=0,
            padx=12,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
            command=_save_current,
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            btn_bar,
            text="Ко всем героям",
            bg=BG_INPUT,
            fg=ACCENT_CYAN,
            activebackground="#343C54",
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            bd=0,
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
            command=_save_all_heroes,
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            btn_bar,
            text="Отмена",
            bg=BG_INPUT,
            fg=FG_MUTED,
            activebackground="#343C54",
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            bd=0,
            padx=10,
            pady=4,
            font=("Segoe UI", 8),
            cursor="hand2",
            command=dlg.destroy,
        ).pack(side=tk.RIGHT)

        dlg.grab_set()

    def _on_hero_selected(self, _event=None) -> None:
        lbl = self.hero_combo.get()
        hid = self._hero_dropdown_map.get(lbl)
        if hid is not None:
            self.selected_hero_id = hid
            self.show_what_if = False
            self._sync_controls_from_config(self._get_hero_config(self._get_current_hero()))
            self._recompute_display()

    def _on_skill_selected(self, _event=None) -> None:
        lbl = self.skill_combo.get()
        sid = self._skill_dropdown_map.get(lbl)
        if sid is not None:
            hero = self._get_current_hero()
            cfg = self._get_hero_config(hero)
            cfg.primary_skill = sid
            if cfg.secondary_skill == sid:
                cfg.secondary_skill = None
                if cfg.route_mode == "joint":
                    cfg.route_mode = "basic"
            cfg.promotion_notice = None
            if hero is not None and sid < len(hero.ss_levels):
                cfg.last_primary_level = hero.ss_levels[sid]
            else:
                cfg.last_primary_level = None
            self.show_what_if = False
            self._sync_controls_from_config(cfg)
            self._recompute_display()

    def _on_secondary_selected(self, _event=None) -> None:
        lbl = self.secondary_combo.get()
        sid = self._secondary_dropdown_map.get(lbl)
        hero = self._get_current_hero()
        cfg = self._get_hero_config(hero)
        if sid == cfg.primary_skill:
            cfg.secondary_skill = None
        else:
            cfg.secondary_skill = sid
        if cfg.secondary_skill is None and cfg.route_mode == "joint":
            cfg.route_mode = "basic"
        cfg.promotion_notice = None
        if hero is not None and cfg.primary_skill < len(hero.ss_levels):
            cfg.last_primary_level = hero.ss_levels[cfg.primary_skill]
        self._sync_controls_from_config(cfg)
        self._recompute_display()

    def _on_promote_mode_selected(self, _event=None) -> None:
        hero = self._get_current_hero()
        cfg = self._get_hero_config(hero)
        cfg.promote_threshold = PROMOTE_MODE_MAP.get(self.promote_mode_var.get(), 1)
        if hero is not None and cfg.primary_skill < len(hero.ss_levels):
            cfg.last_primary_level = hero.ss_levels[cfg.primary_skill]
        self._recompute_display()

    def _on_route_mode_selected(self, mode: str) -> None:
        cfg = self._get_hero_config(self._get_current_hero())
        if mode == "joint" and cfg.secondary_skill is None:
            return
        cfg.route_mode = mode
        self.show_what_if = False
        self._recompute_display()

    def _toggle_what_if(self) -> None:
        self.show_what_if = not self.show_what_if
        self._recompute_display()

    def _schedule_poll(self) -> None:
        self.root.after(AUTO_REFRESH_MS, self._poll_tick)

    def _poll_tick(self) -> None:
        if self.autorefresh_var.get():
            self.refresh_now(force=False)
        self._schedule_poll()

    def refresh_now(self, force: bool = False) -> None:
        try:
            snap = self.reader.read_snapshot()
        except HotAMemoryError as exc:
            self.status_lbl.configure(text=f"● {exc}", fg=ACCENT_RED)
            if force:
                self._set_output_lines([("warn", f"Ожидание игры: {exc}\n")])
            return
        except Exception as exc:
            self.status_lbl.configure(text=f"● Ошибка чтения: {exc}", fg=ACCENT_RED)
            return

        sig = snap.signature()
        changed = (sig != self.last_sig) or force
        self.snapshot = snap
        self.last_sig = sig

        p_color = (
            PLAYER_COLORS_RU[snap.active_player_id]
            if 0 <= snap.active_player_id < len(PLAYER_COLORS_RU)
            else f"Игрок {snap.active_player_id}"
        )
        if snap.is_enemy_turn:
            self.status_lbl.configure(
                text=f"● Ход ИИ (враги скрыты) | {p_color}",
                fg=ACCENT_GOLD,
            )
        else:
            self.status_lbl.configure(
                text=f"● {snap.process_name} (PID {snap.pid}) | {p_color}",
                fg=ACCENT_GREEN,
            )

        if not changed:
            return

        # Update per-hero auto-promotion independently for every known allied hero
        for h in snap.allied_heroes:
            key = (h.hero_id, h.seed_n)
            if key in self._hero_configs:
                update_hero_goal_config(self._hero_configs[key], h.ss_levels, snap.skill_names)

        # Update skill list from memory if needed
        if len(self._skill_dropdown_map) != len(snap.skill_names):
            self._populate_skill_dropdown(snap.skill_names)

        # Build hero dropdown list (strictly own player or allies — NEVER enemies)
        heroes = snap.allied_heroes if self.show_allies_var.get() else snap.player_heroes
        self._hero_dropdown_map.clear()
        labels: List[str] = []
        active_label: Optional[str] = None
        lvlup_label: Optional[str] = None
        selected_label: Optional[str] = None
        lvlup_hero_id = snap.active_level_up.hero_id if snap.active_level_up else None

        for h in heroes:
            is_lvlup = (lvlup_hero_id == h.hero_id)
            prefix = "⚡ " if is_lvlup else ("★ " if h.is_active else "  ")
            owner_tag = ""
            if self.show_allies_var.get() and h.owner != snap.active_player_id and 0 <= h.owner < len(PLAYER_COLORS_RU):
                owner_tag = f" [Союз: {PLAYER_COLORS_RU[h.owner]}]"
            lvl_tag = f"Ур. {h.level} (ВЫБОР!)" if is_lvlup else f"Ур. {h.level}"
            lbl = f"{prefix}{h.name} — {lvl_tag} ({h.class_name}){owner_tag}"
            self._hero_dropdown_map[lbl] = h.hero_id
            labels.append(lbl)
            if is_lvlup:
                lvlup_label = lbl
            if h.is_active:
                active_label = lbl
            if h.hero_id == self.selected_hero_id:
                selected_label = lbl

        self.hero_combo["values"] = labels

        prev_selected = self.selected_hero_id
        if self.follow_active_var.get() and lvlup_label:
            self.hero_combo.set(lvlup_label)
            self.selected_hero_id = self._hero_dropdown_map[lvlup_label]
        elif self.follow_active_var.get() and active_label:
            self.hero_combo.set(active_label)
            self.selected_hero_id = self._hero_dropdown_map[active_label]
        elif selected_label:
            self.hero_combo.set(selected_label)
        elif active_label:
            self.hero_combo.set(active_label)
            self.selected_hero_id = self._hero_dropdown_map[active_label]
        elif labels:
            self.hero_combo.set(labels[0])
            self.selected_hero_id = self._hero_dropdown_map[labels[0]]
        else:
            self.hero_combo.set("")
            self.selected_hero_id = None

        if self.selected_hero_id != prev_selected:
            self.show_what_if = False

        # Sync dropdowns with THIS hero's independent session config
        self._sync_controls_from_config(self._get_hero_config(self._get_current_hero()))
        self._recompute_display()

    def _get_current_hero(self) -> Optional[HeroSnapshot]:
        if self.snapshot is None or self.selected_hero_id is None:
            return None
        pool = (
            self.snapshot.allied_heroes
            if self.show_allies_var.get()
            else self.snapshot.player_heroes
        )
        for h in pool:
            if h.hero_id == self.selected_hero_id:
                return h
        return pool[0] if pool else None

    def _set_output_lines(self, chunks: List[Tuple[str, str]]) -> None:
        self.output_text.configure(state=tk.NORMAL)
        self.output_text.delete("1.0", tk.END)
        for tag, text in chunks:
            self.output_text.insert(tk.END, text, tag)
        self.output_text.configure(state=tk.DISABLED)

    def _set_banner_mode(self, is_lvlup: bool) -> None:
        bg = BG_NEXT_LVLUP if is_lvlup else BG_NEXT_NORMAL
        border = BORDER_NEXT_LVLUP if is_lvlup else BORDER_NEXT_NORMAL
        self.next_card.configure(bg=bg, highlightbackground=border, highlightthickness=2 if is_lvlup else 1)
        self.next_in.configure(bg=bg)
        self.next_offer_lbl.configure(bg=bg, fg=ACCENT_GOLD if is_lvlup else ACCENT_CYAN)
        self.lvlup_rec_lbl.configure(bg=bg)
        self.lvlup_compare_lbl.configure(bg=bg)
        if is_lvlup:
            if not self.lvlup_rec_lbl.winfo_ismapped():
                self.lvlup_rec_lbl.pack(fill=tk.X, pady=(3, 2))
            if not self.lvlup_compare_lbl.winfo_ismapped():
                self.lvlup_compare_lbl.pack(fill=tk.X)
        else:
            if self.lvlup_rec_lbl.winfo_ismapped():
                self.lvlup_rec_lbl.pack_forget()
            if self.lvlup_compare_lbl.winfo_ismapped():
                self.lvlup_compare_lbl.pack_forget()

    @staticmethod
    def _fmt_branch_summary(
        basic_r: Optional[SkillRoute],
        expert_r: Optional[SkillRoute],
        joint_r: Optional[SkillRoute] = None,
    ) -> str:
        def _part(r: Optional[SkillRoute]) -> str:
            if r is None:
                return "—"
            if r.already_achieved:
                return "уже есть"
            if not r.found or r.target_level is None:
                return f">{r.max_depth_searched} ур."
            return f"Ур. {r.target_level}"

        base = f"Баз.: {_part(basic_r)} | Эксп.: {_part(expert_r)}"
        if joint_r is not None:
            base += f" | Оба: {_part(joint_r)}"
        return base

    def _update_mode_buttons(
        self,
        active_mode: str,
        basic_route: Optional[SkillRoute],
        exp_route: Optional[SkillRoute],
        joint_route: Optional[SkillRoute],
        has_secondary: bool,
    ) -> None:
        def _badge(route: Optional[SkillRoute]) -> str:
            if route is None:
                return ""
            if route.already_achieved:
                return " ✓"
            if route.found and route.target_level is not None:
                return f" · Ур.{route.target_level}"
            return " · ✗"

        badges = {
            "basic": f"До Баз.{_badge(basic_route)}",
            "expert": f"До Эксп.{_badge(exp_route)}",
            "joint": f"Осн.+Втор.{_badge(joint_route)}" if has_secondary else "Осн.+Втор.",
        }
        for key, btn in self._mode_buttons.items():
            is_sel = (key == active_mode) and not self.show_what_if
            if key == "joint" and not has_secondary:
                btn.configure(
                    text=badges[key],
                    bg="#1A1D28",
                    fg="#586075",
                    state=tk.DISABLED,
                )
            elif is_sel:
                btn.configure(
                    text=badges[key],
                    bg="#2E4A7D",
                    fg=ACCENT_GOLD,
                    state=tk.NORMAL,
                )
            else:
                btn.configure(
                    text=badges[key],
                    bg=BG_INPUT,
                    fg=FG_TEXT,
                    state=tk.NORMAL,
                )

        if self.show_what_if:
            self.what_if_btn.configure(bg="#23485E", fg="#FFFFFF")
        else:
            self.what_if_btn.configure(bg=BG_INPUT, fg=ACCENT_CYAN)

    def _recompute_display(self) -> None:
        snap = self.snapshot
        hero = self._get_current_hero()
        if snap is None or hero is None:
            self.hero_header_lbl.configure(text="Нет доступных героев в текущей партии")
            self._set_banner_mode(False)
            self.next_offer_lbl.configure(text="Следующий уровень: —")
            self._update_mode_buttons("basic", None, None, None, False)
            self._set_output_lines([("muted", "Наймите героя или начните карту.\n")])
            return

        cls_info = snap.hero_classes.get(hero.hero_class)
        if cls_info is None:
            self._set_output_lines([("warn", f"Неизвестный класс героя: {hero.hero_class}\n")])
            return

        cfg = self._get_hero_config(hero)
        if update_hero_goal_config(cfg, hero.ss_levels, snap.skill_names):
            self._sync_controls_from_config(cfg)

        # Check if the live in-game Level-Up dialog is open for THIS hero
        pending_lu: Optional[ActiveLevelUp] = (
            snap.active_level_up
            if (snap.active_level_up is not None and snap.active_level_up.hero_id == hero.hero_id)
            else None
        )

        sim = hero_to_sim_state(hero)
        cls_type = "Маг" if cls_info.is_magic_class else "Воин"
        if pending_lu is not None:
            status_mark = " ⚡ ВЫБОР НАВЫКА"
        elif hero.is_active:
            status_mark = " ★ АКТИВНЫЙ"
        else:
            status_mark = ""
        self.hero_header_lbl.configure(
            text=f"{hero.name}{status_mark} — Ур. {hero.level} | {hero.class_name} ({cls_type}) | Опыт: {hero.experience}"
        )

        wis_lvl = hero.ss_levels[7] if len(hero.ss_levels) > 7 else 0
        next_wis_lvl = hero.wisdom_gain + cls_info.wisdom_period
        next_mag_lvl = hero.magic_school_gain + cls_info.magic_period
        wis_str = (
            "Мудрость: Эксп."
            if wis_lvl >= 3
            else f"Мудрость: ур.{hero.wisdom_gain} (след. ≤{next_wis_lvl})"
        )
        self.hero_meta_lbl.configure(
            text=(
                f"Seed N={hero.seed_n} | {wis_str} | "
                f"Магия: ур.{hero.magic_school_gain} (след. ≤{next_mag_lvl})"
            )
        )

        learned_parts = [
            f"{format_skill_name(i, snap.skill_names)} ({MASTERY_SHORT_RU[lvl]})"
            for i, lvl in enumerate(hero.ss_levels)
            if lvl > 0
        ]
        skills_str = ", ".join(learned_parts) if learned_parts else "нет"
        self.hero_skills_lbl.configure(
            text=f"Навыки ({hero.ss_count}/8): {skills_str}"
        )

        banned_names = [
            format_skill_name(i, snap.skill_names)
            for i, b in enumerate(snap.banned_skills)
            if b != 0
        ]
        self.banned_lbl.configure(
            text="Запрещены на карте: " + (", ".join(banned_names) if banned_names else "нет")
        )

        # Compute optimal routes for all modes (fast <5ms, drives button badges + active view)
        try:
            depth = max(4, min(12, int(self.depth_var.get())))
        except (ValueError, tk.TclError):
            depth = 10

        target_id = cfg.primary_skill
        sec_id = cfg.secondary_skill if cfg.secondary_skill != target_id else None
        if sec_id is None and cfg.route_mode == "joint":
            cfg.route_mode = "basic"
        avoid_set = frozenset(
            s for s in cfg.avoid_skills if s != target_id and s != sec_id
        )
        self._update_avoid_summary(cfg)

        target_name = format_skill_name(target_id, snap.skill_names)
        sec_name = format_skill_name(sec_id, snap.skill_names) if sec_id is not None else ""
        target_cur = hero.ss_levels[target_id]
        joint_route: Optional[SkillRoute] = None

        if pending_lu is not None:
            # --- LIVE LEVEL-UP DIALOG OPEN ON SCREEN ---
            analysis: PendingLevelUpAnalysis = analyze_pending_level_up(
                sim,
                left_skill=pending_lu.left_skill,
                left_new_level=pending_lu.left_new_level,
                right_skill=pending_lu.right_skill,
                right_new_level=pending_lu.right_new_level,
                target_skill=target_id,
                class_weights=cls_info.weights,
                banned_skills=snap.banned_skills,
                max_depth=depth,
                secondary_skill=sec_id,
                avoid_skills=avoid_set,
            )
            basic_route = analysis.best_basic
            exp_route = analysis.best_expert
            joint_route = analysis.best_joint

            self._set_banner_mode(True)
            self.next_offer_lbl.configure(
                text=f"⚡ ИДЁТ ПОВЫШЕНИЕ УРОВНЯ — Ур. {hero.level}! Выбери навык в игре:"
            )

            l_nm = (
                f"{format_skill_name(pending_lu.left_skill, snap.skill_names)} "
                f"({MASTERY_SHORT_RU.get(pending_lu.left_new_level, '')})"
                if pending_lu.left_skill >= 0
                else "—"
            )
            r_nm = (
                f"{format_skill_name(pending_lu.right_skill, snap.skill_names)} "
                f"({MASTERY_SHORT_RU.get(pending_lu.right_new_level, '')})"
                if pending_lu.right_skill >= 0
                else "—"
            )

            # Recommend slot specifically for the hero's chosen priority mode
            mode = cfg.route_mode
            mode_title = ROUTE_MODE_TITLES.get(mode, "До Баз.")
            if mode == "joint" and sec_id is not None:
                active_rec = analysis.recommended_slot_joint
            elif mode == "expert":
                active_rec = analysis.recommended_slot_expert
            else:
                active_rec = analysis.recommended_slot_basic

            both_avoided = (
                (pending_lu.left_skill < 0 or analysis.left_is_avoided)
                and (pending_lu.right_skill < 0 or analysis.right_is_avoided)
            )
            if active_rec is not None:
                slot_word = "ЛЕВЫЙ" if active_rec == "L" else "ПРАВЫЙ"
                chosen_txt = l_nm if active_rec == "L" else r_nm
                warn_tag = " [оба исключены!]" if both_avoided else ""
                self.lvlup_rec_lbl.configure(
                    text=f"👉 ВЫБЕРИ [{slot_word}]: {chosen_txt}  ({mode_title}){warn_tag}",
                    fg=ACCENT_GOLD if both_avoided else ACCENT_GREEN,
                )
            elif (
                (mode == "basic" and basic_route.already_achieved)
                or (mode == "expert" and exp_route.already_achieved)
                or (mode == "joint" and joint_route is not None and joint_route.already_achieved)
            ):
                self.lvlup_rec_lbl.configure(
                    text=f"✓ Цель режима «{mode_title}» уже выполнена — выбирай любой навык.",
                    fg=ACCENT_GOLD,
                )
            else:
                self.lvlup_rec_lbl.configure(
                    text=f"⚠ По режиму «{mode_title}» цель не достигается за {depth} ур.",
                    fg=ACCENT_GOLD,
                )

            comp_lines: List[str] = []
            if pending_lu.left_skill >= 0:
                mark = "★" if active_rec == "L" else ("✕" if analysis.left_is_avoided else " ")
                av_tag = " [исключён]" if analysis.left_is_avoided else ""
                comp_lines.append(
                    f"{mark} [Л] {l_nm}{av_tag} → {self._fmt_branch_summary(analysis.left_basic, analysis.left_expert, analysis.left_joint)}"
                )
            if pending_lu.right_skill >= 0:
                mark = "★" if active_rec == "R" else ("✕" if analysis.right_is_avoided else " ")
                av_tag = " [исключён]" if analysis.right_is_avoided else ""
                comp_lines.append(
                    f"{mark} [П] {r_nm}{av_tag} → {self._fmt_branch_summary(analysis.right_basic, analysis.right_expert, analysis.right_joint)}"
                )
            self.lvlup_compare_lbl.configure(text="\n".join(comp_lines))
        else:
            # --- NORMAL MODE (NO LEVEL-UP DIALOG OPEN) ---
            self._set_banner_mode(False)
            nxt = predict_level_up(sim, cls_info.weights, snap.banned_skills)
            l_txt = (
                f"{format_skill_name(nxt.left_skill, snap.skill_names)} ({MASTERY_SHORT_RU[nxt.left_new_level]})"
                if nxt.left_skill >= 0
                else "—"
            )
            r_txt = (
                f"{format_skill_name(nxt.right_skill, snap.skill_names)} ({MASTERY_SHORT_RU[nxt.right_new_level]})"
                if nxt.right_skill >= 0
                else "—"
            )
            self.next_offer_lbl.configure(
                text=f"След. Ур. {nxt.next_level}:  [Л] {l_txt}   |   [П] {r_txt}"
            )

            basic_route = find_optimal_route(
                sim, target_id, target_mastery=1,
                class_weights=cls_info.weights,
                banned_skills=snap.banned_skills,
                max_depth=depth,
                secondary_skill=sec_id,
                avoid_skills=avoid_set,
            )
            exp_route = find_optimal_route(
                sim, target_id, target_mastery=3,
                class_weights=cls_info.weights,
                banned_skills=snap.banned_skills,
                max_depth=depth,
                secondary_skill=sec_id,
                avoid_skills=avoid_set,
            )
            if sec_id is not None:
                joint_route = find_joint_route(
                    sim, target_id, sec_id,
                    class_weights=cls_info.weights,
                    banned_skills=snap.banned_skills,
                    max_depth=depth,
                    avoid_skills=avoid_set,
                )

        # Update segmented buttons with live level badges
        self._update_mode_buttons(
            cfg.route_mode, basic_route, exp_route, joint_route, sec_id is not None
        )

        # Render ONLY the chosen priority view (clean, uncluttered)
        chunks: List[Tuple[str, str]] = []

        if cfg.promotion_notice:
            chunks.append(("hit", f"{cfg.promotion_notice}\n\n"))

        if snap.banned_skills[target_id] != 0 and target_cur == 0:
            chunks.append((
                "warn",
                f"⚠ Навык «{target_name}» ЗАПРЕЩЁН на этой карте и не выпадет на повышении уровня.\n\n",
            ))

        def _append_avoid_fallback_note(route_obj: SkillRoute, mastery: int, is_joint: bool = False) -> None:
            if route_obj.found or not avoid_set or pending_lu is not None:
                return
            if is_joint and sec_id is not None:
                raw = find_joint_route(
                    sim, target_id, sec_id, cls_info.weights, snap.banned_skills, max_depth=depth
                )
            else:
                raw = find_optimal_route(
                    sim, target_id, mastery, cls_info.weights, snap.banned_skills,
                    max_depth=depth, secondary_skill=sec_id,
                )
            if raw.found and raw.target_level is not None:
                chunks.append((
                    "muted",
                    f"   (С учётом исключений путь не найден; без исключений — Ур. {raw.target_level})\n",
                ))

        if self.show_what_if:
            chunks.append((
                "section",
                f"«ЧТО ЕСЛИ» (+1 НАВЫК ИЗ ХИЖИНЫ ВЕДЬМЫ / УНИВЕРСИТЕТА) → {target_name}\n",
            ))
            if pending_lu is not None:
                chunks.append(("muted", "Сначала завершите текущее окно повышения уровня в игре.\n"))
            elif target_cur >= 1:
                chunks.append(("muted", f"Герой уже владеет навыком «{target_name}» ({MASTERY_FULL_RU[target_cur]}).\n"))
            elif hero.ss_count >= 8:
                chunks.append(("muted", "У героя уже заняты все 8 слотов вторичных навыков.\n"))
            else:
                options = analyze_what_if(
                    sim, target_id,
                    class_weights=cls_info.weights,
                    banned_skills=snap.banned_skills,
                    max_depth=depth,
                    avoid_skills=avoid_set,
                )
                self._append_what_if_chunks(
                    chunks, options, hero.level, basic_route, snap.skill_names, target_name, sec_id
                )
        elif cfg.route_mode == "joint" and sec_id is not None and joint_route is not None:
            chunks.append((
                "section",
                f"СОВМЕСТНЫЙ ПУТЬ: {target_name} + {sec_name}\n",
            ))
            if snap.banned_skills[sec_id] != 0 and hero.ss_levels[sec_id] == 0:
                chunks.append(("warn", f"   ⚠ Вторичный навык «{sec_name}» ЗАПРЕЩЁН на этой карте.\n"))
            else:
                self._append_route_chunks(chunks, joint_route, snap.skill_names)
                _append_avoid_fallback_note(joint_route, 1, is_joint=True)
        elif cfg.route_mode == "expert":
            chunks.append((
                "section",
                f"КРАТЧАЙШИЙ ПУТЬ ДО ЭКСПЕРТНОГО: {target_name}\n",
            ))
            self._append_route_chunks(chunks, exp_route, snap.skill_names)
            _append_avoid_fallback_note(exp_route, 3)
        else:
            chunks.append((
                "section",
                f"КРАТЧАЙШИЙ ПУТЬ ДО БАЗОВОГО: {target_name}\n",
            ))
            self._append_route_chunks(chunks, basic_route, snap.skill_names)
            _append_avoid_fallback_note(basic_route, 1)

            # Auto-show What-If if Basic target doesn't appear within 6 levels
            if (
                pending_lu is None
                and target_cur == 0
                and hero.ss_count < 8
                and (
                    not basic_route.found
                    or (basic_route.target_level is not None and basic_route.target_level - hero.level > WHAT_IF_AUTO_THRESHOLD_LEVELS)
                )
            ):
                chunks.append((
                    "section",
                    "\n«ЧТО ЕСЛИ» (+1 НАВЫК ИЗ ХИЖИНЫ ВЕДЬМЫ / УНИВЕРСИТЕТА)\n",
                ))
                options = analyze_what_if(
                    sim, target_id,
                    class_weights=cls_info.weights,
                    banned_skills=snap.banned_skills,
                    max_depth=depth,
                    avoid_skills=avoid_set,
                )
                self._append_what_if_chunks(
                    chunks, options, hero.level, basic_route, snap.skill_names, target_name, sec_id
                )

        self._set_output_lines(chunks)

    def _append_route_chunks(
        self,
        chunks: List[Tuple[str, str]],
        route: SkillRoute,
        skill_names: Tuple[str, ...],
    ) -> None:
        if route.already_achieved:
            if route.is_joint_route and route.secondary_skill is not None:
                chunks.append(("hit", f"   ✓ Оба навыка уже получены (текущий Ур. {route.target_level})!\n"))
            else:
                chunks.append(("hit", f"   ✓ Уже получено (текущий Ур. {route.target_level})!\n"))
            return
        if not route.found:
            if route.is_joint_route:
                chunks.append((
                    "warn",
                    f"   ✗ Связка не собирается за ближайшие {route.max_depth_searched} уровней.\n",
                ))
            else:
                chunks.append((
                    "warn",
                    f"   ✗ Не выпадает за ближайшие {route.max_depth_searched} уровней ни по одной ветке.\n",
                ))
            return

        slots_note = (
            "без лишних слотов"
            if route.new_non_target_slots == 0
            else f"+{route.new_non_target_slots} доп. слот(ов) по пути"
        )
        sec_bonus = ""
        if (
            not route.is_joint_route
            and route.secondary_skill is not None
            and route.secondary_levels_gained > 0
        ):
            sec_nm = format_skill_name(route.secondary_skill, skill_names)
            sec_bonus = f", + «{sec_nm}» по пути!"
        steps_word = (
            "прямо сейчас!"
            if (len(route.steps) == 1 and route.steps[0].is_current_choice)
            else f"шагов: {len(route.steps)}, {slots_note}{sec_bonus}"
        )
        chunks.append((
            "muted",
            f"   Цель достижима на Ур. {route.target_level} ({steps_word}):\n",
        ))
        lines = format_route_lines(route, skill_names)
        for line, step in zip(lines, route.steps):
            if step.is_target_hit:
                tag = "hit"
            elif step.is_current_choice:
                tag = "now"
            elif step.is_secondary_hit:
                tag = "sec"
            else:
                tag = "step"
            chunks.append((tag, f"   {line}\n"))

    def _append_what_if_chunks(
        self,
        chunks: List[Tuple[str, str]],
        options: List[WhatIfOption],
        cur_level: int,
        base_route: SkillRoute,
        skill_names: Tuple[str, ...],
        target_name: str,
        secondary_skill: Optional[int] = None,
    ) -> None:
        if not options:
            chunks.append((
                "warn",
                f"   Даже с +1 внешним навыком «{target_name}» не появляется за ближайшие уровни.\n",
            ))
            return

        best_lvl = options[0].route.target_level
        base_txt = f"Ур. {base_route.target_level}" if base_route.found else f">{cur_level + base_route.max_depth_searched}"
        chunks.append((
            "muted",
            f"   Без вмешательства: {base_txt}. Лучший вариант с +1 внешним навыком — Ур. {best_lvl}:\n",
        ))

        # Show top 6 external skills (always include secondary_skill if it unlocks primary!)
        shown = list(options[:6])
        if secondary_skill is not None and all(o.external_skill != secondary_skill for o in shown):
            for o in options[6:]:
                if o.external_skill == secondary_skill:
                    shown.append(o)
                    break

        for idx, opt in enumerate(shown):
            ext_nm = format_skill_name(opt.external_skill, skill_names)
            delta = (opt.route.target_level or 0) - cur_level
            sec_mark = " ★ ВТОР. ЦЕЛЬ" if opt.external_skill == secondary_skill else ""
            chunks.append((
                "whatif" if (idx == 0 or opt.external_skill == secondary_skill) else "step",
                f"   • Взять «{ext_nm}»{sec_mark} → «{target_name}» выпадет на Ур. {opt.route.target_level} (+{delta} ур.)\n",
            ))

        best = options[0]
        ext_nm = format_skill_name(best.external_skill, skill_names)
        chunks.append(("muted", f"\n   Маршрут после взятия «{ext_nm}»:\n"))
        for line, step in zip(format_route_lines(best.route, skill_names), best.route.steps):
            tag = "hit" if step.is_target_hit else "step"
            chunks.append((tag, f"     {line}\n"))

    def _on_close(self) -> None:
        self.reader.close()
        self.root.destroy()


def run_gui() -> None:
    root = tk.Tk()
    HotAAdvisorApp(root)
    root.mainloop()
