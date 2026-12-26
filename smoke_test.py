# -*- coding: utf-8 -*-
"""تست فقط‌خواندنی Production: چند درخواست GET به وب‌سرور؛ چیزی ساخته یا تغییر داده نمی‌شود.
اجرا: python smoke_test.py https://آدرس-سرویس        (خروجی ۰ یعنی موفق)
ربات تلگرام را بررسی نمی‌کند، جز این‌که نسخه‌ی تازه تا وقتی polling برقرار نباشد در / کد 503 می‌دهد."""
import sys, urllib.error, urllib.request


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            return response.status, response.read(200).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except OSError as e:
        return 0, type(e).__name__


def run(base):
    base = base.rstrip("/")
    status, body = fetch(base + "/")
    results = [("GET / سالم است", status == 200 and body == "SARFIX ok", f"{status} {body}".strip())]
    status, _ = fetch(base + "/d/invalid-token")
    results.append(("لینک نامعتبر 404 می‌دهد", status == 404, str(status)))
    return results


def main(argv):
    if len(argv) != 1 or not argv[0].startswith(("https://", "http://127.0.0.1", "http://localhost")):
        print(__doc__)
        return 2
    results = run(argv[0])
    for title, ok, detail in results:
        print(f"{'OK  ' if ok else 'FAIL'} {title} ({detail})")
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
