#!/usr/bin/env python3
"""
TeamSpirit 勤怠自動打刻スクリプト
- 営業日（土日・祝日除く）に出勤・退勤を自動記録する
- 出勤: 9:00〜9:30 のランダムな時刻
- 退勤: 19:00〜21:00 のランダムな時刻
"""

import os
import sys
import time
import random
import logging
import argparse
from datetime import datetime, date, timedelta

import jpholiday
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("attendance.log", encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)

TEAMSPIRIT_URL = "https://teamspirit-6632.lightning.force.com/lightning/n/teamspirit__AtkWorkTimeTab"
SALESFORCE_LOGIN_URL = "https://login.salesforce.com"

# 出勤・退勤ボタンのセレクタ候補（TeamSpirit バージョンにより異なる場合あり）
def _chromium_path() -> str | None:
    """システムにインストール済みの Chromium 実行ファイルを返す"""
    import glob
    patterns = [
        "/opt/pw-browsers/chromium-*/chrome-linux/chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/google-chrome",
    ]
    for pattern in patterns:
        matches = sorted(glob.glob(pattern), reverse=True)
        if matches:
            return matches[0]
    return None


CLOCK_IN_SELECTORS = [
    "button:has-text('出勤')",
    "[title='出勤']",
    "input[value='出勤']",
    ".atk-clock-in",
]
CLOCK_OUT_SELECTORS = [
    "button:has-text('退勤')",
    "[title='退勤']",
    "input[value='退勤']",
    ".atk-clock-out",
]


def is_business_day(target_date: date) -> bool:
    """土日・祝日でなければ True"""
    if target_date.weekday() >= 5:  # 5=土, 6=日
        return False
    if jpholiday.is_holiday(target_date):
        return False
    return True


def random_sleep_until(target_hour: int, target_minute_min: int, target_minute_max: int):
    """
    現在時刻から目標時刻範囲内のランダムな時刻まで待機する。
    target_hour:00 を起点に target_minute_min〜target_minute_max 分後をランダムに選ぶ。
    すでに範囲内であれば即座に返す。
    """
    now = datetime.now()
    rand_minute = random.randint(target_minute_min, target_minute_max)
    rand_second = random.randint(0, 59)
    base = now.replace(hour=target_hour, minute=0, second=0, microsecond=0)
    target = base + timedelta(minutes=rand_minute, seconds=rand_second)
    wait_seconds = (target - now).total_seconds()
    if wait_seconds > 0:
        log.info("%.0f 秒待機します（目標: %s）", wait_seconds, target.strftime("%H:%M:%S"))
        time.sleep(wait_seconds)
    else:
        log.info("すでに目標時刻を過ぎているため即時実行します")


def login(page, username: str, password: str):
    """Salesforce にログインする"""
    log.info("Salesforce ログインページを開きます")
    page.goto(SALESFORCE_LOGIN_URL, wait_until="networkidle")

    page.fill("#username", username)
    page.fill("#password", password)
    page.click("#Login")

    # ログイン後のリダイレクト完了を待つ
    page.wait_for_url("**/lightning/**", timeout=30000)
    log.info("ログイン成功")


def navigate_to_attendance(page):
    """勤怠タブへ移動する"""
    log.info("勤怠ページへ移動します: %s", TEAMSPIRIT_URL)
    page.goto(TEAMSPIRIT_URL, wait_until="networkidle")
    # iframe が使われている場合に備えて少し待つ
    page.wait_for_timeout(3000)


def click_button(page, selectors: list[str], action_name: str) -> bool:
    """セレクタリストを順に試してボタンをクリックする"""
    # iframe 内を含めて探す
    frames = [page] + page.frames

    for frame in frames:
        for selector in selectors:
            try:
                btn = frame.locator(selector).first
                if btn.is_visible(timeout=3000):
                    btn.click()
                    log.info("「%s」ボタンをクリックしました（セレクタ: %s）", action_name, selector)
                    return True
            except Exception:
                continue

    log.error("「%s」ボタンが見つかりませんでした", action_name)
    return False


def confirm_dialog(page):
    """確認ダイアログが出た場合に承認する"""
    try:
        # Salesforce Lightning の確認モーダル
        confirm_btn = page.locator("button:has-text('OK'), button:has-text('はい'), button:has-text('確認')").first
        if confirm_btn.is_visible(timeout=3000):
            confirm_btn.click()
            log.info("確認ダイアログを承認しました")
    except Exception:
        pass


def record_clock_in(username: str, password: str, wait: bool = True):
    """出勤打刻（9:00〜9:30 のランダムな時刻に実行）"""
    if not is_business_day(date.today()):
        log.info("本日（%s）は営業日ではないため、出勤打刻をスキップします", date.today())
        return

    if wait:
        random_sleep_until(9, 0, 30)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=_chromium_path())
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()

        try:
            login(page, username, password)
            navigate_to_attendance(page)
            success = click_button(page, CLOCK_IN_SELECTORS, "出勤")
            if success:
                page.wait_for_timeout(2000)
                confirm_dialog(page)
                log.info("出勤打刻が完了しました: %s", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            else:
                log.error("出勤打刻に失敗しました")
                sys.exit(1)
        except PlaywrightTimeoutError as e:
            log.error("タイムアウトエラー: %s", e)
            sys.exit(1)
        except Exception as e:
            log.error("予期しないエラー: %s", e)
            sys.exit(1)
        finally:
            context.close()
            browser.close()


def record_clock_out(username: str, password: str, wait: bool = True):
    """退勤打刻（19:00〜21:00 のランダムな時刻に実行）"""
    if not is_business_day(date.today()):
        log.info("本日（%s）は営業日ではないため、退勤打刻をスキップします", date.today())
        return

    if wait:
        random_sleep_until(19, 0, 120)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=_chromium_path())
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()

        try:
            login(page, username, password)
            navigate_to_attendance(page)
            success = click_button(page, CLOCK_OUT_SELECTORS, "退勤")
            if success:
                page.wait_for_timeout(2000)
                confirm_dialog(page)
                log.info("退勤打刻が完了しました: %s", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            else:
                log.error("退勤打刻に失敗しました")
                sys.exit(1)
        except PlaywrightTimeoutError as e:
            log.error("タイムアウトエラー: %s", e)
            sys.exit(1)
        except Exception as e:
            log.error("予期しないエラー: %s", e)
            sys.exit(1)
        finally:
            context.close()
            browser.close()


def main():
    parser = argparse.ArgumentParser(description="TeamSpirit 勤怠自動打刻")
    parser.add_argument(
        "action",
        choices=["clock-in", "clock-out"],
        help="打刻種別: clock-in（出勤）または clock-out（退勤）",
    )
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="待機せず即時実行する（テスト用）",
    )
    args = parser.parse_args()

    username = os.environ.get("SF_USERNAME")
    password = os.environ.get("SF_PASSWORD")

    if not username or not password:
        log.error("環境変数 SF_USERNAME と SF_PASSWORD を設定してください")
        sys.exit(1)

    wait = not args.no_wait

    if args.action == "clock-in":
        record_clock_in(username, password, wait=wait)
    else:
        record_clock_out(username, password, wait=wait)


if __name__ == "__main__":
    main()
