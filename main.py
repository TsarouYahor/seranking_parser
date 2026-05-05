from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import subprocess
import sys
import time
import venv
from urllib.parse import parse_qs, urlparse
from pathlib import Path

try:
    from playwright.async_api import async_playwright, TimeoutError as PWTimeout
except ModuleNotFoundError:
    async_playwright = None

    class PWTimeout(Exception):
        pass

try:
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build
except ModuleNotFoundError:
    Credentials = None
    build = None

AV_SELECTOR = "span.rankings-chart-tab__text-value-content"
SCOPE_SELECTOR = "ul.tops-bar__subtext.tops-bar__subtext_bottom"
TOP_SELECTOR = f"{SCOPE_SELECTOR} li .se-label-text-2"

FAST_TIMEOUT_MS = 12000
SLOW_TIMEOUT_MS = 25000
DEFAULT_CONCURRENCY = 8

PROJECT_DIR = Path(__file__).resolve().parent
VENV_DIR = PROJECT_DIR / ".env"
REQUIREMENTS_FILE = PROJECT_DIR / "requirements.txt"
DEFAULT_SHEET_URLS = (
    "https://docs.google.com/spreadsheets/d/1jfitx8u8n9i-ffiE9MvNLUMjPWA-Nb8ajdkMVHV5axw/edit?gid=337229713#gid=337229713",
)
SHEET_COLUMN_INDEX = 19  # Column T (A=0)
SHEET_OUTPUT_START_COLUMN = "P"
SHEET_OUTPUT_END_COLUMN = "S"
SHEET_OUTPUT_HEADERS = ("AVG", "TOP-1", "TOP-5", "TOP-10")
SERVICE_ACCOUNT_FILE = PROJECT_DIR / "service_account.json"
SHEETS_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Парсер метрик с записью в Google Sheets.")
    parser.add_argument(
        "--sheet-url",
        dest="sheet_urls",
        action="append",
        default=[],
        help="URL Google Sheet. Можно передать несколько раз.",
    )
    return parser.parse_args()


def split_sheet_url_values(raw_value: str) -> list[str]:
    chunks = re.split(r"[\n\r,;]+", raw_value)
    return [item.strip() for item in chunks if item.strip()]


def resolve_sheet_urls(cli_sheet_urls: list[str]) -> list[str]:
    resolved: list[str] = []

    for item in cli_sheet_urls:
        resolved.extend(split_sheet_url_values(item))

    env_sheet_urls = os.getenv("SHEET_URLS", "").strip()
    if env_sheet_urls:
        resolved.extend(split_sheet_url_values(env_sheet_urls))

    env_sheet_url = os.getenv("SHEET_URL", "").strip()
    if env_sheet_url:
        resolved.append(env_sheet_url)

    if not resolved:
        resolved.extend(DEFAULT_SHEET_URLS)

    unique_urls: list[str] = []
    seen: set[str] = set()
    for url in resolved:
        if url not in seen:
            seen.add(url)
            unique_urls.append(url)
    return unique_urls


def a1_column_name(column_index: int) -> str:
    if column_index < 0:
        raise RuntimeError(f"Некорректный индекс колонки: {column_index}")

    result = ""
    current = column_index + 1
    while current > 0:
        current, remainder = divmod(current - 1, 26)
        result = chr(ord("A") + remainder) + result
    return result


def quote_sheet_title(sheet_title: str) -> str:
    escaped_title = sheet_title.replace("'", "''")
    return f"'{escaped_title}'"


def is_url(value: str) -> bool:
    return value.startswith(("http://", "https://"))


def build_google_sheets_service():
    creds = get_google_credentials()
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def resolve_sheet_title(service, sheet_url: str) -> str:
    gid = int(sheet_gid(sheet_url))
    try:
        metadata = service.spreadsheets().get(spreadsheetId=spreadsheet_id(sheet_url)).execute()
    except Exception as e:
        raise RuntimeError(f"Не удалось получить метаданные Google Sheet: {e}") from e

    for sheet in metadata.get("sheets", []):
        props = sheet.get("properties", {})
        if props.get("sheetId") == gid:
            title = props.get("title")
            if title:
                return title

    raise RuntimeError(f"Не найдена вкладка с gid={gid} в документе: {sheet_url}")


