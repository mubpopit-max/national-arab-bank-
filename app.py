import os
import re
import secrets
import sqlite3
import json
import io
import urllib.request
import urllib.error

from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from functools import wraps

import bcrypt
from PIL import Image, UnidentifiedImageError
from dotenv import load_dotenv

from flask import (
    Flask,
    g,
    request,
    session,
    redirect,
    url_for,
    render_template_string,
    flash,
    send_from_directory,
)
from werkzeug.utils import secure_filename

load_dotenv()

# ============================================================
# NATIONAL ARAB BANK
#
# Production-Oriented Version
# DIGITAL STORE 249 API Integration & Account Funding System
# ============================================================


app = Flask(__name__)


SECRET_KEY = os.getenv("FLASK_SECRET_KEY")

if not SECRET_KEY:
    raise RuntimeError(
        "FLASK_SECRET_KEY is required"
    )


app.secret_key = SECRET_KEY

UPLOAD_FOLDER = os.path.abspath(os.getenv("PROMASTER_UPLOAD_FOLDER", "static/uploads"))
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv(
        "SESSION_COOKIE_SECURE",
        "1",
    ) == "1",
    SESSION_COOKIE_NAME=os.getenv("SESSION_COOKIE_NAME", "promaster_session"),
    PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 30,
)


DATABASE = os.getenv("PROMASTER_DATABASE", os.getenv("NAB_DATABASE", "promaster.db"))



FOUNDER_USERNAME = os.getenv("FOUNDER_USERNAME", "founder")
FOUNDER_NAME = os.getenv("FOUNDER_NAME", "مالك برو ماستر")
FOUNDER_ACCOUNT = os.getenv("FOUNDER_ACCOUNT", "")
FUNDING_RECEIVE_ACCOUNT = os.getenv("FUNDING_RECEIVE_ACCOUNT", "")

FOUNDER_INITIAL_BALANCE = 0


# ============================================================
# API CONFIGURATION
# DIGITAL STORE 249
# ============================================================

BANK_API_KEY = os.getenv(
    "BANK_API_KEY"
)

DIGITAL_STORE_API_KEY = os.getenv(
    "DIGITAL_STORE_API_KEY"
)

DIGITAL_STORE_API_BASE_URL = os.getenv(
    "DIGITAL_STORE_API_BASE_URL",
    "",
).rstrip("/")

API_TIMEOUT = int(
    os.getenv(
        "API_TIMEOUT",
        "15",
    )
)


# ============================================================
# DATABASE
# ============================================================


def get_db():

    if "db" not in g:

        g.db = sqlite3.connect(
            DATABASE,
            timeout=30,
            isolation_level=None,
        )

        g.db.row_factory = sqlite3.Row

        g.db.execute(
            "PRAGMA foreign_keys = ON"
        )

        g.db.execute(
            "PRAGMA journal_mode = WAL"
        )

        g.db.execute(
            "PRAGMA synchronous = FULL"
        )

        g.db.execute(
            "PRAGMA busy_timeout = 30000"
        )

    return g.db


@app.teardown_appcontext
def close_db(exception=None):

    database = g.pop(
        "db",
        None,
    )

    if database is not None:
        database.close()


def now():

    return datetime.now(
        timezone.utc
    ).isoformat()


def init_db():

    database = get_db()

    database.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            username TEXT UNIQUE NOT NULL,

            full_name TEXT NOT NULL,

            account_number TEXT UNIQUE NOT NULL,

            password_hash TEXT NOT NULL,

            pin_hash TEXT NOT NULL,

            balance INTEGER NOT NULL DEFAULT 0
                CHECK(balance >= 0),

            currency TEXT NOT NULL DEFAULT 'SDG',

            role TEXT NOT NULL DEFAULT 'customer',

            active INTEGER NOT NULL DEFAULT 1,

            created_at TEXT NOT NULL
        );


        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            reference TEXT UNIQUE NOT NULL,

            sender_account TEXT,

            receiver_account TEXT,

            amount INTEGER NOT NULL
                CHECK(amount > 0),

            sender_before INTEGER,

            sender_after INTEGER,

            receiver_before INTEGER,

            receiver_after INTEGER,

            type TEXT NOT NULL,

            status TEXT NOT NULL,

            comment TEXT,

            phone TEXT,

            created_at TEXT NOT NULL
        );


        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            username TEXT NOT NULL,

            title TEXT NOT NULL,

            message TEXT NOT NULL,

            reference TEXT,

            is_read INTEGER NOT NULL DEFAULT 0,

            created_at TEXT NOT NULL
        );


        CREATE TABLE IF NOT EXISTS idempotency_keys (
            key TEXT PRIMARY KEY,

            username TEXT NOT NULL,

            reference TEXT NOT NULL,

            created_at TEXT NOT NULL
        );


        CREATE TABLE IF NOT EXISTS external_transfers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            reference TEXT UNIQUE NOT NULL,

            idempotency_key TEXT UNIQUE NOT NULL,

            direction TEXT NOT NULL,

            bank_account TEXT,

            digital_store_account TEXT,

            amount INTEGER NOT NULL
                CHECK(amount > 0),

            status TEXT NOT NULL,

            error_message TEXT,

            created_at TEXT NOT NULL,

            updated_at TEXT NOT NULL
        );


        CREATE TABLE IF NOT EXISTS funding_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference TEXT UNIQUE NOT NULL,
            username TEXT NOT NULL,
            account_number TEXT NOT NULL,
            amount INTEGER NOT NULL CHECK(amount > 0),
            method TEXT NOT NULL,
            operation_number TEXT UNIQUE NOT NULL,
            receipt_image_path TEXT NOT NULL,
            note TEXT,
            status TEXT NOT NULL DEFAULT 'PENDING',
            founder_note TEXT,
            created_at TEXT NOT NULL,
            reviewed_at TEXT
        );


        CREATE TABLE IF NOT EXISTS founder_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference TEXT NOT NULL,
            type TEXT NOT NULL,
            amount INTEGER NOT NULL,
            before_balance INTEGER NOT NULL,
            after_balance INTEGER NOT NULL,
            beneficiary_account TEXT,
            beneficiary_name TEXT,
            actor_username TEXT NOT NULL,
            note TEXT,
            created_at TEXT NOT NULL
        );


        CREATE TABLE IF NOT EXISTS receiving_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL CHECK(provider IN ('FAWRY','BANKAK','BRAVO','BANK_TRANSFER')),
            method_name TEXT NOT NULL DEFAULT '',
            label TEXT NOT NULL,
            account_number TEXT NOT NULL,
            instructions TEXT NOT NULL DEFAULT '',
            qr_image_path TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(provider,account_number)
        );


        CREATE INDEX IF NOT EXISTS idx_transactions_sender
        ON transactions(sender_account);


        CREATE INDEX IF NOT EXISTS idx_transactions_receiver
        ON transactions(receiver_account);


        CREATE INDEX IF NOT EXISTS idx_notifications_user
        ON notifications(username);


        CREATE INDEX IF NOT EXISTS idx_users_account
        ON users(account_number);


        CREATE INDEX IF NOT EXISTS idx_users_username
        ON users(username);


        CREATE INDEX IF NOT EXISTS idx_external_reference
        ON external_transfers(reference);


        CREATE INDEX IF NOT EXISTS idx_external_idempotency
        ON external_transfers(idempotency_key);


        CREATE INDEX IF NOT EXISTS idx_external_status
        ON external_transfers(status);


        CREATE INDEX IF NOT EXISTS idx_funding_requests_ref
        ON funding_requests(reference);


        CREATE INDEX IF NOT EXISTS idx_funding_requests_op
        ON funding_requests(operation_number);
        """
    )


    # Optional one-time manager bootstrap. Never ship a fixed or unknown password hash.
    # If no secret is configured, the founder provisions the manager from /store/admin/managers.
    manager_account = "9274618"
    manager_username = "manager_" + manager_account
    manager_password = os.getenv("GENERAL_MANAGER_PASSWORD", "")
    manager_exists = database.execute(
        "SELECT 1 FROM users WHERE account_number=? OR username=?",
        (manager_account, manager_username),
    ).fetchone()
    if not manager_exists and manager_password:
        if len(manager_password) < 10 or len(manager_password.encode("utf-8")) > 72:
            raise RuntimeError("GENERAL_MANAGER_PASSWORD must be 10-72 bytes")
        manager_password_hash = bcrypt.hashpw(
            manager_password.encode("utf-8"), bcrypt.gensalt()
        ).decode("utf-8")
        manager_pin_hash = bcrypt.hashpw(
            secrets.token_hex(16).encode("utf-8"), bcrypt.gensalt()
        ).decode("utf-8")
        database.execute(
            """INSERT INTO users
               (username,full_name,account_number,password_hash,pin_hash,balance,currency,role,active,created_at)
               VALUES(?,?,?,?,?,0,'SDG','manager',1,?)""",
            (manager_username, "المدير العام للإمبراطورية", manager_account,
             manager_password_hash, manager_pin_hash, now()),
        )

    receiving_columns = {row["name"] for row in database.execute("PRAGMA table_info(receiving_accounts)").fetchall()}
    for column, definition in (
        ("method_name", "TEXT NOT NULL DEFAULT ''"),
        ("instructions", "TEXT NOT NULL DEFAULT ''"),
        ("qr_image_path", "TEXT NOT NULL DEFAULT ''"),
    ):
        if column not in receiving_columns:
            database.execute(f"ALTER TABLE receiving_accounts ADD COLUMN {column} {definition}")

    funding_columns = {row["name"] for row in database.execute("PRAGMA table_info(funding_requests)").fetchall()}
    for column, definition in (
        ("receiving_account_id", "INTEGER"),
        ("receiving_account_label", "TEXT NOT NULL DEFAULT ''"),
        ("receiving_account_number", "TEXT NOT NULL DEFAULT ''"),
    ):
        if column not in funding_columns:
            database.execute(f"ALTER TABLE funding_requests ADD COLUMN {column} {definition}")

    # No payment destination is preconfigured; the owner must add verified accounts.

    founder = database.execute(
        """
        SELECT id
        FROM users
        WHERE username = ?
        """,
        (
            FOUNDER_USERNAME,
        ),
    ).fetchone()


    if not founder:

        founder_password = os.getenv(
            "FOUNDER_PASSWORD"
        )

        founder_pin = os.getenv(
            "FOUNDER_PIN"
        )

        if not founder_password:
            raise RuntimeError(
                "FOUNDER_PASSWORD is required before first startup"
            )

        if not founder_pin:
            raise RuntimeError(
                "FOUNDER_PIN is required before first startup"
            )

        if not re.fullmatch(
            r"\d{4}",
            founder_pin,
        ):
            raise RuntimeError(
                "FOUNDER_PIN must contain exactly 4 digits"
            )

        if not re.fullmatch(
            r"\d{7}",
            FOUNDER_ACCOUNT,
        ):
            raise RuntimeError(
                "FOUNDER_ACCOUNT must contain exactly 7 digits"
            )

        password_hash = bcrypt.hashpw(
            founder_password.encode("utf-8"),
            bcrypt.gensalt(),
        ).decode("utf-8")

        pin_hash = bcrypt.hashpw(
            founder_pin.encode("utf-8"),
            bcrypt.gensalt(),
        ).decode("utf-8")

        database.execute(
            """
            INSERT INTO users (
                username,
                full_name,
                account_number,
                password_hash,
                pin_hash,
                balance,
                currency,
                role,
                active,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                FOUNDER_USERNAME,
                FOUNDER_NAME,
                FOUNDER_ACCOUNT,
                password_hash,
                pin_hash,
                FOUNDER_INITIAL_BALANCE,
                "SDG",
                "founder",
                1,
                now(),
            ),
        )


# ============================================================
# TRANSACTION HELPERS
# ============================================================


def begin_transaction(database):

    database.execute(
        "BEGIN IMMEDIATE"
    )


def rollback_safely(database):

    try:

        if database.in_transaction:
            database.rollback()

    except Exception:
        pass


def commit_safely(database):

    database.commit()


def generate_reference():

    database = get_db()

    for _ in range(100):

        reference = "".join(
            str(
                secrets.randbelow(10)
            )
            for _ in range(12)
        )

        exists = database.execute(
            """
            SELECT 1
            FROM transactions
            WHERE reference = ?
            """,
            (
                reference,
            ),
        ).fetchone()

        if not exists:

            external_exists = database.execute(
                """
                SELECT 1
                FROM external_transfers
                WHERE reference = ?
                """,
                (
                    reference,
                ),
            ).fetchone()

            if not external_exists:
                return reference

    raise RuntimeError(
        "تعذر إنشاء رقم عملية فريد."
    )


# ============================================================
# ACCOUNT NUMBER
# 7 DIGITS EXACTLY
# ============================================================


def generate_account_number():

    database = get_db()

    for _ in range(100):

        first_digit = str(
            secrets.randbelow(9) + 1
        )

        remaining_digits = "".join(
            str(
                secrets.randbelow(10)
            )
            for _ in range(6)
        )

        account_number = (
            first_digit
            + remaining_digits
        )

        if account_number == FUNDING_RECEIVE_ACCOUNT:
            continue

        if not re.fullmatch(
            r"\d{7}",
            account_number,
        ):
            continue

        exists = database.execute(
            """
            SELECT 1
            FROM users
            WHERE account_number = ?
            """,
            (
                account_number,
            ),
        ).fetchone()

        if not exists:
            return account_number

    raise RuntimeError(
        "تعذر إنشاء رقم حساب فريد من 7 أرقام."
    )


def create_notification(
    database,
    username,
    title,
    message,
    reference=None,
):

    database.execute(
        """
        INSERT INTO notifications (
            username,
            title,
            message,
            reference,
            is_read,
            created_at
        )
        VALUES (?, ?, ?, ?, 0, ?)
        """,
        (
            username,
            title,
            message,
            reference,
            now(),
        ),
    )


def parse_amount(value):

    value = (
        value or ""
    ).strip()

    if not value:

        raise ValueError(
            "الرجاء إدخال المبلغ."
        )

    try:

        amount_decimal = Decimal(
            value
        )

    except InvalidOperation:

        raise ValueError(
            "المبلغ غير صالح."
        )

    if not amount_decimal.is_finite():

        raise ValueError(
            "المبلغ غير صالح."
        )

    if amount_decimal <= 0:

        raise ValueError(
            "المبلغ يجب أن يكون أكبر من صفر."
        )

    if (
        amount_decimal
        != amount_decimal.to_integral_value()
    ):

        raise ValueError(
            "المبلغ يجب أن يكون بالجنيه الصحيح دون كسور."
        )

    amount = int(
        amount_decimal
    )

    if amount <= 0:

        raise ValueError(
            "المبلغ يجب أن يكون أكبر من صفر."
        )

    return amount


def verify_pin(
    user,
    pin,
):

    pin = (
        pin or ""
    ).strip()

    if not re.fullmatch(
        r"\d{4}",
        pin,
    ):

        raise ValueError(
            "رمز PIN يجب أن يكون 4 أرقام."
        )

    try:

        valid = bcrypt.checkpw(
            pin.encode("utf-8"),
            user[
                "pin_hash"
            ].encode("utf-8"),
        )

    except Exception:

        valid = False

    if not valid:

        raise ValueError(
            "رمز PIN غير صحيح."
        )


# ============================================================
# CSRF
# ============================================================


def get_csrf_token():

    if "csrf" not in session:

        session["csrf"] = (
            secrets.token_urlsafe(32)
        )

    return session["csrf"]


def verify_csrf():

    submitted = request.form.get(
        "csrf",
        "",
    )

    stored = session.get(
        "csrf",
        "",
    )

    if (
        not submitted
        or not stored
        or not secrets.compare_digest(
            submitted,
            stored,
        )
    ):

        raise ValueError(
            "رمز الحماية غير صالح أو منتهي."
        )


# ============================================================
# AUTH
# ============================================================


def current_user():

    username = session.get(
        "username"
    )

    if not username:
        return None

    return get_db().execute(
        """
        SELECT *
        FROM users
        WHERE username = ?
          AND active = 1
        """,
        (
            username,
        ),
    ).fetchone()


def login_required(function):

    @wraps(function)
    def wrapper(
        *args,
        **kwargs,
    ):

        if not current_user():

            return redirect(
                url_for("login")
            )

        return function(
            *args,
            **kwargs
        )

    return wrapper


def founder_required(function):

    @wraps(function)
    def wrapper(
        *args,
        **kwargs,
    ):

        user = current_user()

        if not user or user["role"] != "founder":

            return "Forbidden", 403

        return function(
            *args,
            **kwargs
        )

    return wrapper


def money(amount):

    try:

        return f"{int(amount):,}"

    except Exception:

        return "0"


@app.context_processor
def inject_globals():

    return {
        "csrf_token": get_csrf_token,
        "money": money,
    }


# ============================================================
# API HELPERS
# ============================================================


def api_error(
    message,
    status=400,
):

    return {
        "success": False,
        "error": message,
    }, status


def verify_bank_api_key():

    received_key = request.headers.get(
        "X-API-Key",
        "",
    )

    if not received_key:
        return False

    if not BANK_API_KEY:
        return False

    return secrets.compare_digest(
        received_key,
        BANK_API_KEY,
    )


def verify_digital_store_api_key():

    received_key = request.headers.get(
        "X-API-Key",
        "",
    )

    if not received_key:
        return False

    if not DIGITAL_STORE_API_KEY:
        return False

    return secrets.compare_digest(
        received_key,
        DIGITAL_STORE_API_KEY,
    )


