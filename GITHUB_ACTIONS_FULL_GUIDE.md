# GitHub Actions для `main.py`: полный запуск и стоимость

Этот вариант подходит, если нужно, чтобы скрипт выполнялся, даже когда ваш ПК выключен.

## Что будет сделано
- GitHub будет запускать `main.py` по расписанию (cron) на облачном runner.
- Скрипт сможет писать в Google Sheet через `GOOGLE_SERVICE_ACCOUNT_JSON` из Secrets.
- Запуски будут идти на `ubuntu-latest` (обычно самый дешевый вариант).

## 1) Подготовка репозитория
Убедитесь, что в репозитории есть:
- `main.py`
- `requirements.txt`

Важно:
- `service_account.json` не храните в репозитории.
- Ключ сервисного аккаунта передается через GitHub Secret.

## 2) Создайте GitHub Secret
Откройте:
`Repository -> Settings -> Secrets and variables -> Actions -> New repository secret`

Создайте секрет:
- Name: `GOOGLE_SERVICE_ACCOUNT_JSON`
- Value: полный JSON сервисного аккаунта (содержимое файла ключа целиком)

Если нужно, добавьте и другие переменные как secrets/variables (например, для URL таблицы, если потом вынесете их из кода).

## 3) Создайте workflow
Создайте файл:
`.github/workflows/parser.yml`

Вставьте:

```yaml
name: Run Parser

on:
  workflow_dispatch:
    inputs:
      sheet_urls:
        description: "Одна или несколько ссылок Google Sheet"
        required: false
        type: string
  schedule:
    # Пример: каждый день в 06:00 UTC
    - cron: "0 6 * * *"

jobs:
  run:
    runs-on: ubuntu-latest
    timeout-minutes: 120

    steps:
      - name: Checkout
        uses: actions/checkout@v4

      - name: Setup Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Create virtualenv
        run: python -m venv .env

      - name: Install dependencies
        run: |
          .env/bin/python -m pip install --upgrade pip
          .env/bin/python -m pip install -r requirements.txt

      - name: Install Playwright browsers and Linux deps
        run: |
          .env/bin/python -m playwright install --with-deps chromium

      - name: Run parser
        env:
          GOOGLE_SERVICE_ACCOUNT_JSON: ${{ secrets.GOOGLE_SERVICE_ACCOUNT_JSON }}
          PARSER_CONCURRENCY: "8"
          SHEET_URLS: ${{ inputs.sheet_urls }}
        run: .env/bin/python main.py
```

Почему так:
- Мы запускаем `main.py` из `.env/bin/python`, чтобы ваш `ensure_local_venv()` не делал повторный перезапуск.
- Браузер и Linux-зависимости Playwright ставятся явно.
- В `sheet_urls` можно передать одну ссылку или несколько. Разделители: новая строка, запятая или `;`.
- Если `sheet_urls` не передан, скрипт возьмет URL по умолчанию из `main.py`.

## 4) Проверка запуска
- Ручной запуск: `Actions -> Run Parser -> Run workflow`.
- Логи: откройте конкретный run и проверьте шаги `Install...` и `Run parser`.

## 5) Настройка расписания
`cron` в GitHub Actions всегда в UTC.

Примеры:
- `0 * * * *` — каждый час
- `*/30 * * * *` — каждые 30 минут
- `0 6 * * *` — ежедневно в 06:00 UTC

Если нужен локальный часовой пояс, конвертируйте время в UTC.

## 6) Стоимость GitHub Actions (актуально на март 2026)
Официальные источники:
- Billing for GitHub Actions: https://docs.github.com/en/billing/managing-billing-for-your-products/managing-billing-for-github-actions/about-billing-for-github-actions
- Actions minute multipliers and per-minute rates: https://docs.github.com/en/billing/managing-billing-for-github-actions/about-billing-for-github-actions#actions-minute-multipliers

### Включенные лимиты в месяц
- Free: 2,000 минут + 500 MB storage
- Pro: 3,000 минут + 1 GB storage
- Team / Enterprise Cloud: 50,000 минут + 50 GB storage

### Базовые ставки (standard runners)
- Linux 2-core: `$0.006 / minute`
- Windows 2-core: `$0.016 / minute`
- macOS 6-core (Intel): `$0.08 / minute`

Для типичного Python-парсера выбирайте `ubuntu-latest` (Linux) — это обычно самый дешевый hosted вариант.

### Пример расчета
Если один запуск длится 12 минут, и запускаете 4 раза в день:
- Минут в месяц: `12 * 4 * 30 = 1440`
- На Linux 2-core: `1440 * 0.006 = $8.64`
- Итог к оплате: зависит от вашего включенного лимита (например, на Free часть/все может покрыться бесплатными минутами).

### Дополнительные расходы
GitHub также тарифицирует хранилище (например, cache/artifacts) сверх включенного лимита.
В официальной документации для GitHub Actions указан metered rate для дополнительного cache storage: `$0.07 / GiB-month`.

## 7) Как снизить стоимость
- Использовать `ubuntu-latest` вместо Windows/macOS.
- Сократить частоту cron.
- Добавить таймауты и ранний выход, если нет входных данных.
- Ограничить `PARSER_CONCURRENCY` до разумного уровня.
- Чистить ненужные artifacts/cache.

## 8) Важные ограничения GitHub Actions
- Запуск по расписанию может стартовать с небольшой задержкой.
- Долгие джобы лучше ограничивать `timeout-minutes`.
- Если нужен 24/7 процесс без перерывов, чаще подходит VPS + systemd, а не cron-джобы.

---

Если хотите, следующим шагом можно добавить второй workflow: "проверка окружения" (быстрый smoke test без полного парсинга), чтобы не тратить минуты на диагностику.
