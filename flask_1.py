import os
import secrets
import sqlite3
from datetime import datetime
from io import BytesIO
from functools import wraps

import pandas as pd
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash


DATABASE = "attendance.db"

app = Flask(
    __name__,
    template_folder="templates",
    static_folder="static",
)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)


def get_db_connection():
    return sqlite3.connect(DATABASE)


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS employees(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_name TEXT NOT NULL UNIQUE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS attendance(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_name TEXT,
            date TEXT,
            check_in TEXT,
            check_out TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('boss', 'employee')),
            employee_name TEXT
        )
    """)

    demo_accounts = (
        ("employee1", "Employee1@123", "Demo Employee One"),
        ("employee2", "Employee2@123", "Demo Employee Two"),
    )
    for username, password, employee_name in demo_accounts:
        cursor.execute(
            "INSERT OR IGNORE INTO employees (employee_name) VALUES (?)",
            (employee_name,),
        )
        cursor.execute(
            """
            INSERT OR IGNORE INTO users
                (username, password_hash, role, employee_name)
            VALUES (?, ?, 'employee', ?)
            """,
            (username, generate_password_hash(password), employee_name),
        )

    cursor.execute(
        "INSERT OR IGNORE INTO employees (employee_name) VALUES ('Boss')"
    )
    cursor.execute(
        """
        INSERT OR IGNORE INTO users (username, password_hash, role)
        VALUES (?, ?, 'boss')
        """,
        ("boss", generate_password_hash("Boss@123")),
    )
    cursor.execute(
        """
        UPDATE users
        SET employee_name = 'Boss'
        WHERE username = 'boss' AND role = 'boss' AND employee_name IS NULL
        """
    )

    conn.commit()
    conn.close()


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped_view


def boss_required(view):
    @wraps(view)
    @login_required
    def wrapped_view(*args, **kwargs):
        if session.get("role") != "boss":
            abort(403)
        return view(*args, **kwargs)

    return wrapped_view


def attendance_employee_name():
    return session.get("employee_name", "")


def employee_exists(employee_name):
    conn = get_db_connection()
    exists = conn.execute(
        "SELECT 1 FROM employees WHERE employee_name = ?",
        (employee_name,),
    ).fetchone()
    conn.close()
    return exists is not None


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("home"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        conn = get_db_connection()
        user = conn.execute(
            """
            SELECT id, username, password_hash, role, employee_name
            FROM users
            WHERE username = ?
            """,
            (username,),
        ).fetchone()
        conn.close()

        if user is None or not check_password_hash(user[2], password):
            flash("Invalid username or password.", "error")
        else:
            session.clear()
            session["user_id"] = user[0]
            session["username"] = user[1]
            session["role"] = user[3]
            if user[4]:
                session["employee_name"] = user[4]
            return redirect(url_for("home"))

    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    conn = get_db_connection()
    user = conn.execute(
        "SELECT username, password_hash FROM users WHERE id = ?",
        (session["user_id"],),
    ).fetchone()

    if user is None:
        conn.close()
        session.clear()
        return redirect(url_for("login"))

    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_username = request.form.get("username", "").strip()
        new_password = request.form.get("new_password", "")

        if not check_password_hash(user[1], current_password):
            flash("Current password is incorrect.", "error")
        elif not new_username:
            flash("Username cannot be empty.", "error")
        elif new_password and len(new_password) < 8:
            flash("New password must be at least 8 characters.", "error")
        else:
            password_hash = (
                generate_password_hash(new_password) if new_password else user[1]
            )
            try:
                conn.execute(
                    """
                    UPDATE users
                    SET username = ?, password_hash = ?
                    WHERE id = ?
                    """,
                    (new_username, password_hash, session["user_id"]),
                )
                conn.commit()
            except sqlite3.IntegrityError:
                conn.rollback()
                flash("That username is already in use.", "error")
            else:
                session["username"] = new_username
                flash("Profile updated.", "success")
                conn.close()
                return redirect(url_for("profile"))

    conn.close()
    return render_template("profile.html", username=user[0])


@app.route("/")
@login_required
def home():
    if session["role"] == "employee":
        return redirect(url_for("checkin_page"))
    return render_template("index.html")


@app.route("/checkin_page")
@login_required
def checkin_page():
    return render_template("check_in.html")


@app.route("/check_in", methods=["POST"])
@login_required
def check_in():
    employee_name = attendance_employee_name()
    if not employee_name or not employee_exists(employee_name):
        abort(400, description="Select a valid employee.")

    current_date = datetime.now().strftime("%Y-%m-%d")
    current_time = datetime.now().strftime("%I:%M-%p")
    conn = get_db_connection()
    existing_entry = conn.execute(
        """
        SELECT 1 FROM attendance
        WHERE employee_name = ? AND check_out IS NULL
        """,
        (employee_name,),
    ).fetchone()

    if existing_entry:
        conn.close()
        flash("This employee is already checked in.", "error")
        return redirect(url_for("checkin_page"))

    conn.execute(
        """
        INSERT INTO attendance (employee_name, date, check_in)
        VALUES (?, ?, ?)
        """,
        (employee_name, current_date, current_time),
    )
    conn.commit()
    conn.close()
    flash(f"{employee_name} checked in.", "success")
    return redirect(url_for("checkin_page"))


@app.route("/check_out", methods=["POST"])
@login_required
def check_out():
    employee_name = attendance_employee_name()
    if not employee_name or not employee_exists(employee_name):
        abort(400, description="Select a valid employee.")

    current_time = datetime.now().strftime("%I:%M-%p")
    conn = get_db_connection()
    cursor = conn.execute(
        """
        UPDATE attendance
        SET check_out = ?
        WHERE id = (
            SELECT id FROM attendance
            WHERE employee_name = ? AND check_out IS NULL
            ORDER BY id DESC
            LIMIT 1
        )
        """,
        (current_time, employee_name),
    )
    conn.commit()
    conn.close()

    if cursor.rowcount == 0:
        flash("There is no active check-in for this employee.", "error")
    else:
        flash(f"{employee_name} checked out.", "success")
    return redirect(url_for("checkin_page"))


@app.route("/add_employee_page")
@boss_required
def add_employee_page():
    return render_template("add_employee.html")


@app.route("/add_employee", methods=["POST"])
@boss_required
def add_employee():
    name = request.form.get("employee_name", "").strip()
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    if not name or not username or len(password) < 8:
        flash("Enter a name and username, and a password of at least 8 characters.", "error")
        return redirect(url_for("add_employee_page"))

    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO employees (employee_name) VALUES (?)",
            (name,),
        )
        conn.execute(
            """
            INSERT INTO users (username, password_hash, role, employee_name)
            VALUES (?, ?, 'employee', ?)
            """,
            (username, generate_password_hash(password), name),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        flash("That employee name or username is already in use.", "error")
    else:
        flash(f"Employee {name} added.", "success")
    finally:
        conn.close()

    return redirect(url_for("add_employee_page"))


@app.route("/remove_employee_page")
@boss_required
def remove_employee_page():
    conn = get_db_connection()
    employees = conn.execute(
        """
        SELECT e.id, e.employee_name
        FROM employees e
        WHERE NOT EXISTS (
            SELECT 1 FROM users u
            WHERE u.role = 'boss' AND u.employee_name = e.employee_name
        )
        ORDER BY e.employee_name
        """
    ).fetchall()
    conn.close()
    return render_template("remove_employee.html", employees=employees)


@app.route("/remove_employee", methods=["POST"])
@boss_required
def remove_employee():
    employee_name = request.form.get("employee_name", "").strip()
    conn = get_db_connection()
    boss_employee = conn.execute(
        """
        SELECT 1 FROM users
        WHERE role = 'boss' AND employee_name = ?
        """,
        (employee_name,),
    ).fetchone()
    if boss_employee:
        conn.close()
        flash("The boss attendance account cannot be removed as an employee.", "error")
        return redirect(url_for("remove_employee_page"))

    conn.execute("DELETE FROM attendance WHERE employee_name = ?", (employee_name,))
    conn.execute(
        "DELETE FROM users WHERE role = 'employee' AND employee_name = ?",
        (employee_name,),
    )
    cursor = conn.execute(
        "DELETE FROM employees WHERE employee_name = ?",
        (employee_name,),
    )
    conn.commit()
    conn.close()

    if cursor.rowcount == 0:
        flash("Employee not found.", "error")
    else:
        flash(f"Employee {employee_name} removed.", "success")
    return redirect(url_for("remove_employee_page"))


@app.route("/view_attendance", methods=["GET", "POST"])
@boss_required
def view_attendance():
    records = []
    selected_date = ""

    if request.method == "POST":
        selected_date = request.form.get("selected_date", "")
        conn = get_db_connection()
        records = conn.execute(
            """
            SELECT employee_name, check_in, check_out
            FROM attendance
            WHERE date = ?
            ORDER BY employee_name
            """,
            (selected_date,),
        ).fetchall()
        conn.close()

    return render_template(
        "view_attendance.html",
        records=records,
        selected_date=selected_date,
    )


@app.route("/export")
@boss_required
def export():
    conn = get_db_connection()
    dataframe = pd.read_sql_query("SELECT * FROM attendance", conn)
    conn.close()

    output = BytesIO()
    dataframe.to_excel(output, index=False)
    output.seek(0)
    return send_file(
        output,
        as_attachment=True,
        download_name="attendance.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
