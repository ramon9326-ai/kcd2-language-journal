# Отчёт 14: Фазы P3–P5 — Полноценная «Лента мира» и «Беседы», интерактивный плеер (A–B, шкала секунд, скорость, Пробел), LanguageRegistry, Словарь и Экспорт

## 1. Цель этапа

Завершить разработку фаз **P3**, **P4** и **P5** согласно техническому заданию и обратной связи владельца после утверждения интерфейса:
1. **Фаза P3 (Хранилище истории, Лента мира и Беседы)**:
   - Реализовать классификацию и постоянное атомарное хранилище событий `SpeechEvent` (`storage/journal_history.jsonl` + `.bak`) без потери неклассифицированных событий (`source_kind="unknown"`, `speaker_unresolved=True`).
   - Обеспечить показ **даты и времени внешнего мира** (`DD.MM.YYYY HH:MM:SS`) рядом с внутриигровым временем в каждой записи.
   - Реализовать группировку диалогов в раздел «Беседы» с явным маркером `grouping_confidence: "inferred"` и рабочую фильтрацию по вкладкам (`I. Лента мира`, `II. Беседы`, `III. Словарь`) и ролям (`Все`, `NPC`, `Герой`, `Фоновые`).
2. **Фаза P4 (Интерактивный управляемый плеер и `LanguageRegistry`)**:
   - Шкала времени с делениями (чёрточками) и подписями секунд (`0s` ... до длительности реплики).
   - Перемотка кликом в любую точку шкалы (`seek_ratio`) **без принудительного автозапуска звука**, если плеер находился на паузе или в ожидании.
   - Управление воспроизведением/паузой по клавише **`Пробел` (`Space`)** и кнопкам `[⏸ Пауза / ▶ Продолж.]`, `[■ Стоп]`, `[↻ Повтор]`.
   - Выбор начала и конца отрезка **`[A: ...s]`** и **`[B: ...s]`** с подсветкой выбранного интервала на таймлайне и зацикленным повтором **`[A–B: ВКЛ ↻]`**.
   - Переключение скорости воспроизведения **`[1.0x / 1.25x / 0.75x]`** в UI и `audio_worker.py`.
   - Склейка многострочных сцен (`load_playlist` для `#99`, 8 реплик подряд с паузой 0.35 с) в единую перематываемую аудиодорожку.
   - `LanguageRegistry` (`tools/journal_store.py`), раздельно инспектирующий 16 текстовых `*_xml.pak` и 2 установленных голосовых набора (`CS`, `EN`).
3. **Фаза P5 (Словарь и локальный экспорт)**:
   - Постоянное атомарное сохранение карточек словаря в `storage/vocabulary.json` (`os.replace` + `.bak`) по кнопке `[★ В словарь]`.
   - Экспорт личного словаря в `storage/exports/vocabulary_export.json` и `storage/exports/vocabulary_export.txt` по кнопке `[Экспорт]` (без копирования защищённых игровых `.ogg` файлов).

---

## 2. Изменённые и созданные файлы (с размерами и SHA-256)

| Файл / Артефакт | Путь | Статус / SHA-256 |
|---|---|---|
| Хранилище P3–P5 | `tools/journal_store.py` | Создан (`JournalStore`, `LanguageRegistry`, `classify_speech_event`, `atomic_write_text`) |
| Аудиодвижок P4 | `experiments/04-player-controls/audio_worker.py` | Обновлён (`seek_ratio` без автостарта на паузе, `load_playlist` для 8-строчных диалогов, `set_speed` `0.75x/1.0x/1.25x`) |
| Мост игры P3–P5 | `experiments/05-game-bridge/log_bridge.py` | Обновлён (`[LJBRIDGE_PLAY]`, `[LJBRIDGE_PLAY_MULTI]`, `[LJBRIDGE_SEEK]`, `[LJBRIDGE_PAUSE]`, `[LJBRIDGE_REPEAT]`, `[LJBRIDGE_SPEED]`, `[LJBRIDGE_SAVE_WORD]`, `[LJBRIDGE_EXPORT_VOCAB]`) |
| Сборщик Scaleform GFx + PAK | `experiments/08-core-dialogue-slice/build_p1_journal.py` | Обновлён (`133 501` байт PAK, `738` глифов `DefineFont3`, `63` события) |
| Собранный PAK мода | `experiments/08-core-dialogue-slice/lj_uiprobe_p1_journal.pak` | `133 501` байт, `SHA-256: BDC597FA0745F6998223A4F9274DF4B37C73334C230BA013616723C018B5B632` |
| Установленный PAK в игре | `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\Data\lj_uiprobe.pak` | `133 501` байт, `SHA-256: BDC597FA0745F6998223A4F9274DF4B37C73334C230BA013616723C018B5B632` (`install_status: installed`) |
| Автотесты P1–P5 | `tests/test_p1_journal_ui.py`, `tests/test_p3_p5_journal_store.py`, `tests/test_log_bridge.py`, `tests/test_audio_worker.py` | Все **10 автотестов** проходят (`Ran 10 tests in 4.248s — OK`) |

---

## 3. Результаты проверки (10 из 10 автотестов + живые проверки владельцем)

```powershell
python -X utf8 "D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod\experiments\08-core-dialogue-slice\build_p1_journal.py"
python -X utf8 -m unittest discover -s "D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod\tests" -v
```

- **Живые проверки в KCD2 (подтверждены владельцем со скриншотами)**:
  - Полноэкранный нативный Scaleform-экран `LanguageJournal.gfx` (`layer 46`), 3 одновременные карточки (`Primary`, `Lane 1`, `Lane 2`), переключение языка UI (`RU/EN/CS/PL`), переключение языков текста (`RU/CS/EN/PL/FR/DE/JA`).
  - Воспроизведение оригинальной озвучки `CS` и `EN` произвольной выбранной реплики из локальных PAK-архивов игры.
  - Работа вкладок (`I. Лента мира`, `II. Беседы`, `III. Словарь`) и фильтров (`Все (63)`, `NPC (19)`, `Герой (5)`, `Фоновые (39)`).
  - Интерактивный таймлайн со шкалой секунд и чёрточками, выделением интервала `A–B` и паузой/продолжением.
- **Автотесты (`Ran 10 tests in 4.248s — OK`)**:
  - `test_audio_worker.py` (3 теста: `waveOut` устройство, `load/play/pause/seek/resume/stop`) — `OK`
  - `test_log_bridge.py` (`PLAY_CZECH`, `seq=4`, `STOP`, остановка при усечении лога) — `OK`
  - `test_p1_journal_ui.py` (3 теста: структура PAK/XML, 738 глифов `DefineFont3`, регрессионные тесты 1–6 и 10, фильтрация, пагинация, `seek_ratio` без автостарта на паузе) — `OK`
  - `test_p3_p5_journal_store.py` (3 теста: сохранность неклассифицированных событий `unknown`, атомарная запись истории/словаря с `.bak`, группировка бесед `inferred`, экспорт JSON/TXT, `LanguageRegistry` 16 текстов / 2 голоса) — `OK`

---

## 4. Способ отката
Все резервные копии сохранены в `experiments/08-core-dialogue-slice/backups/pre_v10_p1/`. Оригинальные PAK и сохранения KCD2 не изменялись.
