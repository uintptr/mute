"""A password-only SSH server on 127.0.0.1, standing in for another computer that refuses
keys, for tests/password_live.py: the real ssh client talks to it, so mute's Log in (askpass,
the master connection, the tunnel through it) is tried for real, without a second machine or
Docker. Like tests/fake/ssh, "the other computer" is this one with HOME set to a folder.

    uv run --no-project --with asyncssh python -I tests/fake/sshd.py --home DIR --password PW --key FILE [--port N] [--log FILE]

- Only passwords are taken (no keys, no keyboard-interactive), for any user name.
- Commands run with sh -c in HOME, as a login would; direct unix-socket forwards are allowed.
- FILE is its host key (made the first time, with FILE.pub beside it); every login tried is
  logged in --log, one line each. Prints "listening <port>" once it is (--port 0: any free one).
"""
import argparse
import asyncio
import os
import sys

import asyncssh


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--home", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--log", default="")
    args = p.parse_args()

    def note(line: str) -> None:
        if args.log:
            with open(args.log, "a") as f:
                f.write(line + "\n")

    class Server(asyncssh.SSHServer):
        def begin_auth(self, username: str) -> bool:
            return True

        def public_key_auth_supported(self) -> bool:
            return False

        def kbdint_auth_supported(self) -> bool:
            return False

        def password_auth_supported(self) -> bool:
            return True

        def validate_password(self, username: str, password: str) -> bool:
            ok = password == args.password
            note(f"password {username} {'ok' if ok else 'refused'}")
            return ok

        def unix_connection_requested(self, dest_path: str) -> bool:
            return True

    async def handle(process: asyncssh.SSHServerProcess) -> None:
        env = {"HOME": args.home, "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
               "USER": os.environ.get("USER", ""), "LOGNAME": os.environ.get("USER", ""), "SHELL": "/bin/bash",
               "LANG": os.environ.get("LANG", "C.UTF-8"), "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
        proc = await asyncio.create_subprocess_exec("/bin/sh", "-c", process.command or "exec sh", cwd=args.home, env=env,
                                                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        await process.redirect(stdin=proc.stdin, stdout=proc.stdout, stderr=proc.stderr)
        process.exit(await proc.wait())
        await process.wait_closed()

    async def serve() -> None:
        os.makedirs(args.home, exist_ok=True)
        if not os.path.exists(args.key):
            key = asyncssh.generate_private_key("ssh-ed25519")
            key.write_private_key(args.key)
            key.write_public_key(args.key + ".pub")
        server = await asyncssh.create_server(Server, "127.0.0.1", args.port, server_host_keys=[args.key],
                                              process_factory=handle, encoding=None, allow_scp=False)
        print("listening", server.sockets[0].getsockname()[1], flush=True)
        await asyncio.Future()

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
