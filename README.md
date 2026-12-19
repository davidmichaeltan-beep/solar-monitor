# Solar camera: see your SMA Sunny Island from your phone, anywhere

A Raspberry Pi with a camera photographs the **Sunny Remote Control (SRC-20)** screen every minute, reads the numbers, and sends them to this GitHub repository every 5 minutes. A dashboard page shows them on your phone from anywhere in the world.

```
SRC-20 screen ──photo──> Raspberry Pi ──every 5 min──> GitHub (data branch)
                                                          │
                     your phone <── GitHub Pages dashboard ┘
```

**What you see on your phone:** battery charge (%), charging or discharging (kW), load, generator, today's totals, 24-hour and 7-day charts, and the latest photo of the screen so you can always check the numbers yourself.

**What it costs:** nothing beyond the parts. GitHub Pages is free for public repositories.

> **Privacy:** the repository must be public for free GitHub Pages, so anyone who finds the link can see your battery numbers and the photo of the screen. The photo is cropped to the screen only. Don't put anything personal in the repository name.

---

## What's in this folder

| Path | What it is |
|---|---|
| `docs/index.html` | The phone dashboard (served by GitHub Pages) |
| `pi/solarcam.py` | The program that runs on the Pi |
| `pi/lcdreader.py` | Reads the dot-matrix numbers from the photo |
| `pi/setup.html` | Setup page for lining up the camera (served by the Pi) |
| `pi/install.sh` | One-step installer for the Pi |

---

## Step 1. Put Raspberry Pi OS on the micro SD card (10 minutes)

1. On your computer, download and install **Raspberry Pi Imager** from <https://www.raspberrypi.com/software/>.
2. Put the micro SD card in your computer (use an adapter if needed) and open Imager.
3. **Device:** choose your Pi (**Raspberry Pi Zero 2 W** or **Raspberry Pi 5**).
4. **Operating system:** choose **Raspberry Pi OS (other) → Raspberry Pi OS Lite (64-bit)**. Lite has no desktop, which is what you want.
5. **Storage:** choose the SD card. Double-check it is the card, not another drive: it will be wiped.
6. **Customisation** (this is the important part):
   - **Hostname:** `solarcam`
   - **Localisation:** time zone **Australia/Brisbane**, keyboard **us**. Wi-Fi country **AU**.
   - **User:** pick a user name (e.g. `pi`) and a password. Write them down.
   - **Wi-Fi:** your home network name and password. A Pi Zero 2 W only uses **2.4 GHz** Wi-Fi, so pick the 2.4 GHz network if your router shows two.
   - **Remote access:** turn on **SSH**, with password authentication.
   - **Raspberry Pi Connect** (optional, recommended): turn it on and sign in. It lets you reach the Pi's command line from Japan through a web browser if something needs fixing.
7. Write the card. When Imager says it's finished, take the card out.

## Step 2. Put this code on GitHub (10 minutes)

1. Sign in at <https://github.com>. Click **+ → New repository**.
   Name it `solar-monitor`, choose **Public**, tick nothing else, and click **Create repository**.
2. On the new, empty repository page, click **uploading an existing file**.
   Unzip `solar-monitor.zip` on your computer, open the `solar-monitor` folder, select everything inside it (`README.md`, `docs`, `pi`) and drag it onto the page. Click **Commit changes**.
3. Turn on the dashboard: **Settings → Pages**. Under *Build and deployment* choose **Deploy from a branch**, branch **main**, folder **/docs**, then **Save**.
   After a minute or two your dashboard is at `https://YOUR-GITHUB-NAME.github.io/solar-monitor/`. Until the Pi is running it says it is waiting for the first update (add `?demo` to the address to see it with made-up numbers).
4. Make a token so the Pi can upload: click your profile picture → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
   - **Name:** `solarcam`
   - **Expiration:** pick a date after you're back from Japan (e.g. 90 days)
   - **Repository access:** **Only select repositories → solar-monitor**
   - **Permissions → Repository permissions → Contents: Read and write** (leave everything else)
   - Click **Generate token** and copy it. You'll paste it into the Pi in step 4. Keep it private: don't email it or paste it into chats.

## Step 3. Assemble and start the Pi

1. With the Pi **unplugged**, connect the camera ribbon cable: lift the connector's clip, slide the cable fully in (on a Pi Zero the metal contacts face the circuit board; on a Pi 5 follow the camera's leaflet), and push the clip closed. Do the same at the camera end.
2. Put in the SD card, plug in the power. The first start takes 2-5 minutes.
3. On your computer, open a terminal (Windows: **PowerShell**; Mac: **Terminal**) and type, using your user name from step 1:

   ```
   ssh pi@solarcam.local
   ```

   Type `yes` if it asks about a fingerprint, then your password (nothing shows while typing).
   If `solarcam.local` isn't found, find the Pi's address in your router's device list and use `ssh pi@192.168.x.x` instead.

