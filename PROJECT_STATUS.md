# Состояние проекта KCD2 Language Journal

## Подготовка Nexus — 27.11.2026

В работе исправления версии и документов, проверка личных путей, исходников и уязвимостей. Предыдущая проверенная 0.9.3 сохранена в `desktop/release/checkpoints/0.9.3-before-nexus-20261127/`; приведённые ниже её хеши не относятся к исправленной пересборке. Реальная игровая приёмка финальной версии и согласование вложенных архивов с Nexus остаются открыты. Текущий статус — `docs/release/NEXUS_PUBLICATION_STATUS.md`.

## Предыдущая проверенная сборка 0.9.3 (27.11.2026)

- **Модульная архитектура Desktop (`desktop/`)**:
  - `desktop/app.py` сокращён с `5 543` до `895` строк.
  - Выделены `desktop/constants.py`, `desktop/widgets.py`, `desktop/audio_controller.py`, `desktop/process_ipc.py` и 7 миксинов в `desktop/mixins/` (`ui_builders.py`, `search_and_feed.py`, `conversations_tab.py`, `choices_tab.py`, `vocab_tab.py`, `settings_and_steam.py`, `audio_actions.py`).
- **Модульная архитектура ядра (`tools/`) и отвязка от `experiments/`**:
  - `audio_probe.py`, `audio_worker.py`, `log_bridge.py` перенесены в `tools/` (в `experiments/` оставлены тонкие shim-обёртки).
  - `tools/journal_store.py` (`1 731` → `742` строки): выделены `journal_constants.py`, `steam_voice_packs.py`, `platform_win32.py`, `speech_classifier.py`.
  - `tools/profile_db.py` (`2 044` → `875` строк): выделены `app_settings.py`, `db_schema.py`, `db_backup.py`, `db_vocab.py`, `kcdlj_archive.py`.
  - `tools/journal_supervisor.py` (1 653 физические строки, 1 533 непустые на 27.11.2026): используются выделенные `log_tailer.py`, `ingest_pipeline.py`, `process_guard.py`, `game_lua_sync.py`.
- **Унификация установщика (`desktop/installer/`)**:
  - Общий `Invoke-KcdHelper` вынесен в `desktop/installer/maintenance.ps1` и убран из дублей в `install_desktop.ps1` / `uninstall_desktop.ps1`.
- **Проверки и сборка `0.9.3`**:
  - Изолированный `pytest`: **163 passed, 5 deselected** (`KCDLJ_STRICT_TEST_ISOLATION=1`).
  - Конвейер `scripts/prepare_release.ps1` (`VERIFIED`): `KCD2_Language_Journal_0.9.3.zip` (SHA-256 `88d964542b34d679cac35ecf3283001eb2a362eb6f9133746d8c08b26c50a692`), `KCD2_Language_Journal_0.9.3-sources.zip` (SHA-256 `80089ceaadd3d76acddcc6e367465adaf876234430e983bcad67e45d9e1a9362`), `verify_public_beta.ps1` (**PUBLIC_BETA_VERIFICATION_OK**, A–E).

## Кандидат onedir 0.9.2-beta (26.11.2026 — готов к приёмке владельцем)

- **Финальный релизный пакет и исходники**:
  - `desktop/release/KCD2_Language_Journal_0.9.2-beta.zip` (SHA-256: `a92a9573df35c0534a0af027eeb337d178f5624c2989666a79ed2033545c9551`, 275 записи в `SHA256SUMS.txt`, включает `SBOM.json`).
  - Отдельный комплект соответствующих исходников под контролем распространителя: `desktop/release/KCD2_Language_Journal_0.9.2-beta-sources.zip` (76 829 712 байт, SHA-256: `bc51fcaddd58a3e7b780c84a4753ffa6726e1c4dbc978f40d73c58e832e080e4`, сборка через `desktop/build_corresponding_sources.ps1`).
  - Предыдущая контрольная точка сохранена в `desktop/release/checkpoints/0.9.2-beta_20261126/`.
