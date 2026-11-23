# 11. Аудит передачи проекта (Фаза P0) и ревизия состояния после v0.6/v0.7 — 22.11.2026

## 1. Цель и проверяемая гипотеза

* **Цель этапа P0**: Провести полную независимую ревизию рабочей папки `D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod` и установленной игры `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2`, сверить фактические файлы, SHA-256 хэши, активные процессы и логи с историческими отчётами `00`–`10`, устранить расхождения в `PROJECT_STATUS.md`, `ROADMAP.md` и `docs/hypotheses/README.md` (в частности — зафиксировать фактический провал UI-пробы v0.7) и подготовить техническую базу для Фазы P1.
* **Проверяемая гипотеза**:
  1. Установленные в игре файлы модов (`Mods/lj_uiprobe`, `Mods/ljbridgeprobe`, `Mods/kcd2_lj_probe`), нативные компоненты (`dinput8.dll`, `KCD2_SoundFramework.asi`) и локализационные архивы (`Localization/*.pak`) находятся в консистентном состоянии, а оригинальные PAK и сохранения игры не повреждены.
  2. Причина провала UI v0.6/v0.7 кроется в фундаментальном ограничении штатной двухкнопочной модалки `ApseModalDialog.OpenQuestionDialog` (`cursor="0"`, отсутствие `events_exclusive`, всего два действия `confirm`/`cancel` с системными подсказками `Ч`/`Esc`), но движок `CFlashUI` в `WHGame.dll` позволяет подключить собственный полноэкранный Scaleform-элемент (`Libs/UI/UIElements/LanguageJournal.xml` + `Libs/UI/LanguageJournal.gfx`) непосредственно из PAK мода без установки стороннего `d3d12.dll` (`KCD2ModLoader`).

## 2. Что реально изменено и проверено

1. **Инвентаризация процессов**:
   * Процесс игры `KingdomCome.exe` на момент начала аудита закрыт (последнее штатное завершение в `kcd.log`: `CSystem::Quit invoked from thread 21012 ... exit code: 0`).
   * Обнаружены и остановлены два осиротевших фоновых процесса Python от предыдущего сеанса тестирования:
     * `PID 17516`: `"C:\Python314\python.exe" -X utf8 experiments\05-game-bridge\log_bridge.py`
     * `PID 21252`: `C:\Python314\python.exe -X utf8 "...\experiments\04-player-controls\audio_worker.py"`
2. **Проверка файлов игры и установленных модов** (оригинальные PAK игры не изменялись):
   * Сверена версия игры по `kcd.log`: `1.5.6-15693-release_1_5` (`release_1_5_1308617_856`, сборка от 19 июня 2026), Steam build ID `23914554`.
   * Сверены размеры и SHA-256 всех файлов в `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods`.
   * Сверены файлы в `Bin\Win64MasterMasterSteamPGO` и `Localization`.
3. **Обновление документации проекта**:
   * Создан настоящий отчёт `docs/reports/11_handoff_audit.md`.
   * Создана спецификация интерфейса и матрица архитектурных решений `docs/UI_SPEC_RU.md`.
   * Обновлены `PROJECT_STATUS.md`, `ROADMAP.md` и `docs/hypotheses/README.md`: исправлен устаревший статус v0.7 («ожидается проверка» → «подтверждённый провал UI на скриншоте владельца») и уточнён статус гипотезы `H7`.

## 3. Доказательства и фактическое состояние окружения

### 3.1. Установленные моды в каталоге игры (`Mods/`)

