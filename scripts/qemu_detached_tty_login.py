"""Opt-in password proof over a private UART on the detached scratch VM.

The installed test service starts the stock serial getty (login + PAM) only
when the detached attestation and this probe's switches are both present.
No console transcript, credential, challenge, or session data is exported.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import secrets
import socket
import stat
import time

from qemu_serial import normalized_serial_lines


SOCKET_NAME = "tty-login.sock"
TTY_SWITCH = "org.localzet.offline-tty-login"
USER = b"localzet-test"
GETTY_PROMPT = b"localzet-test login: "
PLAIN_LOGIN_PROMPT = b"login: "  # util-linux LOGIN_PLAIN_PROMPT, on retry
PASSWORD_PROMPT = b"Password: "
DENIED = b"Login incorrect"
PASSWORD_DENIED = b"Password incorrect"  # util-linux LOGIN_KEEP_USERNAME
SHELL_PROMPT = b"localzet-test@localzet-test:~$ "
PROOF_MARKER = b"LOCALZET_TTY_LOGIN_OK"
MAX_TRANSCRIPT_BYTES = 64 * 1024
MAX_LOGIN_SECONDS = 75


class TtyLoginRefused(RuntimeError):
    """Fixed labels and classified observations; never includes raw I/O."""

    def __init__(self, reason: str, observations: dict[str, str] | None = None):
        super().__init__(reason)
        self.observations = observations


def first_password_wait_facts(data: bytes) -> dict[str, str]:
    """Describe the pre-password handoff, never return any transcript bytes.

    Only used after an exact first login prompt and username send timed out.
    In particular, none of these classifications authorizes sending a secret.
    """
    *lines, tail = normalized_serial_lines(data)
    nonempty = [line for line in (*lines, tail) if line]
    first = nonempty[0] if nonempty else b""
    if first == USER:
        echo = "complete-line" if first in lines else "complete-no-eol"
    elif first.startswith(USER):
        echo = "complete-joined"
    elif first and USER.startswith(first):
        echo = "partial"
    else:
        echo = "absent"

    endings = set(re.findall(rb"\r\n|\r|\n", data))
    eol = {
        frozenset(): "absent", frozenset((b"\r",)): "cr",
        frozenset((b"\n",)): "lf", frozenset((b"\r\n",)): "crlf",
    }.get(frozenset(endings), "mixed")
    if not data:
        output = "none"
    elif tail in (GETTY_PROMPT, PLAIN_LOGIN_PROMPT):
        output = "login-prompt-reissued"
    elif any(line in (DENIED, PASSWORD_DENIED) for line in lines):
        output = "unexpected-denial"
    elif any(line in (PASSWORD_PROMPT, PASSWORD_PROMPT.rstrip()) for line in lines):
        output = "completed-password-line"
    elif tail == PASSWORD_PROMPT.rstrip():
        output = "password-no-trailing-space"
    elif tail != PASSWORD_PROMPT and tail.strip(b" \t") == PASSWORD_PROMPT.rstrip():
        output = "password-horizontal-spacing"
    elif tail == USER + PASSWORD_PROMPT:
        output = "password-joined-to-echo"
    elif tail != PASSWORD_PROMPT and tail.translate(
        None, b"\x00\x07\x08\x0b\x0c\x0e\x0f\x11\x13\x7f",
    ) == PASSWORD_PROMPT:
        output = "password-with-control"
    elif len(nonempty) == 1 and echo in ("partial", "complete-line", "complete-no-eol"):
        output = "echo-only"
    else:
        output = "other"

    return {"username_echo": echo, "terminal_eol": eol, "post_username_output": output}


def tty_login_args(root: Path) -> list[str]:
    path = root / SOCKET_NAME
    st = root.lstat()
    path_arg = os.fsencode(path)
    if (not root.is_absolute() or not stat.S_ISDIR(st.st_mode)
            or stat.S_IMODE(st.st_mode) != 0o700 or st.st_uid != os.getuid()
            or any(c in path_arg for c in (b",", b"\n", b"\r")) or len(path_arg) >= 108
            or path.exists() or path.is_symlink()):
        raise TtyLoginRefused("tty-login-nonprivate-socket")
    # Second UART (ttyS1), not the file-backed /dev/ttyS0 console. Do not set
    # logfile, telnet, mux, or wait=on on this per-run private transport.
    return [
        "-chardev", f"socket,id=offline-tty-login,path={path},server=on,wait=off",
        "-serial", "chardev:offline-tty-login",
        "-chardev", "null,id=offline-tty-login-switch",
        "-device", f"virtserialport,chardev=offline-tty-login-switch,name={TTY_SWITCH}",
    ]


def connect_tty_login(root: Path, process, *, timeout: float = 10) -> socket.socket:
    """Open before QMP continues the CPUs, so no first prompt can be missed."""
    path = root / SOCKET_NAME
    end = time.monotonic() + timeout
    while time.monotonic() < end and process.poll() is None:
        try:
            st = path.lstat()
        except FileNotFoundError:
            time.sleep(0.05)
            continue
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
            raise TtyLoginRefused("tty-login-nonprivate-socket")
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connection.settimeout(max(0.001, end - time.monotonic()))
            connection.connect(str(path))
            return connection
        except ConnectionRefusedError:
            connection.close()
            time.sleep(0.05)
        except OSError:
            connection.close()
            raise TtyLoginRefused("tty-login-transport") from None
    raise TtyLoginRefused("tty-login-transport")


class _Terminal:
    def __init__(self, connection, deadline: float, secrets: tuple[bytes, ...]):
        self.connection = connection
        self.deadline = deadline
        self.secrets = secrets
        self.received = 0

    def _time_left(self, stage: str) -> float:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TtyLoginRefused(f"tty-login-{stage}-timeout")
        return remaining

    def send(self, value: bytes) -> None:
        try:
            self.connection.settimeout(self._time_left("input"))
            self.connection.sendall(value + b"\r")
        except OSError:
            raise TtyLoginRefused("tty-login-transport") from None

    def read_until(self, stage: str, accept, *, preauth: bool = True):
        # Each successful prompt is an unterminated exact tail. Reject stale
        # complete prompt lines, substrings, an echo, and oversized output.
        buffer = bytearray()

        def timeout():
            facts = first_password_wait_facts(bytes(buffer)) if stage == "password-prompt" else None
            return TtyLoginRefused(f"tty-login-{stage}-timeout", facts)

        while True:
            try:
                self.connection.settimeout(self._time_left(stage))
                part = self.connection.recv(4096)
            except (TimeoutError, TtyLoginRefused):
                raise timeout() from None
            except OSError:
                raise TtyLoginRefused("tty-login-transport") from None
            if not part:
                raise TtyLoginRefused("tty-login-transport")
            self.received += len(part)
            if self.received > MAX_TRANSCRIPT_BYTES:
                raise TtyLoginRefused("tty-login-output-limit")
            buffer.extend(part)
            if any(value in buffer for value in self.secrets):
                raise TtyLoginRefused("tty-login-unexpected-echo")
            *lines, tail = normalized_serial_lines(bytes(buffer))
            if preauth and (tail == SHELL_PROMPT or SHELL_PROMPT in lines or
                            any(line.startswith(PROOF_MARKER) for line in (*lines, tail))):
                raise TtyLoginRefused("tty-login-premature-session")
            match = accept(lines, tail)
            if match is not None:
                return match


def _retry_after_denial(lines: list[bytes], tail: bytes) -> bytes | None:
    denials = [line for line in lines if line in (DENIED, PASSWORD_DENIED)]
    if denials == [DENIED] and tail in (GETTY_PROMPT, PLAIN_LOGIN_PROMPT):
        return tail
    if denials == [PASSWORD_DENIED] and tail == PASSWORD_PROMPT:
        return tail
    return None


def _shell_after_password(lines: list[bytes], tail: bytes) -> bytes | None:
    if tail == SHELL_PROMPT and not any(
        line in (DENIED, PASSWORD_DENIED, GETTY_PROMPT, PLAIN_LOGIN_PROMPT, PASSWORD_PROMPT)
        for line in lines
    ):
        return tail
    if tail in (PASSWORD_PROMPT, GETTY_PROMPT, PLAIN_LOGIN_PROMPT) or any(
        line in (DENIED, PASSWORD_DENIED) for line in lines
    ):
        raise TtyLoginRefused("tty-login-valid-password-refused")
    return None


def _shell_challenge(nonce: bytes) -> bytes:
    # Not a credential. The exact proof is assembled by printf so terminal
    # echo cannot satisfy it. Verify the live shell as both the real and
    # effective unprivileged user on the stock login/PAM session of ttyS1.
    return (
        b"unset HISTFILE; lu=$(/usr/bin/id -u) && "
        b"[ \"$lu\" = \"$(/usr/bin/id -ru)\" ] && [ \"$lu\" -ge 1000 ] && "
        b"[ \"$(/usr/bin/id -un)\" = localzet-test ] && "
        b"[ \"$(/usr/bin/tty)\" = /dev/ttyS1 ] && [ -n \"$XDG_SESSION_ID\" ] && "
        b"[ \"$(/usr/bin/loginctl show-session -p Service --value -- \"$XDG_SESSION_ID\")\" = login ] && "
        b"[ \"$(/usr/bin/loginctl show-session -p TTY --value -- \"$XDG_SESSION_ID\")\" = ttyS1 ] && "
        b"[ \"$(/usr/bin/loginctl show-session -p User --value -- \"$XDG_SESSION_ID\")\" = \"$lu\" ] && "
        b"printf '\\n%s%s %s%s\\n' LOCALZET_TTY_ LOGIN_OK " + nonce[:16] + b" " + nonce[16:]
    )


def prove_tty_password(connection, password: str, *, boot_deadline: float) -> None:
    """One exact rejected wrong password, then a proven tty session."""
    if not isinstance(password, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", password):
        raise TtyLoginRefused("tty-login-invalid-fixture")
    correct = password.encode("ascii")
    wrong = secrets.token_urlsafe(32).encode("ascii")
    if wrong == correct:
        raise TtyLoginRefused("tty-login-invalid-fixture")
    terminal = _Terminal(connection, min(boot_deadline, time.monotonic() + MAX_LOGIN_SECONDS),
                         (correct, wrong))

    def prompt(expected):
        return lambda _lines, tail: tail if tail == expected else None

    terminal.read_until("username-prompt", prompt(GETTY_PROMPT))
    terminal.send(USER)
    terminal.read_until("password-prompt", prompt(PASSWORD_PROMPT))
    terminal.send(wrong)
    retry = terminal.read_until("wrong-password-rejection", _retry_after_denial)
    if retry != PASSWORD_PROMPT:
        terminal.send(USER)
        terminal.read_until("retry-password-prompt", prompt(PASSWORD_PROMPT))
    terminal.send(correct)
    terminal.read_until("authenticated-shell", _shell_after_password, preauth=False)

    nonce = secrets.token_hex(16).encode("ascii")
    proof = PROOF_MARKER + b" " + nonce

    def current_proof(lines, _tail):
        matches = [line for line in lines if line.startswith(PROOF_MARKER)]
        if matches and matches != [proof]:
            raise TtyLoginRefused("tty-login-unexpected-shell-proof")
        return True if matches else None

    terminal.send(_shell_challenge(nonce))
    terminal.read_until("shell-proof", current_proof, preauth=False)
