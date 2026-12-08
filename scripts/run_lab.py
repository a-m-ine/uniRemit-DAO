"""Run the Django ASGI, gRPC, MCP and outbox processes in a development container."""
from contextlib import suppress
import signal
import socket
import subprocess
import sys
import time


def command(*arguments):
    return [sys.executable, *arguments]


def wait_for_port(port, deadline=40):
    until = time.monotonic() + deadline
    while time.monotonic() < until:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return
        except OSError:
            time.sleep(0.3)
    raise RuntimeError(f"Le service sur le port {port} n’est pas prêt.")


def main():
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    subprocess.run(["/bin/sh", "scripts/init.sh"], check=True)
    subprocess.run(command("manage.py", "collectstatic", "--noinput"), check=True)
    jobs = []
    try:
        jobs.append(subprocess.Popen(command("manage.py", "serve_grpc")))
        jobs.append(subprocess.Popen(command("-m", "remit.mcp_server")))
        wait_for_port(50051)
        wait_for_port(8101)
        if running:
            subprocess.run(["/bin/sh", "scripts/bootstrap.sh"], check=True)
            jobs.append(subprocess.Popen(command("-m", "uvicorn", "config.asgi:application",
                                                 "--host", "0.0.0.0", "--port", "3000")))
            jobs.append(subprocess.Popen(command("manage.py", "dispatch_events")))
        while running:
            exited = next((job for job in jobs if job.poll() is not None), None)
            if exited:
                raise RuntimeError(f"Le processus {exited.args} a quitté avec le code {exited.returncode}.")
            time.sleep(0.4)
    finally:
        for job in jobs:
            with suppress(ProcessLookupError):
                job.terminate()
        for job in jobs:
            try:
                job.wait(timeout=8)
            except subprocess.TimeoutExpired:
                job.kill()
                job.wait()


if __name__ == "__main__":
    main()
