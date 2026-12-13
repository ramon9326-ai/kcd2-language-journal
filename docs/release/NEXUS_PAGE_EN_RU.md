# KCD2 Language Journal — Nexus page draft / черновик страницы

Status: draft for review. Nothing has been submitted or published. Final 0.9.3 gameplay acceptance and Nexus handling of nested archives remain open. Text, AI classification, categories and permissions must be reviewed before use.

## Title / Название

**KCD2 Language Journal — Learn Languages While Playing**

## Short description / Краткое описание

**EN:** A dialogue journal and language-learning companion for Kingdom Come: Deliverance II. Review conversations, compare languages and replay locally installed game voices. Public beta.

**RU:** Журнал диалогов и помощник для изучения языков в Kingdom Come: Deliverance II. Просматривайте разговоры, сравнивайте языки и воспроизводите установленную игровую озвучку. Публичная бета.

## Full description — English

### About

KCD2 Language Journal is a Windows desktop companion and overlay for players who want to revisit Kingdom Come: Deliverance II dialogue while learning languages. It records supported spoken dialogue events and lets you review conversations and world lines later. This is the first public beta; capture coverage and compatibility still need independent player feedback.

### Features

- Review captured dialogue history and search for lines.
- Display a primary language alongside two learning languages where matching game text is available.
- Play locally installed original game audio, adjust speed, seek and repeat an A–B segment. The relevant voice packs must be installed; original voice audio is not available for every language.
- Save vocabulary, use profiles and separate playthroughs, and export or import a journal.
- Use the standalone desktop window or open the overlay with Home and close it with Esc. Pause the game manually when needed.

### Requirements

