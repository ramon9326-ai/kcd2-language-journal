# Отчёт 13: Фаза P2 — Произвольная реплика из всех 62+ записей, реальное аудио из PAK и дата/время внешнего мира

## 1. Что изменено по итогам проверки Фазы P1 владельцем

На скриншоте живого запуска `v1.0-p1` в KCD2 владелец подтвердил работоспособность нативного Scaleform-экрана (`LanguageJournal.gfx`), утвердил компоновку в качестве рабочего прототипа и указал 3 пункта для перехода к Фазе P2:
1. В `v1.0-p1` звучала только одна фиксированная фраза (`seq=1`, «Подойди сюда» / «Hej! Pojď sem!» / «Hey! Come here!»), несмотря на то что остальные реплики уже присутствовали в архивах.
2. В «Хронологической ленте событий» и метаданных выбранной записи должна отображаться **дата и время внешнего мира** (реальное время ПК, когда реплика прозвучала), наряду с внутриигровым временем.
3. Повтор (`A–B`) в прототипе P1 ещё не воспроизводил аудио (запланировано на фазу P4).

---

## 2. Реализованные изменения (Фаза P2, `v1.1-p2`)

1. **Все 62 реальных события + 8-строчный тест прокрутки (`63` записи в журнале)**:
   - [build_p1_journal.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/experiments/08-core-dialogue-slice/build_p1_journal.py) теперь загружает все **62** перехваченных события из `logs/capture_first_enriched.jsonl`, сопоставляет их с реальными переводами в `Localization/*_xml.pak` (`RU`, `CS`, `EN`, `PL`, `FR`, `DE`, `JA`) и реальными кандидатами аудио (`czech-part0..4.pak`, `IPL_czech.pak`, `english-part0..3.pak`, `IPL_english.pak`).
   - В левую панель добавлена постраничная навигация (`[▲ Пред. 5]` / `[▼ След. 5]`) для просмотра всех 63 записей.
2. **Дата и время внешнего мира в ленте событий**:
   - Из `log_prefix` каждой записи извлекается точная дата и время внешнего мира (например, `21.11.2026 04:33:37`), отображаемая и на карточках в ленте слева, и в строке метаданных над карточками (`Запись #N · Мир: 21.11.2026 04:33:43 · Игра: н/д · Ключ: ...`).
   - Обновлена спецификация [docs/UI_SPEC_RU.md](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/docs/UI_SPEC_RU.md).
3. **Воспроизведение оригинальной озвучки для любой выбранной реплики (`CS` / `EN`) и кнопка «Стоп»**:
   - `LanguageJournal.gfx` передаёт `seq` текущей выбранной записи в `onPlayCzech(seq)` / `onPlayEnglish(seq)` и `onJournalAction("play_seq", "<seq>:<cs|en>")`, а также `onJournalAction("stop", "1")`.
   - `Scripts/Mods/lj_uiprobe.lua` пишет в `kcd.log` маркеры `[LJBRIDGE_PLAY] seq=<N> lang=<czech|english>` или `[LJBRIDGE_STOP]` с последующим `[LJBRIDGE_TEST] FLUSH`.
   - [experiments/05-game-bridge/log_bridge.py](file:///D:/Проект/NewProject/LocalProject/other_projects/games/KCD2%20mod/experiments/05-game-bridge/log_bridge.py) распознаёт эти маркеры (сохраняя обратную совместимость со старыми `[LJBRIDGE_TEST] PLAY_CZECH/PLAY_ENGLISH`) и вызывает `audio_worker.py` (`load(sequence=N, language=lang)` + `play()` / `stop()`), который декодирует оригинальный `.ogg` из соответствующего игрового PAK-архива.
4. **Исправление вёрстки заголовка**:
   - Заголовок `KCD2 LANGUAGE JOURNAL — МНОГОЯЗЫЧНЫЙ ЖУРНАЛ РЕЧИ` переведён на размер `17px` с шириной `425px`, чтобы не обрезаться.

---

## 3. Артефакты и проверка

| Артефакт | Размер | SHA-256 | Статус |
|---|---:|---|---|
| `experiments/08-core-dialogue-slice/lj_uiprobe_p1_journal.pak` | 128 689 | `83d957571be5cafd765fbc639779213ae5af432ae77653e940eafe909c098f3b` | Собран (`events_embedded: 63`, `embedded_glyphs: 737`) |
| `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\Data\lj_uiprobe.pak` | 128 689 | `83d957571be5cafd765fbc639779213ae5af432ae77653e940eafe909c098f3b` | Установлен в игру (`install_status: installed`) |
| `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\mod.manifest` | 462 | `322b846b2961476d3c760ccdf56e1d64dbba0fe4511d4f050da7b1c8d79b8b2a` | Установлен в игру |

### Результаты автотестов (`unittest`)
```powershell
python -X utf8 -m unittest discover -s "D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod\tests" -v
```
- `test_audio_worker.py` (3 теста) — **OK**
- `test_log_bridge.py` (`PLAY_CZECH`, `[LJBRIDGE_PLAY] seq=4 lang=english`, `[LJBRIDGE_STOP]`, truncation stop) — **OK**
- `test_p1_journal_ui.py` (структура PAK/XML, 737 глифов `DefineFont3`, регрессия 1–6 и 10, передача `seq=4`, дата/время `21.11.2026 04:33:43`, пагинация `list_next`/`list_prev`) — **OK**
- Итого: **Ran 7 tests in 3.087s — OK**.

---

## 4. Ограничения после Фазы P2 (что остаётся на Фазы P3–P5)
- Живой перехват новых реплик во время текущей игровой сессии (`SpeakLog -> SpeechEvent`) и разделение вкладок «Лента мира» / «Беседы» с постоянной базой истории — **Фаза P3**.
- Реальный плеер с перемоткой, изменением скорости и рабочей петлёй **Повтор A–B** (сейчас кнопка `Повтор A–B` переключает только метку состояния в UI), а также двунаправленный IPC со статусом `READY/BUSY/FAILED` — **Фаза P4**.
- Полноценный «Словарь» с сохранением на диск и экспортом — **Фаза P5**.
