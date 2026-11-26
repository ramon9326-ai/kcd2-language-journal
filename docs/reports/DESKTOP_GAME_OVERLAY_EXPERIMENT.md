# Эксперимент единого Desktop / Game Overlay для KCD2 Language Journal

## 1. Изученная архитектура
Проанализированы ключевые точки запуска, хранения данных и игрового моста:
- `desktop/app.py`: единое окно `MainWindow` (PySide6 / Qt 6, 6 вкладок: *I. Лента мира*, *II. Беседы*, *III. Выбор диалога*, *IV. Словарь*, *V. Профили и перенос*, *VI. Языки и настройки*), встроенный `AudioController` -> `experiments/04-player-controls/audio_worker.py`, автозапуск `tools/journal_supervisor.py` и чтение `tools/profile_db.py` (`journal.db`).
- `tools/journal_supervisor.py`: захват `SpeakLog` + `lj_subtitles.jsonl` + `lj_dialog_choices.jsonl`, обогащение и публикация `sync_game_lua_state()` через `GameSyncScheduler`.
- `native_launcher/src/lib.rs`: `version.dll` proxy с `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` для фонового Supervisor (Desktop-приложение намеренно не помещается в этот Job Object, чтобы могло жить после закрытия KCD2).
- `experiments/08-core-dialogue-slice/source_p1/Scripts/Mods/lj_uiprobe.lua`: привязка `bind 'home' lj_journal_toggle` -> `LJUIProbe.ToggleDialog()`.

## 2. Выбранный механизм открытия окна
Реализован внешний контроллер режима без внедрения Qt или графических хуков в адресное пространство игры:
- Новый модуль `desktop/overlay_controller.py` (`OverlayController` + Win32-адаптер):
  - Поиск реального окна KCD2 строго по `PID` и пути исполняемого файла `KingdomCome.exe` (`OpenProcess` + `QueryFullProcessImageNameW` + `EnumWindows`), а не только по заголовку окна.
  - Определение целевого монитора (`QGuiApplication.screenAt`) и пересчёт физических Win32-координат в логические Qt-координаты с учётом `devicePixelRatio` (DPI).
  - Безрамочное окно поверх игры через штатные флаги Qt (`Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint`).
  - Два размера оверлея: **Компакт** (~82%×84% по центру окна игры) и **Полный** (по границам окна/монитора игры).
  - Регистрация глобальной горячей клавиши через `RegisterHotKey` + `MOD_NOREPEAT` + `QAbstractNativeEventFilter` (`WM_HOTKEY`). Временная комбинация по умолчанию — `Ctrl+Alt+J` (чтобы не конфликтовать с `Home` в Scaleform), с поддержкой `--hotkey=home` (при активации `Home` проверяется, что в фокусе KCD2 или сам оверлей; сторонние программы не перехватываются).

## 3. Реализация переключения режимов и единый экземпляр
- В `desktop/app.py` добавлены параметры запуска `--desktop`, `--overlay`, `--start-hidden`, `--toggle`, `--hotkey=ctrl_alt_j|home`, а также `--supervisor` (для автономного EXE). Обычный запуск без флагов и `--audio-worker` полностью сохранены.
- Реализован единый экземпляр приложения через `QLocalServer` / `QLocalSocket` (`KCD2_Language_Journal_Desktop_SingleInstance_v1`): повторный вызов передаёт команду (`show_overlay` / `show_desktop` / `toggle_overlay`) уже запущенному процессу без создания второго `MainWindow`, второго `Supervisor` и второго `AudioController`.
- При переключении в `Desktop Mode` (`show_desktop`) восстанавливаются исходные `windowFlags`, геометрия и состояние развёрнутости окна.
- В скрытом состоянии (`not isVisible()`) `MainWindow._on_db_sync_tick()` пропускает лишние обновления UI и мгновенно дочитывает изменения при открытии (`on_overlay_shown()`).

## 4. Подтверждённые способы управления паузой
- Проверены локальные материалы и структура установки KCD2 (`Tools/modding/docs/script_bind/script_bind.zip` в текущей установке отсутствует): официальный открытый Lua API для программной постановки/снятия системной паузы игры не подтверждён (а `events_exclusive="1"` у Scaleform-элемента не гарантирует остановку симуляции без внутреннего C++-обработчика). Принудительная приостановка процесса Windows не применяется.
- **Решение этапа**: штатный режим ручной паузы (`pause_mode="manual"`, пользователь ставит паузу клавишей `Esc` в KCD2 и вызывает оверлей). При этом в `OverlayController` реализована строгая модель владения паузой (`user_paused` vs `overlay_paused`): оверлей никогда не снимает паузу, поставленную пользователем.

## 5. Результаты Home/Esc и восстановления фокуса
- `Esc` в `MainWindow` привязан к `OverlayController.handle_escape()`: сначала закрывает активный `popup` или модальный диалог (`QApplication.activePopupWidget()` / `activeModalWidget()`), и только затем скрывает оверлей и возвращает фокус окну KCD2 (`focus_win32_window`).
- Таймер Alt+Tab (`250 мс`) отслеживает смену активного процесса: при переключении пользователя на стороннее окно оверлей автоматически скрывается без принудительного возврата фокуса игре.
- При скрытии оверлея останавливается только учебная озвучка (`audio.stop()`), не завершая процесс `audio_worker.py` и не сбрасывая вкладку, беседу, поиск, языки и настройки плеера.