- **Собственная `libsndfile_x64.dll` и кодеки**:
  - Исходники и сборочные материалы перенесены в `third_party/libsndfile/` (`libsndfile 1.2.2`, `libogg 1.3.5`, `libvorbis 1.3.7`, `opus 1.5.2`, `flac 1.4.3`, `-DENABLE_MPEG=OFF`, MSVC 2019 x64, CMake 4.4.5, Ninja 1.13.2).
  - Сборка из чистого окружения через `third_party/libsndfile/build_libsndfile.ps1` завершилась с кодом 0 (SHA-256 `b4404daf4222944aba42392d0a7de33b1dd04882463b5d1495e716c451f9eba4` — отличается от `c9d7690d959db1e626bbf2fd4db8d2a7a5259b414d14891c74ebee7dbfa9fe29` из-за путей/временных меток статических `.lib`, побайтовая воспроизводимость не объявляется).
  - В `desktop/build_desktop_exe.ps1` и `desktop/record_release_inventory.py` интегрирована проверенная `third_party/libsndfile/bin/libsndfile_x64.dll` с обязательной проверкой SHA-256 (`c9d7690d959db1e626bbf2fd4db8d2a7a5259b414d14891c74ebee7dbfa9fe29`). Проверена на реальных OGG KCD2 (EN/CS) через итоговый `KCD2LanguageJournalDesktop.exe --audio-worker`.
- **Shiboken 6.12.0 и диагностика `WM_CLOSE`**:
  - Воспроизводимая инструкция сборки и замены оформлена в `third_party/shiboken/README.md`.
  - Проверен тест `logs/test_shiboken_wmclose_control.py`: причина таймаута `WM_CLOSE` на обеих версиях DLL — открытое на первом старте модальное окно `KcdModalDialog` с пустым заголовком, блокирующее `WM_CLOSE` родительского `MainWindow`.
- **Установщик, восстановление и исправление UTF-8 BOM**:
  - Исправлена передача UTF-8 без BOM в `Invoke-KcdHelper` (`desktop/installer/install_desktop.ps1`) и добавлена очистка ведущего `\ufeff` в `experiments/04-player-controls/audio_worker.py`.
  - Подтверждена миграция `0.9.1-beta` -> `0.9.2-beta` с сохранением SQLite и настроек, сохранение пользовательских LGPL DLL и восстановление по журналу.
- **Итоговые проверки и автоматизация**:
  - Единый сценарий `scripts/prepare_release.ps1` (`status: VERIFIED`, код выхода `0`, `KCDLJ_STRICT_TEST_ISOLATION=1`): `pytest` (**163 passed, 5 deselected in 95.87s**, плюс read-only PAK `real_game_pak_ro`: **5 passed, 163 deselected in 21.81s**), сборка onedir и ZIP, сборка `-sources.zip`, `scripts/verify_public_beta.ps1` (**PUBLIC_BETA_VERIFICATION_OK**, A–E без Python в `PATH`).
  - 2-часовой soak (`docs/reports/soak_2h_0.9.2-beta.json`, протестированный EXE SHA-256 `a1f849225db7830f07053013ba7d99994811a1378f347fb959ee7d51bf717846`): `7 121` строк SpeakLog = `7 121` уникальных записей (`order_ok=true`, `no_duplicates=true`, `alt_profile_preserved=true`), `11` проверок реального UI (поиск + переключение профилей), `12` аудио-проб, стабильно `2` процесса, `WS` 133,39→186,72 МБ, `Private` 77,72→130,15 МБ, `handles` 967→972, `CPU` 378,62 с, `desktop_exit=0`, `ipc_exit=0`, `supervisor_stopped=true`.
  - Повторно используемые сценарии `scripts/acceptance/`: нагрузка БД 1k/10k/100k и Desktop (`load_desktop_and_db.py`), 100 циклов аудио и 100 циклов оверлея (`stress_audio_and_overlay.py`: 17,3 с и 2,76 с), границы/пути `.kcdlj` (`test_kcdlj_security_and_limits.py`).
  - В `tools/export_diagnostics.py` реализованы структурная фильтрация JSON по белому списку, редактирование имён пользователей (с пробелами/кириллицей), экранированных JSON-путей и Steam ID; добавлены `--export-diagnostics` и `--preview` в `KCD2LanguageJournalDesktop.exe` и тест `tests/test_export_diagnostics.py`.
  - В `scripts/backup_kcd2_mod.ps1` добавлен парный архив зависимостей `kcd2_mod_deps_*.zip`; проверены восстановление в чистый каталог и повторная сборка (`RESTORE_AND_REBUILD_OK`).