| Путь файла в папке игры | Размер (байт) | SHA-256 | Статус |
|---|---:|---|---|
| `Mods/lj_uiprobe/mod.manifest` | 403 | `E2F395ECB7F820F0671FC79E66AB80CEE565D6520E1706BDF34332F564355D8F` | Совпадает с `experiments/08-core-dialogue-slice/mod_v07.manifest` |
| `Mods/lj_uiprobe/Data/lj_uiprobe.pak` | 3 955 | `D3656849339085E2C131C8910CC11195D86587810DB5AC962A532F38033A3B0C` | Совпадает с `lj_uiprobe_core_slice_v07.pak` (UI v0.7 — отклонена владельцем) |
| `Mods/ljbridgeprobe/mod.manifest` | 322 | `6CDCB5016302598D04FC5507A947862123E0481EF5DC23436A7BEFE7FA2C161E` | Диагностический мост `lj_probe_cs`/`lj_probe_en` |
| `Mods/ljbridgeprobe/Data/ljbridgeprobe.pak` | 942 | `3790B5B4FAF0B8825D5082FF6BB475C33A41E627552C2D24CD8693A6F4E3C1A2` | Версия с маркером `FLUSH` |
| `Mods/kcd2_lj_probe/mod.manifest` | 352 | `3F67F2248EC0FE9FA199023E8C1E70ADC3FC1417ACDD3F6A0360D4A8081131AC` | Начальный bootstrap-пробник (`kcd_lj_probe`) |
| `Mods/kcd2_lj_probe/Data/kcd2_lj_probe.pak` | 313 | `A6095F437071FC5D708B1FED955EB59AC1AC83FA772EF58641C60CE275FDD3B9` | Начальный bootstrap-пробник |

### 3.2. Нативные компоненты в `Bin/Win64MasterMasterSteamPGO`

* `KingdomCome.exe` (1 525 760 байт), `WHGame.dll` (89 180 672 байта, SHA-256 `BDF8F9E4A11257A72B64C84700E284C29E4C4CCAF5B8D4BFA7D0B2A7294479F7`).
* `dinput8.dll` (2 437 352 байта, Ultimate ASI Loader 10.0.4 x64) и `KCD2_SoundFramework.asi` (2 144 256 байт, Sound Framework 1.4.0) + `KCD2_SoundFramework.ini` (`SpeakLog=*`, `LipSync=false`).
* Сторонний `d3d12.dll` (`KCD2ModLoader`) **не установлен**.

### 3.3. Языковые пакеты в `Localization/`

* **Текстовые архивы (`*_xml.pak`, 16 языков)**:
  `Chineses_xml.pak`, `Chineset_xml.pak`, `Czech_xml.pak`, `English_xml.pak`, `French_xml.pak`, `German_xml.pak`, `Italian_xml.pak`, `Japanese_xml.pak`, `Korean_xml.pak`, `Polish_xml.pak`, `Portuguese_xml.pak`, `Russian_xml.pak`, `Spanish_xml.pak`, `Turkish_xml.pak`, `Ukrainian_xml.pak`, `Vietnamese_xml.pak`.
  * Проверено извлечением из `text_ui_dialog.xml`: тестовые захваченные ключи (`cert_suchy_cert_jsem_nast_JrzF`, `cert_suchy_cert_jsem_nast_vNIQ`, `cert_suchy_cert_sraci_jed_tDfH`, `cert_henry_ne_skaR`) присутствуют во всех 16 текстовых архивах, включая `Polish_xml.pak`, `French_xml.pak`, `German_xml.pak` и `Japanese_xml.pak`.
* **Голосовые архивы (`*.pak`, 2 языка)**:
  * Чешский голос: `czech-part0.pak`–`czech-part4.pak`, `IPL_czech.pak` (также сохранена проверенная резервная копия в `local_voice_cache/czech/`).
  * Английский голос: `english-part0.pak`–`english-part3.pak`, `IPL_english.pak`.
  * Голосовые пакеты для других языков (`PL`, `FR`, `DE`, `JA` и др.) локально не установлены; русская озвучка официально не предусмотрена.

### 3.4. Анализ `kcd.log` последнего запуска (v0.7) и архитектуры Scaleform (`CFlashUI`)

