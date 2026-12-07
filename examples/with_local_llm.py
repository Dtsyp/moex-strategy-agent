"""Run an application or evaluation against a temporary loopback-only llama.cpp server."""
import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib import request


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--server", type=Path, required=True, help="llama-server executable")
    cli.add_argument("--gguf", type=Path, required=True)
    cli.add_argument("--threads", type=int, default=4)
    cli.add_argument("--model", default="Qwen2.5-1.5B-Instruct-Q4_K_M")
    cli.add_argument("command", nargs=argparse.REMAINDER, help="-- python -m ...")
    args = cli.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        cli.error("Expected a command after --")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    options = [str(args.server.resolve()), "-m", str(args.gguf.resolve()), "--alias", args.model,
               "--host", "127.0.0.1", "--port", str(port), "-t", str(args.threads), "-c", "4096",
               "--parallel", "1", "--no-webui"]
    with subprocess.Popen(options, stdout=sys.stderr, stderr=sys.stderr) as server:
        try:
            for _ in range(240):
                if server.poll() is not None:
                    raise RuntimeError(f"llama-server exited ({server.returncode})")
                try:
                    with request.urlopen(url + "/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.25)
            else:
                raise TimeoutError("llama-server did not become ready in 60 seconds")
            env = dict(os.environ, MOEX_LLM_BASE_URL=url + "/v1", MOEX_LLM_MODEL=args.model)
            env.pop("MOEX_LLM_API_KEY", None)
            return subprocess.call(command, env=env)
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()


if __name__ == "__main__":
    raise SystemExit(main())
