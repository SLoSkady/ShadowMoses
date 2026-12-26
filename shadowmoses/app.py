"""Точка входа: собирает все части вместе и запускает программу."""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import APP_NAME, __version__, controls, discgame, picker, reader, snake, spirit, tanks, waveout, winapi
from .autoplay import AutoPlayBlocker
from .awards import BY_ID, AwardStore
from .box import Box, Guests
from .cat import Cat
from .console import (Console, SnapshotStore, DiscInserted, DiscRemoved, ExitRequested, LaunchFromDrive, OpenHome, SessionStore,
                      SwapPorts, CONFIRM_NO)
from .drives import DriveWatcher, LastDisc
from .emulators import Emulators
from .gamepad import SHOT_COMBO, SHOT_EXCLUDE, SWAP_COMBO, ComboWatcher, XInput
from .library import Library, LibraryError
from .mixer import Mixer
from .padports import PadPorts
from .paths import Layout, RootMonitor, RootNotFound, find_root
from .music import Music
from .reader import ReaderError
from .screenshot import GALLERY_HINTS, GRID_COLS, GRID_HINTS, GRID_ROWS, SHOTS_FOLDER, Shots
from .settings import SettingsStore
from .stats import StatsStore
from .splash import SOUND_GAIN, UI_SOUND_GAIN, Splash, scaled_wav
from .tray import TrayWindow

log = logging.getLogger("shadowmoses")

ICON_PATH = Path(__file__).with_name("assets") / "console.ico"
MUTEX_NAME = "Local\\ShadowMoses.Console"
# Коды выхода для запускателя (launcher.py)
EXIT_SSD_LOST = 10         # SSD пропал — запускатель ждёт его снова
EXIT_ALREADY_RUNNING = 11  # программа уже работает — запускатель ждёт, пока её закроют
EXIT_RESTART = 12          # пункт меню «Перезапустить программу»

MENU_TITLE = 1000
MENU_LAUNCH = 1001
MENU_CLOSE_GAME = 1002
MENU_LOG = 1003
MENU_SWAP_PORTS = 1004
MENU_RESTART = 1098
MENU_QUIT = 1099


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="shadowmoses", description=f"{APP_NAME}: вставил диск — запустилась игра")
    parser.add_argument("--root", help="папка SSD (где лежит System\\library.json); обычно находится сама")
    parser.add_argument("--dry-run", action="store_true", help="ничего не запускать, только писать в журнал")
    parser.add_argument("--debug", action="store_true", help="подробный журнал и вывод в консоль")
    parser.add_argument("--quit-after", type=float, metavar="СЕК", help="выйти через N секунд (для проверок)")
    parser.add_argument("--launcher", action="store_true",
                        help="программу запустил запускатель автозапуска: он перезапустит её после выхода")
    parser.add_argument("--resume", action="store_true",
                        help="перезапуск после сбоя: сразу запустить диск, который лежит в приводе")
    return parser.parse_args(argv)


def setup_logging(folder: Path, debug: bool) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    log_file = folder / "shadowmoses.log"
    handler = RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    root.addHandler(handler)
    if debug and sys.stderr is not None:
        root.addHandler(logging.StreamHandler())
    return log_file



def tracks_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "трек"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "трека"
    return "треков"