## 6. Проверка шести вкладок и аудио
- Все 6 вкладок используют единый существующий `MainWindow` без дублирования виджетов; состояние вкладок, поиск, языковые ряды и плеер сохраняются при многократном скрытии и показе (подтверждено автотестами).
- Передача в реальной игре (30 циклов открытия/скрытия поверх оконного, безрамочного и эксклюзивного полноэкранного режимов KCD2, проверка всех 6 вкладок и замера RAM/CPU/FPS) требует живого прогона пользователем.
  - *Ограничение*: в эксклюзивном полноэкранном режиме DirectX внешнее окно Qt не может отображаться поверх игры без графических хуков; для эксперимента рекомендуется безрамочный оконный режим (Borderless) или оконный режим.

## 7. Отключение избыточной публикации Scaleform
- В `tools/profile_db.py` (`load_capture_settings`/`save_capture_settings`) и `tools/journal_supervisor.py` (`sync_game_lua_state`) добавлен обратимый режим `ui_mode`: `"classic_scaleform"` (по умолчанию) и `"desktop_overlay"`.
- В режиме `"desktop_overlay"` отключается только генерация Scaleform-файлов `lj_dl_status.lua/.txt` и `lj_live_events.lua/.txt`. SpeakLog, SQLite, checkpoint, субтитры, выбор диалога, определение говорящих, профили, словарь и `active_records.jsonl` продолжают работать полностью.

## 8. Исправленные замечания независимого аудита (Раздел 9)
- **P1 (`selected_idx` OverflowError)**: `ingest_choice_batch()` в `tools/journal_supervisor.py` теперь принимает только строгий `int` (`not bool`, не `float` вроде `1e309`/`1.5`), отправляя некорректные записи в `quarantine_events` без потери соседних событий.
- **P1 (согласованность снимка Desktop)**: `MainWindow.refresh_all()` проверяет `get_sync_signature()` до и после `get_events()` (до 3 повторов), не помечая устаревший список актуальным при конкурентной записи.
- **P1 (автономный EXE)**: в `desktop/app.py` добавлен `--supervisor`; `_ensure_supervisor_running()` при `sys.frozen` запускает `[sys.executable, "--supervisor"]` вместо несуществующего внешнего `python`.
- **P2 (конкурирующая публикация)**: `MainWindow._sync_game_lua()` уступает запись `sync_game_lua_state` живому Supervisor на основной БД.
- **P2 (очистка фоновых процессов)**: `cleanup_stale_helpers()` больше не завершает `audio_worker.py` по совпадению имени скрипта, защищая действующий плеер Desktop.
- **P2 (Steam-приглашение на старте)**: `_prompt_steam_hook_on_startup()` подавляется при `--start-hidden` и старте в `--overlay`.

## 9. Инструкция запуска эксперимента
1. Запустите KCD2 (в режиме **Без рамок / Borderless** или **Оконном**).
2. Запустите `Start_KCD2_Overlay_Experiment.bat` (или `python -X utf8 desktop\app.py --overlay --start-hidden`).
3. Поставьте игру на паузу (`Esc`), затем нажмите **`Ctrl+Alt+J`** для открытия/скрытия оверлея (кнопка **`Оверлей / В окно`** и **`Компакт / Полный`** в шапке позволяют переключать режимы прямо в окне).
4. Для проверки клавиши `Home` (после теста `Ctrl+Alt+J`): `python -X utf8 desktop\app.py --overlay --start-hidden --hotkey=home`.

## 10. Результаты тестов и рекомендация
- **Автоматические тесты**: `tests/test_overlay_experiment.py` (17 уникальных тестов, без дубликатов) + полный набор тестов проекта `python -m pytest -q`: **`129 passed in 123.71s (0:02:03)`**, код возврата **`0`** (исправлена очистка `FlowLayout` / `QApplication` при завершении через `MainWindow.closeEvent` + `tests/conftest.py`).
- **Исправления повторной приёмки**:
  - `subtitle_fallback_enabled` добавлен в `load_capture_settings()` / `save_capture_settings()` (по умолчанию `False`, отключён);
  - `sync_hotkey_with_game_state()` и `_hotkey_guard_timer` освобождают `Home` при переключении на сторонние приложения и после выхода из KCD2 (включая скрытый Desktop);
  - `OverlayController.prepare_overlay()` переводит открытый Desktop в скрытый игровой режим с активным `Home`;
  - `_send_single_instance_command()` проверяет явный `OK` и не запускает второй экземпляр при `ERR`/таймауте;
  - `focus_win32_window()` проверяет `GetForegroundWindow() == hwnd` и пишет диагностику `last_focus_ok` / `last_focus_reason` без агрессивного перехвата фокуса.
- **Живые проверки в KCD2** (требуют действий пользователя): 30 циклов открытия/скрытия в Borderless/Windowed/Fullscreen, замеры RAM/CPU/FPS в скрытом и открытом виде, живое переключение всех 6 вкладок и аудио.
- **Рекомендация**: **сохранить Scaleform как резервный вариант на период живых испытаний, но развивать `Desktop / Game Overlay` как основную единую кодовую базу интерфейса** — он сразу даёт все 6 вкладок, SQLite-историю, словарь, группировку бесед, выбор диалога и аудиоплеер без дублирования UI.
