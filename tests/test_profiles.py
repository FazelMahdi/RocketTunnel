import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rockettunnel.profiles import (
    Profile,
    delete_profile,
    find_profile,
    parse_profile_source,
    save_profile,
)
from rockettunnel.cli import main


class ProfileImportTests(unittest.TestCase):
    def test_import_ssh_url(self):
        profile = parse_profile_source("ssh://alice@example.com:2222#Work%20server")
        self.assertEqual(profile, Profile("Work server", "example.com", "alice", 2222))

    def test_ssh_url_rejects_zero_port(self):
        with self.assertRaisesRegex(ValueError, "SSH port"):
            parse_profile_source("ssh://alice@example.com:0")

    def test_import_json_profile(self):
        profile = parse_profile_source(
            json.dumps(
                {
                    "name": "Office",
                    "host": "ssh.example.org",
                    "username": "alice",
                    "port": 2200,
                    "local_port": 1081,
                    "identity_file": "~/.ssh/id_ed25519",
                }
            )
        )
        self.assertEqual(profile.local_port, 1081)
        self.assertEqual(profile.identity_file, "~/.ssh/id_ed25519")

    def test_reject_ssh_url_password(self):
        with self.assertRaisesRegex(ValueError, "Passwords"):
            parse_profile_source("ssh://alice:" + "pass" + "@example.com")

    def test_reject_untrusted_share_domain(self):
        with self.assertRaisesRegex(ValueError, "rcktnl.site"):
            parse_profile_source("https://attacker.example/share")

    def test_save_find_and_delete_profile(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            profile = Profile("Test", "example.com", "alice")
            path = save_profile(profile, temp_dir)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(Path(temp_dir).stat().st_mode & 0o777, 0o700)
            self.assertEqual(find_profile("test", temp_dir), profile)
            with self.assertRaisesRegex(ValueError, "already exists"):
                save_profile(profile, temp_dir)
            delete_profile("Test", temp_dir)
            with self.assertRaisesRegex(ValueError, "No profile"):
                find_profile("Test", temp_dir)

    def test_fetch_share_response_as_ssh_url(self):
        with patch("rockettunnel.profiles._fetch_share_url", return_value="ssh://alice@example.net:2222#Saved"):
            profile = parse_profile_source("https://rcktnl.site/i/example")
        self.assertEqual(profile, Profile("Saved", "example.net", "alice", 2222))

    def test_fetch_share_response_as_json(self):
        share = json.dumps({"name": "Shared", "host": "example.net", "username": "alice"})
        with patch("rockettunnel.profiles._fetch_share_url", return_value=share):
            profile = parse_profile_source("https://rcktnl.site/i/example")
        self.assertEqual(profile, Profile("Shared", "example.net", "alice"))

    def test_reject_invalid_profile_host_and_ports(self):
        for data in (
            {"name": "bad", "host": "-option", "username": "alice"},
            {"name": "bad", "host": "host.example", "username": "alice", "port": 0},
            {"name": "bad", "host": "host.example", "username": "alice", "local_port": 65536},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                Profile.from_mapping(data)

    def test_reject_unsupported_protocol(self):
        with self.assertRaisesRegex(ValueError, "Unsupported tunnel protocol"):
            Profile.from_mapping(
                {"name": "TLS", "host": "host.example", "username": "alice", "protocol": "ssh-tls"}
            )

    def test_connect_runs_openssh_with_loopback_socks_forward(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            save_profile(Profile("Test", "example.com", "alice", port=2222, local_port=1081), temp_dir)
            with patch(
                "rockettunnel.cli.find_profile", return_value=find_profile("Test", temp_dir)
            ):
                with patch("rockettunnel.cli.shutil.which", return_value="/usr/bin/ssh"):
                    with patch("rockettunnel.cli.subprocess.call", return_value=0) as call:
                        self.assertEqual(main(["connect", "Test"]), 0)
        command = call.call_args.args[0]
        self.assertIn("127.0.0.1:1081", command)
        self.assertIn("2222", command)
        self.assertEqual(command[-1], "example.com")


if __name__ == "__main__":
    unittest.main()