def call_digital_store(
    method,
    path,
    payload=None,
    idempotency_key=None,
):

    if not DIGITAL_STORE_API_BASE_URL:

        raise RuntimeError(
            "DIGITAL_STORE_API_BASE_URL غير مضبوط."
        )

    if not DIGITAL_STORE_API_KEY:

        raise RuntimeError(
            "DIGITAL_STORE_API_KEY غير مضبوط."
        )

    url = (
        DIGITAL_STORE_API_BASE_URL
        + "/"
        + path.lstrip("/")
    )

    data = None

    if payload is not None:

        data = json.dumps(
            payload
        ).encode("utf-8")

    headers = {
        "X-API-Key":
            DIGITAL_STORE_API_KEY,

        "Content-Type":
            "application/json",

        "Accept":
            "application/json",
    }

    if BANK_API_KEY:

        headers[
            "X-Bank-API-Key"
        ] = BANK_API_KEY

    if idempotency_key:

        headers[
            "Idempotency-Key"
        ] = idempotency_key

    http_request = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method=method.upper(),
    )

    try:

        with urllib.request.urlopen(
            http_request,
            timeout=API_TIMEOUT,
        ) as response:

            raw = (
                response
                .read()
                .decode("utf-8")
            )

            if not raw:
                return {}

            return json.loads(
                raw
            )

    except urllib.error.HTTPError as error:

        try:

            raw = (
                error
                .read()
                .decode("utf-8")
            )

            details = json.loads(
                raw
            )

        except Exception:

            details = {
                "error":
                    str(error)
            }

        raise RuntimeError(
            details.get(
                "error",
                "DIGITAL STORE API error",
            )
        )

    except urllib.error.URLError as error:

        raise RuntimeError(
            "تعذر الاتصال بمنصة DIGITAL STORE."
        ) from error

    except TimeoutError as error:

        raise RuntimeError(
            "انتهت مهلة الاتصال بمنصة DIGITAL STORE."
        ) from error


# ============================================================
# HOME
# ============================================================


@app.get("/")
def home():

    if current_user():

        return redirect(
            url_for("account")
        )

    return redirect(
        url_for("login")
    )


# ============================================================
# LOGIN
# ============================================================


@app.route(
    "/login",
    methods=["GET", "POST"],
)
def login():

    if request.method == "POST":

        account_number = (
            request.form
            .get(
                "account_number",
                "",
            )
            .strip()
        )

        password = request.form.get(
            "password",
            "",
        )

        database = get_db()

        user = database.execute(
            """
            SELECT *
            FROM users
            WHERE account_number = ?
              AND active = 1
            """,
            (
                account_number,
            ),
        ).fetchone()

        valid = False

        if user:

            try:

                valid = bcrypt.checkpw(
                    password.encode("utf-8"),
                    user[
                        "password_hash"
                    ].encode("utf-8"),
                )

            except Exception:

                valid = False

        if valid:

            session.clear()

            session.permanent = True

            session[
                "username"
            ] = user["username"]

            session[
                "csrf"
            ] = secrets.token_urlsafe(32)

            return redirect(
                url_for("empire.home")
            )

        flash(
            "رقم الحساب أو كلمة المرور غير صحيحة."
        )

    return render_template_string(
        LOGIN_HTML
    )


# ============================================================
# REGISTER
# ============================================================


@app.route(
    "/register",
    methods=["GET", "POST"],
)
def register():

    if request.method == "POST":

        try:

            full_name = (
                request.form
                .get(
                    "full_name",
                    "",
                )
                .strip()
            )

            username = (
                request.form
                .get(
                    "username",
                    "",
                )
                .strip()
            )

            password = request.form.get(
                "password",
                "",
            )

            pin = (
                request.form
                .get(
                    "pin",
                    "",
                )
                .strip()
            )

            if not full_name:

                raise ValueError(
                    "الرجاء إدخال الاسم."
                )

            if not username:

                raise ValueError(
                    "الرجاء إدخال اسم المستخدم."
                )

            if len(username) > 50:

                raise ValueError(
                    "اسم المستخدم طويل جدًا."
                )

            if not password:

                raise ValueError(
                    "الرجاء إدخال كلمة المرور."
                )

            if len(password) < 8:
                raise ValueError(
                    "يجب ألا تقل كلمة المرور عن 8 أحرف."
                )

            if len(
                password.encode("utf-8")
            ) > 72:

                raise ValueError(
                    "كلمة المرور طويلة جدًا."
                )

            if not re.fullmatch(
                r"\d{4}",
                pin,
            ):

                raise ValueError(
                    "رمز PIN يجب أن يكون 4 أرقام."
                )

            database = get_db()

            username_exists = database.execute(
                """
                SELECT 1
                FROM users
                WHERE username = ?
                """,
                (
                    username,
                ),
            ).fetchone()

            if username_exists:

                raise ValueError(
                    "اسم المستخدم مستخدم بالفعل."
                )

            account_number = (
                generate_account_number()
            )

            if not re.fullmatch(
                r"\d{7}",
                account_number,
            ):

                raise RuntimeError(
                    "خطأ داخلي: رقم الحساب يجب أن يتكون من 7 أرقام."
                )

            account_exists = database.execute(
                """
                SELECT 1
                FROM users
                WHERE account_number = ?
                """,
                (
                    account_number,
                ),
            ).fetchone()

            if account_exists:

                raise RuntimeError(
                    "رقم الحساب موجود بالفعل."
                )

            password_hash = bcrypt.hashpw(
                password.encode("utf-8"),
                bcrypt.gensalt(),
            ).decode("utf-8")

            pin_hash = bcrypt.hashpw(
                pin.encode("utf-8"),
                bcrypt.gensalt(),
            ).decode("utf-8")

            database.execute(
                """
                INSERT INTO users (
                    username,
                    full_name,
                    account_number,
                    password_hash,
                    pin_hash,
                    balance,
                    currency,
                    role,
                    active,
                    created_at
                )
                VALUES (
                    ?,
                    ?,
                    ?,
                    ?,
                    ?,
                    0,
                    'SDG',
                    'customer',
                    1,
                    ?
                )
                """,
                (
                    username,
                    full_name,
                    account_number,
                    password_hash,
                    pin_hash,
                    now(),
                ),
            )

            database.commit()

            flash(
                "تم إنشاء الحساب بنجاح. "
                f"رقم حسابك هو: {account_number}"
            )

            return redirect(
                url_for("login")
            )

        except sqlite3.IntegrityError:

            flash(
                "تعذر إنشاء الحساب. "
                "اسم المستخدم أو رقم الحساب مستخدم بالفعل."
            )

        except Exception as error:

            flash(
                str(error)
            )

    return render_template_string(
        REGISTER_HTML
    )


# ============================================================
# LOGOUT
# ============================================================


@app.get("/logout")
def logout():

    session.clear()

    return redirect(
        url_for("login")
    )


# ============================================================
# ACCOUNT
# ============================================================


@app.get("/account")
@login_required
def account():
    return redirect(url_for("empire.home"))


@app.get("/account_details")
@login_required
def account_details():

    user = current_user()

    return render_template_string(
        ACCOUNT_DETAILS_HTML,
        user=user,
    )


# ============================================================
# ACCOUNT FUNDING (تغذية الحساب)
# ============================================================


@app.route(
    "/account/funding",
    methods=["GET", "POST"],
)
@login_required
def account_funding():

    user = current_user()
    database = get_db()

    if request.method == "POST":

        try:

            verify_csrf()

            amount = parse_amount(
                request.form.get("amount", "")
            )

            receiving_account_id = request.form.get("receiving_account_id", "").strip()
            if not receiving_account_id.isdigit():
                raise ValueError("اختر حساب الاستقبال الذي حوّلت إليه.")
            receiving_account = database.execute(
                "SELECT * FROM receiving_accounts WHERE id=? AND active=1",
                (int(receiving_account_id),),
            ).fetchone()
            if not receiving_account:
                raise ValueError("حساب الاستقبال المحدد غير متاح حالياً.")
            method = receiving_account["provider"]

            operation_number = request.form.get(
                "operation_number", ""
            ).strip()

            if not operation_number or len(operation_number) > 100:
                raise ValueError("رقم العملية مطلوب ويجب ألا يتجاوز 100 حرف.")

            note = request.form.get(
                "note", ""
            ).strip()

            file = request.files.get("receipt_image")

            if not operation_number:

                raise ValueError(
                    "رقم العملية إلزامي."
                )

            if not file or not file.filename:

                raise ValueError(
                    "صورة إشعار التحويل إلزامية."
                )

            if not allowed_file(file.filename):

                raise ValueError(
                    "امتداد الملف غير مسموح به. يرجى رفع صورة (PNG, JPG, JPEG, WEBP)."
                )

            existing_op = database.execute(
                """
                SELECT 1
                FROM funding_requests
                WHERE operation_number = ?
                """,
                (
                    operation_number,
                ),
            ).fetchone()

            if existing_op:

                raise ValueError(
                    "رقم العملية هذا تم تسجيله مسبقاً."
                )

            raw_image = file.read(5 * 1024 * 1024 + 1)
            if len(raw_image) > 5 * 1024 * 1024:
                raise ValueError("حجم صورة الإيصال يجب ألا يتجاوز 5 ميغابايت.")

            try:
                source = Image.open(io.BytesIO(raw_image))
                source.verify()
                source = Image.open(io.BytesIO(raw_image))
                if source.width > 5000 or source.height > 5000:
                    raise ValueError("أبعاد صورة الإيصال أكبر من المسموح.")
                secure_filename_str = f"rec_{secrets.token_hex(16)}.jpg"
                file_path = os.path.join(UPLOAD_FOLDER, secure_filename_str)
                source.convert("RGB").save(file_path, "JPEG", quality=88, optimize=True)
            except (UnidentifiedImageError, OSError):
                raise ValueError("الملف المرفوع ليس صورة صالحة.")

            reference = generate_reference()

            try:
                database.execute(
                    """
                    INSERT INTO funding_requests (
                        reference, username, account_number, amount, method,
                        operation_number, receipt_image_path, note, status, created_at,
                        receiving_account_id, receiving_account_label, receiving_account_number
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?)
                    """,
                    (
                        reference, user["username"], user["account_number"], amount,
                        method, operation_number, secure_filename_str, note[:500], now(),
                        receiving_account["id"], receiving_account["label"], receiving_account["account_number"],
                    ),
                )
            except Exception:
                try:
                    os.remove(file_path)
                except OSError:
                    pass
                raise

            create_notification(
                database,
                user["username"],
                "طلب تغذية حساب",
                (
                    f"تم إرسال طلب تغذية بقيمة "
                    f"{money(amount)} SDG "
                    f"بانتظار مراجعة المؤسس."
                ),
                reference,
            )

            database.commit()

            flash(
                "تم إرسال طلب تغذية الحساب بنجاح وهو قيد المراجعة."
            )

            return redirect(
                url_for("account_funding")
            )

        except Exception as error:

            flash(
                str(error)
            )

    user_requests = database.execute(
        """
        SELECT *
        FROM funding_requests
        WHERE username = ?
        ORDER BY id DESC
        LIMIT 50
        """,
        (
            user["username"],
        ),
    ).fetchall()

    receive_accounts = database.execute(
        "SELECT * FROM receiving_accounts WHERE active=1 ORDER BY id",
    ).fetchall()
    return render_template_string(
        FUNDING_HTML,
        user=user,
        receive_accounts=receive_accounts,
        user_requests=user_requests,
    )



@app.route("/founder/receiving-accounts",methods=["GET","POST"])
@login_required
@founder_required
def founder_receiving_accounts():
    database=get_db()
    providers={"FAWRY":"فوري","BANKAK":"بنكك","BRAVO":"برافو","BANK_TRANSFER":"تحويل بنكي"}
    if request.method=="POST":
        try:
            verify_csrf()
            action=(request.form.get("action") or "").strip()
            account_id=(request.form.get("account_id") or "").strip()
            if action=="add":
                provider=(request.form.get("provider") or "").strip()
                method_name=(request.form.get("method_name") or "").strip()
                label=(request.form.get("label") or "").strip()
                number=(request.form.get("account_number") or "").strip()
                instructions=(request.form.get("instructions") or "").strip()[:500]
                if provider not in providers or not 2<=len(method_name)<=80 or not 2<=len(label)<=80 or not re.fullmatch(r"[A-Za-z0-9\u0600-\u06FF +()._-]{4,50}",number):
                    raise ValueError("راجع اسم وسيلة الدفع واسم المستفيد ورقم الحساب.")
                database.execute("INSERT INTO receiving_accounts(provider,method_name,label,account_number,instructions,active,created_at,updated_at) VALUES(?,?,?,?,?,1,?,?)",
                                 (provider,method_name,label,number,instructions,now(),now()))
                database.commit()
                flash("تمت إضافة وسيلة الدفع.")
            elif action=="toggle":
                row=database.execute("SELECT * FROM receiving_accounts WHERE id=?",(account_id,)).fetchone()
                if not row: raise ValueError("الحساب غير موجود.")
                database.execute("UPDATE receiving_accounts SET active=?,updated_at=? WHERE id=?",(0 if row["active"] else 1,now(),account_id))
                database.commit()
                flash("تم تحديث حالة الحساب.")
            elif action=="delete":
                row=database.execute("SELECT * FROM receiving_accounts WHERE id=?",(account_id,)).fetchone()
                if not row: raise ValueError("الحساب غير موجود.")
                used=database.execute("SELECT 1 FROM funding_requests WHERE receiving_account_id=? LIMIT 1",(account_id,)).fetchone()
                if used:
                    database.execute("UPDATE receiving_accounts SET active=0,updated_at=? WHERE id=?",(now(),account_id))
                    flash("الحساب مرتبط بطلبات سابقة؛ تم إيقافه وإخفاؤه مع حفظ السجلات.")
                else:
                    database.execute("DELETE FROM receiving_accounts WHERE id=?",(account_id,))
                    flash("تم حذف الحساب.")
                database.commit()
            elif action=="update":
                provider=(request.form.get("provider") or "").strip()
                method_name=(request.form.get("method_name") or "").strip()
                label=(request.form.get("label") or "").strip()
                number=(request.form.get("account_number") or "").strip()
                instructions=(request.form.get("instructions") or "").strip()[:500]
                if provider not in providers or not 2<=len(method_name)<=80 or not 2<=len(label)<=80 or not re.fullmatch(r"[A-Za-z0-9\u0600-\u06FF +()._-]{4,50}",number):
                    raise ValueError("راجع اسم وسيلة الدفع واسم المستفيد ورقم الحساب.")
                database.execute("UPDATE receiving_accounts SET provider=?,method_name=?,label=?,account_number=?,instructions=?,updated_at=? WHERE id=?",
                                 (provider,method_name,label,number,instructions,now(),account_id))
                database.commit()
                flash("تم تحديث وسيلة الدفع.")
        except sqlite3.IntegrityError:
            database.rollback()
            flash("هذا الحساب مسجل بالفعل ضمن الوسيلة نفسها.")
        except Exception as exc:
            database.rollback()
            flash(str(exc))
        return redirect(url_for("founder_receiving_accounts"))
    rows=database.execute("SELECT * FROM receiving_accounts ORDER BY id DESC").fetchall()
    return render_template_string("""<!doctype html><html lang='ar' dir='rtl'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1,viewport-fit=cover'><meta name='theme-color' content='#0b5638'><title>حسابات الاستقبال</title><style>
*{box-sizing:border-box}body{margin:0;background:#f2f7f2;color:#193d2b;font:14px/1.6 system-ui,Arial;padding-bottom:24px}header{position:sticky;top:0;padding:14px;background:#fff;border-bottom:1px solid #dce8df;display:flex;justify-content:space-between;gap:8px;align-items:center}header b{font-size:16px}main{width:min(100% - 20px,760px);margin:16px auto}.card{padding:17px;margin:12px 0;background:#fff;border:1px solid #dce8df;border-radius:18px;box-shadow:0 5px 16px #183c2510}h1,h2{margin-top:0;color:#16442e}label{display:block;margin:10px 0 5px;font-weight:800}input,select{width:100%;min-height:46px;padding:11px;border:1px solid #d8e5da;border-radius:12px;background:#fbfdfb;font:inherit}button,.btn{min-height:44px;padding:10px 14px;border:0;border-radius:12px;background:#08764b;color:white;font:inherit;font-weight:850;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;justify-content:center}.btn.secondary{background:#edf5ef;color:#175b3c}.row{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}.account{padding:14px;margin:12px 0;border:1px solid #e2ece4;border-radius:14px;background:#fbfdfb}.account form{margin-top:10px}.account strong{overflow-wrap:anywhere}.flash{padding:10px;background:#fff5e5;border-radius:10px;margin:8px 0}@media(max-width:420px){.row{grid-template-columns:1fr}button,.btn{width:100%}header{flex-wrap:wrap}}</style></head><body>
<header><b>إدارة حسابات استقبال التحويلات</b><a class='btn secondary' href='/store/admin'>لوحة المالك</a></header><main>
{% with messages=get_flashed_messages() %}{% for m in messages %}<div class='flash'>{{m}}</div>{% endfor %}{% endwith %}
<section class='card'><h1>إضافة حساب استقبال</h1><p>أضف أكثر من حساب، واختر فوري أو بنكك أو برافو أو تحويلاً بنكياً. الحساب الموقوف لا يظهر للعملاء.</p>
<form method='post'><input type='hidden' name='csrf' value='{{csrf_token()}}'><input type='hidden' name='action' value='add'><label>تصنيف الوسيلة</label><select name='provider'><option value='FAWRY'>فوري</option><option value='BANKAK'>بنكك</option><option value='BRAVO'>برافو</option><option value='BANK_TRANSFER'>تحويل بنكي</option></select><label>اسم وسيلة الدفع للعميل</label><input name='method_name' maxlength='80' placeholder='مثلاً: بنكك - حساب المتجر' required><label>اسم المستفيد</label><input name='label' maxlength='80' required><label>رقم الحساب أو الهاتف</label><input name='account_number' maxlength='50' required><label>تعليمات التحويل</label><textarea name='instructions' maxlength='500'></textarea><button>إضافة وسيلة الدفع</button></form></section>
<section class='card'><h2>الحسابات المسجلة</h2>{% for x in rows %}<article class='account'><b>{{x['method_name'] or providers[x['provider']]}}</b> · <span class='tag'>{{'نشط' if x['active'] else 'موقوف'}}</span><p>{{x['label']}} · <strong dir='ltr'>{{x['account_number']}}</strong></p>
<form method='post'><input type='hidden' name='csrf' value='{{csrf_token()}}'><input type='hidden' name='action' value='update'><input type='hidden' name='account_id' value='{{x['id']}}'><div class='row'><div><label>الوسيلة</label><select name='provider'>{% for k,v in providers.items() %}<option value='{{k}}' {% if x['provider']==k %}selected{% endif %}>{{v}}</option>{% endfor %}</select></div><div><label>اسم وسيلة الدفع</label><input name='method_name' value='{{x['method_name'] or providers[x['provider']]}}' required></div></div><label>رقم الحساب</label><input name='account_number' value='{{x['account_number']}}' required><label>تعليمات التحويل</label><textarea name='instructions' maxlength='500'>{{x['instructions']}}</textarea><button>حفظ التعديلات</button></form>
<div class='row'><form method='post'><input type='hidden' name='csrf' value='{{csrf_token()}}'><input type='hidden' name='action' value='toggle'><input type='hidden' name='account_id' value='{{x['id']}}'><button class='btn secondary'>{{'إيقاف الحساب' if x['active'] else 'تفعيل الحساب'}}</button></form><form method='post' onsubmit='return confirm("تأكيد حذف أو إيقاف الحساب؟")'><input type='hidden' name='csrf' value='{{csrf_token()}}'><input type='hidden' name='action' value='delete'><input type='hidden' name='account_id' value='{{x['id']}}'><button style='background:#a43b36'>حذف الحساب</button></form></div></article>{% else %}<p>لا توجد حسابات استقبال.</p>{% endfor %}</section></main></body></html>""",rows=rows,providers=providers)