* В `kcd.log` (запуск `2026-11-22 00:46:37`) зафиксировано:
  * Строка 448: `Pak 'mods\lj_uiprobe\data\lj_uiprobe.pak' is opened, root: 'data\'` — архивы модов монтируются в виртуальный корень `data\` **до** инициализации шрифтов Scaleform (строка 575 `GfxLoader: Requested font config for language 'russian'`) и **до** загрузки `Libs/UI/*.gfx` (строка 634 `hud.gfx`, строка 667 `Menu.gfx`, строка 684 `ApseModalDialog.gfx`).
  * Строки 683–910: многократные вызовы `OPEN_QUESTION_DIALOG` и `PLAY_CZECH`/`PLAY_ENGLISH` в главном меню подтвердили работу звука через мост `log_bridge.py` (`FLUSH`), однако визуально в `ApseModalDialog.OpenQuestionDialog` подписи `HintConfirm`/`HintCancel` обрезаются и смешиваются с системными глифами (`Ч`, `Esc`).
* Декомпиляция и разбор тегов `Libs/UI/*.gfx` (`Menu.gfx`, `ApseQuestLogDiary.gfx`, `GameOver.gfx`, `ApseModalDialog.gfx`, `gfxfontlib_glyphs.gfx`, `gfxfontlib_glyphs_japanese.gfx`) показали:
  1. При запуске на русском языке `GfxLoader` активирует конфигурацию `default` из `Libs/UI/fontconfig.xml` и загружает `Libs/UI/gfxfontlib_glyphs.gfx`. В этом файле шрифты `Kingdom Come Regular` (`DefaultFont`, 644 глифа) и `Kingdom Light Regular` (`LightFont`, 644 глифа) содержат полную латиницу, чешскую/польскую/французскую/немецкую диакритику и кириллицу (`RU`/`UK`), но японский шрифт `OT-PTalking StdN R` (`MicroJapanese`) урезан до **3 глифов** (`日`, `本`, `語` — только для названия языка в меню настроек), тогда как полный набор из **7 984 глифов** лежит в `Libs/UI/gfxfontlib_glyphs_japanese.gfx`.
  2. Следовательно, для гарантированного отображения японского текста (`JA`) и специальных символов управления плеером (`▶`, `⏸`, `■`, `◀`, `▼`, `★`) при русском языке игры собственный `.gfx`-файл журнала (`Libs/UI/LanguageJournal.gfx`) должен содержать встроенный векторный шрифт `DefineFont3` (`tag 75`), сгенерированный локально при сборке через Windows GDI (`GetGlyphOutlineW`), не копируя защищённые ассеты игры.
  3. В `Libs/UI/UIElements/ApseModalDialog.xml` были заданы `cursor="0"` и отсутствовал флаг `events_exclusive="1"`, из-за чего нажатия клавиш (`Enter`, `Ч`) уходили в игровой контекст (инвентарь, свист лошади). В собственном `Libs/UI/UIElements/LanguageJournal.xml` атрибуты `mouseevents="1" keyevents="1" cursor="1" controller_input="1" events_exclusive="1"` и `layer="46"` обеспечивают показ курсора мыши, работу поверх главного меню (`Menu.gfx` на `layer="45"`) и блокировку проброса ввода в игру.

## 4. Статус проверки результатов P0

* **Статически проверено**:
  * Состав и SHA-256 всех установленных модов, бинарников и локализационных архивов.
  * Наличие переводов тестовых ключей (`cert_suchy_cert_jsem_nast_JrzF` и др.) во всех 16 установленных `*_xml.pak`.
  * Структура SWF/GFx тегов и байткода ActionScript 2.0 штатных экранов KCD2 и таблиц глифов `gfxfontlib*.gfx`.
* **Автоматический тест**:
  * Скрипты инспекции `WHGame.dll`, `IPL_GameData.pak`, `Localization/*_xml.pak` и GDI `GetGlyphOutlineW` отработали с кодом `0`.
* **Запущено в игре / Подтверждено владельцем**:
  * В рамках P0 игра не запускалась; провал UI v0.7 и работоспособность аудиомоста с маркером `FLUSH` зафиксированы по результатам предыдущего живого теста владельца.

## 5. Открытые проблемы, риски и план отката

* **Открытые проблемы**:
  1. Установленный сейчас в `Mods/lj_uiprobe` пакет v0.7 использует непригодный `ApseModalDialog.OpenQuestionDialog` и подлежит замене на полноценный нативный экран `LanguageJournal.gfx` в Фазе P1.
  2. Нативная кнопка-вкладка непосредственно внутри 3D-сцены верхнего бара APSE после «Кодекс» не имеет документированного Lua API (маршрутизация жёстко задана в `WHGame.dll` через ID `10/6/7`); в Фазе P1 точка входа реализуется через клавишу `Home` (и команду `lj_journal_toggle`) с открытием полноэкранного нативного Scaleform-экрана `LanguageJournal` на слое `layer="46"`.
  3. Диагностический мост `log_bridge.py` останавливается при усечении `kcd.log` во время перезапуска игры; в Фазе P4 он будет заменён на двунаправленный IPC с контролем жизненного цикла.
* **План отката**:
  * Перед установкой сборки Фазы P1 текущие файлы `Mods/lj_uiprobe/Data/lj_uiprobe.pak` (v0.7) и `mod.manifest` сохраняются в `experiments/08-core-dialogue-slice/backups/pre_v10_p1/`.

## 6. Инструкция следующей проверки

Переход к **Фазе P1**: сборка и установка нативного экрана `LanguageJournal.gfx` (`v1.0-p1`), после чего владельцу предоставляется короткая инструкция для проверки окна в главном меню KCD2 (без загрузки сохранения) и прохождения обязательной контрольной точки утверждения интерфейса.

## 7. Сводная таблица требований и гипотез (актуализация P0)

| ID | Гипотеза / Требование | Фактический статус на 22.11.2026 | Доказательство и источник |
|---|---|---|---|
| **H0** | Доступны игровые текстовые и голосовые ресурсы | **Подтверждена (16 текстов, 2 голоса)** | В `Localization/` присутствуют 16 `*_xml.pak` (вкл. RU, CS, EN, PL, FR, DE, JA) и 2 набора озвучки (`czech-part0..4` + `IPL_czech`, `english-part0..3` + `IPL_english`). |
| **H1** | Перехват реальных реплик в игре | **Частично подтверждена** | `SpeakLog` (Sound Framework 1.4.0) записал 62 события (60 уникальных ключей, 18 временных указателей `speaker`). Устойчивые ID NPC и границы бесед ещё не доказаны (`logs/capture_first.jsonl`). |
| **H2** | Сопоставление оригинальных текстов по ключу | **Подтверждена на выборке** | Все 62 события сопоставлены с RU/CS/EN (`logs/capture_first_enriched.jsonl`); ключи `seq 1, 2, 4, 10` проверены во всех 16 `*_xml.pak`. |
| **H3** | Повтор оригинального голоса через игровой API | **Частично подтверждена (с ограничениями)** | `sfw_say` воспроизводит реплику только на текущем глобальном языке игры и не работает во время паузы (отчёт 07). |
| **H4** | Независимый выбор языка аудио одной реплики | **Подтверждена через внешний процесс** | `audio_probe.py` и `audio_worker.py` читают OGG из локальных `czech-part*.pak` и `english-part*.pak` без смены языка игры; подтверждено владельцем на слух (отчёты 08–10). |
| **H5** | Воспроизведение оригинальной озвучки на паузе и в меню | **Подтверждена через мост + helper** | Владелец подтвердил слышимое воспроизведение CS и EN в главном меню и на паузе через `log_bridge.py` с маркером `FLUSH` (отчёт 10). |
| **H6** | Управление воспроизведением (pause/resume/seek/stop) | **Частично подтверждена** | Проверено в `audio_worker.py` (включая переход на 4.0 с); ещё не выведено на кнопки внутриигрового экрана; скорость и A–B в разработке (Фаза P4). |
| **H7** | Встраивание полноценного внутриигрового экрана журнала | **В работе (Фаза P1); гипотеза QuestionDialog опровергнута** | Попытки v0.2–v0.7 на базе двухкнопочного `ApseModalDialog.OpenQuestionDialog` признаны тупиковыми (обрезание строк, конфликт с `Ч`/`Esc`/`Enter`). Выбран нативный Scaleform `UIElement` (`LanguageJournal.xml` + `LanguageJournal.gfx`). |
| **H8** | Постоянное хранение истории и разделение «Лента мира» / «Беседы» | **Запланировано (Фаза P3)** | Спроектирована единая модель `SpeechEvent`; реализация после утверждения UI в контрольной точке P1. |
| **H9** | Избранное / Словарь и интервалы A–B | **Запланировано (Фазы P4–P5)** | В Фазе P1 закладывается вкладка «Словарь» в макете UI. |
| **H10** | Локальный экспорт карточек | **Запланировано (Фаза P5)** | Экспорт текстов/метаданных без распространения защищённых игровых OGG. |
