# Отчёт 12: Фаза P1 — Полноценный нативный Scaleform-экран журнала (`LanguageJournal.gfx` + `LanguageJournal.xml`, `v1.0-p1`)

## 1. Цель этапа

Устранить критический UI-блокер версий `v0.6` и `v0.7`, в которых чужая 2-кнопочная системная модалка `ApseModalDialog.OpenQuestionDialog` не позволяла отобразить независимые языковые карточки, ломала кнопки при длинном тексте и протекала вводом в игровой мир.

Спроектировать, собрать в бинарный формат Scaleform CFX (`SWF v8`), протестировать в байткод-ВМ и установить в игру полноценный собственный экран журнала **`LanguageJournal`** (`Libs/UI/UIElements/LanguageJournal.xml` + `Libs/UI/LanguageJournal.gfx`, `layer="46"`), который:
1. Одновременно отображает на экране **3 независимые языковые карточки**:
   - **ОСНОВНОЙ ТЕКСТ** (`primaryTextLanguage`, верхняя приоритетная карточка);
   - **УЧЕБНЫЙ РЯД 1** (`studyLanes[1]`, средняя карточка);
   - **УЧЕБНЫЙ РЯД 2** (`studyLanes[2]`, нижняя карточка).
2. Разделяет и независимо переключает **4 языковые сущности**:
   - язык интерфейса журнала (`uiLanguage`: `RU / EN / CS / PL`);
   - язык основного текста и режим его озвучки (`primaryTextLanguage`: `RU / CS / EN / PL / FR / DE / JA`, `primaryVoiceMode`: `Авто / CS / EN`);
   - язык учебного ряда 1 (`studyLanes[1]`: `RU / CS / EN / PL / FR / DE / JA`);
   - язык учебного ряда 2 (`studyLanes[2]`: `RU / CS / EN / PL / FR / DE / JA`).
3. Содержит встроенный векторный шрифт `DefineFont3` (`JournalFont`, 685 глифов, сгенерированных локально через Windows GDI `GetGlyphOutlineW` без копирования защищённых ресурсов игры), что позволяет отображать **кириллицу (`RU`)**, **латиницу с диакритикой (`CS`, `PL`, `FR`, `DE`)** и **японские иероглифы/кану (`JA`)** при русском языке интерфейса KCD2.
4. Честно разделяет доступность текста и доступность озвучки: активные кнопки `[▶ Слушать CS (оригинал)]` и `[▶ Слушать EN (оригинал)]` для установленных голосовых пакетов и честные неактивные индикаторы (`— Озвучка RU не предусмотрена`, `— Озвучка PL не установлена`, `— Озвучка JA не установлена`) для языков, где установлен только текстовый `*_xml.pak`.
5. Поддерживает прокрутку длинных многострочных реплик (`[▲]` / `[▼]` и колесо мыши) внутри фиксированных рамок без сдвига кнопок и карточек.

---

## 2. Что изменено (Файлы, пути, размеры и SHA-256)

| Файл / Артефакт | Путь | Размер (байт) | SHA-256 | Назначение |
|---|---|---:|---|---|
| Скрипт сборки P1 | `experiments/08-core-dialogue-slice/build_p1_journal.py` | 73 231 | `E09C84AE6F4A92ED24189FF67DB24F1517BF4FE95524F7D560A3650DF3521FD6` | Генератор `LanguageJournal.gfx` (компилятор `DefineFont3` + AS2 байткод), `LanguageJournal.xml` и `lj_uiprobe.lua` |
| Нативный Scaleform GFx | `experiments/08-core-dialogue-slice/source_p1/Libs/UI/LanguageJournal.gfx` | 86 199 | `75101F181D88F9DC67CA500643F40BB083B5C1702ACCD19313254137C3A5AE52` | Скомпилированный CFX v8 (`1920x1080`, 685 глифов `DefineFont3`, `mc_label`, `mc_textField`, `DoAction`) |
| Описание CFlashUI | `experiments/08-core-dialogue-slice/source_p1/Libs/UI/UIElements/LanguageJournal.xml` | 1 834 | `AF46A92BFDB8376BF9FF01190F2A1DDDBB434F5174E7BF6CF07FE6A7AC3CECC1` | Регистрация `<UIElement name="LanguageJournal" layer="46" events_exclusive="1">` |
| Lua-контроллер экрана | `experiments/08-core-dialogue-slice/source_p1/Scripts/Mods/lj_uiprobe.lua` | 4 494 | `20C6A2EE9DE802D4B0498BF259C9A1727BD860C28EDDE842213049540D20CE26` | Открытие/закрытие по `Home`, скрытие старого `ApseModalDialog`, связка `OnPlayCzech`/`OnPlayEnglish` с аудиомостом (`FLUSH`) |
| Собранный PAK-архив | `experiments/08-core-dialogue-slice/lj_uiprobe_p1_journal.pak` | 92 881 | `D7B84989AF60D7F0E8611BA2EFB67E25D3A0EE19B350F9F346BD57BE8D96BE4F` | Готовый `ZIP_STORED` архив мода фазы P1 без extra-полей |
| Установленный PAK в игре | `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\Data\lj_uiprobe.pak` | 92 881 | `D7B84989AF60D7F0E8611BA2EFB67E25D3A0EE19B350F9F346BD57BE8D96BE4F` | Установленная копия `v1.0-p1` (идентична по SHA-256) |
| Манифест мода | `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\mod.manifest` | 462 | `322B846B2961476D3C760CCDF56E1D64DBBA0FE4511D4F050DA7B1C8D79B8B2A` | Манифест `lj_uiprobe` версии `1.0` |
| Резервная копия `v0.7` | `experiments/08-core-dialogue-slice/backups/pre_v10_p1/lj_uiprobe.pak` | 3 955 | `D3656849339085E2C131C8910CC11195D86587810DB5AC962A532F38033A3B0C` | Точная резервная копия предыдущего установленного пакета `v0.7` для мгновенного отката |
| Автотесты и рендерер P1 | `tests/test_p1_journal_ui.py` | 26 984 | `8D4347FA9553B7EA882124208B130B23585D43ADAE77A44044D4D624259E7B6D` | Исполнитель байткода AS2 (`AS2VM`), регрессионные тесты 1–6 и 10, рендерер 1920×1080 PNG |

