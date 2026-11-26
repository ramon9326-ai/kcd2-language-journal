# План работ (Roadmap) — KCD2 Language Journal

Актуализация: 22.11.2026 (после аудита Фазы P0 и отказа от двухкнопочной модалки `ApseModalDialog` v0.7).
Полная спецификация интерфейса и матрица A/B/C: [docs/UI_SPEC_RU.md](docs/UI_SPEC_RU.md).

## Фаза P0 — Восстановление фактического состояния (Выполнено)
- [x] Сверка реальных файлов, процессов, SHA-256 установленных PAK, `Bin/` и `Localization/`.
- [x] Остановка осиротевших фоновых процессов `log_bridge.py` / `audio_worker.py` от прошлого сеанса.
- [x] Проверка наличия переводов тестовых ключей во всех 16 установленных `*_xml.pak` (включая `RU`, `CS`, `EN`, `PL`, `FR`, `DE`, `JA`) и исследование таблиц глифов `gfxfontlib*.gfx`.
- [x] Исправление устаревшего статуса v0.7 и обновление реестра гипотез. Отчёт: [docs/reports/11_handoff_audit.md](docs/reports/11_handoff_audit.md).

## Фаза P1 — UI-контракт и полноценный экран Language Journal (Проверено в игре владельцем)
- [x] Формализация четырёх независимых языковых сущностей (`uiLanguage`, `primaryTextLanguage`/`primaryVoiceLanguage`, `studyLanes[]`, `voiceCapabilities`) и матрицы A/B/C в [docs/UI_SPEC_RU.md](docs/UI_SPEC_RU.md).
- [x] Сборка собственного полноэкранного нативного Scaleform-элемента `Libs/UI/UIElements/LanguageJournal.xml` + `Libs/UI/LanguageJournal.gfx` (`layer="46"`, `mouseevents="1"`, `keyevents="1"`, `cursor="1"`, `events_exclusive="1"`) с встроенным векторным шрифтом `DefineFont3`. Отчёт: [docs/reports/12_phase_p1_scaleform_journal_ui.md](docs/reports/12_phase_p1_scaleform_journal_ui.md).
- [x] Одновременный показ на экране 3 независимых карточек, селекторов языков, кнопок голоса, прокрутки и открытия/закрытия по `Home`.
- [x] **КОНТРОЛЬНАЯ ТОЧКА**: Владелец проверил экран в игре (подтверждён скриншотом) и согласовал прототип UI с требованием показывать дату и время внешнего мира в ленте событий.

## Фаза P2 — Произвольная строка + оригинальное аудио (Собрано, проверено автотестами, установлено в игру)
- [x] Привязка интерфейса ко всем **62** захваченным событиям из `logs/capture_first_enriched.jsonl` (+ тест прокрутки `#99`) с постраничной прокруткой ленты (`[▲ Пред. 5]` / `[▼ След. 5]`) и отображением **даты и времени внешнего мира**.
- [x] Передача выбранного `seq` и `voiceLanguage` (`[LJBRIDGE_PLAY] seq=<N> lang=<czech|english>`, `[LJBRIDGE_STOP]`) через `lj_uiprobe.lua` и `log_bridge.py` в `audio_worker.py` для воспроизведения оригинального OGG из локальных игровых PAK-архивов. Отчёт: [docs/reports/13_phase_p2_arbitrary_line_audio.md](docs/reports/13_phase_p2_arbitrary_line_audio.md).

## Фаза P3 — Полноценная «Лента мира» и «Беседы» (Выполнено)
- [x] Классификация источников (`ambient_npc`, `hero_self`, `quick_interaction`, `conversation`, `unknown`) без потери неклассифицированных событий (`tools/journal_store.py`).
- [x] Постоянное атомарное хранилище истории между сессиями (`storage/journal_history.jsonl` + `.bak`), фильтрация по вкладкам/ролям и группировка бесед с маркировкой уверенности (`inferred`).

