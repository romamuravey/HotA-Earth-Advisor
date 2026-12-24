"""Strictly Read-Only memory reader for HoMM3: Horn of the Abyss (h3hota HD.exe).

Uses only OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION) and
ReadProcessMemory. Never writes to game memory, never injects DLLs, and
never modifies any files in the HotA installation directory.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import struct
from typing import Dict, List, Optional, Tuple


# Win32 constants (strictly read-only access rights)
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
TH32CS_SNAPPROCESS = 0x00000002
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010

# Static HoMM3 SoD / HotA addresses inside h3hota HD.exe
ADDR_GAME_MGR_PTR = 0x00699538       # H3Main*
ADDR_WND_MGR_PTR = 0x006992D0        # H3WindowManager*
ADDR_HERO_CLASS_TABLE = 0x0067DCEC   # H3HeroClass* (stride 0x40, 24 classes in HotA 1.8)
ADDR_SEC_SKILL_TABLE = 0x0067DCF0    # H3SecondarySkillInfo* (stride 0x10, 30 skills in HotA 1.8)
ADDR_ACTIVE_PLAYER_ID = 0x0069CCF4   # int32 current player index (0..7)

# Offsets inside H3WindowManager and H3LevelUpDlg
OFF_WND_MGR_FIRST_DLG = 0x54
OFF_WND_MGR_LAST_DLG = 0x58
VTABLE_LEVEL_UP_DLG = 0x0063FE74     # H3LevelUpDlg vtable (0x4F8F60)
OFF_DLG_NEXT = 0x0C
OFF_LVLUP_LEFT_FRAME = 0x60          # int32: 3 * skill_id + 3 + old_lvl (or -1)
OFF_LVLUP_RIGHT_FRAME = 0x64         # int32: 3 * skill_id + 3 + old_lvl (or -1)
OFF_LVLUP_SELECTED = 0x68            # int32

# Offsets inside H3Main (GameMgr)
OFF_GM_TEAMS = 0x1F879               # int8[8] player team IDs (verified @ 0x4A55D0)
OFF_GM_PLAYERS = 0x20AD0             # H3Player[8], stride 0x168
STRIDE_PLAYER = 0x168
OFF_GM_HEROES_SOD = 0x21620          # Vanilla SoD fallback
OFF_GM_BANNED_SKILLS = 0x7A04F       # uint8[30], 1 = banned on current map

# Offsets inside H3Player
OFF_PLAYER_OWNER = 0x00
OFF_PLAYER_NUM_HEROES = 0x01
OFF_PLAYER_ACTIVE_HERO = 0x04        # int32 hero_id (-1 if none selected)
OFF_PLAYER_HERO_IDS = 0x08           # int32[8]
OFF_PLAYER_IS_HUMAN = 0xE1           # uint8

# Offsets inside H3Hero (stride 0x492)
STRIDE_HERO = 0x492
OFF_HERO_ID = 0x1A                   # int32
OFF_HERO_OWNER = 0x22                # int8 (-1 = unowned, 0..7 = player)
OFF_HERO_NAME = 0x23                 # char[13] (cp1251)
OFF_HERO_CLASS = 0x30                # int32 (0..23)
OFF_HERO_MAGIC_GAIN = 0x3F           # int16 (last level a Magic School was offered)
OFF_HERO_EXP = 0x51                  # uint32
OFF_HERO_LEVEL = 0x55                # int16
OFF_HERO_SEED_N = 0x8F               # uint8 (skill tree seed N, 1..255)
OFF_HERO_WISDOM_GAIN = 0x90          # uint8 (last level Wisdom was offered)
OFF_HERO_SS_LEVEL = 0xC9             # uint8[30] (0=none, 1=Basic, 2=Adv, 3=Exp)
OFF_HERO_SS_COUNT = 0x101            # int32 (0..8)

# Known HotA 1.8.x RVA inside hota.dll for the relocated hero array pointer
HOTA_DLL_HERO_ARRAY_RVA = 0x6463D4
HOTA_DLL_HERO_COUNT_RVA = 0x6463C4

DEFAULT_SKILL_COUNT = 30
TARGET_PROCESS_NAMES = ("h3hota HD.exe", "h3hota.exe")

# Fallback Russian skill names (0..29) matching HotA 1.8.x
FALLBACK_SKILL_NAMES_RU: Tuple[str, ...] = (
    "Поиск пути",       # 0  Pathfinding
    "Стрельба",         # 1  Archery
    "Логистика",        # 2  Logistics
    "Разведка",         # 3  Scouting
    "Дипломатия",       # 4  Diplomacy
    "Навигация",        # 5  Navigation
    "Лидерство",        # 6  Leadership
    "Мудрость",         # 7  Wisdom
    "Мистицизм",        # 8  Mysticism
    "Удача",            # 9  Luck
    "Баллистика",       # 10 Ballistics
    "Орлиный глаз",     # 11 Eagle Eye
    "Некромантия",      # 12 Necromancy
    "Поместья",         # 13 Estates
    "Магия Огня",       # 14 Fire Magic
    "Магия Воздуха",    # 15 Air Magic
    "Магия Воды",       # 16 Water Magic
    "Магия Земли",      # 17 Earth Magic
    "Грамотность",      # 18 Scholar
    "Тактика",          # 19 Tactics
    "Артиллерия",       # 20 Artillery
    "Обучаемость",      # 21 Learning
    "Нападение",        # 22 Offense
    "Доспехи",          # 23 Armorer
    "Интеллект",        # 24 Intelligence
    "Волшебство",       # 25 Sorcery
    "Сопротивление",    # 26 Resistance
    "Первая помощь",    # 27 First Aid
    "Помехи",           # 28 Interference (HotA)
    "Руны",             # 29 Runes (HotA 1.8)
)

SKILL_NAMES_EN: Tuple[str, ...] = (
    "Pathfinding", "Archery", "Logistics", "Scouting", "Diplomacy",
    "Navigation", "Leadership", "Wisdom", "Mysticism", "Luck",
    "Ballistics", "Eagle Eye", "Necromancy", "Estates", "Fire Magic",
    "Air Magic", "Water Magic", "Earth Magic", "Scholar", "Tactics",
    "Artillery", "Learning", "Offense", "Armorer", "Intelligence",
    "Sorcery", "Resistance", "First Aid", "Interference", "Runes",
)

PLAYER_COLORS_RU: Tuple[str, ...] = (
    "Красный", "Синий", "Коричневый", "Зелёный",
    "Оранжевый", "Фиолетовый", "Бирюзовый", "Розовый",
)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("th32ModuleID", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("GlblcntUsage", wintypes.DWORD),
        ("ProccntUsage", wintypes.DWORD),
        ("modBaseAddr", ctypes.POINTER(ctypes.c_byte)),
        ("modBaseSize", wintypes.DWORD),
        ("hModule", wintypes.HMODULE),
        ("szModule", wintypes.WCHAR * 256),
        ("szExePath", wintypes.WCHAR * 260),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.ReadProcessMemory.argtypes = [
    wintypes.HANDLE,
    wintypes.LPCVOID,
    wintypes.LPVOID,
    ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
_kernel32.ReadProcessMemory.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
_kernel32.Module32FirstW.restype = wintypes.BOOL
_kernel32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
_kernel32.Module32NextW.restype = wintypes.BOOL


@dataclass(frozen=True)
class HeroClassInfo:
    class_id: int
    town_id: int
    name: str
    weights: Tuple[int, ...]  # length = num_skills (30 in HotA 1.8)

    @property
    def is_magic_class(self) -> bool:
        return (self.class_id % 2) == 1

    @property
    def wisdom_period(self) -> int:
        return 3 if self.is_magic_class else 6

    @property
    def magic_period(self) -> int:
        return 3 if self.is_magic_class else 4


@dataclass(frozen=True)
class HeroSnapshot:
    hero_id: int
    owner: int
    name: str
    hero_class: int
    class_name: str
    experience: int
    level: int
    seed_n: int
    wisdom_gain: int
    magic_school_gain: int
    ss_levels: Tuple[int, ...]  # length = num_skills (0..3)
    ss_count: int
    is_active: bool = False

    def signature(self) -> tuple:
        """Compact tuple that changes whenever any progression-relevant field changes."""
        return (
            self.hero_id,
            self.owner,
            self.level,
            self.experience,
            self.seed_n,
            self.wisdom_gain,
            self.magic_school_gain,
            self.ss_levels,
            self.ss_count,
            self.is_active,
        )


@dataclass(frozen=True)
class ActiveLevelUp:
    """Represents a currently open in-game Level-Up secondary skill selection dialog."""

    hero_id: int
    level: int
    left_skill: int          # -1 if none offered
    left_new_level: int      # 1..3 (or 0 if none)
    right_skill: int         # -1 if none offered
    right_new_level: int     # 1..3 (or 0 if none)
    selected_slot: int = 0


@dataclass(frozen=True)
class GameSnapshot:
    pid: int
    process_name: str
    active_player_id: int
    active_hero_id: int
    skill_names: Tuple[str, ...]
    hero_classes: Dict[int, HeroClassInfo]
    banned_skills: Tuple[int, ...]  # 1 = banned, 0 = allowed
    player_heroes: Tuple[HeroSnapshot, ...]  # heroes of the current human player
    allied_heroes: Tuple[HeroSnapshot, ...]  # heroes of current human player + allied team players
    all_owned_heroes: Tuple[HeroSnapshot, ...]  # alias for allied_heroes (strictly no enemies)
    active_level_up: Optional[ActiveLevelUp] = None
    is_enemy_turn: bool = False
    has_allies: bool = False

    def signature(self) -> tuple:
        return (
            self.pid,
            self.active_player_id,
            self.active_hero_id,
            self.is_enemy_turn,
            self.has_allies,
            self.banned_skills,
            self.active_level_up,
            tuple(h.signature() for h in self.allied_heroes),
        )


class HotAMemoryError(RuntimeError):
    """Raised when the HotA process cannot be opened or read."""


class HotAMemoryReader:
    """Strictly Read-Only reader for a running h3hota HD.exe process."""

    def __init__(self, process_names: Tuple[str, ...] = TARGET_PROCESS_NAMES) -> None:
        self.process_names = process_names
        self._pid: Optional[int] = None
        self._process_name: str = ""
        self._handle: Optional[int] = None
        self._hota_base: Optional[int] = None
        self._cached_hero_array_ptr: Optional[int] = None
        self._cached_hero_count: int = 215
        self._last_human_player_id: Optional[int] = None

    @property
    def is_connected(self) -> bool:
        return self._handle is not None and self._pid is not None

    def close(self) -> None:
        if self._handle is not None:
            _kernel32.CloseHandle(self._handle)
            self._handle = None
        self._pid = None
        self._hota_base = None
        self._cached_hero_array_ptr = None

    def __enter__(self) -> "HotAMemoryReader":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _find_process(self) -> Tuple[int, str]:
        snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == wintypes.HANDLE(-1).value or not snap:
            raise HotAMemoryError(f"CreateToolhelp32Snapshot failed: {ctypes.get_last_error()}")
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            targets = [n.lower() for n in self.process_names]
            found: Dict[str, int] = {}
            if _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
                while True:
                    exe = entry.szExeFile
                    if exe.lower() in targets:
                        found[exe.lower()] = entry.th32ProcessID
                    if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                        break
            for t in targets:
                if t in found:
                    orig_name = self.process_names[targets.index(t)]
                    return found[t], orig_name
            raise HotAMemoryError(
                f"Процесс HotA ({', '.join(self.process_names)}) не найден. Запустите игру."
            )
        finally:
            _kernel32.CloseHandle(snap)

    def _find_module_base(self, pid: int, module_name: str) -> Optional[int]:
        snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
        if snap == wintypes.HANDLE(-1).value or not snap:
            return None
        try:
            entry = MODULEENTRY32W()
            entry.dwSize = ctypes.sizeof(MODULEENTRY32W)
            target = module_name.lower()
            if _kernel32.Module32FirstW(snap, ctypes.byref(entry)):
                while True:
                    if entry.szModule.lower() == target:
                        return ctypes.cast(entry.modBaseAddr, ctypes.c_void_p).value
                    if not _kernel32.Module32NextW(snap, ctypes.byref(entry)):
                        break
            return None
        finally:
            _kernel32.CloseHandle(snap)

    def connect(self) -> None:
        self.close()
        pid, proc_name = self._find_process()
        handle = _kernel32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            raise HotAMemoryError(
                f"Не удалось открыть процесс {proc_name} (PID {pid}) на чтение (WinError {err})."
            )
        self._pid = pid
        self._process_name = proc_name
        self._handle = handle
        self._hota_base = self._find_module_base(pid, "hota.dll")
        self._cached_hero_array_ptr = None

    def _read_bytes(self, addr: int, size: int) -> bytes:
        if not self._handle:
            raise HotAMemoryError("Нет подключения к процессу HotA.")
        if addr < 0x10000 or addr > 0x7FFFFFFF:
            raise HotAMemoryError(f"Некорректный адрес чтения: 0x{addr:08X}")
        buf = ctypes.create_string_buffer(size)
        nread = ctypes.c_size_t(0)
        ok = _kernel32.ReadProcessMemory(
            self._handle, ctypes.c_void_p(addr), buf, size, ctypes.byref(nread)
        )
        if not ok or nread.value < size:
            err = ctypes.get_last_error()
            raise HotAMemoryError(
                f"ReadProcessMemory(0x{addr:08X}, {size}) завершился ошибкой {err}"
            )
        return buf.raw[:nread.value]

    def _read_u32(self, addr: int) -> int:
        return struct.unpack("<I", self._read_bytes(addr, 4))[0]

    def _read_i32(self, addr: int) -> int:
        return struct.unpack("<i", self._read_bytes(addr, 4))[0]

    def _read_cstr(self, addr: int, maxlen: int = 64) -> str:
        if addr < 0x10000 or addr > 0x7FFFFFFF:
            return ""
        try:
            raw = self._read_bytes(addr, maxlen)
        except HotAMemoryError:
            return ""
        nul = raw.find(b"\x00")
        if nul != -1:
            raw = raw[:nul]
        return raw.decode("cp1251", errors="replace")

    def _validate_hero_array(self, base_addr: int) -> bool:
        """Verify that base_addr points to an array of H3Hero structs (stride 0x492)."""
        if base_addr < 0x10000 or base_addr > 0x7F000000:
            return False
        try:
            for expected_id in (0, 1, 2):
                raw = self._read_bytes(base_addr + expected_id * STRIDE_HERO, 0x38)
                hid = struct.unpack_from("<i", raw, OFF_HERO_ID)[0]
                if hid != expected_id:
                    return False
                name_raw = raw[OFF_HERO_NAME : OFF_HERO_NAME + 13].split(b"\x00")[0]
                if not name_raw:
                    return False
            return True
        except HotAMemoryError:
            return False

    def _resolve_hero_array(self, gm: int) -> Tuple[int, int]:
        """Locate the active H3Hero array pointer and hero count (HotA or SoD fallback)."""
        if self._cached_hero_array_ptr and self._validate_hero_array(self._cached_hero_array_ptr):
            return self._cached_hero_array_ptr, self._cached_hero_count

        # 1. Fast path: known HotA 1.8.x pointer inside hota.dll .data
        if self._hota_base:
            try:
                ptr = self._read_u32(self._hota_base + HOTA_DLL_HERO_ARRAY_RVA)
                if self._validate_hero_array(ptr):
                    cnt = self._read_u32(self._hota_base + HOTA_DLL_HERO_COUNT_RVA)
                    if not (156 <= cnt <= 300):
                        cnt = 215
                    self._cached_hero_array_ptr = ptr
                    self._cached_hero_count = cnt
                    return ptr, cnt
            except HotAMemoryError:
                pass

            # 2. Signature scan inside hota.dll writable PE sections:
            #    pattern: [count, count, 0x9C (156), byte_size, hero0_ptr]
            try:
                pe = self._read_bytes(self._hota_base, 0x1000)
                e_lfanew = struct.unpack_from("<I", pe, 0x3C)[0]
                num_sec = struct.unpack_from("<H", pe, e_lfanew + 6)[0]
                opt_sz = struct.unpack_from("<H", pe, e_lfanew + 20)[0]
                sec_off = e_lfanew + 24 + opt_sz
                needle = struct.pack("<I", 156)
                for i in range(num_sec):
                    s = pe[sec_off + i * 40 : sec_off + (i + 1) * 40]
                    vsize, vaddr = struct.unpack_from("<II", s, 8)
                    chars = struct.unpack_from("<I", s, 36)[0]
                    if not (chars & 0x80000000):
                        continue
                    for chunk_off in range(0, vsize, 0x10000):
                        sz = min(0x10000, vsize - chunk_off)
                        try:
                            chunk = self._read_bytes(self._hota_base + vaddr + chunk_off, sz)
                        except HotAMemoryError:
                            continue
                        pos = 0
                        while True:
                            p = chunk.find(needle, pos)
                            if p == -1:
                                break
                            pos = p + 4
                            if p >= 8 and p + 12 <= len(chunk):
                                c1, c2 = struct.unpack_from("<II", chunk, p - 8)
                                cand_ptr = struct.unpack_from("<I", chunk, p + 8)[0]
                                if c1 == c2 and 156 <= c1 <= 300 and self._validate_hero_array(cand_ptr):
                                    self._cached_hero_array_ptr = cand_ptr
                                    self._cached_hero_count = c1
                                    return cand_ptr, c1
            except HotAMemoryError:
                pass

        # 3. Vanilla SoD fallback inside GameMgr
        sod_ptr = gm + OFF_GM_HEROES_SOD
        if self._validate_hero_array(sod_ptr):
            self._cached_hero_array_ptr = sod_ptr
            self._cached_hero_count = 156
            return sod_ptr, 156

        raise HotAMemoryError(
            "Массив героев не найден в памяти. Убедитесь, что партия (карта) уже загружена."
        )

    def _read_skill_names(self) -> Tuple[str, ...]:
        sk_ptr = self._read_u32(ADDR_SEC_SKILL_TABLE)
        if sk_ptr < 0x10000:
            return FALLBACK_SKILL_NAMES_RU
        names: List[str] = []
        for s in range(32):
            name_ptr = self._read_u32(sk_ptr + s * 16)
            if name_ptr < 0x10000 or name_ptr == 0xDEDEDEDE:
                break
            nm = self._read_cstr(name_ptr, 48)
            if not nm:
                break
            names.append(nm)
        if len(names) < 28:
            return FALLBACK_SKILL_NAMES_RU
        return tuple(names)

    def _read_hero_classes(self, num_skills: int) -> Dict[int, HeroClassInfo]:
        cls_ptr = self._read_u32(ADDR_HERO_CLASS_TABLE)
        if cls_ptr < 0x10000:
            raise HotAMemoryError("Таблица классов героев не загружена в память.")
        classes: Dict[int, HeroClassInfo] = {}
        for c in range(32):
            cbase = cls_ptr + c * 0x40
            try:
                raw = self._read_bytes(cbase, 0x40)
            except HotAMemoryError:
                break
            town_id, name_ptr = struct.unpack_from("<II", raw, 0)
            if name_ptr < 0x10000 or name_ptr == 0xDEDEDEDE:
                break
            nm = self._read_cstr(name_ptr, 48)
            if not nm:
                break
            # Weights live at +0x18..+0x18+num_skills (signed int8 in engine)
            weights = tuple(struct.unpack_from(f"<{num_skills}b", raw, 0x18))
            classes[c] = HeroClassInfo(
                class_id=c,
                town_id=town_id,
                name=nm,
                weights=weights,
            )
        return classes

    def _read_hero(
        self,
        hero_base: int,
        hero_id: int,
        num_skills: int,
        hero_classes: Dict[int, HeroClassInfo],
        active_hero_id: int,
    ) -> HeroSnapshot:
        raw = self._read_bytes(hero_base + hero_id * STRIDE_HERO, 0x108)
        hid = struct.unpack_from("<i", raw, OFF_HERO_ID)[0]
        owner = struct.unpack_from("<b", raw, OFF_HERO_OWNER)[0]
        name = raw[OFF_HERO_NAME : OFF_HERO_NAME + 13].split(b"\x00")[0].decode(
            "cp1251", errors="replace"
        )
        hero_class = struct.unpack_from("<i", raw, OFF_HERO_CLASS)[0]
        magic_gain = struct.unpack_from("<h", raw, OFF_HERO_MAGIC_GAIN)[0]
        exp = struct.unpack_from("<I", raw, OFF_HERO_EXP)[0]
        level = struct.unpack_from("<h", raw, OFF_HERO_LEVEL)[0]
        seed_n = raw[OFF_HERO_SEED_N]
        wisdom_gain = raw[OFF_HERO_WISDOM_GAIN]
        ss_levels = tuple(raw[OFF_HERO_SS_LEVEL : OFF_HERO_SS_LEVEL + num_skills])
        ss_count = struct.unpack_from("<i", raw, OFF_HERO_SS_COUNT)[0]
        cls_info = hero_classes.get(hero_class)
        class_name = cls_info.name if cls_info else f"Класс #{hero_class}"
        return HeroSnapshot(
            hero_id=hid,
            owner=owner,
            name=name,
            hero_class=hero_class,
            class_name=class_name,
            experience=exp,
            level=level,
            seed_n=seed_n,
            wisdom_gain=wisdom_gain,
            magic_school_gain=magic_gain,
            ss_levels=ss_levels,
            ss_count=ss_count,
            is_active=(hid == active_hero_id),
        )

    @staticmethod
    def _decode_skill_frame(frame: int, num_skills: int) -> Tuple[int, int]:
        """Decode H3LevelUpDlg skill icon frame (3 * skill_id + 3 + old_lvl) into (skill_id, new_lvl)."""
        if 3 <= frame < 3 + num_skills * 3:
            idx = frame - 3
            return idx // 3, (idx % 3) + 1
        return -1, 0

    @staticmethod
    def _hero_matches_offer(
        hero: HeroSnapshot,
        left_skill: int,
        left_new_lvl: int,
        right_skill: int,
        right_new_lvl: int,
    ) -> bool:
        if left_skill >= 0 and (
            left_skill >= len(hero.ss_levels) or hero.ss_levels[left_skill] + 1 != left_new_lvl
        ):
            return False
        if right_skill >= 0 and (
            right_skill >= len(hero.ss_levels) or hero.ss_levels[right_skill] + 1 != right_new_lvl
        ):
            return False
        return True

    def _detect_active_level_up(
        self,
        hero_base: int,
        hero_count: int,
        num_skills: int,
        active_hero_id: int,
        all_owned_heroes: List[HeroSnapshot],
        player_heroes: List[HeroSnapshot],
    ) -> Optional[ActiveLevelUp]:
        """Detect if HoMM3's Level-Up modal dialog (vtable 0x0063FE74) is currently open."""
        try:
            wnd_mgr = self._read_u32(ADDR_WND_MGR_PTR)
            if wnd_mgr < 0x10000:
                return None
            first_dlg = self._read_u32(wnd_mgr + OFF_WND_MGR_FIRST_DLG)
            last_dlg = self._read_u32(wnd_mgr + OFF_WND_MGR_LAST_DLG)
        except HotAMemoryError:
            return None

        # Walk active dialog stack (handles tooltip popups opened on top of LevelUpDlg)
        candidates: List[int] = []
        visited = set()
        for start in (last_dlg, first_dlg):
            cur = start
            hops = 0
            while 0x10000 <= cur < 0x7FFF0000 and cur not in visited and hops < 16:
                visited.add(cur)
                candidates.append(cur)
                try:
                    cur = self._read_u32(cur + OFF_DLG_NEXT)
                except HotAMemoryError:
                    break
                hops += 1

        dlg_addr: Optional[int] = None
        for addr in candidates:
            try:
                vt = self._read_u32(addr)
            except HotAMemoryError:
                continue
            if vt == VTABLE_LEVEL_UP_DLG:
                dlg_addr = addr
                break

        if dlg_addr is None:
            return None

        try:
            dlg_head = self._read_bytes(dlg_addr + OFF_LVLUP_LEFT_FRAME, 12)
        except HotAMemoryError:
            return None

        left_frame, right_frame, selected = struct.unpack_from("<iii", dlg_head, 0)
        left_skill, left_new_lvl = self._decode_skill_frame(left_frame, num_skills)
        right_skill, right_new_lvl = self._decode_skill_frame(right_frame, num_skills)

        # If neither slot has a skill (all 8 skills Expert), there is no skill choice pending
        if left_skill < 0 and right_skill < 0:
            return None

        hero_by_id = {h.hero_id: h for h in all_owned_heroes}

        # 1. Primary identification: scan Hero::LevelUp stack frame right after dlg for H3Hero*
        matched_hero: Optional[HeroSnapshot] = None
        try:
            stack_slice = self._read_bytes(dlg_addr + 0x6C, 0x100)
            hero_end = hero_base + hero_count * STRIDE_HERO
            for off in range(0, len(stack_slice) - 3, 4):
                ptr = struct.unpack_from("<I", stack_slice, off)[0]
                if hero_base <= ptr < hero_end and ((ptr - hero_base) % STRIDE_HERO) == 0:
                    hid = (ptr - hero_base) // STRIDE_HERO
                    cand = hero_by_id.get(hid)
                    if cand and self._hero_matches_offer(
                        cand, left_skill, left_new_lvl, right_skill, right_new_lvl
                    ):
                        matched_hero = cand
                        break
        except HotAMemoryError:
            pass

        # 2. Fallback: active hero
        if matched_hero is None and active_hero_id in hero_by_id:
            cand = hero_by_id[active_hero_id]
            if self._hero_matches_offer(
                cand, left_skill, left_new_lvl, right_skill, right_new_lvl
            ):
                matched_hero = cand

        # 3. Fallback: any player hero matching the offered skill levels
        if matched_hero is None:
            for cand in player_heroes:
                if self._hero_matches_offer(
                    cand, left_skill, left_new_lvl, right_skill, right_new_lvl
                ):
                    matched_hero = cand
                    break

        if matched_hero is None:
            return None

        return ActiveLevelUp(
            hero_id=matched_hero.hero_id,
            level=matched_hero.level,
            left_skill=left_skill,
            left_new_level=left_new_lvl,
            right_skill=right_skill,
            right_new_level=right_new_lvl,
            selected_slot=selected,
        )

    def read_snapshot(self) -> GameSnapshot:
        """Read a complete, consistent snapshot of the current HotA game."""
        if not self.is_connected:
            self.connect()
        try:
            gm = self._read_u32(ADDR_GAME_MGR_PTR)
        except HotAMemoryError:
            # Process may have restarted; reconnect once
            self.connect()
            gm = self._read_u32(ADDR_GAME_MGR_PTR)

        if gm < 0x10000:
            raise HotAMemoryError("GameMgr не инициализирован (главное меню?). Начните карту.")

        skill_names = self._read_skill_names()
        num_skills = len(skill_names)
        hero_classes = self._read_hero_classes(num_skills)
        banned_raw = self._read_bytes(gm + OFF_GM_BANNED_SKILLS, num_skills)
        banned_skills = tuple(1 if b != 0 else 0 for b in banned_raw)

        hero_base, hero_count = self._resolve_hero_array(gm)

        # Read teams table (gm + 0x1F879, int8[8]) and players table (8 players)
        try:
            teams_raw = self._read_bytes(gm + OFF_GM_TEAMS, 8)
            player_teams = tuple(struct.unpack("<8b", teams_raw))
        except HotAMemoryError:
            player_teams = tuple(range(8))

        raw_active_player = self._read_i32(ADDR_ACTIVE_PLAYER_ID)
        human_players: List[int] = []
        player_hero_ids: Dict[int, List[int]] = {}
        player_active_hero: Dict[int, int] = {}

        for p in range(8):
            praw = self._read_bytes(gm + OFF_GM_PLAYERS + p * STRIDE_PLAYER, 0xE8)
            num_h = praw[OFF_PLAYER_NUM_HEROES]
            act_h = struct.unpack_from("<i", praw, OFF_PLAYER_ACTIVE_HERO)[0]
            hids = [
                h
                for h in struct.unpack_from("<8i", praw, OFF_PLAYER_HERO_IDS)
                if 0 <= h < hero_count
            ]
            is_human = praw[OFF_PLAYER_IS_HUMAN] != 0
            if is_human:
                human_players.append(p)
            if num_h > 0 or hids:
                player_hero_ids[p] = hids
                player_active_hero[p] = act_h

        # Never switch to an AI/enemy player during end-of-turn processing!
        is_enemy_turn = (
            bool(human_players)
            and 0 <= raw_active_player < 8
            and raw_active_player not in human_players
        )
        if 0 <= raw_active_player < 8 and raw_active_player in human_players:
            local_player_id = raw_active_player
            self._last_human_player_id = local_player_id
        elif (
            self._last_human_player_id is not None
            and self._last_human_player_id in human_players
        ):
            local_player_id = self._last_human_player_id
        elif human_players:
            local_player_id = human_players[0]
            self._last_human_player_id = local_player_id
        elif 0 <= raw_active_player < 8:
            local_player_id = raw_active_player
        else:
            local_player_id = 0

        # Strictly filter to local player + allied team players ONLY (never expose enemies)
        local_team = player_teams[local_player_id] if 0 <= local_player_id < 8 else local_player_id
        allied_player_ids: List[int] = [local_player_id]
        for p in range(8):
            if p != local_player_id and player_teams[p] == local_team and p in player_hero_ids:
                allied_player_ids.append(p)
        has_allies = len(allied_player_ids) > 1

        active_hero_id = player_active_hero.get(local_player_id, -1)

        # Build local player's hero list and allied hero list (strictly no enemies)
        player_heroes: List[HeroSnapshot] = []
        allied_heroes: List[HeroSnapshot] = []
        for p in allied_player_ids:
            for hid in player_hero_ids.get(p, []):
                hs = self._read_hero(
                    hero_base,
                    hid,
                    num_skills,
                    hero_classes,
                    active_hero_id if p == local_player_id else -1,
                )
                allied_heroes.append(hs)
                if p == local_player_id:
                    player_heroes.append(hs)

        # If active_hero_id is -1 (e.g. town screen), default to first local player hero
        if active_hero_id == -1 and player_heroes:
            active_hero_id = player_heroes[0].hero_id

        # Only detect Level-Up dialogs for allied/local heroes (never AI/enemies)
        active_level_up = self._detect_active_level_up(
            hero_base=hero_base,
            hero_count=hero_count,
            num_skills=num_skills,
            active_hero_id=active_hero_id,
            all_owned_heroes=allied_heroes,
            player_heroes=player_heroes,
        )

        return GameSnapshot(
            pid=self._pid or 0,
            process_name=self._process_name,
            active_player_id=local_player_id,
            active_hero_id=active_hero_id,
            skill_names=skill_names,
            hero_classes=hero_classes,
            banned_skills=banned_skills,
            player_heroes=tuple(player_heroes),
            allied_heroes=tuple(allied_heroes),
            all_owned_heroes=tuple(allied_heroes),
            active_level_up=active_level_up,
            is_enemy_turn=is_enemy_turn,
            has_allies=has_allies,
        )