---

## 3. Техническое решение и доказательство работоспособности CJK/шрифтов

1. **Изоляция ввода и поверх всех меню (`layer="46"`, `events_exclusive="1"`)**:
   - В `LanguageJournal.xml` заданы атрибуты `mouseevents="1" keyevents="1" cursor="1" controller_input="1" events_exclusive="1"`, а слой `<GFx file="LanguageJournal.gfx" layer="46">` расположен выше как внутриигровых экранов (`layer="0..36"`), так и главного меню (`Menu.gfx`, `layer="45"`).
   - На корневом клипе создаётся полноэкранная подложка `bgModal` (`1920x1080`, `onPress`), которая поглощает клики мышью мимо карточек и не даёт прокликивать фоновое меню.
2. **Решение проблемы японских иероглифов (`JA`) при русском языке игры**:
   - При исследовании `Tables.pak/Libs/UI/fontconfig.xml` и дизассемблировании `Libs/UI/gfxfontlib_glyphs.gfx` установлено, что в дефолтной шрифтовой библиотеке (`language="default"`, используемой для `RU`, `EN`, `CS`, `PL`, `FR`, `DE`) шрифт `OT-PTalking StdN R` (`MicroJapanese`) урезан до **3 иероглифов** (`日`, `本`, `語` для пункта меню настроек), а полный японский шрифт (7984 глифа) загружается движком только при глобальном переключении всей игры на японский язык (`gfxfontlib_glyphs_japanese.gfx`).
   - Чтобы японский (`JA`) и любой другой язык отображались в журнале **без изменения основного языка игры**, `build_p1_journal.py` компилирует собственный векторный тег `DefineFont3` (`tag 75`, `FontID = 1`, `FontName = "JournalFont"`, 685 глифов) прямо внутрь `LanguageJournal.gfx`, а текстовые поля (`DefineEditText`, `tag 37`) создаются с флагом `UseOutlines = 1` и свойством `tField.noTranslate = true`.

---

## 4. Как проверено (Точные команды и результаты)

Выполнена сборка пакета и полный прогон всех автоматических тестов проекта (`test_audio_worker.py`, `test_log_bridge.py`, `test_p1_journal_ui.py`):

```powershell
python -X utf8 "D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod\experiments\08-core-dialogue-slice\build_p1_journal.py"
python -X utf8 -m unittest discover -s "D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod\tests" -v
```

### Результаты регрессионной матрицы (Раздел 12 ТЗ)

