# 🧙 HotA Earth Advisor (Read-Only)

![Platform](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?style=for-the-badge&logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.10%2B-8b5cf6?style=for-the-badge&logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/Dependencies-Standard%20Library-34d399?style=for-the-badge)
![License](https://img.shields.io/badge/License-MIT-fbbf24?style=for-the-badge)

Внешняя **Read-Only** утилита-советник для **Heroes of Might and Magic III: Horn of the Abyss (HotA 1.8.x)**, которая в реальном времени читает состояние героев из памяти процесса `h3hota HD.exe` и строит оптимальный маршрут прокачки до целевого вторичного навыка (по умолчанию — **Магия Земли / Earth Magic**).

> **Дисклеймер:** утилита создана исключительно для одиночной игры, тренировок и изучения механик генератора уровней HotA. Используйте честно и не применяйте в рейтинговых PvP-лобби.

---

## 🔒 Безопасность (100% Read-Only)

- Использует исключительно `OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION)` и `ReadProcessMemory`.
- Не записывает в память процесса, не внедряет DLL и не изменяет никакие файлы в каталоге HotA.

---

## ✨ Возможности

- **Точный алгоритм HotA 1.8.x:**
  - Сид уровня `Seed = (214013 * NextLevel + 156823 * N + 154079) & 0xFFFFFFFF` и MSVC LCG с точным поведением `Rand(lo, hi)`.
  - Полная поддержка всех 30 вторичных навыков HotA 1.8 (включая **Помехи** `#28` и **Руны** `#29`).
  - Автоматическое чтение актуальной таблицы весов всех 24 классов героев (`[0x67DCEC]`) и флагов запрещённых на текущей карте навыков (`GameMgr + 0x7A04F`) прямо из памяти игры.
  - Точный учёт таймеров **Мудрости** (`hero+0x90`, период 3 для магов / 6 для воинов) и **Школ Магии** (`hero+0x3F`, период 3 для магов / 4 для воинов).
- **Поиск оптимального пути (BFS до 10 уровней вперёд):**
  - Кратчайший путь до **Базового** и **Экспертного** целевого навыка с минимизацией мусорных слотов.
  - **«Что если» (Хижина ведьмы / Университет):** проверяет, взятие какого внешнего навыка быстрее всего откроет нужную ветку.
- **Компактный GUI поверх окон (Tkinter):**
  - Автообновление при повышении уровня и переключении активного героя.
  - Выбор любого героя игрока и любого целевого навыка (основного + второстепенного).

---

## 🚀 Быстрый запуск (без Python!)

1. Перейди в раздел **[Releases](https://github.com/romamuravey/HotA-Earth-Advisor/releases)** и скачай **`HotA_Earth_Advisor.exe`**.
2. Запусти Heroes III HotA (`h3hota HD.exe`) и открой **`HotA_Earth_Advisor.exe`**.

---

## 🐍 Запуск из исходников

Требуется только стандартная библиотека **Python 3.10+** (никаких сторонних `pip`-пакетов!):

```powershell
# Графический интерфейс поверх экрана
python main.py

# Консольный режим (быстрая проверка из терминала)
python main.py --cli
python main.py --cli --hero 91 --skill 17 --depth 10
```

### Тесты
```powershell
python -m unittest discover -s tests -v
```

---

> Другие мои утилиты для Windows смотри в профиле: [@romamuravey](https://github.com/romamuravey)
