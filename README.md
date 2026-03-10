# Pars_Page

Python-скрипт для парсинга метрик страниц через Playwright с записью результатов в Google Sheets.

## Что в репозитории
- `main.py` — основной скрипт.
- `requirements.txt` — зависимости.
- `GITHUB_ACTIONS_FULL_GUIDE.md` — запуск по расписанию через GitHub Actions.

## Быстрый старт
1. Создайте виртуальное окружение:
   - `python3 -m venv .env`
2. Установите зависимости:
   - `.env/bin/python -m pip install -r requirements.txt`
3. Установите браузер Playwright:
   - `.env/bin/python -m playwright install chromium`
4. Подготовьте ключ сервисного аккаунта Google:
   - локально: `service_account.json` (не коммитится)
   - в CI: `GOOGLE_SERVICE_ACCOUNT_JSON` в GitHub Secrets
5. Запуск:
   - `.env/bin/python main.py`
   - несколько таблиц: `.env/bin/python main.py --sheet-url "https://docs.google.com/spreadsheets/d/.../edit?gid=1" --sheet-url "https://docs.google.com/spreadsheets/d/.../edit?gid=2"`
   - через переменную окружения `SHEET_URLS` можно передать одну или несколько ссылок, разделенных переводом строки, `,` или `;`

## Безопасность
- Никогда не коммитьте `service_account.json`.
- Не храните приватные URL таблиц в публичном репозитории.

## Публикация в GitHub
Если хотите загрузить только эту папку как отдельный репозиторий, удобнее сделать отдельный `git init` в ней и запушить в новый remote.
