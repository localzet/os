"""Dry checks of the isolated UART/PAM probe, without an account or a VM."""
import json
import os
from pathlib import Path
import stat
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import qemu_detached_tty_login as login  # noqa: E402


SECRET = "Z" * 43  # Synthetic placeholders used only in the dry driver.
WRONG = "Y" * 43
NONCE = b"47" * 16


class ScriptedTerminal:
    def __init__(self, chunks):
        self.chunks = iter(chunks)
        self.sent = []

    def settimeout(self, _timeout):
        pass

    def recv(self, _limit):
        return next(self.chunks, None) or self.timeout()

    @staticmethod
    def timeout():
        raise TimeoutError

    def sendall(self, value):
        self.sent.append(value)


def probe(connection, boot_deadline=None):
    if boot_deadline is None:
        boot_deadline = time.monotonic() + 10
    with patch.object(login.secrets, "token_urlsafe", return_value=WRONG), \
            patch.object(login.secrets, "token_hex", return_value=NONCE.decode("ascii")):
        return login.prove_tty_password(connection, SECRET, boot_deadline=boot_deadline)


def before_wrong():
    return [
        b"Ubuntu scratch\r\nlocalzet-", b"test login: ",
        b"localzet-test\r\nPass", b"word: ",
    ]


def after_correct():
    return [b"\r\nUbuntu scratch MOTD\r\n\x1b[?2004h" + login.SHELL_PROMPT]


def proof():
    return login.PROOF_MARKER + b" " + NONCE


