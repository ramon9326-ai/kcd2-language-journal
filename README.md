# KCD2 Language Journal

Локальный инструмент для изучения чешского, английского и других языков по оригинальным игровым текстам и озвучке **Kingdom Come: Deliverance II** (без распространения игровых PAK/OGG-файлов).

## Что реализовано

- **Внутриигровой Scaleform/GFx-журнал (`Home`)**: собственный экран (`experiments/08-core-dialogue-slice/build_p1_journal.py`) с четырьмя вкладками («Лента мира», «Беседы», «Словарь», «Языки и настройки»), независимым языком интерфейса (`RU / EN / CS / PL`), тремя одновременными языковыми строками (основная + 2 учебные) и встроенным аудиоплеером (Play/Pause, Seek, A–B петля, скорость `0.75x / 1.0x / 1.25x`).
- **Супервизор и живой поток (`tools/journal_supervisor.py`)**: отслеживает `KCD2_SoundFramework.log` (`SpeakLog`) и `kcd.log`, записывает события в SQLite (`JournalDatabase`), обновляет `active_records.jsonl` и `lj_live_events.lua` и воспроизводит оригинальные OGG прямо из локальных игровых PAK (`experiments/04-player-controls/audio_worker.py`).
- **Профили, прохождения и переносимость (`.kcdlj`, `tools/profile_db.py`)**: изолированные профили и кампании, общий или раздельный словарь, резервные копии перед очисткой и экспорт/импорт `.kcdlj` без копирования игровых архивов.
- **Desktop-приложение (`desktop/app.py`, PySide6)**: автономный клиент для работы с базой, словарём и оригинальной озвучкой при закрытой KCD2, с установщиком (`desktop/installer/install_desktop.ps1`, `Install_Desktop.bat`) и скриптом сборки EXE (`desktop/build_desktop_exe.ps1`).

## Быстрый старт и тесты

Требуется Python 3.10+ (для запуска из исходников) и зависимости из `desktop/requirements.txt`:

```powershell
python -m unittest discover -s tests -v
```

Запуск Desktop-клиента из исходников:

```powershell
python -X utf8 desktop/app.py
```

Сборка автономного Windows EXE (при установленном PyInstaller):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File desktop\build_desktop_exe.ps1
```

## Документация

- Спецификация интерфейса: [docs/UI_SPEC_RU.md](docs/UI_SPEC_RU.md)
- Публикация Workshop и установщик: [docs/WORKSHOP_AND_INSTALLER.md](docs/WORKSHOP_AND_INSTALLER.md)
- План и этапы: [ROADMAP.md](ROADMAP.md)
- Управление языковыми пакетами: [docs/research/voice_pack_manager.md](docs/research/voice_pack_manager.md)

Free code signing provided by SignPath.io, certificate by SignPath Foundation.