# ============================================================
# FOUNDER PANEL
# ============================================================


@app.route(
    "/founder/panel",
    methods=["GET", "POST"],
)
@login_required
@founder_required
def founder_panel():

    database = get_db()

    if request.method == "POST":

        try:

            verify_csrf()

            action = request.form.get(
                "action", ""
            ).strip()

            funding_id = request.form.get(
                "funding_id", ""
            ).strip()

            founder_note = request.form.get(
                "founder_note", ""
            ).strip()

            if not funding_id:

                raise ValueError(
                    "معرف الطلب مفقود."
                )

            req = database.execute(
                """
                SELECT *
                FROM funding_requests
                WHERE id = ?
                """,
                (
                    funding_id,
                ),
            ).fetchone()

            if not req:

                raise ValueError(
                    "طلب التغذية غير موجود."
                )

            if req["status"] != "PENDING":

                raise ValueError(
                    "هذا الطلب تم التعامل معه مسبقاً."
                )

            if action == "reject":

                database.execute(
                    """
                    UPDATE funding_requests
                    SET
                        status = 'REJECTED',
                        founder_note = ?,
                        reviewed_at = ?
                    WHERE id = ?
                    """,
                    (
                        founder_note[:500],
                        now(),
                        req["id"],
                    ),
                )

                create_notification(
                    database,
                    req["username"],
                    "رفض طلب تغذية الحساب",
                    (
                        f"تم رفض طلب التغذية مرجع "
                        f"{req['reference']}. "
                        f"الملاحظة: {founder_note or 'N/A'}"
                    ),
                    req["reference"],
                )

                database.commit()

                flash(
                    "تم رفض الطلب بنجاح."
                )

                return redirect(
                    url_for("founder_panel")
                )

            if action == "approve":

                begin_transaction(database)

                founder_user = database.execute(
                    """
                    SELECT *
                    FROM users
                    WHERE username = ?
                      AND role = 'founder'
                    """,
                    (FOUNDER_USERNAME,),
                ).fetchone()

                customer_user = database.execute(
                    """
                    SELECT *
                    FROM users
                    WHERE account_number = ?
                      AND active = 1
                    """,
                    (req["account_number"],),
                ).fetchone()

                if not founder_user:
                    raise ValueError("حساب المالك غير موجود.")

                if not customer_user:
                    raise ValueError("حساب العميل المستفيد غير موجود أو معطل.")

                amount = int(req["amount"])
                if amount <= 0:
                    raise ValueError("مبلغ الإيداع غير صالح.")

                # Funding requests are backed by an externally received bank
                # payment. They must credit the actual store wallet ledger;
                # they must not consume the owner's personal wallet balance.
                database.execute(
                    "INSERT OR IGNORE INTO es_wallets(username,currency,balance) VALUES(?,'SDG',0)",
                    (customer_user["username"],),
                )
                wallet = database.execute(
                    "SELECT balance FROM es_wallets WHERE username=? AND currency='SDG'",
                    (customer_user["username"],),
                ).fetchone()
                if not wallet:
                    raise ValueError("تعذر الوصول إلى محفظة العميل.")

                wallet_before = int(wallet["balance"])
                wallet_after = wallet_before + amount
                ledger_reference = "DEP-" + str(req["reference"])
                already_posted = database.execute(
                    "SELECT 1 FROM es_ledger WHERE reference=? LIMIT 1",
                    (ledger_reference,),
                ).fetchone()
                if already_posted:
                    raise ValueError("تم تسجيل هذا الإيداع محاسبياً من قبل.")

                posted_at = now()
                memo = "إيداع بنكي مؤكد وإضافة إلى محفظة العميل"
                database.execute(
                    "UPDATE es_wallets SET balance=balance+? WHERE username=? AND currency='SDG'",
                    (amount, customer_user["username"]),
                )
                database.execute(
                    """
                    INSERT INTO es_ledger(reference,line_no,account,currency,delta,memo,created_at)
                    VALUES(?,1,'external:confirmed_bank_deposits','SDG',?,?,?)
                    """,
                    (ledger_reference, -amount, memo, posted_at),
                )
                database.execute(
                    """
                    INSERT INTO es_ledger(reference,line_no,account,currency,delta,memo,created_at)
                    VALUES(?,2,?,'SDG',?,?,?)
                    """,
                    (ledger_reference, "user:" + customer_user["username"], amount, memo, posted_at),
                )

                # Keep the legacy balance as a compatibility mirror only.
                # The store's es_wallets/es_ledger remains the customer wallet source.
                legacy_update = database.execute(
                    "UPDATE users SET balance=balance+? WHERE username=? AND active=1",
                    (amount, customer_user["username"]),
                )
                if legacy_update.rowcount != 1:
                    raise ValueError("تعذر تحديث سجل حساب العميل.")

                request_update = database.execute(
                    """
                    UPDATE funding_requests
                    SET status='APPROVED', founder_note=?, reviewed_at=?
                    WHERE id=? AND status='PENDING'
                    """,
                    (founder_note[:500], posted_at, req["id"]),
                )
                if request_update.rowcount != 1:
                    raise ValueError("تم التعامل مع طلب الإيداع مسبقاً.")

                receiving_number = (
                    req["receiving_account_number"]
                    if "receiving_account_number" in req.keys() and req["receiving_account_number"]
                    else FUNDING_RECEIVE_ACCOUNT
                )
                database.execute(
                    """
                    INSERT INTO transactions(
                        reference,sender_account,receiver_account,amount,
                        sender_before,sender_after,receiver_before,receiver_after,
                        type,status,comment,phone,created_at
                    )
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        req["reference"],
                        receiving_number,
                        customer_user["account_number"],
                        amount,
                        None,
                        None,
                        wallet_before,
                        wallet_after,
                        "ACCOUNT_FUNDING",
                        "COMPLETED",
                        "إيداع خارجي مؤكد بعد مراجعة الإيصال · " + str(req["operation_number"]),
                        "",
                        posted_at,
                    ),
                )

                owner_balance = int(founder_user["balance"])
                database.execute(
                    """
                    INSERT INTO founder_ledger(
                        reference,type,amount,before_balance,after_balance,
                        beneficiary_account,beneficiary_name,actor_username,note,created_at
                    )
                    VALUES(?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        req["reference"],
                        "EXTERNAL_FUNDING_APPROVAL",
                        amount,
                        owner_balance,
                        owner_balance,
                        customer_user["account_number"],
                        customer_user["full_name"],
                        FOUNDER_USERNAME,
                        (founder_note or "اعتماد إيداع خارجي مؤكد؛ لم يتم الخصم من رصيد المالك.")[:500],
                        posted_at,
                    ),
                )

                create_notification(
                    database,
                    req["username"],
                    "تمت إضافة الإيداع إلى محفظتك",
                    (
                        f"تم اعتماد إيداعك بقيمة {money(amount)} SDG "
                        "وإضافته إلى محفظة برو ماستر."
                    ),
                    ledger_reference,
                )

                commit_safely(database)

                flash("تم اعتماد الإيداع وإضافة المبلغ إلى محفظة العميل بنجاح.")
                return redirect(url_for("founder_panel"))

        except Exception as error:

            rollback_safely(database)

            flash(
                str(error)
            )

    pending_requests = database.execute(
        """
        SELECT *
        FROM funding_requests
        WHERE status = 'PENDING'
        ORDER BY id DESC
        """
    ).fetchall()

    all_requests = database.execute(
        """
        SELECT *
        FROM funding_requests
        ORDER BY id DESC
        LIMIT 100
        """
    ).fetchall()

    founder_user = database.execute(
        """
        SELECT *
        FROM users
        WHERE username = ?
        """,
        (
            FOUNDER_USERNAME,
        ),
    ).fetchone()

    # Store assets are separate from the legacy bank-account balance.
    # Read them from the double-entry ledger so every owner screen agrees.
    store_wallets = {}
    for currency in ("SDG", "URC"):
        wallet_row = database.execute(
            "SELECT COALESCE(SUM(delta),0) AS balance FROM es_ledger WHERE account=? AND currency=?",
            ("user:" + FOUNDER_USERNAME, currency),
        ).fetchone()
        store_wallets[currency] = int(wallet_row["balance"])

    return render_template_string(
        FOUNDER_PANEL_HTML,
        founder_user=founder_user,
        store_wallets=store_wallets,
        pending_requests=pending_requests,
        all_requests=all_requests,
    )


@app.get(
    "/founder/receipt_image/<filename>"
)
@login_required
@founder_required
def founder_receipt_image(filename):

    filename = secure_filename(filename)

    return send_from_directory(
        UPLOAD_FOLDER,
        filename,
    )


# ============================================================
# INTERNAL TRANSFER
# ============================================================


@app.route(
    "/transfer",
    methods=["GET", "POST"],
)
@login_required
def transfer():

    user = current_user()

    receiver_account = (
        request.values
        .get(
            "receiver_account",
            "",
        )
        .strip()
    )

    receiver_obj = None

    database = get_db()

    if receiver_account:

        receiver_obj = database.execute(
            """
            SELECT *
            FROM users
            WHERE account_number = ?
              AND active = 1
            """,
            (
                receiver_account,
            ),
        ).fetchone()

    if request.method == "POST":

        action = request.form.get(
            "action",
            "",
        )

        if action == "lookup":

            if not receiver_account:

                flash(
                    "الرجاء إدخال رقم الحساب."
                )

            elif not receiver_obj:

                flash(
                    "رقم الحساب موجود غير موجود أو غير نشط."
                )

            elif (
                receiver_obj["account_number"]
                == user["account_number"]
            ):

                flash(
                    "لا يمكن التحويل إلى نفس الحساب."
                )

            else:

                return render_template_string(
                    TRANSFER_FORM_HTML,
                    user=user,
                    receiver=receiver_obj,
                    receiver_account=receiver_account,
                    idempotency_key=secrets.token_urlsafe(
                        24
                    ),
                )

            return render_template_string(
                TRANSFER_INDEX_HTML,
                user=user,
            )

        if action == "execute":

            try:

                verify_csrf()

                receiver_account = (
                    request.form
                    .get(
                        "receiver_account",
                        "",
                    )
                    .strip()
                )

                if not receiver_account:

                    raise ValueError(
                        "رقم حساب المستلم مطلوب."
                    )

                if (
                    receiver_account
                    == user["account_number"]
                ):

                    raise ValueError(
                        "لا يمكن التحويل إلى نفس الحساب."
                    )

                pin = request.form.get(
                    "pin",
                    "",
                )

                phone = (
                    request.form
                    .get(
                        "phone",
                        "",
                    )
                    .strip()
                )

                comment = (
                    request.form
                    .get(
                        "comment",
                        "",
                    )
                    .strip()
                )

                amount = parse_amount(
                    request.form.get(
                        "amount",
                        "",
                    )
                )

                idempotency_key = (
                    request.form
                    .get(
                        "idempotency_key",
                        "",
                    )
                    .strip()
                )

                if not idempotency_key:

                    raise ValueError(
                        "مفتاح العملية مفقود."
                    )

                if len(
                    idempotency_key
                ) > 200:

                    raise ValueError(
                        "مفتاح العملية غير صالح."
                    )

                verify_pin(
                    user,
                    pin,
                )

                begin_transaction(
                    database
                )

                old_operation = database.execute(
                    """
                    SELECT *
                    FROM idempotency_keys
                    WHERE key = ?
                    """,
                    (
                        idempotency_key,
                    ),
                ).fetchone()

                if old_operation:

                    database.rollback()

                    return redirect(
                        url_for(
                            "receipt",
                            reference=old_operation[
                                "reference"
                            ],
                        )
                    )

                sender = database.execute(
                    """
                    SELECT *
                    FROM users
                    WHERE account_number = ?
                      AND active = 1
                    """,
                    (
                        user[
                            "account_number"
                        ],
                    ),
                ).fetchone()

                receiver = database.execute(
                    """
                    SELECT *
                    FROM users
                    WHERE account_number = ?
                      AND active = 1
                    """,
                    (
                        receiver_account,
                    ),
                ).fetchone()

                if not sender:

                    raise ValueError(
                        "حساب المرسل غير موجود أو غير نشط."
                    )

                if not receiver:

                    raise ValueError(
                        "حساب المستلم غير موجود أو غير نشط."
                    )

                if (
                    sender["account_number"]
                    == receiver["account_number"]
                ):

                    raise ValueError(
                        "لا يمكن التحويل إلى نفس الحساب."
                    )

                sender_before = int(
                    sender["balance"]
                )

                receiver_before = int(
                    receiver["balance"]
                )

                if sender_before < amount:

                    raise ValueError(
                        "رصيدك الحالي غير كافٍ."
                    )

                sender_after = (
                    sender_before - amount
                )

                receiver_after = (
                    receiver_before + amount
                )

                if sender_after < 0:

                    raise ValueError(
                        "لا يمكن أن يصبح رصيد الحساب سالبًا."
                    )

                reference = (
                    generate_reference()
                )

                sender_update = database.execute(
                    """
                    UPDATE users
                    SET balance = balance - ?
                    WHERE account_number = ?
                      AND active = 1
                      AND balance >= ?
                    """,
                    (
                        amount,
                        sender[
                            "account_number"
                        ],
                        amount,
                    ),
                )

                if sender_update.rowcount != 1:

                    raise ValueError(
                        "تعذر خصم المبلغ من حساب المرسل."
                    )

                receiver_update = database.execute(
                    """
                    UPDATE users
                    SET balance = balance + ?
                    WHERE account_number = ?
                      AND active = 1
                    """,
                    (
                        amount,
                        receiver[
                            "account_number"
                        ],
                    ),
                )

                if receiver_update.rowcount != 1:

                    raise ValueError(
                        "تعذر إيداع المبلغ في حساب المستلم."
                    )

                sender_check = database.execute(
                    """
                    SELECT balance
                    FROM users
                    WHERE account_number = ?
                    """,
                    (
                        sender[
                            "account_number"
                        ],
                    ),
                ).fetchone()

                receiver_check = database.execute(
                    """
                    SELECT balance
                    FROM users
                    WHERE account_number = ?
                    """,
                    (
                        receiver[
                            "account_number"
                        ],
                    ),
                ).fetchone()

                if not sender_check:

                    raise ValueError(
                        "تعذر التحقق من رصيد المرسل."
                    )

                if not receiver_check:

                    raise ValueError(
                        "تعذر التحقق من رصيد المستلم."
                    )

                if (
                    int(
                        sender_check[
                            "balance"
                        ]
                    )
                    != sender_after
                ):

                    raise ValueError(
                        "حدث اختلاف في رصيد المرسل."
                    )

                if (
                    int(
                        receiver_check[
                            "balance"
                        ]
                    )
                    != receiver_after
                ):

                    raise ValueError(
                        "حدث اختلاف في رصيد المستلم."
                    )

                database.execute(
                    """
                    INSERT INTO transactions (
                        reference,
                        sender_account,
                        receiver_account,
                        amount,
                        sender_before,
                        sender_after,
                        receiver_before,
                        receiver_after,
                        type,
                        status,
                        comment,
                        phone,
                        created_at
                    )
                    VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        reference,
                        sender[
                            "account_number"
                        ],
                        receiver[
                            "account_number"
                        ],
                        amount,
                        sender_before,
                        sender_after,
                        receiver_before,
                        receiver_after,
                        "TRANSFER",
                        "COMPLETED",
                        comment[:500],
                        phone[:50],
                        now(),
                    ),
                )

                database.execute(
                    """
                    INSERT INTO idempotency_keys (
                        key,
                        username,
                        reference,
                        created_at
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        idempotency_key,
                        sender["username"],
                        reference,
                        now(),
                    ),
                )

                create_notification(
                    database,
                    sender["username"],
                    "تحويل صادر",
                    (
                        f"تم تحويل مبلغ "
                        f"{money(amount)} SDG "
                        f"إلى {receiver['full_name']} "
                        f"برقم حساب "
                        f"{receiver['account_number']}."
                    ),
                    reference,
                )

                create_notification(
                    database,
                    receiver["username"],
                    "تحويل وارد",
                    (
                        f"تم استلام مبلغ "
                        f"{money(amount)} SDG "
                        f"من {sender['full_name']} "
                        f"برقم حساب "
                        f"{sender['account_number']}."
                    ),
                    reference,
                )

                commit_safely(
                    database
                )

                return redirect(
                    url_for(
                        "receipt",
                        reference=reference,
                    )
                )

            except sqlite3.IntegrityError:

                rollback_safely(
                    database
                )

                flash(
                    "تعذر تسجيل العملية بسبب تعارض في بيانات العملية."
                )

                return render_template_string(
                    TRANSFER_FORM_HTML,
                    user=user,
                    receiver=receiver_obj,
                    receiver_account=receiver_account,
                    idempotency_key=secrets.token_urlsafe(
                        24
                    ),
                )

            except Exception as error:

                rollback_safely(
                    database
                )

                flash(
                    str(error)
                )

                return render_template_string(
                    TRANSFER_FORM_HTML,
                    user=user,
                    receiver=receiver_obj,
                    receiver_account=receiver_account,
                    idempotency_key=secrets.token_urlsafe(
                        24
                    ),
                )

    return render_template_string(
        TRANSFER_INDEX_HTML,
        user=user,
    )