class DetachedTtyPasswordTests(unittest.TestCase):
    def test_numeric_uid_and_live_pam_tty_identity_without_echoed_proof(self):
        echo = login._shell_challenge(NONCE)
        self.assertIn(b"/usr/bin/id -ru", echo)
        self.assertIn(b"/usr/bin/id -un", echo)
        self.assertIn(b"/usr/bin/tty", echo)
        self.assertIn(b"$XDG_SESSION_ID", echo)
        self.assertIn(b"--value --", echo)
        for property in (b"Service", b"User", b"TTY"):
            self.assertIn(b"-p " + property, echo)
        self.assertNotIn(login.PROOF_MARKER, echo)
        self.assertNotIn(NONCE, echo)
        shell = ScriptedTerminal(before_wrong() + [
            b"\r\nLogin incorrect\r\n\r\nlocalzet-test login: ",
            b"localzet-test\r\nPassword: ",
        ] + after_correct() + [echo + b"\r\n", proof()[:8], proof()[8:] + b"\r\n"])
        self.assertEqual(probe(shell), "en")
        self.assertEqual(shell.sent, [
            login.USER + b"\r", WRONG.encode() + b"\r",
            login.USER + b"\r", SECRET.encode() + b"\r", echo + b"\r",
        ])
        self.assertNotIn(SECRET.encode(), echo)
        self.assertNotIn(WRONG.encode(), echo)

    def test_pinned_util_linux_alternate_exact_retry_prompt_pairs(self):
        for retry, username_repeated in (
            ([b"\r\nLogin incorrect\r\nlogin: ", b"localzet-test\r\nPassword: "], True),
            ([b"\r\nPassword incorrect\r\nPassword: "], False),
        ):
            with self.subTest(retry=retry):
                shell = ScriptedTerminal(before_wrong() + retry + after_correct() + [proof() + b"\n"])
                probe(shell)
                self.assertEqual(shell.sent.count(login.USER + b"\r"), 1 + username_repeated)
                self.assertEqual(shell.sent.count(WRONG.encode() + b"\r"), 1)
                self.assertEqual(shell.sent.count(SECRET.encode() + b"\r"), 1)

    def test_ubuntu_russian_catalog_prompts_require_the_same_actual_proof(self):
        names = (b"localzet-test " + login.RU_PLAIN_LOGIN_PROMPT, login.RU_PLAIN_LOGIN_PROMPT)
        for retry, username_repeated in (
            ([b"\r\n" + login.RU_DENIED + b"\r\n" + names[0],
              login.USER + b"\r\n" + login.RU_PASSWORD_PROMPT], True),
            ([b"\r\n" + login.RU_DENIED + b"\r\n" + names[1],
              login.USER + b"\r\n" + login.RU_PASSWORD_PROMPT], True),
            ([b"\r\nPassword incorrect\r\n" + login.RU_PASSWORD_PROMPT], False),
        ):
            with self.subTest(retry=retry):
                # The UTF-8 lead byte can be split from the rest of the prompt.
                first = [login.GETTY_PROMPT, login.USER + b"\r\r\n" + login.RU_PASSWORD_PROMPT[:1],
                         login.RU_PASSWORD_PROMPT[1:]]
                shell = ScriptedTerminal(first + retry + after_correct() + [proof() + b"\r\n"])
                self.assertEqual(probe(shell), "ru")
                self.assertEqual(shell.sent.count(login.USER + b"\r"), 1 + username_repeated)
                self.assertEqual(shell.sent.count(WRONG.encode() + b"\r"), 1)
                self.assertEqual(shell.sent.count(SECRET.encode() + b"\r"), 1)

    def test_confusable_unanchored_or_decorated_prompt_never_sends_either_password(self):
        for prompt in (
            b"banner " + login.RU_PASSWORD_PROMPT,
            "Парoль: ".encode(),  # Latin o, visually confusable
            "Пароль:\u00a0".encode(),  # Non-ASCII space
            login.RU_PASSWORD_PROMPT + b"\x13",
            b"\x1b[31m" + login.RU_PASSWORD_PROMPT + b"\x1b[0m",
            b"\x1b[31mPassword: \x1b[0m",
            b"Password:  ",
            b"Password:\t",
        ):
            with self.subTest(prompt=prompt):
                shell = ScriptedTerminal([login.GETTY_PROMPT, login.USER + b"\r\n" + prompt])
                with self.assertRaisesRegex(login.TtyLoginRefused, "^tty-login-password-prompt-timeout$"):
                    probe(shell)
                self.assertEqual(shell.sent, [login.USER + b"\r"])

    def test_ambiguous_or_switching_password_prompt_never_reaches_real_token(self):
        first = [login.GETTY_PROMPT, login.USER + b"\r\n" + login.RU_PASSWORD_PROMPT]
        shell = ScriptedTerminal([
            login.GETTY_PROMPT, b"\r\n" + login.PASSWORD_PROMPT + b"\n" + login.RU_PASSWORD_PROMPT,
        ])
        with self.assertRaisesRegex(login.TtyLoginRefused, "ambiguous-password-prompt"):
            probe(shell)
        self.assertEqual(shell.sent, [login.USER + b"\r"])

        for bad in (
            b"\r\n" + login.RU_DENIED + b"\r\n" + login.GETTY_PROMPT,
            b"\r\nLogin incorrect\r\n" + login.RU_PLAIN_LOGIN_PROMPT,
            b"\r\n" + login.RU_DENIED + b"\r\n" + login.RU_PASSWORD_PROMPT,
            b"\r\nPassword incorrect\r\n" + login.PASSWORD_PROMPT,
        ):
            with self.subTest(bad=bad):
                shell = ScriptedTerminal(first + [bad])
                with self.assertRaisesRegex(login.TtyLoginRefused, "wrong-password-rejection-timeout") as caught:
                    probe(shell)
                self.assertEqual(shell.sent, [login.USER + b"\r", WRONG.encode() + b"\r"])
                self.assertEqual(caught.exception.observations, {"pam_prompt_language": "ru"})

        shell = ScriptedTerminal(first + [
            b"\r\n" + login.RU_DENIED + b"\r\n" + login.RU_PLAIN_LOGIN_PROMPT,
            login.USER + b"\r\n" + login.PASSWORD_PROMPT,
        ])
        with self.assertRaisesRegex(login.TtyLoginRefused, "password-language-changed") as caught:
            probe(shell)
        self.assertEqual(shell.sent, [login.USER + b"\r", WRONG.encode() + b"\r", login.USER + b"\r"])
        self.assertEqual(caught.exception.observations, {"pam_prompt_language": "ru"})

    def test_stock_timeout_diagnostic_certifies_neither_prompt_nor_password(self):
        body = (login.USER + b"\r\r\n" + login.RU_PASSWORD_PROMPT + login.STOCK_LOGIN_TIMEOUT +
                b"\r\n" + login.GETTY_PROMPT)
        # One read can include the whole expired prompt and the new getty. It
        # must not be interpreted as a live earlier password conversation.
        shell = ScriptedTerminal([login.GETTY_PROMPT, body])
        with self.assertRaisesRegex(login.TtyLoginRefused, "password-prompt-timeout") as caught:
            probe(shell)
        self.assertEqual(shell.sent, [login.USER + b"\r"])
        self.assertEqual(caught.exception.observations, {
            "username_echo": "complete-line", "terminal_eol": "mixed", "post_username_output": "login-prompt-reissued",
            "stock_login_timeout": "seen", "timed_out_prompt_language": "ru",
        })

    def test_wrong_password_accepted_precludes_real_token(self):
        shell = ScriptedTerminal(before_wrong() + after_correct())
        with self.assertRaisesRegex(login.TtyLoginRefused, "^tty-login-premature-session$"):
            probe(shell)
        self.assertEqual(shell.sent, [login.USER + b"\r", WRONG.encode() + b"\r"])

    def test_only_exact_denial_followed_by_expected_retry_sends_real_token(self):
        for notice in (
            b"\r\nNot a Login incorrect\r\nlocalzet-test login: ",
            b"\r\nLogin incorrect (message only)\r\nlocalzet-test login: ",
            b"\r\nLogin incorrect\r\nPassword: ",
            b"\r\nPassword incorrect\r\nlocalzet-test login: ",
            b"\r\nLogin incorrect\r\nLogin incorrect\r\nlocalzet-test login: ",
            b"\r\nlocalzet-test login: ",
        ):
            with self.subTest(notice=notice):
                shell = ScriptedTerminal(before_wrong() + [notice])
                with self.assertRaisesRegex(login.TtyLoginRefused, "wrong-password-rejection-timeout"):
                    probe(shell)
                self.assertEqual(shell.sent, [login.USER + b"\r", WRONG.encode() + b"\r"])

    def test_password_text_or_stale_complete_line_does_not_send_token(self):
        for output in (b"banner Password: ", b"\r\nPassword: \r\nwarning text"):
            with self.subTest(output=output):
                shell = ScriptedTerminal([login.GETTY_PROMPT, output])
                with self.assertRaisesRegex(login.TtyLoginRefused, "^tty-login-password-prompt-timeout$"):
                    probe(shell)
                self.assertEqual(shell.sent, [login.USER + b"\r"])

    def test_first_password_timeout_exports_only_fixed_transport_shapes(self):
        for chunks, echo, eol, output in (
            ([], "absent", "absent", "none"),
            ([b"loc", b"alzet"], "partial", "absent", "echo-only"),
            ([login.USER], "complete-no-eol", "absent", "echo-only"),
            ([login.USER + b"\r", b"\r\n"], "complete-line", "mixed", "echo-only"),
            ([login.USER + b"\nPassword:"], "complete-line", "lf", "password-no-trailing-space"),
            ([login.USER + b"\r\n\tPassword: "], "complete-line", "crlf", "password-horizontal-spacing"),
            ([login.USER + b"Password: "], "complete-joined", "absent", "password-joined-to-echo"),
            ([login.USER + b"\r\nPassword: \x13"], "complete-line", "crlf", "password-with-control"),
            ([login.USER + b"\r\nPassword: \r\n"], "complete-line", "crlf", "completed-password-line"),
            ([login.USER + b"\r\n" + login.GETTY_PROMPT], "complete-line", "crlf", "login-prompt-reissued"),
            ([login.USER + b"\r\nLogin incorrect\r\n"], "complete-line", "crlf", "unexpected-denial"),
            ([b"private-unrelated-banner\r\n"], "absent", "crlf", "other"),
        ):
            with self.subTest(echo=echo, eol=eol, output=output):
                shell = ScriptedTerminal([login.GETTY_PROMPT, *chunks])
                with self.assertRaisesRegex(login.TtyLoginRefused, "^tty-login-password-prompt-timeout$") as caught:
                    probe(shell)
                self.assertEqual(shell.sent, [login.USER + b"\r"])
                self.assertEqual(caught.exception.observations, {
                    "username_echo": echo, "terminal_eol": eol, "post_username_output": output,
                })
                private_markers = ("private-unrelated-banner", login.USER.decode(), "Password:", WRONG, SECRET)
                summary = json.dumps(caught.exception.observations)
                self.assertFalse(any(value in summary for value in private_markers))

    def test_refused_real_password_does_not_send_shell_input(self):
        shell = ScriptedTerminal(before_wrong() + [
            b"\r\nPassword incorrect\r\nPassword: ",
            b"\r\nLogin incorrect\r\nlocalzet-test login: ",
        ])
        with self.assertRaisesRegex(login.TtyLoginRefused, "^tty-login-valid-password-refused$"):
            probe(shell)
        self.assertEqual(shell.sent, [login.USER + b"\r", WRONG.encode() + b"\r", SECRET.encode() + b"\r"])

    def test_credential_echo_is_a_fixed_error_without_any_raw_data(self):
        for stage, token in (
            (before_wrong(), WRONG.encode()),
            (before_wrong() + [b"\r\nPassword incorrect\r\nPassword: "], SECRET.encode()),
        ):
            shell = ScriptedTerminal(stage + [token[:5], token[5:] + b"\r\n"])
            with self.assertRaisesRegex(login.TtyLoginRefused, "^tty-login-unexpected-echo$"):
                probe(shell)

    def test_stale_nonce_duplicate_or_incomplete_witness_never_passes(self):
        success = before_wrong() + [b"\r\nPassword incorrect\r\nPassword: "] + after_correct()
        for candidate, pattern in (
            (proof(), "shell-proof-timeout"),
            (proof() + b"\n" + proof() + b"\n", "unexpected-shell-proof"),
            (login.PROOF_MARKER + b" " + b"0" * 32 + b"\n", "unexpected-shell-proof"),
            (b"wrapped " + proof() + b"\n", "shell-proof-timeout"),
            (login._shell_challenge(NONCE) + b"\r\n", "shell-proof-timeout"),
        ):
            with self.subTest(pattern=pattern):
                with self.assertRaisesRegex(login.TtyLoginRefused, pattern):
                    probe(ScriptedTerminal(success + [candidate]))

    def test_deadline_and_transcript_limit_bound_work(self):
        shell = ScriptedTerminal(before_wrong())
        with self.assertRaisesRegex(login.TtyLoginRefused, "username-prompt-timeout"):
            probe(shell, boot_deadline=time.monotonic() - 0.1)
        self.assertEqual(shell.sent, [])
        oversized = ScriptedTerminal([b"x" * 4096] * 17)
        with self.assertRaisesRegex(login.TtyLoginRefused, "output-limit"):
            probe(oversized)
        self.assertEqual(oversized.sent, [])

    def test_rejects_nonfixture_before_any_serial_io(self):
        shell = ScriptedTerminal([])
        with self.assertRaisesRegex(login.TtyLoginRefused, "^tty-login-invalid-fixture$"):
            login.prove_tty_password(shell, "not-a-fixture", boot_deadline=time.monotonic() + 10)
        self.assertEqual(shell.sent, [])

    def test_private_socket_backend_has_no_logging_or_network(self):
        root = Path("/tmp/localzet-detached-example")
        private = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=os.getuid())
        with patch.object(Path, "lstat", return_value=private), \
                patch.object(Path, "exists", return_value=False), \
                patch.object(Path, "is_symlink", return_value=False):
            args = login.tty_login_args(root)
        self.assertIn("socket,id=offline-tty-login,path=/tmp/localzet-detached-example/tty-login.sock,"
                      "server=on,wait=off", args)
        self.assertIn("chardev:offline-tty-login", args)
        self.assertIn("name=org.localzet.offline-tty-login", " ".join(args))
        self.assertFalse(any(token in " ".join(args) for token in ("logfile", ",mux=", ",telnet=", ",host=")))
        for replacement in (
            SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=os.getuid()),
            SimpleNamespace(st_mode=stat.S_IFLNK | 0o700, st_uid=os.getuid()),
            SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=os.getuid() + 1),
        ):
            with patch.object(Path, "lstat", return_value=replacement):
                with self.assertRaisesRegex(login.TtyLoginRefused, "^tty-login-nonprivate-socket$"):
                    login.tty_login_args(root)


if __name__ == "__main__":
    unittest.main()