- **Остаётся для владельца (требует живой KCD2 / отдельного ПК)**: реальная игровая приёмка и проверка на чистой Windows x64 без Python (см. `docs/reports/RELEASE_READINESS.md`).

## Исторический снимок эксперимента onedir

Результаты этого этапа обновлены в разделе о кандидате выше.

Экспериментальная onedir-сборка создана отдельно от onefile. Пройдены полный pytest и начальные проверки запуска, аудиоворкера, закрытия Desktop и Supervisor. Переход к 0.9.2 остаётся открытым до адаптации установщика, сравнительной проверки HUD и Steam и завершения лицензирования. Результаты и ограничения — в `docs/reports/RELEASE_READINESS.md`.

## Кандидат 0.9.1-beta (25.11.2026)

- На предыдущем EXE воспроизведено окно ошибки PyInstaller при обычном закрытии с работающим Supervisor. В 0.9.1-beta Desktop, перезапущенный HUD и Supervisor используют независимый запуск. Аудиоворкер завершается с владельцем процесса. Диагностика исключений сохраняется в `%LOCALAPPDATA%\KCD2LanguageJournal\crash.log`.
- Установщик хранит предыдущие манифесты в `install_manifests`, проверяет SHA-256 и происхождение путей игровых компонентов. Удаление проверяет чтение восстановленных Steam LaunchOptions. При отсутствии Scaleform используется Desktop Overlay.
- Полный pytest — **148 passed**, код 0. Проверка установленного EXE из финального ZIP — **A–E, код 0**. Живой Steam/KCD2, чистая Windows и условия распространения LGPL остаются этапами перед публикацией.
- Версионированный ZIP, инструкции RU/EN и инвентаризация EXE находятся в `desktop/release`. Фактические проверки, контрольные суммы и условия публикации перечислены в [RELEASE_READINESS.md](docs/reports/RELEASE_READINESS.md).

## Подготовка публичной беты P1/P2 (25.11.2026)

- **Steam-интеграция и переносимость (`tools/steam_launch.py`, `desktop/app.py`, `Start_KCD2_Language_Journal_*.vbs`)**:
  - `build_wrapper_script()` формирует UTF-8 без BOM (`chcp 65001`, экранирование `%`), использует постоянный путь установленного EXE (`--steam-launch`) в frozen-режиме или `Start_KCD2_Language_Journal_Hidden.vbs` в dev-режиме, отклоняет временные пути (`_MEIPASS`, `_MEI*`, `%TEMP%`) и не блокирует запуск игры (`%*`) при ошибке/отсутствии цели.
  - `configure_steam_launch()` / `unconfigure_steam_launch()` поддерживают выбор Steam-профиля, сохраняют исходные `LaunchOptions` в `steam_launch_state.json`, распознают конфликты стороннего `%command%` без его удаления, сохраняют пользовательские правки после подключения и не используют `taskkill /F` по умолчанию.
- **Чистый старт, БД и защита от гонок (`tools/journal_store.py`, `tools/profile_db.py`, `tools/journal_supervisor.py`)**:
  - `JournalStore` стартует пустым без демо-записей и автозаполнения словаря; миграция в `MainWindow` ограничена `db_path.parent`; `locate_kcd2_game_dir()` использует `find_steam_path()`; `PRAGMA journal_mode=WAL` перенесена в `_init_schema()`.
  - Добавлены `--data-dir`, `supervisor.meta.json` (проверка времени запуска и пути процесса), 6-секундный cooldown запуска Supervisor, `--steam-launch` с сохранением выбранного `ui_mode` и живая синхронизация `lj_ui_mode.lua` для Scaleform `lj_uiprobe_p1_journal.pak`.
- **Установщик, диагностика и бандл (`tools/install_diagnostics.py`, `desktop/installer/*.ps1`, `desktop/build_release_bundle.ps1`)**:
  - Реализованы `--install-helper` CLI и панель диагностики зависимостей в **VI. Языки и настройки** (`dinput8.dll`, `KCD2_SoundFramework.asi`, `SpeakLog=1`, собственные `.asi`, Scaleform PAK).
  - Собраны `desktop/dist/KCD2LanguageJournalDesktop.exe` и релизный бандл `desktop/release/KCD2_Language_Journal_Beta` (`.zip`) с `README_BETA.md`, `THIRD_PARTY_LICENSES.md`, `SHA256SUMS.txt` и без сторонних/игровых бинарников и пользовательской БД.
  - Сценарии A, B (offline), D и E проверены скриптом `scripts/verify_public_beta.ps1` без Python в `PATH` на путях с кириллицей и пробелами (`PUBLIC_BETA_VERIFICATION_OK`).
