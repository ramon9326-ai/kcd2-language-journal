# KCD2 Language Journal — Аудит и план следующей фазы (22.11.2026)

## 1. Фактический read-only аудит диска (Windows)

Замер выполнен без изменения или удаления файлов:

| Компонент | GiB | MiB | Файлов | Статус | Путь |
|---|---:|---:|---:|---|---|
| Проект (целиком) | 9.90 | 10,138.2 | 319 | ok | `D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod` |
| Резерв голосов (`local_voice_cache`) | 8.78 | 8,988.2 | 7 | ok | `...\KCD2 mod\local_voice_cache` |
| История и словарь (`storage`) | 0.00 | 0.1 | 9 | ok | `...\KCD2 mod\storage` |
| Логи (`logs`) | 0.00 | 0.1 | 69 | ok | `...\KCD2 mod\logs` |
| Резервные копии (`backups` внутри проекта) | — | — | 0 | не найден | Внешние ZIP в `P:\Other\Backups\Проекты\KCD2 mod` |
| Локализация игры (`Localization`) | 41.37 | 42,364.6 | 47 | ok | `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Localization` |
| Установленный мод (`Mods\lj_uiprobe`) | 0.00 | 0.2 | 8 | ok | `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe` |
| Steam depot (`C:`) | 14.21 | 14,546.0 | 9 | ok | `C:\Program Files (x86)\Steam\steamapps\content\app_1771300` |
| Steam depot (`D:`) | — | — | 0 | не найден | `D:\SteamLibrary\steamapps\content\app_1771300` |

*(Размеры подпапок проекта перекрываются с «Проект (целиком)» и не суммируются.)*

---

## 2. Матрица требований

| Требование (из `KCD2_LANGUAGE_JOURNAL_NEXT_PHASE_RU.md`) | Статус | Путь к коду | Доказательство / замечание |
|---|---|---|---|
| **P0-1** Безопасное удаление выбранной озвучки (allowlist, проверка игры/блокировки, dry-run, подтверждение, журнал `voice_ops.jsonl`) | Частично → **в работе (P0)** | `tools/journal_store.py::remove_voice_pack`, `experiments/08-core-dialogue-slice/build_p1_journal.py` | Было `unlink()` без `dry_run`, без проверки `KingdomCome.exe` и без журнала операций. |
| **P0-2** Разделение «удалить озвучку / очистить кэш приложения / очистить выбранный Steam-depot» | Частично → **в работе (P0)** | `tools/journal_store.py::clear_steam_depot_cache`, `experiments/05-game-bridge/log_bridge.py` | Было `rmtree()` по всем `VOICE_DEPOT_IDS` одной кнопкой. |
| **P0-3** Запрет безусловного `shutil.move()` из Steam depot в цикле 1.5с; транзакционный импорт с валидацией и откатом | Частично → **в работе (P0)** | `tools/journal_supervisor.py`, `tools/journal_store.py::import_steam_content_depots` | Было автоперемещение каждые 1.5с; нужно разделение `detect_ready_steam_depots` и явный транзакционный импорт. |
| **P1-6** Статус `installed` / `partial` / `missing` (не по одному `part0.pak`) | Частично → **в работе (P0)** | `tools/journal_store.py::get_voice_pack_status` | Было `installed = len(paks) > 0`. |
| **P1-1** Убрать `seq <= 62` и fallback на `seq=1` в `emitPlaybackMarker` | Нет → **P1** | `experiments/08-core-dialogue-slice/build_p1_journal.py:2735` | `elseif seqNum and seqNum >= 1 and seqNum <= 62 then`. |
| **P1-2** Живые события в UI без пересборки `.pak` | Частично → **P1** | `tools/journal_supervisor.py`, `experiments/08-core-dialogue-slice/build_p1_journal.py` | `fc_appendLiveEvent` и `lj_live_events.lua` добавлены, требуется проверка и отвязка от `seq <= 62`. |
| **P1-3** Полноценный экран бесед (сессия → беседа → реплики) | Частично → **P3** | `tools/journal_store.py::group_conversations` | Группировка по `scene_group` + `max_gap_seconds` и адресная пропагация готовы; в UI пока плоский список. |
| **P1-4** Словарь отдельных слов/выражений + заметки + несколько карточек на реплику | Частично → **P3** | `tools/journal_store.py::save_to_vocabulary` | Пока сохраняет всю реплику; нужно выделение фрагмента и пользовательский перевод/заметка. |
| **P1-5** Истинная позиция аудиодвижка + A–B в движке + лимит ОЗУ по байтам | Частично → **P3/P4** | `experiments/04-player-controls/audio_worker.py` | Кэш сейчас ограничен 24 клипами, позиция в UI считается таймером. |
| **P2** Независимые профили, прохождения, сессии, очистка с резервом, миграция, экспорт/импорт `.kcdlj` | Нет → **P2** | `tools/journal_store.py` | Необходимо добавить `ProfileManager` / SQLite + `.kcdlj` ZIP-пакет. |
| **P4** Самостоятельный Windows Desktop (PySide6) без запущенной игры | Нет → **P4** | `desktop/` (планируется) | Переиспользует единую базу, `GameResourceLocator` и `audio_worker.py`. |
| **P5** Steam Workshop + отдельный Desktop-установщик с ярлыком по согласию | Частично → **P5** | `native_launcher/` | Нативный `version.dll` уже готов; нужен установщик Desktop и инструкция Workshop. |

---

## 3. План реализации по этапам

- **Этап P0 (текущий):** безопасный менеджер озвучек (`remove_voice_pack` с `dry_run`/подтверждением/проверкой запущенной игры/журналом `voice_ops.jsonl`, разделение 3 команд очистки, отказ от слепого авто-`shutil.move` в цикле, точный статус `installed`/`partial`/`missing`) + unit-тесты на все сценарии приёмки.
- **Этап P1:** снятие `seq <= 62`, честная ошибка `NOT_FOUND`/`AUDIO_MISSING` вместо fallback на `seq=1`, автотесты для `seq=63, 64, 1000`.
- **Этап P2:** профили, прохождения, сессии, SQLite-индекс + миграция `journal_history.jsonl`/`vocabulary.json`, безопасная очистка диалогов, переносимый `.kcdlj` экспорт/импорт.
- **Этап P3:** доработка UI (динамические карточки, скролл колёсом, поиск, иерархия бесед, словарь слов/заметок, байтовый лимит кэша в `audio_worker.py`).
- **Этап P4:** KCD2 Language Journal Desktop (Windows, PySide6, без запущенной KCD2).
- **Этап P5:** упаковка установщика Desktop, опциональный ярлык, документация Steam Workshop.
