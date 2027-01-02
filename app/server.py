"""Filament Shelf: serves the phone page and talks to Spoolman and Moonraker.

No database of its own. Roll number = Spoolman spool ID. Box barcodes are stored comma-separated
in the filament's article_number field. Prints come from Moonraker's history, prints moved to
another roll are noted in Moonraker's database. Errors are codes, app.js turns them into text.
"""
import hashlib
import json
import math
import os
import re
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SPOOLMAN = os.environ.get("SPOOLMAN_URL", "http://127.0.0.1:7912").rstrip("/")
MOONRAKER = os.environ.get("MOONRAKER_URL", "http://127.0.0.1:7125").rstrip("/")
STATIC = Path(__file__).parent / "static"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/i18n.js": ("i18n.js", "text/javascript; charset=utf-8"),
    "/zxing.js": ("zxing.js", "text/javascript; charset=utf-8"),
    "/zxing_reader.wasm": ("zxing_reader.wasm", "application/wasm"),
    "/symbol.png": ("symbol.png", "image/png"),
}
# g/cm³. PLA 1.25 matches the grams OrcaSlicer calculates for Elegoo PLA.
DENSITY = {"PLA": 1.25, "PETG": 1.27, "TPU": 1.21, "ASA": 1.07, "ABS": 1.04}
DIAMETER = 1.75
WRITE = threading.Lock()  # ponytail: one lock for all changes, enough for one household


# Not 502: Cloudflare replaces a 502 from the origin with its own page and our error text gets lost.
UPSTREAM = 424


class Fail(Exception):
    def __init__(self, status, code, **args):
        super().__init__(code)
        self.status, self.body = status, {"error": code, "args": args}


def call(base, path, method="GET", body=None):
    req = urllib.request.Request(
        base + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read() or b"null")


def spoolman(path, method="GET", body=None):
    try:
        return call(SPOOLMAN, "/api/v1" + path, method, body)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise Fail(404, "gone")
        print("Spoolman", method, path, e.code, e.read()[:500], flush=True)
        raise Fail(UPSTREAM, "spoolman_rejected")
    except (OSError, ValueError):
        raise Fail(UPSTREAM, "spoolman_down")


def moonraker(path, method="GET", body=None):
    try:
        return call(MOONRAKER, path, method, body)["result"]
    except urllib.error.HTTPError as e:
        if e.code == 404 and "/spoolman/" in path:
            raise Fail(UPSTREAM, "printer_unlinked")
        raise Fail(UPSTREAM, "printer_rejected", http=e.code)
    except (OSError, ValueError, KeyError, TypeError):
        raise Fail(UPSTREAM, "printer_down")


def print_stats():
    return moonraker("/printer/objects/query?print_stats")["status"]["print_stats"]


def is_printing():
    return print_stats()["state"] in ("printing", "paused")


def active_id():
    return moonraker("/server/spoolman/spool_id")["spool_id"]


def printer_state():
    try:
        state = {"ok": True, "active": active_id()}
    except Fail as e:
        return {"ok": False, "error": e.body["error"], "active": None}
    try:
        state["printing"] = is_printing()
        jobs = moonraker("/server/history/list?limit=5&order=desc")["jobs"]
        done = next((j for j in jobs if j["status"] != "in_progress"), None)
        state["last_mm"] = done["filament_used"] if done else None
    except (Fail, KeyError, TypeError):
        state.setdefault("printing", None)  # Klipper is still starting: show the loaded roll anyway
    return state


def codes(filament):
    return [c for c in (filament.get("article_number") or "").split(",") if c]


def title(filament):
    return " ".join(x for x in (filament.get("material"), filament.get("name")) if x)


def kind(f):
    return {"id": f["id"], "title": title(f), "vendor": (f.get("vendor") or {}).get("name") or "",
            "hex": "#" + (f.get("color_hex") or "808a92")[:6], "weight": f.get("weight") or 1000,
            "tare": f.get("spool_weight") or 0}


