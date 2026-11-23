# Отчёт 15: Финальный независимый аудит передачи проекта KCD2 Language Journal (`v1.3-final`)

Дата: **22.11.2026**  
Рабочая директория: `D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod`  
Установленная игра: `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2` (версия `1.5.6-15693-release_1_5`, Steam build `23914554`)

---

## 1. Назначение документа

Настоящий отчёт фиксирует итоговое состояние всех фаз (`P0`–`P5` + финальная доводка жизненного цикла помощника, буфера обмена Windows и pitch-preserving OLA time-stretch) с чётким разграничением уровней доказательности:
1. **Статически / по хэшам проверено** — состав PAK, XML, шрифты `DefineFont3`, SHA-256.
2. **Автоматический тест (`unittest`)** — проверка логики в `AS2VM`, `audio_worker.py`, `log_bridge.py`, `journal_store.py`, `journal_supervisor.py`.
3. **Запущено в KCD2 / подтверждено владельцем** — живое окно в игре на `layer 46`, реальная озвучка CS/EN, скриншоты владельца.
4. **Новые возможности после последнего игрового сеанса (ожидают живой проверки)** — реальный буфер обмена ОС Windows (`[Копировать]`), OLA time-stretch без сдвига тона, запись точного диапазона `A–B` в `vocabulary.json` и супервизор `tools/journal_supervisor.py`.

---

## 2. Таблица фактического статуса фаз (`P0`–`P5`)

| Фаза | Содержание | Фактический статус и уровень доказательств | Ключевые артефакты |
|---|---|---|---|
| **P0** | Аудит среды, чистка зависших процессов, инвентаризация 16 текстовых и 2 голосовых PAK, фиксация провала `v0.7` (`ApseModalDialog`) | **Выполнено и подтверждено** | `docs/reports/11_handoff_audit.md`, `PROJECT_STATUS.md`, `ROADMAP.md` |
| **P1** | Спецификация 4 независимых языковых сущностей + собственный Scaleform экран `LanguageJournal.gfx` (`layer="46"`, `events_exclusive="1"`, встроенный `DefineFont3` 738 глифов: RU/CS/EN/PL/FR/DE/JA) | **Выполнено и подтверждено владельцем в KCD2 со скриншотами** | `docs/UI_SPEC_RU.md`, `docs/reports/12_phase_p1_scaleform_journal_ui.md`, `LanguageJournal.gfx`, `LanguageJournal.xml` |
| **P2** | Произвольная реплика из 62 перехваченных записей (+ 8-строчный плейлист `#99`), дата и время внешнего мира, воспроизведение реального OGG (`CS`/`EN`) из PAK для выбранного `seq` | **Выполнено и подтверждено владельцем в KCD2 + `kcd.log` (`BRIDGE_PLAY seq=...`)** | `experiments/08-core-dialogue-slice/build_p1_journal.py`, `log_bridge.py`, `audio_worker.py`, `docs/reports/13_phase_p2_arbitrary_line_audio.md` |
| **P3** | Атомарное хранилище `JournalStore` (`storage/journal_history.jsonl` + `.bak`), сохранение неклассифицированных событий (`source_kind="unknown"`), группировка бесед (`inferred`), фильтры и вкладки, живой захват из `KCD2_SoundFramework.log` | **Выполнено и проверено автотестами (`test_p1_journal_ui.py`, `test_p3_p5_journal_store.py`) + вкладки/фильтры подтверждены на скриншоте владельца** | `tools/journal_store.py`, `tools/journal_supervisor.py` |
| **P4** | Интерактивный плеер (шкала секунд с чёрточками, клик перемотки без автостарта, `Пробел`, Пауза/Стоп/Повтор, интервал `A–B` с подсветкой и петлёй, скорость `0.75x/1.0x/1.25x` с OLA time-stretch без сдвига тона), `LanguageRegistry`, устойчивый супервизор жизненного цикла | **Таймлайн, `A–B`, пауза/продолжить подтверждены в игре; OLA time-stretch (0.75x/1.25x) и `journal_supervisor.py` проверены автотестами (`12/12 OK`) и ожидают слухового теста** | `experiments/04-player-controls/audio_worker.py`, `tools/journal_store.py`, `tools/journal_supervisor.py`, `Start_KCD2_Language_Journal.bat` |
| **P5** | Раздел «III. Словарь» с сохранением выбранного интервала `A–B`, копирование карточки в буфер обмена Windows (`CF_UNICODETEXT`), экспорт в JSON/TXT (без копирования `.ogg`) | **Переключение вкладки/сохранение проверены в игре; сохранение точного `A–B`, Win32-буфер обмена и JSON/TXT-экспорт проверены автотестами** | `tools/journal_store.py`, `experiments/05-game-bridge/log_bridge.py`, `build_p1_journal.py` |

---

## 3. Реестр гипотез (`H0`–`H10`) — итоговая сверка