## Фаза P4 — Готовый управляемый плеер и LanguageRegistry (Выполнено)
- [x] Интерактивный плеер в `LanguageJournal.gfx` + `log_bridge.py` + `audio_worker.py`: шкала секунд с чёрточками, перемотка кликом в любую точку без принудительного автозапуска звука, управление клавишей `Пробел` (`Space`), `Пауза/Продолжить`, `Стоп`, `Повтор`, выбор отрезка `[A: ...s]` / `[B: ...s]` с подсветкой на таймлайне и петлёй `[A–B: ВКЛ ↻]`, переключение скорости `[1.0x / 1.25x / 0.75x]` и склейка многострочных диалогов (`load_playlist`).
- [x] `LanguageRegistry` (`tools/journal_store.py`), раздельно отслеживающий 16 текстовых `*_xml.pak` и 2 голосовых набора (`CS`, `EN`).

## Фаза P5 — Словарь, экспорт и финальная доводка (Выполнено)
- [x] Раздел «III. Словарь» с сохранением выбранных реплик и точных диапазонов `A–B` в `storage/vocabulary.json` (`os.replace` + `.bak`), статусами изучения (`new / learning / learned`) и кнопкой `[Экспорт]` для локальной выгрузки в `storage/exports/vocabulary_export.json` и `vocabulary_export.txt` (без копирования защищённых игровых аудиофайлов). Отчёт: [docs/reports/14_phases_p3_p4_p5_complete.md](docs/reports/14_phases_p3_p4_p5_complete.md).
- [x] Реальный буфер обмена Windows (`[Копировать]` → Win32 `CF_UNICODETEXT`), pitch-preserving OLA time-stretch (`0.75x/1.0x/1.25x`), супервизор жизненного цикла (`tools/journal_supervisor.py` с восстановлением после усечения `kcd.log` и живым захватом `KCD2_SoundFramework.log`) и лаунчер `Start_KCD2_Language_Journal.bat`. Итоговый аудит: [docs/reports/15_final_handoff_audit.md](docs/reports/15_final_handoff_audit.md).

## Фаза P6 — Профили, Desktop-клиент и аудит надёжности (В работе)
- [x] Единая SQLite-модель (`tools/profile_db.py`) для профилей, прохождений, сессий, событий, словаря и `.kcdlj` с сохранением иерархии прохождений и валидацией импорта.
- [x] Идентификация аудио по `event_uid` + активному `active_records.jsonl` с изоляцией кэша `audio_worker.py` и единым SQLite-источником для внутриигровых маркеров словаря/экспорта.
- [x] Сброс живой ленты по `profile_id + playthrough_id + history_generation`, расширение окна до 250 событий и передача реальной длительности аудио (`cs_dur_ms` / `en_dur_ms`).
- [x] Защита удаления голосовых пакетов для любого каталога игры (fail-closed при ошибке/недоступности `tasklist`, учёт локали cp866 и активных загрузок Steam).
- [x] Асинхронный `AudioController` в `desktop/app.py` с очередью, таймаутами и авто-восстановлением worker; добавлены `desktop/requirements.txt` и `desktop/build_desktop_exe.ps1`.
- [x] Сборка автономного `KCD2LanguageJournalDesktop.exe` через PyInstaller (`desktop/build_desktop_exe.ps1`), проверка `--audio-worker` и установщика; добавлен `native_launcher/Cargo.toml` (`cargo build --release`).
- [ ] Проверка `.exe` на чистой Windows 11 без Python и финальная ручная приёмка в запущенной KCD2.

## Планы на будущее (после 0.9.3 — новые фичи для изучения языков)
- [ ] **Экспорт словаря в Anki**: выгрузка карточек из вкладки «IV. Словарь» в `.tsv` / `.apkg` с оригинальной фразой, переводом, контекстом реплики и заметками.
- [ ] **Режим повторения и флеш-карточек**: встроенная тренировка сохранённых фраз со сменой статусов (`new` → `learning` → `learned`) и интервальным повторением.
- [ ] **Горячие клавиши для быстрого обучения**: бинды в Desktop/Overlay на повтор последней реплики, переключение языка озвучки (CS/EN) и мгновенное сохранение текущей фразы в словарь.

