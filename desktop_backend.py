import importlib
import multiprocessing
import socket
import sys
import threading
from pathlib import Path


def main():
    import uvicorn

    # BabelDOC's helper processes should not start Windows console windows.
    windowless_python = Path(sys.executable).with_name("pythonw.exe")
    if windowless_python.is_file():
        multiprocessing.set_executable(str(windowless_python))
    # Initialize the native translation libraries before the HTTP server starts worker threads.
    importlib.import_module("numpy")
    importlib.import_module("pdf2zh_next")
    server = uvicorn.Server(uvicorn.Config("app:app", access_log=False))

    def wait_for_desktop():
        sys.stdin.buffer.read()
        server.should_exit = True

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        threading.Thread(target=wait_for_desktop, daemon=True).start()
        print(f"XIAOYU_PORT={listener.getsockname()[1]}", flush=True)
        server.run(sockets=[listener])


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
