import os,sqlite3,tempfile,unittest
from unittest.mock import patch

import database
from app import app

class AuthenticationApiTests(unittest.TestCase):
    def setUp(self):
        handle,self.path=tempfile.mkstemp(suffix=".db");os.close(handle)
        self.database_patch=patch.object(database,"DATABASE_NAME",self.path);self.database_patch.start();database.create_table()
        app.config.update(TESTING=True,SECRET_KEY="test-secret",SESSION_COOKIE_SECURE=False)
        self.client=app.test_client()
    def tearDown(self):
        self.database_patch.stop()
        try:os.remove(self.path)
        except FileNotFoundError:pass
    def test_register_sets_cookie_and_me_reuses_session(self):
        csrf_response=self.client.get("/api/v1/auth/csrf")
        token=csrf_response.get_json()["data"]["csrf_token"]
        self.assertIn("session=",csrf_response.headers.get("Set-Cookie",""))
        registered=self.client.post("/api/v1/auth/register",headers={"X-CSRF-Token":token},json={"username":"auth_test","email":"auth@test.local","password":"StrongPass123!"})
        self.assertEqual(201,registered.status_code,registered.get_json())
        me=self.client.get("/api/v1/auth/me")
        self.assertEqual(200,me.status_code,me.get_json());self.assertEqual("auth_test",me.get_json()["data"]["username"])
        anonymous=app.test_client().get("/api/v1/auth/me")
        self.assertEqual(401,anonymous.status_code)
    def test_cors_credentials_accepts_localhost_and_loopback(self):
        for origin in ("http://localhost:3000","http://127.0.0.1:3000"):
            response=self.client.get("/api/v1/auth/csrf",headers={"Origin":origin})
            self.assertEqual(origin,response.headers.get("Access-Control-Allow-Origin"))
            self.assertEqual("true",response.headers.get("Access-Control-Allow-Credentials"))

if __name__=="__main__":unittest.main()
