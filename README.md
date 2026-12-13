
# Zemiok Wallpaper Rotation Tool

[Chinese](./docs/README-CN.md)

<details open>
<summary><b>📑 Table of Contents</b></summary>

- [Quick Start](#1-quick-start)
- [File Structure](#2-file-structure)
- [Interface Guide](#3-interface-guide)
- [System Tray](#4-system-tray)
- [Keyboard Shortcuts](#5-keyboard-shortcuts)
- [Configuration (config.json)](#6-configuration-configjson)
- [Two Ways to Start on Boot](#7-two-ways-to-start-on-boot)
- [FAQ](#8-faq)
- [Implementation Notes (for those who want to read the code)](#9-implementation-notes-for-those-who-want-to-read-the-code)
- [License](#10-license)
- [Star History](#11-star-history)

</details>

---

A small Windows desktop wallpaper auto-switcher: **local folder rotation + random/sequential switching + favorites + history + system tray**.
Pure Python implementation using only the standard library (`tkinter` / `ctypes` / `winreg`) — no pywin32, no pystray required.

```
┌──────────────────────────────────────────────────────────────┐
│ Switch Now   Pause Rotation   Previous   Favorite Current │ Rescan   Open Folder │
├──────────────────────────────────────────────────────────────┤
│ Library │ Rotation Settings │ Favorites │ History │ About     │
│                                                              │
│  Source folder list        ┌─ Preview ─┐    Search box + image list │
│  D:\Wallpapers\Landscape (32) │ Thumbnail │    Sunrise.jpg   2.3 MB │
│  D:\Wallpapers\Anime (18)     └──────────┘    Starry.png    1.1 MB │
├──────────────────────────────────────────────────────────────┤
│ Rotating · Next 12:34 · 50 images          Current: Sunrise.jpg │
└──────────────────────────────────────────────────────────────┘
```

---

## 1. Quick Start

### 1. Run directly (from source)

```bat
:: Double-click this file (starts silently in the background, no black window)
启动壁纸工具.vbs

:: Or double-click this one (a console window will appear first, useful for seeing errors)
启动.bat
```

You can also run it from the command line:

```powershell
python main.pyw                                  # open the GUI
python main.pyw --minimized                      # start minimized to the system tray
python main.pyw --next                           # change only one wallpaper, no UI (can be used as a scheduled task)
python main.pyw --install-startup                # install startup via command line
python main.pyw --remove-startup                 # remove startup
python main.pyw --version                        # check version
python selftest.py                               # self-test: check whether each module works
```

Requirements: Windows 10 / 11, Python 3.9 or later (when installing Python, please check **tcl/tk** and **Add Python to PATH**).

### 2. Optional dependency: Pillow

It works without Pillow and can still change wallpapers (supports jpg / jpeg / bmp / png / gif / tif).
With it installed, you also get: **thumbnail previews**, **automatic conversion of WebP / AVIF / HEIC and other formats**, and **automatic display of image dimensions**.
MP4 files can also rotate as video wallpapers. Install [MPV](https://mpv.io/) and add it to `PATH`, or select `mpv.exe` on the About page. Switching fades to black and then fades in the next wallpaper.

```bat
python -m pip install -r requirements.txt
:: or
python -m pip install Pillow
```

### 3. Package into a single exe (optional)

```bat
build_exe.bat
```

The output is at `dist\Zemiok.exe`. If you want the data to travel with the exe (portable green version),
create an empty file named `portable` in the same directory as the exe.

---

## 2. File Structure

```
Zemiok\
├─ main.pyw                 Program entry (.pyw run with pythonw will not show a console)
├─ selftest.py              Self-test script (does not modify the wallpaper, only checks)
├─ 启动壁纸工具.vbs          Silent launch (recommended: double-click this)
├─ 启动.bat                 Launch with console (for troubleshooting)
├─ build_exe.bat            PyInstaller packaging script
├─ requirements.txt         Optional dependency (Pillow)
├─ README.md                This file
└─ zemiok\
   ├─ __init__.py           Version and application name
   ├─ paths.py              Data directory, default "Pictures" folder location
   ├─ config.py             Config / history / favorites JSON read/write
   ├─ imageutil.py          Image/video scanning, thumbnails, BMP conversion (Pillow optional)
   ├─ video.py              MPV video wallpapers and fade transitions
   ├─ winapi.py             SystemParametersInfo wallpaper API, startup on boot,
   │                        balloon notifications, pure ctypes system tray, program icon generation
   ├─ engine.py             Rotation engine (deck drawing, timer, history, pause/resume)
   └─ gui.py                tkinter GUI
```

Data directory (default `%APPDATA%\Zemiok`):

| File | Purpose |
| --- | --- |
| `config.json` | All settings |
| `history.json` | Playback history (default keeps 500 entries) |
| `favorites.json` | Favorites |
| `state.json` | Runtime state such as the last wallpaper used |
| `thumbs\` | Thumbnail cache + BMP converted from non-native formats |
| `logs\zemiok.log` | Runtime log |

> If a `portable` file or a `data` directory exists in the program directory, data will instead be stored in `data\` inside the program directory, enabling portable green operation.

---

## 3. Interface Guide

### Library
- **Add Folder…**: choose a folder containing wallpaper images; you can add multiple, and the tool will rotate among these folders.
- **Include subfolders**: when checked, it scans recursively (useful when images are stored in hierarchies such as `Landscape\2024\`).
- **Use system Pictures folder**: one-click adds `C:\Users\<you>\Pictures`.
- The middle is the image list: supports **search**, double-click or press Enter to **set as wallpaper directly**, right-click to favorite / open location / copy path.
- The right side shows a preview and information for the selected image.

### Rotation Settings
- **Switch interval**: in minutes, allowed range 0.05 (3 seconds) to 1440 (1 day); there are shortcut buttons on the right.
- **Switch order**: `Random` (shuffle the deck; every image is used once before reshuffling) or `By filename order`.
- **Fill mode**: Fill / Fit / Stretch / Span / Center / Tile, corresponding to Windows desktop background settings.
- **Try to avoid repeats**: ensures the wallpaper just changed from does not immediately appear again.
- **Show notification after each switch**: pops up a tray balloon after switching.
- **MP4 video rotation**: videos and images share random/sequential rotation. Videos loop as wallpapers; transitions fade through black. MPV is required.

### Favorites
Favorited images are **prioritized for rotation** (even if they are not in any source folder).
Double-click a card to set it as wallpaper; right-click to unfavorite / open location / copy path.

### History
Records the time, file, trigger method, and fill mode of each switch; you can **reapply** an entry,
**add an entry to favorites**, or clear history.

### About
Toggles for startup on boot, start minimized, auto-start rotation after launch, and shortcuts to data/config/logs.

---

## 4. System Tray

Closing the window (clicking the × in the top-right corner) **does not exit the program**; it hides to the system tray and continues rotating.

System tray icon right-click menu:

```
Open Main Window
Switch Now
Pause/Resume Rotation     ← shows a checkmark when paused
──────────────
Favorite Current Wallpaper
Open Current Wallpaper Folder
──────────────
Exit
```

Double-click the tray icon = open the main window. To fully exit, use “Exit” in the tray menu, or press `Ctrl+Q`.

---

## 5. Keyboard Shortcuts

| Shortcut | Function |
| --- | --- |
| `Ctrl+N` | Switch now |
| `Ctrl+B` | Go back to the previous wallpaper (replay from history) |
| `Space` | Pause / resume rotation |
| `F5` | Rescan folders |
| `Ctrl+Q` | Exit the program |
| `Delete` | Remove the selected source folder on the Library page |

Also: **when a full-screen program is detected (game, full-screen video), rotation is automatically paused**, and it resumes automatically after exiting full-screen.

---

## 6. Configuration (config.json)

```jsonc
{
  "folders": ["D:\\Wallpapers\\Landscape", "C:\\Users\\me\\Pictures"],  // source folders
  "recursive": false,            // whether to include subfolders
  "interval_minutes": 30,        // switch interval (minutes)
  "mode": "random",              // random=random, sequential=by filename order
  "style": "fill",               // fill/fit/stretch/span/center/tile
  "mpv_path": "",                // MPV executable; empty searches PATH automatically
  "autostart": false,            // whether startup on boot is enabled
  "start_minimized": false,      // start minimized to tray directly
  "auto_start_rotation": true,   // automatically start rotation after launch
  "avoid_repeat": true,          // try to avoid repeats
  "shuffle_round": true,         // reshuffle the starting point each round in sequential mode
  "history_limit": 500,          // number of history entries to keep
  "notify": false,               // show a notification after each switch
  "window_geometry": "1040x680+120+80",
  "last_folder": "D:\\Wallpapers"
}
```

After editing and saving, press `F5`, or click “Open Config File” on the About page and restart the program for changes to take effect.

---

## 7. Two Ways to Start on Boot

1. **Check it in the UI**: `About` → `Start automatically on boot (write to current user startup item)`.
2. **Command line**: `python main.pyw --install-startup`.

Both write a string value named `Zemiok.Wallpaper` to the registry key
`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, with the content
`"<pythonw.exe or Zemiok.exe>" "<main.pyw>" --minimized`.
To cancel startup, simply uncheck the box, or run `python main.pyw --remove-startup`.

---

## 8. FAQ

**Q: After switching, the desktop does not change?**
1. First check whether a red/⚠ message appears in the status bar at the bottom of the window;
2. Open `%APPDATA%\Zemiok\logs\zemiok.log` to see the specific error;
3. Some “dynamic wallpaper” software (Wallpaper Engine, etc.) takes over the desktop; close them first;
4. If a third-party desktop/wallpaper beautification tool is installed, `SystemParametersInfo` may be intercepted.

**Q: The image list is empty?**
This means no images or videos were recognized in the source folders. Check: whether the folder paths are correct, whether “Include subfolders” is checked,
and whether the extensions are in the supported range (jpg/jpeg/bmp/png/gif/tif/webp/avif/heic/mp4…).

**Q: Preview shows “No preview”?**
Pillow is not installed. Run `python -m pip install Pillow` and restart the program.

**Q: I want to view WebP / HEIC wallpapers?**
Pillow is required (HEIC also requires the HEIF Image Extensions installed in the system). The program will automatically convert them to BMP cache before setting them.

**Q: MP4 videos do not play?**
Install MPV, then choose `mpv.exe` on the About page or add MPV to `PATH`. MP4 files loop behind the desktop icons.

**Q: How do I temporarily stop it from switching?**
Press `Space` or click “Pause Rotation” in the toolbar, or pause from the tray menu.

**Q: I want to exit completely?**
Tray icon right-click → Exit, or press `Ctrl+Q` in the window. Closing the window directly only hides it.

---

## 9. Implementation Notes (for those who want to read the code)

- **Setting the wallpaper**: `user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, path, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)`;
  at the same time, write the selected fill mode to `WallpaperStyle` / `TileWallpaper` under `HKCU\Control Panel\Desktop`.
  First try the original image; only if that fails, convert it to a 24-bit BMP and retry (BMP is the only format guaranteed to be supported).
- **System tray**: uses only ctypes to call `Shell_NotifyIconW`, creating an
  `HWND_MESSAGE` hidden window in a background thread and running a `GetMessage` loop; menu commands are delivered through callbacks into
  `queue.Queue`, and the tkinter main thread retrieves and executes them every 200 ms, avoiding cross-thread widget operations.
- **Program icon**: no binary resources are bundled. On first run, pure Python (`zlib` + `struct`)
  draws a 64×64 RGBA image and encodes it as a PNG-in-ICO, then writes it to the data directory for use.
- **Rotation engine**: uses a “deck” model to implement both random and sequential modes —
  when the deck is empty, it reshuffles; in random mode, it guarantees no repeats within one round; `threading.Condition`
  checks once per second whether it is time, and pause/interval changes take effect immediately.
- **Video wallpaper**: MPV plays MP4 files in the Windows desktop wallpaper layer. A translucent black overlay fades out and back in during switches without covering desktop icons.

---

## 10. License
MIT

## 11. Star History
## Star History

<a href="https://www.star-history.com/?repos=Zhischooler%2FZemiok&type=date&legend=bottom-right">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=Zhischooler/Zemiok&type=date&theme=dark&legend=bottom-right" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=Zhischooler/Zemiok&type=date&legend=bottom-right" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=Zhischooler/Zemiok&type=date&legend=bottom-right" />
 </picture>
</a>