def apply_menu_look(splash, settings) -> None:
    """Звуки меню (громкость — та же, что у игр) и фон."""
    splash.muted = not settings.menu_sounds
    splash.volume = settings.volume / 100
    splash.theme.hall = settings.menu_sounds == "hall"
    splash.set_backdrop(settings.backdrop)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    winapi.set_quiet_error_mode()
    winapi.use_real_pixels()

    instance = winapi.SingleInstance(MUTEX_NAME)
    if instance.already_running:
        return EXIT_ALREADY_RUNNING  # программа уже работает в трее — вторая копия не нужна

    try:
        root = find_root(args.root)
    except RootNotFound as e:
        winapi.message_box(str(e), error=True)
        return 2

    layout = Layout(root)
    log_file = setup_logging(layout.logs, args.debug)
    log.info("%s %s запущен, SSD: %s%s%s", APP_NAME, __version__, root, " (проверочный режим)" if args.dry_run else "",
             " (перезапуск)" if args.resume else "")

    try:
        library = Library.load(layout.library_file, root)
    except LibraryError as e:
        log.error("%s", e)
        winapi.message_box(f"Ошибка в списке игр:\n{e}", error=True)
        return 3
    log.info("Игр в библиотеке: %d", len(library.games))
    for path in library.missing_files():
        log.warning("Нет файла образа: %s", path)

    emulators = Emulators(layout, dry_run=args.dry_run)
    prefs = SettingsStore(None if args.dry_run else layout.system / "settings.json")
    console_stats = StatsStore(None if args.dry_run else layout.system / "stats.json")
    emulators.use_settings(lambda: prefs.settings)
    emulators.prepare_all()
    # плеер в меню (R2): играет, только пока меню открыто
    music = Music(layout.music, None if args.dry_run else layout.system / "music.json",
                  volume=lambda: prefs.settings.volume / 100, sound=layout.theme / "player" / "sound")

    awards = AwardStore(None if args.dry_run else layout.system / "awards.json", on_new=lambda a: splash.award(a))

    def earn(name: str) -> None:
        """Выдать награду (если её ещё нет). В отдельном потоке: запись файла не должна никого задерживать."""
        threading.Thread(target=awards.earn, args=(name,), name="award", daemon=True).start()

    def review_awards() -> None:
        try:
            awards.review(console_stats.items(), [g.id for g in library.games if any(d.label for d in g.discs)],
                          shots.count(), time.localtime().tm_hour)
        except Exception:
            log.exception("Награды")

    def open_player() -> int | None:
        result = picker.player(splash, xinput, music)
        if music.playing:
            earn("music")
        return result

    def open_menu(title, items, adjust=None, hints=None, triangle=False, cross=False, item_hints=None, covers=None,
                  start=0, secret=False, medals=None, notes=None):
        if not splash.hwnd:
            return None
        first = not splash.showing_menu  # звук открытия и музыка — только у первого экрана меню
        if first:
            music.on_menu_open()
            threading.Thread(target=review_awards, name="awards", daemon=True).start()
        return picker.choose(splash, xinput, title, items, hide=False, adjust=adjust,
                             sound="open" if first else None,
                             music=open_player, busy=lambda: music.playing,
                             descriptions=notes or console.describe(title, items), hints=hints, triangle=triangle,
                             cross=cross, item_hints=item_hints, covers=covers, start=start, secret=secret,
                             medals=medals)

    @contextmanager
    def quiet_player():
        """Музыка плеера на это время — на паузу."""
        was_playing = music.playing
        if was_playing:
            music.toggle_pause()
        try:
            yield
        finally:
            if was_playing and music.paused:
                music.toggle_pause()

    def watch_intro(name: str) -> int | None:
        """Тайный список: посмотреть заставку."""
        with quiet_player():
            return picker.watch(splash, xinput, lambda then: splash.play_intro(then=then, names=(name,)))

    @contextmanager
    def ambience(name: str, *others: str):
        """Тихий фон живой страницы: theme/<name>.wav по кругу, если он есть и звуки меню включены. Отдаёт tune(имя):
        сыграть вместо него что-то из others, один раз; tune() — снова фон."""
        def load(one: str) -> bytes | None:
            path = splash.theme.sound(one)
            return scaled_wav(path.read_bytes(), splash.volume) if path is not None else None

        if splash.muted:
            yield lambda name=None: None
            return
        background = waveout.Background(load, name, others)
        try:
            yield background.play
        finally:
            background.close()

    @contextmanager
    def game_sounds(names: tuple[str, ...]):
        """Звуки мини-игры: складываются, а не обрывают друг друга. Отдаёт play(имя, громкость)."""
        if splash.muted:
            yield lambda name, gain=1.0: None
            return
        with Mixer(splash.sound_data, splash.volume * UI_SOUND_GAIN, splash.play, names) as mixer:
            yield lambda name, gain=1.0: mixer.play(name, SOUND_GAIN.get(name, 1.0) * gain)

    def about_file() -> dict:
        """System/about.json — что написать в «Об этой консоли» и как зовут хозяина. Нет или испорчен — пусто."""
        path = layout.system / "about.json"
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError) as e:
            log.warning("Не прочитать %s: %s", path, e)
            return {}

    def meet_spirit() -> int | None:
        """Тайный код в «Статистике»: поговорить с духом консоли."""
        rows, now, local = console_stats.items(), time.time(), time.localtime()
        total = sum(row.get("seconds", 0.0) for _id, row in rows)
        seen = max([row.get("last", 0.0) for _id, row in rows] + [awards.number("spirit_at")])
        game = library.game(rows[0][0]) if rows else None
        facts = spirit.Facts(
            owner=str(about_file().get("owner") or ""), visits=int(awards.number("visits")), total=total,
            before=awards.number("spirit_total"), away=now - seen if seen else 0.0,
            favourite=(game.title if game else rows[0][1].get("title", "")) if rows and total >= 60 else "",
            shots=shots.count(), pads=len(xinput.connected()) if xinput else 0, hour=local.tm_hour,
            clock=time.strftime("%H:%M", local), knows_games=awards.number("games_seen") > 0)

        def met() -> None:
            for name, value in (("visits", facts.visits + 1), ("spirit_total", total), ("spirit_at", now)):
                awards.set_number(name, value)
            awards.earn("spirit")

        with quiet_player(), ambience("spirit"):
            return spirit.talk(splash, xinput, facts, picker.live,
                               on_met=lambda: threading.Thread(target=met, name="award", daemon=True).start())

    def play_disc_game() -> int | None:
        """Тайная игра «Чтение диска»."""
        def scored(mb: float) -> None:
            if mb > awards.number("disc"):
                awards.set_number("disc", mb)
            for name, enough in (("reader", 100), ("whole", discgame.FULL)):
                if mb >= enough:
                    earn(name)

        with quiet_player(), ambience("discgame"):
            return discgame.play(splash, xinput, picker.live, awards.number("disc"), on_score=scored)

    def play_snake() -> int | None:
        """Тайная игра «Змейка»."""
        def scored(rations: int) -> None:
            if rations > awards.number("snake"):
                awards.set_number("snake", rations)
            for name, enough in (("snake", snake.COBRA), ("bigsnake", snake.BIG)):
                if rations >= enough:
                    earn(name)

        with quiet_player(), ambience("snake", "death") as tune, game_sounds(snake.NAMES) as sound:
            return snake.play(splash, xinput, picker.live, int(awards.number("snake")), on_score=scored,
                              level=int(awards.number("snake_level")),
                              on_level=lambda level: awards.set_number("snake_level", level), sound=sound, tune=tune)

    def play_tanks() -> int | None:
        """Тайная игра «Танчики», одному или вдвоём: игроки — по гнёздам геймпадов на корпусе."""
        def scored(count: int) -> None:
            if count > awards.number("tanks"):
                awards.set_number("tanks", count)

        with quiet_player(), ambience("tanks"), game_sounds(tanks.NAMES) as sound:
            return tanks.play(splash, xinput, picker.live, int(awards.number("tanks")), on_score=scored,
                              level=int(awards.number("tanks_level")),
                              on_level=lambda level: awards.set_number("tanks_level", level),
                              order=pad_ports.home, sound=sound)

    def mini_games() -> list[tuple]:
        """Тайный код в «Бонусе» — список мини-игр: (название, подсказка, медаль или картинка, как запустить)."""
        def prize(*names: str) -> tuple:  # медаль, до которой ещё расти; всё собрано — последняя
            name = next((n for n in names if n not in awards.earned), names[-1])
            return BY_ID[name], name in awards.earned

        def record(name: str, unit: str = "") -> str:
            return f" · рекорд: {int(awards.number(name))}{unit}" if awards.number(name) >= 1 else ""

        if not awards.number("games_seen"):
            awards.set_number("games_seen", 1)
        return [(snake.TITLE, "Соберите пайки и не попадитесь часовым" + record("snake"),
                 prize("snake", "bigsnake"), play_snake),
                (tanks.TITLE, "Защитите базу или сразитесь друг с другом" + record("tanks"), tanks.emblem, play_tanks),
                (discgame.TITLE, "Лазер читает диск, а на диске царапины" + record("disc", " МБ"),
                 prize("reader", "whole"), play_disc_game)]

    def box_spotted() -> None:
        """Коробку в меню заметили: «!», а награда — чуть погодя, чтобы звуки не перебили друг друга."""
        def run() -> None:
            splash.play("alert")
            time.sleep(1.3)
            awards.earn("box")

        threading.Thread(target=run, name="box", daemon=True).start()

    def game_volume(session, follow: float = 30.0) -> None:
        """Громкость из настроек — звуку идущей игры, в микшере Windows: меняется сразу, даже посреди игры.
        Звук у игры появляется не сразу (и бывает, что заново после загрузки), поэтому первые follow
        секунд громкость ставится раз в секунду."""
        process = getattr(session, "process", None) if session else None
        pid = getattr(process, "pid", None)
        if not pid or args.dry_run:
            return

        def run() -> None:
            from . import freeze
            deadline = time.monotonic() + follow
            while True:
                if process.poll() is not None:
                    return
                try:
                    freeze.set_volume(freeze.process_tree(pid), prefs.settings.volume / 100)
                except OSError as e:
                    log.debug("Громкость игры: %s", e)
                if time.monotonic() >= deadline:
                    return
                time.sleep(1.0)

        threading.Thread(target=run, name="game-volume", daemon=True).start()

    def settings_changed(s) -> None:
        apply_menu_look(splash, s)
        music.apply_volume()
        game_volume(console.session, follow=0.0)  # игра идёт — громкость меняется сразу

    def settings_hidden() -> set[tuple]:
        """Чего нет в оформлении этой консоли — того нет и в «Настройках»."""
        theme = splash.theme
        there = {("backdrop", "city"): theme.has_city, ("backdrop", "cubes"): bool(theme.frames),
                 ("menu_sounds", "hall"): theme.has_hall}
        return {choice for choice, ok in there.items() if not ok}

    def close_menu() -> None:
        splash.hide_menu()
        music.on_menu_close()

    def show_about() -> int | None:
        """«Об этой консоли»: строки из System/about.json (если есть) и сведения о самой консоли."""
        from .stats import duration
        raw = about_file()
        title = raw.get("title") or APP_NAME
        lines = [str(x) for x in raw.get("lines") or []]
        music.rescan()
        lines += [
            f"Программа {APP_NAME} {__version__}",
            f"Игр в библиотеке: {len(library.games)}  · музыка: {len(music.tracks)} {tracks_word(len(music.tracks))}",
            f"Сыграно всего: {duration(console_stats.total())}",
            "Награды: {} из {}".format(*awards.count()),
        ]
        page = {"kind": "text", "heading": title, "cont": False, "paras": lines, "images": [],
                "hints": [("назад", "circle")]}
        return picker.read(splash, xinput, [page])

    shots = Shots(layout.root / SHOTS_FOLDER)
    shot_busy = threading.Lock()

    def take_shot() -> None:
        """SELECT + R1 (2 с) в игре: снимок экрана, отклик — короткая вибрация и щелчок."""
        session = console.session
        if session is None or not shot_busy.acquire(blocking=False):
            return

        def run() -> None:
            try:
                if shots.take(session.game.title) is not None:
                    earn("shot")
                    if xinput:
                        xinput.vibrate()
                    splash.play("shot")  # затвор фотоаппарата (theme/shot.wav)
            except Exception:
                log.exception("Снимок экрана не получился")
            finally:
                shot_busy.release()

        threading.Thread(target=run, name="screenshot", daemon=True).start()

    def shot_caption(shot) -> str:
        return f"{shot.game}  · {time.strftime('%d.%m.%Y %H:%M', time.localtime(shot.taken))}"

    def ask_delete(shot) -> str:
        """«Удалить снимок?» — "yes" (удалён) / "no" / "cancel" (меню закрыли RESET)."""
        answer = picker.choose(splash, xinput, "Удалить снимок?", [CONFIRM_NO, "Да, удалить"], hide=False,
                               sound=None, descriptions=["", "Снимок пропадёт насовсем"], covers=[(), ()])
        if answer == picker.CANCELLED:
            return "cancel"
        if answer != 1:
            return "no"
        shots.delete(shot)
        return "yes"

    def open_folder(shot) -> None:
        """□ в сетке: меню закрывается, открывается Проводник с выделенным снимком."""
        def run() -> None:
            time.sleep(0.5)  # меню успевает погаснуть и отпустить клавиатуру
            try:
                subprocess.Popen(["explorer", "/select,", str(shot.path)])
            except OSError as e:
                log.warning("Не открыть папку снимков: %s", e)

        threading.Thread(target=run, name="open-shots", daemon=True).start()

    def show_photo(found: list, index: int) -> tuple[int | None, int]:
        """Снимок на весь экран (в меню): ←/→ листать, △ удалить, ○ назад. → (итог read, где остановились)."""
        def pages() -> list[dict]:
            return [{"kind": "photo", "path": str(s.path), "shot": s, "hints": GALLERY_HINTS,
                     "caption": shot_caption(s)} for s in found]

        current = {"pages": pages()}

        def on_triangle(i: int):
            answer = ask_delete(current["pages"][i]["shot"])
            if answer == "cancel":
                return picker.CANCELLED
            if answer == "no":
                return current["pages"]
            found[:] = shots.list()
            current["pages"] = pages()
            return current["pages"]

        where = [index]
        result = picker.read(splash, xinput, current["pages"], triangle=on_triangle, start=index, position=where)
        return result, where[0]

    def show_gallery() -> int | None:
        """«Снимки экрана» в статистике: сетка превью (новые первыми). ✕ — на весь экран, □ — папка
        в Проводнике, △ — удалить (с вопросом), ○ — назад."""
        index = 0
        while True:
            found = shots.list()
            index = max(0, min(index, len(found) - 1))
            thumbs = [shots.thumb(s) for s in found]

            def page(i: int, still: bool) -> dict:
                if not found:  # пусто: «Снимков пока нет» и как их сделать; из пустой сетки — только назад
                    return {"kind": "grid", "thumbs": [], "selected": 0, "hints": [("назад", "circle")]}
                return {"kind": "grid", "thumbs": [str(t) if t else "" for t in thumbs], "selected": i,
                        "cols": GRID_COLS, "rows": GRID_ROWS, "caption": shot_caption(found[i]), "hints": GRID_HINTS,
                        "still": still}

            shown = {"first": True}

            def show(i: int, still: bool = False) -> None:
                pos = f"{i + 1} / {len(found)}" if found else ""
                if shown["first"]:
                    shown["first"] = False
                    splash.show_page(page(i, still), pos)
                else:
                    splash.update_page(page(i, still), pos)

            result = picker.grid(splash, xinput, len(found), GRID_COLS, show, start=index)
            if result is None or result == picker.CANCELLED:
                return result
            action, index = result
            if action == "ok":
                outcome, index = show_photo(found, index)
                if outcome == picker.CANCELLED:
                    return outcome
            elif action == "square":
                open_folder(found[index])
                return picker.CANCELLED  # меню закрывается целиком — дальше Проводник
            elif action == "triangle":
                if ask_delete(found[index]) == "cancel":
                    return picker.CANCELLED

    def show_totals() -> int | None:
        """«Всего» в статистике: итоги в цифрах (время, запуски, любимая игра, последняя, снимки)."""
        from .stats import duration
        rows = console_stats.items()
        if not rows:
            return None

        def name(game_id, entry) -> str:
            game = library.game(game_id)
            return game.title if game else entry.get("title") or game_id

        fav_id, fav = rows[0]  # items() уже отсортированы по времени
        last_id, last = max(rows, key=lambda kv: kv[1].get("last", 0))
        shots_n = shots.count()
        items = [
            [duration(sum(v.get("seconds", 0) for _k, v in rows)), "сыграно во все игры вместе"],
            [str(sum(v.get("launches", 0) for _k, v in rows)), "запусков игр"],
            [str(sum(1 for _k, v in rows if v.get("seconds", 0) >= 60)), "игр, в которые играли"],
            [duration(fav.get("seconds", 0)), f"любимая — «{name(fav_id, fav)}»"],
            [time.strftime("%d.%m", time.localtime(last.get("last", 0))) if last.get("last") else "—",
             f"последний раз — «{name(last_id, last)}»"],
            [str(shots_n), "снимков экрана"],
        ]
        page = {"kind": "numbers", "title": "Всего", "items": items, "hints": [("назад", "circle")]}
        return picker.read(splash, xinput, [page])

    def show_controls() -> int | None:
        """«Управление»: какие кнопки что делают; нажатые на геймпаде загораются на рисунке."""
        return picker.read(splash, xinput, controls.pages())

    def show_trouble(title: str, lines: list[str]) -> None:
        """Игра не запустилась — объяснить на весь экран: уведомление у часов за меню и играми не видно."""
        if not splash.hwnd:
            return
        page = {"kind": "text", "heading": title, "cont": False, "paras": lines, "images": [],
                "hints": [("закрыть", "circle")]}
        picker.read(splash, xinput, [page], ok_closes=True)
        close_menu()

    def read_document(game) -> int | None:
        try:
            pages = splash.paginate(reader.load(game.document))
        except ReaderError as e:
            log.error("%s", e)
            return None
        return picker.read(splash, xinput, pages)

    watcher: DriveWatcher | None = None
    # какая игра запущена — чтобы после перезапуска программы снова взять её под контроль
    store = None if args.dry_run else SessionStore(layout.runtime / "session.json", winapi.process_started)
    xinput = XInput.load()
    pad_ports = PadPorts(layout.pad_sockets, present=xinput.connected if xinput else (lambda: [0]))
    console = Console(
        library,
        emulators,
        discs_in_drives=lambda: [(d.drive, d.label) for d in watcher.snapshot()] if watcher else [],
        pads=xinput.connected if xinput else (lambda: [0]),
        # меню выбора игры для дисков-сборников рисуется в окне заставки (splash создаётся ниже)
        choose=lambda title, items: picker.choose(splash if splash.hwnd else None, xinput, title, items),
        # главное меню по RESET: окно не прячется между экранами меню и заставкой загрузки
        # (без окна меню не бывает: в отличие от сборника, тут нечего выбирать «по умолчанию»)
        # звук открытия — только у первого экрана меню, переходы внутри меню без него
        menu=open_menu,
        hide_menu=close_menu,
        read=read_document,
        # RESET в игре PS1/PS2: меню поверх игры на паузе; вернулись в игру — музыка играет дальше
        leave_menu=lambda: splash.hide_menu(),
        wait_release=lambda: picker.wait_release(xinput),
        on_game_closed=lambda: None if splash.showing_menu else music.on_menu_close(),
        snapshots=None if args.dry_run else SnapshotStore(layout.runtime / "snapshots.json", layout.root),
        stats=console_stats,
        about=show_about,
        gallery=show_gallery,
        totals=show_totals,
        controls=show_controls,
        trouble_page=show_trouble,
        shot_count=shots.count,
        delete_shots=shots.delete_all,
        intros=lambda: splash.theme.intros,
        watch_intro=watch_intro,
        awards=awards,
        spirit=meet_spirit,
        mini_games=mini_games,
        on_event=earn,
        settings=prefs,
        on_settings_changed=settings_changed,
        settings_hidden=settings_hidden,
        on_game_started=game_volume,
        store=store,
        home_ports=pad_ports.home,
    )
    record = store.load() if store else None
    if record is not None:
        console.adopt(record, winapi.AttachedProcess.open)  # игра осталась от прошлой копии программы
    def home_source():
        texts = [text for _code, text in console.home_items()]
        return texts, console.describe("", texts)

    last_disc = LastDisc(None if args.dry_run else layout.runtime / "last_disc.txt")

    def disc_for_intro() -> tuple[str, ...]:
        """Чей диск лежит в приводе (возможные имена заставки). Консоль только включили — диск ещё
        раскручивается, привод молчит до 15 секунд: тогда верим памяти, какой диск в нём оставили."""
        if watcher.ready.wait(1.5):
            return console.cover()
        label = last_disc.get()
        log.info("Привод ещё не ответил; в прошлый раз в нём был диск: %s", label or "нет")
        return console.names_of(label)

    def first_look() -> None:
        """Привод ответил, что в нём лежало при включении: запомнить, а если главное меню уже открыто —
        добавить в него «Играть: …» (иначе пункт появился бы только в следующий раз)."""
        watcher.ready.wait()
        for wait in (0, 20):  # второй раз — если диск раскручивался и привод сначала ответил, что пуст
            time.sleep(wait)
            ours = [d.label for d in watcher.snapshot() if console.names_of(d.label)]
            if ours:
                last_disc.put(ours[0])
                for pause in (0, 0.5, 1.5):  # не один раз: меню могло как раз открываться
                    time.sleep(pause)
                    if console.home_open:
                        picker.refresh_active(home_source)
                return
        if winapi.drive_letters({winapi.DRIVE_CDROM}):
            last_disc.put("")

    def on_insert(drive) -> None:
        if console.names_of(drive.label):
            last_disc.put(drive.label)
        # Открыто главное меню и игры нет: диск не запускается сам, а в меню появляется «Играть: …» —
        # без закрытия меню и мелькания рабочего стола. В остальных случаях — сразу играем диск.
        if console.home_open and console.session is None and picker.refresh_active(home_source):
            log.info("Диск %s вставлен при открытом меню — показываю «Играть»", drive.label)
            return
        picker.cancel_active()
        console.post(DiscInserted(drive.drive, drive.label))

    def on_remove(drive) -> None:
        if drive.drive[:1] in winapi.drive_letters({winapi.DRIVE_CDROM}):  # вынули диск, а не отключили консоль
            last_disc.put("")
        if console.home_open:
            picker.refresh_active(home_source)  # пункт «Играть» исчезает
        console.post(DiscRemoved(drive.drive, drive.label))

    def on_reset(source: str = "кнопка RESET") -> None:
        # RESET при открытом меню закрывает меню (из меню поверх игры — обратно в игру);
        # иначе — пауза и меню поверх игры (или главное меню, если игры нет)
        if not picker.cancel_active():
            console.post(OpenHome(source))

    watcher = DriveWatcher(
        on_insert=on_insert,
        on_remove=on_remove,
    )
    combo = ComboWatcher(
        xinput.buttons if xinput else None,
        is_active=lambda: True,  # и без игры: запасной RESET, если кнопка на корпусе не сработает
        on_combo=lambda: on_reset("геймпад: SELECT + START"),  # то же, что RESET: пауза и меню, не выход
    )

    def can_swap_ports() -> bool:
        # в открытом меню — нет: иначе геймпад переставился бы, когда из него выйдут
        session = console.session
        return session is not None and session.emulator.supports_port_swap and not splash.showing_menu

    swap_combo = ComboWatcher(
        xinput.buttons if xinput else None,
        is_active=can_swap_ports,
        on_combo=lambda: console.post(SwapPorts("геймпад: SELECT + L1 + R1")),
        hold=2.0,
        combo=SWAP_COMBO,
    )

    shot_combo = ComboWatcher(
        xinput.buttons if xinput else None,
        # только в игре и когда меню не открыто (в меню SELECT + R1 ничего не значат)
        is_active=lambda: console.session is not None and not splash.showing_menu,
        on_combo=take_shot,
        hold=2.0,
        combo=SHOT_COMBO,
        exclude=SHOT_EXCLUDE,
    )

    exit_code = 0

    def build_menu():
        session = console.session
        disc = console.known_disc()
        items = [(MENU_TITLE, f"{APP_NAME} {__version__}", False), None]
        if session is not None:
            items.append((MENU_CLOSE_GAME, f"Закрыть игру: {session.game.title}", True))
            if session.emulator.supports_port_swap:
                port = 1 if session.ports == session.home else 2
                items.append((MENU_SWAP_PORTS, f"Переставить геймпад в порт {3 - port}", True))
        launch_text = f"Запустить диск: {disc[1].title}" if disc else "Запустить диск (в приводе нет диска)"
        items.append((MENU_LAUNCH, launch_text, disc is not None))
        # Из-под запускателя «Выход» не нужен: он всё равно запустит программу снова
        last = (MENU_RESTART, "Перезапустить программу", True) if args.launcher else (MENU_QUIT, "Выход", True)
        items += [None, (MENU_LOG, "Открыть журнал", True), last]
        return items

    def on_command(command: int) -> None:
        if command == MENU_LAUNCH:
            console.post(LaunchFromDrive())
        elif command == MENU_CLOSE_GAME:
            console.post(ExitRequested("меню"))
        elif command == MENU_SWAP_PORTS:
            console.post(SwapPorts("меню"))
        elif command == MENU_LOG:
            os.startfile(log_file)
        elif command == MENU_RESTART:
            nonlocal exit_code
            exit_code = EXIT_RESTART
            log.info("Перезапуск программы (меню)")
            tray.close()
        elif command == MENU_QUIT:
            tray.close()

    def on_ssd_lost() -> None:
        nonlocal exit_code
        exit_code = EXIT_SSD_LOST
        log.warning("SSD отключён — программа закрывается, запускатель дождётся его снова")
        tray.close()

    monitor = RootMonitor(layout.library_file, on_lost=on_ssd_lost)

    def on_device_change() -> None:
        watcher.wake()
        monitor.wake()

    tray = TrayWindow(
        tooltip=APP_NAME,
        icon_path=ICON_PATH,
        on_device_change=on_device_change,
        build_menu=build_menu,
        on_command=on_command,
        on_double_click=lambda: console.post(LaunchFromDrive()),
        hotkeys={winapi.VK_F23: on_reset},
    )
    console.notify = tray.notify
    # Окно «Автозапуск» Windows убираем только для дисков консоли.
    autoplay = AutoPlayBlocker(should_cancel=lambda path, label: library.knows(label))
    splash = Splash(layout.theme)
    apply_menu_look(splash, prefs.settings)
    splash.set_music(music.now_playing)
    splash.set_covers(console.cover)
    splash.set_cat(Guests(Box(on_spotted=box_spotted), Cat(on_scared=lambda: earn("cat"))))
    if xinput is not None:
        splash.rumble = xinput.rumble
    status_cache = {"at": 0.0, "value": None}

    def status() -> dict:
        """Часы и геймпады для строки состояния (опрос геймпадов — не чаще раза в секунду)."""
        now = time.monotonic()
        if now - status_cache["at"] > 2.0 or status_cache["value"] is None:
            pads = []
            if xinput is not None:
                present = set(xinput.connected())
                for player, device in enumerate(pad_ports.home(), start=1):
                    if device is not None and device in present:
                        pads.append((player, xinput.battery(device)))
            status_cache["value"] = {"time": time.strftime("%H:%M"), "pads": pads}
            status_cache["at"] = now
        return status_cache["value"]

    splash.set_status(status)

    console.start()
    watcher.start()
    threading.Thread(target=first_look, name="first-look", daemon=True).start()
    if args.resume:
        def resume() -> None:
            watcher.ready.wait(15)  # сначала программа должна узнать, что лежит в приводах
            console.post(LaunchFromDrive(quiet=True))

        threading.Thread(target=resume, name="resume", daemon=True).start()
    combo.start()
    swap_combo.start()

    def check_components() -> None:
        """Чего не хватает Windows для игр (Visual C++, DirectX 9) — сказать сразу, а не когда игра не запустится."""
        time.sleep(15)  # после заставки, чтобы уведомление не потерялось
        try:
            from . import components
            lacking = components.missing()
            values = components.missing_registry()
        except Exception:
            log.exception("Проверка компонентов")
            return
        if not lacking and not values:
            log.info("Компоненты для игр на месте (Visual C++, DirectX 9)")
            return
        log.warning("Не хватает компонентов для игр: %s", components.describe(lacking + values))
        tray.notify("Не хватает компонентов для игр",
                    f"{', '.join(c.name for c in lacking + values)}. Запустите «Установить компоненты для игр» "
                    "на накопителе консоли (один раз).", "warning")

    threading.Thread(target=check_components, name="components", daemon=True).start()
    shot_combo.start()
    monitor.start()
    if args.quit_after:
        timer = threading.Timer(args.quit_after, tray.close)
        timer.daemon = True
        timer.start()

    try:
        autoplay.start()  # в этом же потоке крутится цикл сообщений значка в трее — так нужно для COM
        if splash.create():  # окно заставки тоже живёт в главном потоке
            emulators.use_splash(splash)
            if prefs.settings.intro and not args.resume and not args.dry_run:
                # консоль «включилась» (SSD подключили или компьютер загрузился) — заставка
                def after_intro() -> None:
                    # после заставки — главное меню (если игра уже идёт, её не трогаем)
                    if console.session is None:
                        console.post(OpenHome("заставка"))
                    else:
                        splash.hide()

                threading.Thread(target=lambda: splash.play_intro(then=after_intro, names=disc_for_intro()),
                                 name="intro", daemon=True).start()
        tray.run()
    finally:
        log.info("Выход (код %d)", exit_code)
        autoplay.stop()
        emulators.thaw_all()
        music.close()
        splash.destroy()
        monitor.stop()
        shot_combo.stop()
        swap_combo.stop()
        combo.stop()
        watcher.stop()
        console.stop()
        instance.release()
    return exit_code
