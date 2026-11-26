# KCD2 Language Journal · 0.9.2-beta

## Русский

### Требования и установка

1. Нужны Windows x64 и Kingdom Come: Deliverance II из Steam. Офлайн-проверка установщика выполнена на Windows 11 x64. Предыдущая игровая проверка проекта проводилась на KCD2 1.5.6, Steam build 23914554. Оригинальная озвучка доступна для установленных в игре голосовых пакетов.
2. Закройте игру. Установите [Ultimate ASI Loader 10.0.4 x64](https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases) и [KCD2 Sound Framework 1.4.0](https://github.com/tkhquang/KCD2Tools/releases) по их инструкциям. Для Steam-версии файлы `dinput8.dll`, `KCD2_SoundFramework.asi` и его INI находятся в `Bin\Win64MasterMasterSteamPGO` в папке игры. Сохраните имеющийся совместимый загрузчик. В INI включите `SpeakLog=*` или используйте кнопку **Включить SpeakLog** в настройках журнала.
3. Распакуйте весь ZIP и запустите `Install_KCD2_Language_Journal.bat`. Приложение устанавливается в `%LOCALAPPDATA%\Programs\KCD2LanguageJournal`. Установщик добавляет два ASI журнала и создаёт ярлыки. Python и сетевой сервис журнала не требуются. EXE не подписан, поэтому Windows может показать SmartScreen. Файл `SHA256SUMS.txt` позволяет сверить целостность архива после загрузки.
4. Откройте журнал и в разделе **Языки и настройки** проверьте путь к игре и зависимости. Затем нажмите **Steam** в верхней панели и выберите свой профиль. Если Steam не сохранит изменения, полностью выйдите из него через меню и повторите подключение.
5. В KCD2 выберите оконный режим без рамки. Запустите игру из Steam, при необходимости поставьте её на паузу вручную. **Home** открывает или скрывает журнал, **Esc** скрывает оверлей. Для проверки захвата сыграйте короткий диалог, затем откройте журнал и прослушайте реплику по-чешски и по-английски, если установлены оба голосовых пакета.

### Обновление, удаление и отчёт тестировщика

- Перед обновлением закройте игру. Для резервной копии активной базы используйте SQLite Backup API. Для копирования файла вручную завершите Desktop и Supervisor и дождитесь окончания записи. История, профили и словарь находятся в `%LOCALAPPDATA%\KCD2LanguageJournal\journal.db`.
- Для обновления распакуйте новый ZIP и запустите установщик с тем же путём. Если версия 0.9.0 ещё работает в фоне, сначала закройте её и остановите её Supervisor. Просмотрите предупреждения о компонентах и настройках Steam.
- Для удаления полностью закройте KCD2 и Steam. Запустите `Uninstall_KCD2_Language_Journal.bat`. История и словарь сохраняются. Удаление восстанавливает параметры запуска Steam и сохраняет изменённые ASI. Если удаление остановилось с ошибкой, сохраните её текст и повторите после устранения причины.
- Проверьте чистую установку, пустой журнал, захват с субтитрами и без них, воспроизведение, Home/Esc, закрытие окна во время воспроизведения, перезапуск кнопкой **HUD**, обновление и удаление. При отчёте укажите версию Windows, сборку KCD2, настройки окна игры, шаги и фактический результат.
- При сбое приложите `crash.log`, `supervisor.log` или `overlay_focus.log` из `%LOCALAPPDATA%\KCD2LanguageJournal` при наличии. Перед отправкой проверьте логи на личные пути. При смене фокуса звук игры может меняться. Пауза игры ручная.

## English

### Requirements and installation

1. Use 64-bit Windows and the Steam edition of Kingdom Come: Deliverance II. The offline installer check ran on Windows 11 x64. Earlier live project testing used KCD2 1.5.6, Steam build 23914554. Original voice playback requires the corresponding voice packs installed in the game.
2. Exit the game. Install [Ultimate ASI Loader 10.0.4 x64](https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases) and [KCD2 Sound Framework 1.4.0](https://github.com/tkhquang/KCD2Tools/releases) using their instructions. For Steam, `dinput8.dll`, `KCD2_SoundFramework.asi` and its INI go in the game's `Bin\Win64MasterMasterSteamPGO` directory. Keep any existing compatible ASI loader. Enable `SpeakLog=*` in the INI or use the **Enable SpeakLog** action in the Journal settings.
3. Extract the entire ZIP and run `Install_KCD2_Language_Journal.bat`. The installer puts the app in `%LOCALAPPDATA%\Programs\KCD2LanguageJournal`, installs the two Journal ASIs and creates shortcuts. The Journal needs no Python installation or online service. The EXE is unsigned, so Windows may show a SmartScreen prompt. Use `SHA256SUMS.txt` to verify the extracted files.
4. Open the Journal and check the game path and dependencies under **Languages and Settings**. Use **Steam** in the top bar to connect your profile. If Steam overwrites the options, fully exit Steam from its menu and reconnect.
5. Set the game to borderless windowed mode. Start KCD2 from Steam and pause the game manually if needed. Press **Home** to show or hide the Journal and **Esc** to hide it. Play through a short dialogue and check both Czech and English playback if both voice packs are installed.

### Updating, uninstalling and reporting results

- Exit the game before updating. Use the SQLite Backup API to copy a database while it is active. To copy the file directly, exit Desktop and Supervisor and wait for writes to finish. History, profiles and vocabulary live in `%LOCALAPPDATA%\KCD2LanguageJournal\journal.db`.
- To update, extract the new ZIP and run the installer against the same location. If 0.9.0 is still running in the background, close it and stop its Supervisor first. Review any component or Steam messages.
- To uninstall, fully exit KCD2 and Steam, then run `Uninstall_KCD2_Language_Journal.bat`. History and vocabulary are preserved. The uninstaller restores Steam launch options and preserves any changed ASI files. If it stops with an error, save the message and retry after resolving it.
- Test a clean install, an empty journal, capture with subtitles on and off, playback, Home/Esc, closing during playback, restarting via **HUD**, updating and uninstalling. Report your Windows version, game build, window mode, steps and observed result.
- For crashes, attach `crash.log`, `supervisor.log` or `overlay_focus.log` from `%LOCALAPPDATA%\KCD2LanguageJournal` if present. Review logs for personal file paths before sharing. Game audio can change when the overlay takes focus. Pause the game manually.
