#!/usr/bin/env python3
"""
Проверка сайта на соответствие требованиям 152-ФЗ «О персональных данных».

Сканирует сайт по URL, проверяет ключевые признаки соответствия 152-ФЗ,
формирует отчёт с оценкой и конкретными рекомендациями по устранению.
На выходе: JSON + готовый HTML-отчёт (под передачу/продажу услуги внедрения клиенту).

Это образец-движок (актив). Правила вынесены в CHECKS и легко расширяются.

Usage:
  python fz152_checker.py URL [URL2 ...] [--out report.html] [--json]
"""
import sys, re, json, argparse, datetime
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
TIMEOUT = 15

# Маркеры
POLICY_WORDS = ["политик", "конфиденциальн", "обработк", "персональных данных", "privacy", "согласие"]
POLICY_LINK_WORDS = ["политик", "конфиденциальн", "персональн", "обработк", "privacy", "соглашени"]
COOKIE_WORDS = ["cookie", "куки", "файлов cookie", "используем файлы"]
CONSENT_WORDS = ["согласие на обработку", "согласен на обработку", "обработку персональных",
                 "согласие с политик", "даю согласие", "принимаю"]
PURPOSE_WORDS = ["цел", "обработк"]
RIGHTS_WORDS = ["прав субъект", "отзыв согласия", "удаление", "уточнени", "роскомнадзор"]

INN_RE = re.compile(r"\bИНН[\s:]*?(\d{10}|\d{12})\b", re.I)
OGRN_RE = re.compile(r"\b(?:ОГРНИП|ОГРН)[\s:]*?(\d{13}|\d{15})\b", re.I)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+7|8)[\s\-(]*\d{3}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}")


class Resp:
    """Унифицированный ответ (status_code, text, url) для requests и Playwright."""
    def __init__(self, status_code, text, url):
        self.status_code = status_code
        self.text = text
        self.url = url


RENDER = False  # глобальный режим: True => рендерим JS через Playwright (точнее на SPA)


def fetch(url):
    if RENDER:
        return _fetch_rendered(url)
    r = requests.get(url, headers={"User-Agent": UA}, timeout=TIMEOUT, allow_redirects=True)
    return Resp(r.status_code, r.text, r.url)


def _fetch_rendered(url):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = b.new_context(user_agent=UA, locale="ru-RU", viewport={"width": 1280, "height": 1600})
        pg = ctx.new_page()
        import time as _t
        try:
            resp = pg.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                pg.wait_for_load_state("networkidle", timeout=6000)
            except Exception:
                pass
        except Exception:
            resp = None
        _t.sleep(2)
        status = resp.status if resp else 200
        html = pg.content()
        final = pg.url
        b.close()
        return Resp(status, html, final)


def find_policy_link(soup, base):
    """Ищет ссылку на политику обработки ПДн."""
    for a in soup.find_all("a", href=True):
        text = (a.get_text() or "").lower()
        href = a["href"].lower()
        if any(w in text for w in POLICY_LINK_WORDS) or any(w in href for w in
               ["polit", "privacy", "personal", "soglas", "confiden", "pdn"]):
            return urljoin(base, a["href"])
    return None


