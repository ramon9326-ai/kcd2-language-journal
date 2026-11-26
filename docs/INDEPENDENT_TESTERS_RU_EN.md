# KCD2 Language Journal — независимая проверка / independent testing

## Русский

Проверяйте только версионированный ZIP, предоставленный разработчиком. Уточните номер версии и SHA-256 архива в сопроводительном сообщении. Для проверки нужен отдельный компьютер с Windows x64, Steam и установленной Kingdom Come: Deliverance II.

1. Закройте игру. Найдите её каталог через Steam, выбрав управление установленными файлами в свойствах игры. Создайте резервную копию личных данных журнала, если он уже установлен. Для работающей базы используйте SQLite Backup API или завершите Desktop и Supervisor перед копированием.
2. Установите [Ultimate ASI Loader](https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases) и [KCD2 Sound Framework](https://github.com/tkhquang/KCD2Tools/releases) по инструкциям авторов. Предыдущая игровая проверка использовала версии 10.0.4 x64 и 1.4.0 соответственно. Убедитесь, что в `Bin\Win64MasterMasterSteamPGO` находятся совместимый `dinput8.dll`, `KCD2_SoundFramework.asi` и его INI. Если загрузчик ASI уже используется другим модом, сохраните его и проверьте совместимость.
3. Распакуйте ZIP целиком и запустите `Install_KCD2_Language_Journal.bat`. В настройках журнала проверьте путь к игре, состояние зависимостей и параметр `SpeakLog=*`. Включить его можно в INI или кнопкой в приложении.
4. Подключите Steam кнопкой в верхней панели, выбрав нужный профиль. Запустите игру в оконном режиме без рамки. При необходимости вручную поставьте игру на паузу. Проверьте Home и Esc.
5. Пройдите диалог с субтитрами и без них. Проверьте порядок реплик, варианты ответа и оригинальную озвучку для установленных языковых пакетов. Проверьте закрытие окна во время проигрывания, повторный запуск и кнопку HUD.
6. Установите следующую версию поверх предыдущей, затем удалите приложение при закрытых игре и Steam. Проверьте сохранность истории, словаря, сторонних модов и исходных Steam LaunchOptions.

В отчёте укажите номер и SHA-256 ZIP, версию Windows и игры, установленные зависимости, шаги, ожидаемый и фактический результат. При сбое приложите `crash.log` и `supervisor.log` из `%LOCALAPPDATA%\KCD2LanguageJournal` после проверки на личные данные.

После установки лицензии и документация находятся в `%LOCALAPPDATA%\Programs\KCD2LanguageJournal\_internal`: каталог `licenses` и файлы `THIRD_PARTY_LICENSES.md`, `README_BETA.md` и `INDEPENDENT_TESTERS_RU_EN.md`. При выборе другого каталога установки откройте его папку `_internal`.

## English

Test the versioned ZIP supplied by the developer. Confirm its version and SHA-256 against the accompanying message. Use another 64-bit Windows computer with Steam and Kingdom Come: Deliverance II installed.

1. Exit the game. Find its installation directory through Steam’s installed-files settings. Back up existing Journal data. Use the SQLite Backup API for an active database, or close Desktop and Supervisor before copying it.
2. Install [Ultimate ASI Loader](https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases) and [KCD2 Sound Framework](https://github.com/tkhquang/KCD2Tools/releases) following their authors’ instructions. Previous live tests used versions 10.0.4 x64 and 1.4.0 respectively. Check that a compatible `dinput8.dll`, `KCD2_SoundFramework.asi` and its INI are in `Bin\Win64MasterMasterSteamPGO`. Preserve any ASI loader already used by another mod and check compatibility.
3. Extract the entire ZIP and run `Install_KCD2_Language_Journal.bat`. Check the game directory, dependency status and `SpeakLog=*` in Journal settings. You can enable SpeakLog in the INI or with the application button.
4. Connect Steam using the top-bar button and select the intended profile. Start the game in borderless windowed mode. Pause it manually when needed. Check Home and Esc.
5. Play a dialogue with subtitles enabled and disabled. Check line order, response options and original voices for installed language packs. Close the window during playback, reopen it and test the HUD button.
6. Update an existing installation, then uninstall with the game and Steam closed. Check that history, vocabulary, other mods and the original Steam LaunchOptions are preserved.

Report the ZIP version and SHA-256, Windows and game versions, dependencies, steps, expected and observed results. For a failure, include `crash.log` and `supervisor.log` from `%LOCALAPPDATA%\KCD2LanguageJournal` after reviewing them for personal information.

After installation, licenses and documentation are in `%LOCALAPPDATA%\Programs\KCD2LanguageJournal\_internal`: the `licenses` directory and `THIRD_PARTY_LICENSES.md`, `README_BETA.md`, and `INDEPENDENT_TESTERS_RU_EN.md`. If you chose another installation directory, open its `_internal` folder.
