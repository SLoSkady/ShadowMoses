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
- **Quit a game:** hold **SELECT + START** for 1.5 seconds, or use "Close game" in the tray menu.
- A disc that is already in the drive when the program starts does not launch anything (otherwise the
  game would start every time the PC boots). Double-click the tray icon to launch it.

## SSD layout

```
SSD\
  System\library.json     game list: disc label → disc image
  System\logs\            program log (shadowmoses.log)
  System\runtime\         files the program creates itself (disc playlists for DuckStation)
  Emulators\PCSX2\        PCSX2, portable (portable.txt)
  Emulators\DuckStation\  DuckStation, portable
  Games\PS1\  Games\PS2\  disc images
```

The program finds the SSD by itself: it looks for `System\library.json` in the folders above itself and
then on every drive, so the SSD can get any drive letter on another PC.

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
- DuckStation: fast boot without the BIOS intro, logging to a file, and **F13** as "next disc"
  (regular keyboards don't have this key; the program presses it itself when another disc is inserted).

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

## Code map

| File | What it does |
|---|---|
| `shadowmoses/app.py` | entry point: wires everything together |
| `shadowmoses/console.py` | console logic: what to do when a disc is inserted, on quit, and so on |
| `shadowmoses/drives.py` | watches the optical drives and reads disc labels |
| `shadowmoses/emulators.py` | starts and closes PCSX2 / DuckStation / PC games, swaps discs |
| `shadowmoses/gamepad.py` | the SELECT + START combination through XInput |
| `shadowmoses/tray.py` | tray icon, menu, notifications, Windows device messages |
| `shadowmoses/library.py` | reads and validates `library.json` |
| `shadowmoses/inifile.py` | careful edits of the emulators' ini files |
| `shadowmoses/discimage.py` | builds the ISO images of the key discs |
| `shadowmoses/winapi.py` | Windows functions through ctypes |

No third-party libraries: only the Python 3.12 standard library.

## Roadmap

- A portable build on the SSD (Python included) and autostart with Windows.
- Console-style ports: left = player 1, right = player 2, switching on the fly (virtual gamepads).
- A RESET button and a power LED on an RP2040-Zero, a codec-style splash screen, a "20 in 1" menu.
- Suppress the Windows AutoPlay prompt when a disc is inserted.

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
