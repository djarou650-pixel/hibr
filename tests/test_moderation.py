"""Comment moderation: admin role, ban/unban, reports.

Run: python -m unittest tests.test_moderation -v
No network; email is dev-echo/unconfigured.
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="hibr-moderation-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ["HIBR_EMAIL_DEV_ECHO"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
os.environ.pop("HIBR_ADMIN_USERNAME", None)
for _k in list(os.environ):
    if _k.startswith("HIBR_SMTP_") or _k.startswith("HIBR_BREVO"):
        del os.environ[_k]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import inspect  # noqa: E402

from app import asq, auth, models  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()

COMMENTS = "/api/manga/asq:one-piece/comments"


def reset():
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())
    asq.clear_cache()


def seed():
    with session_scope() as s:
        s.add(models.Manga(id="asq:one-piece", title="ون بيس", source="asq"))


class ModerationTests(unittest.TestCase):
    def setUp(self):
        reset()
        seed()
        os.environ.pop("HIBR_ADMIN_USERNAME", None)
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        os.environ.pop("HIBR_ADMIN_USERNAME", None)
        self.client.__exit__(None, None, None)

    def register(self, username, password="password123"):
        r = self.client.post("/api/auth/register", json={
            "username": username, "password": password,
            "email": f"{username}@gmail.com"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def login(self, username, password="password123"):
        return self.client.post("/api/auth/login", json={
            "username": username, "password": password})

    @staticmethod
    def headers(token):
        return {"Authorization": f"Bearer {token}"}

    def post_comment(self, token, body="تعليق"):
        r = self.client.post(COMMENTS, json={"body": body},
                             headers=self.headers(token))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # -- admin determination ----------------------------------------------
    def test_first_user_is_admin_env_user_is_admin_case_insensitive(self):
        first = self.register("owner1")     # first account (claimed legacy)
        second = self.register("reader2")
        self.assertTrue(first["user"]["is_admin"])
        self.assertFalse(second["user"]["is_admin"])
        me = self.client.get("/api/auth/me",
                             headers=self.headers(first["token"])).json()["user"]
        self.assertTrue(me["is_admin"])
        profile = self.client.get(
            "/api/me/profile", headers=self.headers(second["token"])).json()
        self.assertFalse(profile["user"]["is_admin"])

        # Env var names the second user (case-insensitive) -> also admin,
        # first account stays admin (OR rule).
        os.environ["HIBR_ADMIN_USERNAME"] = "READER2"
        me2 = self.client.get("/api/auth/me",
                              headers=self.headers(second["token"])).json()["user"]
        self.assertTrue(me2["is_admin"])
        profile2 = self.client.get(
            "/api/me/profile", headers=self.headers(second["token"])).json()
        self.assertTrue(profile2["user"]["is_admin"])
        me1 = self.client.get("/api/auth/me",
                              headers=self.headers(first["token"])).json()["user"]
        self.assertTrue(me1["is_admin"])

        # Env pointing elsewhere: second loses admin, first keeps it.
        os.environ["HIBR_ADMIN_USERNAME"] = "someone-else"
        me2 = self.client.get("/api/auth/me",
                              headers=self.headers(second["token"])).json()["user"]
        self.assertFalse(me2["is_admin"])
        with session_scope() as s:
            u1 = s.query(models.User).filter_by(username="owner1").one()
            u2 = s.query(models.User).filter_by(username="reader2").one()
            self.assertTrue(auth.is_admin(s, u1))
            self.assertFalse(auth.is_admin(s, u2))
            self.assertTrue(auth.is_admin(
                s, u2, environ={"HIBR_ADMIN_USERNAME": "Reader2"}))
            self.assertFalse(auth.is_admin(s, None))

    def test_schema_has_ban_columns_and_reports_table(self):
        insp = inspect(engine)
        user_cols = {c["name"] for c in insp.get_columns("users")}
        self.assertTrue({"is_banned", "banned_at", "ban_reason"} <= user_cols)
        self.assertIn("comment_reports", insp.get_table_names())

    # -- permissions --------------------------------------------------------
    def test_non_admin_and_guest_forbidden_from_admin_endpoints(self):
        self.register("owner1")
        second = self.register("reader2")
        third = self.register("reader3")
        h = self.headers(second["token"])
        self.assertEqual(self.client.get("/api/admin/reports").status_code, 401)
        self.assertEqual(
            self.client.get("/api/admin/reports", headers=h).status_code, 403)
        self.assertEqual(self.client.post(
            f"/api/admin/users/{third['user']['id']}/ban",
            json={}, headers=h).status_code, 403)
        self.assertEqual(self.client.post(
            f"/api/admin/users/{third['user']['id']}/unban",
            json={}, headers=h).status_code, 403)
        self.assertEqual(self.client.post(
            "/api/admin/reports/1/resolve",
            json={"action": "dismiss"}, headers=h).status_code, 403)

    def test_admin_deletes_any_comment_author_own_stranger_cannot(self):
        admin = self.register("owner1")
        author = self.register("author2")
        stranger = self.register("stranger3")
        comment = self.post_comment(author["token"], "تعليق سيئ")
        self.assertFalse(comment["can_report"])  # own comment
        listed = self.client.get(
            COMMENTS, headers=self.headers(stranger["token"])).json()
        self.assertTrue(listed["items"][0]["can_report"])
        self.assertFalse(listed["items"][0]["can_delete"])
        listed_admin = self.client.get(
            COMMENTS, headers=self.headers(admin["token"])).json()
        self.assertTrue(listed_admin["items"][0]["can_delete"])
        self.assertFalse(listed_admin["items"][0]["user"]["is_admin"])
        # stranger cannot, admin can
        self.assertEqual(self.client.delete(
            f"/api/comments/{comment['id']}",
            headers=self.headers(stranger["token"])).status_code, 403)
        self.assertEqual(self.client.delete(
            f"/api/comments/{comment['id']}",
            headers=self.headers(admin["token"])).status_code, 200)
        self.assertEqual(self.client.get(COMMENTS).json()["total"], 0)
        # author still deletes their own
        own = self.post_comment(author["token"], "تعليقي")
        self.assertEqual(self.client.delete(
            f"/api/comments/{own['id']}",
            headers=self.headers(author["token"])).status_code, 200)

    # -- ban / unban ---------------------------------------------------------
    def test_ban_blocks_login_comment_and_sessions_unban_restores(self):
        admin = self.register("owner1")
        troll = self.register("troll2")
        ha, ht = self.headers(admin["token"]), self.headers(troll["token"])
        self.post_comment(troll["token"], "قبل الحظر")

        r = self.client.post(f"/api/admin/users/{troll['user']['id']}/ban",
                             json={"reason": "إساءة متكررة"}, headers=ha)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["user"]["is_banned"])
        self.assertEqual(r.json()["user"]["ban_reason"], "إساءة متكررة")
        self.assertIsNotNone(r.json()["user"]["banned_at"])

        # existing session is dead
        me = self.client.get("/api/auth/me", headers=ht).json()
        self.assertIsNone(me["user"])
        self.assertEqual(self.client.post(
            COMMENTS, json={"body": "بعد الحظر"}, headers=ht).status_code, 401)
        with session_scope() as s:
            self.assertEqual(s.query(models.UserSession).filter_by(
                user_id=troll["user"]["id"]).count(), 0)
            # even a manually minted session resolves to nobody while banned
            user = s.get(models.User, troll["user"]["id"])
            forged = auth.create_session(s, user)
        self.assertEqual(self.client.post(
            COMMENTS, json={"body": "محاولة"}, 
            headers=self.headers(forged)).status_code, 401)

        # login blocked with a clear Arabic message + reason; wrong
        # password still gets the generic error (no state leak)
        bad_pw = self.login("troll2", password="wrong-password")
        self.assertEqual(bad_pw.status_code, 401)
        blocked = self.login("troll2")
        self.assertEqual(blocked.status_code, 403, blocked.text)
        self.assertIn("محظور", blocked.json()["detail"])
        self.assertIn("إساءة متكررة", blocked.json()["detail"])

        # comment list marks the author banned for the admin UI
        listed = self.client.get(COMMENTS, headers=ha).json()
        self.assertTrue(listed["items"][0]["user"]["is_banned"])

        # unban restores login + commenting
        r = self.client.post(f"/api/admin/users/{troll['user']['id']}/unban",
                             json={}, headers=ha)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["user"]["is_banned"])
        self.assertIsNone(r.json()["user"]["ban_reason"])
        again = self.login("troll2")
        self.assertEqual(again.status_code, 200, again.text)
        self.post_comment(again.json()["token"], "عدت بأدب")

    def test_cannot_ban_self_or_other_admin_or_missing_user(self):
        admin = self.register("owner1")
        second = self.register("reader2")
        ha = self.headers(admin["token"])
        self.assertEqual(self.client.post(
            f"/api/admin/users/{admin['user']['id']}/ban",
            json={}, headers=ha).status_code, 400)
        self.assertEqual(self.client.post(
            "/api/admin/users/99999/ban", json={}, headers=ha).status_code, 404)
        # second becomes admin via env -> cannot be banned by first admin
        os.environ["HIBR_ADMIN_USERNAME"] = "reader2"
        self.assertEqual(self.client.post(
            f"/api/admin/users/{second['user']['id']}/ban",
            json={}, headers=ha).status_code, 403)

    def test_owner_reset_lifts_ban(self):
        self.register("owner1")
        troll = self.register("troll2")
        with session_scope() as s:
            user = s.get(models.User, troll["user"]["id"])
            user.is_banned = True
            user.ban_reason = "حظر يدوي"
            s.flush()
            applied = auth.apply_owner_reset(s, environ={
                "HIBR_OWNER_RESET_USERNAME": "troll2",
                "HIBR_OWNER_RESET_PASSWORD": "new-password-123"})
            self.assertTrue(applied)
            self.assertFalse(s.get(models.User, troll["user"]["id"]).is_banned)
        self.assertEqual(
            self.login("troll2", password="new-password-123").status_code, 200)

    # -- reports -------------------------------------------------------------
    def test_report_dedupe_own_comment_and_guest(self):
        self.register("owner1")
        author = self.register("author2")
        reporter = self.register("reporter3")
        other = self.register("reporter4")
        comment = self.post_comment(author["token"], "تعليق مُبلَّغ عنه")
        url = f"/api/comments/{comment['id']}/report"
        self.assertEqual(self.client.post(url, json={}).status_code, 401)
        self.assertEqual(self.client.post(
            url, json={}, headers=self.headers(author["token"])).status_code, 400)
        self.assertEqual(self.client.post(
            "/api/comments/99999/report", json={},
            headers=self.headers(reporter["token"])).status_code, 404)

        r = self.client.post(url, json={"reason": "ألفاظ مسيئة"},
                             headers=self.headers(reporter["token"]))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["already_reported"])
        again = self.client.post(url, json={"reason": "مرة أخرى"},
                                 headers=self.headers(reporter["token"]))
        self.assertEqual(again.status_code, 200)
        self.assertTrue(again.json()["already_reported"])
        self.assertEqual(again.json()["report_id"], r.json()["report_id"])
        # a different reporter is a separate report
        r2 = self.client.post(url, json={},
                              headers=self.headers(other["token"]))
        self.assertFalse(r2.json()["already_reported"])
        with session_scope() as s:
            rows = s.query(models.CommentReport).all()
            self.assertEqual(len(rows), 2)
            self.assertEqual({row.reason for row in rows},
                             {"ألفاظ مسيئة", None})
            self.assertTrue(all(row.status == "pending" for row in rows))

    def test_admin_reports_list_and_resolve_dismiss_and_delete(self):
        admin = self.register("owner1")
        author = self.register("author2")
        reporter = self.register("reporter3")
        ha = self.headers(admin["token"])
        c1 = self.post_comment(author["token"], "تعليق أول")
        c2 = self.post_comment(author["token"], "تعليق ثانٍ")
        hr = self.headers(reporter["token"])
        rep1 = self.client.post(f"/api/comments/{c1['id']}/report",
                                json={"reason": "سبب أول"}, headers=hr).json()
        rep2 = self.client.post(f"/api/comments/{c2['id']}/report",
                                json={}, headers=hr).json()

        listed = self.client.get("/api/admin/reports", headers=ha).json()
        self.assertEqual(listed["total"], 2)
        by_id = {item["id"]: item for item in listed["items"]}
        item = by_id[rep1["report_id"]]
        self.assertEqual(item["reason"], "سبب أول")
        self.assertEqual(item["reporter"]["username"], "reporter3")
        self.assertEqual(item["comment"]["body"], "تعليق أول")
        self.assertEqual(item["comment"]["author"]["username"], "author2")
        self.assertEqual(item["comment"]["manga_id"], "asq:one-piece")

        # invalid action, then dismiss
        self.assertEqual(self.client.post(
            f"/api/admin/reports/{rep1['report_id']}/resolve",
            json={"action": "explode"}, headers=ha).status_code, 400)
        r = self.client.post(f"/api/admin/reports/{rep1['report_id']}/resolve",
                             json={"action": "dismiss"}, headers=ha)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["comment_deleted"])
        # re-resolving is a conflict; comment survives a dismissal
        self.assertEqual(self.client.post(
            f"/api/admin/reports/{rep1['report_id']}/resolve",
            json={"action": "dismiss"}, headers=ha).status_code, 409)
        listed = self.client.get("/api/admin/reports", headers=ha).json()
        self.assertEqual([i["id"] for i in listed["items"]],
                         [rep2["report_id"]])
        self.assertEqual(self.client.get(COMMENTS).json()["total"], 2)
        # dismissed report cannot be re-filed by the same reporter
        refile = self.client.post(f"/api/comments/{c1['id']}/report",
                                  json={}, headers=hr).json()
        self.assertTrue(refile["already_reported"])

        # delete-comment resolution removes comment + its reports
        r = self.client.post(f"/api/admin/reports/{rep2['report_id']}/resolve",
                             json={"action": "delete_comment"}, headers=ha)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["comment_deleted"])
        remaining = self.client.get(COMMENTS).json()
        self.assertEqual([i["id"] for i in remaining["items"]], [c1["id"]])
        self.assertEqual(
            self.client.get("/api/admin/reports", headers=ha).json()["total"], 0)
        with session_scope() as s:
            self.assertEqual(
                s.query(models.CommentReport).filter_by(
                    comment_id=c2["id"]).count(), 0)


if __name__ == "__main__":
    unittest.main()
