# Распространение через Steam Workshop и установка Desktop-приложения

## 1. Ограничения Steam Workshop и Steamworks
- Подписка на мод в **Steam Workshop** скачивает файлы модификации в папку `steamapps/workshop/content/1771300/<id>/`, но **не выполняет** внешние Windows-установщики и **не создаёт** ярлыки рабочего стола или записи в реестре ОС автоматически.
- Механизм `InstallScript` (`Steamworks`) предназначен для владельца основного приложения/депо, а не для обычного автора модификации в Workshop.
- Поэтому мод не пытается скрыто запускать `.exe` или изменять систему без явного согласия пользователя.

## 2. Надёжная схема распространения
1. **Игровой мод (Workshop):**
   - Поставляется `Mods/lj_uiprobe/` (`mod.manifest`, `Data/lj_uiprobe.pak` — только собственный UI, Lua-скрипты и шрифт).
   - Оригинальные игровые `.pak`, `.ogg` и тексты локализаций игры в поставку мода и установщика **не включаются**.
2. **Desktop-приложение (`KCD2 Language Journal Desktop`):**
   - Ссылка на проверенный релиз с SHA-256 контрольными суммами публикуется на странице Workshop (или в описании мода).
   - Установка выполняется добровольно через `Install_Desktop.bat` / `desktop/installer/install_desktop.ps1`:
     - устанавливает приложение в `%LOCALAPPDATA%\Programs\KCD2LanguageJournal`;
     - создаёт `install_manifest.json` с SHA-256 всех установленных файлов;
     - по согласию пользователя создаёт ярлыки `KCD2 Language Journal.lnk` на рабочем столе и в меню «Пуск»;
     - пользовательские профили, SQLite-база `journal.db`, словарь и бэкапы `.kcdlj` хранятся отдельно в `%LOCALAPPDATA%\KCD2LanguageJournal`.
3. **Удаление (`uninstall_desktop.ps1`):**
   - Удаляет ярлыки и папку программы `%LOCALAPPDATA%\Programs\KCD2LanguageJournal`, **сохраняя** пользовательские данные в `%LOCALAPPDATA%\KCD2LanguageJournal` (если явно не передан флаг `-RemoveUserData`).
