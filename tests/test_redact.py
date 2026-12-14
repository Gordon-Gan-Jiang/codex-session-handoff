import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import support  # noqa: F401,E402

from session_handoff.redact import redact  # noqa: E402


class RedactTest(unittest.TestCase):
    def test_openai_key(self):
        self.assertNotIn("sk-ABCDEFGHIJKLMNOPQRSTUV1234", redact("key sk-ABCDEFGHIJKLMNOPQRSTUV1234"))

    def test_bearer(self):
        self.assertNotIn("abcdefghijklmnop12345", redact("Authorization: Bearer abcdefghijklmnop12345"))

    def test_assign_secret(self):
        self.assertNotIn("supersecretvalue123", redact("token=supersecretvalue123"))
        self.assertNotIn("hunter2hunter2", redact("password: hunter2hunter2"))

    def test_private_key_block(self):
        text = "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----"
        self.assertNotIn("MIIabc", redact(text))

    def test_normal_phrase_untouched(self):
        self.assertEqual(redact("please reset your password"), "please reset your password")

    def test_empty(self):
        self.assertEqual(redact(""), "")

    def test_real_world_secret_formats(self):
        cases = [
            ("OPENAI_API_KEY=abcdef1234567890", "abcdef1234567890"),
            ("DB_PASSWORD=hunter2hunter2", "hunter2hunter2"),
            ("Cookie: sessionid=abcdef1234567890", "abcdef1234567890"),
            ("Authorization: Basic dXNlcjpwYXNzd29yZA==", "dXNlcjpwYXNzd29yZA=="),
            ("github_pat_ABCDEFGHIJKLMNOPQRSTUV1234567890", "github_pat_"),
            ("glpat-ABCDEFGHIJKLMNOPQRSTUV", "glpat-"),
            ("AWS_SECRET_ACCESS_KEY=abcdefghijklmnopqrstuvwxyz123456", "abcdefghijklmnopqrstuvwxyz123456"),
            ('{"token": "supersecretvalue123"}', "supersecretvalue123"),
            ('{"api_key":"abcdef1234567890"}', "abcdef1234567890"),
            ('password = "my secret pass"', "my secret pass"),
            ("https://user:password@example.com/x", "user:password"),
        ]
        for text, secret in cases:
            with self.subTest(text=text):
                self.assertNotIn(secret, redact(text))


if __name__ == "__main__":
    unittest.main()
