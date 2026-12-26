# Shadow Moses

**English** · [Русский](README.ru.md)

A console-like launcher for a home-made mini PS2 that plugs into a PC over USB:
put a disc in the tray, and the matching game starts from an SSD in an emulator, full screen.

## How it works

- Every burned disc is a "key". It holds only a **volume label** (for example `MGS2`) and a README file;
  the games themselves live on the SSD.
- The program sits in the system tray, notices when a disc is inserted, reads its label and looks the
  game up in `System\library.json`.
- PS2 games run in **PCSX2**, PS1 games in **DuckStation**, PC games through a shortcut, an exe or a
  `steam://` link.
- Insert a disc of another game: the current game closes and the new one starts.
- Insert the second disc of the same game (Metal Gear Solid): the disc is swapped inside the running
  game, without a restart.
- Take the disc out: the game keeps running (it runs from the SSD).
- **Console menu over a game:** hold **SELECT + START** for 1.5 seconds (or press RESET): the game pauses and the menu opens (with no game running, the main menu opens); quit it with "Exit game" there, or "Close game" in the tray menu.
- **Screenshots:** hold **SELECT + R1** for 2 seconds in a game: the screen is saved as PNG to
  `Снимки\<game>` on the SSD, the gamepad buzzes briefly. "Statistics → Screenshots" shows a grid of
  previews: ✕ opens one full screen (←/→ to flip), □ opens its folder in Explorer, △ deletes it (with a
  confirmation). Fullscreen DirectX games that bypass the desktop are captured through `PrintWindow`.
- **Psycho Mantis trick (PS1 games):** hold **SELECT + L1 + R1** for 2 seconds and the gamepad "moves"
  to controller port 2: port 1 becomes empty, as if you had replugged the controller on a real console.
  The emulator restarts and the game continues from the very same moment a few seconds later. Do it
  again to move the gamepad back. With two gamepads, the players trade places. The same command is in
  the tray menu.
- **Controller sockets like on a real console:** the left socket on the case is player 1 and the right
  one is player 2, whatever order the gamepads were plugged in. Windows gives XInput slots in plug-in
  order, so the program asks the Xbox 360 driver (XUSB) which player LED each gamepad has and where it
  sits in the USB tree. A socket is stored as a path inside the case's hub (`USB(1)#USB(4)`), which
  does not change whichever PC port the hub is plugged into. Set it up once after assembling the case:
  «Настроить гнёзда геймпадов.cmd» asks you to press a button on the left gamepad, then on the right
  one, and saves `System\pad_sockets.json`. Without that file the order is the usual one.
