from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    jsonify,
    send_file
)

import os
import re
import psycopg2
import psycopg2.extras
import json
import base64
import secrets
import qrcode
from io import BytesIO as QRBytesIO
from bs4 import BeautifulSoup

from PIL import Image
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash
from playwright.sync_api import sync_playwright
from io import BytesIO
from flask import Response




app = Flask(__name__)

app.secret_key = os.environ.get("SECRET_KEY", "CHANGE_THIS_SECRET_KEY")


@app.after_request
def add_no_cache_headers(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response


DATABASE_URL = "postgresql://postgres.vubgomgwhgvjjuhpcxdc:atena.aryafard@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"

# =========================================================
# DATABASE
# =========================================================

class DBConnection:

    def __init__(self):
        self.conn = psycopg2.connect(DATABASE_URL)

    def execute(self, query, params=()):
        query = query.replace("?", "%s")
        cur = self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(query, params)
        return cur

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()


def get_db():
    return DBConnection()


def get_plan(plan_id):

    conn = get_db()

    plan = conn.execute("""
        SELECT * FROM plans WHERE id = ?
    """, (plan_id,)).fetchone()


    conn.close()

    return plan


def init_db():

    conn = get_db()
    cursor = conn.conn.cursor()

    # =========================================================
    # COACHES
    # =========================================================

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS coaches (
            id SERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,

            is_admin BOOLEAN DEFAULT FALSE,

            plan_id INTEGER,
            plan_started_at TEXT,
            plan_expires_at TEXT,

            monthly_limit INTEGER DEFAULT 0,
            monthly_used INTEGER DEFAULT 0,
            usage_month TEXT,

            logo_path TEXT,

            created_at TEXT
        )
    """)



    # =========================================================
    # SAFE SCHEMA UPDATES
    # =========================================================

    schema_updates = [
        """
        ALTER TABLE coaches
        ADD COLUMN IF NOT EXISTS coach_code TEXT
        """,

        """
        CREATE TABLE IF NOT EXISTS students (
            id SERIAL PRIMARY KEY,
            coach_id INTEGER NOT NULL REFERENCES coaches(id),
            name TEXT NOT NULL,
            phone TEXT UNIQUE NOT NULL,
            created_at TEXT
        )
        """,

        """
        ALTER TABLE programs
        ADD COLUMN IF NOT EXISTS student_id INTEGER
        """,

        """
        ALTER TABLE programs
        ADD COLUMN IF NOT EXISTS share_token TEXT
        """,

        """
        ALTER TABLE programs
        ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'draft'
        """
    ]

    for sql in schema_updates:
        try:
            cursor.execute(sql)
            conn.commit()
        except Exception as e:
            conn.rollback()
            print("SCHEMA UPDATE ERROR:", repr(e))

    # ایجاد UNIQUE index جداگانه
    try:
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
            coaches_coach_code_unique
            ON coaches(coach_code)
        """)
        conn.commit()
    except Exception as e:
        conn.rollback()
        print("COACH CODE INDEX ERROR:", repr(e))

    try:
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
            programs_share_token_unique
            ON programs(share_token)
        """)
        conn.commit()
    except Exception as e:
        conn.rollback()
        print("SHARE TOKEN INDEX ERROR:", repr(e))

    # =========================================================
    # STUDENT FOREIGN KEY - SAFE
    # =========================================================

    try:
        cursor.execute("""
            SELECT 1
            FROM pg_constraint
            WHERE conname = 'programs_student_id_fkey'
              AND conrelid = 'programs'::regclass
        """)

        fk_exists = cursor.fetchone()

        if not fk_exists:
            cursor.execute("""
                ALTER TABLE programs
                ADD CONSTRAINT programs_student_id_fkey
                FOREIGN KEY (student_id)
                REFERENCES students(id)
            """)
            conn.commit()
            print("STUDENT FK CREATED")
        else:
            print("STUDENT FK ALREADY EXISTS")

    except Exception as e:
        conn.rollback()
        print("STUDENT FK ERROR:", repr(e))

    
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS email TEXT")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS is_admin BOOLEAN DEFAULT FALSE")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS plan_id INTEGER")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS plan_started_at TEXT")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS plan_expires_at TEXT")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS logo_path TEXT")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS job_title TEXT")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS social_address TEXT")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS phone_number TEXT")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS footer_text TEXT")
    cursor.execute("ALTER TABLE programs ADD COLUMN IF NOT EXISTS sizes TEXT")
    cursor.execute("ALTER TABLE coaches ADD COLUMN IF NOT EXISTS phone TEXT")

    # =========================================================
    # PROGRAMS
    # =========================================================

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS programs (
            id SERIAL PRIMARY KEY,
            coach_id INTEGER NOT NULL,
            athlete_name TEXT,
            athlete_age TEXT,
            athlete_height TEXT,
            athlete_weight TEXT,
            athlete_goal TEXT,
            athlete_gender TEXT,
            program_name TEXT,
            program_data TEXT,
            notes TEXT,
            created_at TEXT,
            FOREIGN KEY(coach_id) REFERENCES coaches(id)
        )
    """)

    cursor.execute("ALTER TABLE programs ADD COLUMN IF NOT EXISTS athlete_gender TEXT")

    # =========================================================
    # PLANS  (سه پلن ثابت)
    # =========================================================

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS plans (
            id SERIAL PRIMARY KEY,
            plan_key TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            price TEXT,

            monthly_quota INTEGER,
            duration_days INTEGER,

            has_custom_logo BOOLEAN DEFAULT FALSE,
            has_extra_features BOOLEAN DEFAULT FALSE,

            trial_days INTEGER DEFAULT 3,
            trial_quota INTEGER DEFAULT 3,

            is_active BOOLEAN DEFAULT TRUE
        )
    """)

    # =========================================================
    # TRIALS
    # =========================================================

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trials (
            id SERIAL PRIMARY KEY,
            coach_id INTEGER NOT NULL,
            plan_id INTEGER NOT NULL,
            started_at TEXT,
            expires_at TEXT,
            status TEXT DEFAULT 'active',
            UNIQUE(coach_id, plan_id),
            FOREIGN KEY(coach_id) REFERENCES coaches(id),
            FOREIGN KEY(plan_id) REFERENCES plans(id)
        )
    """)

    # =========================================================
    # ORDERS
    # =========================================================

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id SERIAL PRIMARY KEY,
            coach_id INTEGER NOT NULL,
            plan_id INTEGER NOT NULL,
            amount TEXT,
            tracking_code TEXT,
            status TEXT DEFAULT 'pending',
            admin_note TEXT,
            created_at TEXT,
            reviewed_at TEXT,
            FOREIGN KEY(coach_id) REFERENCES coaches(id),
            FOREIGN KEY(plan_id) REFERENCES plans(id)
        )
    """)

    cursor.execute("""
        ALTER TABLE orders
        ADD COLUMN IF NOT EXISTS receipt_data BYTEA
    """)
    
    cursor.execute("""
        ALTER TABLE orders
        ADD COLUMN IF NOT EXISTS receipt_filename TEXT
    """)
    
    cursor.execute("""
        ALTER TABLE orders
        ADD COLUMN IF NOT EXISTS receipt_mimetype TEXT
    """)

    conn.commit()

    # =========================================================
    # SEED کردن ۳ پلن (فقط اگر خالی باشه)
    # =========================================================
    cursor.execute("""
        INSERT INTO plans
        (plan_key, title, description, price, monthly_quota, duration_days,
         has_custom_logo, has_extra_features, trial_days, trial_quota)
        VALUES
        ('basic', 'پلن ساده', 'ساخت برنامه تمرینی با سهمیه ماهانه', '1,980,000 تومان',
         NULL, 35, FALSE, FALSE, 3, 3),

        ('branded', 'پلن با لوگوی شخصی', 'همه امکانات پایه به‌علاوه درج لوگوی خودتان روی PDF', '4,750,000 تومان',
         NULL, 35, TRUE, FALSE, 3, 3),

        ('premium', 'پلن نامحدود', 'بدون محدودیت زمانی + امکانات ویژه بیشتر', '7,950,000 تومان',
         NULL, 90, TRUE, TRUE, 5, 5)

        ON CONFLICT (plan_key) DO UPDATE SET
            title = EXCLUDED.title,
            description = EXCLUDED.description,
            price = EXCLUDED.price,
            monthly_quota = EXCLUDED.monthly_quota,
            duration_days = EXCLUDED.duration_days,
            has_custom_logo = EXCLUDED.has_custom_logo,
            has_extra_features = EXCLUDED.has_extra_features,
            trial_days = EXCLUDED.trial_days,
            trial_quota = EXCLUDED.trial_quota
    """)

    conn.commit()
    conn.close()

# =========================================================
# LOGIN REQUIRED
# =========================================================

def login_required(function):

    @wraps(function)
    def wrapper(*args, **kwargs):
        if "coach_id" not in session:
            return redirect(url_for("login"))
        return function(*args, **kwargs)

    return wrapper

# ==========

def admin_required(function):

    @wraps(function)
    def wrapper(*args, **kwargs):
        if "coach_id" not in session:
            return redirect(url_for("login"))

        conn = get_db()
        coach = conn.execute("""
            SELECT * FROM coaches WHERE id = ?
        """, (session["coach_id"],)).fetchone()
        conn.close()

        if not coach or not coach["is_admin"]:
            return "دسترسی غیرمجاز", 403

        return function(*args, **kwargs)

    return wrapper

# ==========

@app.route("/admin/orders")
@admin_required
def admin_orders():

    conn = get_db()


    orders = conn.execute("""
        SELECT
            o.id,
            o.coach_id,
            o.plan_id,
            o.amount,
            o.tracking_code,
            o.status,
            o.created_at,
            o.reviewed_at,
            o.receipt_filename,

            c.name AS coach_name,
            c.email AS coach_email,

            p.title AS plan_title

        FROM orders o

        JOIN coaches c
            ON o.coach_id = c.id

        JOIN plans p
            ON o.plan_id = p.id

        ORDER BY o.created_at DESC
    """).fetchall()


    conn.close()


    return render_template(

        "admin_orders.html",

        orders=orders

    )

# =========================================================
# VIEW PAYMENT RECEIPT
# =========================================================

@app.route("/admin/orders/<int:order_id>/receipt")
@admin_required
def view_order_receipt(order_id):

    conn = get_db()


    order = conn.execute("""
        SELECT
            id,
            receipt_data,
            receipt_filename,
            receipt_mimetype
        FROM orders
        WHERE id = ?
    """, (order_id,)).fetchone()


    conn.close()


    if not order:

        return "رسید پیدا نشد.", 404


    if not order["receipt_data"]:

        return "برای این سفارش رسیدی ثبت نشده است.", 404


    return send_file(

        BytesIO(bytes(order["receipt_data"])),

        mimetype=order["receipt_mimetype"] or "image/jpeg",

        download_name=order["receipt_filename"] or "receipt.jpg"

    )


# ============

@app.route("/admin/orders/<int:order_id>/approve", methods=["POST"])
@admin_required
def approve_order(order_id):

    conn = get_db()

    order = conn.execute("""
        SELECT * FROM orders WHERE id = ?
    """, (order_id,)).fetchone()

    if not order:
        conn.close()
        return jsonify({"success": False, "message": "سفارش پیدا نشد."}), 404

    if order["status"] != "pending":
        conn.close()
        return jsonify({"success": False, "message": "این سفارش قبلاً بررسی شده است."}), 400

    plan = conn.execute("""
        SELECT * FROM plans WHERE id = ?
    """, (order["plan_id"],)).fetchone()

    now = datetime.now()
    duration = plan["duration_days"]
    expires_at = (now + timedelta(days=duration)).isoformat() if duration else None

    conn.execute("""
        UPDATE coaches
        SET plan_id = ?,
            plan_started_at = ?,
            plan_expires_at = ?,
            monthly_limit = ?,
            monthly_used = 0,
            usage_month = ?
        WHERE id = ?
    """, (
        order["plan_id"],
        now.isoformat(),
        expires_at,
        plan["monthly_quota"] or 9999,
        now.strftime("%Y-%m"),
        order["coach_id"]
    ))

    conn.execute("""
        UPDATE orders SET status = 'approved', reviewed_at = ? WHERE id = ?
    """, (now.isoformat(), order_id))

    conn.commit()
    conn.close()

    return jsonify({"success": True})


# ===================

@app.route("/admin/orders/<int:order_id>/reject", methods=["POST"])
@admin_required
def reject_order(order_id):

    conn = get_db()

    conn.execute("""
        UPDATE orders SET status = 'rejected', reviewed_at = ? WHERE id = ?
    """, (datetime.now().isoformat(), order_id))

    conn.commit()
    conn.close()

    return jsonify({"success": True})



# =========================================================
# MONTHLY USAGE
# =========================================================

def reset_monthly_usage(coach):

    current_month = datetime.now().strftime("%Y-%m")

    if coach["usage_month"] != current_month:

        conn = get_db()

        conn.execute("""
            UPDATE coaches
            SET monthly_used = 0, usage_month = ?
            WHERE id = ?
        """, (current_month, coach["id"]))

        conn.commit()

        coach = conn.execute("""
            SELECT * FROM coaches WHERE id = ?
        """, (coach["id"],)).fetchone()

        conn.close()

    return coach


# =========================================================
# HOME
# =========================================================

@app.route("/")
def home():
    return render_template("home.html")


# =========================================================
# REGISTER
# =========================================================

@app.route("/register", methods=["GET", "POST"])
def register():

    error = None

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")

        if not name or not email or not phone or not password:
            error = "همه فیلدها را تکمیل کنید."
            return render_template("register.html", error=error)

        if not phone.replace("+", "").isdigit():
            error = "شماره تماس فقط باید شامل عدد باشد."
            return render_template("register.html", error=error)

        if not re.match(r"^09\d{9}$", phone):
            error = "شماره تماس باید ۱۱ رقم باشد و با 09 شروع شود (مثل 09123456789)."
            return render_template("register.html", error=error)

        if len(password) < 8:
            error = "رمز عبور باید حداقل ۸ کاراکتر باشد."
            return render_template("register.html", error=error)

        conn = get_db()

        try:

            # =====================================================
            # ساخت کد کاملاً اختصاصی برای مربی
            # =====================================================

            while True:

                coach_code = secrets.token_urlsafe(8)

                existing_code = conn.execute("""
                    SELECT id
                    FROM coaches
                    WHERE coach_code = ?
                """, (coach_code,)).fetchone()

                if not existing_code:
                    break

            # =====================================================
            # ثبت مربی + کد اختصاصی
            # =====================================================

            cursor = conn.execute("""
                INSERT INTO coaches
                (
                    name,
                    email,
                    phone,
                    password,
                    coach_code,
                    monthly_limit,
                    monthly_used,
                    usage_month,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
            """, (
                name,
                email,
                phone,
                generate_password_hash(password),
                coach_code,
                0,
                0,
                datetime.now().strftime("%Y-%m"),
                datetime.now().isoformat()
            ))

            new_coach_id = cursor.fetchone()["id"]

            conn.commit()

        except Exception as e:

            conn.rollback()
            print("COACH REGISTER ERROR:", repr(e))

            conn.close()

            error = "این ایمیل یا شماره قبلاً ثبت شده است."
            return render_template("register.html", error=error)

        # =====================================================
        # ورود خودکار مربی
        # =====================================================

        session["coach_id"] = new_coach_id
        session["coach_name"] = name

        conn.close()

        return redirect(url_for("home"))

    return render_template("register.html", error=error)


# =========================================================
# LOGIN
# =========================================================

@app.route("/login", methods=["GET", "POST"])
def login():

    error = None

    if "coach_id" in session:
        return redirect(url_for("planner"))

    if request.method == "POST":

        identifier = request.form.get("identifier", "").strip().lower()
        password = request.form.get("password", "")

        conn = get_db()

        coach = conn.execute("""
            SELECT * FROM coaches WHERE email = ? OR phone = ?
        """, (identifier, identifier)).fetchone()

        conn.close()

        if not coach or not check_password_hash(coach["password"], password):
            error = "اطلاعات ورود اشتباه است."
            return render_template("login.html", error=error)

        session["coach_id"] = coach["id"]
        session["coach_name"] = coach["name"]

        return redirect(url_for("planner"))

    return render_template("login.html", error=error)

# ==============
# لاگین شاگرد
# ==============

def student_login_required(function):
    from functools import wraps

    @wraps(function)
    def wrapper(*args, **kwargs):

        if "student_id" not in session:

            coach_code = session.get("student_coach_code")

            if coach_code:
                return redirect(
                    url_for(
                        "student_login",
                        coach_code=coach_code
                    )
                )

            return redirect(url_for("login"))

        return function(*args, **kwargs)

    return wrapper


# =========================================================
# LOGOUT
# =========================================================

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# =========================================================
# 3) پنل مربی — لیست شاگردان + QR ثبت‌نام
# =========================================================

@app.route("/students")
@login_required
def students_list():

    conn = get_db()

    coach = conn.execute("""
        SELECT * FROM coaches
        WHERE id = ?
    """, (session["coach_id"],)).fetchone()

    if not coach:
        conn.close()
        session.clear()
        return redirect(url_for("login"))

    # =====================================================
    # بررسی فعال بودن اشتراک
    # =====================================================

    active_plan = get_active_plan(coach)

    if not active_plan:
        conn.close()
        return redirect(url_for("subscribe", expired=1))

    # =====================================================
    # ساخت کد اختصاصی مربی در صورت نداشتن
    # =====================================================

    if not coach["coach_code"]:

        new_code = secrets.token_urlsafe(6)

        conn.execute("""
            UPDATE coaches
            SET coach_code = ?
            WHERE id = ?
        """, (new_code, coach["id"]))

        conn.commit()

        coach = conn.execute("""
            SELECT * FROM coaches
            WHERE id = ?
        """, (session["coach_id"],)).fetchone()

    # =====================================================
    # دریافت شاگردان
    # =====================================================

    students = conn.execute("""
        SELECT id, name, phone
        FROM students
        WHERE coach_id = ?
        ORDER BY id DESC
    """, (coach["id"],)).fetchall()

    conn.close()

    register_url = url_for(
        "student_register",
        coach_code=coach["coach_code"],
        _external=True
    )

    return render_template(
        "students_list.html",
        students=[dict(s) for s in students],
        register_url=register_url
    )


@app.route("/coach/qrcode.png")
@login_required
def coach_qrcode():

    conn = get_db()

    coach = conn.execute("""
        SELECT *
        FROM coaches
        WHERE id = ?
    """, (session["coach_id"],)).fetchone()

    if not coach:
        conn.close()
        return "", 401

    # =====================================================
    # بررسی فعال بودن اشتراک
    # =====================================================

    active_plan = get_active_plan(coach)

    if not active_plan:
        conn.close()
        return "", 403

    # =====================================================
    # ساخت QR
    # =====================================================

    url = url_for(
        "student_register",
        coach_code=coach["coach_code"],
        _external=True
    )

    conn.close()

    img = qrcode.make(url)

    buf = QRBytesIO()

    img.save(
        buf,
        format="PNG"
    )

    buf.seek(0)

    return send_file(
        buf,
        mimetype="image/png"
    )

# =========================================================
# صفحه انتخاب ثبت‌نام / ورود شاگرد
# =========================================================

@app.route("/register/student/<coach_code>")
def student_register(coach_code):

    conn = get_db()

    coach = conn.execute("""
        SELECT id, name, phone, coach_code
        FROM coaches
        WHERE coach_code = ?
    """, (coach_code,)).fetchone()

    conn.close()

    if not coach:
        return "لینک مربی نامعتبر است.", 404

    return render_template(
        "student_register.html",
        coach=coach
    )


# =========================================================
# 4) ثبت‌نام واقعی شاگرد
# =========================================================

@app.route("/register/student/<coach_code>/new", methods=["GET", "POST"])
def student_register_form(coach_code):

    conn = get_db()

    coach = conn.execute("""
        SELECT id, name, phone, coach_code
        FROM coaches
        WHERE coach_code = ?
    """, (coach_code,)).fetchone()

    if not coach:
        conn.close()
        return "لینک ثبت‌نام نامعتبر است.", 404

    error = None

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()

        if not name or not phone:
            conn.close()

            return render_template(
                "student_register.html",
                coach=coach,
                error="همه فیلدها را تکمیل کنید."
            )

        if not re.match(r"^09\d{9}$", phone):
            conn.close()

            return render_template(
                "student_register_form.html",
                coach=coach,
                error="شماره تماس باید ۱۱ رقم باشد و با 09 شروع شود."
            )

        # بررسی اینکه این شاگرد قبلاً برای همین مربی ثبت‌نام کرده یا نه
        existing_student = conn.execute("""
            SELECT id
            FROM students
            WHERE coach_id = ? AND phone = ?
        """, (coach["id"], phone)).fetchone()

        if existing_student:

            conn.close()

            return render_template(
                "student_register_form.html",
                coach=coach,
                error="این شماره قبلاً برای این مربی ثبت‌نام کرده است. لطفاً از گزینه ورود استفاده کنید."
            )

        try:

            cursor = conn.execute("""
                INSERT INTO students
                (coach_id, name, phone, created_at)
                VALUES (?, ?, ?, ?)
                RETURNING id
            """, (
                coach["id"],
                name,
                phone,
                datetime.now().isoformat()
            ))

            new_student_id = cursor.fetchone()["id"]

            conn.commit()

        except Exception as e:

            conn.rollback()

            print("STUDENT REGISTER ERROR:", repr(e))

            conn.close()

            return render_template(
                "student_register_form.html",
                coach=coach,
                error="ثبت‌نام انجام نشد. دوباره تلاش کنید."
            )

        # ورود خودکار بعد از ثبت‌نام
        session["student_id"] = new_student_id
        session["student_coach_code"] = coach["coach_code"]

        conn.close()

        return redirect(url_for("student_panel"))

    conn.close()

    return render_template(
        "student_register_form.html",
        coach=coach,
        error=error
    )


# =========================================================
# 5) ورود شاگرد
# =========================================================

@app.route("/student/login/<coach_code>", methods=["GET", "POST"])
def student_login(coach_code):

    conn = get_db()

    coach = conn.execute("""
        SELECT id, name, phone, coach_code
        FROM coaches
        WHERE coach_code = ?
    """, (coach_code,)).fetchone()

    if not coach:
        conn.close()
        return "لینک مربی نامعتبر است.", 404

    if "student_id" in session:

        student = conn.execute("""
            SELECT id, coach_id
            FROM students
            WHERE id = ?
        """, (session["student_id"],)).fetchone()

        if student and student["coach_id"] == coach["id"]:
            conn.close()
            return redirect(url_for("student_panel"))

        session.pop("student_id", None)

    error = None

    if request.method == "POST":

        phone = request.form.get("phone", "").strip()

        student = conn.execute("""
            SELECT id
            FROM students
            WHERE coach_id = ? AND phone = ?
        """, (coach["id"], phone)).fetchone()

        if not student:

            conn.close()

            return render_template(
                "student_login.html",
                coach=coach,
                error="این شماره برای این مربی ثبت‌نام نشده است. ابتدا ثبت‌نام کنید."
            )

        session["student_id"] = student["id"]
        session["student_coach_code"] = coach["coach_code"]

        conn.close()

        return redirect(url_for("student_panel"))

    conn.close()

    return render_template(
        "student_login.html",
        coach=coach,
        error=error
    )


# =========================================================
# 6) خروج شاگرد
# =========================================================

@app.route("/student/logout")
def student_logout():

    coach_code = session.get("student_coach_code")

    session.pop("student_id", None)

    if coach_code:
        return redirect(
            url_for(
                "student_register",
                coach_code=coach_code
            )
        )

    return redirect(url_for("login"))


# =========================================================
# 7) پنل شاگرد
# =========================================================

@app.route("/student/panel")
@student_login_required
def student_panel():

    conn = get_db()

    student = conn.execute("""
        SELECT *
        FROM students
        WHERE id = ?
    """, (session["student_id"],)).fetchone()

    if not student:

        session.pop(
            "student_id",
            None
        )

        conn.close()

        return redirect(
            url_for("student_login")
        )

    coach = conn.execute("""
        SELECT name, phone
        FROM coaches
        WHERE id = ?
    """, (student["coach_id"],)).fetchone()

    programs = conn.execute("""
        SELECT
            id,
            program_name,
            share_token,
            created_at
        FROM programs
        WHERE student_id = ?
          AND status = 'sent'
        ORDER BY created_at DESC
    """, (student["id"],)).fetchall()

    conn.close()

    return render_template(
        "student_panel.html",
        coach=dict(coach) if coach else {},
        programs=[dict(p) for p in programs]
    )

# =========================================================
# SUBSCRIBE PAGE
# =========================================================

@app.route("/subscribe")
@login_required
def subscribe():

    conn = get_db()

    plans = conn.execute("""
        SELECT * FROM plans WHERE is_active = TRUE ORDER BY id ASC
    """).fetchall()

    coach = conn.execute("""
        SELECT * FROM coaches WHERE id = ?
    """, (session["coach_id"],)).fetchone()

    trial_count = conn.execute("""
        SELECT COUNT(*) as cnt FROM trials WHERE coach_id = ?
    """, (session["coach_id"],)).fetchone()

    order_count = conn.execute("""
        SELECT COUNT(*) as cnt FROM orders WHERE coach_id = ?
    """, (session["coach_id"],)).fetchone()

    conn.close()

    has_used_trial = trial_count["cnt"] > 0
    has_ordered_before = order_count["cnt"] > 0

    trial_eligible = not has_used_trial and not has_ordered_before

    return render_template(
        "subscribe.html",
        plans=plans,
        coach=coach,
        trial_eligible=trial_eligible
    )

# =========================================================
# GET MY STUDENTS
# =========================================================

@app.route("/api/my-students")
@login_required
def get_my_students():

    conn = get_db()

    students = conn.execute("""
        SELECT id, name, phone
        FROM students
        WHERE coach_id = ?
        ORDER BY name ASC
    """, (session["coach_id"],)).fetchall()

    conn.close()

    return jsonify([
        {
            "id": student["id"],
            "name": student["name"],
            "phone": student["phone"]
        }
        for student in students
    ])



@app.route("/api/program/<int:program_id>/send", methods=["POST"])
@login_required
def send_program(program_id):

    data = request.get_json() or {}

    student_id = data.get("student_id")

    if not student_id:
        return jsonify({
            "success": False,
            "message": "شاگرد انتخاب نشده است."
        }), 400

    conn = get_db()

    # بررسی اینکه برنامه متعلق به همین مربی باشد
    program = conn.execute("""
        SELECT
            id,
            share_token,
            status
        FROM programs
        WHERE id = ? AND coach_id = ?
    """, (
        program_id,
        session["coach_id"]
    )).fetchone()

    if not program:
        conn.close()

        return jsonify({
            "success": False,
            "message": "برنامه پیدا نشد."
        }), 404

    # بررسی اینکه شاگرد متعلق به همین مربی باشد
    student = conn.execute("""
        SELECT
            id,
            name
        FROM students
        WHERE id = ? AND coach_id = ?
    """, (
        student_id,
        session["coach_id"]
    )).fetchone()

    if not student:
        conn.close()

        return jsonify({
            "success": False,
            "message": "این شاگرد متعلق به شما نیست."
        }), 403

    # اگر برنامه لینک نداشته باشد، لینک بساز
    token = program["share_token"]

    if not token:
        token = secrets.token_urlsafe(16)

    # ارسال برنامه به شاگرد
    conn.execute("""
        UPDATE programs
        SET
            share_token = ?,
            status = 'sent',
            student_id = ?
        WHERE id = ? AND coach_id = ?
    """, (
        token,
        student_id,
        program_id,
        session["coach_id"]
    ))

    conn.commit()
    conn.close()

    share_url = url_for(
        "view_shared_program",
        share_token=token,
        _external=True
    )

    return jsonify({
        "success": True,
        "share_url": share_url,
        "student_name": student["name"]
    })

# =========================================================
# ساخت داده‌ی برنامه (مشترک بین شاگرد و مربی)
# =========================================================

def build_program_payload(row):

    data = dict(row)

    try:
        data["program_data"] = json.loads(data["program_data"])
    except Exception:
        data["program_data"] = []

    try:
        data["sizes"] = json.loads(data["sizes"]) if data.get("sizes") else {}
    except Exception:
        data["sizes"] = {}

    fake_coach = {
        "plan_id": data.get("coach_plan_id"),
        "plan_expires_at": data.get("coach_plan_expires_at")
    }

    plan = get_active_plan(fake_coach)

    data["has_custom_logo"] = bool(plan and plan["has_custom_logo"])
    data["plan_key"] = plan["plan_key"] if plan else "basic"

    return data


PROGRAM_JOIN_SELECT = """
    SELECT
        p.*,
        c.name AS coach_name,
        c.job_title,
        c.social_address,
        c.phone_number,
        c.footer_text,
        c.plan_id AS coach_plan_id,
        c.plan_expires_at AS coach_plan_expires_at
    FROM programs p
    JOIN coaches c ON c.id = p.coach_id
"""


# =========================================================
# صفحه برنامه برای شاگرد
# =========================================================

@app.route("/program/<share_token>")
def view_shared_program(share_token):

    conn = get_db()

    program = conn.execute("""
        SELECT * FROM programs WHERE share_token = ? AND status = 'sent'
    """, (share_token,)).fetchone()

    conn.close()

    if not program:
        return "این برنامه پیدا نشد یا هنوز ارسال نشده است.", 404

    return render_template(
        "program_view.html",
        program=dict(program),
        is_coach=False,
        data_url=url_for("get_shared_program_data", share_token=share_token)
    )


@app.route("/api/program/shared/<share_token>")
def get_shared_program_data(share_token):

    conn = get_db()

    row = conn.execute(
        PROGRAM_JOIN_SELECT + " WHERE p.share_token = ? AND p.status = 'sent'",
        (share_token,)
    ).fetchone()

    conn.close()

    if not row:
        return jsonify({"success": False, "message": "پیدا نشد."}), 404

    return jsonify({"success": True, "program": build_program_payload(row)})


# =========================================================
# صفحه برنامه برای مربی (همان قالب شاگرد + دکمه تصویر)
# =========================================================

@app.route("/coach/program/<int:program_id>")
@login_required
def coach_view_program(program_id):

    conn = get_db()

    program = conn.execute("""
        SELECT * FROM programs WHERE id = ? AND coach_id = ?
    """, (program_id, session["coach_id"])).fetchone()

    conn.close()

    if not program:
        return "برنامه پیدا نشد.", 404

    return render_template(
        "program_view.html",
        program=dict(program),
        is_coach=True,
        data_url=url_for("coach_program_data", program_id=program_id)
    )


@app.route("/api/coach/program/<int:program_id>/data")
@login_required
def coach_program_data(program_id):

    conn = get_db()

    row = conn.execute(
        PROGRAM_JOIN_SELECT + " WHERE p.id = ? AND p.coach_id = ?",
        (program_id, session["coach_id"])
    ).fetchone()

    conn.close()

    if not row:
        return jsonify({"success": False, "message": "پیدا نشد."}), 404

    return jsonify({"success": True, "program": build_program_payload(row)})


# =========================================================
# خروجی PDF (برای همه مربی‌ها)
# =========================================================

@app.route("/api/coach/program/<int:program_id>/pdf", methods=["POST"])
@login_required
def export_coach_program_pdf(program_id):

    data = request.get_json(silent=True)

    if not data or not data.get("html"):
        return jsonify({"success": False, "message": "محتوایی ارسال نشده است."}), 400

    # محدودیت حجم ورودی (جلوگیری از سوءاستفاده)
    if len(data["html"]) > 2_000_000:
        return jsonify({"success": False, "message": "حجم محتوا بیش از حد مجاز است."}), 413

    conn = get_db()

    program = conn.execute(
        "SELECT * FROM programs WHERE id = ? AND coach_id = ?",
        (program_id, session["coach_id"])
    ).fetchone()

    coach = conn.execute(
        "SELECT * FROM coaches WHERE id = ?",
        (session["coach_id"],)
    ).fetchone()

    conn.close()

    if not program:
        return jsonify({"success": False, "message": "برنامه پیدا نشد."}), 404

    try:
        base_dir = os.path.dirname(os.path.abspath(__file__))

        font_path = os.path.join(base_dir, "static", "font", "Vazirmatn-Regular.ttf")
        css_path = os.path.join(base_dir, "static", get_pdf_style_filename(coach))

        with open(font_path, "rb") as f:
            font_base64 = base64.b64encode(f.read()).decode("utf-8")

        with open(css_path, "r", encoding="utf-8") as f:
            css_content = f.read()

        full_html = f"""
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
    <meta charset="UTF-8">
    <style>
        @font-face {{
            font-family: "Vazirmatn";
            src: url("data:font/ttf;base64,{font_base64}") format("truetype");
            font-weight: 400;
            font-style: normal;
            font-display: block;
        }}
        html {{ direction: rtl; }}
        body {{ direction: rtl; font-family: "Vazirmatn", sans-serif; }}
        {css_content}
    </style>
</head>
<body>
    {data["html"]}
</body>
</html>
"""

        with sync_playwright() as p:

            browser = p.chromium.launch(
                channel="chromium",
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"]
            )

            context = browser.new_context()

            # هیچ درخواست شبکه‌ای (به جز data:) از داخل HTML مجاز نیست
            context.route(
                "**/*",
                lambda route: route.continue_()
                if route.request.url.startswith("data:")
                else route.abort()
            )

            page = context.new_page()
            page.set_default_timeout(30000)
            page.set_content(full_html, wait_until="load")
            page.evaluate("async () => { await document.fonts.ready; }")

            pdf_bytes = page.pdf(
                format="A4",
                print_background=True,
                margin={"top": "12mm", "right": "12mm", "bottom": "12mm", "left": "12mm"}
            )

            browser.close()

        buffer = BytesIO(pdf_bytes)
        buffer.seek(0)

        return send_file(
            buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name="program.pdf"
        )

    except Exception as e:
        print("PDF ERROR:", repr(e))
        return jsonify({"success": False, "message": f"خطا در ساخت PDF: {str(e)}"}), 500


# =========================================================
# LOGO UPLOAD
# =========================================================

ALLOWED_LOGO_EXT = {"png", "jpg", "jpeg", "webp"}
MAX_LOGO_SIZE = 2 * 1024 * 1024  # 2MB


def get_active_plan(coach):

    if not coach["plan_id"]:
        return None

    plan = get_plan(coach["plan_id"])

    if not plan:
        return None

    if coach["plan_expires_at"]:

        expires = datetime.fromisoformat(str(coach["plan_expires_at"]))

        if expires.tzinfo is not None:
            expires = expires.replace(tzinfo=None)

        if expires < datetime.now():
            return None

    return plan


PDF_STYLE_FILES = {
    "basic": "pdf_style_basic.css",
    "branded": "pdf_style_branded.css",
    "premium": "pdf_style_premium.css"
}


def get_pdf_style_filename(coach):

    plan = get_active_plan(coach)

    if not plan:
        return PDF_STYLE_FILES["basic"]

    return PDF_STYLE_FILES.get(
        plan["plan_key"],
        PDF_STYLE_FILES["basic"]
    )
# ========



# =========================================================
# SAVE BRAND PROFILE
# =========================================================

@app.route("/api/brand-profile", methods=["POST"])
@login_required
def save_brand_profile():

    conn = get_db()

    coach = conn.execute("""
        SELECT * FROM coaches WHERE id = ?
    """, (session["coach_id"],)).fetchone()

    plan = get_active_plan(coach)

    if not plan or not plan["has_custom_logo"]:
        conn.close()
        return jsonify({
            "success": False,
            "message": "این امکان فقط برای پلن برند شخصی فعال است."
        }), 403

    data = request.get_json()

    if not data:
        conn.close()
        return jsonify({"success": False, "message": "اطلاعاتی دریافت نشد."}), 400

    job_title = (data.get("job_title") or "").strip()
    social_address = (data.get("social_address") or "").strip()
    phone_number = (data.get("phone_number") or "").strip()
    footer_text = (data.get("footer_text") or "").strip()

    if phone_number and not phone_number.replace("+", "").isdigit():
        conn.close()
        return jsonify({
            "success": False,
            "message": "شماره تماس فقط باید شامل عدد باشد."
        }), 400

    conn.execute("""
        UPDATE coaches
        SET job_title = ?, social_address = ?, phone_number = ?, footer_text = ?
        WHERE id = ?
    """, (job_title, social_address, phone_number,footer_text, coach["id"]))

    conn.commit()
    conn.close()

    return jsonify({"success": True})


# =========================================================
# ACTIVATE FREE TRIAL
# =========================================================

@app.route("/api/trial/<int:plan_id>", methods=["POST"])
@login_required
def activate_trial(plan_id):

    plan = get_plan(plan_id)

    if not plan:
        return jsonify({"success": False, "message": "پلن پیدا نشد."}), 404

    conn = get_db()

    trial_count = conn.execute("""
        SELECT COUNT(*) as cnt FROM trials WHERE coach_id = ?
    """, (session["coach_id"],)).fetchone()

    order_count = conn.execute("""
        SELECT COUNT(*) as cnt FROM orders WHERE coach_id = ?
    """, (session["coach_id"],)).fetchone()

    if trial_count["cnt"] > 0 or order_count["cnt"] > 0:
        conn.close()
        return jsonify({
            "success": False,
            "message": "تست رایگان فقط برای کاربران تازه‌وارد قابل استفاده است."
        }), 403

    now = datetime.now()
    trial_days = plan["trial_days"] or 3
    expires_at = now + timedelta(days=trial_days)

    conn.execute("""
        INSERT INTO trials (coach_id, plan_id, started_at, expires_at, status)
        VALUES (?, ?, ?, ?, 'active')
    """, (
        session["coach_id"],
        plan_id,
        now.isoformat(),
        expires_at.isoformat()
    ))

    conn.execute("""
        UPDATE coaches
        SET plan_id = ?,
            plan_started_at = ?,
            plan_expires_at = ?,
            monthly_limit = ?,
            monthly_used = 0,
            usage_month = ?
        WHERE id = ?
    """, (
        plan_id,
        now.isoformat(),
        expires_at.isoformat(),
        plan["trial_quota"] or 3,
        now.strftime("%Y-%m"),
        session["coach_id"]
    ))

    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "message": f"تست رایگان برای {trial_days} بار فعال شد."
    })


# =========================================================
# CREATE ORDER + PAYMENT RECEIPT
# =========================================================

ALLOWED_RECEIPT_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

MAX_RECEIPT_SIZE = 5 * 1024 * 1024


@app.route("/api/order", methods=["POST"])
@login_required
def create_order():

    try:

        plan_id = request.form.get("plan_id")
        tracking_code = request.form.get("tracking_code", "").strip()
        receipt = request.files.get("receipt")


        # بررسی پلن

        if not plan_id:

            return jsonify({
                "success": False,
                "message": "پلن انتخاب نشده است."
            }), 400


        try:

            plan_id = int(plan_id)

        except ValueError:

            return jsonify({
                "success": False,
                "message": "شناسه پلن نامعتبر است."
            }), 400


        plan = get_plan(plan_id)


        if not plan:

            return jsonify({
                "success": False,
                "message": "پلن نامعتبر است."
            }), 400


        # بررسی کد پیگیری

        if not tracking_code:

            return jsonify({
                "success": False,
                "message": "شماره تماس را وارد کنید."
            }), 400


        # بررسی رسید

        if not receipt or receipt.filename == "":

            return jsonify({
                "success": False,
                "message": "لطفاً تصویر رسید پرداخت را انتخاب کنید."
            }), 400


        # بررسی پسوند فایل

        if "." not in receipt.filename:

            return jsonify({
                "success": False,
                "message": "فرمت فایل معتبر نیست."
            }), 400


        extension = receipt.filename.rsplit(".", 1)[1].lower()


        if extension not in ALLOWED_RECEIPT_EXTENSIONS:

            return jsonify({
                "success": False,
                "message": "فقط تصاویر JPG، JPEG، PNG و WEBP مجاز هستند."
            }), 400


        # خواندن فایل

        receipt_data = receipt.read()


        # بررسی حجم

        if len(receipt_data) == 0:

            return jsonify({
                "success": False,
                "message": "فایل رسید خالی است."
            }), 400


        if len(receipt_data) > MAX_RECEIPT_SIZE:

            return jsonify({
                "success": False,
                "message": "حجم تصویر رسید نباید بیشتر از ۵ مگابایت باشد."
            }), 400


        # جلوگیری از ارسال سفارش تکراری pending

        conn = get_db()


        existing_order = conn.execute("""
            SELECT id
            FROM orders
            WHERE coach_id = ?
              AND plan_id = ?
              AND status = 'pending'
            LIMIT 1
        """, (
            session["coach_id"],
            plan_id
        )).fetchone()


        if existing_order:

            conn.close()

            return jsonify({
                "success": False,
                "message": "شما قبلاً یک درخواست در حال بررسی برای این پلن دارید."
            }), 400


        # ذخیره سفارش و تصویر رسید

        conn.execute("""
            INSERT INTO orders
            (
                coach_id,
                plan_id,
                amount,
                tracking_code,
                receipt_data,
                receipt_filename,
                receipt_mimetype,
                status,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """, (
            session["coach_id"],
            plan_id,
            plan["price"],
            tracking_code,
            psycopg2.Binary(receipt_data),
            secure_filename(receipt.filename),
            receipt.mimetype or "image/jpeg",
            datetime.now().isoformat()
        ))


        conn.commit()

        conn.close()


        return jsonify({
            "success": True,
            "message": "رسید پرداخت با موفقیت ارسال شد و پس از بررسی، اشتراک شما فعال خواهد شد."
        })


    except Exception as e:

        print("ORDER ERROR:", repr(e))


        try:

            conn.rollback()
            conn.close()

        except:

            pass


        return jsonify({
            "success": False,
            "message": ".خطایی در ثبت درخواست پرداخت رخ داد. در صورت عدم حل مشکل با پشتیبانی ارتباط بگبرید."
        }), 500


# =========================================================
# PLANNER
# =========================================================

@app.route("/planner")
@login_required
def planner():

    conn = get_db()

    coach = conn.execute("""
        SELECT * FROM coaches WHERE id = ?
    """, (session["coach_id"],)).fetchone()

    conn.close()

    if not coach:
        session.clear()
        return redirect(url_for("login"))

    # =====================================================
    # به‌روزرسانی مصرف ماهانه
    # =====================================================

    coach = reset_monthly_usage(coach)

    # =====================================================
    # بررسی اشتراک
    # =====================================================

    plan = get_active_plan(coach)

    subscription_active = bool(plan)

    # =====================================================
    # امکانات پلن
    # =====================================================

    has_custom_logo = bool(
        plan and plan["has_custom_logo"]
    )

    plan_key = (
        plan["plan_key"]
        if plan
        else "basic"
    )

    # =====================================================
    # سهمیه
    # =====================================================

    if plan and plan["monthly_quota"] is None:

        remaining = "نامحدود"

    else:

        remaining = max(
            0,
            coach["monthly_limit"] - coach["monthly_used"]
        )

    # =====================================================
    # ارسال اطلاعات به planner.html
    # =====================================================

    return render_template(
        "planner.html",
        coach=coach,
        remaining=remaining,
        has_custom_logo=has_custom_logo,
        plan_key=plan_key,
        subscription_active=subscription_active
    )


@app.route("/exercises")
def exercises_page():
    return render_template("exercises.html")
# =========================================================
# GET PROGRAM HISTORY
# =========================================================

@app.route("/api/programs")
@login_required
def api_programs():
    conn = get_db()

    rows = conn.execute("""
        SELECT
            id,
            athlete_name,
            program_name,
            created_at,
            share_token,
            status,
            student_id
        FROM programs
        WHERE coach_id = ?
        ORDER BY id DESC
    """, (session["coach_id"],)).fetchall()

    conn.close()

    programs = []

    for row in rows:
        programs.append({
            "id": row["id"],
            "athlete_name": row["athlete_name"],
            "program_name": row["program_name"],
            "created_at": row["created_at"],
            "share_token": row["share_token"],
            "status": row["status"],
            "student_id": row["student_id"]
        })

    return jsonify({
        "success": True,
        "programs": programs
    })

# ===========
# ساخت لینک برنامه
# ===========

@app.route("/api/program/<int:program_id>/link")
@login_required
def get_program_link(program_id):

    conn = get_db()

    program = conn.execute("""
        SELECT id, share_token, status
        FROM programs
        WHERE id = ? AND coach_id = ?
    """, (
        program_id,
        session["coach_id"]
    )).fetchone()

    if not program:
        conn.close()

        return jsonify({
            "success": False,
            "message": "برنامه پیدا نشد."
        }), 404

    # اگر برنامه قبلاً لینک داشته، همان لینک را نگه می‌داریم
    token = program["share_token"]

    # اگر لینک نداشته، یک لینک جدید می‌سازیم
    if not token:
        token = secrets.token_urlsafe(16)

        conn.execute("""
            UPDATE programs
            SET share_token = ?
            WHERE id = ? AND coach_id = ?
        """, (
            token,
            program_id,
            session["coach_id"]
        ))

        conn.commit()

    conn.close()

    share_url = url_for(
        "view_shared_program",
        share_token=token,
        _external=True
    )

    return jsonify({
        "success": True,
        "share_url": share_url
    })


# =========================================================
# GET ONE PROGRAM
# =========================================================

@app.route("/api/program/<int:program_id>", methods=["GET"])
@login_required
def get_program(program_id):

    conn = get_db()

    program = conn.execute("""
        SELECT * FROM programs
        WHERE id = ? AND coach_id = ?
    """, (program_id, session["coach_id"])).fetchone()

    conn.close()

    if not program:
        return jsonify({"success": False, "message": "برنامه پیدا نشد."}), 404

    data = dict(program)

    try:
        data["program_data"] = json.loads(data["program_data"])
    except:
        data["program_data"] = []

    try:
        data["sizes"] = json.loads(data["sizes"]) if data.get("sizes") else {}
    except:
        data["sizes"] = {}

    return jsonify({"success": True, "program": data})


# =========================================================
# SAVE PROGRAM
# =========================================================

@app.route("/api/program", methods=["POST"])
@login_required
def save_program():

    conn = get_db()

    coach = conn.execute("""
        SELECT * FROM coaches WHERE id = ?
    """, (session["coach_id"],)).fetchone()

    conn.close()

    if not coach:
        return jsonify({
            "success": False,
            "message": "حساب مربی پیدا نشد."
        }), 401

    # ==========================================
    # بررسی فعال بودن اشتراک
    # ==========================================

    plan = get_active_plan(coach)

    if not plan:
        return jsonify({
            "success": False,
            "subscription_expired": True,
            "message": "زمان اشتراک شما به پایان رسیده است. برای ذخیره برنامه، ابتدا اشتراک خود را تهیه یا تمدید کنید."
        }), 403

    # ==========================================
    # دریافت اطلاعات برنامه
    # ==========================================

    data = request.get_json()

    if not data:
        return jsonify({
            "success": False,
            "message": "اطلاعات برنامه دریافت نشد."
        }), 400

    if not data.get("athlete_name"):
        return jsonify({
            "success": False,
            "message": "نام ورزشکار را وارد کنید."
        }), 400

    if not data.get("program_name"):
        return jsonify({
            "success": False,
            "message": "نام برنامه را وارد کنید."
        }), 400

    days = data.get("days", [])

    if not days:
        return jsonify({
            "success": False,
            "message": "حداقل یک روز تمرین انتخاب کنید."
        }), 400

    # ==========================================
    # ذخیره برنامه
    # ==========================================

    conn = get_db()

    cursor = conn.execute("""
        INSERT INTO programs
        (coach_id, athlete_name, athlete_age, athlete_height, athlete_weight,
         athlete_goal, athlete_gender, sizes, program_name, program_data,
         notes, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        RETURNING id
    """, (
        coach["id"],
        data.get("athlete_name", ""),
        data.get("athlete_age", ""),
        data.get("athlete_height", ""),
        data.get("athlete_weight", ""),
        data.get("athlete_goal", ""),
        data.get("athlete_gender", ""),
        json.dumps(data.get("sizes", {}), ensure_ascii=False),
        data.get("program_name", ""),
        json.dumps(days, ensure_ascii=False),
        data.get("notes", ""),
        datetime.now().isoformat()
    ))

    new_program_id = cursor.fetchone()["id"]

    conn.commit()
    conn.close()

    # ==========================================
    # پاسخ موفق
    # ==========================================

    return jsonify({
        "success": True,
        "remaining": "نامحدود",
        "program_id": new_program_id
    })

# =========================================================
# DELETE PROGRAM
# =========================================================

@app.route("/api/program/<int:program_id>", methods=["DELETE"])
@login_required
def delete_program(program_id):

    conn = get_db()

    result = conn.execute("""
        DELETE FROM programs
        WHERE id = ? AND coach_id = ?
    """, (program_id, session["coach_id"]))

    conn.commit()
    conn.close()

    if result.rowcount == 0:
        return jsonify({"success": False, "message": "برنامه پیدا نشد."}), 404

    return jsonify({"success": True, "message": "برنامه حذف شد."})



def generate_program_pdf_response(coach, html_content):
    plan = get_active_plan(coach)
    is_basic = (not plan) or (plan["plan_key"] == "basic")
 
    if is_basic:
        soup = BeautifulSoup(html_content, "html.parser")
        for class_name in ["preview-size-boxes", "bmi-box", "sizes-box"]:
            for tag in soup.find_all(class_=class_name):
                tag.decompose()
        html_content = str(soup)
 
    pdf_style_filename = get_pdf_style_filename(coach)
 
    base_dir = os.path.dirname(os.path.abspath(__file__))
 
    font_path = os.path.join(
        base_dir,
        "static",
        "font",
        "Vazirmatn-Regular.ttf"
    )
 
    if not os.path.isfile(font_path):
        return None, {
            "success": False,
            "message": f"فونت پیدا نشد: {font_path}"
        }
 
    with open(font_path, "rb") as font_file:
        font_base64 = base64.b64encode(
            font_file.read()
        ).decode("utf-8")
 
    pdf_css_path = os.path.join(
        base_dir,
        "static",
        pdf_style_filename
    )
 
    if not os.path.isfile(pdf_css_path):
        return None, {
            "success": False,
            "message": f"فایل PDF CSS پیدا نشد: {pdf_css_path}"
        }
 
    with open(pdf_css_path, "r", encoding="utf-8") as css_file:
        css_content = css_file.read()
 
    full_html = f"""
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
    <meta charset="UTF-8">
    <style>
        @font-face {{
            font-family: "Vazirmatn";
            src: url("data:font/ttf;base64,{font_base64}")
                format("truetype");
            font-weight: 400;
            font-style: normal;
            font-display: block;
        }}
 
        html {{
            direction: rtl;
        }}
 
        body {{
            direction: rtl;
            font-family: "Vazirmatn", sans-serif;
        }}
 
        {css_content}
    </style>
</head>
<body>
    {html_content}
</body>
</html>
"""
 
    with sync_playwright() as p:
 
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage"
            ]
        )
 
        page = browser.new_page()
 
        page.set_content(
            full_html,
            wait_until="load"
        )
 
        page.evaluate(
            "async () => { await document.fonts.ready; }"
        )
 
        pdf_bytes = page.pdf(
            format="A4",
            print_background=True,
            margin={
                "top": "12mm",
                "right": "12mm",
                "bottom": "12mm",
                "left": "12mm"
            }
        )
 
        browser.close()
 
    pdf_buffer = BytesIO()
    pdf_buffer.write(pdf_bytes)
    pdf_buffer.seek(0)
 
    response = send_file(
        pdf_buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name="program.pdf"
    )
 
    return response, None
 
 
# ---------------------------------------------------------------------
# بخش B: روت PDF برای صفحه شاگرد
# ---------------------------------------------------------------------
 
@app.route("/api/program/pdf/shared/<share_token>", methods=["POST"])
def export_shared_program_pdf(share_token):
 
    data = request.get_json()
 
    if not data or not data.get("html"):
        return jsonify({
            "success": False,
            "message": "محتوایی برای تبدیل به PDF ارسال نشده است."
        }), 400
 
    try:
 
        conn = get_db()
 
        program = conn.execute("""
            SELECT * FROM programs WHERE share_token = ? AND status = 'sent'
        """, (share_token,)).fetchone()
 
        if not program:
            conn.close()
            return jsonify({"success": False, "message": "برنامه پیدا نشد."}), 404
 
        coach = conn.execute("""
            SELECT * FROM coaches WHERE id = ?
        """, (program["coach_id"],)).fetchone()
 
        conn.close()
 
        plan = get_active_plan(coach)
        is_basic = (not plan) or (plan["plan_key"] == "basic")
 
        html_content = data["html"]
 
        if is_basic:
            soup = BeautifulSoup(html_content, "html.parser")
            for class_name in ["preview-size-boxes", "bmi-box", "sizes-box"]:
                for tag in soup.find_all(class_=class_name):
                    tag.decompose()
            html_content = str(soup)
 
        pdf_style_filename = get_pdf_style_filename(coach)
 
        base_dir = os.path.dirname(os.path.abspath(__file__))
 
        font_path = os.path.join(base_dir, "static", "font", "Vazirmatn-Regular.ttf")
 
        if not os.path.isfile(font_path):
            return jsonify({
                "success": False,
                "message": f"فونت پیدا نشد: {font_path}"
            }), 500
 
        with open(font_path, "rb") as font_file:
            font_base64 = base64.b64encode(font_file.read()).decode("utf-8")
 
        pdf_css_path = os.path.join(base_dir, "static", pdf_style_filename)
 
        if not os.path.isfile(pdf_css_path):
            return jsonify({
                "success": False,
                "message": f"فایل PDF CSS پیدا نشد: {pdf_css_path}"
            }), 500
 
        with open(pdf_css_path, "r", encoding="utf-8") as css_file:
            css_content = css_file.read()
 
        full_html = f"""
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
    <meta charset="UTF-8">
    <style>
        @font-face {{
            font-family: "Vazirmatn";
            src: url("data:font/ttf;base64,{font_base64}") format("truetype");
            font-weight: 400;
            font-style: normal;
            font-display: block;
        }}
        html {{ direction: rtl; }}
        body {{ direction: rtl; font-family: "Vazirmatn", sans-serif; }}
        {css_content}
    </style>
</head>
<body>
    {html_content}
</body>
</html>
"""
 
        with sync_playwright() as p:
 
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"]
            )
 
            page = browser.new_page()
            page.set_content(full_html, wait_until="load")
 
            page.evaluate("""
                async () => { await document.fonts.ready; }
            """)
 
            pdf_bytes = page.pdf(
                format="A4",
                print_background=True,
                margin={"top": "12mm", "right": "12mm", "bottom": "12mm", "left": "12mm"}
            )
 
            browser.close()
 
        pdf_buffer = BytesIO()
        pdf_buffer.write(pdf_bytes)
        pdf_buffer.seek(0)
 
        return send_file(
            pdf_buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name="program.pdf"
        )
 
    except Exception as e:
 
        print("SHARED PDF ERROR:", repr(e))
 
        return jsonify({
            "success": False,
            "message": f"خطا در ساخت PDF: {str(e)}"
        }), 500
 
 
# ---------------------------------------------------------------------
# بخش C: روت PDF برای پلنر مربی
# ---------------------------------------------------------------------
 
@app.route("/api/program/pdf", methods=["POST"])
@login_required
def export_program_pdf():
 
    data = request.get_json()
 
    if not data or not data.get("html"):
        return jsonify({
            "success": False,
            "message": "محتوایی برای تبدیل به PDF ارسال نشده است."
        }), 400
 
    try:
 
        conn = get_db()
 
        coach = conn.execute("""
            SELECT * FROM coaches WHERE id = ?
        """, (session["coach_id"],)).fetchone()
 
        conn.close()
        
        plan = get_active_plan(coach)
        is_basic = (not plan) or (plan["plan_key"] == "basic")    # <-- جدید
 
        html_content = data["html"]                               # <-- جدید
 
        if is_basic:                                               # <-- جدید
            soup = BeautifulSoup(html_content, "html.parser")
            for class_name in ["preview-size-boxes", "bmi-box", "sizes-box"]:
                for tag in soup.find_all(class_=class_name):
                    tag.decompose()
            html_content = str(soup)
 
        pdf_style_filename = get_pdf_style_filename(coach)
 
        base_dir = os.path.dirname(os.path.abspath(__file__))
 
        font_path = os.path.join(
            base_dir,
            "static",
            "font",
            "Vazirmatn-Regular.ttf"
        )
 
        
 
        if not os.path.isfile(font_path):
            return jsonify({
                "success": False,
                "message": f"فونت پیدا نشد: {font_path}"
            }), 500
 
        with open(font_path, "rb") as font_file:
            font_base64 = base64.b64encode(
                font_file.read()
            ).decode("utf-8")
 
        pdf_css_path = os.path.join(
            base_dir,
            "static",
            pdf_style_filename
        )
 
        if not os.path.isfile(pdf_css_path):
            return jsonify({
                "success": False,
                "message": f"فایل PDF CSS پیدا نشد: {pdf_css_path}"
            }), 500
 
        with open(pdf_css_path, "r", encoding="utf-8") as css_file:
            css_content = css_file.read()
 
        html_content = data["html"]
 
        full_html = f"""
<!DOCTYPE html>
<html lang="fa" dir="rtl">
 
<head>
 
    <meta charset="UTF-8">
 
    <style>
 
        @font-face {{
            font-family: "Vazirmatn";
            src: url("data:font/ttf;base64,{font_base64}") format("truetype");
            font-weight: 400;
            font-style: normal;
            font-display: block;
        }}
 
        html {{
            direction: rtl;
        }}
 
        body {{
            direction: rtl;
            font-family: "Vazirmatn", sans-serif;
        }}
 
        {css_content}
 
    </style>
 
</head>
 
<body>
 
    {data["html"]}
 
</body>
 
</html>
"""
 
        with sync_playwright() as p:
 
            browser = p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage"
                ]
            )
 
            page = browser.new_page()
 
            page.set_content(
                full_html,
                wait_until="load"
            )
 
            page.evaluate("""
                async () => {
                    await document.fonts.ready;
                }
            """)
 
            pdf_bytes = page.pdf(
                format="A4",
                print_background=True,
                margin={
                    "top": "12mm",
                    "right": "12mm",
                    "bottom": "12mm",
                    "left": "12mm"
                }
            )
 
            browser.close()
 
        pdf_buffer = BytesIO()
        pdf_buffer.write(pdf_bytes)
        pdf_buffer.seek(0)
 
        return send_file(
            pdf_buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name="program.pdf"
        )
 
    except Exception as e:
 
        print("PDF ERROR:", repr(e))
 
        return jsonify({
            "success": False,
            "message": f"خطا در ساخت PDF: {str(e)}"
        }), 500
 


# =========================================================
# START
# =========================================================

init_db()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
