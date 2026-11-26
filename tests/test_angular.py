"""Tests devshot.py on a static page that reproduces the DOM an Angular app renders.

Run with the Python from the skill environment:
  ~/.juz40-design-review/venv/bin/python tests/test_angular.py skills/juz40-design-review <output folder>
"""
import http.server
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

devshot, out = Path(sys.argv[1]) / "scripts" / "devshot.py", Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)

APP = """<!doctype html><meta charset=utf-8><style>
app-root,app-catalog-page,app-course-card,mat-dialog-container{display:block}button{height:40px}</style>
<app-root ng-version="17.3.12"><app-catalog-page _nghost-abc-1>
<app-course-card _nghost-def-2 _ngcontent-abc-1 class="ng-star-inserted">
<div _ngcontent-def-2 class="card-actions ng-tns-c12-3">
<button _ngcontent-def-2 class="btn btn-primary mat-mdc-button ng-star-inserted ng-untouched ng-pristine">Купить курс</button>
<mat-icon data-mat-icon-name="arrow" style="display:inline-block;width:24px;height:24px">arrow_forward</mat-icon>
</div></app-course-card><app-inline-host>Текст в хосте</app-inline-host></app-catalog-page></app-root>
<div class="cdk-overlay-container"><mat-dialog-container><p class="dialog-title ng-star-inserted">Окно оплаты</p></mat-dialog-container></div>
<script>
let stable = false;
window.getAllAngularTestabilities = () => [{ isStable: () => stable }];
window.ng = { getOwningComponent: (el) => el.closest('app-course-card') ? new (class CourseCardComponent {})() : null };
setTimeout(() => {
  const late = document.createElement('p');
  late.textContent = 'Поздний блок';
  document.querySelector('app-course-card').append(late);
  stable = true;
}, 1800);
</script>"""
PLAIN = "<!doctype html><meta charset=utf-8><main><button class='btn'>Обычная кнопка</button></main>"
HASH = "<!doctype html><meta charset=utf-8><script>location.hash = '#/auth/login?next=1'</script><p>Вход</p>"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = {"/hash": HASH, "/plain": PLAIN}.get(self.path, APP)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_address[1]}"
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print("PASS" if ok else "FAIL", name, "" if ok else str(detail)[:300])


def capture(path, name):
    done = subprocess.run([sys.executable, str(devshot), "capture", base + path, "--out", str(out), "--name", name],
                          capture_output=True, text=True)
    return done.returncode, json.loads(done.stdout)


started = time.time()
code, summary = capture("/app", "app")
elapsed = time.time() - started
check("capture exits 0", code == 0, summary)
check("Angular version reported", (summary.get("framework") or {}).get("version") == "17.3.12", summary.get("framework"))
data = json.loads((out / "app.json").read_text())
by_text = {e["text"]: e for e in data["elements"] if e.get("text")}
button = by_text["Купить курс"]
check("nearest component listed first", button["components"] == ["app-course-card", "app-catalog-page", "app-root"], button.get("components"))
check("own component chosen", button.get("component") == "app-course-card", button)
check("component class from ng debug api", button.get("ngComponent") == "CourseCardComponent", button)
check("selector starts at the component", button["sel"].startswith("app-course-card > div > button"), button["sel"])
check("state classes removed", button["classes"] == "btn btn-primary mat-mdc-button", button.get("classes"))
dialog = by_text["Окно оплаты"]
check("overlay element marked", dialog.get("overlay") is True and dialog.get("library") == "mat-dialog-container", dialog)
icon = next((e for e in data["elements"] if e["tag"] == "mat-icon"), {})
check("material icon is an icon, not text", icon.get("icon") == "arrow" and "arrow_forward" not in by_text, icon)
check("inline Angular host flagged", any(e.get("inlineHost") for e in data["elements"]), [e["tag"] for e in data["elements"]])
check("waits until Angular is stable", "Поздний блок" in by_text, list(by_text))
check("stable page does not wait for the full timeout", elapsed < 25, elapsed)

code, summary = capture("/hash", "hash")
check("hash route login detected", code == 3 and summary.get("needs_login") is True, summary)

code, summary = capture("/plain", "plain")
plain = json.loads((out / "plain.json").read_text())
check("page without Angular still works", code == 0 and summary["framework"] is None, summary)
check("page without components has no component field", all("components" not in e for e in plain["elements"]))

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
