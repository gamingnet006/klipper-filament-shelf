"""Checks the server against a real Spoolman (Docker) and a simulated printer.

python3 test_server.py          run all checks
python3 test_server.py --demo   keep a demo with sample rolls open: http://127.0.0.1:8092
"""
import json
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "app")
import server  # noqa: E402

NAME, SP, MR, WEB = "filament-shelf-test", 17912, 17125, 8092
printer = {"spool": None, "state": "standby", "jobs": [], "linked": True, "used": 0, "moved": {}}


class FakePrinter(BaseHTTPRequestHandler):
    def reply(self, status, result):
        data = json.dumps({"result": result}).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if "/spoolman/" in self.path:
            self.reply(200 if printer["linked"] else 404, {"spool_id": printer["spool"]})
        elif "print_stats" in self.path:
            self.reply(200, {"status": {"print_stats": {"state": printer["state"], "filament_used": printer["used"]}}})
        elif "/database/" in self.path:
            self.reply(printer.get("db", 200 if printer["moved"] else 404), {"value": {"moved": printer["moved"]}})
        elif "/history/job" in self.path:
            job = next((j for j in printer["jobs"] if j["job_id"] == self.path.split("uid=")[1]), None)
            self.reply(200 if job else 404, {"job": job})
        else:
            self.reply(200, {"jobs": printer["jobs"]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "/database/" in self.path:
            if "db" in printer:
                return self.reply(printer["db"], None)
            printer["moved"][body["key"].removeprefix("moved.")] = body["value"]
            return self.reply(200, body)
        if "spool_id" in body and not isinstance(body["spool_id"], int):
            return self.reply(400, None)  # like the real Moonraker: null is rejected, leaving it out unloads
        printer["spool"] = body.get("spool_id")
        self.reply(200, {"spool_id": printer["spool"]})

    def log_message(self, *args):
        pass


def do_print(mm, status="completed", name="Box_PLA.gcode"):
    """Reports usage to Spoolman the way Moonraker does."""
    server.call(server.SPOOLMAN, f"/api/v1/spool/{printer['spool']}/use", "PUT", {"use_length": mm})
    printer["jobs"].insert(0, {
        "job_id": f"{len(printer['jobs']) + 1:06X}", "filename": name, "status": status, "filament_used": mm,
        "start_time": time.time() - 60, "end_time": time.time() + 2,  # Spoolman keeps whole seconds
        "auxiliary_data": [{"name": "spool_ids", "value": [printer["spool"]]}]})


def api(path, body=None, ctype="application/json"):
    req = urllib.request.Request(f"http://127.0.0.1:{WEB}/api/{path}", headers={"Content-Type": ctype},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def grams(roll):
    return next((r["g"] for k in api("state")[1]["kinds"] for r in k["rolls"] if r["id"] == roll), None)


def kind(material, color, code=None, g=1000, tare=153, hexa="#1c1f22"):
    b = {"material": material, "color": color, "vendor": "Elegoo", "hex": hexa, "weight": 1000, "tare": tare, "grams": g}
    return {**b, "code": code} if code else b


def start():
    server.SPOOLMAN, server.MOONRAKER = f"http://127.0.0.1:{SP}", f"http://127.0.0.1:{MR}"
    subprocess.run(["docker", "rm", "-f", NAME], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--rm", "--name", NAME, "-p", f"127.0.0.1:{SP}:8000",
                    "ghcr.io/donkie/spoolman:0.27.1"], check=True, capture_output=True)
    for _ in range(60):
        try:
            server.call(server.SPOOLMAN, "/api/v1/health")
            break
        except OSError:
            time.sleep(1)
    else:
        raise SystemExit("Spoolman does not start")
    for s in (ThreadingHTTPServer(("127.0.0.1", MR), FakePrinter), server.make_server("127.0.0.1", WEB)):
        threading.Thread(target=s.serve_forever, daemon=True).start()


def seed():
    return [api("kinds", k)[1]["id"] for k in (
        kind("PLA", "Black", "X000TESTB1"), kind("PLA", "White", "X000TESTW1", hexa="#fbfbf8"),
        kind("PETG", "Black", "X000TESTP1", tare=119), kind("PLA", "Grey", g=130, hexa="#5e666c"))]


def check():
    # Scripts get a new address after every change, otherwise browsers mix old and new files
    web = f"http://127.0.0.1:{WEB}"
    page = urllib.request.urlopen(web).read().decode()
    links = re.findall(r'"(/(?:app|i18n)\.js\?v=\w{10})"', page)
    assert len(links) == 2, links
    for link in links:
        assert urllib.request.urlopen(web + link).read() == (server.STATIC / link[1:].split("?")[0]).read_bytes()

    assert api("state")[1]["kinds"] == []
    black, white, petg, grey = seed()

    # Barcode: known, unknown, nonsense
    assert api("lookup", {"code": "X000TESTW1"})[1]["kind"]["title"] == "PLA White"
    assert api("lookup", {"code": "4006381333931"})[1]["kind"] is None
    assert api("lookup", {"code": "a,b,c,d"})[0] == 400
    assert api("kinds", kind("PLA", "Red", "X000TESTW1"))[0] == 409

    # More rolls of the same filament, once by filament and once with another shop's code
    kid = api("lookup", {"code": "X000TESTB1"})[1]["kind"]["id"]
    second = api("rolls", {"kind": kid})[1]["id"]
    third = api("kinds", kind("PLA", "black", "4006381333931"))[1]["id"]
    s = api("state")[1]
    assert [r["id"] for k in s["kinds"] if k["id"] == kid for r in k["rolls"]] == [black, second, third]
    assert api("lookup", {"code": "4006381333931"})[1]["kind"]["id"] == kid
    assert api("lookup", {"code": "X000TESTB1"})[1]["kind"]["id"] == kid

    # Load and print: only the loaded roll gets lighter. OrcaSlicer says 5692.62 mm are 17.12 g.
    assert api("load", {"id": second})[0] == 200 and printer["spool"] == second
    do_print(5692.62)
    assert abs(grams(second) - (1000 - 17.12)) < 0.05, grams(second)
    assert grams(black) == 1000
    assert abs(api("state")[1]["printer"]["last_g"] - 17.12) < 0.05

    # While printing, change rolls only after confirmation
    printer["state"] = "printing"
    code, body = api("load", {"id": white})
    assert code == 409 and body["error"] == "printing" and printer["spool"] == second
    assert api("empty", {"id": second})[0] == 409 and grams(second) is not None
    assert api("load", {"id": white, "sure": True})[0] == 200 and printer["spool"] == white
    printer["state"] = "standby"

    # Roll forgotten before the print: choose whether the part already printed counts too
    printer.update(spool=None, state="printing", used=5692.62)
    code, body = api("load", {"id": black})
    assert code == 409 and body["error"] == "printing_uncounted" and printer["spool"] is None
    assert api("load", {"id": black, "sure": True})[0] == 200 and grams(black) == 1000
    assert api("load", {"id": white, "sure": True, "from_start": True})[0] == 200 and grams(white) == 1000  # was counted on black
    printer["spool"] = None
    for _ in range(2):  # tapping twice subtracts once
        assert api("load", {"id": black, "sure": True, "from_start": True})[0] == 200 and printer["spool"] == black
        assert abs(grams(black) - (1000 - 17.12)) < 0.05, grams(black)
    printer.update(spool=white, state="standby", used=0)

    # Take the roll out: it stays on the shelf, and while printing only after confirmation
    assert api("unload", {"id": black})[0] == 200 and printer["spool"] == white  # not the loaded one: nothing happens
    printer["state"] = "printing"
    assert api("unload", {"id": white})[1]["error"] == "printing" and printer["spool"] == white
    assert api("unload", {"id": white, "sure": True})[0] == 200 and printer["spool"] is None and grams(white) == 1000
    printer.update(spool=white, state="standby")
    printer["linked"] = False
    assert api("unload", {"id": white})[1]["error"] == "printer_unlinked"
    printer["linked"] = True

    # Weigh, even above the nominal weight; usage keeps counting afterwards
    assert api("weigh", {"id": grey, "gross": 253})[0] == 200 and grams(grey) == 100
    assert api("weigh", {"id": white, "gross": 1173})[0] == 200 and grams(white) == 1020
    do_print(5692.62)
    assert abs(grams(white) - 1002.88) < 0.05
    assert api("weigh", {"id": grey, "gross": 100})[0] == 400 and grams(grey) == 100
    assert api("weigh", {"id": petg, "gross": 619})[0] == 200 and grams(petg) == 500

    # Printed with the wrong roll: the grams move, once, and can move back
    printer["spool"] = second
    a, b = grams(second), grams(black)
    do_print(5692.62, "cancelled")
    job = api("prints")[1]["prints"][0]
    assert job["status"] == "cancelled" and abs(job["g"] - 17.12) < 0.05 and [r["id"] for r in job["rolls"]] == [second]
    for _ in range(2):
        assert api("move", {"job": job["job"], "id": black})[0] == 200
        assert abs(grams(second) - a) < 0.01 and abs(grams(black) - (b - 17.12)) < 0.05
    assert [r["id"] for r in api("prints")[1]["prints"][0]["rolls"]] == [black]
    printer["db"] = 500  # the note cannot be read or saved: no weight changes
    assert api("move", {"job": job["job"], "id": second})[0] == server.UPSTREAM and abs(grams(second) - a) < 0.01
    del printer["db"]
    real, server.moved = server.moved, lambda: {job["job"]: black}
    printer["db"] = 500
    assert api("move", {"job": job["job"], "id": second})[0] == server.UPSTREAM
    assert abs(grams(second) - a) < 0.01 and abs(grams(black) - (b - 17.12)) < 0.05
    del printer["db"]
    server.moved = real
    assert api("move", {"job": job["job"], "id": second})[0] == 200
    assert abs(grams(second) - (a - 17.12)) < 0.05 and abs(grams(black) - b) < 0.01

    # A roll weighed after the print keeps its weight; running prints and prints with two rolls stay as they are
    assert api("weigh", {"id": black, "gross": 553})[0] == 200
    printer["jobs"][0]["end_time"] = time.time() - 1
    assert api("move", {"job": job["job"], "id": black})[0] == 200 and grams(black) == 400
    printer["jobs"][0]["auxiliary_data"][0]["value"] = [second, grey]
    printer["moved"].clear()
    assert api("move", {"job": job["job"], "id": black})[1]["error"] == "several_rolls"
    printer["jobs"][0].update(status="in_progress", end_time=None)
    assert api("move", {"job": job["job"], "id": black})[1]["error"] == "printing" and grams(black) == 400
    assert api("prints")[1]["prints"][0]["status"] == "in_progress"
    assert api("move", {"job": "../x", "id": black})[0] == 400
    printer["jobs"].pop(0)
    printer["spool"] = white

    # Empty: gone from the list and the printer, cannot be loaded again
    assert api("empty", {"id": white})[0] == 200
    assert grams(white) is None and printer["spool"] is None
    assert api("load", {"id": white})[0] == 409

    # Bad input and foreign forms
    for bad in ({"grams": 0}, {"grams": "5"}, {"grams": 2000}, {"material": "Wood"}, {"color": " "}, {"hex": "red"}):
        assert api("kinds", {**kind("PLA", "Test"), **bad})[0] == 400, bad
    assert api("weigh", {"id": grey, "gross": 253}, ctype="text/plain")[0] == 400
    assert api("load", {"id": 9999})[0] == 404
    assert api("load", [1])[0] == 400

    # Printer not linked: the shelf stays visible, loading says why
    printer["linked"] = False
    s = api("state")[1]
    assert s["kinds"] and not s["printer"]["ok"] and s["printer"]["error"] == "printer_unlinked"
    assert api("load", {"id": black})[0] == server.UPSTREAM
    printer["linked"] = True

    # Spoolman gone: a clear error instead of wrong numbers
    subprocess.run(["docker", "stop", "-t", "2", NAME], capture_output=True)
    code, body = api("state")
    assert code == server.UPSTREAM and body["error"] == "spoolman_down" and "kinds" not in body
    print("All checks passed")


if __name__ == "__main__":
    try:
        start()
        if "--demo" in sys.argv:
            ids = seed()
            api("load", {"id": ids[0]})
            do_print(5692.62)
            do_print(900, "cancelled", "EN3Pro_0.4_Kuechenrollenhalter_Schrauben_Elegoo PLA _0.2_4h29m.gcode")
            do_print(12529.1, name="Paper_towel_holder.gcode")
            print("Ready: http://127.0.0.1:8092", flush=True)
            threading.Event().wait()
        check()
    finally:
        subprocess.run(["docker", "rm", "-f", NAME], capture_output=True)
