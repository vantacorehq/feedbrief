"""Posts messages to a Telegram chat or channel."""

import html
import math
import time

import requests

from fb_config import redact

SEND_URL = "https://api.telegram.org/bot{token}/sendMessage"
MAX_LEN = 4096        # Telegram's limit for one message
MAX_RETRY_WAIT = 60   # never wait longer than this because of one HTTP 429


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def _utf16_units(text: str) -> int:
    """Telegram measures message/entity offsets in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def _escape_limited(value: str, limit: int) -> str:
    """Escape HTML text without cutting an entity or exceeding UTF-16 units."""
    parts = []
    used = 0
    truncated = False
    for character in value:
        escaped = _esc(character)
        units = _utf16_units(escaped)
        if used + units > limit:
            truncated = True
            break
        parts.append(escaped)
        used += units
    if truncated and used + 1 <= limit:
        parts.append("…")
    return "".join(parts)


def format_message(title: str, summary: str, link: str) -> str:
    """Build valid Telegram HTML and keep the final message within its hard limit."""
    escaped_title = _escape_limited(str(title), 1200)
    escaped_link = _esc(str(link))
    if _utf16_units(escaped_link) > 2500:
        escaped_link = "Article URL omitted (too long)"
    fixed_length = _utf16_units(f"<b>{escaped_title}</b>\n\n\n\n{escaped_link}")
    summary_budget = max(0, MAX_LEN - fixed_length)
    escaped_summary = _escape_limited(str(summary), summary_budget)
    return f"<b>{escaped_title}</b>\n\n{escaped_summary}\n\n{escaped_link}"

class TelegramClient:
    def __init__(self, token: str, chat_id: str, timeout: float = 10, retries: int = 3, backoff: float = 2.0,
                 session=None, sleep=time.sleep):
        if not isinstance(token, str) or not token.strip():
            raise ValueError("token must not be empty")
        if not isinstance(chat_id, str) or not chat_id.strip():
            raise ValueError("chat_id must not be empty")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and greater than zero")
        if not isinstance(retries, int) or isinstance(retries, bool) or retries < 0:
            raise ValueError("retries must be a non-negative integer")
        if isinstance(backoff, bool) or not isinstance(backoff, (int, float)) or not math.isfinite(backoff) or backoff < 0:
            raise ValueError("backoff must be finite and non-negative")
        self.token = token.strip()
        self.chat_id = chat_id.strip()
        self.url = SEND_URL.format(token=self.token)
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self.session = session if session is not None else requests
        self.sleep = sleep

    def _clean(self, text: str) -> str:
        return redact(str(text), self.token)

    def send_message(self, text: str) -> tuple:
        """Sends one message. Returns (ok, error_text). Connection errors, HTTP 429 and HTTP 5xx
        are retried; other errors (wrong token, wrong chat, bad HTML) fail right away."""
        payload = {"chat_id": self.chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": False}
        error = "unknown error"

        for attempt in range(self.retries + 1):
            wait = self.backoff * 2 ** attempt
            try:
                response = self.session.post(self.url, json=payload, timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as e:
                error = f"could not reach Telegram: {type(e).__name__}"
            except requests.RequestException as e:
                return False, f"request failed: {self._clean(e)}"
            else:
                try:
                    body = response.json()
                except ValueError:
                    body = {}
                if response.status_code == 200 and isinstance(body, dict) and body.get("ok") is True:
                    return True, ""
                description = (
                    body.get("description") if isinstance(body, dict) else None
                ) or response.text[:200] or "Telegram returned an invalid success response"
                error = self._clean(f"HTTP {response.status_code}: {description}")
                if response.status_code == 429:
                    parameters = body.get("parameters", {}) if isinstance(body, dict) else {}
                    retry_after = parameters.get("retry_after", wait) if isinstance(parameters, dict) else wait
                    try:
                        parsed_wait = float(retry_after)
                        if not math.isfinite(parsed_wait):
                            raise ValueError("retry_after must be finite")
                        wait = min(max(parsed_wait, 0.0), MAX_RETRY_WAIT)
                    except (TypeError, ValueError):
                        wait = min(wait, MAX_RETRY_WAIT)
                elif response.status_code < 500:
                    return False, error  # retrying will not help

            if attempt < self.retries:
                self.sleep(wait)

        return False, error