def load_urls_with_start_row_from_google_sheet(sheet_url: str, column_index: int = SHEET_COLUMN_INDEX) -> tuple[str, int, list[str]]:
    service = build_google_sheets_service()
    sheet_title = resolve_sheet_title(service, sheet_url)
    column_name = a1_column_name(column_index)
    range_name = f"{quote_sheet_title(sheet_title)}!{column_name}:{column_name}"

    try:
        response = service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id(sheet_url),
            range=range_name,
            majorDimension="ROWS",
        ).execute()
    except Exception as e:
        raise RuntimeError(f"Не удалось загрузить Google Sheet: {e}") from e

    rows = response.get("values", [])
    if not rows:
        return sheet_title, 1, []

    first_cell = rows[0][0].strip() if rows[0] else ""
    has_header = not is_url(first_cell)
    start_idx = 1 if has_header else 0
    start_row = start_idx + 1

    urls: list[str] = []
    for row in rows[start_idx:]:
        item = row[0].strip() if row else ""
        urls.append(item)

    return sheet_title, start_row, urls


def sheet_gid(sheet_url: str) -> str:
    parsed = urlparse(sheet_url)
    qs = parse_qs(parsed.query)
    return qs.get("gid", ["0"])[0]


def spreadsheet_id(sheet_url: str) -> str:
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", sheet_url)
    if not m:
        raise RuntimeError(f"Не удалось извлечь spreadsheet id из URL: {sheet_url}")
    return m.group(1)