- **Исправления ошибок пользователя (25.11.2026)**:
  - В `desktop/overlay_controller.py` добавлен пропущенный `import sys` (ошибка запуска собранного EXE).
  - В `desktop/app.py` (`ConvTreeWidget`) исправлено мгновенное повторное сворачивание при первом клике на свёрнутый жёлтый пункт выбора `choice_summary`.
- **Подробности**: см. [RELEASE_READINESS.md](docs/reports/RELEASE_READINESS.md) (включая неподтверждённые сценарии и инструкцию ручной проверки в живой KCD2).

## Эксперимент единого Desktop / Game Overlay и аудит P1/P2 (24.11.2026)

- **Единый интерфейс (`desktop/overlay_controller.py`, `desktop/app.py`)**: добавлен `OverlayController` с Win32-адаптером (поиск окна `KingdomCome.exe` по PID и пути, учёт DPI/монитора, `FramelessWindowHint | WindowStaysOnTopHint`, режимы **Компакт / Полный**, возврат в обычное окно Desktop, автоскрытие при Alt+Tab на сторонние программы, закрытие модалок по `Esc` перед скрытием оверлея и возврат фокуса KCD2).
- **CLI и единый экземпляр**: поддержаны `--desktop`, `--overlay`, `--start-hidden`, `--toggle`, `--hotkey=ctrl_alt_j|home` и `--supervisor`; повторный запуск маршрутизируется в существующее окно через `QLocalServer` / `QLocalSocket` без создания второго `MainWindow`. Добавлен `Start_KCD2_Overlay_Experiment.bat`.
- **Режим `desktop_overlay` и постоянный запуск**: `ui_mode` в `capture_settings.json` позволяет отключать публикацию Scaleform Lua/TXT в `sync_game_lua_state()`, сохраняя SpeakLog, SQLite, выбор диалога, словарь и `active_records.jsonl`. `Start_KCD2_Language_Journal_Hidden.vbs` переключён на `desktop/app.py --overlay --start-hidden`; в верхней панели добавлена кнопка `🟢 HUD` для перезапуска интерфейса без перезапуска KCD2.
- **Исправления независимого аудита и повторной приёмки (P1/P2)**:
  - строгая валидация `int` для `selected_idx` в `ingest_choice_batch()`, проверка `get_sync_signature()` до/после `get_events()` в `refresh_all()`, `--supervisor` для PyInstaller EXE, защита `audio_worker.py` в `cleanup_stale_helpers()`, отмена конкурирующего `_sync_game_lua()` при живом Supervisor, подавление Steam-модалки при `--start-hidden`;
  - `subtitle_fallback_enabled` добавлен в `load_capture_settings()` / `save_capture_settings()` (по умолчанию `False`, отключён);
  - динамический контроль глобального `Home` (`_hotkey_guard_timer` + `sync_hotkey_with_game_state()`): `Home` активен только когда KCD2 запущена и в фокусе KCD2/оверлей, и автоматически освобождается при выходе из игры (в том числе при скрытом Desktop) или переключении на сторонние приложения;
  - `OverlayController.prepare_overlay()` (с гарантированным запуском `_hotkey_guard_timer` до появления окна KCD2), строгий IPC-ответ `OK`/`ERR` без запуска второго экземпляра при существующем процессе, диагностическое логирование ошибок `focus_win32_window()` в `overlay_focus.log`, отключение `_write_game_dl_status` и лишнего `audio_worker.py` в `journal_supervisor.py` при `ui_mode="desktop_overlay"`, синхронизация `self.overlay.game_dir` и очистка `FlowLayout`/`QApplication` в `closeEvent` + `tests/conftest.py` (`exit code 0`).
