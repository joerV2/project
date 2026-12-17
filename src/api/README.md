# ConspectToCards API

FastAPI и PostgreSQL. В Pterodactyl запускать `main.py` (он вызывает `backend/start.sh`).

Перед запуском скопируйте `private/settings.example.toml` в `private/settings.toml` и заполните параметры БД, JWT, регистрации, администратора (при необходимости) и порт. Файл `settings.toml` исключён из Git. Не размещайте API, приватные настройки или его рабочие данные в публичной директории веб-сайта.

В `config/` находятся рабочие промпты и схема ответа. API 0.4.8.
