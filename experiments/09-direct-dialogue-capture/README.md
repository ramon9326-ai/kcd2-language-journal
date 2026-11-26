# Эксперимент с прямым захватом реплик

Команды запускаются из корня проекта. Наблюдатель читает существующие журналы игры и Supervisor. Вывод записывается в новый каталог.

~~~powershell
python -X utf8 experiments/09-direct-dialogue-capture/observe.py watch --seconds 180 --label npc_confirm --out logs/direct_npc_confirm
~~~

После READY провести диалог. Дождаться окончания записи или остановить наблюдатель через Ctrl+C. Результат — events.jsonl и report.json. Для каждого прогона использовать новое имя каталога. Отдельно прогнать короткий разговор с подтверждением, подсветку с отменой (если игра позволяет), длинную беседу с несколькими NPC и повторным входом, быстрое взаимодействие Ctrl, фоновую речь, тот же разговор без субтитров и внутриигровую кат-сцену. Тип ролика и наблюдаемое действие пометить отдельно. Сравнение принимает одинаковый ключ и единственного кандидата в обе стороны в заданном окне. Повторные строки сохраняются под разными диагностическими UID.

~~~powershell
python -X utf8 experiments/09-direct-dialogue-capture/observe.py replay --since '2026-11-23 19:57:37' --until '2026-11-23 19:57:49' --out logs/direct_dice_recheck
~~~

Replay читает текущие журналы. После ротации исходные события исследования доступны в сохранённом logs/direct_dice_20261123/events.jsonl.

### Проверка границ беседы

Готовая сборка — logs/direct_scene_probe_ready_20261123/lj_direct_scene. Повторная сборка:

~~~powershell
python -X utf8 experiments/09-direct-dialogue-capture/build_scene_probe.py logs/direct_scene_build
~~~

1. При закрытой игре скопировать папку lj_direct_scene в Mods. При использовании mod_order.txt добавить этот ID, сохранив прежний список для отката.
2. Войти в игровой мир и запустить наблюдатель в режиме watch. В консоли игры выполнить lj_direct_scene_start и закрыть консоль.
3. Начать беседу, задержаться на списке вариантов, выбрать ответ, выйти из беседы и снова обратиться к NPC. Повторить с двумя говорящими, Ctrl и самостоятельной репликой Генри. Проверить отдельным запуском без субтитров.
4. В игре выполнить lj_direct_scene_stop. Проверить события scene и номера проб в JSONL. Для отключения закрыть игру и убрать только папку пробника и его запись в mod_order.txt, если она добавлялась.

Пробник читает состояние игрока с интервалом таймера 100 мс до 1 800 вызовов и пишет только переходы. Пауза может влиять на игровой таймер. Состояние in_dialog_or_monologue называется так, потому что документация включает монологи. Lua-пробник собран и проверен по содержимому архива. Для проверки ABI и поведения нужен запуск игры с этим модом.

### Корреляция и сквозной замер

Запустить три процесса перед началом нового сценария. Использовать одну сессию Windows и игры. Desktop с наблюдателем запускается вместо обычного окна Desktop. В нём открыть ленту реплик нужной беседы, оставить окно видимым и дождаться окончания записи. Два первых процесса завершатся по таймеру. В последнем закрыть окно Desktop после проверки.

~~~powershell
python -X utf8 experiments/09-direct-dialogue-capture/observe.py watch --seconds 180 --window 0.1 --out logs/latency_run
python -X utf8 experiments/09-direct-dialogue-capture/timeline.py watch-db --db (Join-Path $env:LOCALAPPDATA 'KCD2LanguageJournal\journal.db') --out logs/latency_run/sqlite.jsonl --seconds 180
python -X utf8 experiments/09-direct-dialogue-capture/trace_desktop.py --out logs/latency_run/desktop.jsonl
~~~

~~~powershell
python -X utf8 experiments/09-direct-dialogue-capture/correlate.py logs/latency_run/events.jsonl --capture-id game_run_1 --out logs/latency_run/correlation.json
python -X utf8 experiments/09-direct-dialogue-capture/timeline.py report --capture logs/latency_run/events.jsonl --database logs/latency_run/sqlite.jsonl --desktop logs/latency_run/desktop.jsonl --out logs/latency_run/timeline.json
~~~

Результат correlation.json сохраняет кандидатов и статусы; исходные строки остаются в events.jsonl. Для capture-id использовать отдельное значение для каждого запуска игры. В timeline.json строка в ленте и видимый счётчик группы учитываются по-разному. Монотонная отметка SQLite означает первое чтение записи наблюдателем. Настенная метка SpeakLog оценивается отдельно. Наблюдение не измеряет фактический звуковой старт и не подтверждает вывод на монитор при перекрытом окне.