def get_google_credentials():
    if Credentials is None or build is None:
        raise RuntimeError(
            "Для записи в Google Sheet нужны зависимости google-api-python-client и google-auth. "
            "Установите их в окружение."
        )

    sa_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if sa_json:
        try:
            info = json.loads(sa_json)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"GOOGLE_SERVICE_ACCOUNT_JSON невалидный JSON: {e}") from e
        return Credentials.from_service_account_info(info, scopes=SHEETS_SCOPES)

    sa_file = Path(os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", str(SERVICE_ACCOUNT_FILE)))
    if not sa_file.exists():
        raise RuntimeError(
            "Не найден ключ сервисного аккаунта. "
            "Укажите GOOGLE_SERVICE_ACCOUNT_FILE или GOOGLE_SERVICE_ACCOUNT_JSON."
        )
    return Credentials.from_service_account_file(str(sa_file), scopes=SHEETS_SCOPES)


def write_results_to_google_sheet(sheet_url: str, sheet_title: str, start_row: int, results: list[dict]) -> None:
    if not results:
        return

    values = [
        [
            row.get("AVG") or "",
            row.get("TOP-1") or "",
            row.get("TOP-5") or "",
            row.get("TOP-10") or "",
        ]
        for row in results
    ]

    end_row = start_row + len(values) - 1
    quoted_title = quote_sheet_title(sheet_title)
    header_row = max(1, start_row - 1)
    header_range = f"{quoted_title}!{SHEET_OUTPUT_START_COLUMN}{header_row}:{SHEET_OUTPUT_END_COLUMN}{header_row}"
    target_range = f"{quoted_title}!{SHEET_OUTPUT_START_COLUMN}{start_row}:{SHEET_OUTPUT_END_COLUMN}{end_row}"

    service = build_google_sheets_service()
    service.spreadsheets().values().batchUpdate(
        spreadsheetId=spreadsheet_id(sheet_url),
        body={
            "valueInputOption": "USER_ENTERED",
            "data": [
                {"range": header_range, "values": [list(SHEET_OUTPUT_HEADERS)]},
                {"range": target_range, "values": values},
            ],
        },
    ).execute()


def _venv_python_path(venv_dir: Path) -> Path:
    if platform.system() == "Windows":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def ensure_local_venv() -> None:
    current_prefix = Path(sys.prefix).resolve()
    target_prefix = VENV_DIR.resolve()
    if current_prefix == target_prefix:
        return

    created_venv = False
    if not VENV_DIR.exists():
        print(f"[i] Создаю виртуальное окружение: {VENV_DIR}")
        venv.create(VENV_DIR, with_pip=True)
        created_venv = True

    venv_python = _venv_python_path(VENV_DIR)
    if not venv_python.exists():
        raise RuntimeError(f"Не найден Python в окружении: {venv_python}")

    if created_venv and REQUIREMENTS_FILE.exists():
        print("[i] Устанавливаю зависимости из requirements.txt...")
        subprocess.check_call([str(venv_python), "-m", "pip", "install", "-r", str(REQUIREMENTS_FILE)])
        print("[i] Устанавливаю браузеры Playwright...")
        subprocess.check_call([str(venv_python), "-m", "playwright", "install"])

    env = os.environ.copy()
    env["VIRTUAL_ENV"] = str(VENV_DIR)
    scripts_dir = VENV_DIR / ("Scripts" if platform.system() == "Windows" else "bin")
    env["PATH"] = f"{scripts_dir}{os.pathsep}{env.get('PATH', '')}"

    print("[i] Перезапуск скрипта внутри .env...")
    subprocess.check_call([str(venv_python), str(Path(__file__).resolve()), *sys.argv[1:]], env=env)
    raise SystemExit(0)


def extract_number(text: str) -> str | None:
    t = text.strip().replace("\u00a0", " ")
    m = re.search(r"\d+(?:[.,]\d+)?", t)
    return m.group(0) if m else None


def normalize_text(text: str | None) -> str:
    if text is None:
        return ""
    return re.sub(r"\s+", " ", text.replace("\u00a0", " ")).strip()


def clean_urls(raw_urls: list[str]) -> tuple[list[tuple[int, str]], list[dict], int]:
    jobs: list[tuple[int, str]] = []
    prepared: list[dict] = []
    skipped = 0

    for idx, url in enumerate(raw_urls):
        u = (url or "").strip()
        if is_url(u):
            prepared.append({"url": u, "AVG": None, "TOP-1": None, "TOP-5": None, "TOP-10": None})
            jobs.append((idx, u))
        else:
            skipped += 1
            marker = u if u else "-"
            prepared.append({"url": marker, "AVG": None, "TOP-1": None, "TOP-5": None, "TOP-10": None})

    return jobs, prepared, skipped


async def values_from_locator(loc) -> list[str]:
    out: list[str] = []
    count = await loc.count()
    for i in range(count):
        node = loc.nth(i)
        txt = normalize_text(await node.inner_text())
        if not txt:
            txt = normalize_text(await node.text_content())
        if not txt:
            txt = normalize_text(await node.get_attribute("aria-label"))
        if not txt:
            txt = normalize_text(await node.get_attribute("title"))
        if txt:
            out.append(txt)
    return out


async def scoped_values_from_context(ctx) -> list[str]:
    scopes = ctx.locator(SCOPE_SELECTOR)
    scopes_count = await scopes.count()
    for i in range(scopes_count):
        scope = scopes.nth(i)
        vals = await values_from_locator(scope.locator("li .se-label-text-2"))
        if vals:
            return vals
    return []


def coerce_value(text: str | None) -> str | None:
    t = normalize_text(text)
    if not t:
        return None
    return extract_number(t) or t


async def parse_av(page, timeout_ms: int) -> str | None:
    loc = page.locator(AV_SELECTOR)
    await loc.first.wait_for(timeout=timeout_ms)
    count = await loc.count()
    for i in range(count):
        val = extract_number(await loc.nth(i).inner_text())
        if val is not None:
            return val
    return None


async def parse_top_values(page, timeout_ms: int) -> tuple[str | None, str | None, str | None]:
    try:
        await page.wait_for_selector(TOP_SELECTOR, timeout=timeout_ms)
    except PWTimeout:
        pass

    all_values: list[str] = []
    all_values.extend(await scoped_values_from_context(page))
    for fr in page.frames:
        try:
            frame_vals = await scoped_values_from_context(fr)
            if frame_vals:
                all_values.extend(frame_vals)
        except Exception:
            continue

    top1 = coerce_value(all_values[1]) if len(all_values) > 1 else None
    top5 = coerce_value(all_values[3]) if len(all_values) > 3 else None
    top10 = coerce_value(all_values[4]) if len(all_values) > 4 else None
    return top1, top5, top10


async def parse_one(page, url: str, timeout_ms: int) -> tuple[str | None, str | None, str | None, str | None]:
    await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

    try:
        await page.wait_for_function("() => location.hash.includes('/detailed')", timeout=5000)
    except PWTimeout:
        pass

    try:
        await page.mouse.wheel(0, 1200)
    except Exception:
        pass

    av = None
    try:
        av = await parse_av(page, timeout_ms)
    except PWTimeout:
        pass

    top1, top5, top10 = await parse_top_values(page, timeout_ms)
    return av, top1, top5, top10


async def parse_one_with_retry(page, url: str) -> tuple[str | None, str | None, str | None, str | None]:
    try:
        return await parse_one(page, url, FAST_TIMEOUT_MS)
    except PWTimeout:
        try:
            return await parse_one(page, url, SLOW_TIMEOUT_MS)
        except PWTimeout:
            return None, None, None, None


async def block_non_critical(route):
    if route.request.resource_type in {"image", "font", "media"}:
        await route.abort()
    else:
        await route.continue_()


async def worker(browser, queue: asyncio.Queue, results: list[dict | None], stats: dict[str, int]) -> None:
    context = await browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        ),
        viewport={"width": 1365, "height": 900},
    )
    await context.route("**/*", block_non_critical)
    page = await context.new_page()

    try:
        while True:
            item = await queue.get()
            if item is None:
                queue.task_done()
                break

            idx, url = item
            try:
                av, top1, top5, top10 = await parse_one_with_retry(page, url)
            except Exception:
                av, top1, top5, top10 = None, None, None, None
                stats["errors"] += 1

            if av is None and top1 is None and top5 is None and top10 is None:
                stats["empty_results"] += 1

            results[idx] = {
                "url": url,
                "AVG": av,
                "TOP-1": top1,
                "TOP-5": top5,
                "TOP-10": top10,
            }
            queue.task_done()
    finally:
        await context.close()


