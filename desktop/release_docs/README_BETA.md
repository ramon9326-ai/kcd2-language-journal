# KCD2 Language Journal · {{KCDLJ_VERSION}}

## Русский

### Требования и установка (Linux / Steam + Proton)

1. Нужна Linux x64 и **Kingdom Come: Deliverance II** в Steam (запуск через Proton).
2. Распакуйте архив и запустите `Install_KCD2_Language_Journal_Linux.sh` (или `chmod +x KCD2_Language_Journal-x86_64.AppImage && ./KCD2_Language_Journal-x86_64.AppImage --installer-gui`).
3. Мастер установки автоматически найдёт папку игры в Steam, создаст ярлыки в меню приложений и на рабочем столе, установит мод (`Mods/lj_uiprobe`, `.asi`-мосты) и настроит параметры запуска Steam (`steam_launch_wrapper.sh` + `WINEDLLOVERRIDES="dinput8=n,b"` для загрузки ASI Loader под Proton).
4. При отсутствии `dinput8.dll` или `KCD2_SoundFramework.asi` выберите в мастере «Скачать недостающие сторонние ASI-компоненты с GitHub» (с проверкой SHA-256) и оставьте включённым `SpeakLog=*`.
5. Запустите KCD2 из Steam. Нажмите **Home** в игре (для встроенного Scaleform-журнала) или используйте Desktop-приложение / **Home** (на X11; на Wayland можно назначить глобальный ярлык системы на `KCD2LanguageJournal.AppImage --toggle`).

### Требования и установка (Windows)

