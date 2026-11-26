# Отчёт о стабилизации после P0 (Post-P0 Stabilization)

**Дата:** 23.11.2026  
**Базовая точка:** `96 passed` (отчёт P0), независимый аудит `KCD2_P0_REVIEW_2026-11-23_211516.md`.

## 1. Верификация замечаний аудита

| Замечание | Приоритет | Статус при проверке кода | Итог после этапа |
| --- | --- | --- | --- |
| UID событий выбора ответа (`event_uid` от хеша сырого JSON) | P1 | **Подтверждено** (`tools/journal_supervisor.py`: `_deterministic_event_uid` без поколения файла и байтового смещения; `choice_tailer` на `ResilientLogTailer`) | **Устранено** |
| Синхронная публикация Supervisor и тяжелое обновление Desktop | P1 | **Подтверждено** (`_write_live_events_lua` дублировал запись и вызывал `sync_game_lua_state` синхронно в основном цикле; `Desktop` каждые 500 мс вызывал полный `refresh_all()`, включая `_refresh_voices`, `_sync_game_lua` и повторную группировку) | **Устранено** |
| Холодный старт (построение индексов XML-локализаций) | P1 | **Подтверждено** (`_XML_DIALOG_CACHE` жил только в памяти; при каждом перезапуске 3 языка `Russian/Czech/English` парсились за ~6.5 с, хотя события в SpeakLog не терялись благодаря байтовому курсору) | **Ускорен (кэш на диске)** |
| Устаревший параметр `dedup_ambient` | P2 | **Подтверждено** (`tools/profile_db.py` задавал `dedup_ambient: True` по умолчанию и сохранял его в `capture_settings.json`, хотя фильтрация по ключу не используется) | **Устранено (совместимость сохранена)** |

Независимо подтверждённые в P0 пункты (восстановление SpeakLog, повторные произнесения, сбой SQLite, группировка `Джимбо` / `jimbo` по `speaker_id`) не затрагивались и сохранили работоспособность.

## 2. Изменённые файлы и суть исправлений

- [tools/speaklog_capture.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tools/speaklog_capture.py)
  - `SpeakLogCapture.__init__` параметризован `uid_prefix: str = "ev"` (по умолчанию сохранён прежний префикс `"ev"`, для выборов используется `"ch"`).
- [tools/journal_supervisor.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tools/journal_supervisor.py)
  - Добавлена функция `ingest_choice_batch(cursor, store, db, context, target_langs)`.
  - `choice_tailer` переведён с `ResilientLogTailer` на `SpeakLogCapture(..., uid_prefix="ch")`: `event_uid` выбора формируется из `(generation, byte_offset, raw_line)` с персистентным `pending` в `choice_checkpoint.json` и подтверждением позиции только после SQLite-коммита. Повторное чтение той же записи идемпотентно (включая откат/переключение профиля), а две побайтно одинаковые записи на разных смещениях получают разные UID. Статус `uncertain` / `cancelled` / `confirmed` сохранён без изменений.
  - В `sync_game_lua_state` добавлен `_write_if_changed` (пропуск записи неизменённых файлов) и поддержка предзагруженных аргументов `ev_list`, `ctx`, `groups`, `profiles`.
  - В `run_supervisor` удалён дублирующий `_write_live_events_lua`, а тяжёлая публикация `sync_game_lua_state` вынесена в коалесцирующий фоновый поток `_game_sync_worker` **после** SQLite-коммита, `acknowledge()` и записи `active_records.jsonl`.
- [desktop/app.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/desktop/app.py)
  - Интервал `sync_timer` уменьшен с `500` мс до `150` мс.
  - В `refresh_all(full: bool = True)` при инкрементальном тике (`full=False`) пропускаются `_refresh_voices()`, `_refresh_all_lang_combos()` и дублирующий `_sync_game_lua()`.
  - В `_apply_filter()` при `role_f == "all"` и пустом поиске переиспользуется `self._last_conv_groups` вместо повторного вызова `build_conversation_groups()`.
- [tools/journal_store.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tools/journal_store.py)
  - В `_get_xml_dialog_index` добавлен дисковый кэш `storage/xml_index_cache/{lang_xml}_{loc_tag}.json` с валидацией по `(st_mtime_ns, st_size)` PAK-файла (для реальных архивов > 1000 записей; тестовые мини-PAK кэш не засоряют).
- [tools/profile_db.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tools/profile_db.py)
  - `load_capture_settings()` и `save_capture_settings()` больше не задают и не записывают `dedup_ambient: True` по умолчанию; параметр помечен устаревшим и сохраняется только при явном присутствии в legacy-конфиге.
- Тесты:
  - [tests/test_dialog_choices.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tests/test_dialog_choices.py): `test_byte_identical_choice_events_get_distinct_uids_and_replay_is_idempotent`.
  - [tests/test_capture_stability_p0.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tests/test_capture_stability_p0.py): `test_sync_game_lua_state_skips_unchanged_and_desktop_incremental_keeps_selection`.
  - [tests/test_nov23_targeted_fixes.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tests/test_nov23_targeted_fixes.py): `test_deprecated_dedup_ambient_not_written_by_default`.

## 3. Результаты автоматических тестов

- Базовый прогон до правок: `python -m pytest -q` → **96 passed in 88.60s**.
- После первого этапа стабилизации: `python -m pytest -q` → **99 passed in 63.92s**.
- После исправлений по независимому аудиту `KCD2_POST_P0_INDEPENDENT_REVIEW_2026-11-23_214645.md`: `python -m pytest -q` → **104 passed in 81.01s**.