- **Итоговый pytest**: **`131 passed in 86.63s (0:01:26)`**, код возврата **`0`**. Подробности в [DESKTOP_GAME_OVERLAY_EXPERIMENT.md](docs/reports/DESKTOP_GAME_OVERLAY_EXPERIMENT.md) и [RELEASE_READINESS.md](docs/reports/RELEASE_READINESS.md).

## Пост-P0 стабилизация (23.11.2026)

Выполнена верификация аудита `KCD2_P0_REVIEW_2026-11-23_211516.md` и закрыты приоритетные задачи P1/P2:
- **UID событий выбора ответа (`P1`)**: `choice_tailer` переведён на `SpeakLogCapture(..., uid_prefix="ch")` (`generation + byte_offset + raw`) с `ingest_choice_batch()`, что исключает склейку побайтно одинаковых событий выбора и сохраняет идемпотентность при повторе.
- **Задержка публикации Supervisor и Desktop (`P1`)**: тяжёлый экспорт `sync_game_lua_state` вынесен в коалесцирующий фоновый поток с пропуском неизменённых файлов; Desktop-тик ускорен до `150 мс`, `refresh_all(full=False)` пропускает повторный опрос PAK/группировку/дублирующий Lua-экспорт (`214.7 мс -> 133.7 мс` на 300 событиях).
- **Холодный старт (`P1`)**: добавлен дисковый кэш `storage/xml_index_cache` для `text_ui_dialog.xml` (`6.50 с -> 1.54 с` на 3 языках при повторном запуске).
- **Устаревший `dedup_ambient` (`P2`)**: больше не пишется по умолчанию в `capture_settings.json` (обратная совместимость сохранена).
- **Доработка по повторному аудиту (`P1-A..E`, `P2`, `P3`)**: атомарный `_write_if_changed()` с проверкой `(mtime_ns, size)` и `_safe_atomic_write_text()`, `GameSyncScheduler` с логированием и backoff-повторами, карантин повреждённых строк выбора в `ingest_choice_batch()`, устранение гонки Desktop/Supervisor за `active_records.jsonl`, `backup_user_database()` (`sqlite3.backup()` + `integrity_check`) + `scripts/backup_user_data.ps1`, исключение `storage/xml_index_cache` из `scripts/backup_kcd2_mod.ps1`.
- **Итоговый pytest**: **104 passed in 81.01s**. Подробности в [POST_P0_STABILIZATION.md](docs/reports/POST_P0_STABILIZATION.md).

## Стабилизация захвата P0 (23.11.2026)

Убрана фильтрация произнесённых реплик по ключу локализации. SpeakLog теперь различает записи по положению в источнике, сохраняет контекст незавершённого пакета и подтверждает позицию после записи. При принудительной остановке тестового Supervisor в живой KCD2 восстановлены 118 из 118 записей, в контрольном окне сохранены 255 из 255 без лишних строк. На 31 видимой реплике Desktop медиана 749 мс, p95 1 682 мс. Исправлено разбиение Джимбо по русской и латинской подписи для одного ID персонажа. Игровая проверка шла в отдельном тестовом профиле. Итоговый pytest: 96 прошли. Подробности в [отчёте P0](docs/reports/CAPTURE_STABILITY_P0.md).

## Актуальный статус (23.11.2026 — закрытие P0/P1 замечаний независимого аудита)

* **Исправлено по аудиту от 23.11.2026 18:45:**
  * **P0-1 (`.kcdlj` `choice_options_json`)**: `import_profile_kcdlj()` в `tools/profile_db.py` теперь сохраняет `choice_options_json` с валидацией структуры во всех режимах (`new`, `merge`, `replace`).
  * **P0-2 (`append_event()` `session_id`)**: `JournalDatabase.append_event()` принимает явный `session_id`, проверяет принадлежность `(session_id, profile_id, playthrough_id)` в одной транзакции и при отсутствии `session_id` берёт сессию целевого профиля/прохождения (никогда не подставляет чужую активную сессию); при несовпадении выбрасывает `sqlite3.IntegrityError` для перевода в карантин.
  * **P0/P1-3,4 (повтор пакетной записи SpeakLog и `choice_lines`)**: в `tools/journal_supervisor.py` добавлены детерминированные `event_uid`, `flush_event_batch()` и очереди `pending_sfw_batches` / `pending_choice_batches` — временная ошибка SQLite на N-й строке повторяется в том же процессе с исходным контекстом без потери строк, без дублей и без преждевременного сдвига checkpoint.
  * **P1-5 (неопределённость выбора)**: `journal_supervisor.py` больше не помечает неподтверждённый перехват `lj_dialog_choices.jsonl` как `confirmed` (ставит `uncertain` или `cancelled` при отсутствии явного подтверждения). Требуется ручная проверка в живой KCD2 для подтверждения события принятия в `KCD2_JournalBridge.cpp`.
  * **P1-6 (`resolve_choice_options`)**: убрана жёсткая привязка к `Russian`; автоопределение языка по установленным `*_xml.pak` + фиксация неоднозначных ключей (`key_ambiguous`).
  * **P1-7 (`link_pending_choice_to_event`)**: привязка ограничена текущей `session_id`, временным окном (`<= 120s`) и несвязанными неотменёнными выборами.

