"""Entry point: `python3 -m groovebox`."""

import argparse
import os
import signal
import sys
import threading

DEFAULT_PORT = 8090


def snapshot(app, page, focused, path):
    from .draw import write_png
    from .screen import Screen

    screen = Screen(app)
    names = [p.name for p in screen.pages]
    screen.go(names.index(page))
    screen.inside = focused
    write_png(path, screen.draw(), scale=2)


def main():
    parser = argparse.ArgumentParser(prog="groovebox", description="Lapis Groovebox")
    parser.add_argument("--headless", action="store_true", help="run without the display")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="web panel port")
    parser.add_argument("--no-web", action="store_true", help="do not start the web panel")
    parser.add_argument("--snapshot", nargs=2, metavar=("PAGE", "PNG"),
                        help="draw a page to a file and exit")
    parser.add_argument("--unfocused", action="store_true", help="snapshot with focus on the tabs")
    options = parser.parse_args()

    from .app import App

    if options.snapshot:
        app = App(audio=False)
        app.web_port = options.port
        snapshot(app, options.snapshot[0], not options.unfocused, options.snapshot[1])
        return

    sys.setswitchinterval(0.001)  # drawing a frame must not delay a note
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    app = App()
    if not app.has_audio:
        print("no audio output; is PipeWire running?", flush=True)
    try:
        from .midi import Midi

        app.controller.attach(Midi(app.controller.handle, app.controller.devices_changed))
    except (OSError, RuntimeError) as error:
        print("midi:", error, flush=True)
    if not options.no_web:
        from . import web

        web.start(app, options.port)
    try:
        if options.headless:
            threading.Event().wait()
        else:
            from .screen import run
            from .window import Window

            run(app, Window("Groovebox", "music"))
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
        os._exit(0)  # threads blocked in ALSA would keep the process alive


if __name__ == "__main__":
    main()
