import os
import sqlite3
import tempfile
import unittest

import flask_1


class RoleAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_dir.name, "attendance.db")
        self.original_database = flask_1.DATABASE
        flask_1.DATABASE = self.database_path
        flask_1.init_db()
        flask_1.app.config.update(TESTING=True)
        self.client = flask_1.app.test_client()

    def tearDown(self):
        flask_1.DATABASE = self.original_database
        self.temp_dir.cleanup()

    def login(self, username, password):
        return self.client.post(
            "/login",
            data={"username": username, "password": password},
            follow_redirects=True,
        )

    def test_employee_can_only_record_their_own_attendance(self):
        response = self.login("employee1", "Employee1@123")
        self.assertIn(b"Demo Employee One", response.data)
        self.assertNotIn(b"Add Employee", response.data)

        forbidden = self.client.get("/view_attendance")
        self.assertEqual(forbidden.status_code, 403)

        response = self.client.post(
            "/check_in",
            data={"employee_name": "Demo Employee Two"},
        )
        self.assertEqual(response.status_code, 302)

        conn = sqlite3.connect(self.database_path)
        rows = conn.execute(
            "SELECT employee_name FROM attendance"
        ).fetchall()
        conn.close()
        self.assertEqual(rows, [("Demo Employee One",)])

    def test_boss_can_manage_employees_and_download_attendance(self):
        self.login("boss", "Boss@123")
        self.assertEqual(self.client.get("/").status_code, 200)

        checkin_page = self.client.get("/checkin_page")
        self.assertIn(b"Boss", checkin_page.data)
        self.assertNotIn(b"Select Employee", checkin_page.data)
        self.client.post(
            "/check_in",
            data={"employee_name": "Demo Employee Two"},
        )
        self.client.post(
            "/check_out",
            data={"employee_name": "Demo Employee Two"},
        )

        conn = sqlite3.connect(self.database_path)
        boss_attendance = conn.execute(
            "SELECT employee_name, check_out FROM attendance"
        ).fetchall()
        conn.close()
        self.assertEqual(len(boss_attendance), 1)
        self.assertEqual(boss_attendance[0][0], "Boss")
        self.assertIsNotNone(boss_attendance[0][1])

        response = self.client.post(
            "/add_employee",
            data={
                "employee_name": "New Teammate",
                "username": "newteammate",
                "password": "NewTeammate@123",
            },
        )
        self.assertEqual(response.status_code, 302)

        self.client.post(
            "/remove_employee",
            data={"employee_name": "New Teammate"},
        )
        conn = sqlite3.connect(self.database_path)
        remaining = conn.execute(
            "SELECT 1 FROM employees WHERE employee_name = ?",
            ("New Teammate",),
        ).fetchone()
        conn.close()
        self.assertIsNone(remaining)

        response = self.client.get("/export")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.mimetype,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    def test_employee_can_update_username_and_password(self):
        self.login("employee1", "Employee1@123")
        response = self.client.post(
            "/profile",
            data={
                "username": "employee1updated",
                "current_password": "Employee1@123",
                "new_password": "UpdatedEmployee@123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Profile updated.", response.data)

        self.client.post("/logout")
        old_login = self.login("employee1", "Employee1@123")
        self.assertIn(b"Invalid username or password.", old_login.data)
        new_login = self.login("employee1updated", "UpdatedEmployee@123")
        self.assertIn(b"Demo Employee One", new_login.data)

    def test_protected_pages_require_login(self):
        response = self.client.get("/add_employee_page")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)


if __name__ == "__main__":
    unittest.main()