| ID | Гипотеза | Итоговый статус | Основание / ограничения |
|---|---|---|---|
| **H0** | Доступность 16 текстовых и 2 голосовых PAK локально | **Подтверждена** | Проверено инспекцией `Localization/`: 16 `*_xml.pak` и 2 голосовых набора (`CS`, `EN`). `LanguageRegistry` честно разделяет текст и озвучку. |
| **H1** | Перехват реальной речи игры и открытого мира | **Частично подтверждена (ограничение движка)** | Sound Framework `SpeakLog` перехватил 62 события (60 ключей, 18 эфемерных адресов `speaker`). Постоянные ID персонажей и 100% полнота кат-сцен без хука на геймплейный ID NPC не доказаны; события без говорящего честно помечаются `speaker_unresolved=True` / `source_kind="unknown"`. |
| **H2** | Точное сопоставление оригинальных текстов по ключу | **Подтверждена** | 62/62 события сопоставлены с RU/CS/EN (`capture_first_enriched.jsonl`), выборка проверена во всех 16 `*_xml.pak`, вкл. PL/FR/DE/JA. |
| **H3** | Воспроизведение через игровой `sfw_say` | **Ограничена (заменена внешним плеером)** | `sfw_say` привязан к глобальному языку игры и не работает на паузе — для многоязычного журнала на паузе непригоден. |
| **H4** | Независимый выбор языка аудио для одной реплики | **Подтверждена владельцем в игре** | Декодирование оригинального `.ogg` прямо из `czech-part*.pak` / `IPL_czech.pak` / `english-part*.pak` / `IPL_english.pak` в памяти без переключения языка KCD2. |
| **H5** | Работа в главном меню и во время игровой паузы | **Подтверждена владельцем в игре** | Нативный `LanguageJournal.gfx` (`layer 46`, `events_exclusive="1"`) и внешний `audio_worker.py` работают на паузе и в главном меню. |
| **H6** | Пауза, перемотка, повтор, `A–B` и скорость | **Подтверждена (кроме слуховой проверки OLA)** | Пауза/продолжить, перемотка по шкале, `A–B`, 8-строчный плейлист подтверждены в игре и/или тестами; OLA time-stretch (20 ms треугольные окна Bartlett + WSOLA) проверен в `test_04`. |
| **H7** | Собственный многоязычный экран вместо модалки `ApseModalDialog` | **Подтверждена владельцем в игре (со скриншотами)** | `LanguageJournal.gfx` отображает 3 одновременные карточки, 7 языков (вкл. кириллицу, чешскую/польскую диакритику и японский CJK через встроенный `DefineFont3`), 4 языка UI. |
| **H8** | История между сессиями и разделение Лента / Беседы | **Реализована и проверена автотестами** | `JournalStore` (`storage/journal_history.jsonl` + `.bak`) и `ResilientLogTailer` на `KCD2_SoundFramework.log`. |
| **H9** | Диапазоны `A–B` и статусы словаря | **Подтверждена в игре / автотестах** | Выделение `A–B` на таймлайне подтверждено скриншотом; передача `seq:status:a:b` в `vocabulary.json` проверена автотестами. |
| **H10** | Локальный экспорт и буфер обмена без копирования `.ogg` | **Реализована и проверена автотестами** | `copy_text_to_windows_clipboard` (Win32 `CF_UNICODETEXT`), `format_clipboard_card`, `export_vocabulary` (`.json` + `.txt`). |

---

## 4. Итоговые артефакты и контрольные суммы (SHA-256)

| Файл / Артефакт | Размер (байт) | SHA-256 |
|---|---:|---|
| `Mods/lj_uiprobe/Data/lj_uiprobe.pak` (установлен в игру) | 134 025 | `D3C256C1703AC942A1B993E6E412C61ECB482F7E1BB9E63C6F3BA8319CA76C3B` |
| `experiments/08-core-dialogue-slice/lj_uiprobe_p1_journal.pak` | 134 025 | `D3C256C1703AC942A1B993E6E412C61ECB482F7E1BB9E63C6F3BA8319CA76C3B` |
| `Mods/lj_uiprobe/mod.manifest` | 368 | `322B846B2961476D3C760CCDF56E1D64DBBA0FE4511D4F050DA7B1C8D79B8B2A` |
| `experiments/08-core-dialogue-slice/source_p1/Libs/UI/LanguageJournal.gfx` | 124 835 | `7D45F2DFDE798E9048747BD48EB4A92E8479C705DCDCE6907512980DD060C0F2` |
| `experiments/08-core-dialogue-slice/source_p1/Libs/UI/UIElements/LanguageJournal.xml` | 2 034 | `E736527302BB331A1815A2ED4D3CF995B0050AF28475AF972294081E875E1CB7` |
| `experiments/08-core-dialogue-slice/source_p1/Scripts/Mods/lj_uiprobe.lua` | 6 722 | `A41262BB152E8E302E35C0C16B30C2EBA4EC0D130CD41DF4E035698B40B9FE5F` |
| `experiments/08-core-dialogue-slice/build_p1_journal.py` | 126 662 | `599D56206E7199896E89158EFBD07D2A4D13F5851C72B3DB786694B972CE2203` |
| `experiments/04-player-controls/audio_worker.py` | 16 460 | `4764693E2C6901511F4B072FEE6A8695B6701321C6528ED45A0EEFAE4852FBFF` |
| `experiments/04-player-controls/audio_probe.py` | 5 240 | `4706791621C932589D46CEB88E7BF97390292D6A9CEE0EE03B7C0A918186862B` |
| `experiments/05-game-bridge/log_bridge.py` | 12 319 | `4CC79FA9AE5D3933B70DB3D3C60AAF762EE818BEDD447895C45F175FD424CB78` |
| `tools/journal_store.py` | 24 736 | `566C2D6ACD0C72944CE91BF458CFBC48106776F9FC9FE0F37306AA97A3FA94A4` |
| `tools/journal_supervisor.py` | 10 535 | `DBAB59C81D3720AD48F3120AF3F4799F57E27F32CE711A76989671344B4DB947` |
| `Start_KCD2_Language_Journal.bat` | 595 | `FA4E2500C426D60CE71204E6882774245BFE4425F95B9AA29D5D9D5AFED3D254` |
| `scripts/backup_kcd2_mod.ps1` | 3 027 | `BEF65C04ECCE2DCDA4390585AF80F17812CE20ECB56845EBBC43D1F5F1BD457C` |