# ============================================================
# EXTERNAL TRANSFER MENU
# ============================================================


@app.get("/external_transfer")
@login_required
def external_transfer_menu():

    user = current_user()

    return render_template_string(
        EXTERNAL_TRANSFER_MENU_HTML,
        user=user,
    )


# ============================================================
# DIGITAL STORE EXTERNAL TRANSFER
#
# Bank -> DIGITAL STORE
# ============================================================


@app.route(
    "/external_transfer/digital_store",
    methods=["GET", "POST"],
)
@login_required
def external_transfer_digital_store():

    user = current_user()

    receiver_account = (
        request.values
        .get(
            "receiver_account",
            "",
        )
        .strip()
    )

    receiver_obj = None

    database = get_db()


    # --------------------------------------------------------
    # LOOKUP
    # --------------------------------------------------------

    if request.method == "POST":

        action = request.form.get(
            "action",
            "",
        )


        if action == "lookup":

            if not receiver_account:

                flash(
                    "الرجاء إدخال رقم الحساب."
                )

                return render_template_string(
                    EXTERNAL_TRANSFER_LOOKUP_HTML,
                    user=user,
                )


            try:

                result = call_digital_store(
                    "GET",
                    (
                        "/api/v1/accounts/lookup"
                        "?account_number="
                        + receiver_account
                    ),
                )


                if not result.get(
                    "success"
                ):

                    raise ValueError(
                        result.get(
                            "error",
                            "الحساب غير موجود.",
                        )
                    )


                receiver_obj = result[
                    "account"
                ]


                return render_template_string(
                    EXTERNAL_TRANSFER_LOOKUP_HTML,
                    user=user,
                    receiver=receiver_obj,
                    receiver_account=receiver_account,
                    idempotency_key=secrets.token_urlsafe(
                        24
                    ),
                )


            except Exception as error:

                flash(
                    str(error)
                )

                return render_template_string(
                    EXTERNAL_TRANSFER_LOOKUP_HTML,
                    user=user,
                )


        # ----------------------------------------------------
        # EXECUTE
        # ----------------------------------------------------

        if action == "execute":

            try:

                verify_csrf()


                receiver_account = (
                    request.form
                    .get(
                        "receiver_account",
                        "",
                    )
                    .strip()
                )


                amount = parse_amount(
                    request.form.get(
                        "amount",
                        "",
                    )
                )


                pin = request.form.get(
                    "pin",
                    "",
                )


                comment = (
                    request.form
                    .get(
                        "comment",
                        "",
                    )
                    .strip()
                )


                phone = (
                    request.form
                    .get(
                        "phone",
                        "",
                    )
                    .strip()
                )


                idempotency_key = (
                    request.form
                    .get(
                        "idempotency_key",
                        "",
                    )
                    .strip()
                )


                if not idempotency_key:

                    raise ValueError(
                        "مفتاح العملية مفقود."
                    )


                if len(
                    idempotency_key
                ) > 200:

                    raise ValueError(
                        "مفتاح العملية غير صالح."
                    )


                verify_pin(
                    user,
                    pin,
                )


                if not re.fullmatch(
                    r"\d{7}",
                    receiver_account,
                ):

                    raise ValueError(
                        "رقم حساب DIGITAL STORE غير صالح."
                    )


                # ------------------------------------------------
                # منع إعادة تنفيذ نفس المفتاح
                # ------------------------------------------------

                old_external = database.execute(
                    """
                    SELECT *
                    FROM external_transfers
                    WHERE idempotency_key = ?
                    """,
                    (
                        idempotency_key,
                    ),
                ).fetchone()


                if old_external:

                    if old_external["status"] == "COMPLETED":

                        return redirect(
                            url_for(
                                "receipt",
                                reference=old_external[
                                    "reference"
                                ],
                            )
                        )

                    if old_external["status"] == "PENDING":

                        flash(
                            "هذه العملية قيد المعالجة بالفعل."
                        )

                        return render_template_string(
                            EXTERNAL_TRANSFER_LOOKUP_HTML,
                            user=user,
                            receiver_account=receiver_account,
                        )


                # ------------------------------------------------
                # التحقق من الحساب في DIGITAL STORE
                # ------------------------------------------------

                lookup_result = call_digital_store(
                    "GET",
                    (
                        "/api/v1/accounts/lookup"
                        "?account_number="
                        + receiver_account
                    ),
                )


                if not lookup_result.get(
                    "success"
                ):

                    raise ValueError(
                        lookup_result.get(
                            "error",
                            "حساب DIGITAL STORE غير موجود.",
                        )
                    )


                receiver_obj = lookup_result[
                    "account"
                ]


                if not receiver_obj.get(
                    "active",
                    False,
                ):

                    raise ValueError(
                        "حساب DIGITAL STORE غير نشط."
                    )


                # ------------------------------------------------
                # إنشاء مرجع للعملية
                # ------------------------------------------------

                reference = generate_reference()


                # ------------------------------------------------
                # خصم البنك وتسجيل PENDING
                #
                # لا نحتفظ بقفل SQLite أثناء HTTP.
                # ------------------------------------------------

                begin_transaction(
                    database
                )


                sender = database.execute(
                    """
                    SELECT *
                    FROM users
                    WHERE account_number = ?
                      AND active = 1
                    """,
                    (
                        user[
                            "account_number"
                        ],
                    ),
                ).fetchone()


                if not sender:

                    raise ValueError(
                        "حساب المرسل غير موجود أو غير نشط."
                    )


                sender_before = int(
                    sender["balance"]
                )


                if sender_before < amount:

                    raise ValueError(
                        "رصيدك الحالي غير كافٍ."
                    )


                sender_after = (
                    sender_before - amount
                )


                if sender_after < 0:

                    raise ValueError(
                        "لا يمكن أن يصبح رصيد الحساب سالبًا."
                    )


                sender_update = database.execute(
                    """
                    UPDATE users
                    SET balance = balance - ?
                    WHERE account_number = ?
                      AND active = 1
                      AND balance >= ?
                    """,
                    (
                        amount,
                        sender[
                            "account_number"
                        ],
                        amount,
                    ),
                )


                if sender_update.rowcount != 1:

                    raise ValueError(
                        "تعذر خصم المبلغ من حساب البنك."
                    )


                database.execute(
                    """
                    INSERT INTO external_transfers (
                        reference,
                        idempotency_key,
                        direction,
                        bank_account,
                        digital_store_account,
                        amount,
                        status,
                        error_message,
                        created_at,
                        updated_at
                    )
                    VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        reference,
                        idempotency_key,
                        "BANK_TO_DIGITAL_STORE",
                        sender[
                            "account_number"
                        ],
                        receiver_account,
                        amount,
                        "PENDING",
                        None,
                        now(),
                        now(),
                    ),
                )


                commit_safely(
                    database
                )


                # ------------------------------------------------
                # إرسال العملية إلى DIGITAL STORE
                # ------------------------------------------------

                try:

                    store_result = call_digital_store(
                        "POST",
                        "/api/v1/transfers/inbound",
                        {
                            "sender_account":
                                sender[
                                    "account_number"
                                ],

                            "receiver_account":
                                receiver_account,

                            "amount":
                                amount,

                            "reference":
                                reference,

                            "comment":
                                comment[:500],

                            "phone":
                                phone[:50],
                        },
                        idempotency_key=idempotency_key,
                    )


                except Exception as api_error_exception:

                    # ------------------------------------------------
                    # محاولة معرفة حالة العملية قبل أي استرجاع.
                    #
                    # لا نعيد المبلغ تلقائيًا إذا كان من الممكن
                    # أن يكون DIGITAL STORE قد نفذ العملية بالفعل.
                    # ------------------------------------------------

                    try:

                        status_result = call_digital_store(
                            "GET",
                            (
                                "/api/v1/transfers/"
                                + reference
                            ),
                            idempotency_key=None,
                        )

                    except Exception:

                        status_result = None


                    if (
                        status_result
                        and status_result.get(
                            "success"
                        )
                        and status_result.get(
                            "transaction",
                            {}
                        ).get(
                            "status"
                        ) == "COMPLETED"
                    ):

                        database.execute(
                            """
                            UPDATE external_transfers
                            SET
                                status = ?,
                                error_message = ?,
                                updated_at = ?
                            WHERE reference = ?
                            """,
                            (
                                "COMPLETED",
                                None,
                                now(),
                                reference,
                            ),
                        )

                        return redirect(
                            url_for(
                                "receipt",
                                reference=reference,
                            )
                        )


                    database.execute(
                        """
                        UPDATE external_transfers
                        SET
                            status = ?,
                            error_message = ?,
                            updated_at = ?
                        WHERE reference = ?
                        """,
                        (
                            "PENDING",
                            str(
                                api_error_exception
                            )[:1000],
                            now(),
                            reference,
                        ),
                    )

                    database.commit()


                    flash(
                        "تعذر تأكيد التحويل مع DIGITAL STORE. "
                        "تم تعليق العملية ولم يتم اعتبارها مكتملة."
                    )


                    return render_template_string(
                        EXTERNAL_TRANSFER_LOOKUP_HTML,
                        user=user,
                        receiver_account=receiver_account,
                    )


                # ------------------------------------------------
                # التحقق من نتيجة DIGITAL STORE
                # ------------------------------------------------

                if not store_result.get(
                    "success"
                ):

                    database.execute(
                        """
                        UPDATE external_transfers
                        SET
                            status = ?,
                            error_message = ?,
                            updated_at = ?
                        WHERE reference = ?
                        """,
                        (
                            "FAILED",
                            store_result.get(
                                "error",
                                "فشل التحويل.",
                            ),
                            now(),
                            reference,
                        ),
                    )

                    database.execute(
                        """
                        UPDATE users
                        SET balance = balance + ?
                        WHERE account_number = ?
                        """,
                        (
                            amount,
                            sender[
                                "account_number"
                            ],
                        ),
                    )

                    database.commit()

                    raise ValueError(
                        store_result.get(
                            "error",
                            "فشل التحويل في DIGITAL STORE.",
                        )
                    )


                # ------------------------------------------------
                # العملية مكتملة
                # ------------------------------------------------

                database.execute(
                    """
                    UPDATE external_transfers
                    SET
                        status = ?,
                        error_message = ?,
                        updated_at = ?
                    WHERE reference = ?
                    """,
                    (
                        "COMPLETED",
                        None,
                        now(),
                        reference,
                    ),
                )


                sender_check = database.execute(
                    """
                    SELECT balance
                    FROM users
                    WHERE account_number = ?
                    """,
                    (
                        sender[
                            "account_number"
                        ],
                    ),
                ).fetchone()


                if not sender_check:

                    raise RuntimeError(
                        "تعذر التحقق من رصيد البنك."
                    )


                if int(
                    sender_check["balance"]
                ) != sender_after:

                    raise RuntimeError(
                        "حدث اختلاف في رصيد البنك."
                    )


                database.execute(
                    """
                    INSERT INTO transactions (
                        reference,
                        sender_account,
                        receiver_account,
                        amount,
                        sender_before,
                        sender_after,
                        receiver_before,
                        receiver_after,
                        type,
                        status,
                        comment,
                        phone,
                        created_at
                    )
                    VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        reference,
                        sender[
                            "account_number"
                        ],
                        receiver_account,
                        amount,
                        sender_before,
                        sender_after,
                        None,
                        None,
                        "EXTERNAL_TRANSFER",
                        "COMPLETED",
                        comment[:500],
                        phone[:50],
                        now(),
                    ),
                )


                database.execute(
                    """
                    INSERT INTO idempotency_keys (
                        key,
                        username,
                        reference,
                        created_at
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        idempotency_key,
                        sender["username"],
                        reference,
                        now(),
                    ),
                )


                create_notification(
                    database,
                    sender["username"],
                    "تحويل خارجي",
                    (
                        f"تم تحويل مبلغ "
                        f"{money(amount)} SDG "
                        f"إلى DIGITAL STORE 249."
                    ),
                    reference,
                )


                commit_safely(
                    database
                )


                return redirect(
                    url_for(
                        "receipt",
                        reference=reference,
                    )
                )


            except sqlite3.IntegrityError:

                rollback_safely(
                    database
                )

                flash(
                    "تعذر تسجيل العملية بسبب تعارض في بيانات العملية."
                )

                return render_template_string(
                    EXTERNAL_TRANSFER_LOOKUP_HTML,
                    user=user,
                    receiver_account=receiver_account,
                )


            except Exception as error:

                rollback_safely(
                    database
                )

                flash(
                    str(error)
                )

                return render_template_string(
                    EXTERNAL_TRANSFER_LOOKUP_HTML,
                    user=user,
                    receiver_account=receiver_account,
                )


    return render_template_string(
        EXTERNAL_TRANSFER_LOOKUP_HTML,
        user=user,
    )


# ============================================================
# BANK API
#
# DIGITAL STORE -> BANK
# ============================================================


@app.post(
    "/api/v1/transfers/inbound"
)
def api_digital_store_inbound_transfer():

    if not verify_digital_store_api_key():

        return api_error(
            "Unauthorized",
            401,
        )


    data = (
        request.get_json(
            silent=True
        )
        or {}
    )


    sender_account = str(
        data.get(
            "sender_account",
            "",
        )
    ).strip()


    receiver_account = str(
        data.get(
            "receiver_account",
            "",
        )
    ).strip()


    reference = str(
        data.get(
            "reference",
            "",
        )
    ).strip()


    idempotency_key = (
        request.headers
        .get(
            "Idempotency-Key",
            "",
        )
        .strip()
    )


    if not sender_account:

        return api_error(
            "رقم حساب المرسل مطلوب."
        )


    if not receiver_account:

        return api_error(
            "رقم حساب المستلم مطلوب."
        )


    if not reference:

        return api_error(
            "رقم العملية مطلوب."
        )


    if not idempotency_key:

        return api_error(
            "Idempotency-Key مطلوب."
        )


    if len(
        idempotency_key
    ) > 200:

        return api_error(
            "Idempotency-Key غير صالح."
        )


    if not re.fullmatch(
        r"\d{7}",
        receiver_account,
    ):

        return api_error(
            "رقم حساب البنك غير صالح."
        )


    try:

        amount = parse_amount(
            str(
                data.get(
                    "amount",
                    "",
                )
            )
        )

    except Exception as error:

        return api_error(
            str(error)
        )


    database = get_db()


    try:

        begin_transaction(
            database
        )


        old_operation = database.execute(
            """
            SELECT *
            FROM idempotency_keys
            WHERE key = ?
            """,
            (
                idempotency_key,
            ),
        ).fetchone()


        if old_operation:

            database.rollback()

            return {
                "success": True,
                "duplicate": True,
                "reference":
                    old_operation[
                        "reference"
                    ],
            }


        existing_reference = database.execute(
            """
            SELECT *
            FROM transactions
            WHERE reference = ?
            """,
            (
                reference,
            ),
        ).fetchone()


        if existing_reference:

            database.rollback()

            return {
                "success": True,
                "duplicate": True,
                "reference":
                    reference,
            }


        receiver = database.execute(
            """
            SELECT *
            FROM users
            WHERE account_number = ?
              AND active = 1
            """,
            (
                receiver_account,
            ),
        ).fetchone()


        if not receiver:

            raise ValueError(
                "الحساب البنكي غير موجود أو غير نشط."
            )


        receiver_before = int(
            receiver["balance"]
        )


        receiver_after = (
            receiver_before + amount
        )


        if receiver_after < receiver_before:

            raise ValueError(
                "حدث تجاوز غير صالح في الرصيد."
            )


        update_result = database.execute(
            """
            UPDATE users
            SET balance = balance + ?
            WHERE account_number = ?
              AND active = 1
            """,
            (
                amount,
                receiver_account,
            ),
        )


        if update_result.rowcount != 1:

            raise ValueError(
                "تعذر إيداع المبلغ."
            )


        receiver_check = database.execute(
            """
            SELECT balance
            FROM users
            WHERE account_number = ?
            """,
            (
                receiver_account,
            ),
        ).fetchone()


        if not receiver_check:

            raise ValueError(
                "تعذر التحقق من الرصيد."
            )


        if int(
            receiver_check["balance"]
        ) != receiver_after:

            raise ValueError(
                "حدث اختلاف في الرصيد."
            )


        database.execute(
            """
            INSERT INTO transactions (
                reference,
                sender_account,
                receiver_account,
                amount,
                sender_before,
                sender_after,
                receiver_before,
                receiver_after,
                type,
                status,
                comment,
                phone,
                created_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?
            )
            """,
            (
                reference,
                sender_account,
                receiver_account,
                amount,
                None,
                None,
                receiver_before,
                receiver_after,
                "DIGITAL_STORE_INBOUND",
                "COMPLETED",
                "تحويل وارد من DIGITAL STORE 249",
                "",
                now(),
            ),
        )


        database.execute(
            """
            INSERT INTO idempotency_keys (
                key,
                username,
                reference,
                created_at
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                idempotency_key,
                "DIGITAL_STORE_API",
                reference,
                now(),
            ),
        )


        create_notification(
            database,
            receiver["username"],
            "تحويل وارد",
            (
                f"تم استلام مبلغ "
                f"{money(amount)} SDG "
                f"من DIGITAL STORE 249."
            ),
            reference,
        )


        commit_safely(
            database
        )


        return {
            "success": True,
            "duplicate": False,
            "reference": reference,
            "receiver_account":
                receiver_account,
            "amount":
                amount,
            "currency":
                "SDG",
            "balance_before":
                receiver_before,
            "balance_after":
                receiver_after,
        }


    except sqlite3.IntegrityError:

        rollback_safely(
            database
        )

        return api_error(
            "العملية موجودة بالفعل أو حدث تعارض.",
            409,
        )


    except Exception as error:

        rollback_safely(
            database
        )

        return api_error(
            str(error)
        )


# ============================================================
# TRANSFER STATUS
# ============================================================


