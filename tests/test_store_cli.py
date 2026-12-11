import asyncio
import os
import stat
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from bilkent_mcp import cli, store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.key = Path(self.tmp.name, "data/secret.key")
        self.creds = Path(self.tmp.name, "config/credentials")

    def tearDown(self):
        self.tmp.cleanup()

    def test_round_trip_permissions_and_forget(self):
        login = store.Login("22000000", "srs pässword", "k@ug.bilkent.edu.tr", "mail\0pw")
        self.assertIsNone(store.load(self.key, self.creds))
        store.save(login, self.key, self.creds)
        raw = self.creds.read_bytes()
        self.assertNotIn(b"pss", raw.replace("ä".encode(), b""))
        self.assertNotIn(b"22000000", raw)
        for path in (self.key, self.creds):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(store.load(self.key, self.creds), login)

        key_before = self.key.read_bytes()
        store.save(login, self.key, self.creds)
        self.assertEqual(self.key.read_bytes(), key_before)
        self.assertNotEqual(self.creds.read_bytes(), raw)

        self.assertTrue(store.forget(self.key, self.creds))
        self.assertIsNone(store.load(self.key, self.creds))
        self.assertFalse(store.forget(self.key, self.creds))

    def test_tampering_or_missing_key_is_an_error(self):
        store.save(store.Login("1", "2", "3", "4"), self.key, self.creds)
        data = bytearray(self.creds.read_bytes())
        data[-1] ^= 1
        self.creds.write_bytes(bytes(data))
        with self.assertRaises(RuntimeError):
            store.load(self.key, self.creds)
        self.key.unlink()
        with self.assertRaises(RuntimeError):
            store.load(self.key, self.creds)


SAVED = store.Login("22000000", "saved-srs", "k@ug.bilkent.edu.tr", "saved-mail")


class ResolveTests(unittest.TestCase):
    def resolve(self, saved=SAVED, webmail=None, env=None, id=None, mail=None, prompts=()):
        answers = iter(prompts)
        with patch.object(store, "load", return_value=saved), \
                patch.object(cli.webmail_login, "load", return_value=webmail), \
                patch.dict(os.environ, env or {}, clear=False), \
                patch.object(cli, "getpass", lambda p: next(answers)), \
                patch("builtins.input", lambda p: next(answers)):
            for name in ("BILKENT_SRS_PASSWORD", "BILKENT_MAIL_PASSWORD"):
                if name not in (env or {}):
                    os.environ.pop(name, None)
            return cli.resolve(Namespace(id=id, mail=mail))

    def test_saved_login_needs_no_prompt(self):
        self.assertEqual(self.resolve(), SAVED)

    def test_args_override_and_saved_passwords_only_match_their_owner(self):
        got = self.resolve(id="22999999", mail="other@bilkent.edu.tr", prompts=["new-srs", "new-mail"])
        self.assertEqual(got, store.Login("22999999", "new-srs", "other@bilkent.edu.tr", "new-mail"))

    def test_env_passwords_win(self):
        got = self.resolve(env={"BILKENT_SRS_PASSWORD": "e1", "BILKENT_MAIL_PASSWORD": "e2"})
        self.assertEqual((got.srs_password, got.mail_password), ("e1", "e2"))

    def test_webmail_login_fills_mail_when_nothing_saved(self):
        got = self.resolve(saved=None, webmail=("w@ug.bilkent.edu.tr", "wpw"), id="22000000", prompts=["srs"])
        self.assertEqual(got, store.Login("22000000", "srs", "w@ug.bilkent.edu.tr", "wpw"))

    def test_nothing_saved_prompts_for_everything(self):
        got = self.resolve(saved=None, prompts=["22000000", "srs", "k@b", "mpw"])
        self.assertEqual(got, store.Login("22000000", "srs", "k@b", "mpw"))


class LoginCommandTests(unittest.TestCase):
    def test_login_saves_only_after_successful_sign_in(self):
        args = Namespace(id=None, mail=None, imap_host="x", code_timeout=1)
        with patch.object(cli, "sign_in", side_effect=RuntimeError("rejected")), \
                patch.object(store, "save") as save:
            with self.assertRaises(RuntimeError):
                cli.cmd_login(args)
            save.assert_not_called()
        with patch.object(cli, "sign_in", return_value=SAVED), patch.object(store, "save") as save:
            cli.cmd_login(args)
            save.assert_called_once_with(SAVED)


class ServerTests(unittest.TestCase):
    def test_tools_are_registered(self):
        from bilkent_mcp.server import mcp
        names = {t.name for t in asyncio.run(mcp.list_tools())}
        self.assertEqual(names, {"bilkent_status", "srs_profile", "srs_page", "mail_folders",
                                 "mail_recent", "mail_search", "mail_read"})

    def test_status_without_login_gives_the_command(self):
        from bilkent_mcp import server
        with patch.object(store, "load", return_value=None):
            status = server.bilkent_status()
        self.assertFalse(status["logged_in"])
        self.assertIn(" login --id <student-id> --mail ", status["login_command"])
        with patch.object(store, "load", return_value=SAVED):
            status = server.bilkent_status()
        self.assertEqual((status["student_id"], status["mail"]), (SAVED.student_id, SAVED.mail))
        self.assertNotIn("saved-srs", str(status))
        self.assertNotIn("saved-mail", str(status))

    def test_login_without_terminal_stops_cleanly(self):
        with patch.object(store, "load", return_value=None), \
                patch.object(cli.webmail_login, "load", return_value=None), \
                patch("builtins.input", side_effect=EOFError):
            self.assertEqual(cli.main(["check"]), 1)


if __name__ == "__main__":
    unittest.main()
