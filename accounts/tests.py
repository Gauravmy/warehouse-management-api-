from rest_framework.test import APIClient, APITestCase

from .models import Role, User


class AuthTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user("boss", password="Boss-pass-123", role=Role.ADMIN)

    def login(self, username, password):
        return APIClient().post("/api/auth/login/", {"username": username, "password": password}, format="json")

    def test_login_returns_token_and_permissions(self):
        res = self.login("boss", "Boss-pass-123")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data["token"])
        self.assertEqual(res.data["user"]["role"], "ADMIN")
        self.assertTrue(res.data["user"]["permissions"]["manage_users"])

    def test_bad_login_401(self):
        res = self.login("boss", "wrong")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.data["error"]["message"], "Invalid username or password.")

    def test_logout_revokes_token(self):
        token = self.login("boss", "Boss-pass-123").data["token"]
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        self.assertEqual(client.get("/api/auth/me/").status_code, 200)
        self.assertEqual(client.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(client.get("/api/auth/me/").status_code, 401)


class UserManagementTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user("boss", password="Boss-pass-123", role=Role.ADMIN)
        self.client.force_authenticate(self.admin)

    def test_create_user_with_role(self):
        res = self.client.post("/api/users/", {"username": "newtech", "password": "Strong-pass-123", "role": "TECHNICIAN"}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(APIClient().post("/api/auth/login/", {"username": "newtech", "password": "Strong-pass-123"}, format="json").status_code, 200)

    def test_duplicate_username_and_weak_password_rejected(self):
        self.assertEqual(self.client.post("/api/users/", {"username": "BOSS", "password": "Strong-pass-123", "role": "AUDITOR"}, format="json").status_code, 400)
        self.assertEqual(self.client.post("/api/users/", {"username": "x1", "password": "123", "role": "AUDITOR"}, format="json").status_code, 400)
        for bad in ("Elevenchars", "has white space1", "tab" + chr(9) + "inside-pass", "y" * 129):
            res = self.client.post("/api/users/", {"username": "x3", "password": bad, "role": "AUDITOR"}, format="json")
            self.assertEqual(res.status_code, 400, bad)
        self.assertEqual(self.client.post("/api/users/", {"username": "x4", "password": "Exactly-12ch", "role": "AUDITOR"}, format="json").status_code, 201)
        self.assertEqual(self.client.post("/api/users/", {"username": "x5", "password": "Z" * 127 + "9", "role": "AUDITOR"}, format="json").status_code, 201)
        self.assertEqual(self.client.post("/api/users/", {"username": "x2", "password": "Strong-pass-123", "role": "GOD"}, format="json").status_code, 400)

    def test_change_role_reset_password_and_deactivate(self):
        u = User.objects.create_user("worker", password="Worker-pass-123", role=Role.TECHNICIAN)
        token = APIClient().post("/api/auth/login/", {"username": "worker", "password": "Worker-pass-123"}, format="json").data["token"]
        self.assertEqual(self.client.patch(f"/api/users/{u.id}/", {"role": "AUDITOR"}, format="json").data["role"], "AUDITOR")
        self.assertEqual(self.client.post(f"/api/users/{u.id}/set-password/", {"password": "Fresh-pass-456"}, format="json").status_code, 200)
        u.refresh_from_db()
        self.assertTrue(u.check_password("Fresh-pass-456"))
        # old token revoked by password reset
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        self.assertEqual(c.get("/api/auth/me/").status_code, 401)
        self.assertFalse(self.client.patch(f"/api/users/{u.id}/", {"is_active": False}, format="json").data["is_active"])
        self.assertEqual(APIClient().post("/api/auth/login/", {"username": "worker", "password": "Fresh-pass-456"}, format="json").status_code, 401)

    def test_cannot_deactivate_or_demote_self(self):
        self.assertEqual(self.client.patch(f"/api/users/{self.admin.id}/", {"is_active": False}, format="json").status_code, 400)
        self.assertEqual(self.client.patch(f"/api/users/{self.admin.id}/", {"role": "AUDITOR"}, format="json").status_code, 400)