def analyze(url):
    res = {"url": url, "checks": [], "score": 0, "max": 0, "fetched": False, "error": None}

    def add(key, title, ok, weight, detail, rec):
        res["checks"].append({"key": key, "title": title, "ok": bool(ok),
                              "weight": weight, "detail": detail, "recommendation": rec})
        res["max"] += weight
        if ok:
            res["score"] += weight

    try:
        if not url.startswith("http"):
            url = "https://" + url
        r = fetch(url)
        res["fetched"] = True
        res["final_url"] = r.url
        html = r.text
        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text(" ", strip=True)
        text_low = text.lower()
        html_low = html.lower()
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}"
        return res

    # 1. HTTPS
    https = urlparse(r.url).scheme == "https"
    add("https", "Сайт работает по HTTPS (защищённое соединение)", https, 10,
        f"Итоговая схема: {urlparse(r.url).scheme}",
        "Подключить SSL-сертификат и принудительный редирект http→https. Передача ПДн без шифрования нарушает требования к защите.")

    # 2. Ссылка на Политику обработки ПДн
    policy_url = find_policy_link(soup, r.url)
    add("policy_link", "Ссылка на Политику обработки персональных данных", bool(policy_url), 20,
        f"Найдена: {policy_url}" if policy_url else "Ссылка на политику не найдена в разметке",
        "Опубликовать Политику обработки ПДн и разместить постоянную ссылку (обычно в футере) на всех страницах (ст. 18.1 ч.2 152-ФЗ).")

    # 2b. Доступность политики
    policy_ok = False
    policy_text_low = ""
    if policy_url:
        try:
            pr = fetch(policy_url)
            policy_ok = pr.status_code == 200 and len(pr.text) > 500
            policy_text_low = BeautifulSoup(pr.text, "html.parser").get_text(" ", strip=True).lower()
        except Exception:
            policy_ok = False
    add("policy_available", "Документ политики реально открывается", policy_ok, 10,
        "Политика доступна (HTTP 200, содержательная)" if policy_ok else "Документ недоступен/пустой/не проверен",
        "Убедиться, что страница политики отдаёт 200 и содержит полный текст документа.")

    # 3. Cookie-уведомление
    cookie = any(w in html_low for w in COOKIE_WORDS) and ("cookie" in html_low or "куки" in html_low)
    add("cookie_notice", "Уведомление об использовании cookie", cookie, 10,
        "Найдено упоминание cookie/баннер" if cookie else "Уведомления о cookie не обнаружено",
        "Добавить cookie-баннер с информированием и (для аналитики/рекламы) получением согласия пользователя.")

    # 4. Формы сбора ПДн + согласие у форм
    forms = soup.find_all("form")
    pd_inputs = soup.find_all("input", attrs={"type": re.compile("email|tel|text", re.I)})
    has_forms = bool(forms) or bool(pd_inputs)
    # чекбокс согласия в форме
    consent_checkbox = False
    for f in forms:
        if f.find("input", attrs={"type": re.compile("checkbox", re.I)}):
            ftext = f.get_text(" ", strip=True).lower()
            if any(w in ftext for w in CONSENT_WORDS) or "персональн" in ftext or "политик" in ftext:
                consent_checkbox = True
                break
    consent_text_present = any(w in text_low for w in CONSENT_WORDS)
    if has_forms:
        add("form_consent", "Согласие на обработку ПДн у форм сбора данных",
            consent_checkbox or consent_text_present, 20,
            f"Форм: {len(forms)}, полей ПДн: {len(pd_inputs)}; чекбокс согласия: {consent_checkbox}; текст согласия на странице: {consent_text_present}",
            "К каждой форме (заявка, обратная связь, подписка) добавить чекбокс согласия на обработку ПДн со ссылкой на политику. Согласие — до отправки данных (ст. 9 152-ФЗ).")
    else:
        add("form_consent", "Формы сбора ПДн на главной не обнаружены", True, 5,
            "Формы не найдены на проверенной странице",
            "Если формы есть на других страницах — проверить наличие согласия и там.")

    # 5. Реквизиты оператора
    inn = INN_RE.search(text) or INN_RE.search(policy_text_low) if policy_text_low else INN_RE.search(text)
    ogrn = OGRN_RE.search(text) or (OGRN_RE.search(policy_text_low) if policy_text_low else None)
    has_inn = bool(inn)
    add("operator_details", "Указаны реквизиты оператора (ИНН/ОГРН)", has_inn, 10,
        f"ИНН: {'есть' if inn else 'нет'}, ОГРН: {'есть' if ogrn else 'нет'}",
        "Указать оператора ПДн: наименование/ФИО, ИНН (и ОГРН/ОГРНИП), адрес — в политике и в реквизитах сайта.")

    # 6. Контакты для обращений субъекта (текст + mailto:/tel: ссылки + текст политики)
    mailto = soup.find("a", href=re.compile(r"^mailto:", re.I))
    tel = soup.find("a", href=re.compile(r"^tel:", re.I))
    email = EMAIL_RE.search(text) or (EMAIL_RE.search(policy_text_low) if policy_text_low else None) or mailto
    phone = PHONE_RE.search(text) or tel
    contacts = bool(email or phone)
    add("contacts", "Контакты для обращений субъекта ПДн", contacts, 5,
        f"Email: {'есть' if email else 'нет'}, телефон: {'есть' if phone else 'нет'}",
        "Указать контакт (email/телефон) для запросов субъекта ПДн (доступ, уточнение, отзыв согласия, удаление).")

    # 7. Цели обработки и права субъекта (в политике)
    base_for_rights = policy_text_low or text_low
    purposes = ("цел" in base_for_rights and "обработк" in base_for_rights)
    rights = any(w in base_for_rights for w in RIGHTS_WORDS)
    add("policy_content", "Политика раскрывает цели обработки и права субъекта", purposes and rights, 10,
        f"Цели обработки: {purposes}, права субъекта/отзыв/Роскомнадзор: {rights}",
        "В политике раскрыть: цели и правовые основания обработки, перечень ПДн, права субъекта и порядок их реализации, порядок отзыва согласия.")

    return res


