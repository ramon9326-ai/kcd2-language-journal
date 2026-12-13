# Nexus support enquiry — draft / черновик обращения

Do not send without the owner’s explicit instruction. Add a mod-page link only if a draft/page exists and the support process requires it. The owner has not authorised disclosure of the application’s complete source code; ask before offering it.

## English

**Subject:** KCD2 Language Journal: PyInstaller runtime ZIP and corresponding source archives

Hello Nexus Mods Support,

I am preparing the first public beta of KCD2 Language Journal, a Windows desktop companion and overlay for Kingdom Come: Deliverance II. It reads dialogue-related information and game voice files from the user’s local installation; game assets and third-party game dependencies are not redistributed in its archive. The package contains a PyInstaller onedir EXE, our ASI helpers and PowerShell installation/removal scripts.

The standard PyInstaller runtime includes `_internal/base_library.zip`, a non-password-protected Python standard-library archive inside the outer release ZIP. A separate corresponding-source archive for third-party components currently contains eight unmodified upstream `.tar.gz`/`.tar.xz` source archives and build instructions. Your scan guidance says uploads with nested archives are rejected. Is an exception or approved packaging approach available for the standard PyInstaller runtime? May the source materials be uploaded in another approved form, or should they be hosted outside Nexus under the distributor’s control?

The application itself does not download game voices. On the user’s request, a feature copies a Steam `download_depot` command and opens the Steam console; the user must run the command in Steam, and Steam downloads the depot. Optional Steam launch integration modifies the chosen profile’s launch options. Please let me know whether this workflow requires additional review or disclosures under your rules concerning network-enabled executables.

The application and some artwork were created with substantial generative-AI assistance; the graphics were generated using Antigravity. I will use the applicable disclosure and permissions fields and supply relevant attribution. Please advise if you need further technical details to assess the package and its scan status.

Thank you.

## Русский перевод

**Тема:** KCD2 Language Journal: встроенный архив среды PyInstaller и архивы соответствующих исходников

Здравствуйте!

Я готовлю первую публичную бету KCD2 Language Journal — приложения для Windows и оверлея к Kingdom Come: Deliverance II. Оно читает сведения о диалогах и игровые аудиофайлы из локальной установки пользователя; игровые ресурсы и сторонние игровые зависимости в нашем архиве не распространяются. Пакет содержит EXE PyInstaller в формате onedir, собственные ASI-модули и PowerShell-скрипты установки и удаления.

Стандартная среда PyInstaller содержит `_internal/base_library.zip` — незапароленный архив стандартной библиотеки Python внутри основного ZIP. Отдельный комплект соответствующих исходников сторонних компонентов сейчас включает восемь неизменённых архивов `.tar.gz`/`.tar.xz` и инструкции сборки. В правилах проверки сказано, что вложенные архивы отклоняются. Возможны ли исключение или разрешённый формат для стандартной среды PyInstaller? Можно ли разместить исходники в другом разрешённом формате либо следует хранить их вне Nexus под контролем распространителя?

Приложение само не скачивает игровую озвучку. По запросу пользователя функция копирует команду Steam `download_depot` и открывает консоль Steam; команду пользователь запускает самостоятельно, а загрузку выполняет Steam. Дополнительная интеграция может изменять параметры запуска выбранного профиля Steam. Требуется ли для этих действий дополнительная проверка или раскрытие в рамках правил о сетевых функциях EXE?

При разработке приложения и части графики существенно использовался генеративный ИИ; графика создана с использованием Antigravity. Я заполню соответствующие поля раскрытия и разрешений и укажу авторство. Сообщите, нужны ли дополнительные технические сведения для проверки пакета.

Спасибо!