## Предыдущий статус (22.11.2026 — завершение Фаз P0–P5 и финальная доводка v1.3-final)

* **Окружение и игра**: Установлена KCD2 `1.5.6-15693-release_1_5` (Steam build `23914554`) в `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2`. Оригинальные PAK и сохранения не изменялись.
* **Языковые ресурсы**:
  * Локально установлены **16 текстовых пакетов** (`Localization/*_xml.pak`: RU, CS, EN, PL, FR, DE, IT, ES, PT, UK, TR, VI, JA, KO, ZH-S, ZH-T). Проверено наличие переводов захваченных ключей во всех 16 архивах.
  * Локально установлены **2 голосовых пакета**: чешский (`czech-part0..4.pak`, `IPL_czech.pak` + резервная копия в `local_voice_cache/czech/`) и английский (`english-part0..3.pak`, `IPL_english.pak`). Озвучка других языков локально не установлена; русская озвучка официально отсутствует.
* **Перехват речи**: С разрешения владельца установлены Ultimate ASI Loader 10.0.4 (`dinput8.dll`) и Sound Framework 1.4.0 (`KCD2_SoundFramework.asi`). В первом игровом сеансе перехвачено 62 голосовых события (60 уникальных ключей, 18 временных адресов говорящих, включая диалоговые и фоновые реплики); все 62 сопоставлены с текстами RU/CS/EN и путями OGG CS/EN в `logs/capture_first_enriched.jsonl`. Постоянные ID NPC и автоматические границы бесед ещё не доказаны.
* **Аудиоплеер и мост**:
  * `experiments/04-player-controls/audio_worker.py` декодирует оригинальные OGG из локальных PAK в память и воспроизводит через Windows WaveOut (`load`, `play`, `pause`, `resume`, `seek`, `stop`, `status`). Владелец подтвердил на слух CS и EN во время игровой паузы и в главном меню без переключения глобального языка игры.
  * `experiments/05-game-bridge/log_bridge.py` связывает маркеры в `kcd.log` с `audio_worker.py`. Добавление строки `[LJBRIDGE_TEST] FLUSH` устранило буферизацию лога. Осиротевшие процессы от прошлого сеанса очищены при аудите P0.