def state():
    spools = spoolman("/spool")
    printer = printer_state()
    kinds = {}
    for s in spools:
        f = s["filament"]
        k = kinds.setdefault(f["id"], {**kind(f), "rolls": []})
        k["rolls"].append({"id": s["id"], "g": max(0, s.get("remaining_weight") or 0)})
        if s["id"] == printer["active"] and printer.get("last_mm"):
            printer["last_g"] = printer["last_mm"] * math.pi * (f["diameter"] / 2) ** 2 / 1000 * f["density"]
    ordered = sorted(kinds.values(), key=lambda k: k["title"])
    for k in ordered:
        k["rolls"].sort(key=lambda r: r["id"])
    return {"kinds": ordered, "printer": printer}


def number(body, key, low, high):
    v = body.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
        raise Fail(400, "number", low=low, high=high)
    return v


def text(body, key, pattern, error):
    v = body.get(key)
    if not isinstance(v, str) or not re.fullmatch(pattern, v.strip()):
        raise Fail(400, error)
    return v.strip()


CODE = r"[!-+\--~]{4,40}"  # printable ASCII without the comma


def find_code(code):
    return next((f for f in spoolman("/filament") if code in codes(f)), None)


def lookup(body):
    code = text(body, "code", CODE, "code_invalid")
    f = find_code(code)
    return {"code": code, "kind": kind(f) if f else None}


def add_roll(filament_id, grams):
    s = spoolman("/spool", "POST", {"filament_id": filament_id, "remaining_weight": grams})
    return {"id": s["id"], "title": title(s["filament"])}


def new_roll(body):
    f = spoolman(f"/filament/{number(body, 'kind', 1, 10**9):d}")
    return add_roll(f["id"], f.get("weight") or 1000)


def new_kind(body):
    code = body.get("code")
    if code is not None:
        code = text(body, "code", CODE, "code_invalid")
        if find_code(code):
            raise Fail(409, "code_known")
    material = body.get("material")
    if material not in DENSITY:
        raise Fail(400, "material")
    color = text(body, "color", r"[^\x00-\x1f]{1,40}", "color")
    vendor = text(body, "vendor", r"[^\x00-\x1f]{1,40}", "vendor")
    hexa = text(body, "hex", r"#[0-9a-fA-F]{6}", "hex")[1:]
    weight = number(body, "weight", 50, 10000)
    tare = number(body, "tare", 0, 2000)
    grams = number(body, "grams", 1, weight)

    def same(a, b):
        return (a or "").casefold() == b.casefold()
    old = next((f for f in spoolman("/filament")
                if same(f.get("material"), material) and same(f.get("name"), color)
                and same((f.get("vendor") or {}).get("name"), vendor) and f.get("weight") == weight), None)
    if old:  # same filament from another shop: learn the extra code
        if code:
            joined = ",".join(codes(old) + [code])
            if len(joined) > 64:
                raise Fail(409, "code_full")
            spoolman(f"/filament/{old['id']}", "PATCH", {"article_number": joined})
        return add_roll(old["id"], grams)
    v = next((v for v in spoolman("/vendor") if same(v["name"], vendor)), None) \
        or spoolman("/vendor", "POST", {"name": vendor})
    new = {"name": color, "vendor_id": v["id"], "material": material, "density": DENSITY[material],
           "diameter": DIAMETER, "weight": weight, "spool_weight": tare, "color_hex": hexa}
    if code:
        new["article_number"] = code
    return add_roll(spoolman("/filament", "POST", new)["id"], grams)