- **RESET button on the case:** an RP2040-Zero (no soldering) acts as a USB keyboard and presses F23 when the case button pushes its BOOT button; the program catches F23 globally. During a game it pauses it — PS1/PS2 through the emulator's F14 hotkey, PC games (an exe the program started) by suspending the process and muting it in the Windows mixer (`freeze.py`) — and opens a menu over the game, like the PS button on a PS5: continue, exit the game, settings and the music player — music keeps playing when you go back to the game; the game closes only from this menu or with another disc, so an accidental press just returns to it; holding SELECT + START does the same as RESET. Without a game (or with a PC game started through Steam or a shortcut) it opens the home menu. PS1/PS2 games save the exact moment when they close (DuckStation SaveStateOnExit, PCSX2 SaveStateOnShutdown); the next launch of that game asks "Continue from where you left" or "Start over", so switching between games loses nothing (`System/runtime/snapshots.json`) (drive disc, an optional start-up intro (theme `intro/*.jpg` at 60 fps + `intro.wav`, optional `intro_wide/*.jpg` for ultrawide screens; the picture follows the sound card clock and its last 0.2 s are already the menu background, so the menu appears without a cut; played when the program starts, not after an automatic restart, then the home menu opens; can be turned off in Settings); a status bar (connected controllers with battery level for wireless ones, clock) at the top right; "Statistics" with play time per game (paused time is not counted, `System/stats.json`), reset per game or all with triangle and a confirmation; "About this console" at the end of Settings (lines from an optional `System/about.json` plus version, library size and total play time); after 2 minutes without input the menu fades into an idle screensaver (drifting logo and clock), any input brings it back; a one-line hint under the menu describes the selected item; a disc inserted while the home menu is open (no game running) does not start by itself — "Play: …" appears in the menu in place, and a removed disc takes it away; while a menu, the book or the intro is up, the mouse and keyboard do not reach the windows below (a low-level keyboard hook only for that time; only F23 and keys the program sends itself pass — no Alt+Tab, Alt+F4 or Windows key), the cursor is hidden; bonus games from `"bonus"` in `library.json` — ids, or folders `{"title": "More games", "games": [ids]}`, the real PS2 system menu via PCSX2 `-bios`, settings: volume (games — through the Windows mixer, so it changes at once even in a running game and also for PC games — and menu sounds), menu sounds (plain, with an echo or off), menu background, screen format — PCSX2 widescreen patches / 4:3 / stretch — and internal resolution, saved to `System/settings.json`; a bonus game on several discs asks which disc to start; a bonus entry with `"platform": "doc"` and `"document"` is a picture book read right in the menu, page by page with left/right — format in `shadowmoses/reader.py`). **R2** in the menu opens a music player for the `Music` folder (WAV, MP3, WMA, M4A through Windows MCI): albums from file names `Album — Title.wav` with cover art `Album.jpg`, a "My queue" of up to 10 tracks (△ adds or removes) that plays once, then random tracks; ✕ play, □ pause, R1 next track, L1 restart (pressed again at the start of a track — previous), left/right seek 10 s (back within the first 10 s restarts the track; held for 2 s — fast seek), SELECT shuffle on/off, L2 repeat track on/off, a now-playing card with progress and a Death Stranding style pop-up when a track starts; music plays only while the menu is open and pauses in place when it closes. Pressing RESET again closes the menu. Firmware: `firmware/reset_button`.
- **Collection discs:** one disc for several games (`"collections"` in `library.json`). Inserting it shows a game menu; pick a game with the D-pad/stick or arrows, confirm with A/✕/Enter.
- The Windows AutoPlay window does not pop up for the console's discs. Other discs and flash drives
  work as usual.
- While a game is starting, the screen shows a loading splash with the game's title. Menus and the splash
  share one PS2-like look: an animated background (60 fps, decoded ahead in a worker thread, drawn in step
  with the display), smooth cross-fades between screens and optional menu sounds. The look comes from
  `System/theme` on the SSD (`bg/*.jpg` frames, `logo.png`, `open/move/ok/back.wav`); without it the
  background is a plain gradient. The desktop never flashes between games.
