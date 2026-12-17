# ConspectToCards LLM Bridge 0.4.8

Связывает сервер ConspectToCards с локальным LM Studio. На Windows запускать `start.bat`, сборка — `build.bat`. Для сборки Bridge в соседней папке `desktop` должна быть иконка `src-tauri/icons/icon.ico`.

GUI сохраняет настройки в `%LOCALAPPDATA%/BogushLLMBridge/settings.json`. Ключи защищены DPAPI в Windows, но файл всё равно нельзя публиковать. Для CLI можно скопировать `bridge.example.json` в локальный `bridge.json` и заполнить параметры; реальный `bridge.json` исключён из Git. Публичный адрес сервиса задан в `settings.py` и шаблоне.