* **Внутриигровой интерфейс (UI)**:
  * **Итог проб v0.2–v0.7 (`ApseModalDialog`)**: Клавиша `Home` успешно открывает и закрывает окно в главном меню и в игре, а клики мыши вызывают воспроизведение CS и EN через мост. Однако направление со штатной двухкнопочной модалкой `ApseModalDialog.OpenQuestionDialog` **официально отклонено**: в v0.6 циклическая замена `RU→CS→EN` нарушала требование одновременного показа строк, а в v0.7 вывод CS и EN на две кнопки модалки привёл к обрезанию текста и смешению с системными подсказками (`Ч`, `Esc`), кроме того, из-за отсутствия `cursor="1"` и `events_exclusive="1"` возникали конфликты с клавишами `Enter` (инвентарь) и `Ч` (лошадь).
  * **Реализация Фаз P1–P5 (`v1.3-final`, собрана, протестирована и установлена в игру)**: Собственный полноэкранный нативный Scaleform-элемент `Libs/UI/UIElements/LanguageJournal.xml` + `Libs/UI/LanguageJournal.gfx` (`layer="46"`, `mouseevents="1"`, `keyevents="1"`, `cursor="1"`, `events_exclusive="1"`), упакованный в `Mods/lj_uiprobe/Data/lj_uiprobe.pak` (`134 025` байт, `SHA-256: D3C256C1703AC942A1B993E6E412C61ECB482F7E1BB9E63C6F3BA8319CA76C3B`, манифест `SHA-256: 322B846B2961476D3C760CCDF56E1D64DBBA0FE4511D4F050DA7B1C8D79B8B2A`).
  * В `LanguageJournal.gfx` встроен векторный шрифт `DefineFont3` (`JournalFont`, 738 глифов: кириллица `RU`, латиница с диакритикой `CS/PL/FR/DE`, японский `JA`, иконки плеера). Включены все **62** реальных события (из `storage/journal_history.jsonl` или `capture_first_enriched.jsonl`) + 8-строчный плейлист `#99`, рабочая фильтрация по вкладкам и ролям, **дата и время внешнего мира**, интерактивный таймлайн со шкалой секунд, перемотка без автозапуска, управление по клавише **`Пробел` (`Space`)**, выбор и сохранение отрезка **`A–B`** с подсветкой и петлёй, pitch-preserving OLA time-stretch **`0.75x / 1.0x / 1.25x`**, копирование карточки в буфер обмена Windows (`[Копировать]`), атомарный словарь/экспорт JSON/TXT (`tools/journal_store.py`), устойчивый супервизор (`tools/journal_supervisor.py`) и лаунчер `Start_KCD2_Language_Journal.bat`.
  * Все **12 автотестов** (`test_audio_worker.py`, `test_log_bridge.py`, `test_p1_journal_ui.py`, `test_p3_p5_journal_store.py`) проходят (`OK`). Подробный аудит — в [отчёте 15](docs/reports/15_final_handoff_audit.md).

---

## Историческая хроника экспериментов (21–22.11.2026)

1. **Инвентаризация и кэш озвучек (отчёты 00–04)**:
   * Подтверждена загрузка Lua-мода `Mods/kcd2_lj_probe` (`modid: kcd_lj_probe`).
   * Скачанный владельцем через консоль Steam чешский depot `1771305` (build `23914554`) сохранён с проверкой SHA-256 в `local_voice_cache/czech/` (`tools/retain_voice_packs.py`) и установлен в игру (`tools/install_czech_voice.py`) параллельно с английскими голосовыми PAK. Игра распознаёт `Audio languages available: english,czech`.
2. **Подготовка и первый перехват речи (отчёты 05–07)**:
   * Проверены по SHA-256 и установлены `dinput8.dll` и `KCD2_SoundFramework.asi` (`logs/soundframework_install.jsonl`).
   * Скрипты `tools/parse_speaklog.py` и `tools/enrich_speaklog.py` разобрали и обогатили 62 реальных голосовых события.
   * Проверена команда `sfw_say`: зависит от глобального языка игры и останавливается на паузе.
3. **Независимое аудио и диагностический мост (отчёты 08–10)**:
   * Созданы `audio_probe.py`, `audio_worker.py` и `log_bridge.py` + мод `Mods/ljbridgeprobe` (`SHA-256: 3790B5B4FAF0B8825D5082FF6BB475C33A41E627552C2D24CD8693A6F4E3C1A2`).
   * Исследована и устранена задержка буферизации `kcd.log` с помощью маркера `FLUSH` и кэширования декодированных PCM-буферов в `audio_worker.py`.
4. **Исследование UI и пробы v0.1–v0.7 (исследование UI и `experiments/06..08`)**:
   * Проверены `hud.ShowInfoText`, `ApseModalDialog.OpenInfoDialog`, `ApseModalDialog.OpenQuestionDialog` и привязка клавиши `Home` (`lj_journal_toggle`).
   * Трассировка `WHGame.dll` в Ghidra (`analysis/ghidra/apse_callback_trace.md`) показала, что команды `open_apse_questlog`/`map`/`codex` вызывают внутренний C++ диспетчер с константами `10`/`6`/`7`, не предоставляя открытого Lua API для вставки кнопки после «Кодекс».
   * Сборка v0.7 (`SHA-256: D3656849339085E2C131C8910CC11195D86587810DB5AC962A532F38033A3B0C`) проверена владельцем в главном меню: звук CS/EN работал, но интерфейс двухкнопочной модалки обрезал строки и был забракован.
