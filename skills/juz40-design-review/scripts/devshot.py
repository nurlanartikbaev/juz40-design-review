#!/usr/bin/env python3
"""Снимает дев для дизайн-ревью: скрины, значения стилей и парные фрагменты.

Команды:
  setup                          установить зависимости
  login URL                      открыть окно для входа и сохранить сессию
  logout URL                     удалить сохранённую сессию
  capture URL --out DIR --name N снять страницу и значения стилей
  pair DESIGN DEV --out DIR      нарезать макет и дев на парные фрагменты

Каждая команда печатает JSON в stdout.
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse, urlunparse

HOME = Path(os.environ.get("JUZ40_REVIEW_HOME", Path.home() / ".juz40-design-review"))
VENV = HOME / "venv"
VENV_PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SESSIONS = HOME / "sessions"
RUNS = HOME / "runs"
REQUIREMENTS = ["playwright==1.49.1", "pillow==11.0.0"]
INSTALLED = HOME / "installed-requirements.txt"
LOGIN_PATH = re.compile(r"(^|/)(login|signin|sign-in|auth|sso)(/|\?|$)", re.I)
TEST_HOST = re.compile(r"(^|[.-])(stage|staging|dev|develop|test|testing|qa|preview|sandbox|demo)([.-]|\d|$)", re.I)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
MAX_SHOT_HEIGHT = 12000
SESSION_MAX_AGE = 7 * 24 * 3600
RUN_MAX_AGE = 24 * 3600
FREEZE_CSS = (
    "*,*::before,*::after{transition-duration:0s!important;transition-delay:0s!important;"
    "animation-duration:0s!important;animation-delay:0s!important;"
    "animation-iteration-count:1!important;caret-color:transparent!important}"
)

EXTRACT_JS = r"""
(opts) => {
  const scope = opts.root ? document.querySelector(opts.root) : document.body;
  if (!scope) return { error: 'root_not_found' };
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const cache = new Map();
  const toHex = (value) => {
    if (!value || value === 'none') return null;
    if (cache.has(value)) return cache.get(value);
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = '#000';
    ctx.fillStyle = value;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
    let result = null;
    if (a > 0) {
      result = '#' + [r, g, b].map((n) => n.toString(16).padStart(2, '0')).join('');
      if (a < 255) result += ' / ' + (a / 255).toFixed(2);
    }
    cache.set(value, result);
    return result;
  };
  const GENERATED_ID = /^(mat|cdk|mdc|ng|p|nz)-|\d{3,}|[a-f0-9]{8,}/i;
  const escapeId = (v) => (window.CSS && CSS.escape ? CSS.escape(v) : v.replace(/[^\w-]/g, '\\$&'));
  const selector = (el) => {
    const parts = [];
    let node = el;
    while (node && node !== document.body && node !== document.documentElement && parts.length < 5) {
      const testId = node.getAttribute('data-testid');
      if (testId) { parts.unshift(`[data-testid="${testId.replace(/["\\]/g, '\\$&')}"]`); break; }
      if (node.id && !GENERATED_ID.test(node.id)) { parts.unshift('#' + escapeId(node.id)); break; }
      const tag = node.tagName.toLowerCase();
      const same = node.parentElement
        ? [...node.parentElement.children].filter((c) => c.tagName === node.tagName)
        : [];
      parts.unshift(same.length > 1 ? `${tag}:nth-of-type(${same.indexOf(node) + 1})` : tag);
      // Путь начинается от ближайшего компонента Angular.
      if (tag.includes('-') && parts.length > 1) break;
      node = node.parentElement;
    }
    return parts.join(' > ');
  };
  const LIBRARY = /^(mat|cdk|mdc|p|nz|tui|ion|kendo|dx)-/;
  const componentHosts = (el) => {
    const hosts = [];
    let node = el;
    while (node && node !== document.body && hosts.length < 4) {
      const tag = node.tagName.toLowerCase();
      if (tag.includes('-')) hosts.push(tag);
      node = node.parentElement;
    }
    return hosts;
  };
  const ngComponent = (el) => {
    try {
      const owner = window.ng && window.ng.getOwningComponent && window.ng.getOwningComponent(el);
      return owner && owner.constructor ? owner.constructor.name : null;
    } catch (e) { return null; }
  };
  const ANGULAR_STATE_CLASS = /^ng-(star-inserted|untouched|touched|pristine|dirty|valid|invalid|pending|submitted|animating|trigger(-.*)?|tns-.*)$/;
  const sides = (s, prop, suffix = '') => {
    const v = ['Top', 'Right', 'Bottom', 'Left'].map((d) => parseFloat(s[prop + d + suffix]) || 0);
    return v.some(Boolean) ? v : null;
  };
  const visible = (el, s) => {
    if (s.display === 'none') return false;
    if (el.checkVisibility) return el.checkVisibility({ opacityProperty: true, visibilityProperty: true });
    return s.visibility !== 'hidden' && parseFloat(s.opacity) !== 0;
  };
  const fontOf = (s) => ({
    family: s.fontFamily.split(',')[0].replace(/["']/g, '').trim(),
    size: parseFloat(s.fontSize),
    weight: Number(s.fontWeight) || s.fontWeight,
    lineHeight: s.lineHeight === 'normal' ? 'normal' : parseFloat(s.lineHeight),
    letterSpacing: s.letterSpacing === 'normal' ? 0 : parseFloat(s.letterSpacing),
    color: toHex(s.color),
  });
  const stripUrl = (u) => (u || '').split(/[?#]/)[0].slice(0, 200);
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'META', 'LINK', 'HEAD']);
  const MEDIA = new Set(['IMG', 'SVG', 'VIDEO', 'CANVAS', 'BUTTON', 'A']);
  const FORM = new Set(['INPUT', 'TEXTAREA', 'SELECT']);

  const ordered = [];
  const seen = new Set();
  const add = (list) => { for (const el of list) if (!seen.has(el)) { seen.add(el); ordered.push(el); } };
  // Оверлеи идут первыми: лимит элементов не должен отрезать открытый диалог.
  const overlay = document.querySelector('.cdk-overlay-container');
  if (overlay) add(overlay.querySelectorAll('*'));
  add(scope.querySelectorAll('*'));

  const index = new Map();
  const elements = [];
  let truncated = false;
  for (const el of ordered) {
    const tag = el.tagName.toUpperCase();
    if (SKIP.has(tag)) continue;
    if (el instanceof SVGElement && tag !== 'SVG') continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) continue;
    const s = getComputedStyle(el);
    if (!visible(el, s)) continue;
    const isIcon = tag === 'MAT-ICON' || el.classList.contains('material-icons') || el.classList.contains('material-symbols-outlined');
    const text = [...el.childNodes]
      .filter((n) => n.nodeType === Node.TEXT_NODE)
      .map((n) => n.textContent.trim())
      .filter(Boolean)
      .join(' ');
    const bg = toHex(s.backgroundColor);
    const bgImage = s.backgroundImage !== 'none' ? (s.backgroundImage.includes('gradient') ? 'gradient' : 'image') : null;
    const borderWidth = ['Top', 'Right', 'Bottom', 'Left'].map((d) => parseFloat(s[`border${d}Width`]) || 0);
    const hasBorder = borderWidth.some(Boolean);
    const radii = ['TopLeft', 'TopRight', 'BottomRight', 'BottomLeft'].map((c) => parseFloat(s[`border${c}Radius`]) || 0);
    const shadow = s.boxShadow !== 'none' ? s.boxShadow : null;
    const isLayout = s.display.includes('flex') || s.display.includes('grid');
    const padding = sides(s, 'padding');
    const margin = sides(s, 'margin');
    if (!text && !bg && !bgImage && !hasBorder && !radii.some(Boolean) && !shadow && !isLayout && !padding
        && !MEDIA.has(tag) && !FORM.has(tag) && !isIcon) continue;
    if (elements.length >= opts.maxElements) { truncated = true; break; }

    const item = {
      id: elements.length,
      sel: selector(el),
      tag: tag.toLowerCase(),
      box: [r.left + scrollX, r.top + scrollY, r.width, r.height].map((n) => Math.round(n * 100) / 100),
    };
    let parent = el.parentElement;
    while (parent && !index.has(parent)) parent = parent.parentElement;
    if (parent) {
      const p = elements[index.get(parent)];
      item.parent = p.id;
      item.offset = [Math.round((item.box[0] - p.box[0]) * 100) / 100, Math.round((item.box[1] - p.box[1]) * 100) / 100];
    }
    index.set(el, item.id);

    const classes = [...el.classList].filter((c) => !ANGULAR_STATE_CLASS.test(c)).slice(0, 8).join(' ');
    if (classes) item.classes = classes;
    const components = componentHosts(el);
    if (components.length) {
      item.components = components;
      const own = components.find((c) => !LIBRARY.test(c));
      if (own) item.component = own;
      if (LIBRARY.test(components[0])) item.library = components[0];
    }
    const ng = ngComponent(el);
    if (ng) item.ngComponent = ng;
    if (el.closest('.cdk-overlay-container')) item.overlay = true;
    if (tag.includes('-') && s.display === 'inline') item.inlineHost = true;

    if (isIcon) {
      item.icon = el.getAttribute('data-mat-icon-name') || el.getAttribute('svgicon') || text || null;
      item.font = fontOf(s);
    } else if (text) {
      item.text = text.slice(0, 160);
      item.font = fontOf(s);
      if (s.textTransform !== 'none') item.font.transform = s.textTransform;
      if (s.textAlign !== 'start') item.font.align = s.textAlign;
      const lh = parseFloat(s.lineHeight);
      if (lh) item.lines = Math.max(1, Math.round(r.height / lh));
      const clips = s.overflow !== 'visible' || s.overflowX !== 'visible' || s.textOverflow === 'ellipsis'
        || (s.webkitLineClamp && s.webkitLineClamp !== 'none');
      if (clips && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)) item.textCut = true;
    }
    if (FORM.has(tag)) {
      item.font = fontOf(s);
      if (el.placeholder) item.placeholder = el.placeholder.slice(0, 160);
      if (tag !== 'SELECT' && el.value) item.hasValue = true;
    }
    if (bg) item.bg = bg;
    if (bgImage) item.bgImage = bgImage;
    if (hasBorder) item.border = { width: borderWidth, color: toHex(s.borderTopColor), style: s.borderTopStyle };
    if (radii.some(Boolean)) item.radius = radii.every((v) => v === radii[0]) ? radii[0] : radii;
    if (shadow) item.shadow = shadow;
    if (padding) item.padding = padding;
    if (margin) item.margin = margin;
    if (isLayout) {
      item.layout = {
        display: s.display,
        direction: s.flexDirection,
        justify: s.justifyContent,
        align: s.alignItems,
        wrap: s.flexWrap,
        rowGap: parseFloat(s.rowGap) || 0,
        columnGap: parseFloat(s.columnGap) || 0,
      };
      if (s.display.includes('grid')) item.layout.columns = s.gridTemplateColumns;
    }
    if (s.maxWidth !== 'none') item.maxWidth = s.maxWidth;
    if (s.minWidth !== 'auto' && s.minWidth !== '0px') item.minWidth = s.minWidth;
    if (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) {
      item.outline = { width: parseFloat(s.outlineWidth), color: toHex(s.outlineColor), offset: parseFloat(s.outlineOffset) || 0 };
    }
    if (parseFloat(s.opacity) < 1) item.opacity = parseFloat(s.opacity);
    if (tag === 'SVG') {
      const fill = toHex(s.fill);
      if (fill) item.fill = fill;
      if (s.stroke !== 'none') item.stroke = toHex(s.stroke);
      const use = el.querySelector('use');
      if (use) item.iconRef = (use.getAttribute('href') || use.getAttribute('xlink:href') || '').slice(0, 120);
    }
    if (tag === 'IMG') {
      item.src = stripUrl(el.currentSrc || el.src);
      item.objectFit = s.objectFit;
      if (el.complete && el.naturalWidth === 0) item.broken = true;
    }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') item.disabled = true;
    elements.push(item);
  }

  const cssVariables = {};
  let count = 0;
  const rootStyle = getComputedStyle(document.documentElement);
  for (const sheet of [...document.styleSheets]) {
    let rules;
    try { rules = sheet.cssRules; } catch (e) { continue; }
    for (const rule of [...rules]) {
      if (!rule.style || !/(^|,)\s*(:root|html)\b/.test(rule.selectorText || '')) continue;
      for (const name of [...rule.style]) {
        if (!name.startsWith('--') || name in cssVariables || count >= 500) continue;
        cssVariables[name] = rootStyle.getPropertyValue(name).trim().slice(0, 80);
        count += 1;
      }
    }
  }
  const loadedFonts = [...new Set([...document.fonts].filter((f) => f.status === 'loaded').map((f) => f.family.replace(/["']/g, '')))];
  const angularRoot = document.querySelector('[ng-version]');
  return {
    framework: angularRoot ? { name: 'angular', version: angularRoot.getAttribute('ng-version'), devMode: !!(window.ng && window.ng.getOwningComponent) } : null,
    page: {
      width: document.documentElement.scrollWidth,
      height: document.documentElement.scrollHeight,
      horizontalOverflow: document.documentElement.scrollWidth > innerWidth,
    },
    truncated,
    loadedFonts,
    cssVariables,
    elements,
  };
}
"""


def emit(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


class Failure(Exception):
    def __init__(self, message, code=1, **extra):
        super().__init__(message)
        self.code = code
        self.extra = extra


def fail(message, code=1, **extra):
    raise Failure(message, code, **extra)


def ensure_venv(argv):
    """Запускает скрипт внутри окружения со всеми зависимостями."""
    if Path(sys.prefix).resolve() == VENV.resolve():
        return
    current = INSTALLED.read_text(encoding="utf-8") if INSTALLED.exists() else ""
    if not VENV_PYTHON.exists() or current != "\n".join(REQUIREMENTS):
        fail("Зависимости нужно установить или обновить. Запустите: python3 scripts/devshot.py setup")
    done = subprocess.run([str(VENV_PYTHON), str(Path(__file__).resolve()), *argv])
    sys.exit(done.returncode)


def launch(playwright, headless=True):
    try:
        return playwright.chromium.launch(channel="chrome", headless=headless)
    except Exception:
        return playwright.chromium.launch(headless=headless)


def session_path(url):
    host = urlparse(url).netloc or "local"
    return SESSIONS / (re.sub(r"[^a-zA-Z0-9.-]", "_", host) + ".json")


def strip_url(url):
    """Убирает параметры запроса: в них бывают токены и личные данные."""
    parsed = urlparse(url)
    fragment = parsed.fragment.split("?")[0]
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", fragment))


def cleanup():
    """Удаляет старые запуски и сессии."""
    now = time.time()
    if RUNS.exists():
        for folder in RUNS.iterdir():
            if folder.is_dir() and now - folder.stat().st_mtime > RUN_MAX_AGE:
                shutil.rmtree(folder, ignore_errors=True)
    if SESSIONS.exists():
        for file in SESSIONS.glob("*.json"):
            if now - file.stat().st_mtime > SESSION_MAX_AGE:
                file.unlink(missing_ok=True)


def check_url(url, confirmed):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        fail("Нужен адрес, который начинается с http:// или https://", code=2)
    host = parsed.hostname.lower()
    if host in LOCAL_HOSTS or host.endswith((".localhost", ".test")) or TEST_HOST.search(host):
        return
    if not confirmed:
        fail(
            "Адрес не похож на локальный сервер или тестовый стенд. Спросите пользователя и повторите с --confirm-host",
            code=4,
            needs_confirmation=True,
            host=host,
        )


def cmd_setup(_args):
    HOME.mkdir(parents=True, exist_ok=True)
    hint = "Если вы за корпоративным прокси, задайте HTTPS_PROXY и PIP_CERT и повторите"
    try:
        if not VENV_PYTHON.exists():
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True, timeout=300)
        subprocess.run(
            [str(VENV_PYTHON), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *REQUIREMENTS],
            check=True,
            timeout=900,
        )
        probe = (
            "from playwright.sync_api import sync_playwright as s\n"
            "with s() as p:\n"
            "    p.chromium.launch(channel='chrome', headless=True).close()\n"
        )
        chrome = subprocess.run([str(VENV_PYTHON), "-c", probe], capture_output=True, timeout=120).returncode == 0
        if not chrome:
            subprocess.run([str(VENV_PYTHON), "-m", "playwright", "install", "chromium"], check=True, timeout=900)
    except (subprocess.SubprocessError, OSError) as error:
        fail(f"Установка не удалась: {error}. {hint}")
    INSTALLED.write_text("\n".join(REQUIREMENTS), encoding="utf-8")
    emit({"ok": True, "browser": "chrome" if chrome else "chromium", "home": str(HOME)})


def cmd_login(args):
    from playwright.sync_api import Error, sync_playwright

    check_url(args.url, args.confirm_host)
    SESSIONS.mkdir(parents=True, exist_ok=True)
    os.chmod(SESSIONS, 0o700)
    target = session_path(args.url)
    temp = target.with_suffix(".tmp")
    saved = False
    with sync_playwright() as p:
        browser = launch(p, headless=False)
        context = browser.new_context(storage_state=str(target) if target.exists() else None, viewport=None)
        page = context.new_page()
        page.goto(args.url, wait_until="domcontentloaded")
        deadline = time.time() + args.timeout
        while time.time() < deadline and browser.is_connected() and context.pages:
            try:
                context.storage_state(path=str(temp))
                os.chmod(temp, 0o600)
                temp.replace(target)
                saved = True
                context.pages[0].wait_for_timeout(1500)
            except Error:
                break
        try:
            browser.close()
        except Error:
            pass
    if not saved:
        fail("Сессия не сохранена. Запустите вход ещё раз")
    emit({"ok": True, "session": str(target), "expires_in_days": SESSION_MAX_AGE // 86400})


def cmd_logout(args):
    target = session_path(args.url)
    existed = target.exists()
    target.unlink(missing_ok=True)
    emit({"ok": True, "removed": existed})


def settle(page, timeout_ms):
    try:
        page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 10000))
    except Exception:
        pass
    try:
        # Angular завершает отрисовку после загрузки данных.
        page.wait_for_function(
            "() => { const get = window.getAllAngularTestabilities;"
            " return !get || get().every((item) => item.isStable()); }",
            timeout=min(timeout_ms, 8000),
        )
    except Exception:
        pass
    page.evaluate("document.fonts ? document.fonts.ready.then(() => true) : true")


def scroll_through(page):
    """Прокручивает страницу, чтобы загрузить ленивые изображения. Бесконечная лента не зациклит её."""
    page.evaluate(
        """async () => {
          const step = Math.max(200, innerHeight - 100);
          const started = Date.now();
          for (let i = 0, y = 0; i < 50 && Date.now() - started < 15000
               && y < document.documentElement.scrollHeight; i += 1, y += step) {
            scrollTo(0, y);
            await new Promise((r) => setTimeout(r, 120));
          }
          scrollTo(0, 0);
          await new Promise((r) => setTimeout(r, 200));
        }"""
    )


def parse_pairs(items):
    pairs = {}
    for item in items:
        if "=" not in item:
            fail(f"Укажите значение так: ключ=значение ({item})", code=2)
        key, value = item.split("=", 1)
        pairs[key] = value
    return pairs


def cmd_capture(args):
    from playwright.sync_api import sync_playwright

    check_url(args.url, args.confirm_host)
    cleanup()
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    png = out / f"{args.name}.png"
    data_file = out / f"{args.name}.json"
    session = session_path(args.url)
    storage = parse_pairs(args.local_storage)

    with sync_playwright() as p:
        browser = launch(p)
        options = {
            "viewport": {"width": args.width, "height": args.height},
            "device_scale_factor": args.scale,
            "storage_state": str(session) if session.exists() else None,
            "color_scheme": args.color_scheme,
        }
        if args.locale:
            options["locale"] = args.locale
        if args.mobile:
            options.update({"is_mobile": True, "has_touch": True})
        context = browser.new_context(**options)
        if storage:
            context.add_init_script(
                "(() => { const entries = %s; for (const [k, v] of Object.entries(entries)) "
                "{ try { localStorage.setItem(k, v); } catch (e) {} } })();" % json.dumps(storage)
            )
        page = context.new_page()
        page.set_default_timeout(args.timeout * 1000)
        console_errors = []
        page.on("console", lambda m: console_errors.append(m.text[:300]) if m.type == "error" else None)
        response = page.goto(args.url, wait_until="domcontentloaded", timeout=args.timeout * 1000)
        settle(page, args.timeout * 1000)

        final = urlparse(page.url)
        requested = urlparse(args.url)
        status = response.status if response else None
        # Angular с HashLocationStrategy хранит маршрут после символа #.
        on_login = LOGIN_PATH.search(final.path) or LOGIN_PATH.search(final.fragment)
        asked_login = LOGIN_PATH.search(requested.path) or LOGIN_PATH.search(requested.fragment)
        has_password = page.locator("input[type=password]").count() > 0
        if not asked_login and (on_login or has_password):
            browser.close()
            fail("Страница требует вход", code=3, needs_login=True, final_url=strip_url(page.url))
        if (final.hostname or "").lower() != (requested.hostname or "").lower():
            browser.close()
            fail("Страница перенаправила на другой адрес", code=6, final_url=strip_url(page.url))
        if status and status >= 400:
            browser.close()
            fail(f"Страница ответила кодом {status}", code=5, status=status)

        page.add_style_tag(content=FREEZE_CSS)
        scroll_through(page)
        for selector in args.click:
            page.locator(selector).first.click()
            settle(page, 3000)
        for selector in args.hover:
            page.locator(selector).first.hover()
        if args.focus:
            page.locator(args.focus).first.focus()
        if args.wait_for:
            page.locator(args.wait_for).first.wait_for(state="visible")
        page.wait_for_timeout(args.delay)

        data = page.evaluate(EXTRACT_JS, {"maxElements": args.max_elements, "root": args.root})
        if data.get("error") == "root_not_found":
            browser.close()
            fail(f"Элемент {args.root} не найден на странице", code=2)
        shot = {
            "path": str(png),
            "full_page": True,
            "animations": "disabled",
            "caret": "hide",
            "mask": [page.locator("input[type=password]")],
            "mask_color": "#9AA0A6",
        }
        # Бесконечная лента растит страницу: без лимита скрин весит гигабайты и роняет браузер.
        if data["page"]["height"] > MAX_SHOT_HEIGHT:
            shot["clip"] = {"x": 0, "y": 0, "width": data["page"]["width"], "height": MAX_SHOT_HEIGHT}
            data["screenshotCut"] = MAX_SHOT_HEIGHT
        page.screenshot(**shot)
        data.update(
            {
                "url": strip_url(page.url),
                "status": status,
                "viewport": {"width": args.width, "height": args.height, "scale": args.scale},
                "options": {"locale": args.locale, "colorScheme": args.color_scheme, "mobile": args.mobile},
                "consoleErrors": console_errors[:20],
            }
        )
        data_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        browser.close()

    emit(
        {
            "ok": True,
            "png": str(png),
            "json": str(data_file),
            "status": data["status"],
            "framework": data["framework"],
            "page": data["page"],
            "elements": len(data["elements"]),
            "truncated": data["truncated"],
            "screenshotCut": data.get("screenshotCut"),
            "loadedFonts": data["loadedFonts"],
            "cssVariables": len(data["cssVariables"]),
            "consoleErrors": len(data["consoleErrors"]),
        }
    )


def cmd_pair(args):
    from PIL import Image, ImageDraw

    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    gap = 16

    def to_css(image):
        # Каждое изображение приводится к ширине фрейма отдельно: масштаб скринов может отличаться.
        scale = image.width / args.css_width
        return image.convert("RGB").resize((args.css_width, round(image.height / scale)), Image.LANCZOS)

    with Image.open(args.design) as d, Image.open(args.dev) as v:
        design, dev = to_css(d), to_css(v)
    width = args.css_width
    height = max(design.height, dev.height)
    columns = max(1, math.ceil(width / args.tile_width))
    tile_w = math.ceil(width / columns)
    step = max(1, args.tile_height - args.overlap)
    rows = max(1, math.ceil(max(height - args.overlap, 1) / step))
    tiles = []
    for row in range(rows):
        for column in range(columns):
            x, y = column * tile_w, row * step
            box = (x, y, x + tile_w, y + args.tile_height)
            canvas = Image.new("RGB", (tile_w * 2 + gap, args.tile_height), "#FF00FF")
            canvas.paste(design.crop(box), (0, 0))
            canvas.paste(dev.crop(box), (tile_w + gap, 0))
            ImageDraw.Draw(canvas).rectangle((tile_w, 0, tile_w + gap - 1, args.tile_height), fill="#111111")
            path = out / f"pair-{row + 1:02d}-{column + 1:02d}.png"
            canvas.save(path, "PNG", optimize=True)
            tiles.append({"file": str(path), "x": x, "y": y, "width": tile_w, "height": args.tile_height})
    emit(
        {
            "left": "макет",
            "right": "дев",
            "design": {"width": design.width, "height": design.height},
            "dev": {"width": dev.width, "height": dev.height},
            "tiles": tiles,
        }
    )


def build_parser():
    parser = argparse.ArgumentParser(description="Скрины и значения для дизайн-ревью")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("setup")

    login = commands.add_parser("login")
    login.add_argument("url")
    login.add_argument("--timeout", type=int, default=600)
    login.add_argument("--confirm-host", action="store_true")

    logout = commands.add_parser("logout")
    logout.add_argument("url")

    capture = commands.add_parser("capture")
    capture.add_argument("url")
    capture.add_argument("--out", required=True)
    capture.add_argument("--name", required=True)
    capture.add_argument("--width", type=int, default=1440)
    capture.add_argument("--height", type=int, default=900)
    capture.add_argument("--scale", type=int, default=2)
    capture.add_argument("--timeout", type=int, default=30)
    capture.add_argument("--delay", type=int, default=300)
    capture.add_argument("--wait-for")
    capture.add_argument("--click", action="append", default=[])
    capture.add_argument("--hover", action="append", default=[])
    capture.add_argument("--focus")
    capture.add_argument("--root")
    capture.add_argument("--max-elements", type=int, default=3000)
    capture.add_argument("--locale")
    capture.add_argument("--color-scheme", choices=["light", "dark"], default="light")
    capture.add_argument("--local-storage", action="append", default=[])
    capture.add_argument("--mobile", action="store_true")
    capture.add_argument("--confirm-host", action="store_true")

    pair = commands.add_parser("pair")
    pair.add_argument("design")
    pair.add_argument("dev")
    pair.add_argument("--out", required=True)
    pair.add_argument("--css-width", type=int, required=True)
    pair.add_argument("--tile-width", type=int, default=760)
    pair.add_argument("--tile-height", type=int, default=800)
    pair.add_argument("--overlap", type=int, default=40)
    return parser


def main():
    if sys.version_info < (3, 9):
        print(json.dumps({"error": "Нужен Python 3.9 или новее"}, ensure_ascii=False))
        sys.exit(1)
    argv = sys.argv[1:]
    try:
        args = build_parser().parse_args(argv)
        if args.command == "setup":
            cmd_setup(args)
            return
        if args.command == "logout":
            cmd_logout(args)
            return
        ensure_venv(argv)
        {"login": cmd_login, "capture": cmd_capture, "pair": cmd_pair}[args.command](args)
    except Failure as failure:
        print(json.dumps({"error": str(failure), **failure.extra}, ensure_ascii=False, indent=2))
        sys.exit(failure.code)
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as error:  # Агент читает JSON, поэтому ошибка не должна приходить трейсбеком.
        print(json.dumps({"error": f"{type(error).__name__}: {error}"[:500]}, ensure_ascii=False, indent=2))
        sys.exit(1)


if __name__ == "__main__":
    main()
