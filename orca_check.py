#!/usr/bin/env python3
"""OrcaSlicer post-processing script: stops an upload if the loaded roll does not fit the print.

    /usr/bin/python3 "/path/to/orca_check.py" http://<server>:8092 [de]

OrcaSlicer appends the G-code path. Exit code 1 cancels the upload and shows the message.
If Filament Shelf or the printer cannot be reached, the upload goes ahead.
"""
import json
import os
import sys
import urllib.request

TEXT = {
    "en": {"none": "No roll is loaded. Load it in Filament Shelf, then upload again.",
           "type": "Roll {id} is {title}, but the print is sliced for {type}.",
           "less": "Roll {id}, {title}: {g:.0f} g left, but the print needs {need:.0f} g."},
    "de": {"none": "Es ist keine Rolle eingelegt. Leg sie im Filament-Lager ein und lade dann neu hoch.",
           "type": "Rolle {id} ist {title}, der Druck ist aber für {type} eingestellt.",
           "less": "Rolle {id}, {title}: nur noch {g:.0f} g, der Druck braucht {need:.0f} g."}}


def read_gcode(path):
    need, kind = 0.0, ""
    with open(path, "rb") as f:
        for line in f:
            if line.startswith(b"; total filament used [g] ="):
                need = float(line.split(b"=")[1])
            elif line.startswith(b"; filament_type ="):
                kind = line.split(b"=")[1].decode().split(";")[0].strip()
    return need, kind


def problem(state, need, kind, text):
    """The message to show, or None if the print can go ahead."""
    if not state["printer"]["ok"]:
        return None
    # ponytail: a print still running on this roll is only subtracted as far as it got
    for k in state["kinds"]:
        for r in k["rolls"]:
            if r["id"] == state["printer"]["active"]:
                info = {"id": r["id"], "title": k["title"], "g": r["g"], "need": need, "type": kind}
                if kind and k["title"].split()[0].upper() != kind.upper():
                    return text["type"].format(**info)
                return text["less"].format(**info) if r["g"] < need else None
    return text["none"]


def main():
    url, path = sys.argv[1], sys.argv[-1]
    if os.environ.get("SLIC3R_PP_HOST") == "File":
        return 0  # saved to disk, not sent to the printer
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/state", timeout=5) as r:
            state = json.load(r)
        message = problem(state, *read_gcode(path), TEXT["de" if "de" in sys.argv[2:-1] else "en"])
    except (OSError, ValueError, KeyError, IndexError) as e:
        print("Filament check skipped:", e)
        return 0
    if message:
        sys.stderr.reconfigure(encoding="utf-8")
        print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