- 64-bit Windows, Steam and an installed PC copy of Kingdom Come: Deliverance II. The release is a beta; not every Windows or game version has been tested.
- [Ultimate ASI Loader](https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases), compatible x64 build, and the ASI build of [KCD2 Sound Framework](https://www.nexusmods.com/kingdomcomedeliverance2/mods/3860). They are installed separately. A previous project test used versions 10.0.4 and 1.4.0 respectively; this is not a guarantee of compatibility with all versions or mod combinations.
- Game text and audio language packs for the languages you want to use. The package does not include game PAKs, voice recordings or the third-party game dependencies.

### Installation

1. Close the game. Back up your existing Journal data before updating an older installation.
2. Install the ASI loader and the ASI edition of Sound Framework following their authors’ instructions. If another mod already uses an ASI loader, check compatibility and do not overwrite it blindly.
3. Extract the entire Journal ZIP and run `Install_KCD2_Language_Journal.bat`. The installer shows the application location and available integration options. Review dependency status and enable Sound Framework SpeakLog as described in the included guide.
4. If you choose Steam integration, close Steam first when instructed; the Journal configures launch options for the selected profile. Start the game in borderless windowed mode and open the Journal overlay with Home. Pause the game manually when needed.

### Updating and removal

Extract the new version and run its installer using the same application location. Close the game and Steam when changing game components or launch options. Run `Uninstall_KCD2_Language_Journal.bat` from the extracted package or the installed uninstaller. User data is kept unless you explicitly request its removal; back it up before any maintenance. Modified user files and libraries are preserved or cause an update to stop rather than being silently overwritten.

### FAQ and known limitations

**Does the package contain the game or its voice files?** No. It reads resources from your own installation. Appropriate language packs are required.

**Does the overlay pause the game automatically?** No; pause manually.

**Will every event and every mod combination work?** Not guaranteed. This beta needs testing across game versions, display configurations and other mods. Voice capture depends on external components and configuration. Steam Workshop, Vortex integration and automatic updates are not claimed as supported.

**Does it connect to the internet?** Audio and journal operation use local files. Optional voice-pack assistance opens the Steam console and copies a `download_depot` command; you choose whether to run it, and Steam performs the download. Steam integration can modify the selected profile’s launch options. Nexus policy review of these behaviours is pending.

### Reporting problems

Please include Journal version, Windows and game versions, versions of both dependencies, display mode, reproduction steps and expected versus actual behaviour. Review diagnostics for private information before sharing. Do not post your full SQLite database, entire journal, unredacted Steam configuration or personal paths publicly.

### Credits and AI disclosure

- Ultimate ASI Loader: ThirteenAG and contributors; downloaded separately.
- KCD2 Sound Framework: tkhquang and contributors; downloaded separately.
- Kingdom Come: Deliverance II, its assets and recordings belong to their respective rights holders. This project is not presented as officially endorsed by Warhorse Studios.
- Generative AI was used substantially in implementation, testing, project documentation and page preparation. The application’s three identified graphical assets were generated with Antigravity, as confirmed by the project owner. The underlying model, conditions of use and exact Nexus classification remain to be confirmed before submission.
- Third-party software notices and corresponding-source instructions are included in the distribution.

### Changelog

**0.9.3 — first public beta candidate.** Dialogue journal and desktop overlay, language comparison, locally sourced voice playback, profiles, vocabulary and installation/update tools. This describes the first public candidate rather than a comparison with a previously published release.

## Полное описание — русский перевод

### О проекте

KCD2 Language Journal — приложение и оверлей для Windows, позволяющие вернуться к диалогам Kingdom Come: Deliverance II при изучении языков. Журнал сохраняет поддерживаемые события произнесённых реплик и позволяет позже просматривать разговоры и мировые реплики. Это первая публичная бета: полнота захвата и совместимость нуждаются в независимой проверке игроков.

### Возможности

- История захваченных реплик и поиск.
- Основной и два изучаемых языка при наличии соответствующих игровых текстов.
- Воспроизведение локальной оригинальной озвучки, изменение скорости, перемотка и повтор участка A–B. Нужны установленные голосовые пакеты; оригинальная озвучка доступна не для всех языков.
- Личный словарь, профили и отдельные прохождения, экспорт и импорт журнала.
- Отдельное окно или оверлей: Home — открыть, Esc — закрыть. Игру при необходимости нужно ставить на паузу вручную.

### Требования

Нужны 64-битная Windows, Steam, установленная PC-версия игры, совместимый x64 [Ultimate ASI Loader](https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases) и ASI-версия [KCD2 Sound Framework](https://www.nexusmods.com/kingdomcomedeliverance2/mods/3860), устанавливаемые отдельно. Ранее проверялись версии 10.0.4 и 1.4.0; совместимость со всеми версиями и модами не гарантируется. Игровые языковые пакеты, PAK и сторонние игровые зависимости в архив журнала не входят.

### Установка, обновление и удаление

Закройте игру и создайте резервную копию данных журнала. Установите зависимости по инструкциям авторов, не перезаписывая существующий загрузчик ASI без проверки. Полностью распакуйте ZIP и запустите `Install_KCD2_Language_Journal.bat`. Проверьте зависимости и SpeakLog по прилагаемой инструкции. При настройке Steam закройте его, когда потребуется; запускайте игру в оконном режиме без рамки.

Для обновления используйте тот же каталог установки. Для удаления запустите `Uninstall_KCD2_Language_Journal.bat` или установленный деинсталлятор; пользовательские данные сохраняются, если явно не выбрать их удаление. Резервная копия перед обслуживанием по-прежнему рекомендуется.

### Ограничения и связь

Это бета: полнота захвата, совместимость с версиями игры и другими модами не гарантируются. Автоматическая пауза, Steam Workshop, интеграция с Vortex и автообновление не заявлены. Основные функции журнала используют локальные файлы. Дополнительная функция открывает консоль Steam и копирует команду `download_depot`; загрузку пользователь запускает через Steam. Настройка интеграции может изменить LaunchOptions выбранного профиля. Применимость правил Nexus к этим действиям уточняется.

При сообщении об ошибке укажите версии журнала, Windows, игры и зависимостей, режим отображения, шаги и ожидаемый/фактический результат. Не публикуйте полную SQLite, весь журнал, неотредактированные настройки Steam или личные пути.

### Благодарности и ИИ

Ultimate ASI Loader — ThirteenAG и участники; KCD2 Sound Framework — tkhquang и участники. Они скачиваются отдельно. Игровые материалы принадлежат их правообладателям; официальное одобрение Warhorse не заявляется. Генеративный ИИ существенно использовался для реализации, тестирования, документации и подготовки страницы; владелец подтвердил, что три графических ресурса созданы в Antigravity. Конкретная модель, условия использования и классификация Nexus уточняются.

## File descriptions / Описание файлов

**Main file — EN:** KCD2 Language Journal 0.9.3 Public Beta for 64-bit Windows. Extract the complete archive and run the included installer. See requirements and instructions before installing.

**Основной файл — RU:** Публичная бета 0.9.3 для 64-битной Windows. Полностью распакуйте архив и запустите установщик; сначала ознакомьтесь с требованиями и инструкцией.

**Corresponding sources — EN:** Source archives and build materials for third-party libraries distributed with this release. This is not the application’s complete source code. Hosting format and access location are pending confirmation.

**Соответствующие исходники — RU:** Исходники сторонних библиотек и материалы для их сборки. Это не полный исходный код приложения. Формат и место размещения ещё уточняются.

## Categories and tags / Категории и теги

Recommended category: **Utilities**; **User Interface** is an alternative. Both are listed for [Kingdom Come: Deliverance II on Nexus](https://www.nexusmods.com/kingdomcomedeliverance2/mods/categories). Recommended tags, subject to the actual upload form: **Quality of Life**, **User Interface**, **AI-Generated Content** and **AI Media**. The page text is AI-generated and three distributed graphics were generated with Antigravity; describe the actual human/AI contribution accurately under the [AI policy](https://help.nexusmods.com/article/180-ai-policy-changes-2026). Do not claim Vortex compatibility or choose rights/AI-use permissions without the owner’s decision.

**RU:** Рекомендуемая категория — **Utilities**, альтернатива — **User Interface**. Предварительные теги: **Quality of Life**, **User Interface**, **AI-Generated Content** и **AI Media**; окончательно сверить поля формы и раскрытие с правилами Nexus. Разрешения на повторное использование и обучение ИИ выбирает владелец.

## Pinned testing invitation / Закреплённое приглашение

**EN:** Thank you for trying this public beta. Please include your Journal, Windows, game and dependency versions, display mode, steps to reproduce, and expected and actual results. Review logs for private information before sharing; please do not post your full database or Steam configuration.

**RU:** Спасибо за проверку публичной беты. Укажите версии журнала, Windows, игры и зависимостей, режим отображения, шаги воспроизведения и ожидаемый и фактический результат. Проверьте журналы на личные данные; не публикуйте полную базу или конфигурацию Steam.

## Video outline / Сценарий видео, 30–60 секунд

1. 0–8 s: overlay over gameplay — “Review dialogue while you play” / «Возвращайтесь к диалогам во время игры».
2. 8–18 s: three language columns — “Compare available languages” / «Сравнивайте доступные языки».
3. 18–30 s: voice, seek, speed and A–B — “Replay locally installed voices” / «Повторяйте установленную игровую озвучку».
4. 30–42 s: history and search — “Find the conversation again” / «Найдите нужный разговор».
5. 42–55 s: vocabulary and profile — “Save words for later” / «Сохраняйте слова на потом».
6. End card: “Public Beta — requirements and feedback in description” / «Публичная бета — требования и обратная связь в описании».

Use only cleared/current media, remove personal data and identify AI-generated promotional content as required. Actual gameplay footage of final 0.9.3 is not yet confirmed.
