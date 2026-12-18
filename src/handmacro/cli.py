import argparse
import logging
import socket
import sys

from . import config
from .daemon import SOCKET_PATH, Daemon

CTL_COMMANDS = {
    "toggle-gestures": "toggle gestures",
    "toggle-pointer": "toggle pointer",
    "toggle-finger": "toggle finger",
    "off": "off",
    "dwell": "dwell",
    "center": "center",
    "live": "live",
    "status": "status",
    "quit": "quit",
}


def ctl(command: str) -> int:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(str(SOCKET_PATH))
            s.sendall(CTL_COMMANDS[command].encode())
            s.shutdown(socket.SHUT_WR)
            print(s.recv(4096).decode())
    except (FileNotFoundError, ConnectionRefusedError):
        print("handmacro não está rodando (systemctl --user start handmacro)", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="handmacro", description="Gestos de mão e ponteiro pelo nariz para o Hyprland")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="inicia o daemon")
    run.add_argument("--gestures", action="store_true", help="começa com os gestos ligados")
    run.add_argument("--pointer", action="store_true", help="começa com o ponteiro pelo nariz ligado")
    run.add_argument("--finger", action="store_true", help="começa com o mouse pelo dedo ligado")
    run.add_argument("--preview", action="store_true", help="mostra a câmera com o que está sendo detectado (q sai, c centraliza o cursor, d liga/pausa dwell)")
    run.add_argument("--dry-run", action="store_true", help="detecta e mostra, mas não executa ações nem move o cursor")
    run.add_argument("-v", "--verbose", action="store_true")

    gl = sub.add_parser("gestures", help="lista os gestos e o que cada um faz (menu de busca)")
    gl.add_argument("--print", action="store_true", help="só imprime no terminal")

    c = sub.add_parser("ctl", help="controla o daemon em execução")
    c.add_argument("command", choices=CTL_COMMANDS)

    args = parser.parse_args()
    if args.cmd == "ctl":
        return ctl(args.command)
    if args.cmd == "gestures":
        from . import cheatsheet

        return cheatsheet.show(config.load(), args.print)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    modes = {m for m in ("gestures", "pointer", "finger") if getattr(args, m)}
    if args.preview and not modes:
        modes = {"gestures"}
    if {"pointer", "finger"} <= modes:
        parser.error("--pointer e --finger não podem ser usados juntos")
    Daemon(config.load(), modes, args.preview, args.dry_run).run()
    return 0