def verdict(score, mx):
    pct = round(100 * score / mx) if mx else 0
    if pct >= 85:
        return pct, "Высокое соответствие", "#1a7f37"
    if pct >= 60:
        return pct, "Частичное соответствие — есть нарушения", "#bf8700"
    return pct, "Низкое соответствие — критичные нарушения", "#cf222e"


def html_report(results):
    now = datetime.datetime.now().strftime("%d.%m.%Y %H:%M")
    rows = []
    for res in results:
        if not res["fetched"]:
            rows.append(f'<div class="site"><h2>{res["url"]}</h2>'
                        f'<p class="err">Не удалось открыть сайт: {res.get("error")}</p></div>')
            continue
        pct, label, color = verdict(res["score"], res["max"])
        items = []
        for c in res["checks"]:
            icon = "✅" if c["ok"] else "❌"
            rec = "" if c["ok"] else f'<div class="rec"><b>Рекомендация:</b> {c["recommendation"]}</div>'
            items.append(
                f'<li class="{"ok" if c["ok"] else "bad"}"><span class="ic">{icon}</span>'
                f'<b>{c["title"]}</b> <span class="w">[{c["weight"]} б.]</span>'
                f'<div class="det">{c["detail"]}</div>{rec}</li>')
        rows.append(
            f'<div class="site"><h2>{res["url"]}</h2>'
            f'<div class="score" style="background:{color}">{pct}% — {label} '
            f'({res["score"]}/{res["max"]} баллов)</div>'
            f'<ul>{"".join(items)}</ul></div>')
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>Отчёт проверки на соответствие 152-ФЗ</title>
<style>
body{{font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#1f2328;line-height:1.5}}
h1{{font-size:22px}} h2{{font-size:18px;margin-top:28px;border-top:1px solid #d0d7de;padding-top:16px}}
.meta{{color:#656d76;font-size:13px}}
.score{{color:#fff;display:inline-block;padding:6px 12px;border-radius:6px;font-weight:600;margin:8px 0}}
ul{{list-style:none;padding:0}} li{{padding:10px 12px;border:1px solid #d0d7de;border-radius:8px;margin:8px 0}}
li.bad{{background:#fff8f8;border-color:#ffcece}} li.ok{{background:#f6fff8}}
.ic{{margin-right:6px}} .w{{color:#656d76;font-size:12px}}
.det{{color:#656d76;font-size:13px;margin-top:4px}}
.rec{{margin-top:6px;font-size:13px;background:#fff3cd;border-left:3px solid #bf8700;padding:6px 10px;border-radius:4px}}
.err{{color:#cf222e}} footer{{margin-top:32px;color:#656d76;font-size:12px;border-top:1px solid #d0d7de;padding-top:12px}}
</style></head><body>
<h1>Отчёт проверки сайта на соответствие 152-ФЗ</h1>
<p class="meta">Дата проверки: {now}. Проверка носит информационный характер и не заменяет юридический аудит.</p>
{"".join(rows)}
<footer>Сформировано автоматическим сканером соответствия 152-ФЗ. Для устранения выявленных нарушений доступна услуга внедрения.</footer>
</body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--out", default="fz152_report.html")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--render", action="store_true",
                    help="рендерить JS через Playwright (точнее на SPA/динамических сайтах)")
    a = ap.parse_args()
    global RENDER
    RENDER = a.render
    results = [analyze(u) for u in a.urls]
    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for res in results:
            if not res["fetched"]:
                print(f"\n[{res['url']}] ОШИБКА: {res.get('error')}")
                continue
            pct, label, _ = verdict(res["score"], res["max"])
            print(f"\n=== {res['url']} — {pct}% ({label}) {res['score']}/{res['max']} ===")
            for c in res["checks"]:
                print(f"  {'OK ' if c['ok'] else 'НЕТ'} [{c['weight']:>2}] {c['title']}")
                if not c["ok"]:
                    print(f"        → {c['recommendation']}")
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(html_report(results))
    print(f"\nHTML-отчёт: {a.out}")


if __name__ == "__main__":
    main()
