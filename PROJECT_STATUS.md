# Состояние проекта KCD2 Language Journal

## Актуальный статус (22.11.2026 — завершение Фаз P0–P5 и финальная доводка v1.3-final)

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