---

## 5. Известные границы и ограничения (честный аудит)

1. **Однонаправленный канал `kcd.log` / `KCD2_SoundFramework.log`**:
   - Внутриигровой Scaleform UI общается с внешним аудио-помощником через `System.LogAlways` + `[LJBRIDGE_TEST] FLUSH` в `kcd.log`, а живой захват новых реплик идёт через `KCD2_SoundFramework.log`. Двусторонний сокетный C++-модуль (`WHGame` C++ plugin) не разрабатывался ради сохранения нулевого риска для стабильности KCD2 и совместимости с установленным `dinput8.dll` + `KCD2_SoundFramework.asi`.
   - По этой причине новые реплики, захваченные в `storage/journal_history.jsonl` супервизором во время прохождения, попадают в список внутриигрового `LanguageJournal.gfx` при пересборке PAK (или запуске `Start_KCD2_Language_Journal.bat`), а проигрывание через внешний процесс (`audio_worker.py`) работает без перезапуска игры после захвата (если триггер передан).
2. **Таймер прогресса в UI и звук в `audio_worker.py`**:
   - Временная шкала в Scaleform двигается по `onEnterFrame` синхронно с оценкой длительности `.ogg` и текущим коэффициентом скорости (`0.75x / 1.0x / 1.25x`), так как у Lua в KCD2 нет обратного канала чтения текущей позиции `waveOut` из Python. При длинных склейках может накапливаться незначительный рассинхрон (~0.2–0.4 с), устраняемый кликом по шкале (`seek_ratio`) или кнопкой `[↻ Повтор]`.
3. **Эфемерные адреса NPC и границы разговоров**:
   - `speaker_address_ephemeral` в `SpeakLog` является указателем памяти и меняется между запусками игры. Реальные имена отображаются только для эвристически распознанных ключей (`cert` → Сухой Чёрт, `ptac` → Птачек, `henry` → Генри); остальные честно маркируются как `Собеседник (NPC)` / `Мир / NPC` / `Неизвестный источник`.

---

## 6. Точный сценарий проверки для владельца / независимого аудитора

1. **Запуск полного автоматического тестового набора** (без запуска игры):
   ```powershell
   python -X utf8 -m unittest discover -s "D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod\tests" -v
   ```
   Ожидается: все **12 тестов** завершаются со статусом `OK` без ошибок и предупреждений.

2. **Живая проверка новых возможностей (буфер обмена ОС, OLA-скорость, супервизор, A–B сохранение)**:
   - При закрытой игре KCD2 запустите в один клик [Start_KCD2_Language_Journal.bat](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/Start_KCD2_Language_Journal.bat) (он проверит установку PAK и запустит `journal_supervisor.py` до `SUPERVISOR_READY`).
   - Запустите KCD2, нажмите `Home` в главном меню (или на паузе):
     1. Нажмите **`[Копировать]`** рядом с учебным рядом → нажмите `Ctrl+V` в Блокноте: должна вставиться многоязычная карточка с 3 выбранными языками.
     2. Переключите скорость **`[1.0x]` → `[0.75x]` → `[1.25x]`** и послушайте чешскую/английскую реплику — голос должен ускоряться/замедляться с сохранением высоты тона (OLA time-stretch).
     3. Установите интервал `A` и `B` на таймлайне, нажмите **`[★ В словарь]`** и **`[Экспорт]`** → проверьте в `storage/vocabulary.json` и `storage/exports/vocabulary_export.txt` сохранённые `ab_start_s` / `ab_end_s`.
     4. Перезапустите KCD2 не закрывая окно супервизора → в консоли супервизора должно появиться `SUPERVISOR_LOG_RECOVERED label=kcd.log reason=truncated`, и звук продолжит работать без ручного перезапуска моста.