- **Two backgrounds:** next to `bg` the theme can hold a second one — `city/hd/NNN.jpg` (16:9) and `city/wide/NNN.jpg`
  (21:9), a loop at 30 frames per second. "Settings" → "Menu background" switches between them right behind the open
  menu. The last frames of an intro are already the menu background, so the second one needs endings of its own:
  `city/ends/<name>/hd` and `wide`, numbered like the frames they replace (`<name>` is `intro` or the intro's folder).
  Sounds work the same way: `hall/open.wav` and the others are menu sounds with an echo, picked in "Settings" → "Menu
  sounds". A choice whose files are missing is not offered.
- **Game box in the menu:** the right half of the menu shows the box of the game the menu is about — the
  running one, the one on the disc in the drive, or the selected row of the bonus games and "Statistics" —
  with the disc slowly turning behind it. The pictures come from `System/theme/covers`: `<name>.png` is a
  box, `<name>.zip` holds the frames of one turn of its disc, `covers.json` is the layout (the format is in
  `shadowmoses/covers.py`); `<name>` is a game id or a disc label. Without that folder the place is empty.
- **Music player (R2 in the menu):** with the optional `System/theme/player` folder it shows the CD case of the
  album with a spinning disc (it coasts to a stop on pause), an equalizer that follows the actual track and the
  track's waveform instead of a progress bar; leave the buttons alone for ten seconds and it opens up into a
  full-screen "Now playing" view. The spectrum is computed beforehand (`sound/<file name>.eq`, the format is in
  `shadowmoses/spectrum.py`), because Windows itself plays the sound. Without the folder there is a plain card
  with the cover. MP3 files with a variable bitrate are better converted to WAV: Windows gets their length wrong.
- **Start-up intro (optional):** `System/theme/intro/NNN.jpg` (16:9) and `intro_wide/NNN.jpg` (21:9), 60 frames
  per second, with `intro.wav`. The picture follows the clock of the sound, and the last frames turn into the home
  menu. A game can have an intro of its own in `System/theme/intros/<name>` (`hd/`, `wide/` and `intro.wav`), where
  `<name>` is a disc label or a game id: it plays if that disc is in the drive when the console is switched on. A disc
  needs up to 15 seconds to spin up, so until the drive answers the program goes by the disc it saw there last. All
  the intros can be watched from the home menu too, but that list is a secret: it opens with a well-known gamepad code.
  With `intro.beat` next to `intro.wav` the gamepad rumbles along: one byte (0–255) for the motors every 1/60 s.
- **Awards** ("Statistics" → "Awards"): twenty medals for playing and for finding things. A new one slides in over
  the menu; they are kept in `System/awards.json`, and △ there starts them over. The secret ones show
  only a hint.
- **Small surprises:** the same gamepad code opens something else on two other screens (one of the finds is for two
  players), and a home menu that nobody touches for half a minute gets visitors. What exactly is written at the top of
  `spirit.py`, `discgame.py`, `snake.py`, `tanks.py`, `box.py` and `cat.py`. `"owner"` in `System/about.json` is the name
  the console calls its owner by. Their sounds are optional too: without them the ordinary menu sounds play.
- **"Controls" page** in the home menu and in the menu over a game: what every button does, next to a
  drawing of a gamepad where the buttons you press light up — so it is also a quick gamepad check.
- **Keyboard and mouse in the menus:** the arrows, Enter and Esc work like the D-pad, ✕ and ○, and so does a mouse:
  point at a row and click, the right button goes back, the wheel scrolls, and the hints at the bottom can be clicked
  too. The hints name the keys while you use them; press a button on the gamepad and its icons are back, without the
  cursor.
- A disc that is already in the drive when the program starts does not launch anything (otherwise the
  game would start every time the PC boots). Double-click the tray icon to launch it.

## SSD layout

```
SSD\
  Запустить консоль.cmd       "Start the console": run the program once
  Установить автозапуск.cmd   "Install autostart": start with Windows (see below)
  Удалить автозапуск.cmd      "Remove autostart"
  Настроить гнёзда геймпадов.cmd  "Set up controller sockets": which socket is player 1 / player 2
  System\library.json         game list: disc label → disc image
  System\python\              embeddable Python from python.org (no Python install needed)
  System\app\shadowmoses\     the program itself
  System\logs\                logs (shadowmoses.log, install.log)
  System\runtime\             files the program creates itself (disc playlists for DuckStation)
  Emulators\PCSX2\            PCSX2, portable (+ BIOS and Visual C++ runtime DLLs)
  Emulators\DuckStation\      DuckStation, portable (+ BIOS and Visual C++ runtime DLLs)
  Games\PS1\  Games\PS2\      disc images
```

The program finds the SSD by itself: it looks for `System\library.json` in the folders above itself and
then on every drive, so the SSD can get any drive letter on another PC. Everything lives on the SSD:
the PC needs no Python, no emulators and no Visual C++ package. Game saves are kept on the SSD too.

## Portable build and autostart

Build it on your own PC (once, and again after changing the program):

```
py tools\deploy.py --ssd "<SSD folder>"
```

The build script downloads the official embeddable Python 3.12 from python.org and checks its Python
Software Foundation code signature. Then it copies the program, writes the three `.cmd` files to the
SSD root and puts the Visual C++ runtime DLLs next to the emulators.

On the PC the console will live with, double-click **«Установить автозапуск.cmd»**:

- Python is copied to `%LOCALAPPDATA%\ShadowMoses` together with a small launcher, `launcher.pyw`;
- the launcher is added to Windows startup (for the current user only, no admin rights needed), and a
  "Shadow Moses" shortcut appears in the Start menu;
- the launcher waits until the SSD is connected (any drive letter) and starts the program right from
  it. If the SSD is unplugged, the program closes itself and the launcher waits again. The program
  always runs from the SSD, so there is nothing to update on the PC.
- if the program closes or crashes, the launcher starts it again after 3 seconds. If it fails to
  start several times in a row, the pauses grow (3 s → 30 s → 2 min → 5 min), and on the third
  failure a message points to the log. The tray menu shows "Restart program" instead of "Quit";
- after such a restart the program launches the disc that is in the drive. If the game is still
  running, the program takes it back under control (`System\runtime\session.json`) instead of
  starting it twice. After the PC boots, a disc left in the drive is not launched.

Installing, removing autostart and `deploy.py` first stop the launcher (Windows event
`ShadowMoses.Stop`) and then close the program. After copying, `deploy.py` updates the launcher on
this PC and starts it again.

«Удалить автозапуск.cmd» removes all of this from the PC and leaves the SSD untouched.

## Game list (`System\library.json`)

```json
{
  "games": [
    {
      "id": "mgs1",
      "title": "Metal Gear Solid",
      "platform": "ps1",
      "discs": [
        { "label": "MGS1_DISC1", "image": "Games/PS1/Metal Gear Solid (RU)/mgs_cd1.cue" },
        { "label": "MGS1_DISC2", "image": "Games/PS1/Metal Gear Solid (RU)/mgs_cd2.cue" }
      ]
    },
    {
      "id": "mgs4",
      "title": "Metal Gear Solid 4",
      "platform": "pc",
      "command": "steam://rungameid/APPID",
      "discs": [ { "label": "MGS4" } ]
    }
  ]
}
```

- `platform`: `ps1`, `ps2` or `pc`.
- `label`: the disc label: Latin letters, digits and `_`, up to 32 characters, case-insensitive.
- `image`: path to the disc image, relative to the SSD root.
- `command` (`pc` only): a shortcut, an exe (relative to the SSD root or absolute) or a `steam://` link.
- `note` (optional): a line about the game, shown under the list when the game is in the bonus menu.

Full example: `library.example.json`.

## Discs

```
py tools\make_disc_iso.py --library "<SSD>\System\library.json" -o "<output folder>"
```

This creates a small ISO with the right label for every disc in the list.

- **Burn to a CD-R:** right-click the ISO → "Burn disc image".
- **Test without a drive:** double-click the ISO. Windows mounts it as a drive, and the program starts
  the game. To remove it, right-click the drive in "This PC" → "Eject".

## Emulator settings the program changes

Before every launch the program sets the following and leaves everything else alone:

- no first-run wizard, no "are you sure?" prompts, no update checks;
- start in full screen, hide the mouse cursor;
- the BIOS path (the first 4 MB file in the emulator's `bios` folder);
- the internal resolution, raised to match the screen: on a 1080p screen PCSX2 renders at ×3 and
  DuckStation at ×5, on a 4K screen at ×5 and ×8;
- gamepads: player 1 is the first gamepad (`SDL-0`), player 2 the second (`SDL-1`), with rumble; the
  keyboard keeps working too. The Analog button is left unbound: pressing it by accident would turn
  the sticks off in the game;
- DuckStation: fast boot without the BIOS intro, logging to a file, and **F13** as "next disc"
  (regular keyboards don't have this key; the program presses it itself when another disc is inserted);
- DuckStation also saves the current moment of the game when it closes, and when it loads that moment
  back it keeps the controller ports from the settings. This is what lets the program move the gamepad
  to another port in the middle of a game.

## Psycho Mantis and the memory card

In Metal Gear Solid, Psycho Mantis "reads" the memory card and comments on the other Konami games you
have played. He only looks for the game codes in the file names, so a prop save is enough:

```
py tools\konami_saves.py --card "<SSD>\Emulators\DuckStation\memcards\Metal Gear Solid (USA)_1.mcd"
```

This adds Castlevania: Symphony of the Night, Suikoden and Silent Hill "saves" (header and icon only, no
game data). The codes come from the table inside Metal Gear Solid itself. A backup of the card is kept
as `.bak`.

## Running during development

```
py -m shadowmoses --root "<SSD folder>" [--dry-run] [--debug]
```

- `--dry-run`: start nothing, only write to the log what would happen.
- `--debug`: verbose log, also printed to the console.

Or double-click `run_dev.pyw`: it reads the SSD path from `dev_root.txt` next to it (one line; the file
is not tracked by Git).

## Tests

```
py -m unittest discover -s tests -t .
```

To check games without a real gamepad, `tools\virtual_pad.py` plugs in a virtual Xbox 360 gamepad
through the ViGEmBus driver (if it is installed) and presses buttons: `py tools\virtual_pad.py START`
or `py tools\virtual_pad.py BACK+START:2`. For the games and the program this is the same as a real
XInput gamepad.

## Code map

| File | What it does |
|---|---|
| `shadowmoses/app.py` | entry point: wires everything together |
| `shadowmoses/console.py` | console logic: what to do when a disc is inserted, on quit, and so on |
| `shadowmoses/drives.py` | watches the optical drives and reads disc labels |
| `shadowmoses/emulators.py` | starts and closes PCSX2 / DuckStation / PC games, swaps discs |
| `shadowmoses/gamepad.py` | the SELECT + START combination through XInput |
| `shadowmoses/padports.py`, `padsetup.py` | controller sockets: which gamepad is player 1 / player 2 |
| `shadowmoses/tray.py` | tray icon, menu, notifications, Windows device messages |
| `shadowmoses/autoplay.py` | hides the Windows AutoPlay window for the console's discs (`IQueryCancelAutoPlay`) |
| `shadowmoses/splash.py` | the start-up intro, loading splash and gamepad menus (GDI+, render and decoder threads) |
| `shadowmoses/mouse.py` | the mouse in the menus: a click becomes a button press |
| `shadowmoses/covers.py` | the game box on the right of the menu: whose box, when it changes, the turning disc |
| `shadowmoses/controls.py` | the "Controls" page: what the buttons do and the live drawing of a gamepad |
| `shadowmoses/player_view.py`, `spectrum.py` | how the music player looks: the CD case, the equalizer, "Now playing" |
| `shadowmoses/awards.py` | the awards: what they are for, the file with the earned ones, the medals |
| `shadowmoses/spirit.py`, `discgame.py`, `snake.py`, `snakelevels.py`, `tanks.py`, `box.py`, `cat.py` | the surprises: who lives in the console, three small games, two visitors |
| `shadowmoses/talk.py` | conversations: words that pop up one by one, with a punch where it matters |
| `shadowmoses/mixer.py` | the sounds of the small games: they add up instead of cutting each other off |
| `shadowmoses/trouble.py` | the "Game did not start" page: what is wrong and what to do |
| `shadowmoses/wic.py` | JPEG and PNG decoding and scaling through WIC: unlike GDI+, several threads really work in parallel |
| `shadowmoses/waveout.py` | the intro sound with a clock, so the picture stays in step with what is heard, and the looped background of live pages |
| `shadowmoses/library.py` | reads and validates `library.json` |
| `shadowmoses/inifile.py` | careful edits of the emulators' ini files |
| `shadowmoses/discimage.py` | builds the ISO images of the key discs |
| `shadowmoses/paths.py` | where the SSD is; notices when it is unplugged |
| `shadowmoses/install.py` | installs and removes autostart |
| `shadowmoses/launcher.py` | the launcher: waits for the SSD and starts the program from it |
| `shadowmoses/winapi.py` | Windows functions through ctypes |
| `tools/deploy.py` | builds the portable version on the SSD |
| `tools/konami_saves.py` | puts saves of other Konami games on the Metal Gear Solid memory card |
| `tools/virtual_pad.py` | a virtual Xbox 360 gamepad (ViGEmBus) for checks without a real one |
| `firmware/reset_button` | firmware for the RESET button (RP2040-Zero, Arduino-Pico): presses F23, lights the LED |
| `firmware/reset_button_esp32s3` | the same button on an ESP32-S3 board, with a separate push button on GPIO4 |

No third-party libraries: only the Python 3.12 standard library.

## Roadmap

- Physical ports: a gamepad plugged into the right port of the console becomes player 2 by itself
  (the program will tell the ports apart by their place on the console's USB hub).
- A "20 in 1" menu.

## How this was made

Developed by SLoSkady using AI tools (Claude Code): the idea and the hardware, task definition,
testing on real emulators and documentation.

An **unofficial, non-commercial fan project**, not affiliated with or endorsed by Sony Interactive
Entertainment or Konami. *PlayStation* is a trademark of Sony Interactive Entertainment; *Metal Gear
Solid* is a trademark of Konami. The repository contains no games, BIOS files or emulators.

## License

[MIT](LICENSE) © 2026 SLoSkady.
PCSX2 and DuckStation are separate programs under their own licenses: Shadow Moses launches them but
does not include them.
