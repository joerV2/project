# ConspectToCards Desktop 0.4.12

Windows, Tauri 2, React, TypeScript. Для сборки необходимы Node.js/npm, Rust и компоненты сборки Tauri для Windows.

```powershell
npm.cmd install
npm.cmd run ocr:prepare
npm.cmd run tauri dev
```

Сборка установщика: `npm.cmd run tauri build`. Тесты: `npm.cmd test`; внешние наборы: `npm.cmd run test:external` (нужен интернет).

Для собственного API задайте `VITE_API_URL` в локальном `.env.local` по примеру `.env.example`. При смене домена также обновите резервный адрес в `src/api.ts`, разрешённые адреса CSP в `src-tauri/tauri.conf.json` и адрес сайта в `src-tauri/src/main.rs`. Не добавляйте ключи в переменные `VITE_*`: они попадают в клиентскую сборку.

OCR-runtime подготавливается скриптом, в Git не хранится. Сохранены исходный lockfile и манифест зависимостей; в предоставленной версии они не полностью согласованы, поэтому перед воспроизводимой сборкой необходимо обновить lockfile через `npm install` и проверить изменения.