@app.get(
    "/api/v1/transfers/<reference>"
)
def api_transfer_status(reference):

    if not (
        verify_digital_store_api_key()
        or verify_bank_api_key()
    ):

        return api_error(
            "Unauthorized",
            401,
        )


    reference = (
        reference or ""
    ).strip()


    if not reference:

        return api_error(
            "رقم العملية مطلوب."
        )


    database = get_db()


    transaction = database.execute(
        """
        SELECT
            reference,
            sender_account,
            receiver_account,
            amount,
            type,
            status,
            created_at
        FROM transactions
        WHERE reference = ?
        LIMIT 1
        """,
        (
            reference,
        ),
    ).fetchone()


    if transaction:

        return {
            "success": True,
            "transaction": {
                "reference":
                    transaction[
                        "reference"
                    ],

                "sender_account":
                    transaction[
                        "sender_account"
                    ],

                "receiver_account":
                    transaction[
                        "receiver_account"
                    ],

                "amount":
                    int(
                        transaction[
                            "amount"
                        ]
                    ),

                "currency":
                    "SDG",

                "type":
                    transaction[
                        "type"
                    ],

                "status":
                    transaction[
                        "status"
                    ],

                "created_at":
                    transaction[
                        "created_at"
                    ],
            },
        }


    external = database.execute(
        """
        SELECT *
        FROM external_transfers
        WHERE reference = ?
        LIMIT 1
        """,
        (
            reference,
        ),
    ).fetchone()


    if external:

        return {
            "success": True,
            "transaction": {
                "reference":
                    external[
                        "reference"
                    ],

                "sender_account":
                    external[
                        "bank_account"
                    ],

                "receiver_account":
                    external[
                        "digital_store_account"
                    ],

                "amount":
                    int(
                        external[
                            "amount"
                        ]
                    ),

                "currency":
                    "SDG",

                "type":
                    external[
                        "direction"
                    ],

                "status":
                    external[
                        "status"
                    ],

                "created_at":
                    external[
                        "created_at"
                    ],
            },
        }


    return api_error(
        "العملية غير موجودة.",
        404,
    )


# ============================================================
# API HEALTH
# ============================================================


@app.get(
    "/api/v1/health"
)
def api_health():

    return {
        "success": True,
        "service":
            "PRO MASTER",
        "status":
            "online",
    }


# ============================================================
# RECEIPT
# ============================================================


@app.get(
    "/receipt/<reference>"
)
@login_required
def receipt(reference):

    reference = (
        reference or ""
    ).strip()


    if not reference:

        return "Not found", 404


    database = get_db()


    transaction = database.execute(
        """
        SELECT *
        FROM transactions
        WHERE reference = ?
        """,
        (
            reference,
        ),
    ).fetchone()


    if not transaction:

        return "Not found", 404


    user = current_user()


    allowed = (
        user["role"] == "founder"
        or transaction[
            "sender_account"
        ] == user["account_number"]
        or transaction[
            "receiver_account"
        ] == user["account_number"]
    )


    if not allowed:

        return "Forbidden", 403


    receiver_acc = (
        transaction[
            "receiver_account"
        ]
    )


    receiver_user = None


    if receiver_acc:

        receiver_user = database.execute(
            """
            SELECT *
            FROM users
            WHERE account_number = ?
            """,
            (
                receiver_acc,
            ),
        ).fetchone()


    if (
        not receiver_user
        and receiver_acc
        and receiver_acc.startswith(
            "DIGITAL-"
        )
    ):

        receiver_user = {
            "full_name":
                "منصة ديجيتال ستوري "
                + receiver_acc.replace(
                    "DIGITAL-",
                    "",
                    1,
                )
        }


    return render_template_string(
        RECEIPT_HTML,
        transaction=transaction,
        receiver_user=receiver_user,
    )


# ============================================================
# HISTORY
# ============================================================


@app.get(
    "/history"
)
@login_required
def history():

    user = current_user()


    transactions = get_db().execute(
        """
        SELECT *
        FROM transactions
        WHERE sender_account = ?
           OR receiver_account = ?
        ORDER BY id DESC
        LIMIT 100
        """,
        (
            user["account_number"],
            user["account_number"],
        ),
    ).fetchall()


    return render_template_string(
        HISTORY_HTML,
        transactions=transactions,
    )


# ============================================================
# NOTIFICATIONS
# ============================================================


@app.get(
    "/notifications"
)
@login_required
def notifications():

    user = current_user()


    database = get_db()


    rows = database.execute(
        """
        SELECT *
        FROM notifications
        WHERE username = ?
        ORDER BY id DESC
        LIMIT 100
        """,
        (
            user["username"],
        ),
    ).fetchall()


    database.execute(
        """
        UPDATE notifications
        SET is_read = 1
        WHERE username = ?
        """,
        (
            user["username"],
        ),
    )


    database.commit()


    return render_template_string(
        NOTIFICATIONS_HTML,
        notifications=rows,
    )


# ============================================================
# GENERIC SECTION
# ============================================================


@app.get(
    "/generic_section"
)
@login_required
def generic_section():

    title = request.args.get(
        "title",
        "خدمة المصرف",
    )


    title = title[:100]


    return render_template_string(
        GENERIC_SECTION_HTML,
        title=title,
    )


# ============================================================
# HTML
#
# الواجهات الأصلية تماماً - بدون رصيد في الواجهة الرئيسية
# ============================================================