def load(body):
    s = spoolman(f"/spool/{number(body, 'id', 1, 10**9):d}")
    if s.get("archived"):
        raise Fail(409, "archived")
    before = active_id()
    if before != s["id"]:
        stats = print_stats()
        printing = stats["state"] in ("printing", "paused")
        if body.get("sure") is not True and printing:
            raise Fail(409, "printing" if before else "printing_uncounted")
        moonraker("/server/spoolman/spool_id", "POST", {"spool_id": s["id"]})
        # Moonraker counts from now on. What this print used before belongs to this roll only if no
        # other roll was loaded, otherwise it would be subtracted twice.
        if body.get("from_start") is True and printing and before is None and stats["filament_used"] > 0:
            try:
                spoolman(f"/spool/{s['id']}/use", "PUT", {"use_length": stats["filament_used"]})
            except Fail:
                moonraker("/server/spoolman/spool_id", "POST", {})  # so that trying again works
                raise
    return {"id": s["id"], "title": title(s["filament"])}


def weigh(body):
    s = spoolman(f"/spool/{number(body, 'id', 1, 10**9):d}")
    f = s["filament"]
    tare = s.get("spool_weight") or f.get("spool_weight") or 0
    grams = number(body, "gross", 1, 12000) - tare
    if grams < 0:
        raise Fail(400, "too_light", tare=tare)
    full = max(s.get("initial_weight") or 0, f.get("weight") or 0, grams)
    spoolman("/field/spool/weighed", "POST", {"name": "Weighed", "field_type": "datetime"})  # may exist already
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    spoolman(f"/spool/{s['id']}", "PATCH", {"initial_weight": full, "remaining_weight": grams,
                                            "extra": {**(s.get("extra") or {}), "weighed": json.dumps(now)}})
    return {"id": s["id"], "g": grams}


def unload(body):
    rid = number(body, "id", 1, 10**9)
    if active_id() == rid:  # another phone may have changed the roll meanwhile: leave that one in
        if body.get("sure") is not True and is_printing():
            raise Fail(409, "printing")
        moonraker("/server/spoolman/spool_id", "POST", {})  # Moonraker rejects null
    return {"id": rid}


def empty(body):
    s = spoolman(f"/spool/{number(body, 'id', 1, 10**9):d}")
    try:
        unload(body)
    except Fail as e:
        if e.body["error"] not in ("printer_down", "printer_unlinked"):  # printer is off: removing a roll must still work
            raise
    spoolman(f"/spool/{s['id']}", "PATCH", {"archived": True})  # stays visible in Spoolman
    return {"id": s["id"]}


def moved():
    """Prints moved to another roll: {job id: roll}"""
    try:
        return moonraker("/server/database/item?namespace=filament_shelf")["value"].get("moved", {})
    except Fail as e:
        if e.body["args"].get("http") == 404:  # nothing moved yet. Any other error must not look like that
            return {}
        raise


def rolls_of(job, moves):
    if job["job_id"] in moves:
        return [moves[job["job_id"]]]
    for a in job.get("auxiliary_data") or []:
        if a["name"] == "spool_ids":
            return [i for i in a["value"] or [] if i]
    return []


def prints():
    jobs = moonraker("/server/history/list?limit=100&order=desc")["jobs"]  # ponytail: the latest 100, add paging if missed
    moves = moved()
    spools = {s["id"]: s["filament"] for s in spoolman("/spool?allow_archived=true")}
    result = []
    for j in jobs:
        rolls = rolls_of(j, moves)
        f = next((spools[i] for i in rolls if i in spools), {"density": 1.25, "diameter": DIAMETER})
        result.append({
            "job": j["job_id"], "name": j["filename"].split("/")[-1].removesuffix(".gcode"), "status": j["status"],
            "time": j.get("end_time") or j["start_time"],
            "g": j["filament_used"] * math.pi * (f["diameter"] / 2) ** 2 / 1000 * f["density"],
            "hex": kind(f)["hex"] if "id" in f else None,
            "rolls": [{"id": i, "title": title(spools[i]) if i in spools else ""} for i in rolls]})
    return {"prints": result}