async def process_sheet(sheet_url: str, browser) -> None:
    sheet_title, start_row, raw_urls = load_urls_with_start_row_from_google_sheet(sheet_url, SHEET_COLUMN_INDEX)
    jobs, results, skipped = clean_urls(raw_urls)
    total = len(raw_urls)
    valid_total = len(jobs)

    concurrency = max(1, min(valid_total, int(os.getenv("PARSER_CONCURRENCY", str(DEFAULT_CONCURRENCY))))) if valid_total else 1
    print(f"[i] Документ: gid={sheet_gid(sheet_url)} | вкладка={sheet_title} | URL всего={total} | валидных={valid_total} | пропущено={skipped}")

    start = time.perf_counter()
    queue: asyncio.Queue = asyncio.Queue()
    stats = {"errors": 0, "empty_results": 0}

    if valid_total:
        workers = [
            asyncio.create_task(worker(browser, queue, results, stats))
            for i in range(concurrency)
        ]

        for idx, url in jobs:
            await queue.put((idx, url))
        for _ in workers:
            await queue.put(None)

        await queue.join()
        await asyncio.gather(*workers)

    write_results_to_google_sheet(sheet_url, sheet_title, start_row, results)

    elapsed = time.perf_counter() - start
    print(
        f"[i] Готово: {sheet_title} | записано строк={len(results)} | "
        f"пустых результатов={stats['empty_results']} | ошибок={stats['errors']} | {elapsed:.1f} сек"
    )


async def main_async(sheet_urls: list[str]):
    if async_playwright is None:
        raise RuntimeError(
            "Playwright не установлен в текущем окружении. "
            "Запустите скрипт через .env или установите зависимости."
        )

    print(f"[i] Документов в очереди: {len(sheet_urls)}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            for index, sheet_url in enumerate(sheet_urls, start=1):
                print(f"[i] Обработка документа {index}/{len(sheet_urls)}")
                await process_sheet(sheet_url, browser)
        finally:
            await browser.close()


def main():
    args = parse_args()
    sheet_urls = resolve_sheet_urls(args.sheet_urls)
    if not sheet_urls:
        raise RuntimeError("Не передан ни один URL Google Sheet.")
    asyncio.run(main_async(sheet_urls))


if __name__ == "__main__":
    ensure_local_venv()
    main()
