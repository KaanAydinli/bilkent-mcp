import asyncio
import base64
import os
import stat
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from bilkent_mcp import cli, store


class FakeKeychain:
    """Stands in for keyring's macOS backend: text values by (service, account)."""

    def __init__(self):
        self.items = {}

    def get_password(self, service, account):
        return self.items.get((service, account))

    def set_password(self, service, account, value):
        assert isinstance(value, str)
        self.items[service, account] = value

    def delete_password(self, service, account):
        del self.items[service, account]


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.files = store.Location(store.FileKey(root / "data/secret.key"), root / "config/credentials")
        self.keychain = FakeKeychain()
        self.mac = store.Location(store.KeychainKey(self.keychain), root / "mac/credentials")
        self.login = store.Login("22000000", "srs pässword", "k@ug.bilkent.edu.tr", "mail\0pw")

    def tearDown(self):
        self.tmp.cleanup()

    def test_file_key_round_trip_permissions_and_forget(self):
        loc = self.files
        self.assertIsNone(store.load(loc))
        store.save(self.login, loc)
        raw = loc.credentials.read_bytes()
        self.assertNotIn("pässword".encode(), raw)
        self.assertNotIn(b"22000000", raw)
        for path in (loc.key.path, loc.credentials):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(store.load(loc), self.login)

        key_before = loc.key.path.read_bytes()
        store.save(self.login, loc)
        self.assertEqual(loc.key.path.read_bytes(), key_before)
        self.assertNotEqual(loc.credentials.read_bytes(), raw)

        self.assertTrue(store.forget(loc))
        self.assertIsNone(store.load(loc))
        self.assertFalse(store.forget(loc))

    def test_keychain_key_round_trip_and_forget(self):
        loc = self.mac
        store.save(self.login, loc)
        stored = self.keychain.items[store.KEYCHAIN_SERVICE, store.KEYCHAIN_ACCOUNT]
        self.assertEqual(len(base64.b64decode(stored)), 32)
        self.assertFalse(any(p.name == "secret.key" for p in Path(self.tmp.name).rglob("*")))
        self.assertEqual(store.load(loc), self.login)
        self.assertTrue(store.forget(loc))
        self.assertEqual(self.keychain.items, {})
        self.assertFalse(loc.credentials.exists())
        self.assertFalse(store.forget(loc))

    def test_tampering_or_missing_key_is_an_error(self):
        for loc in (self.files, self.mac):
            with self.subTest(key=str(loc.key)):
                store.save(self.login, loc)
                data = bytearray(loc.credentials.read_bytes())
                data[-1] ^= 1
                loc.credentials.write_bytes(bytes(data))
                with self.assertRaises(RuntimeError):
                    store.load(loc)
                loc.key.delete()
                with self.assertRaises(RuntimeError):
                    store.load(loc)

    def test_login_saved_by_0_1_0_moves_to_the_new_place(self):
        store.save(self.login, self.files)  # the 0.1.0 layout
        self.assertEqual(store.load(self.mac, legacy=self.files), self.login)
        self.assertFalse(self.files.credentials.exists())
        self.assertFalse(self.files.key.path.exists())
        self.assertEqual(store.load(self.mac), self.login)

    def test_explicit_location_never_touches_the_real_login(self):
        with patch.object(store, "legacy_location", side_effect=AssertionError("touched")):
            self.assertIsNone(store.load(self.files))
            self.assertFalse(store.forget(self.files))

    def test_default_locations_per_os(self):
        env = {"APPDATA": r"C:\Users\u\AppData\Roaming", "LOCALAPPDATA": r"C:\Users\u\AppData\Local",
               "XDG_CONFIG_HOME": "", "XDG_DATA_HOME": ""}
        with patch.dict(os.environ, env):
            mac = store.default_location("darwin")
            win = store.default_location("win32")
            linux = store.default_location("linux")
        self.assertIsInstance(mac.key, store.KeychainKey)
        self.assertEqual(mac.credentials, Path.home() / "Library/Application Support/bilkent-mcp/credentials")
        self.assertEqual(win.credentials, Path(env["APPDATA"]) / "bilkent-mcp/credentials")
        self.assertEqual(win.key.path, Path(env["LOCALAPPDATA"]) / "bilkent-mcp/secret.key")
        self.assertEqual(linux.credentials, Path.home() / ".config/bilkent-mcp/credentials")
        self.assertEqual(linux.key.path, Path.home() / ".local/share/bilkent-mcp/secret.key")
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x/conf", "XDG_DATA_HOME": "relative"}):
            linux = store.default_location("linux")
        self.assertEqual(linux.credentials, Path("/x/conf/bilkent-mcp/credentials"))
        self.assertEqual(linux.key.path, Path.home() / ".local/share/bilkent-mcp/secret.key")

    def test_webmail_paths_per_os(self):
        from bilkent_mcp import webmail_login
        self.assertIsNone(webmail_login.default_paths("darwin"))
        with patch.dict(os.environ, {"APPDATA": "/r", "LOCALAPPDATA": "/l"}):
            self.assertEqual(webmail_login.default_paths("win32"),
                             (Path("/l/webmail/secret.key"), Path("/r/webmail/credentials")))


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
