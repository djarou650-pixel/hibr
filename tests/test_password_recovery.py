"""Password recovery: email reset code + owner env reset. No network.

Run: python -m unittest tests.test_password_recovery -v
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-recovery-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ["HIBR_EMAIL_DEV_ECHO"] = "1"
for _k in list(os.environ):
    if _k.startswith(("HIBR_SMTP_", "HIBR_OWNER_RESET_")) or _k == "HIBR_ACCESS_PIN":
        del os.environ[_k]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, mailer, models  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()


def reset():
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())


class PasswordRecoveryTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def register_verified(self, username="dix17", password="oldpassword1"):
        r = self.client.post("/api/auth/register", json={
            "username": username, "password": password,
            "email": f"{username}@gmail.com"})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        h = {"Authorization": f"Bearer {data['token']}"}
        code = data["email_verification"]["dev_code"]
        ok = self.client.post("/api/auth/verify-email", json={"code": code}, headers=h)
        self.assertTrue(ok.json()["user"]["email_verified"])
        return data

    def login(self, identifier, password):
        return self.client.post("/api/auth/login", json={
            "username": identifier, "password": password})

    def test_forgot_and_reset_by_email_code(self):
        data = self.register_verified()
        with mock.patch.object(mailer, "send_password_reset_code",
                               return_value=(True, None)) as send:
            r = self.client.post("/api/auth/forgot-password",
                                 json={"identifier": "dix17"})
        self.assertEqual(r.status_code, 200, r.text)
        send.assert_called_once()
        code = send.call_args.args[2]
        self.assertEqual(len(code), 6)
        # wrong code and short password rejected
        bad = self.client.post("/api/auth/reset-password", json={
            "identifier": "dix17", "code": "000000" if code != "000000" else "111111",
            "new_password": "newpassword1"})
        self.assertEqual(bad.status_code, 400)
        short = self.client.post("/api/auth/reset-password", json={
            "identifier": "dix17", "code": code, "new_password": "short"})
        self.assertEqual(short.status_code, 400)
        ok = self.client.post("/api/auth/reset-password", json={
            "identifier": "dix17@gmail.com", "code": code,
            "new_password": "newpassword1"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(self.login("dix17", "oldpassword1").status_code, 401)
        self.assertEqual(self.login("dix17", "newpassword1").status_code, 200)
        # old sessions revoked, code cannot be reused
        me = self.client.get("/api/auth/me",
                             headers={"Authorization": f"Bearer {data['token']}"})
        self.assertIsNone(me.json()["user"])
        reuse = self.client.post("/api/auth/reset-password", json={
            "identifier": "dix17", "code": code, "new_password": "anotherpass1"})
        self.assertEqual(reuse.status_code, 400)

    def test_forgot_is_generic_and_unverified_gets_no_code(self):
        # account without email (legacy) + unknown identifier: same response
        with session_scope() as s:
            s.add(models.User(username="legacy",
                              password_hash=auth.hash_password("oldpassword1")))
        responses = []
        with mock.patch.object(mailer, "send_password_reset_code") as send:
            for identifier in ("legacy", "nosuchuser", "ghost@gmail.com", ""):
                r = self.client.post("/api/auth/forgot-password",
                                     json={"identifier": identifier})
                self.assertEqual(r.status_code, 200, r.text)
                responses.append(r.json())
            send.assert_not_called()
        self.assertTrue(all(r == responses[0] for r in responses))
        self.assertNotIn("dev_code", responses[0])
        # unverified email also gets nothing, same generic answer
        self.client.post("/api/auth/register", json={
            "username": "unverified", "password": "oldpassword1",
            "email": "unverified@gmail.com"})
        with mock.patch.object(mailer, "send_password_reset_code") as send:
            r = self.client.post("/api/auth/forgot-password",
                                 json={"identifier": "unverified"})
            send.assert_not_called()
        self.assertEqual(r.json(), responses[0])
        # reset attempt for unknown account: generic error
        r = self.client.post("/api/auth/reset-password", json={
            "identifier": "legacy", "code": "123456",
            "new_password": "newpassword1"})
        self.assertEqual(r.status_code, 400)

    def test_reset_code_is_not_a_verification_code(self):
        data = self.register_verified()
        r = self.client.post("/api/auth/forgot-password", json={"identifier": "dix17"})
        code = r.json()["dev_code"]  # dev echo only
        h = {"Authorization": f"Bearer {data['token']}"}
        # purpose isolation: reset code must not verify email and vice versa
        with session_scope() as s:
            user = s.query(models.User).filter_by(username="dix17").one()
            user.email_verified = False
        bad = self.client.post("/api/auth/verify-email", json={"code": code}, headers=h)
        self.assertEqual(bad.status_code, 400)

    def test_owner_env_reset(self):
        with session_scope() as s:
            user = models.User(username="dix17",
                               password_hash=auth.hash_password("oldpassword1"))
            s.add(user)
            s.flush()
            token = auth.create_session(s, user)
        env = {"HIBR_OWNER_RESET_USERNAME": "dix17",
               "HIBR_OWNER_RESET_PASSWORD": "ownernewpass1"}
        with session_scope() as s:
            with self.assertLogs("hibr.auth", level="WARNING") as logs:
                self.assertTrue(auth.apply_owner_reset(s, environ=env))
        joined = "\n".join(logs.output)
        self.assertIn("OWNER PASSWORD RESET APPLIED", joined)
        self.assertIn("REMOVE both variables", joined)
        self.assertNotIn("ownernewpass1", joined)  # never log the password
        self.assertEqual(self.login("dix17", "oldpassword1").status_code, 401)
        self.assertEqual(self.login("dix17", "ownernewpass1").status_code, 200)
        me = self.client.get("/api/auth/me",
                             headers={"Authorization": f"Bearer {token}"})
        self.assertIsNone(me.json()["user"])  # sessions revoked
        # incomplete / unknown / short-password vars: no change
        with session_scope() as s:
            self.assertFalse(auth.apply_owner_reset(s, environ={}))
            self.assertFalse(auth.apply_owner_reset(
                s, environ={"HIBR_OWNER_RESET_USERNAME": "dix17"}))
            self.assertFalse(auth.apply_owner_reset(s, environ={
                "HIBR_OWNER_RESET_USERNAME": "ghost",
                "HIBR_OWNER_RESET_PASSWORD": "ownernewpass1"}))
            self.assertFalse(auth.apply_owner_reset(s, environ={
                "HIBR_OWNER_RESET_USERNAME": "dix17",
                "HIBR_OWNER_RESET_PASSWORD": "short"}))
        self.assertEqual(self.login("dix17", "ownernewpass1").status_code, 200)


if __name__ == "__main__":
    unittest.main()