| № | Тест из Раздела 12 ТЗ | Статус | Доказательство |
|---|---|---|---|
| 1 | `UI = RU`, `Primary = PL`, `Lane 1 = CS`, `Lane 2 = EN` | **PASS** (Автотест AS2 VM + PNG-рендер) | Верхняя карточка показывает польский текст (`Ej! Podejdź tu!`), средняя — чешский (`Hej! Pojď sem!`), нижняя — английский (`Hey! Come here!`), интерфейс журнала — на русском. См. [p1_journal_ru_pl_cs_en.png](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/docs/reports/images/p1_journal_ru_pl_cs_en.png) |
| 2 | Переключение `Primary`: `PL -> JA -> RU` | **PASS** (Автотест AS2 VM + PNG-рендер) | Меняется только верхняя карточка (`おい！ こっちだ！` -> `Эй! Иди сюда!`), при этом `Lane 1 (CS)`, `Lane 2 (EN)` и `UI (RU)` остаются неизменными. См. [p1_journal_ru_ja_cs_en.png](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/docs/reports/images/p1_journal_ru_ja_cs_en.png) |
| 3 | Переключение `Lane 1`: `CS -> FR` | **PASS** (Автотест AS2 VM) | Меняется только средняя карточка (`Hé ! Viens par là !`), `Primary (RU)` и `Lane 2 (EN)` не изменяются |
| 4 | `Primary = CS` | **PASS** (Автотест AS2 VM) | У верхней карточки активируется кнопка `[▶ Слушать CS (оригинал)]`, вызывающая `ExternalInterface.call("onPlayCzech")` |
| 5 | `Primary = PL` или `JA` (при отсутствии голосового PAK) | **PASS** (Автотест AS2 VM + PNG-рендер) | Текст `PL`/`JA` отображается полностью; вместо кнопки воспроизведения показан честный неактивный индикатор `— Озвучка PL не установлена` / `— Озвучка JA не установлена`, при этом кнопки `[▶ Слушать CS]` и `[▶ Слушать EN]` в учебных рядах 1 и 2 остаются активными |
| 6 | Длинный многострочный диалог (8 строк) в 3 карточках | **PASS** (Автотест AS2 VM + PNG-рендер) | Режим `Тест прокрутки (8 строк)` (`#99`) загружает 8 реальных реплик сцены одновременно на 3 языках; кнопки `[▲]` и `[▼]` (`scUp0`/`scDn0`) сдвигают `tField.scroll` (`1 -> 3 -> 5`), рамки и кнопки не съезжают и не пропадают. См. [p1_journal_scroll_test.png](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/docs/reports/images/p1_journal_scroll_test.png) |
| 10 | Регрессия против провала `v0.7` (не «2 кнопки») | **PASS** (Автотест AS2 VM) | В дереве `g_rootMC` одновременно присутствуют 3 независимых текстовых контейнера `mc_lane0`, `mc_lane1`, `mc_lane2`, 21 кнопка выбора языка (`7 × 3`), 4 вкладки разделов и панель аудиоплеера |

---

## 5. Визуальные рендеры скомпилированного экрана `LanguageJournal.gfx` (1920×1080)

1. **Тест 1 (`UI = RU`, `Основной текст = PL`, `Учебный ряд 1 = CS`, `Учебный ряд 2 = EN`)**:
   - Файл: [docs/reports/images/p1_journal_ru_pl_cs_en.png](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/docs/reports/images/p1_journal_ru_pl_cs_en.png)
2. **Тест 2 (`UI = RU`, `Основной текст = JA (Японский)`, `Учебный ряд 1 = CS`, `Учебный ряд 2 = EN`)**:
   - Файл: [docs/reports/images/p1_journal_ru_ja_cs_en.png](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/docs/reports/images/p1_journal_ru_ja_cs_en.png)
3. **Тест 6 (`Тест прокрутки длинного 8-строчного диалога`, карточка 1 прокручена до строки 4–8)**:
   - Файл: [docs/reports/images/p1_journal_scroll_test.png](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/docs/reports/images/p1_journal_scroll_test.png)

---

## 6. Статус и уровни доказательств

- **Статически и автоматически проверено (`PASS`)**: структура `lj_uiprobe_p1_journal.pak`, контракт `LanguageJournal.xml` (`layer="46"`, `events_exclusive="1"`), таблица глифов `DefineFont3` (685 глифов, включая `RU/CS/EN/PL/FR/DE/JA`), исполнение байткода `DoAction` в `AS2VM`, регрессионные тесты 1–6 и 10, отсутствие регрессий в `test_audio_worker.py` и `test_log_bridge.py`.
- **Установлено в папку игры (`PASS`)**: `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\Data\lj_uiprobe.pak` (`SHA-256: D7B84989AF60D7F0E8611BA2EFB67E25D3A0EE19B350F9F346BD57BE8D96BE4F`).
- **Ожидает живого визуального подтверждения владельцем в игре (`CHECKPOINT P1`)**: открытие экрана `LanguageJournal` клавишей `Home` в KCD2 и подтверждение **«Интерфейс утверждён»**.

---

## 7. Известные ограничения фазы P1 и способ отката

### Ограничения фазы P1 (до утверждения UI владельцем)
1. В фазе P1 в экран встроен проверенный срез из 6 реальных записей сцены `capture_first_enriched.jsonl` (`#1`, `#2`, `#4`, `#10`, `#12` и сводный 8-строчный тест прокрутки `#99`) с реальными переводами из `Localization/*_xml.pak` (`RU`, `CS`, `EN`, `PL`, `FR`, `DE`, `JA`). Полная динамическая подгрузка всех 62+ записей и живой захват во время игры запланированы на фазу **P2** и **P4** после утверждения интерфейса.
2. Аудиомост `log_bridge.py` воспроизводит оригинальную озвучку `CS` и `EN` из локальных `Localization/czech-part0.pak` и `english-part0.pak` по нажатию кнопок `[▶ Слушать CS (оригинал)]` и `[▶ Слушать EN (оригинал)]`. Полный двусторонний IPC для произвольного `lineId`, скорости и диапазона `A–B` запланирован на фазу **P3**.

### Обратимый откат к `v0.7` (в одну команду)
Если потребуется вернуть состояние до фазы P1:
```powershell
Copy-Item "D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod\experiments\08-core-dialogue-slice\backups\pre_v10_p1\lj_uiprobe.pak" "D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\Data\lj_uiprobe.pak" -Force
Copy-Item "D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod\experiments\08-core-dialogue-slice\backups\pre_v10_p1\mod.manifest" "D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\mod.manifest" -Force
```