LOGIN_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#21113f">
<title>تسجيل الدخول | برو ماستر</title>
<style>
:root{color-scheme:light;--ink:#241b39;--muted:#7b718d;--purple:#5b35a6;--purple2:#321d67;--gold:#d8b56a;--line:#e9e3f1}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html{min-height:100%;background:#21113f}
body{margin:0;min-height:100vh;min-height:100svh;padding:clamp(18px,5vh,52px) 16px calc(20px + env(safe-area-inset-bottom));display:grid;place-items:center;position:relative;overflow-x:hidden;background:radial-gradient(ellipse at 12% 8%,rgba(137,91,209,.48),transparent 36%),radial-gradient(ellipse at 92% 88%,rgba(207,165,88,.19),transparent 32%),linear-gradient(145deg,#160d2c,#30205b 54%,#17102b);font-family:system-ui,-apple-system,"Segoe UI",Tahoma,Arial,sans-serif;color:var(--ink)}
body:before,body:after{content:"";position:fixed;pointer-events:none;border:1px solid rgba(222,190,124,.16);border-radius:50%;width:340px;height:340px;inset:auto auto -190px -170px}
body:after{width:250px;height:250px;inset:-140px -110px auto auto}
.auth-wrap{width:100%;max-width:430px;position:relative;z-index:1}
.brand{text-align:center;color:#fff;margin:0 auto 22px}
.brand-mark{width:72px;height:72px;margin:0 auto 12px;display:grid;place-items:center;border:1px solid rgba(226,193,125,.65);border-radius:23px;background:linear-gradient(145deg,rgba(255,255,255,.17),rgba(255,255,255,.04));box-shadow:0 12px 34px rgba(0,0,0,.22),inset 0 1px rgba(255,255,255,.18)}
.brand-mark svg{width:43px;height:43px;fill:none;stroke:#e7c77f;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
.brand h1{margin:0;font-size:clamp(23px,6vw,29px);font-weight:950;letter-spacing:-.5px}
.brand p{margin:6px 0 0;color:#d9cfe9;font-size:12px}
.auth-card{padding:clamp(22px,6vw,32px);border:1px solid rgba(255,255,255,.72);border-radius:26px;background:rgba(255,255,255,.97);box-shadow:0 24px 70px rgba(5,2,18,.32)}
.card-heading{margin:0 0 6px;font-size:23px;font-weight:900;color:#2b1b48}
.card-subtitle{margin:0 0 22px;color:var(--muted);font-size:13px;line-height:1.7}
.field{display:block;margin:0 0 15px}
.field label{display:block;margin:0 2px 7px;color:#43365a;font-size:12px;font-weight:850}
.input-wrap{position:relative}
input{display:block;width:100%;height:54px;padding:0 15px;border:1px solid #e2dce9;border-radius:14px;background:#fbfaff;color:#241b39;font:inherit;font-size:15px;outline:none;transition:border-color .18s,box-shadow .18s}
input::placeholder{color:#a49aaf}
input:focus{border-color:#7955b8;box-shadow:0 0 0 4px rgba(111,75,170,.12);background:#fff}
.password-input{padding-left:54px}
.toggle-password{position:absolute;left:7px;top:7px;width:40px;height:40px;border:0;border-radius:11px;background:#f0ebf7;color:#634394;font-size:11px;font-weight:800}
.primary-btn{display:flex;align-items:center;justify-content:center;width:100%;min-height:54px;margin-top:8px;border:0;border-radius:15px;background:linear-gradient(110deg,#6843ad,#39216e);box-shadow:0 9px 20px rgba(74,43,126,.22);color:#fff;font:inherit;font-size:15px;font-weight:900;cursor:pointer}
.primary-btn:active{transform:scale(.99)}
.auth-links{display:flex;justify-content:center;align-items:center;gap:9px;flex-wrap:wrap;margin-top:20px;padding-top:16px;border-top:1px solid #e5eee6;color:#526b5a;font-size:13px}
.auth-links a{display:inline-flex;align-items:center;justify-content:center;min-height:42px;padding:9px 17px;border:1px solid #16834f;border-radius:12px;background:#eaf6ee;color:#0e6940!important;font-weight:950;text-decoration:none;box-shadow:0 3px 10px rgba(22,131,79,.08)}
.auth-links a:focus-visible{outline:3px solid #d5b46c;outline-offset:3px}
.auth-links a:active{transform:scale(.98)}
.flash-list{margin:0 0 16px}
.flash{margin:7px 0;padding:11px 12px;border:1px solid #f0caca;border-radius:12px;background:#fff2f1;color:#a33232;font-size:12px;line-height:1.6}
.secure-note{display:flex;justify-content:center;align-items:center;gap:6px;margin:17px 0 0;color:#93889f;font-size:10px}
.secure-note svg{width:14px;height:14px;stroke:#8b7b9d;fill:none;stroke-width:1.8}
@media(max-width:360px){body{padding-right:12px;padding-left:12px}.brand{margin-bottom:16px}.brand-mark{width:62px;height:62px;border-radius:20px}.auth-card{padding:21px 17px;border-radius:22px}.card-heading{font-size:21px}input{height:51px}}
@media(max-height:690px){body{place-items:start center;padding-top:18px}.brand-mark{width:56px;height:56px;margin-bottom:8px}.brand{margin-bottom:13px}.brand-mark svg{width:34px;height:34px}}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}

/* National digital finance identity: Sudan green, gold and clear mobile hierarchy */
html{background:#0d3c2a!important}body{background:radial-gradient(ellipse at 8% 5%,rgba(194,163,91,.22),transparent 34%),radial-gradient(ellipse at 92% 90%,rgba(28,130,79,.34),transparent 35%),linear-gradient(145deg,#082b20,#10553a 56%,#082b20)!important;overflow-x:hidden;overflow-y:auto;min-height:100svh}
.auth-wrap{width:min(100%,460px)!important;margin:auto!important;padding:8px 0}
.brand-mark{border-color:rgba(222,194,126,.82)!important;background:linear-gradient(145deg,rgba(255,255,255,.16),rgba(255,255,255,.04))!important;box-shadow:0 12px 34px rgba(0,0,0,.2),inset 0 1px rgba(255,255,255,.18)!important}
.brand-mark svg{stroke:#e6cb83!important}.brand h1{color:#fff!important;letter-spacing:0}.brand p{color:#d7eadc!important}
.auth-card{width:100%;max-width:100%;border:1px solid rgba(219,197,145,.55)!important;border-radius:24px!important;background:linear-gradient(150deg,#fff 0%,#fbfdf9 100%)!important;box-shadow:0 24px 70px rgba(0,0,0,.28)!important}
.card-heading{color:#17442f!important}.card-subtitle{color:#718477!important}.field label{color:#315b43!important}
input{width:100%;min-width:0;max-width:100%;border:1px solid #d9e5da!important;background:#f8fbf7!important;border-radius:13px!important;color:#183b2c!important}
input:focus{border-color:#16834f!important;box-shadow:0 0 0 4px rgba(22,131,79,.12)!important}
.primary-btn{background:linear-gradient(110deg,#08764b,#14583c)!important;box-shadow:0 9px 20px rgba(14,91,55,.2)!important}
.auth-links a{color:#126b43!important}.secure-note{color:#78897c!important}
.note{border-color:#e8dfc5!important;background:linear-gradient(110deg,#f3f8f2,#fff9eb)!important;color:#5b6e5e!important}.note strong{color:#856b31!important}
@media(max-width:420px){body{display:block;padding:16px 12px calc(18px + env(safe-area-inset-bottom))!important}.auth-wrap{max-width:430px!important}.brand{margin-bottom:15px!important}.brand-mark{width:58px!important;height:58px!important;border-radius:18px!important}.brand h1{font-size:clamp(21px,6vw,26px)!important}.auth-card{padding:clamp(17px,5vw,23px)!important;border-radius:20px!important}.card-heading{font-size:21px!important}input{height:50px!important}.primary-btn{min-height:50px!important}}
@media(max-height:690px){body{display:block!important;padding-top:12px!important}.brand-mark{width:48px!important;height:48px!important;margin-bottom:5px!important}.brand-mark svg{width:30px!important;height:30px!important}.brand{margin-bottom:10px!important}}
</style>
</head>
<body>
<main class="auth-wrap">
  <header class="brand">
    <div class="brand-mark" aria-hidden="true"><svg viewBox="0 0 48 48"><path d="M24 4 39 10v12c0 10-6 17-15 22C15 39 9 32 9 22V10z"/><path d="m16 26 5 5 11-14"/><path d="M18 12h12"/></svg></div>
    <h1>برو ماستر</h1>
    <p>عالمك الرقمي… في مكان واحد</p>
  </header>
  <section class="auth-card">
    <h2 class="card-heading">مرحباً بعودتك</h2>
    <p class="card-subtitle">سجّل الدخول للوصول إلى محفظتك وخدماتك الرقمية بأمان.</p>
    {% with messages = get_flashed_messages() %}
      {% if messages %}<div class="flash-list" role="alert" aria-live="polite">{% for message in messages %}<p class="flash">{{ message }}</p>{% endfor %}</div>{% endif %}
    {% endwith %}
    <form method="post" autocomplete="on">
      <div class="field"><label for="account_number">رقم الحساب</label><input id="account_number" name="account_number" type="text" inputmode="numeric" autocomplete="username" placeholder="أدخل رقم حسابك" required autofocus></div>
      <div class="field"><label for="password">كلمة المرور</label><div class="input-wrap"><input class="password-input" id="password" name="password" type="password" autocomplete="current-password" placeholder="أدخل كلمة المرور" required><button class="toggle-password" type="button" data-target="password" aria-label="إظهار كلمة المرور">إظهار</button></div></div>
      <button class="primary-btn" type="submit">تسجيل الدخول</button>
    </form>
    <div class="auth-links"><span>ليس لديك حساب؟</span><a href="/register">إنشاء حساب جديد</a></div>
    <div class="secure-note"><svg viewBox="0 0 24 24"><rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/></svg><span>جلسة دخول محمية ومشفّرة</span></div>
  </section>
</main>
<script>
document.querySelectorAll(".toggle-password").forEach(function(button){button.addEventListener("click",function(){var field=document.getElementById(button.dataset.target);var show=field.type==="password";field.type=show?"text":"password";button.textContent=show?"إخفاء":"إظهار";button.setAttribute("aria-label",show?"إخفاء كلمة المرور":"إظهار كلمة المرور");});});
</script>
</body>
</html>
"""


REGISTER_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#21113f">
<title>إنشاء حساب | برو ماستر</title>
<style>
:root{color-scheme:light;--ink:#241b39;--muted:#7b718d;--purple:#5b35a6;--gold:#d8b56a;--line:#e9e3f1}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html{min-height:100%;background:#21113f}
body{margin:0;min-height:100vh;min-height:100svh;padding:24px 15px calc(22px + env(safe-area-inset-bottom));display:grid;place-items:center;position:relative;overflow-x:hidden;background:radial-gradient(ellipse at 10% 5%,rgba(137,91,209,.48),transparent 36%),radial-gradient(ellipse at 92% 90%,rgba(207,165,88,.19),transparent 32%),linear-gradient(145deg,#160d2c,#30205b 54%,#17102b);font-family:system-ui,-apple-system,"Segoe UI",Tahoma,Arial,sans-serif;color:var(--ink)}
body:before,body:after{content:"";position:fixed;pointer-events:none;border:1px solid rgba(222,190,124,.16);border-radius:50%;width:340px;height:340px;inset:auto auto -190px -170px}
body:after{width:250px;height:250px;inset:-140px -110px auto auto}
.auth-wrap{width:100%;max-width:470px;position:relative;z-index:1}
.brand{text-align:center;color:#fff;margin:0 auto 17px}
.brand-mark{width:62px;height:62px;margin:0 auto 9px;display:grid;place-items:center;border:1px solid rgba(226,193,125,.65);border-radius:20px;background:linear-gradient(145deg,rgba(255,255,255,.17),rgba(255,255,255,.04));box-shadow:0 12px 34px rgba(0,0,0,.22)}
.brand-mark svg{width:36px;height:36px;fill:none;stroke:#e7c77f;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
.brand h1{margin:0;font-size:24px;font-weight:950}
.brand p{margin:5px 0 0;color:#d9cfe9;font-size:11px}
.auth-card{padding:clamp(20px,5vw,28px);border:1px solid rgba(255,255,255,.72);border-radius:25px;background:rgba(255,255,255,.97);box-shadow:0 24px 70px rgba(5,2,18,.32)}
.card-heading{margin:0 0 5px;font-size:22px;font-weight:900;color:#2b1b48}
.card-subtitle{margin:0 0 17px;color:var(--muted);font-size:12px;line-height:1.7}
.field{display:block;margin:0 0 12px}
.field label{display:block;margin:0 2px 6px;color:#43365a;font-size:12px;font-weight:850}
.input-wrap{position:relative}
input{display:block;width:100%;height:50px;padding:0 13px;border:1px solid #e2dce9;border-radius:13px;background:#fbfaff;color:#241b39;font:inherit;font-size:14px;outline:none;transition:border-color .18s,box-shadow .18s}
input::placeholder{color:#a49aaf}
input:focus{border-color:#7955b8;box-shadow:0 0 0 4px rgba(111,75,170,.12);background:#fff}
.password-input{padding-left:53px}
.toggle-password{position:absolute;left:6px;top:6px;width:40px;height:38px;border:0;border-radius:10px;background:#f0ebf7;color:#634394;font-size:11px;font-weight:800}
.pin-input{letter-spacing:7px;text-align:center;font-weight:900}
.primary-btn{display:flex;align-items:center;justify-content:center;width:100%;min-height:53px;margin-top:8px;border:0;border-radius:14px;background:linear-gradient(110deg,#6843ad,#39216e);box-shadow:0 9px 20px rgba(74,43,126,.22);color:#fff;font:inherit;font-size:15px;font-weight:900;cursor:pointer}
.flash-list{margin:0 0 14px}
.flash{margin:7px 0;padding:10px 12px;border:1px solid #f0caca;border-radius:12px;background:#fff2f1;color:#a33232;font-size:12px;line-height:1.6}
.note{margin:0 0 16px;padding:12px 13px;border:1px solid #e8def5;border-radius:13px;background:linear-gradient(110deg,#f7f2fc,#fffaf0);color:#675477;font-size:11px;line-height:1.8}
.note strong{color:#4e2f84}
.auth-links{display:flex;justify-content:center;align-items:center;gap:9px;flex-wrap:wrap;margin-top:18px;padding-top:15px;border-top:1px solid #e5eee6;color:#526b5a;font-size:13px}
.auth-links a{display:inline-flex;align-items:center;justify-content:center;min-height:42px;padding:9px 17px;border:1px solid #16834f;border-radius:12px;background:#eaf6ee;color:#0e6940!important;font-weight:950;text-decoration:none;box-shadow:0 3px 10px rgba(22,131,79,.08)}
.auth-links a:focus-visible{outline:3px solid #d5b46c;outline-offset:3px}
.auth-links a:active{transform:scale(.98)}
@media(max-width:360px){body{padding-right:11px;padding-left:11px}.auth-card{padding:19px 15px;border-radius:21px}.brand{margin-bottom:13px}.brand-mark{width:55px;height:55px}input{height:47px}.field{margin-bottom:10px}}
@media(max-height:760px){body{place-items:start center;padding-top:13px}.brand{margin-bottom:10px}.brand-mark{width:49px;height:49px;margin-bottom:5px}.brand-mark svg{width:30px;height:30px}}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}

/* National digital finance identity: Sudan green, gold and clear mobile hierarchy */
html{background:#0d3c2a!important}body{background:radial-gradient(ellipse at 8% 5%,rgba(194,163,91,.22),transparent 34%),radial-gradient(ellipse at 92% 90%,rgba(28,130,79,.34),transparent 35%),linear-gradient(145deg,#082b20,#10553a 56%,#082b20)!important;overflow-x:hidden;overflow-y:auto;min-height:100svh}
.auth-wrap{width:min(100%,460px)!important;margin:auto!important;padding:8px 0}
.brand-mark{border-color:rgba(222,194,126,.82)!important;background:linear-gradient(145deg,rgba(255,255,255,.16),rgba(255,255,255,.04))!important;box-shadow:0 12px 34px rgba(0,0,0,.2),inset 0 1px rgba(255,255,255,.18)!important}
.brand-mark svg{stroke:#e6cb83!important}.brand h1{color:#fff!important;letter-spacing:0}.brand p{color:#d7eadc!important}
.auth-card{width:100%;max-width:100%;border:1px solid rgba(219,197,145,.55)!important;border-radius:24px!important;background:linear-gradient(150deg,#fff 0%,#fbfdf9 100%)!important;box-shadow:0 24px 70px rgba(0,0,0,.28)!important}
.card-heading{color:#17442f!important}.card-subtitle{color:#718477!important}.field label{color:#315b43!important}
input{width:100%;min-width:0;max-width:100%;border:1px solid #d9e5da!important;background:#f8fbf7!important;border-radius:13px!important;color:#183b2c!important}
input:focus{border-color:#16834f!important;box-shadow:0 0 0 4px rgba(22,131,79,.12)!important}
.primary-btn{background:linear-gradient(110deg,#08764b,#14583c)!important;box-shadow:0 9px 20px rgba(14,91,55,.2)!important}
.auth-links a{color:#126b43!important}.secure-note{color:#78897c!important}
.note{border-color:#e8dfc5!important;background:linear-gradient(110deg,#f3f8f2,#fff9eb)!important;color:#5b6e5e!important}.note strong{color:#856b31!important}
@media(max-width:420px){body{display:block;padding:16px 12px calc(18px + env(safe-area-inset-bottom))!important}.auth-wrap{max-width:430px!important}.brand{margin-bottom:15px!important}.brand-mark{width:58px!important;height:58px!important;border-radius:18px!important}.brand h1{font-size:clamp(21px,6vw,26px)!important}.auth-card{padding:clamp(17px,5vw,23px)!important;border-radius:20px!important}.card-heading{font-size:21px!important}input{height:50px!important}.primary-btn{min-height:50px!important}}
@media(max-height:690px){body{display:block!important;padding-top:12px!important}.brand-mark{width:48px!important;height:48px!important;margin-bottom:5px!important}.brand-mark svg{width:30px!important;height:30px!important}.brand{margin-bottom:10px!important}}
</style>
</head>
<body>
<main class="auth-wrap">
  <header class="brand"><div class="brand-mark" aria-hidden="true"><svg viewBox="0 0 48 48"><path d="M24 4 39 10v12c0 10-6 17-15 22C15 39 9 32 9 22V10z"/><path d="m16 26 5 5 11-14"/><path d="M18 12h12"/></svg></div><h1>برو ماستر</h1><p>خطوتك الأولى إلى عالمك الرقمي</p></header>
  <section class="auth-card">
    <h2 class="card-heading">أنشئ حسابك الجديد</h2>
    <p class="card-subtitle">أكمل البيانات التالية لبدء استخدام خدمات برو ماستر.</p>
    {% with messages = get_flashed_messages() %}
      {% if messages %}<div class="flash-list" role="alert" aria-live="polite">{% for message in messages %}<p class="flash">{{ message }}</p>{% endfor %}</div>{% endif %}
    {% endwith %}
    <div class="note"><strong>معلومة مهمة:</strong> يبدأ الحساب دون رصيد. رقم حسابك المكوّن من 7 أرقام سيظهر بعد إتمام التسجيل، ولا تتم إضافة أي رصيد إلا بعد التحقق من الدفع.</div>
    <form method="post" autocomplete="off">
      <div class="field"><label for="full_name">الاسم الكامل</label><input id="full_name" name="full_name" type="text" autocomplete="name" placeholder="اكتب اسمك الكامل" maxlength="120" required></div>
      <div class="field"><label for="username">اسم المستخدم</label><input id="username" name="username" type="text" autocomplete="username" placeholder="اختر اسم مستخدم" maxlength="50" required></div>
      <div class="field"><label for="password">كلمة المرور</label><div class="input-wrap"><input class="password-input" id="password" name="password" type="password" autocomplete="new-password" minlength="8" maxlength="72" placeholder="8 أحرف على الأقل" required><button class="toggle-password" type="button" data-target="password">إظهار</button></div></div>
      <div class="field"><label for="pin">رمز PIN للتحويل</label><input class="pin-input" id="pin" name="pin" type="password" inputmode="numeric" pattern="[0-9]{4}" maxlength="4" minlength="4" autocomplete="new-password" placeholder="••••" aria-describedby="pin-help" required><small id="pin-help" style="display:block;margin:5px 2px 0;color:#8b8098;font-size:10px">أربعة أرقام، احتفظ به ولا تشاركه مع أحد.</small></div>
      <button class="primary-btn" type="submit">إنشاء الحساب</button>
    </form>
    <div class="auth-links"><span>لديك حساب بالفعل؟</span><a href="/login">تسجيل الدخول</a></div>
  </section>
</main>
<script>
document.querySelectorAll(".toggle-password").forEach(function(button){button.addEventListener("click",function(){var field=document.getElementById(button.dataset.target);var show=field.type==="password";field.type=show?"text":"password";button.textContent=show?"إخفاء":"إظهار";});});
</script>
</body>
</html>
"""


ACCOUNT_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
برو ماستر - خدمات المتجر الرقمي
</title>

<style>

body {
    margin:0;
    background:#f0f2f5;
    font-family:Arial,sans-serif;
    color:#333;
}

.bank-header {
    background:linear-gradient(135deg,#007bff,#0056b3);
    color:white;
    padding:12px 15px;
    display:flex;
    justify-content:space-between;
    align-items:center;
}

.logo-text {
    font-weight:bold;
    font-size:18px;
}

.menu-icons a {
    color:white;
    text-decoration:none;
    font-size:20px;
    margin-left:15px;
}

.account-box {
    background:white;
    margin:15px;
    padding:15px;
    border-radius:10px;
    border:1px solid #ddd;
    display:flex;
    justify-content:space-between;
    align-items:center;
}

.info div:first-child {
    font-weight:bold;
    color:#a78338;
}

.info div:last-child {
    color:#666;
    font-size:13px;
    margin-top:3px;
}

.welcome-msg {
    font-size:15px;
    font-weight:bold;
    color:#a78338;
    background:#eef6ff;
    padding:8px 14px;
    border-radius:6px;
}

.grid {
    display:grid;
    grid-template-columns:repeat(3,1fr);
    gap:10px;
    padding:0 15px 30px;
}

.card {
    background:white;
    border:1px solid #e5e7eb;
    border-radius:10px;
    padding:15px 5px;
    text-align:center;
    text-decoration:none;
    color:#333;
    display:flex;
    flex-direction:column;
    align-items:center;
    justify-content:center;
    min-height:85px;
}

.icon {
    font-size:22px;
    margin-bottom:6px;
}

.title {
    font-size:12px;
    font-weight:bold;
}

</style>

</head>

<body>

<div class="bank-header">

<div class="logo-text">
برو ماستر
</div>

<div class="menu-icons">

{% if user["role"] == "founder" %}
<a href="/founder/panel" title="مراجعة تغذية الحسابات" style="font-size:15px;background:rgba(255,255,255,0.2);padding:6px 9px;border-radius:8px;">👑 المالية</a>
<a href="/store/admin" title="لوحة إدارة المتجر والصرف" style="font-size:15px;background:rgba(255,255,255,0.2);padding:6px 9px;border-radius:8px;">🏛 لوحة المالك</a>
{% endif %}

<a href="/notifications">
🔔
</a>

<a href="/logout">
🚪
</a>

</div>

</div>

<div class="account-box">

<div class="info">

<div>
حساب توفير
</div>

<div>
{{ user["account_number"] }}
</div>

</div>

<div class="welcome-msg">
أهلاً بك، {{ user["full_name"] }}
</div>

</div>

<div class="grid">

<a
href="/account_details"
class="card"
>

<span class="icon">👤</span>
<span class="title">
تفاصيل الحساب
</span>

</a>


<a
href="/account/funding"
class="card"
>

<span class="icon">💰</span>
<span class="title">
تغذية حسابي
</span>

</a>


<a
href="/transfer"
class="card"
>

<span class="icon">🔄</span>
<span class="title">
تحويلات
</span>

</a>


<a
href="/external_transfer"
class="card"
>

<span class="icon">🌐</span>
<span class="title">
تحويل خارجي
</span>

</a>


<a
href="/generic_section?title=دفع+فواتير"
class="card"
>

<span class="icon">📄</span>
<span class="title">
دفع فواتير
</span>

</a>


<a
href="/generic_section?title=سحب+بدون+بطاقة"
class="card"
>

<span class="icon">🏧</span>
<span class="title">
سحب بدون بطاقة
</span>

</a>


<a
href="/generic_section?title=PAY+البنك"
class="card"
>

<span class="icon">📱</span>
<span class="title">
PAY البنك
</span>

</a>


<a
href="/generic_section?title=طلب+الودائع"
class="card"
>

<span class="icon">💰</span>
<span class="title">
طلب الودائع الاستثمارية
</span>

</a>


<a
href="/generic_section?title=إدارة+المستفيدين"
class="card"
>

<span class="icon">👥</span>
<span class="title">
إدارة المستفيدين
</span>

</a>


<a
href="/history"
class="card"
>

<span class="icon">📊</span>
<span class="title">
المعاملات السابقة
</span>

</a>


<a
href="/generic_section?title=إدارة+البطاقات"
class="card"
>

<span class="icon">💳</span>
<span class="title">
إدارة البطاقات
</span>

</a>


<a
href="/generic_section?title=طلبات"
class="card"
>

<span class="icon">✍️</span>
<span class="title">
طلبات
</span>

</a>


<a
href="/generic_section?title=أمر+دفع+دائم"
class="card"
>

<span class="icon">⏰</span>
<span class="title">
أمر دفع دائم
</span>

</a>

</div>

</body>
</html>
"""


ACCOUNT_DETAILS_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
تفاصيل الحساب - برو ماستر
</title>

<style>

body {
    margin:0;
    background:#f0f2f5;
    font-family:Arial;
}

.top-header {
    background:linear-gradient(135deg,#007bff,#0056b3);
    padding:12px 15px;
    display:flex;
    justify-content:space-between;
    align-items:center;
    color:white;
}

.top-header h2 {
    margin:0;
    font-size:18px;
}

.back-btn {
    background:white;
    color:#a78338;
    padding:5px 12px;
    border-radius:4px;
    text-decoration:none;
    font-weight:bold;
    font-size:12px;
}

.content {
    max-width:450px;
    margin:15px auto;
    padding:0 10px;
}

.card {
    background:white;
    border-radius:8px;
    border:1px solid #ddd;
    overflow:hidden;
}

.card-header {
    padding:15px;
    display:flex;
    justify-content:space-between;
    align-items:center;
}

.acc-type {
    font-weight:bold;
    color:#a78338;
}

.acc-nums {
    font-size:13px;
    color:#555;
    margin-top:3px;
}

.balance-badge {
    background:#e8f8f0;
    padding:6px 12px;
    border-radius:6px;
}

.balance-amount {
    font-size:16px;
    font-weight:bold;
    color:#00a65a;
}

.card-actions {
    display:grid;
    grid-template-columns:1fr 1fr;
    background:#fafafa;
}

.action-btn {
    padding:12px;
    text-decoration:none;
    color:#333;
    font-size:13px;
    font-weight:bold;
    text-align:center;
    border-top:1px solid #eee;
}

</style>

</head>

<body>

<div class="top-header">

<h2>
تفاصيل الحساب
</h2>

<a
href="/account"
class="back-btn"
>

رجوع 〉

</a>

</div>

<div class="content">

<div class="card">

<div class="card-header">

<div>

<div class="acc-type">
حساب توفير
</div>

<div class="acc-nums">

<div>
الحساب - {{ user["account_number"] }}
</div>

<div
style="font-size:11px;margin-top:2px"
>
IBAN - SD450408{{ user["account_number"] }}
</div>

</div>

</div>

<div class="balance-badge">

<div class="balance-amount">
{{ money(user["balance"]) }}
</div>

</div>

</div>

<div class="card-actions">

<a
href="/history"
class="action-btn"
>

📄 عرض كشف الحساب

</a>

<a
href="/account_details"
class="action-btn"
>

🔲 رمز الدفع السريع QR

</a>

</div>

</div>

</div>

</body>
</html>
"""


FUNDING_HTML = """
<!doctype html><html lang="ar" dir="rtl"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#f4f8fb">
<title>تغذية الحساب | برو ماستر</title>
<style>
:root{color-scheme:light;--ink:#18364b;--muted:#718496;--blue:#0876b9;--green:#16834f;--line:#e3ebf1}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}body{margin:0;background:#f4f8fb;color:var(--ink);font:15px/1.65 system-ui,-apple-system,"Segoe UI",Tahoma,Arial,sans-serif}
a{color:var(--blue);text-decoration:none}.top-header{position:sticky;top:0;z-index:10;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:13px 16px;background:rgba(255,255,255,.96);border-bottom:1px solid var(--line);backdrop-filter:blur(14px)}
.top-header h2{margin:0;font-size:17px;font-weight:900;color:#153d5b}.back-btn{padding:9px 13px;border-radius:12px;background:#edf5fa;color:#075b91;font-weight:800;font-size:12px}
.page{width:min(100% - 24px,620px);margin:18px auto 36px}.hero{padding:22px;border-radius:24px;background:linear-gradient(125deg,#073b69,#086da5 58%,#16834f);color:#fff;box-shadow:0 14px 30px rgba(5,63,103,.14)}
.hero small{display:block;color:#d8edf8;font-weight:700}.hero h1{margin:6px 0;color:#fff;font-size:24px}.hero p{margin:0;color:#e5f3fa;font-size:13px}
.card{margin-top:14px;padding:18px;border:1px solid var(--line);border-radius:20px;background:#fff;box-shadow:0 4px 16px rgba(24,60,85,.045)}.card h2{margin:0 0 12px;color:#183d56;font-size:17px}
.account-card{border:1px solid #b9dfcd;background:linear-gradient(145deg,#f0faf4,#fff);border-radius:17px;padding:16px}.account-card .bank{color:#16834f;font-size:12px;font-weight:900;letter-spacing:.5px}
.account-number{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:8px 0}.account-number strong{font-size:clamp(25px,7vw,32px);letter-spacing:2px;color:#153d5b;font-variant-numeric:tabular-nums;direction:ltr}
.copy-btn{flex:0 0 auto;min-height:38px;padding:7px 12px;border:1px solid #cfe4d8;border-radius:11px;background:#fff;color:#16834f;font-weight:850}
.notice{margin:12px 0 0;padding:11px 12px;border-radius:12px;background:#fff8e8;color:#805b16;font-size:12px}
label{display:block;margin:12px 0 5px;color:#36576c;font-size:13px;font-weight:800}
input,select,textarea{display:block;width:100%;min-height:48px;padding:12px 13px;border:1px solid #d8e4ec;border-radius:13px;background:#f8fbfd;color:#18364b;font:inherit}
input:focus,select:focus,textarea:focus{outline:3px solid rgba(8,118,185,.13);border-color:#1684bd}textarea{min-height:84px;resize:vertical}input[type=file]{padding:10px;background:#fff}
.preview{display:none;width:100%;max-height:260px;object-fit:contain;margin-top:10px;border:1px solid var(--line);border-radius:14px;background:#f8fbfd}
.submit-btn{display:flex;width:100%;min-height:50px;align-items:center;justify-content:center;margin-top:18px;border:0;border-radius:14px;background:linear-gradient(110deg,#0876b9,#16834f);color:#fff;font:850 15px system-ui;box-shadow:0 8px 18px rgba(8,118,185,.16)}
.flash{margin:10px 0;padding:12px 14px;border-radius:12px;background:#fff1f0;color:#a92f2b;font-weight:750;font-size:13px}
.request{padding:14px 0;border-bottom:1px solid #edf1f4}.request:last-child{border-bottom:0}.request-top{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.status{display:inline-flex;padding:4px 10px;border-radius:30px;background:#fff5df;color:#946313;font-size:11px;font-weight:900}.status.APPROVED{background:#eaf6ef;color:#137344}.status.REJECTED{background:#fff0ef;color:#b43c38}
.request p{margin:6px 0;color:#526b7d;font-size:12px}.empty{text-align:center;padding:20px;color:var(--muted);font-size:13px}
@media(max-width:380px){.page{width:calc(100% - 18px)}.card{padding:14px}.hero{padding:18px}}

:root{--ink:#183b2c;--muted:#718477;--blue:#08764b;--green:#16834f;--line:#dfeae2}
html,body{max-width:100%;overflow-x:hidden;background:#f3f7f3!important;color:#183b2c}
.top-header{background:rgba(255,255,255,.97)!important;border-bottom-color:#dce8df}.top-header h2{color:#17432f!important}
.page{width:min(100% - 20px,650px)!important;margin:14px auto 28px!important}
.hero{background:linear-gradient(125deg,#073d2b,#08764b 60%,#b18c46)!important;box-shadow:0 12px 26px rgba(8,79,47,.13)!important}
.card{border-color:#dfe9e1!important;box-shadow:0 5px 16px rgba(25,66,43,.04)!important}
.account-card{border-color:#c9dfce!important;background:linear-gradient(145deg,#f0f8f1,#fffaf0)!important}.account-card .bank{color:#176b43!important}
.account-number strong{color:#17432f!important;letter-spacing:1px!important;overflow-wrap:anywhere}.copy-btn{border-color:#d4e3d6!important;color:#176b43!important}
.submit-btn{background:linear-gradient(110deg,#08764b,#b38e4a)!important}
input,select,textarea{min-width:0;max-width:100%;border-color:#d7e4d8!important;background:#fbfdfb!important}
@media(max-width:420px){.page{width:calc(100% - 18px)!important;margin:10px auto 22px!important}.top-header{padding:10px 12px!important;flex-wrap:wrap}.hero,.card{padding:15px!important;border-radius:17px!important}.account-number{align-items:flex-start;flex-wrap:wrap}.account-number strong{font-size:clamp(21px,6vw,28px)!important}.copy-btn{min-height:40px}.submit-btn{min-height:48px}}
</style></head><body>
<header class="top-header"><h2>تغذية حسابي</h2><a href="/store/" class="back-btn">العودة للرئيسية</a></header>
<main class="page">
{% with messages = get_flashed_messages() %}{% for message in messages %}<div class="flash">{{ message }}</div>{% endfor %}{% endwith %}
<section class="hero"><small>PRO MASTER · ACCOUNT FUNDING</small><h1>أضف رصيداً إلى حسابك</h1><p>حوّل إلى حساب الاستقبال المعتمد، ثم أرسل بيانات العملية والإيصال للمراجعة.</p></section>
<section class="card"><h2>اختر حساب الاستقبال</h2>
{% if receive_accounts %}<label for="receiving_account_id">وسيلة الدفع والحساب</label><select id="receiving_account_id" required>{% for item in receive_accounts %}<option value="{{item['id']}}" data-label="{{item['label']}}" data-number="{{item['account_number']}}" data-provider="{{item['provider']}}" data-instructions="{{item['instructions']}}">{{item['method_name'] or {'FAWRY':'فوري','BANKAK':'بنكك','BRAVO':'برافو','BANK_TRANSFER':'تحويل بنكي'}[item['provider']]}} · {{item['label']}}</option>{% endfor %}</select>
<div class="account-card"><div class="bank" id="receiveLabel">{{receive_accounts[0]['label']}}</div><div class="account-number"><strong id="receiveAccount" dir="ltr">{{receive_accounts[0]['account_number']}}</strong><button class="copy-btn" type="button" id="copyAccount">نسخ الرقم</button></div><small id="receiveInstructions">{{receive_accounts[0]['instructions'] or "حوّل إلى هذا الحساب فقط، ثم أرسل إثبات العملية."}}</small></div>
{% else %}<div class="notice">لا توجد حسابات استقبال متاحة حالياً. يرجى التواصل مع الدعم.</div>{% endif %}
<div class="notice">أتمم التحويل أولاً. لا تتم إضافة الرصيد تلقائياً؛ تتم الإضافة بعد مراجعة الإيصال ورقم العملية واعتماد الطلب من المالك.</div></section>
<section class="card"><h2>إرسال طلب التغذية</h2><form method="post" enctype="multipart/form-data" id="fundingForm">
<input type="hidden" name="csrf" value="{{ csrf_token() }}">
<input type="hidden" name="receiving_account_id" id="receivingAccountHidden" value="{% if receive_accounts %}{{receive_accounts[0]['id']}}{% endif %}">
<label for="amount">المبلغ المحوّل (SDG)</label><input type="number" name="amount" id="amount" min="1" step="1" inputmode="numeric" placeholder="أدخل المبلغ" required>
<label for="operation_number">رقم العملية البنكية</label><input type="text" name="operation_number" id="operation_number" maxlength="100" autocomplete="off" placeholder="أدخل رقم العملية كما يظهر في الإشعار" required>
<label for="receipt_image">صورة إشعار التحويل</label><input type="file" name="receipt_image" id="receipt_image" accept="image/png,image/jpeg,image/webp" required><img class="preview" id="receiptPreview" alt="معاينة إيصال التحويل">
<label for="note">ملاحظات إضافية (اختياري)</label><textarea name="note" id="note" maxlength="500" placeholder="أي معلومات تساعد في مراجعة العملية"></textarea>
<button class="submit-btn" type="submit">إرسال طلب التغذية للمراجعة</button></form></section>
<section class="card"><h2>سجل طلبات التغذية</h2>{% for req in user_requests %}
<div class="request"><div class="request-top"><b>{{ req["reference"] }}</b><span class="status {{ req['status'] }}">{{ "معتمد" if req["status"]=="APPROVED" else ("مرفوض" if req["status"]=="REJECTED" else "قيد المراجعة") }}</span></div>
<p>المبلغ: <b>{{ money(req["amount"]) }} SDG</b> · رقم العملية: {{ req["operation_number"] }}</p><p>{{ req["created_at"][:19] }}</p>{% if req["founder_note"] %}<p>ملاحظة الإدارة: {{ req["founder_note"] }}</p>{% endif %}</div>
{% else %}<div class="empty">لا توجد طلبات تغذية سابقة.</div>{% endfor %}</section></main>
<script>(function(){const select=document.getElementById('receiving_account_id'),hidden=document.getElementById('receivingAccountHidden'),label=document.getElementById('receiveLabel'),copy=document.getElementById('copyAccount'),account=document.getElementById('receiveAccount');if(select&&hidden&&account){select.addEventListener('change',function(){const o=select.options[select.selectedIndex];hidden.value=o.value;account.textContent=o.dataset.number||'';if(label)label.textContent=o.dataset.label||'';const info=document.getElementById('receiveInstructions');if(info)info.textContent=o.dataset.instructions||'حوّل إلى هذا الحساب فقط، ثم أرسل إثبات العملية.';});}if(copy&&account){copy.addEventListener('click',async function(){const value=account.textContent.trim();try{if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(value);copy.textContent='تم النسخ';return;}}catch(e){}const field=document.createElement('textarea');field.value=value;field.setAttribute('readonly','');field.style.position='fixed';field.style.opacity='0';document.body.appendChild(field);field.select();let copied=false;try{copied=document.execCommand('copy');}catch(e){}field.remove();copy.textContent=copied?'تم النسخ':'حدد الرقم للنسخ';});}const input=document.getElementById('receipt_image'),preview=document.getElementById('receiptPreview');if(input&&preview){input.addEventListener('change',function(){const f=input.files&&input.files[0];if(!f){preview.removeAttribute('src');preview.style.display='none';return;}if(!/^image\\/(png|jpeg|webp)$/.test(f.type)){input.value='';preview.style.display='none';return;}preview.src=URL.createObjectURL(f);preview.style.display='block';});}const form=document.getElementById('fundingForm');if(form){form.addEventListener('submit',function(){const b=form.querySelector('button[type=submit]');if(b){b.disabled=true;b.textContent='جارٍ إرسال الطلب…';}});}})();</script>
</body></html>
"""

FOUNDER_PANEL_HTML = """
<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#f4f8fb"><title>مركز المالك | مراجعة التغذية</title>
<style>
:root{--ink:#18364b;--muted:#718496;--blue:#0876b9;--green:#16834f;--line:#e3ebf1}*{box-sizing:border-box}body{margin:0;background:#f4f8fb;color:var(--ink);font:14px/1.6 system-ui,-apple-system,"Segoe UI",Tahoma,Arial,sans-serif}
.top-header{position:sticky;top:0;z-index:10;display:flex;justify-content:space-between;align-items:center;gap:10px;padding:13px 16px;background:#fff;border-bottom:1px solid var(--line)}.top-header h2{margin:0;font-size:16px;color:#153d5b}.back-btn{padding:8px 12px;border-radius:11px;background:#edf5fa;color:#075b91;text-decoration:none;font-weight:800;font-size:12px}
.content{width:min(100% - 24px,900px);margin:18px auto 40px}.hero{padding:20px;border-radius:22px;background:linear-gradient(125deg,#073b69,#086da5 58%,#16834f);color:#fff}.hero h1{margin:0;color:#fff;font-size:23px}.hero p{margin:5px 0 0;color:#e1f1f8}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:14px 0}.stat,.card{padding:16px;border:1px solid var(--line);border-radius:17px;background:#fff;box-shadow:0 4px 14px rgba(24,60,85,.04)}.stat small{color:var(--muted)}.stat strong{display:block;margin-top:5px;font-size:23px;color:#0876b9}
.card{margin:13px 0}.card h2{margin:0 0 10px;font-size:17px;color:#183d56}.request{padding:16px 0;border-bottom:1px solid #edf1f4}.request:last-child{border-bottom:0}
.details{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.detail{padding:10px;border-radius:11px;background:#f7fafc;min-width:0}.detail small{display:block;color:var(--muted);font-size:11px}.detail b{overflow-wrap:anywhere}
.receipt{display:inline-flex;align-items:center;gap:7px;margin:10px 0;padding:9px 12px;border-radius:11px;background:#eaf4fb;color:#075b91;text-decoration:none;font-weight:850}
.actions{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-top:12px}.actions input{grid-column:1/-1}
input{width:100%;min-height:43px;padding:10px 12px;border:1px solid #d8e4ec;border-radius:11px;background:#f8fbfd;font:inherit}button{min-height:44px;padding:9px 12px;border:0;border-radius:11px;color:#fff;font-weight:850;font:inherit;cursor:pointer}.approve{background:#16834f}.reject{background:#c74440}
.flash{padding:12px;border-radius:11px;background:#fff1f0;color:#a92f2b;font-weight:750}.status{display:inline-flex;padding:4px 10px;border-radius:30px;background:#fff5df;color:#946313;font-size:11px;font-weight:900}.status.APPROVED{background:#eaf6ef;color:#137344}.status.REJECTED{background:#fff0ef;color:#b43c38}.empty{padding:22px;text-align:center;color:var(--muted)}
@media(max-width:560px){.stats{grid-template-columns:1fr 1fr}.details{grid-template-columns:1fr}.content{width:calc(100% - 18px)}}

:root{--ink:#183b2c;--muted:#718477;--blue:#08764b;--green:#16834f;--line:#dfeae2}
html,body{max-width:100%;overflow-x:hidden;background:#f3f7f3!important;color:#183b2c}
.top-header{background:rgba(255,255,255,.97)!important;border-bottom-color:#dce8df;flex-wrap:wrap}.top-header h2{color:#17432f!important}
.content{width:min(100% - 20px,920px)!important;margin:14px auto 30px!important}.hero{background:linear-gradient(125deg,#073d2b,#08764b 60%,#b18c46)!important}
.stat,.card{border-color:#dfe9e1!important;box-shadow:0 5px 16px rgba(25,66,43,.04)!important}.stat strong{color:#08764b!important}
.detail{background:#f5f9f5!important;min-width:0;overflow-wrap:anywhere}button{background:#08764b!important}
@media(max-width:420px){.content{width:calc(100% - 18px)!important}.stats{grid-template-columns:repeat(2,minmax(0,1fr))}.details{grid-template-columns:1fr}.actions{grid-template-columns:1fr}.actions input{grid-column:1}.top-header{padding:10px 12px!important}.hero,.card{padding:14px!important;border-radius:17px!important}.actions button{width:100%}}
</style></head><body><header class="top-header"><h2>مركز المالك · طلبات التغذية</h2><a href="/founder/receiving-accounts" class="back-btn">حسابات الاستقبال</a><a href="/store/admin" class="back-btn">لوحة المنصة</a></header>
<main class="content">{% with messages = get_flashed_messages() %}{% for message in messages %}<div class="flash">{{ message }}</div>{% endfor %}{% endwith %}
<section class="hero"><h1>مراجعة طلبات تغذية الحسابات</h1><p>افحص صورة الإيصال ورقم العملية قبل اعتماد أي مبلغ.</p></section>
<section class="stats"><div class="stat"><small>رصيد الحساب البنكي الأساسي</small><strong>{{ money(founder_user["balance"]) }} SDG</strong></div><div class="stat"><small>محفظة المنصة · SDG</small><strong>{{ money(store_wallets["SDG"]) }} SDG</strong></div><div class="stat"><small>الأصول الرقمية · URC</small><strong>{{ money(store_wallets["URC"]) }} URC</strong></div><div class="stat"><small>طلبات معلقة</small><strong>{{ pending_requests|length }}</strong></div><div class="stat"><small>إجمالي الطلبات المعروضة</small><strong>{{ all_requests|length }}</strong></div></section>
<section class="card"><h2>الطلبات بانتظار المراجعة</h2>{% for req in pending_requests %}
<article class="request"><div class="details"><div class="detail"><small>مرجع الطلب</small><b>{{ req["reference"] }}</b></div><div class="detail"><small>العميل</small><b>{{ req["username"] }}</b></div><div class="detail"><small>رقم حساب العميل</small><b dir="ltr">{{ req["account_number"] }}</b></div><div class="detail"><small>المبلغ المطلوب</small><b>{{ money(req["amount"]) }} SDG</b></div><div class="detail"><small>وسيلة التحويل</small><b>{{ req["method"] }}</b></div><div class="detail"><small>حساب الاستقبال الذي حُوّل إليه</small><b>{{ req["receiving_account_label"] or "الحساب السابق" }} · {{ req["receiving_account_number"] or "—" }}</b></div><div class="detail"><small>رقم العملية البنكية</small><b dir="ltr">{{ req["operation_number"] }}</b></div><div class="detail"><small>تاريخ الطلب</small><b>{{ req["created_at"][:19] }}</b></div><div class="detail"><small>ملاحظة العميل</small><b>{{ req["note"] or "لا توجد" }}</b></div></div>
<a class="receipt" href="/founder/receipt_image/{{ req['receipt_image_path'] }}" target="_blank" rel="noopener">عرض صورة إيصال التحويل</a>
<form method="post" class="actions"><input type="hidden" name="csrf" value="{{ csrf_token() }}"><input type="hidden" name="funding_id" value="{{ req['id'] }}"><input type="text" name="founder_note" maxlength="500" placeholder="ملاحظة للعميل (اختياري)"><button type="submit" name="action" value="approve" class="approve">اعتماد وإضافة الرصيد</button><button type="submit" name="action" value="reject" class="reject">رفض الطلب</button></form></article>
{% else %}<div class="empty">لا توجد طلبات تغذية معلقة حالياً.</div>{% endfor %}</section>
<section class="card"><h2>سجل طلبات التغذية السابقة</h2>{% for req in all_requests %}
<article class="request"><div class="request-top"><b>{{ req["reference"] }}</b> <span class="status {{ req['status'] }}">{{ "معتمد" if req["status"]=="APPROVED" else ("مرفوض" if req["status"]=="REJECTED" else "قيد المراجعة") }}</span></div>
<div class="details"><div class="detail"><small>العميل / الحساب</small><b>{{ req["username"] }} · {{ req["account_number"] }}</b></div><div class="detail"><small>المبلغ ورقم العملية</small><b>{{ money(req["amount"]) }} SDG · {{ req["operation_number"] }}</b></div></div>
<a class="receipt" href="/founder/receipt_image/{{ req['receipt_image_path'] }}" target="_blank" rel="noopener">فتح الإيصال</a>{% if req["founder_note"] %}<p>ملاحظة المالك: {{ req["founder_note"] }}</p>{% endif %}</article>
{% else %}<div class="empty">لا يوجد سجل بعد.</div>{% endfor %}</section></main></body></html>
"""

TRANSFER_INDEX_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
التحويلات المصرفية
</title>

<style>

body {
    margin:0;
    background:#f0f2f5;
    font-family:Arial;
}

.top-header {
    background:linear-gradient(135deg,#007bff,#0056b3);
    padding:12px 15px;
    display:flex;
    justify-content:space-between;
    align-items:center;
    color:white;
}

.back-btn {
    background:white;
    color:#a78338;
    padding:5px 12px;
    border-radius:4px;
    text-decoration:none;
    font-weight:bold;
    font-size:12px;
}

.form-box {
    max-width:450px;
    margin:20px auto;
    background:white;
    padding:20px;
    border-radius:8px;
    border:1px solid #ddd;
}

.input-row {
    display:flex;
    align-items:center;
    border:1px solid #ccc;
    border-radius:6px;
    padding:4px 10px;
    margin-bottom:15px;
}

.input-row input {
    width:100%;
    border:0;
    outline:none;
    padding:10px;
    font-size:15px;
}

.submit-btn {
    background:linear-gradient(135deg,#007bff,#0056b3);
    color:white;
    border:0;
    padding:12px;
    border-radius:6px;
    font-weight:bold;
    width:100%;
}

.flash {
    color:#d90429;
    font-size:13px;
    font-weight:bold;
    text-align:center;
}

</style>

</head>

<body>

<div class="top-header">

<h2>
تحويل الأموال
</h2>

<a
href="/account"
class="back-btn"
>

رجوع 〉

</a>

</div>

<div class="form-box">

{% with messages = get_flashed_messages() %}

{% for message in messages %}

<p class="flash">
{{ message }}
</p>

{% endfor %}

{% endwith %}

<form method="post">

<input
type="hidden"
name="action"
value="lookup"
>

<input
type="hidden"
name="csrf"
value="{{ csrf_token() }}"
>

<div class="input-row">

<span
style="font-size:20px;margin-left:8px"
>

🔲

</span>

<input
name="receiver_account"
placeholder="أدخل رقم الحساب"
required
>

</div>

<button
type="submit"
class="submit-btn"
>

التحقق من الحساب

</button>

</form>

</div>

</body>
</html>
"""


TRANSFER_FORM_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
تأكيد التحويل
</title>

<style>

body {
    margin:0;
    background:#f0f2f5;
    font-family:Arial;
}

.top-header {
    background:linear-gradient(135deg,#007bff,#0056b3);
    padding:12px 15px;
    display:flex;
    justify-content:space-between;
    align-items:center;
    color:white;
}

.back-btn {
    background:white;
    color:#a78338;
    padding:5px 12px;
    border-radius:4px;
    text-decoration:none;
    font-weight:bold;
    font-size:12px;
}

.content {
    max-width:450px;
    margin:15px auto;
    padding:0 10px;
}

.info-card,
.form-card {
    background:white;
    border-radius:8px;
    border:1px solid #ddd;
    padding:15px;
    margin-bottom:15px;
}

.info-row {
    display:flex;
    justify-content:space-between;
    padding:8px 0;
    border-bottom:1px solid #f0f0f5;
    font-size:14px;
}

.info-row:last-child {
    border-bottom:0;
}

.info-label {
    color:#666;
    font-weight:bold;
}

.info-val {
    color:#111;
    font-weight:bold;
}

.form-group {
    display:flex;
    align-items:center;
    border:1px solid #ccc;
    border-radius:6px;
    padding:4px 10px;
    margin-bottom:12px;
}

.form-group input {
    width:100%;
    border:0;
    outline:none;
    padding:8px;
    font-size:14px;
}

.btn-container {
    display:flex;
    gap:10px;
    margin-top:15px;
}

.btn-cancel,
.btn-confirm {
    flex:1;
    padding:12px;
    border-radius:6px;
    font-weight:bold;
    text-align:center;
    text-decoration:none;
    border:0;
}

.btn-cancel {
    background:#6c757d;
    color:white;
}

.btn-confirm {
    background:linear-gradient(135deg,#007bff,#0056b3);
    color:white;
}

.flash {
    color:#d90429;
    text-align:center;
    font-weight:bold;
    font-size:13px;
}

</style>

</head>

<body>

<div class="top-header">

<h2>
تحويل الأموال
</h2>

<a
href="/account"
class="back-btn"
>

رجوع 〉

</a>

</div>

<div class="content">

{% with messages = get_flashed_messages() %}

{% for message in messages %}

<p class="flash">
{{ message }}
</p>

{% endfor %}

{% endwith %}

{% if receiver %}

<div class="info-card">

<div class="info-row">

<span class="info-label">
رقم الحساب
</span>

<span class="info-val">
{{ receiver["account_number"] }}
</span>

</div>

<div class="info-row">

<span class="info-label">
الاسم
</span>

<span class="info-val">
{{ receiver["full_name"] }}
</span>

</div>

<div class="info-row">

<span class="info-label">
نوع الحساب
</span>

<span class="info-val">
حساب توفير
</span>

</div>

</div>

<div class="form-card">

<form method="post">

<input
type="hidden"
name="csrf"
value="{{ csrf_token() }}"
>

<input
type="hidden"
name="action"
value="execute"
>

<input
type="hidden"
name="receiver_account"
value="{{ receiver_account }}"
>

<input
type="hidden"
name="idempotency_key"
value="{{ idempotency_key }}"
>

<div class="form-group">

<input
name="phone"
value=""
placeholder="رقم الهاتف للرسالة النصية"
>

</div>

<div class="form-group">

<input
name="amount"
type="number"
min="1"
step="1"
placeholder="أدخل المبلغ"
required
>

</div>

<div class="form-group">

<input
name="pin"
type="password"
maxlength="4"
inputmode="numeric"
placeholder="رمز PIN للتحويل (4 أرقام)"
required
>

</div>

<div class="form-group">

<input
name="comment"
maxlength="500"
placeholder="ملاحظات"
>

</div>

<div class="btn-container">

<a
href="/transfer"
class="btn-cancel"
>

إلغاء

</a>

<button
type="submit"
class="btn-confirm"
>

تأكيد التحويل

</button>

</div>

</form>

</div>

{% endif %}

</div>

</body>
</html>
"""


EXTERNAL_TRANSFER_MENU_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
التحويل الخارجي
</title>

<style>

body {
    margin:0;
    background:#f0f2f5;
    font-family:Arial;
}

.top-header {
    background:linear-gradient(135deg,#007bff,#0056b3);
    padding:12px 15px;
    display:flex;
    justify-content:space-between;
    color:white;
}

.back-btn {
    background:white;
    color:#a78338;
    padding:5px 12px;
    border-radius:4px;
    text-decoration:none;
}

.content {
    max-width:450px;
    margin:20px auto;
    padding:0 10px;
}

.option-card {
    background:white;
    border:1px solid #ddd;
    border-radius:10px;
    padding:20px;
    display:flex;
    align-items:center;
    gap:15px;
    text-decoration:none;
    color:#333;
}

.option-icon {
    font-size:32px;
}

.option-info h3 {
    margin:0 0 5px;
    color:#a78338;
    font-size:16px;
}

.option-info p {
    margin:0;
    color:#666;
    font-size:13px;
}

</style>

</head>

<body>

<div class="top-header">

<h2>
التحويل الخارجي
</h2>

<a
href="/account"
class="back-btn"
>

رجوع 〉

</a>

</div>

<div class="content">

<a
href="/external_transfer/digital_store"
class="option-card"
>

<div class="option-icon">
🛒
</div>

<div class="option-info">

<h3>
تحويل إلى منصة ديجيتال ستوري
</h3>

<p>
إرسال الأموال إلى حسابات منصة ديجيتال ستوري
</p>

</div>

</a>

</div>

</body>
</html>
"""


EXTERNAL_TRANSFER_LOOKUP_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
ديجيتال ستوري - برو ماستر
</title>

<style>

body {
    margin:0;
    background:#f0f2f5;
    font-family:Arial;
}

.top-header {
    background:linear-gradient(135deg,#007bff,#0056b3);
    padding:12px 15px;
    display:flex;
    justify-content:space-between;
    color:white;
}

.back-btn {
    background:white;
    color:#a78338;
    padding:5px 12px;
    border-radius:4px;
    text-decoration:none;
}

.form-box {
    max-width:450px;
    margin:20px auto;
    background:white;
    padding:20px;
    border-radius:8px;
    border:1px solid #ddd;
}

.input-row {
    display:flex;
    align-items:center;
    border:1px solid #ccc;
    border-radius:6px;
    padding:4px 10px;
    margin-bottom:15px;
}

.input-row input {
    width:100%;
    border:0;
    outline:none;
    padding:10px;
    font-size:15px;
}

.submit-btn {
    background:linear-gradient(135deg,#007bff,#0056b3);
    color:white;
    border:0;
    padding:12px;
    border-radius:6px;
    font-weight:bold;
    width:100%;
}

.flash {
    color:#d90429;
    font-size:13px;
    font-weight:bold;
    text-align:center;
}

.note {
    background:#fff3cd;
    color:#856404;
    padding:10px;
    border-radius:6px;
    font-size:12px;
    line-height:1.6;
}

</style>

</head>

<body>

<div class="top-header">

<h2>
تحويل خارجي - ديجيتال ستوري
</h2>

<a
href="/external_transfer"
class="back-btn"
>

رجوع 〉

</a>

</div>

<div class="form-box">

{% with messages = get_flashed_messages() %}

{% for message in messages %}

<p class="flash">
{{ message }}
</p>

{% endfor %}

{% endwith %}

<div class="note">

التحويل الخارجي لن يخصم أي مبلغ من حسابك
حتى يتم ربط البنك فعليًا بمنصة DIGITAL STORE.

</div>

<form
method="post"
action="/external_transfer/digital_store"
>

<input
type="hidden"
name="action"
value="lookup"
>

<input
type="hidden"
name="csrf"
value="{{ csrf_token() }}"
>

<p
style="font-size:13px;color:#666"
>

أدخل رقم الحساب المستلم في منصة ديجيتال ستوري:

</p>

<div class="input-row">

<span
style="font-size:20px;margin-left:8px"
>

🛒

</span>

<input
name="receiver_account"
placeholder="رقم حساب المستلم"
required
>

</div>

<button
type="submit"
class="submit-btn"
>

التحقق من الحساب

</button>

</form>

</div>

</body>
</html>
"""


RECEIPT_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
إيصال التحويل
</title>

<style>

body {
    margin:0;
    background:linear-gradient(135deg,#00e676,#00b0ff);
    font-family:Arial;
    color:#111;
    display:flex;
    flex-direction:column;
    align-items:center;
    min-height:100vh;
    padding-bottom:20px;
}

.check-circle {
    width:75px;
    height:75px;
    background:white;
    border-radius:50%;
    display:flex;
    align-items:center;
    justify-content:center;
    margin:20px auto 10px;
}

.check-circle span {
    color:#00c853;
    font-size:40px;
    font-weight:bold;
}

h3 {
    text-align:center;
    margin:5px 0 20px;
    font-size:20px;
    color:white;
}

.receipt-table {
    width:92%;
    max-width:450px;
    background:rgba(255,255,255,.9);
    border-radius:12px;
    padding:15px;
    margin-bottom:20px;
}

.receipt-row {
    display:flex;
    justify-content:space-between;
    gap:15px;
    padding:11px 8px;
    border-bottom:1px solid rgba(0,0,0,.1);
    font-size:14px;
}

.receipt-row:last-child {
    border-bottom:0;
}

.btn-ok {
    background:#0056b3;
    color:white;
    padding:12px 40px;
    border-radius:6px;
    font-weight:bold;
    text-decoration:none;
}

</style>

</head>

<body>

<div class="check-circle">
<span>✓</span>
</div>

<h3>
إيصال التحويل الناجح
</h3>

<div class="receipt-table">

<div class="receipt-row">

<span>
رقم العملية
</span>

<strong>
{{ transaction["reference"] }}
</strong>

</div>

<div class="receipt-row">

<span>
نوع المعاملة
</span>

<strong>

{{
    "تحويل خارجي"
    if transaction["type"] == "EXTERNAL_TRANSFER"
    else ("تغذية حساب" if transaction["type"] == "ACCOUNT_FUNDING" else "تحويل داخلي")
}}

</strong>

</div>

<div class="receipt-row">

<span>
التاريخ والزمن
</span>

<span>
{{ transaction["created_at"][:19].replace('T',' ') }}
</span>

</div>

<div class="receipt-row">

<span>
من حساب
</span>

<span>
{{ transaction["sender_account"] }}
</span>

</div>

<div class="receipt-row">

<span>
إلى حساب
</span>

<span>
{{ transaction["receiver_account"] }}
</span>

</div>

<div class="receipt-row">

<span>
اسم المستلم
</span>

<span>

{{
    receiver_user["full_name"]
    if receiver_user
    else "N/A"
}}

</span>

</div>

<div class="receipt-row">

<span>
رقم الموبايل
</span>

<span>

{{
    transaction["phone"]
    if transaction["phone"]
    else "N/A"
}}

</span>

</div>

<div class="receipt-row">

<span>
التعليق
</span>

<span>

{{
    transaction["comment"]
    if transaction["comment"]
    else "N/A"
}}

</span>

</div>

<div class="receipt-row">

<span>
المبلغ المنقول
</span>

<strong
style="color:#00a65a"
>

{{ money(transaction["amount"]) }} SDG

</strong>

</div>

</div>

<a
href="/account"
class="btn-ok"
>

موافق

</a>

</body>
</html>
"""


HISTORY_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
سجل المعاملات
</title>

<style>

body {
    background:#f0f2f5;
    font-family:Arial;
}

.container {
    max-width:500px;
    margin:auto;
    padding:20px;
}

.item {
    background:white;
    padding:15px;
    margin:10px 0;
    border-radius:8px;
    border:1px solid #ddd;
}

a {
    color:#a78338;
    text-decoration:none;
    font-weight:bold;
    display:block;
    text-align:center;
    margin-top:20px;
}

</style>

</head>

<body>

<div class="container">

<h2>
سجل المعاملات السابقة
</h2>

{% for transaction in transactions %}

<div class="item">

<strong>
رقم العملية:
{{ transaction["reference"] }}
</strong>

<p>
المبلغ:

<span
style="color:#00a65a;font-weight:bold"
>

{{ money(transaction["amount"]) }} SDG

</span>

</p>

<p
style="font-size:13px;color:#666"
>

{{ transaction["sender_account"] }}
←
{{ transaction["receiver_account"] }}

</p>

<p style="font-size:13px">

الحالة:

<strong>
{{ transaction["status"] }}
</strong>

</p>

<small
style="color:#999"
>

{{ transaction["created_at"][:19] }}

</small>

</div>

{% else %}

<p>
لا توجد معاملات سابقة.
</p>

{% endfor %}

<a href="/account">
العودة للرئيسية
</a>

</div>

</body>
</html>
"""


NOTIFICATIONS_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
الإشعارات
</title>

<style>

body {
    background:#f0f2f5;
    font-family:Arial;
}

.container {
    max-width:500px;
    margin:auto;
    padding:20px;
}

.item {
    background:white;
    padding:15px;
    margin:10px 0;
    border-radius:8px;
    border:1px solid #ddd;
}

a {
    color:#a78338;
    text-decoration:none;
    font-weight:bold;
    display:block;
    text-align:center;
    margin-top:20px;
}

</style>

</head>

<body>

<div class="container">

<h2>
الإشعارات
</h2>

{% for notification in notifications %}

<div class="item">

<strong>
{{ notification["title"] }}
</strong>

<p>
{{ notification["message"] }}
</p>

{% if notification["reference"] %}

<p
style="font-size:12px;color:#666"
>

رقم العملية:
{{ notification["reference"] }}

</p>

{% endif %}

<small
style="color:#999"
>

{{ notification["created_at"][:19] }}

</small>

</div>

{% else %}

<p>
لا توجد إشعارات.
</p>

{% endfor %}

<a href="/account">
العودة للرئيسية
</a>

</div>

</body>
</html>
"""


GENERIC_SECTION_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">

<head>

<meta charset="utf-8">

<meta
name="viewport"
content="width=device-width,initial-scale=1"
>

<title>
{{ title }} - برو ماستر
</title>

<style>

body {
    margin:0;
    background:#f0f2f5;
    font-family:Arial;
}

.top-header {
    background:linear-gradient(135deg,#007bff,#0056b3);
    padding:12px 15px;
    display:flex;
    justify-content:space-between;
    align-items:center;
    color:white;
}

.top-header h2 {
    margin:0;
    font-size:18px;
}

.back-btn {
    background:white;
    color:#a78338;
    padding:5px 12px;
    border-radius:4px;
    text-decoration:none;
    font-weight:bold;
    font-size:12px;
}

.content {
    max-width:450px;
    margin:30px auto;
    background:white;
    padding:30px;
    border-radius:8px;
    text-align:center;
    border:1px solid #ddd;
}

</style>

</head>

<body>

<div class="top-header">

<h2>
{{ title }}
</h2>

<a
href="/account"
class="back-btn"
>

رجوع 〉

</a>

</div>

<div class="content">

<h3>
قسم {{ title }}
</h3>

<p
style="color:#666"
>

هذه الصفحة مخصصة لخدمات {{ title }}
عبر برو ماستر.

</p>

<a
href="/account"
style="color:#a78338;text-decoration:none;font-weight:bold"
>

العودة للرئيسية

</a>

</div>

</body>
</html>
"""


# ============================================================
# STARTUP
# ============================================================


from empire_store import register_empire_store

register_empire_store(app)

@app.before_request
def hide_legacy_bank_surface():
    endpoint = request.endpoint or ""
    # Authentication pages and static/PWA installation resources are public.
    public_paths = {
        "/store/manifest.webmanifest",
        "/store/service-worker.js",
        "/store/icon.svg",
        "/store/offline"
    }
    if endpoint in {"login", "register", "logout", "static"}:
        return None
    if request.path.startswith("/static/") or request.path in public_paths:
        return None

    # No application screen, legacy bank page, or store route is accessible
    # until the user has a valid active session.
    if not current_user():
        return redirect(url_for("login"))

    if endpoint in {"account_funding", "founder_panel", "founder_receipt_image"} or endpoint.startswith("empire."):
        return None
    if request.path.startswith("/store/"):
        return None
    return redirect(url_for("empire.home"))

with app.app_context():
    init_db()
    database = get_db()
    user_columns = {row["name"] for row in database.execute("PRAGMA table_info(users)").fetchall()}
    if "email" not in user_columns:
        database.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
    if "phone" not in user_columns:
        database.execute("ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
    database.commit()

    


if __name__ == "__main__":

    from waitress import serve

    serve(
        app,
        host="0.0.0.0",
        port=int(
            os.getenv(
                "PORT",
                "5000",
            )
        ),
    )