def use(s, job, mm):
    """Books a print on a roll, unless the roll was weighed or added after it: then its weight is right already."""
    weighed = json.loads((s.get("extra") or {}).get("weighed") or "null")
    for t in (s["registered"], weighed):
        if t:
            t = datetime.fromisoformat(t.replace("Z", "+00:00"))
            if (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp() > (job.get("end_time") or job["start_time"]):
                return
    spoolman(f"/spool/{s['id']}/use", "PUT", {"use_length": mm})


def move(body):
    uid = text(body, "job", r"[0-9A-Fa-f]{1,16}", "bad_request")
    new = spoolman(f"/spool/{number(body, 'id', 1, 10**9):d}")
    if new.get("archived"):
        raise Fail(409, "archived")
    job = moonraker(f"/server/history/job?uid={uid}")["job"]
    if job["status"] == "in_progress":
        raise Fail(409, "printing")
    before = rolls_of(job, moved())
    if len(before) > 1:  # Moonraker does not say how much came from which roll
        raise Fail(409, "several_rolls")
    if before != [new["id"]]:
        steps = [(new, job["filament_used"])]
        try:
            steps += [(spoolman(f"/spool/{i}"), -job["filament_used"]) for i in before]
        except Fail as e:
            if e.body["error"] != "gone":  # deleted in Spoolman: nothing to give back
                raise
        undo = []
        try:
            for s, mm in steps:
                use(s, job, mm)
                undo.append((s, -mm))
            moonraker("/server/database/item", "POST",
                      {"namespace": "filament_shelf", "key": f"moved.{job['job_id']}", "value": new["id"]})
        except Fail:
            for s, mm in undo:
                use(s, job, mm)
            raise
    return {"id": new["id"], "title": title(new["filament"])}


POSTS = {"/api/move": move, "/api/lookup": lookup, "/api/rolls": new_roll, "/api/kinds": new_kind,
         "/api/load": load, "/api/weigh": weigh, "/api/empty": empty,
         "/api/unload": unload}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def send(self, status, data, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store" if ctype == "application/json" else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' blob: data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def answer(self, fn):
        try:
            status, body = 200, fn()
        except Fail as e:
            status, body = e.status, e.body
        except Exception as e:  # noqa: BLE001 - the page needs an answer, details go to the log
            print("Error:", repr(e), flush=True)
            status, body = 500, {"error": "internal"}
        self.send(status, json.dumps(body).encode())

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in FILES:
            name, ctype = FILES[path]
            data = (STATIC / name).read_bytes()
            if path == "/":  # a new address after every change, so that no cache mixes old scripts with a new page
                for js in ("app.js", "i18n.js"):
                    version = hashlib.sha256((STATIC / js).read_bytes()).hexdigest()[:10]
                    data = data.replace(f'"/{js}"'.encode(), f'"/{js}?v={version}"'.encode())
            self.send(200, data, ctype)
        elif path == "/api/state":
            self.answer(state)
        elif path == "/api/prints":
            self.answer(prints)
        elif path == "/healthz":
            self.send(200, b"ok", "text/plain")
        else:
            self.send(404, b'{"error":"bad_request"}')

    def do_POST(self):
        # JSON only: other websites cannot send that without permission (CSRF protection).
        fn = POSTS.get(self.path)
        size = self.headers.get("Content-Length", "")
        if (not fn or not size.isdigit() or int(size) > 4096
                or self.headers.get("Content-Type", "").split(";")[0] != "application/json"):
            self.close_connection = True
            return self.send(400, b'{"error":"bad_request"}')
        raw = self.rfile.read(int(size))

        def run():
            try:
                body = json.loads(raw)
            except ValueError:
                body = None
            if not isinstance(body, dict):
                raise Fail(400, "bad_request")
            with WRITE:
                return fn(body)
        self.answer(run)

    def log_message(self, *args):
        pass


def make_server(host, port):
    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    make_server(os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8092"))).serve_forever()