1. Нужны Windows x64 и Kingdom Come: Deliverance II из Steam. Офлайн-проверка установщика выполнена на Windows 11 x64. Предыдущая игровая проверка проекта проводилась на KCD2 1.5.6, Steam build 23914554. Оригинальная озвучка доступна для установленных в игре голосовых пакетов.
2. Закройте игру. Установите [Ultimate ASI Loader 10.0.4 x64](https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases) и [KCD2 Sound Framework 1.4.0](https://github.com/tkhquang/KCD2Tools/releases) по их инструкциям. Для Steam-версии файлы `dinput8.dll`, `KCD2_SoundFramework.asi` и его INI находятся в `Bin\Win64MasterMasterSteamPGO` в папке игры. Сохраните имеющийся совместимый загрузчик. В INI включите `SpeakLog=*` или используйте кнопку **Включить SpeakLog** в настройках журнала.
3. Распакуйте весь ZIP и запустите `Install_KCD2_Language_Journal.bat` (или `Install_KCD2_Language_Journal_Offline.bat` для полностью офлайн-установки без скачивания зависимостей). Можно выбрать папку по умолчанию (`%LOCALAPPDATA%\Programs\KCD2LanguageJournal`) или указать свою папку (например, `D:\KCD2LanguageJournal`). При отсутствии `dinput8.dll` или `KCD2_SoundFramework.asi` установщик предложит скачать их с официальных релизов GitHub с проверкой SHA-256 (при согласии `[y]`) и включить `SpeakLog=*`. Python и сетевой сервис журнала не требуются. EXE не подписан, поэтому Windows может показать SmartScreen. Файл `SHA256SUMS.txt` позволяет сверить целостность архива после загрузки.
4. Откройте журнал и в разделе **Языки и настройки** проверьте путь к игре и зависимости. Затем нажмите **Steam** в верхней панели и выберите свой профиль. Если Steam не сохранит изменения, полностью выйдите из него через меню и повторите подключение.
5. В KCD2 выберите оконный режим без рамки. Запустите игру из Steam, при необходимости поставьте её на паузу вручную. **Home** открывает или скрывает журнал, **Esc** скрывает оверлей. Для проверки захвата сыграйте короткий диалог, затем откройте журнал и прослушайте реплику по-чешски и по-английски, если установлены оба голосовых пакета.

### Обновление, удаление и отчёт тестировщика

- Перед обновлением закройте игру. Для резервной копии активной базы используйте SQLite Backup API. Для копирования файла вручную завершите Desktop и Supervisor и дождитесь окончания записи. История, профили и словарь находятся в `%LOCALAPPDATA%\KCD2LanguageJournal\journal.db`.
- Для обновления распакуйте новый ZIP и запустите установщик с тем же путём. Если версия 0.9.0 ещё работает в фоне, сначала закройте её и остановите её Supervisor. Просмотрите предупреждения о компонентах и настройках Steam.
- Для удаления полностью закройте KCD2 и Steam. Запустите `Uninstall_KCD2_Language_Journal.bat`. История и словарь сохраняются. Удаление восстанавливает параметры запуска Steam и сохраняет изменённые ASI. Если удаление остановилось с ошибкой, сохраните её текст и повторите после устранения причины.
- Проверьте чистую установку, пустой журнал, захват с субтитрами и без них, воспроизведение, Home/Esc, закрытие окна во время воспроизведения, перезапуск кнопкой **HUD**, обновление и удаление. При отчёте укажите версию Windows, сборку KCD2, настройки окна игры, шаги и фактический результат.
- При сбое в первую очередь используйте встроенный санитизированный диагностический экспорт (вкладка **Языки и настройки**), который автоматически удаляет личные пути и данные Steam. Не отправляйте необработанную базу `journal.db` или сырые логи целиком без проверки на личные пути. При смене фокуса звук игры может меняться. Пауза игры ручная.

## English

### Requirements and installation (Linux / Steam + Proton)

1. Requires 64-bit Linux and the Steam edition of **Kingdom Come: Deliverance II** (running via Proton).
2. Extract the archive and run `Install_KCD2_Language_Journal_Linux.sh` (or `chmod +x KCD2_Language_Journal-x86_64.AppImage && ./KCD2_Language_Journal-x86_64.AppImage --installer-gui`).
3. The setup wizard automatically detects your Steam KCD2 folder, creates Desktop and Application Menu shortcuts, installs the game mod (`Mods/lj_uiprobe`, `.asi` bridges), and configures Steam Launch Options (`steam_launch_wrapper.sh` + `WINEDLLOVERRIDES="dinput8=n,b"` so Proton loads the ASI Loader).
4. If `dinput8.dll` or `KCD2_SoundFramework.asi` are missing, select the GitHub download option (SHA-256 verified) and keep `SpeakLog=*` enabled.
5. Start KCD2 from Steam. Press **Home** in-game (Scaleform journal) or use the Desktop app / **Home** (on X11; on Wayland, bind a system shortcut to `KCD2LanguageJournal.AppImage --toggle`).

### Requirements and installation (Windows)

1. Use 64-bit Windows and the Steam edition of Kingdom Come: Deliverance II. The offline installer check ran on Windows 11 x64. Earlier live project testing used KCD2 1.5.6, Steam build 23914554. Original voice playback requires the corresponding voice packs installed in the game.
2. Exit the game. Install [Ultimate ASI Loader 10.0.4 x64](https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases) and [KCD2 Sound Framework 1.4.0](https://github.com/tkhquang/KCD2Tools/releases) using their instructions. For Steam, `dinput8.dll`, `KCD2_SoundFramework.asi` and its INI go in the game's `Bin\Win64MasterMasterSteamPGO` directory. Keep any existing compatible ASI loader. Enable `SpeakLog=*` in the INI or use the **Enable SpeakLog** action in the Journal settings.
3. Extract the entire ZIP and run `Install_KCD2_Language_Journal.bat` (or `Install_KCD2_Language_Journal_Offline.bat` for a strictly offline install). You can use the default folder (`%LOCALAPPDATA%\Programs\KCD2LanguageJournal`) or choose a custom folder (e.g. `D:\KCD2LanguageJournal`). If `dinput8.dll` or `KCD2_SoundFramework.asi` are missing, the interactive installer offers to download them from official GitHub releases with SHA-256 verification (`[y/N]`) and enable `SpeakLog=*`. The Journal needs no Python installation or online service. The EXE is unsigned, so Windows may show a SmartScreen prompt. Use `SHA256SUMS.txt` to verify the extracted files.
4. Open the Journal and check the game path and dependencies under **Languages and Settings**. Use **Steam** in the top bar to connect your profile. If Steam overwrites the options, fully exit Steam from its menu and reconnect.
5. Set the game to borderless windowed mode. Start KCD2 from Steam and pause the game manually if needed. Press **Home** to show or hide the Journal and **Esc** to hide it. Play through a short dialogue and check both Czech and English playback if both voice packs are installed.

### Updating, uninstalling and reporting results

- Exit the game before updating. Use the SQLite Backup API to copy a database while it is active. To copy the file directly, exit Desktop and Supervisor and wait for writes to finish. History, profiles and vocabulary live in `%LOCALAPPDATA%\KCD2LanguageJournal\journal.db`.
- To update, extract the new ZIP and run the installer against the same location. If 0.9.0 is still running in the background, close it and stop its Supervisor first. Review any component or Steam messages.
- To uninstall, fully exit KCD2 and Steam, then run `Uninstall_KCD2_Language_Journal.bat`. History and vocabulary are preserved. The uninstaller restores Steam launch options and preserves any changed ASI files. If it stops with an error, save the message and retry after resolving it.
- Test a clean install, an empty journal, capture with subtitles on and off, playback, Home/Esc, closing during playback, restarting via **HUD**, updating and uninstalling. Report your Windows version, game build, window mode, steps and observed result.
- For crashes, prefer the built-in sanitized diagnostic export (under **Languages and Settings**), which strips personal file paths and Steam details. Do not share your full `journal.db` or unredacted raw logs. Game audio can change when the overlay takes focus. Pause the game manually.
