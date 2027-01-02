# Filament Shelf for Klipper

A small phone page that shows which filament rolls you own and how many grams are left on each.
Scan the barcode on the box to add a roll, tap a roll to load it, and Klipper subtracts what you print.

<img src="docs/screenshot.jpg" width="300" alt="The page on a phone: the loaded roll with its remaining weight on top, all rolls below">

The page is in English, or in German if your browser is set to German.

## How it works

| Part | Job |
|---|---|
| [Spoolman](https://github.com/Donkie/Spoolman) | Stores filaments, rolls and weights |
| [Moonraker](https://moonraker.readthedocs.io/) (part of your Klipper setup) | Reports used filament to Spoolman while printing |
| Filament Shelf (this project) | The phone page. Talks to both, keeps no data of its own |

Klipper does not weigh anything. It counts the millimeters of filament it pushes, and Spoolman converts them to grams.

## Status

This is a young hobby project. The automated checks run against a real Spoolman and a simulated printer.
It has not been proven over many real prints yet, so weigh a roll now and then and compare.

## What you need

- A printer running Klipper with Moonraker (Mainsail or Fluidd are fine)
- A computer that is always on and has Docker with Docker Compose, such as a home server or a Raspberry Pi 4 or 5
- Both on the same local network, ideally with fixed IP addresses set in your router
- A scale, if you want to add rolls that are already in use

The page loads one roll at a time, so it fits printers with a single extruder.

## 1. Start it

```bash
git clone https://github.com/gamingnet006/klipper-filament-shelf.git
cd klipper-filament-shelf
cp .env.example .env
```

Open `.env` and set `MOONRAKER_URL` to the address of your printer, for example `http://192.0.2.10:7125`. Then:

```bash
docker compose up -d
```

Open `http://<server-ip>:8092` on your phone. It will say that the printer is not connected. That is step 2.

## 2. Connect your 3D printer

Do this while nothing is printing.

1. Open Mainsail or Fluidd and go to the configuration files.
2. Download a copy of `moonraker.conf` as a backup.
3. Open `moonraker.conf`, add this at the end and use the IP address of the computer that runs Docker:

   ```ini
   [spoolman]
   server: http://<server-ip>:7912
   sync_rate: 5
   ```

4. Save and restart **Moonraker** from the power or services menu.
5. Reload the page on your phone. It should now say "No roll loaded".

**The printer still cannot be reached or rejects the request?** Moonraker only accepts devices it trusts. Check that the
`[authorization]` section in `moonraker.conf` lists your local network under `trusted_clients`, for example `192.168.1.0/24`.

**To undo it,** put your backup of `moonraker.conf` back and restart Moonraker.

## 3. Use it

- **Add a new roll:** tap "Scan barcode" and scan the box. The first time, you enter material, color and weight once.
  After that the barcode is recognized. The page shows a number: write it on the spool with a marker.
- **Add a roll without a barcode or one already in use:** tap "Scan barcode", then "Roll without barcode". Weigh the roll
  with its spool and enter the weight.
- **Change the roll:** tap the roll in the list, then "Load". While printing, the page asks first. If you forgot to load a roll before the print, it offers to subtract the part already printed too.
- **Take the roll out:** tap "Unload" below the loaded roll. It stays on the shelf, and no roll counts as loaded.
- **Printed with the wrong roll:** "Print history" lists the latest 100 prints, finished and cancelled. Tap one and choose the right roll, the grams move over. A roll you weighed after that print keeps its weight. If the roll was changed during the print, weigh both rolls instead.
- **Correct a weight:** tap the roll, then "Weigh".
- **Roll is empty:** tap the roll, "Weigh", then "Roll is empty". It is archived in Spoolman, not deleted.

Always load the roll that is really in the printer. Otherwise the usage is taken from the wrong one.

**NFC tip:** write the address of the page to one NFC tag on your printer. Hold your phone to it and the page opens.
On metal, use a tag made for metal surfaces.

### Optional: let OrcaSlicer warn you

`orca_check.py` stops an upload from OrcaSlicer if no roll is loaded, the material is different or there is not enough filament left.
It needs Python 3 on the computer that runs OrcaSlicer.
In OrcaSlicer, open the process settings, then "Others" > "Post-processing scripts", enter this line with your own path and address, and save the preset:

```
/usr/bin/python3 "/path/to/orca_check.py" http://<server>:8092
```

Add `de` at the end for German messages. Repeat this for every process preset you use.
Files you only save to disk are not checked, and if the server or printer is off, the upload goes ahead.

## Live scanner and HTTPS

Browsers only allow the live camera on HTTPS pages. Over plain `http://` the page asks for a photo of the barcode instead.
Behind a reverse proxy with HTTPS, the live scanner turns on by itself.

## Security

- **There is no login.** Everyone on your local network can open the page and change your rolls.
- To reach it from the internet, put a login in front of port `8092` first, for example a reverse proxy with authentication.
- **Never expose Spoolman (port `7912`) or Moonraker to the internet.**

## Good to know

- The form suggests an Elegoo spool: 153 g empty for PLA, 119 g for PETG. Other brands differ. Change the defaults at the
  top of `app/static/app.js`.
- Labels starting with `X00` are usually Amazon warehouse labels. Another shop may use another code for the same filament.
  Enter the same material, color, manufacturer and weight, and the new code is added to the filament you already have.
- Grams use one typical density per material, see the top of `app/server.py`.

## Update, stop, remove

```bash
git pull && docker compose up -d && docker compose restart shelf
```

```bash
docker compose down
```

Your rolls stay in a Docker volume. `docker compose down -v` deletes them for good.

## Run the checks

Needs Docker and Python 3.

```bash
python3 test_server.py
```

```bash
python3 test_orca_check.py
```

```bash
python3 test_server.py --demo
```

The last command keeps a demo with sample rolls open at http://127.0.0.1:8092.

## License

[MIT](LICENSE). Barcodes are read with [zxing-wasm](https://github.com/Sec-ant/zxing-wasm) (MIT), included in `app/static`.