## 3a. Исправления по повторному независимому аудиту (24.11.2026)

- **P1-A + P1-B (конкурентная публикация и внешнее изменение файлов):** в [tools/journal_supervisor.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tools/journal_supervisor.py) `_write_if_changed()` защищён `_GAME_SYNC_WRITE_LOCK`, использует `_safe_atomic_write_text()` с уникальным `.tmp` (`PID` + UUID + retry) и проверяет `(st_mtime_ns, st_size)` файла перед пропуском записи (внешняя порча файла автоматически восстанавливается); `_write_game_dl_status()` также переведён на `_write_if_changed()`.
- **P1-D (скрытые ошибки и retry фонового worker):** в [tools/journal_supervisor.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tools/journal_supervisor.py) добавлен `GameSyncScheduler` с логированием (`SUPERVISOR_GAME_SYNC_RETRY`), счётчиками `failures`/`successes` и ограниченным экспоненциальным backoff-повтором без необходимости нового события в БД.
- **P1-C (повреждённые строки выбора):** в [tools/journal_supervisor.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tools/journal_supervisor.py) `ingest_choice_batch()` валидирует тип и диапазон `selected_idx` и структуру `options`, отправляет некорректные записи в `quarantine_events` без падения Supervisor и без потери соседних валидных строк.
- **P2 (два писателя `active_records.jsonl`):** в [desktop/app.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/desktop/app.py) `_write_active_records_jsonl()` уступает работающему Supervisor на основной БД и при самостоятельной записи использует `_safe_atomic_write_text()` с проверкой актуальности `_db_sync_sig`.
- **P1-E + P3 (резервная копия пользовательской SQLite и кэш):** в [tools/profile_db.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/tools/profile_db.py) добавлена `backup_user_database()` (SQLite Backup API + `PRAGMA integrity_check` + контрольное чтение) и обёртка [scripts/backup_user_data.ps1](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/scripts/backup_user_data.ps1); в [scripts/backup_kcd2_mod.ps1](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/scripts/backup_kcd2_mod.ps1) исключён пересоздаваемый `storage/xml_index_cache`.

## 4. Измерения производительности (до и после)

1. **Цикл публикации Supervisor (синтетический прогон, 300 событий SQLite):**
   - До: синхронный вызов `sync_game_lua_state` + дублирующая запись занимал `202.00 ms` (в реальной игре медиана `498 ms`), блокируя следующий `SpeakLogCapture.poll()`.
   - После: в основном цикле выполняется только `db.get_events` (~21.6 ms) + `active_records.jsonl` (~3.1 ms), а `sync_game_lua_state` вынесен в фоновый коалесцирующий поток (при неизменённых файлах пропуск за `94.88 ms` вместо `413.37 ms`).
2. **Обновление Desktop (`MainWindow.refresh_all`, offscreen Qt, 300 событий):**
   - До (`full=True`): `214.68 ms` (без `game_dir`; при подключённой игре дополнительно блокировалось на `_sync_game_lua`).
   - После (`full=False` на тике синхронизации): `133.70 ms` (убраны `_refresh_voices` `42.54 ms`, дублирующий `build_conversation_groups` и `_sync_game_lua`).
   - Интервал опроса `sync_timer`: `500 ms` → `150 ms` (ожидание обнаружения коммита в среднем снижено с ~250 мс до ~75 мс).
3. **Холодный старт XML-индексов локализаций (`Russian`, `Czech`, `English`, по 177 930 записей из реальной игры):**
   - Без дискового кэша (`ET.iterparse`): **6499.1 ms** (~6.5 с).
   - С дисковым кэшем `xml_index_cache` (повторный запуск): **1538.7 ms** (~1.54 с, ускорение в **4.2x**).

## 5. Проверки, требующие запуска KCD2

- Подтверждение реального события принятия выбора игроком в `tools/native_bridge/KCD2_JournalBridge.cpp` (сейчас неподтверждённые записи честно сохраняются как `uncertain`).
- Замер сквозной задержки от диска до отрисовки Desktop в живой игре (`experiments/09-direct-dialogue-capture`) после проведённых оптимизаций.
- Отложенные ручные проверки: переключение профиля при полностью выключенном Supervisor, ротация/удаление SpeakLog до чтения, длинный разговор 5–30 минут, длительная игровая сессия (FPS/аудио).

## 6. Оставшиеся ограничения

- Самый первый (холодный) запуск после установки или обновления `*_xml.pak` по-прежнему занимает ~6.5 с на парсинг XML для 3 языков (при этом SpeakLog-события не теряются, так как буферизуются в файле лога до чтения курсором).
- Статус выбора игрока остаётся `uncertain` до подтверждения события принятия в нативном мосте.

## 7. Рекомендуемый следующий этап (Desktop и подготовка к публичному релизу)

1. Удобство просмотра разговоров и навигация между беседами (горячие клавиши, быстрый переход к контексту/выбору).
2. Словарь и интервальное повторение реплик.
3. Переключение языков интерфейса/озвучки и управление историей (фильтрация, очистка/архивация).
4. Финальная проверка автономного `KCD2LanguageJournalDesktop.exe` на чистой Windows 11 без Python и приёмочный прогон в KCD2.