## Step 4. Install the program (10 minutes)

In the same terminal window (now connected to the Pi), type these three lines, replacing `YOUR-GITHUB-NAME`:

```
sudo apt install -y git
git clone https://github.com/YOUR-GITHUB-NAME/solar-monitor.git
bash solar-monitor/pi/install.sh
```

The installer installs what it needs, checks the camera, asks you to confirm your GitHub name and repository, and asks for the token (paste it and press Enter; nothing shows). It then tests the upload and starts the program, which also starts automatically after power cuts.

## Step 5. Line up the camera and mark the screen

1. On your phone or computer, at home on the same Wi-Fi, open **http://solarcam.local:8080**
   (on Android, if `.local` doesn't work, use the Pi's address, e.g. `http://192.168.1.50:8080`).
2. Turn on the light and press **Take photo**. Adjust the camera until the whole screen is sharp, fills most of the photo, and has no glare. Mount the camera 10-20 cm away, square-on.
   If it's blurry, choose **Manual** focus and slide until the text is crisp (about 7 at 15 cm, 10 at 10 cm).
3. Drag across the photo to draw a box **just inside the screen's edges**: all four lines of text inside, the grey frame outside.
4. Press **Test reading**. Check the numbers match the screen. If any say *not read*, press **Auto-adjust & test** or move the box slightly.
5. Press **Save**. Within a minute or two the dashboard on your phone shows real numbers.

## Step 6. Put the dashboard on your phone

Open `https://YOUR-GITHUB-NAME.github.io/solar-monitor/` on your phone.

- **iPhone (Safari):** Share button → **Add to Home Screen**.
- **Android (Chrome):** ⋮ menu → **Add to Home screen**.

It refreshes every minute while open. A coloured dot shows how fresh the data is (green: fine; amber: no update for 15+ minutes; red: 3+ hours, e.g. power or internet off at home). Times are always shown in Brisbane time, even when you're in Japan.

---

## Before you leave: checklist

- [ ] The dashboard shows real numbers, updated in the last 10 minutes, on **mobile data** (turn Wi-Fi off on your phone to test).
- [ ] The photo on the dashboard is sharp and readable **at night** with the light on.
- [ ] Unplug the Pi for 30 seconds and plug it back in: the dashboard updates again within about 10 minutes.
- [ ] The camera mount is solid (a bump while you're away means only the photo is useful).
- [ ] The token expiry date is after you're home.
- [ ] Optional: you can reach the Pi at <https://connect.raspberrypi.com> (Raspberry Pi Connect).

## Good to know

- **The numbers are read by the Pi, not typed by anyone.** If the screen shows something else (a menu, or a message), the dashboard says it couldn't read the photo, and the photo is still there to read yourself.
- **Battery sign:** the dashboard treats a negative battery number on the screen as *discharging*. If it shows *charging* when the battery is clearly discharging, change `"battery_negative_means"` to `"charging"` in `~/solar-monitor/pi/config.json` and run `sudo systemctl restart solarcam`.
- **How fresh:** the Pi sends every 5 minutes, and GitHub can take up to about 5 more minutes to show the newest copy. Expect numbers 1-10 minutes old.
- **Internet use at home:** about 15-20 MB a day. To halve it, set `"publish_every_s": 600` in `config.json`.
- **History on the Pi:** every reading is also saved on the Pi in `~/solarcam-data/readings-YYYY-MM.csv` (opens in Excel).

## Useful commands (on the Pi)

| What | Command |
|---|---|
| See what it's doing right now | `journalctl -u solarcam -f` (Ctrl+C to stop) |
| Restart it | `sudo systemctl restart solarcam` |
| Take one reading and send it now | `sudo systemctl stop solarcam && python3 ~/solar-monitor/pi/solarcam.py --once && sudo systemctl start solarcam` |
| Paste a new token | `bash ~/solar-monitor/pi/install.sh` |
| Update the program after changing it on GitHub | `cd ~/solar-monitor && git pull && sudo systemctl restart solarcam` |
| Check the camera | `rpicam-hello --list-cameras` |

## Troubleshooting

| Problem | Likely fix |
|---|---|
| Dashboard says "Waiting for the first update" | Run the installer again and watch for errors at step 4/5. Check the Pages URL matches your repository name. |
| Dashboard amber/red dot | The Pi is off, or the internet at home is down. If you set up Raspberry Pi Connect, check whether the Pi shows as online. |
| "Could not take a photo" | Reseat the camera cable with the Pi unplugged. On a Pi Zero, use the narrow Zero camera cable. |
| Numbers missing but the photo is fine | Redo step 5: retake the photo, redraw the box, use Auto-adjust. Reduce glare by angling the light. |
| Upload fails ("Authentication failed", 403) | The token expired or lacks *Contents: Read and write* for this repository. Make a new one and rerun the installer. |
| `ssh: Could not resolve hostname solarcam.local` | Use the Pi's IP address from your router's device list. |
