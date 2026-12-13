# Nexus Mods — статус подготовки KCD2 Language Journal

Обновлено: 28.11.2026. Цель: первый публичный выпуск Public Beta. Ничего не опубликовано и не загружено на Nexus; окончательное разрешение владельца требуется до публикации.

## Подтверждено

- **Контрольная сборка тестеров (`0.9.3`)** сохранена без изменений в `desktop/release/checkpoints/0.9.3-tester-20261128/`:
  - `KCD2_Language_Journal_0.9.3.zip`: `44001311e136ff70a37e1086e9e168b4a5455652c789f2ca898e3ef7a95e8835`
  - `KCD2_Language_Journal_0.9.3-sources.zip`: `09c94e12f420b6c50ef3104a12403b1475caea3d676f111da5b92b7aafc64d2b`
- **Новая сборка `0.9.4-beta`** полностью собрана и проверена (`status: VERIFIED`, `prepare_release.ps1` + `verify_public_beta.ps1` сценарии A–E, 170 изолированных + 6 `real_game_pak_ro` тестов, 289 записей SHA-256):
  - `KCD2_Language_Journal_0.9.4-beta.zip`: `344b0cb8b8f828564d7fd6483de779c0d9fd65ddce5fd72c5ea5b1cb8fcfdb7f`
  - `KCD2_Language_Journal_0.9.4-beta-sources.zip`: `f8f38d7c3cbd3c9dd9c7b8a457efdacf3f4ff5131e19cf6a254c7e2932052483`
  - `libsndfile_x64.dll`: `debf66ff04203b1649c6a3c145d379b4a9dbab8720495050b76d786f84b8eac1` (дополнительно проверена на реальных игровых `.ogg` из `czech-part0.pak`).
- **Исправления в `0.9.4-beta`**:
  - Восстановление после прерванного обновления: `install_desktop.ps1` перечитывает `install_manifest.json` после `Invoke-KcdRecoverUpdate`.
  - Скачивание зависимостей в интерактивном установщике: явное согласие `[y/N]`, закреплённые SHA-256 для `dinput8.dll` (`aefcb1...`) и `KCD2_SoundFramework.asi` (`f7ba7f...`), запрет перезаписи существующих файлов + отдельный `Install_KCD2_Language_Journal_Offline.bat` (`-OfflineOnly`) для Nexus.
  - Устойчивость `journal_supervisor.py`: очередь `pending_sub_lines` предотвращает потерю и дублирование субтитров при временных `sqlite3.Error` (подтверждено `tests/test_supervisor_db_retry.py`).
  - В `tools/profile_db.py` сохранён режим `PRAGMA synchronous=FULL` (по умолчанию в SQLite) для максимальной сохранности пользовательской истории при потере питания.
  - В `desktop/release_docs/README_BETA.md` добавлены инструкции по офлайн-установщику, пользовательскому пути и рекомендации использовать встроенный санитизированный диагностический экспорт вместо сырых логов.
- Владельцем подтверждено: `kcd2_journal.ico`, `kcd2_journal_icon.png`, `hare_back.png` созданы нейросетью Antigravity.

## Открытые вопросы перед публикацией на Nexus

1. Сбор и обработка обратной связи от независимых тестировщиков `0.9.3`.
2. Согласование с поддержкой Nexus (`docs/release/NEXUS_SUPPORT_EN_RU.md`): вложенный `_internal/base_library.zip`, размещение `-sources.zip` и функция Steam `download_depot` / опциональное скачивание зависимостей (`Install_KCD2_Language_Journal_Offline.bat` как офлайн-вариант).
3. Актуальные скриншоты и видео версии `0.9.4-beta` (или финальной бета-сборки после тестов) без личных путей.
4. Финальное подтверждение владельца перед публикацией на Nexus Mods.
