#!/usr/bin/env python3

"""
Project: Single-file RESTful API using Flask-RESTX that allows users
to interact with Sydney's bus network data

Scope (Sydney Metro operators list kept for context; data endpoints TBD):
https://developer.transport.nsw.gov.au/sites/default/files/2024-10/TfNSW_Realtime_Bus_Technical_Doc_v4.4.pdf

Usage:
    pip install -r requirements.txt
    python3 z5494973_api.py
    Swagger UI: http://localhost:5000/

Default users (username:password):
    - admin:admin (Admin role)
    - planner:planner (Planner role)
    - commuter:commuter (Commuter role)
"""

# ==============================================================================
# Import Library
# ==============================================================================
import io
import os
import sqlite3
import hashlib
import requests
import zipfile
import datetime
from functools import wraps
import pandas as pd
import json
import csv

from collections import defaultdict
from matplotlib.lines import Line2D

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from flask import Flask, request, g, make_response, Response
from flask_restx import Api, Resource, fields, inputs, reqparse
from flask_cors import CORS
from dotenv import load_dotenv
import jwt
from rapidfuzz import process, fuzz, utils

# ==============================================================================
# Constants
# ==============================================================================
DATABASE = "z5494973.sqlite"
SECRET_KEY = "COMP9321-ASS2-2025-T3"
TOKEN_EXPIRY_SECONDS = 3600  # 1 hour
PAGINATION_LIMIT = 100
SEARCH_LIMIT = 50
MAX_ROUTE_FAVOURITES = 2

# load api key created from  https://opendata.transport.nsw.gov.au/developers/api-basics
load_dotenv("transport_api_key.env")
TRANSPORT_API_KEY = os.getenv("TRANSPORT_API_KEY")

BASE_URL = "https://api.transport.nsw.gov.au/v1/gtfs/schedule/buses/"
BUS_ENDPOINTS: frozenset[str] = frozenset({
    "GSBC001", "GSBC002", "GSBC003", "GSBC004", "SBSC006",
    "GSBC007", "GSBC008", "GSBC009", "GSBC010", "GSBC014",
})

# ==============================================================================
# App & Swagger
# ==============================================================================
app = Flask(__name__) # Initialize Flask and Flask-RESTX
app.config['SECRET_KEY'] = SECRET_KEY
app.config['RESTX_MASK_SWAGGER'] = False
app.config['RESTX_MASK'] = False
CORS(app) # Enable CORS

# Configure Swagger with API Key (JWT Token in header)
authorizations = {
    'AUTH-TOKEN': {
        'type': 'apiKey',
        'in': 'header',
        'name': 'AUTH-TOKEN',
        'description': "Enter your JWT token (obtain from /auth/login endpoint)"
    }
}

api = Api(
    app,
    title="NSW Sydney Bus GTFS API",
    version="1.0",
    description="RESTful API for managing Sydney bus network data. First login at /auth/login to get a token.",
    doc='/',
    authorizations=authorizations,
    security='AUTH-TOKEN',
)

# Namespace: Swagger URL prefix
auth_ns = api.namespace("auth", description="Authentication operations (All Users)")
admin_ns = api.namespace("admin", description="Admin user management (Admin Only)")
gtfs_ns = api.namespace("gtfs", description="GTFS data import operations (Admin, Planner)")
routes_ns = api.namespace('routes', description='Route operations (All Authenticated Users)')
trips_ns = api.namespace('trips', description='Trip operations (All Authenticated Users)')
stops_ns = api.namespace('stops', description='Stop operations (All Authenticated Users)')
favourites_ns = api.namespace("favourites",description="User's Favorite routes management (All Authenticated Users)")

# ==============================================================================
# Initiliase Database
# ==============================================================================
def hash_password(password: str) -> str:
    """Hash password using SHA256"""
    return hashlib.sha256(password.encode()).hexdigest()

def get_database_path():
    """Get current database path (can be overridden for testing)"""
    return getattr(app, 'database_path', DATABASE)

def get_db():
    """Per-request SQLite connection stored on Flask's `g`."""
    if "db" not in g:
        g.db = sqlite3.connect(get_database_path())
        g.db.row_factory = sqlite3.Row # return dict-like rows
        g.db.execute("PRAGMA foreign_keys = ON") # Enforce foreign keys
    return g.db

@app.teardown_appcontext
def close_db(exc):
    db = g.pop('db', None)
    if db:
        db.close()

def init_db(db_path=None):
    """Initialize database with optional path override for testing"""
    if db_path is None:
        db_path = get_database_path()
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    cursor = conn.cursor()

    # agency.txt: Defines one or more transit agencies (Operators) that provide the data in this feed.
    cursor.execute('''CREATE TABLE IF NOT EXISTS agency (
        agency_id           INTEGER PRIMARY KEY, -- 2501
        agency_name         TEXT NOT NULL,       -- Busways R1
        agency_url          TEXT NOT NULL,       -- http://transportnsw.info
        agency_timezone     TEXT NOT NULL,       -- Australia/Sydney
        agency_lang         TEXT NOT NULL,       -- EN
        agency_phone        TEXT                 -- "" allowed
    )''')

    # routes.txt: Transit routes.
    # A route is a group of trips that are displayed to riders as a single service.
    cursor.execute('''CREATE TABLE IF NOT EXISTS routes (
        route_id            TEXT    PRIMARY KEY, -- 2501_4000
        agency_id           INTEGER NOT NULL,    -- 2501
        route_short_name    TEXT    NOT NULL,    -- 4000
        route_long_name     TEXT    NOT NULL,    -- Cherrywood Village to Afford Minchinbury
        route_desc          TEXT    NOT NULL,    -- School Buses
        route_type          INTEGER NOT NULL,    -- 712
        route_color         TEXT    NOT NULL,    -- 00B5EF
        route_text_color    TEXT    NOT NULL,    -- FFFFFF
        FOREIGN KEY (agency_id) REFERENCES agency(agency_id)
    )''')

    # calendar.txt: Dates for service IDs using a weekly schedule.
    # Specify when service starts and ends, as well as days of the week where service is available.
    # sqlite don't have built in BOOLEAN
    cursor.execute('''CREATE TABLE IF NOT EXISTS calendar (
        service_id  INTEGER PRIMARY KEY,                         -- 23
        monday      INTEGER NOT NULL CHECK (monday IN (0,1)),    -- 0
        tuesday     INTEGER NOT NULL CHECK (tuesday IN (0,1)),   -- 1
        wednesday   INTEGER NOT NULL CHECK (wednesday IN (0,1)), -- 1
        thursday    INTEGER NOT NULL CHECK (thursday IN (0,1)),  -- 0
        friday      INTEGER NOT NULL CHECK (friday IN (0,1)),    -- 0
        saturday    INTEGER NOT NULL CHECK (saturday IN (0,1)),  -- 1
        sunday      INTEGER NOT NULL CHECK (sunday IN (0,1)),    -- 1
        start_date  INTEGER NOT NULL,                            -- 20251223
        end_date    INTEGER NOT NULL                             -- 20260123
    )''')

    # calendar_dates.txt: Defines exceptions for the service IDs defined in the calendar.txt file.
    cursor.execute('''CREATE TABLE IF NOT EXISTS calendar_dates (
        service_id      INTEGER NOT NULL,           -- 19
        date            INTEGER NOT NULL,           -- 20260126
        exception_type  INTEGER NOT NULL CHECK (exception_type IN (1,2)), -- 2
        PRIMARY KEY (service_id, date),
        FOREIGN KEY (service_id) REFERENCES calendar(service_id)
    )''')

    # shapes.txt: Rules for drawing lines on a map to represent a transit organization's routes.
    cursor.execute('''CREATE TABLE IF NOT EXISTS shapes (
        shape_id                INTEGER NOT NULL,   -- 219775
        shape_pt_lat            REAL NOT NULL,      -- -33.883117
        shape_pt_lon            REAL NOT NULL,      -- 150.607834
        shape_pt_sequence       INTEGER NOT NULL,   -- 304
        shape_dist_traveled     REAL NOT NULL,      -- 32393
        PRIMARY KEY (shape_id, shape_pt_sequence)
    )''')

    # notes.txt: Contains a list of notes referenced from trips.txt and stop_times.txt.
    cursor.execute('''CREATE TABLE IF NOT EXISTS notes (
        note_id     INTEGER PRIMARY KEY, -- 33
        note_text   TEXT NOT NULL        -- Bus operates via Windsor Rd direct
    )''')

    # trips.txt: Trips for each route.
    # A trip is a sequence of two or more stops that occurs at specific time.
    cursor.execute('''CREATE TABLE IF NOT EXISTS trips (
        route_id                TEXT NOT NULL,       -- 2501_721
        service_id              INTEGER NOT NULL,    -- 4
        trip_id                 INTEGER PRIMARY KEY, -- 2024061
        shape_id                INTEGER NOT NULL,    -- 39222
        trip_headsign           TEXT NOT NULL,       -- Blacktown via Blacktown Hospital
        direction_id            INTEGER NOT NULL CHECK (direction_id IN (0,1)),            -- 1
        block_id                TEXT,                                                      -- NaN
        wheelchair_accessible   INTEGER NOT NULL CHECK (wheelchair_accessible IN (0,1,2)), -- 1
        trip_note               TEXT,               -- NaN
        route_direction         TEXT NOT NULL,      -- Blacktown to Blacktown Hospital (Loop Service)
        FOREIGN KEY (route_id) REFERENCES routes(route_id),
        FOREIGN KEY (service_id) REFERENCES calendar(service_id)
    )''')


    # stops.txt: Individual locations where vehicles pick up or drop off passengers.
    cursor.execute('''CREATE TABLE IF NOT EXISTS stops (
        stop_id                 INTEGER PRIMARY KEY, -- 214718
        stop_name               TEXT,                -- Vardys Rd at Sunnyholt Rd
        stop_lat                REAL NOT NULL,       -- -33.747514
        stop_lon                REAL NOT NULL,       -- 150.917196
        location_type           TEXT,                -- NaN
        parent_station          TEXT,                -- NaN
        wheelchair_boarding     INTEGER NOT NULL CHECK (wheelchair_boarding IN (0,1)), -- 1
        platform_code           TEXT                 -- NaN
    )''')

    # stop_times.txt: Times that a vehicle arrives at and departs from individual stops for each trip.
    cursor.execute('''CREATE TABLE IF NOT EXISTS stop_times (
        trip_id                 INTEGER NOT NULL,   -- 2024057
        arrival_time            TEXT NOT NULL,      -- 20:30:00
        departure_time          TEXT NOT NULL,      -- 20:30:00
        stop_id                 INTEGER NOT NULL,   -- 2770263
        stop_sequence           INTEGER NOT NULL,   -- 5
        stop_headsign           TEXT,               -- Nan
        pickup_type             INTEGER NOT NULL,   -- 0
        drop_off_type           INTEGER NOT NULL,   -- 0
        shape_dist_traveled     INTEGER NOT NULL,   -- 2500
        timepoint               INTEGER NOT NULL CHECK (timepoint IN (0,1)), -- 1
        stop_note               TEXT,               -- NaN
        PRIMARY KEY (trip_id, stop_sequence),
        FOREIGN KEY (trip_id) REFERENCES trips(trip_id),
        FOREIGN KEY (stop_id) REFERENCES stops(stop_id)
    )''')

    # Store import metadata
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS import_metadata (
            dataset_id          TEXT PRIMARY KEY,
            imported_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            stats_json          TEXT NOT NULL -- json.dumps(stats)
        )
    ''')

    # Create users table if it doesn't exist
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            username    TEXT PRIMARY KEY,
            password    TEXT NOT NULL,
            role        TEXT NOT NULL CHECK (role IN ('Admin','Planner','Commuter')),
            enabled     INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1))
        )
        """
    )
    # Insert three users if no users exist on the table (idempotent)
    count = cursor.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count == 0:
        default_users = [
            ("admin", "admin", "Admin"),
            ("planner", "planner", "Planner"),
            ("commuter", "commuter", "Commuter"),
        ]
        for username, password, role in default_users:
            cursor.execute(
                "INSERT INTO users (username, password, role, enabled) "
                "VALUES (?, ?, ?, 1)",
                (username, hash_password(password), role),
            )

    cursor.execute('''CREATE TABLE IF NOT EXISTS user_favourites (
        username            TEXT NOT NULL,
        route_id            TEXT NOT NULL,
        route_short_name    TEXT NOT NULL,
        route_long_name     TEXT NOT NULL,
        route_desc          TEXT,
        dataset_id          TEXT NOT NULL,
        added_at            TEXT NOT NULL,
        PRIMARY KEY (username, route_id),
        FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        -- not necessary to include dataset_id as PK, as route_id is unique
        -- NO foreign key to routes (since routes might be deleted)
    )''')

    conn.commit()
    cursor.close()
    conn.close()

# ==============================================================================
# JWT Authentication Helper Class
# ==============================================================================
class AuthenticationToken:
    """From Lab 7: JWT token generation and validation"""
    def __init__(self, secret_key, expires_in):
        self.secret_key = secret_key
        self.expires_in = expires_in

    def generate_token(self, username, role):
        """Generate JWT token with username and role"""
        payload = {
            'username': username,
            'role': role,
            'exp': datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=self.expires_in)
        }
        return jwt.encode(payload, self.secret_key, algorithm='HS256')

    def validate_token(self, token):
        """Validate JWT token and return payload (username, role)"""
        try:
            payload = jwt.decode(token, self.secret_key, algorithms=['HS256'])
            return payload
        except jwt.ExpiredSignatureError:
            return None  # Token expired
        except jwt.InvalidTokenError:
            return None  # Invalid token

# Initialize authentication helper
auth_helper = AuthenticationToken(SECRET_KEY, TOKEN_EXPIRY_SECONDS)

# ==============================================================================
# Security Helpers
# ==============================================================================
def verify_user_credentials(username: str, password: str):
    """Return user dict if credentials are valid and enabled, else None."""
    conn = get_db()
    row = conn.execute(
        "SELECT username, role, enabled FROM users WHERE LOWER(username)=? AND password=?",
        (username.lower(), hash_password(password))
    ).fetchone()
    if row:  # Return user even if disabled
        return dict(row)
    return None

def require_auth(*allowed_roles):
    """ Decorator for JWT token-based authentication with role-based access control """
    def decorator(fn):
        @wraps(fn)
        def decorated_function(*args, **kwargs):
            # Get token from AUTH-TOKEN header
            token = request.headers.get('AUTH-TOKEN')
            if not token:
                api.abort(401, 'Authentication token is missing')

            # Validate token
            payload = auth_helper.validate_token(token)
            if not payload:
                api.abort(401, 'Invalid or expired token')

            # Check if user still exists and is enabled in database
            conn = get_db()
            row = conn.execute(
                "SELECT username, role, enabled FROM users WHERE LOWER(username)=?",
                (payload['username'].lower(),)
            ).fetchone()

            if not row:
                api.abort(401, 'User not found')

            if row['enabled'] == 0:
                api.abort(403, 'User account is deactivated')

            # Check role-based access
            if allowed_roles and payload['role'] not in allowed_roles:
                api.abort(403, f'Insufficient permissions. Required roles: {", ".join(allowed_roles)}')

            # Sets g.current_user in Flask's g context
            g.current_user = {
                'username': payload['username'],
                'role': payload['role']
            }

            # Call the actual endpoint function
            return fn(*args, **kwargs)

        return decorated_function
    return decorator

# ==============================================================================
# Authentication Endpoints
# ==============================================================================
# Models for Swagger documentation
credential_model = api.model('Credentials', {
    'username': fields.String(required=True, description='Username', example='admin'),
    'password': fields.String(required=True, description='Password', example='admin')
})

token_response_model = api.model('TokenResponse', {
    'token': fields.String(description='JWT authentication token (valid for 1 hour)'),
    'username': fields.String(description='Username'),
    'role': fields.String(description='User role (Admin/Planner/Commuter)')
})

error_model = api.model("Error", {
    "message": fields.String(required=True, description="Error message")
})

@auth_ns.route('/login')
class Token(Resource):
    """Authentication endpoint - Login to receive JWT token"""

    @api.doc(description="Login with username and password to receive a JWT token. "
            "Use this token in the 'AUTH-TOKEN' header for all protected endpoints.")
    @api.expect(credential_model, validate=True)
    @api.response(200, 'Login successful', token_response_model)
    @api.response(401, 'Invalid credentials', error_model)
    @api.response(403, 'Account deactivated', error_model)
    def post(self):
        """ Login endpoint - Returns JWT token for authentication """
        data = request.json
        username = data.get('username', '').strip().lower()
        password = data.get('password', '')

        if not username or not password:
            api.abort(400, 'Username and password are required')

        # Verify credentials, verify password only once during login
        user = verify_user_credentials(username, password)

        if not user:
            api.abort(401, 'Invalid username or password')

        if user['enabled'] == 0:
            api.abort(403, 'Account is deactivated')

        # Generate JWT token
        token = auth_helper.generate_token(user['username'], user['role'])

        return {
            'token': token,
            'username': user['username'],
            'role': user['role']
        }, 200

# ==============================================================================
# Requirement Set 1: Admin - User Management
# ==============================================================================
# Schema for input when adding a user.
# Only planner/commuter can be created (admin exists already)
user_in = api.model( "UserIn", {
    "username": fields.String(required=True, description="New user's username"),
    "password": fields.String(required=True, description="New user's password"),
    "role": fields.String(
        required=True,  # check enum=["Planner", "Commuter"] in 'post' method instead
        description="Role to assign (Admin is reserved; only Admin can create users)"
    ),
    "enabled": fields.Boolean(
        required=False,
        description="Initial enabled flag (default: true)"),
})

# Schema for output when listing users.
user_out = api.model("UserOut", {
    "username": fields.String(description="Username"),
    "role": fields.String(enum = ["Admin", "Planner", "Commuter"], description="User role"),
    "enabled": fields.Boolean(description="Whether the user is enabled"),
})

message_model = api.model( "Message",
    {"message": fields.String(required=True, description="Output message")})

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
# Requirement Set 1 API Endpoints
# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@admin_ns.route('/users')
class UserList(Resource):
    """
    * Admin-only operations:
    *   GET  /admin/users  - List all users
    *   POST /admin/users  - Create Planner/Commuter user
    """
    @api.doc(
        id="list_users",
        summary="List all users",
        description="Retrieve a list of all users in the system (Admin only)",
        security='AUTH-TOKEN',
    )
    @api.marshal_with(user_out, as_list=True, code=200, description="OK", mask=False)  # shapes/documents outputs
    @api.response(401, "Unauthorized - missing or invalid token", model=error_model)
    @api.response(403, "Forbidden - admin only", model=error_model)
    @require_auth("Admin")
    def get(self):
        """Get all users"""
        conn = get_db()
        rows = conn.execute(
            "SELECT username, role, enabled FROM users ORDER BY username"
        ).fetchall()
        return [dict(r) for r in rows], 200

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    @api.doc(
        id="create_user",
        summary="Create new user",
        description="Create a new Planner or Commuter user (Admin only)",
        security='AUTH-TOKEN',
    )
    @api.expect(user_in, validate=True) # validates inputs
    @api.response(201, "User created successfully", model=user_out)
    @api.response(400, "Validation error or duplicate user", model = error_model)
    @api.response(401, "Unauthorized - missing or invalid token", model=error_model)
    @api.response(403, "Forbidden - admin only", model=error_model)
    @api.response(409, "Username already exists", model=error_model)
    @require_auth("Admin")
    def post(self):
        """Create a new Planner/Commuter user"""
        body = request.json or {}
        role = body.get("role", "").strip().title()

        if role not in ("Planner", "Commuter"):
            api.abort(400, "Only Planner/Commuter can be created here.")

        username = (body.get("username") or "").strip().lower()
        password = (body.get("password") or "")

        if not username or not password:
            api.abort(400, "Username and password are required.")

        enabled = 1 if body.get("enabled", True) else 0
        conn = get_db()

        try:
            conn.execute(
                "INSERT INTO users (username, password, role, enabled) VALUES (?,?,?,?)",
                (username, hash_password(password), role, enabled),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            api.abort(409, "User already exists.")
        return {
            "username": username,
            "role": role,
            "enabled": bool(enabled)
        }, 201

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@admin_ns.route('/users/<string:username>')
@api.param("username", "Target username (case insensitive)")
class UserItem(Resource):
    """
    * Admin-only operations:
    *   GET    /admin/users/{username}  - Get user details
    *   DELETE /admin/users/{username}  - Delete user (Admin user is protected)
    """
    @api.doc(
        id="get_user",
        summary="Get user details",
        description="Get details for a specific user (Admin only)",
        security='AUTH-TOKEN',
    )
    @api.marshal_with(user_out, code=200, description="OK", mask=False)
    @api.response(401, "Unauthorized - missing or invalid token", model=error_model)
    @api.response(403, "Forbidden - admin only", model=error_model)
    @api.response(404, "User not found", model = error_model)
    @require_auth("Admin")
    def get(self, username):
        """Get user details by username"""
        username_clean = username.lower().strip()
        conn = get_db()
        row = conn.execute(
            'SELECT username, role, enabled FROM users WHERE LOWER(username) = ?',
            (username_clean,)
        ).fetchone()
        if not row:
            api.abort(404, "User not found")
        return dict(row), 200
    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    @api.doc(
        id="delete_user",
        summary="Delete user",
        description="Delete a Planner/Commuter user. Admin user cannot be deleted. (Admin only)",
        security='AUTH-TOKEN',
    )
    @api.response(204, "User deleted successfully")
    @api.response(400, "Cannot remove admin user", model=error_model)
    @api.response(401, "Unauthorized - missing or invalid token", model=error_model)
    @api.response(403, "Forbidden - admin only", model=error_model)
    @api.response(404, "User not found", model=error_model)
    @require_auth("Admin")
    def delete(self, username):
        """Delete a user (cannot delete admin)"""
        username_clean = username.lower().strip()

        # Check if trying to delete admin (case-insensitive)
        if username_clean == "admin":
            api.abort(400, "Cannot remove admin.")

        conn = get_db()

        # Delete using the cleaned username
        result = conn.execute(
            "DELETE FROM users WHERE LOWER(username) = ?",
            (username_clean,)
        )
        conn.commit()
        if result.rowcount == 0:
            api.abort(404, "User not found")
        return "", 204

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
# Query parser for /enabled toggle
enabled_parser = admin_ns.parser()
enabled_parser.add_argument(
    "enabled",
    type=inputs.boolean,
    required=True,
    default=True,
    help="Set to true to enable, false to disable",
    location="args",
)

@admin_ns.route("/users/<string:username>/enabled")
@api.param("username", "Target username")
class UserEnabled(Resource):
    """
    * Admin-only operations:
    *   PUT    /admin/users/{username}/enabled  - to enable/disable users
    """
    @api.doc(
        id="toggle_user_enabled",
        summary="Enable/disable user",
        description="Toggle a user's enabled status. Admin user cannot be modified. (Admin only)",
        security='AUTH-TOKEN',
    )
    @api.expect(enabled_parser, validate=True)
    @api.response(200, "User status updated", model=user_out)
    @api.response(400, "Cannot modify admin user", model=error_model)
    @api.response(401, "Unauthorized - missing or invalid token", model=error_model)
    @api.response(403, "Forbidden - admin only", model=error_model)
    @api.response(404, "User not found", model=error_model)
    @require_auth("Admin")
    def put(self, username):
        """Enable or disable a user (Admin only, cannot modify admin)"""
        username_clean = username.lower().strip()

        if username_clean == "admin":
            api.abort(400, "Cannot change admin enabled state.")

        args = enabled_parser.parse_args()
        enabled_bool = bool(args.enabled)
        conn = get_db()

        result = conn.execute(
            "UPDATE users SET enabled=? WHERE LOWER(username)=?",
            (1 if enabled_bool else 0, username_clean)
        )
        conn.commit()

        if result.rowcount == 0:
            api.abort(404, "User not found")

        row = conn.execute(
            "SELECT username, role, enabled FROM users WHERE LOWER(username)=?",
            (username_clean,)
        ).fetchone()

        return dict(row), 200

# ==============================================================================
# Requirement Set 2: Importing Bus Agency's Data from the GTFS API
# ==============================================================================
# Schema of response for importing data
import_response_model = api.model('ImportResponse', {
    'message': fields.String(description='Import status message'),
    'dataset_id': fields.String(description='Imported contract code (e.g., GSBC002)'),
    'agency_id': fields.Integer(description='Agency ID from GTFS data (e.g., 2502)'),
    'agency_name': fields.String(description='Agency name'),
    'imported_at': fields.String(description='Import timestamp'),
    'records_imported': fields.Nested(api.model('RecordsImported', {
        'agency': fields.Integer(description='Number of agency records'),
        'routes': fields.Integer(description='Number of routes'),
        'calendar': fields.Integer(description='Number of calendar records'),
        'calendar_dates': fields.Integer(description='Number of calendar dates records'),
        'shapes': fields.Integer(description='Number of shape points'),
        'notes': fields.Integer(description='Number of notes records'),
        'trips': fields.Integer(description='Number of trips'),
        'stops': fields.Integer(description='Number of stops'),
        'stop_times': fields.Integer(description='Number of stop times records'),
    }))
})

def validate_dataset_id(dataset_id: str) -> bool:
    return dataset_id.startswith('GSBC') or dataset_id.startswith('SBSC')

def fetch_gtfs_data(dataset_id: str) -> bytes:
    """Fetch GTFS data from Transport NSW API Returns zip file content as bytes"""
    if not TRANSPORT_API_KEY:
        raise RuntimeError("Missing TRANSPORT_API_KEY (check transport_api_key.env)")
    if dataset_id not in BUS_ENDPOINTS:
        raise ValueError(f"Dataset {dataset_id} not found in available endpoints")

    url = f"{BASE_URL}{dataset_id}"
    headers = {'Authorization': f'apikey {TRANSPORT_API_KEY}'}
    try:
        response = requests.get(url, headers=headers, timeout=60)
        response.raise_for_status()
        return response.content
    except requests.RequestException as e:
        raise RuntimeError(f"Failed to fetch GTFS data: {e}") from e

def clear_existing_data(conn):
    """Clear all GTFS data from database"""
    cursor = conn.cursor()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        # Delete in reverse order of dependencies
        reversed_order = ['stop_times', 'stops', 'trips', 'notes', 'shapes',
                          'calendar_dates', 'calendar', 'routes', 'agency', 'import_metadata']
        for table in reversed_order:
            cursor.execute(f'DELETE FROM {table}')
        conn.commit()
    finally:
        conn.execute("PRAGMA foreign_keys = ON")

def import_gtfs_to_database(zip_content: bytes, dataset_id: str):
    """
    Import GTFS data from zip file into SQLite database
    Returns dict with import statistics
    """
    conn = get_db()
    stats = {}

    # Clear existing data
    clear_existing_data(conn)

    # Insert new data
    gtfs_files = [
        'agency.txt', 'routes.txt', 'calendar.txt', 'calendar_dates.txt',
        'shapes.txt', 'notes.txt', 'trips.txt', 'stops.txt', 'stop_times.txt'
    ]
    try:
        with zipfile.ZipFile(io.BytesIO(zip_content)) as z:
            for filename in gtfs_files:
                if filename in z.namelist():
                    df = pd.read_csv(z.open(filename))
                    table_name = filename.replace('.txt', '')
                    chunksize = 10000 if table_name == 'stop_times' else None
                    df.to_sql(table_name, conn, if_exists='append',
                             index=False, chunksize=chunksize)
                    stats[table_name] = len(df)

        # Store import metadata
        cursor = conn.cursor()
        cursor.execute(
            'INSERT INTO import_metadata (dataset_id, imported_at, stats_json) VALUES (?, ?, ?) ',
            (dataset_id, datetime.datetime.now(datetime.timezone.utc), json.dumps(stats))
        )
        conn.commit()
        return stats

    except Exception as e:
        conn.rollback()
        raise Exception(f"Failed to import GTFS data: {str(e)}")

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@gtfs_ns.route('/datasets/<string:dataset_id>')
@api.param('dataset_id', 'Dataset ID (e.g., GSBC001, SBSC006).')
class ImportGTFSData(Resource):
    """
    * Admin/ Planner import operations:
    *   POST    /gtfs/datasets/{dataset_id}
    """
    @api.doc(
        id='import_gtfs_data',
        summary='Import bus dataset',
        description='Import GTFS data from Transport NSW API. '
                   'Only contract code prefixed with GSBC or SBSC are valid. '
                   'Importing new data will replace existing data. '
                   '(Admin and Planner only)',
        security='AUTH-TOKEN'
    )
    @api.response(200, 'Data imported successfully', import_response_model)
    @api.response(400, 'Invalid dataset id', error_model)
    @api.response(401, 'Unauthorized', error_model)
    @api.response(403, 'Forbidden - Admin/Planner only', error_model)
    @api.response(404, 'Dataset not found', error_model)
    @api.response(500, 'Import failed', error_model)
    @require_auth("Admin", "Planner")
    def post(self, dataset_id):
        """ Import/ update GTFS data for specified dataset"""
        ds = dataset_id.upper().strip()

        # Validate dataset ID format from user
        if not validate_dataset_id(ds):
            api.abort(400, f'Invalid dataset id: {dataset_id}. Must start with GSBC or SBSC')

        # Check if dataset endpoint exists
        if ds not in BUS_ENDPOINTS:
            available = ", ".join(sorted(BUS_ENDPOINTS))
            api.abort(404, f"Contract code {dataset_id} not found. Available: {available}")

        try:
            # Fetch GTFS data from Transport NSW API
            zip_content = fetch_gtfs_data(ds)

            # Import into database
            stats = import_gtfs_to_database(zip_content, ds)

            # Get dataset name from database
            conn = get_db()
            agency_row = conn.execute('SELECT agency_id, agency_name FROM agency LIMIT 1').fetchone()
            return {
                'message': f'Successfully imported data for {ds}',
                'dataset_id': ds,
                'agency_id': agency_row[0] if agency_row else None,
                'agency_name': agency_row[1] if agency_row else 'Unknown',
                'imported_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                'records_imported': stats
            }, 200
        except RuntimeError as e:
            api.abort(503, str(e))
        except ValueError as e:
            api.abort(400, str(e))
        except Exception as e:
            api.abort(500, f'Failed to import data: {str(e)}')

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
# Response Schema
current_dataset_model = api.model('CurrentDataset', {
    'dataset_id':   fields.String(description='Current dataset ID (e.g., GSBC002)'),
    'agency_id':    fields.Integer(description='Agency ID from GTFS data (e.g., 2502)', required=False),
    'agency_name':  fields.String(description='Agency name', required=False),
    'imported_at':  fields.String(description='Last import timestamp (ISO8601)'),
    'record_counts': fields.Raw(
        description='Mapping of table_name → row_count',
        example={
            'agency': 1,
            'routes': 633,
            'calendar': 24,
            'calendar_dates': 152,
            'shapes': 319979,
            'notes': 148,
            'trips': 7342,
            'stops': 4033,
            'stop_times': 303137
        }
    )
})

# Helper function
def get_current_dataset_info():
    """Get information about currently imported dataset"""
    conn = get_db()
    cursor = conn.cursor()

    # Check if metadata table exists
    cursor.execute("""
        SELECT name FROM sqlite_master WHERE type='table' AND name='import_metadata'
    """)
    if not cursor.fetchone():
        return None

    # Get import metadata
    cursor.execute('''
        SELECT dataset_id, imported_at, stats_json
        FROM import_metadata
        LIMIT 1
    ''')
    row = cursor.fetchone()
    if not row:
        return None

    dataset_id, imported_at, stats_json = row
    try:
        record_counts = json.loads(stats_json) if stats_json else {}
    except json.JSONDecodeError:
        record_counts = {}

    # Get agency details
    cursor.execute('SELECT agency_id, agency_name FROM agency ORDER BY agency_id LIMIT 1')
    agency_row = cursor.fetchone()
    if not agency_row:
        agency_id, agency_name = None, None
    else:
        agency_id, agency_name = agency_row
    return {
        'dataset_id': dataset_id,
        'agency_id': agency_id,
        'agency_name': agency_name,
        'imported_at': imported_at,
        'record_counts': record_counts,
    }

@gtfs_ns.route('/datasets')
class CurrentDataset(Resource):
    """
    * Admin/ Planner import operations:
    *   GET    /gtfs/datasets - get currrent dataset and display info
    """
    @api.doc(
        id='get_current_dataset',
        summary='Get current dataset info',
        description='Get information about the currently imported bus dataset. '
           '(All authenticated users)', # 2. description
        security='AUTH-TOKEN'
    )
    @api.response(200, 'Current dataset information', current_dataset_model)
    @api.response(401, 'Unauthorized', error_model)
    @api.response(404, 'No data imported yet', error_model)
    @require_auth("Admin", "Planner", "Commuter")
    def get(self):
        """Get information about currently imported dataset""" # 1.next to get
        info = get_current_dataset_info()

        # if any user tries to access data which has not been already imported
        # the API should return Not Found Error
        if not info:
            return {
                'message': 'No dataset has been imported yet. '
                          'Use POST /gtfs/datasets/{dataset_id} to import data.'
            }, 404
        return info, 200

# ==============================================================================
# Requirement Set 3: Data Access - Pagination Parser
# ==============================================================================
pagination_parser = reqparse.RequestParser()

# which page, input argument
pagination_parser.add_argument('page', type=int, default=1, location='args',
                              help='Page number (>=1)')
# how many per page
pagination_parser.add_argument('limit', type=int, default= PAGINATION_LIMIT / 2, location='args',
                              help=f'Items per page (default: {PAGINATION_LIMIT / 2}, max: {PAGINATION_LIMIT})')

# ==============================================================================
# Routes Endpoints
# ==============================================================================
route_model = api.model('Route', {
    'route_id': fields.String(description='Route ID'),
    'agency_id': fields.Integer(description='Agency ID'),
    'route_short_name': fields.String(description='Route short name'),
    'route_long_name': fields.String(description='Route long name'),
    'route_desc': fields.String(description='Route description'),
    'route_type': fields.Integer(description='Route type'),
    'route_color': fields.String(description='Route color'),
    'route_text_color': fields.String(description='Route text color'),
})

pagination_model = api.model('Pagination', {
    'page': fields.Integer(description='Current page'),
    'limit': fields.Integer(description='Items per page'),
    'total': fields.Integer(description='Total items'),
    'total_pages': fields.Integer(description='Total pages'),
    'has_prev': fields.Boolean(description='Has previous page'),
    'has_next': fields.Boolean(description='Has next page'),
})

routes_response_model = api.model('RoutesResponse', {
    'data': fields.List(fields.Nested(route_model)),
    'pagination': fields.Nested(pagination_model)
})

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@routes_ns.route('')
class RouteList(Resource):
    """
    ^ All authenticated user route operation:
    ^   GET    /routes - list all users for dataset given an agency id
    """
    @api.doc(
        id="list_routes",
        summary="List all routes for a dataset",
        description='Get all routes from the imported dataset. Returns paginated results.',
        security='AUTH-TOKEN'
    )
    @api.expect(pagination_parser)
    @api.response(200, 'Success', routes_response_model)
    @api.response(400, 'Invalid pagination', error_model)
    @api.response(404, 'No dataset imported', error_model)
    @require_auth()
    def get(self):
        """List all routes (paginated)"""
        args = pagination_parser.parse_args()

        # user input validation
        page = args['page']
        if page is None or page < 1:
            api.abort(400, 'page must be >= 1')

        limit = args['limit']
        if limit is None or limit < 1:
            api.abort(400, 'limit must be >= 1')
        if limit > PAGINATION_LIMIT:
            limit = PAGINATION_LIMIT
        offset = (page - 1) * limit # how many rows to skip

        conn = get_db()
        # Check if dataset is imported
        total = conn.execute('SELECT COUNT(*) FROM routes').fetchone()[0]
        if total == 0:
            api.abort(404, 'No dataset imported. Import data first.')

        # Get routes (already ordered from GTFS import)
        routes = conn.execute(
            '''
            SELECT *
            FROM routes
            ORDER BY route_id ASC
            LIMIT ?
            OFFSET ?
            ''', (limit, offset)).fetchall()

        # Calculate pagination metadata
        total_pages = (total + limit - 1) // limit # ceiling division
        return {
            'data': [dict(r) for r in routes],
            'pagination': {
                'page': page,
                'limit': limit,
                'total': total,
                'total_pages': total_pages,
                'has_prev': page > 1,
                'has_next': page < total_pages
            }
        }, 200

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@routes_ns.route("/<string:route_id>")
@api.param('route_id', 'Route ID (e.g.2501_4000)')
class RouteItem(Resource):
    """
    ^ All authenticated user route operation:
    ^   GET    /routes/{route_id} - get a specific route by its id
    """
    @api.doc(
        id="get_single_route",
        summary="Get a single specific route",
        description='Get details for a specific route',
        security='AUTH-TOKEN'
    )
    @api.response(200, 'Success', route_model)
    @api.response(404, 'Route not found', error_model)
    @require_auth()
    def get(self, route_id):
        """Get information about a single specific route by its route_id"""
        conn = get_db()
        route = conn.execute('SELECT * FROM routes WHERE route_id = ?', (route_id,)).fetchone()
        if not route:
            api.abort(404, f'Route {route_id} not found')
        return dict(route), 200

# ==============================================================================
# Trips Endpoints
# ==============================================================================
trip_model = api.model('Trip', {
    'trip_id': fields.Integer(description='Trip ID'),
    'route_id': fields.String(description='Route ID'),
    'service_id': fields.Integer(description='Service ID'),
    'shape_id': fields.Integer(description='Shape ID'),
    'trip_headsign': fields.String(description='Trip headsign'),
    'direction_id': fields.Integer(description='Direction ID'),
    'wheelchair_accessible': fields.Integer(description='Wheelchair accessible'),
    'route_direction': fields.String(description='Route direction'),
})

trips_response_model = api.model('TripsResponse', {
    'data': fields.List(fields.Nested(trip_model)),
    'pagination': fields.Nested(pagination_model)
})
trips_parser = pagination_parser.copy()
trips_parser.add_argument('route_id', type=str, required=True, location='args',
                         help='Filter by route ID (required) e.g.2501_4000')

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@trips_ns.route('')
class TripList(Resource):
    """
    & All authenticated user trip operation:
    &   GET    /trips - List trips for a specific route with pagination
    """
    @api.doc(
        id="list_trips",
        summary="List all trips for a dataset by its route id",
        description='Get all trips for a specific route. Returns paginated results.',
        security='AUTH-TOKEN'
    )
    @api.expect(trips_parser)
    @api.response(200, 'Success', trips_response_model)
    @api.response(400, 'Missing route_id', error_model)
    @api.response(404, 'Route not found', error_model)
    @require_auth()
    def get(self):
        """Get all trips for a specific route by its route ID (paginated)"""
        args = trips_parser.parse_args()
        # page input validation
        page = args['page']
        if page is None or page < 1:
            api.abort(400, 'page must be >= 1')

        # limit input validation
        limit = args['limit']
        if limit is None or limit < 1:
            api.abort(400, 'limit must be >= 1')
        if limit > PAGINATION_LIMIT:
            limit = PAGINATION_LIMIT
        offset = (page - 1) * limit # how many rows to skip

        # route input validation
        route_id = args['route_id']
        conn = get_db()

        # Check if route exists
        route = conn.execute('SELECT route_id FROM routes WHERE route_id = ?',
            (route_id,)
        ).fetchone()
        if not route:
            api.abort(404, f'Route {route_id} not found')

        # Get trips with pagination
        trips = conn.execute(
            '''
            SELECT
                trip_id, route_id, service_id, shape_id,
                trip_headsign, direction_id, wheelchair_accessible, route_direction
            FROM trips WHERE route_id = ?
            ORDER BY trip_id ASC
            LIMIT ?
            OFFSET ?
            ''', (route_id, limit, offset)).fetchall()

        total = conn.execute(
            'SELECT COUNT(*) FROM trips WHERE route_id = ?',
            (route_id,)
        ).fetchone()[0]
        total_pages = (total + limit - 1) // limit
        return {
            'data': [dict(t) for t in trips],
            'pagination': {
                'page': page,
                'limit': limit,
                'total': total,
                'total_pages': total_pages,
                'has_prev': page > 1,
                'has_next': page < total_pages
            }
        }, 200

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@trips_ns.route("/<int:trip_id>")
@api.param('trip_id', 'Trip ID (integer, e.g.2024057)')
class TripItem(Resource):
    """
    & All authenticated user trip operation:
    &   GET    /trips/{trip_id} - get a specific trip by its id
    """
    @api.doc(
        id="get_single_trip",
        summary="Get a single specific trip",
        description='Get details for a specific trip',
        security='AUTH-TOKEN'
    )
    @api.response(200, 'Success', trip_model)
    @api.response(404, 'Trip not found', error_model)
    @require_auth()
    def get(self, trip_id):
        """Get information about a specific trip by its trip_id"""
        conn = get_db()
        trip = conn.execute('SELECT * FROM trips WHERE trip_id = ?',(trip_id,)).fetchone()
        if not trip:
            api.abort(404, f'Trip {trip_id} not found')
        return dict(trip), 200

# ==============================================================================
# Stops Endpoints
# ==============================================================================
stop_model = api.model('Stop', {
    'stop_id': fields.Integer(description='Stop ID'),
    'stop_name': fields.String(description='Stop name'),
    'stop_lat': fields.Float(description='Stop latitude'),
    'stop_lon': fields.Float(description='Stop longitude'),
    'wheelchair_boarding': fields.Integer(description='Wheelchair boarding'),
})

stop_time_model = api.model('StopTime', {
    'trip_id': fields.Integer(description='Trip ID'),
    'stop_id': fields.Integer(description='Stop ID'),
    'stop_sequence': fields.Integer(description='Stop sequence'),
    'stop_name': fields.String(description='Stop name'),
    'stop_lat': fields.Float(description='Stop latitude'),
    'stop_lon': fields.Float(description='Stop longitude'),
    'arrival_time': fields.String(description='Arrival time'),
    'departure_time': fields.String(description='Departure time'),
    'wheelchair_boarding': fields.Integer(description='Wheelchair boarding'),
})

stops_response_model = api.model('StopsResponse', {
    'data': fields.List(fields.Nested(stop_time_model)),
    'pagination': fields.Nested(pagination_model)
})

stops_parser = pagination_parser.copy()
stops_parser.add_argument('trip_id', type=int, required=True, location='args',
                         help='Filter by trip ID (required) e.g.2024057')

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@stops_ns.route('')
class StopList(Resource):
    """
    * All authenticated user stops operation:
    *   GET    /stops - List all stops for a dataset by its trip id
    """
    @api.doc(
        id="list_stops",
        summary="List all stops for a dataset by its trip id",
        description='Get all stops for a specific trip (ordered by sequence). Returns paginated results.',
        security='AUTH-TOKEN'
    )
    @api.expect(stops_parser)
    @api.response(200, 'Success', stops_response_model)
    @api.response(400, 'Missing trip_id', error_model)
    @api.response(404, 'Trip not found', error_model)
    @require_auth()
    def get(self):
        """Get all stops for a specific trip by its trip ID (paginated)"""
        args = stops_parser.parse_args()

        # page input validation
        page = args['page']
        if page is None or page < 1:
            api.abort(400, 'page must be >= 1')

        # limit input validation
        limit = args['limit']
        if limit is None or limit < 1:
            api.abort(400, 'limit must be >= 1')
        if limit > PAGINATION_LIMIT:
            limit = PAGINATION_LIMIT

        # Check if trip exists
        conn = get_db()
        trip_id = args['trip_id']
        trip = conn.execute(
            'SELECT trip_id FROM trips WHERE trip_id = ?',
            (trip_id,)
        ).fetchone()
        if not trip:
            api.abort(404, f'Trip {trip_id} not found')

        # Get stops with pagination (joined with stops table for details)
        offset = (page - 1) * limit # how many rows to skip
        stops = conn.execute('''
            SELECT
                st.trip_id, st.stop_id, st.stop_sequence,
                s.stop_name, s.stop_lat, s.stop_lon,
                st.arrival_time, st.departure_time,
                s.wheelchair_boarding
            FROM stop_times st
            JOIN stops s ON st.stop_id = s.stop_id
            WHERE st.trip_id = ?
            ORDER BY st.stop_sequence
            LIMIT ? OFFSET ?
        ''', (trip_id, limit, offset)).fetchall()

        total = conn.execute(
            'SELECT COUNT(*) FROM stop_times WHERE trip_id = ?', (trip_id,)
        ).fetchone()[0]
        total_pages = (total + limit - 1) // limit
        return {
            'data': [dict(s) for s in stops],
            'pagination': {
                'page': page,
                'limit': limit,
                'total': total,
                'total_pages': total_pages,
                'has_prev': page > 1,
                'has_next': page < total_pages
            }
        }, 200

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@stops_ns.route('/<int:stop_id>')
@api.param('stop_id', 'Stop ID (integer, e.g.214615)')
class StopItem(Resource):
    """
    * All authenticated user stop operation:
    *   GET    /stops/{stop_id} - get a specific stop by its id
    """
    @api.doc(
        id="get_single_stop",
        summary="Get a single specific stop",
        description='Get details for a specific stop',
        security='AUTH-TOKEN'
    )
    @api.response(200, 'Success', stop_model)
    @api.response(404, 'Stop not found', error_model)
    @require_auth()
    def get(self, stop_id):
        """Get information about a single specific stop by its ID"""
        conn = get_db()
        stop = conn.execute('SELECT * FROM stops WHERE stop_id = ?', (stop_id,)).fetchone()
        if not stop:
            api.abort(404, f'Stop {stop_id} not found')
        return dict(stop), 200

# ==============================================================================
# Requirement Set 4: Exploring Stops
# ==============================================================================
# Schema for stop search result with routes and trips
stop_search_result_model = api.model('StopSearchResult', {
    'stop_id': fields.Integer(description='Stop ID'),
    'stop_name': fields.String(description='Stop name'),
    'stop_lat': fields.Float(description='Stop latitude'),
    'stop_lon': fields.Float(description='Stop longitude'),
    'wheelchair_boarding': fields.Integer(description='Wheelchair boarding'),
    'match_score': fields.Float(description='Fuzzy match score (0-100)'),
    'routes': fields.List(fields.Nested(api.model('RouteInfo', {
        'route_id': fields.String(description='Route ID'),
        'route_long_name': fields.String(description='Route long name'),
        'route_desc': fields.String(description='Route description'),
    }))),
    'trips': fields.List(fields.Nested(api.model('TripInfo', {
        'trip_id': fields.Integer(description='Trip ID'),
        'trip_headsign': fields.String(description='Trip headsign'),
        'direction_id': fields.Integer(description='Direction ID'),
        'wheelchair_accessible': fields.Integer(description='Wheelchair accessible'),
        'route_id': fields.String(description='Route ID'),
        'route_direction': fields.String(description='Route direction'),
    })))
})

stop_search_response_model = api.model('StopSearchResponse', {
    'query': fields.String(description='Search query'),
    'results_found': fields.Integer(description='Number of results'),
    'stops': fields.List(fields.Nested(stop_search_result_model))
})

# Parser for search
search_parser = reqparse.RequestParser()
search_parser.add_argument('query', type=str, required=True, location='args',
                          help="Search query for stop name (required) (e.g. 'Waterside', 'Quay', 'circula')")
search_parser.add_argument('limit', type=int, default=10, location='args',
                          help=f'Maximum number of results (default: 10, max: {SEARCH_LIMIT})')
search_parser.add_argument('threshold', type=int, default=75, location='args',
                          help='Minimum match score 0-100 (default: 75)')
search_parser.add_argument("trips_limit", type=int, default=10, location="args",
                          help=f"Max trips returned per stop, (default: 10, max: {SEARCH_LIMIT})")

@stops_ns.route('/search')
class StopSearch(Resource):
    """
    * All authenticated user stop operation:
    *   GET    /stops/search - search a stop by name (paginated)
    """
    @api.doc(
        id="search_stops",
        summary="Search stops by name",
        description="Search stops by name (e.g. 'Circular Quay') to get any routes and trips associated with the stop."
        "The search handles base text matching including: ignoring case ('circular quay'), "
        "and accepting partial matches (e.g., 'Quay', 'circula')."
        "The results may return zero or more stops matching the query."
        "(All authenticated users)",
        security='AUTH-TOKEN'
    )
    @api.expect(search_parser)
    @api.response(200, 'Success', stop_search_response_model)
    @api.response(400, 'Invalid/ Missing query parameter', error_model)
    @api.response(404, 'No dataset imported', error_model)
    @require_auth()
    def get(self):
        """Get all stops for a specific trip by its trip ID (paginated)"""
        args = search_parser.parse_args()

        # validation query
        query = args['query'].strip()
        if not query: api.abort(400, 'Query parameter cannot be empty')

        # treshold validation
        threshold = args['threshold']
        if threshold is None or threshold < 0 or threshold > 100:
            api.abort(400, 'threshold must be (0-100)')

        # limit input validation
        limit = args['limit']
        if limit is None or limit < 1:
            api.abort(400, 'limit must be >= 1')
        if limit > SEARCH_LIMIT:
            limit = SEARCH_LIMIT

        trips_limit = args['trips_limit']
        if trips_limit is None or trips_limit < 1:
            api.abort(400, 'trips_limit must be >= 1')
        if trips_limit > SEARCH_LIMIT:
            trips_limit = SEARCH_LIMIT

        conn = get_db()
        # Check if dataset is imported
        stop_count = conn.execute('SELECT COUNT(*) FROM stops').fetchone()[0]
        if stop_count == 0:
            api.abort(404, 'No dataset imported. Import data first.')

        # Get all stops with their names
        stops = conn.execute('''
            SELECT stop_id, stop_name, stop_lat, stop_lon, wheelchair_boarding
            FROM stops
            WHERE stop_name IS NOT NULL
        ''').fetchall()

        # Convert to list of dicts for easier processing
        """
        {'stop_id': 2770615, 'stop_name': 'Fleurs St before Great Western Hwy',
        'stop_lat': -33.787065, 'stop_lon': 150.844405, 'wheelchair_boarding': 0}
        """
        stops_list = [dict(stop) for stop in stops]

        # Create a mapping of stop_name to stop data
        """
        'Fleurs St before Great Western Hwy': {'stop_id': 2770615, 'stop_name':
        'Fleurs St before Great Western Hwy', 'stop_lat': -33.787065,
        'stop_lon': 150.844405, 'wheelchair_boarding': 0}
        """
        stop_names = {stop['stop_name']: stop for stop in stops_list}


        # Use RapidFuzz to find matches, process.extract returns list of (match_text, score, index)
        """ matches for 'Waterside' treshold 80
        [('Castlereagh Rd after Waterside Bvd', 100.0, 2396),
        ('Waterside Bvd after Jabiru Way', 100.0, 2403),
        ('Waterside Blvd before Jabiru Way', 100.0, 2413)]
        """
        matches = process.extract(
            query,
            stop_names.keys(),
            scorer=fuzz.partial_ratio, # Allows partial matches or fuzz.WRatio (more strict)
            processor=utils.default_process,
            limit=limit,
            score_cutoff=threshold  # Only return matches above threshold
        )

        results = []
        for match_name, score, _ in matches:
            stop = stop_names[match_name]

            # Get routes for this stop (via stop_times -> trips -> routes)
            routes = conn.execute('''
                SELECT DISTINCT
                    r.route_id, r.route_long_name, r.route_desc
                FROM routes r
                JOIN trips t ON r.route_id = t.route_id
                JOIN stop_times st ON t.trip_id = st.trip_id
                WHERE st.stop_id = ?
                ORDER BY r.route_id
            ''', (stop['stop_id'],)).fetchall()

            # Get trips for this stop
            trips = conn.execute('''
                SELECT DISTINCT
                    t.trip_id, t.trip_headsign, t.direction_id,
                    t.wheelchair_accessible, t.route_id, t.route_direction
                FROM trips t
                JOIN stop_times st ON t.trip_id = st.trip_id
                WHERE st.stop_id = ?
                ORDER BY t.trip_id
                LIMIT ?
            ''', (stop['stop_id'], trips_limit, )).fetchall()

            results.append({
                'stop_id': stop['stop_id'],
                'stop_name': stop['stop_name'],
                'stop_lat': stop['stop_lat'],
                'stop_lon': stop['stop_lon'],
                'wheelchair_boarding': stop['wheelchair_boarding'],
                'match_score': round(score, 2),
                'routes': [dict(r) for r in routes],
                'trips': [dict(t) for t in trips]
            })

        return {
            'query': query,
            'results_found': len(results),
            'stops': results
        }, 200

# ==============================================================================
# Requirement Set 5: Favourite Routes
# ==============================================================================
# GET Schema out
favourite_model = api.model('Favourite', {
    'route_id': fields.String(description='Route ID'),
    'route_short_name': fields.String(description='Route short name'),
    'route_long_name': fields.String(description='Route long name'),
    'route_desc': fields.String(description='Route description'),
    'dataset_id': fields.String(description='Dataset ID this favorite is from'),
    'added_at': fields.String(description='Timestamp when added')
})

favourites_response_model = api.model('FavouritesResponse', {
    'username': fields.String(description='Username'),
    'favourites_count': fields.Integer(description='Number of favourites'),
    'max_favourites': fields.Integer(description='Maximum allowed favourites'),
    'favourites': fields.List(fields.Nested(favourite_model))
})

# PUT Schema - to add a favourite
add_favourite_response = api.model('AddFavouriteResponse', {
    'message': fields.String(description='Success message'),
    'route_id': fields.String(description='Added route ID')
})

# POST Schema - to update a favourite
update_favourite_request = api.model('UpdateFavouriteRequest', {
    'old_route_id': fields.String(required=True, description='Route ID to replace', example='2501_4000'),
    'new_route_id': fields.String(required=True, description='New route ID', example='2501_780')
}, description='Payload to update user favourite route')

update_favourite_response = api.model('UpdateFavouriteResponse', {
    'message': fields.String(description='Success message'),
    'old_route_id': fields.String(description='Replaced route ID'),
    'new_route_id': fields.String(description='New route ID')
})

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@favourites_ns.route('/routes')
class FavouriteRoutesList(Resource):
    """
    ^ All authenticated user favourite route operations:
    ^   GET    favourites/routes - Get all favourite routes
    ^   POST   favourites/routes - Update a user's existing favourite route
    """
    @api.doc(
        id='get_favourites',
        summary='Get user favourite routes',
        description='Get the authenticated user\'s favourite routes. '
                   'Returns route details and when each was added. '
                   'Favorites are preserved even when datasets change. '
                   '(All authenticated users)',
        security='AUTH-TOKEN'
    )
    @api.response(200, 'Success', favourites_response_model)
    @api.response(401, 'Unauthorized', error_model)
    @require_auth()
    def get(self):
        """Get all favourite routes"""
        username = g.current_user['username']
        conn = get_db()

        # Get favorites directly (no JOIN as data is denormalized)
        favourites = conn.execute('''
            SELECT
                route_id,
                route_short_name,
                route_long_name,
                route_desc,
                dataset_id,
                added_at
            FROM user_favourites
            WHERE username = ?
            ORDER BY added_at DESC
        ''', (username,)).fetchall()

        return {
            'username': username,
            'favourites_count': len(favourites),
            'max_favourites': MAX_ROUTE_FAVOURITES,
            'favourites': [dict(fav) for fav in favourites]
        }, 200

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    @api.doc(
        id='update_favourite',
        summary='Replace a favourite route',
        description='update a route from the authenticated user\'s favourites. '
                   '(All authenticated users)',
        security='AUTH-TOKEN'
    )
    @api.expect(update_favourite_request, validate=True)
    @api.response(200, 'Favourite updated', update_favourite_response)
    @api.response(400, 'Missing values or new route already exists', error_model)
    @api.response(404, 'Old route not in favourites or new route not found', error_model)
    @require_auth()
    def post(self):
        """Update a user's existing favourite route"""
        # 1. Validate user input
        username = g.current_user['username']
        body = request.get_json()
        old_route_id = body.get('old_route_id')
        new_route_id = body.get('new_route_id')
        if not old_route_id or not new_route_id:
            api.abort(400, 'Both old_route_id and new_route_id are required')
        if old_route_id == new_route_id:
            api.abort(400, "old_route_id and new_route_id cannot be the same")
        conn = get_db()

        # 2. Check if old favourite exists
        old_exists = conn.execute(
            'SELECT 1 FROM user_favourites WHERE username = ? AND route_id = ?',
            (username, old_route_id)
        ).fetchone()
        if not old_exists:
            api.abort(404, f'Route {old_route_id} not in your favourites')

        # 3. Check if new route exists AND get its details
        route = conn.execute('''
            SELECT route_id, route_short_name, route_long_name, route_desc
            FROM routes
            WHERE route_id = ?
        ''', (new_route_id,)).fetchone()
        if not route:
            api.abort(404, f'Route {new_route_id} not found in current dataset')
        route_dict = dict(route)

        # 4. Get current dataset_id
        dataset_info = conn.execute(
            'SELECT dataset_id FROM import_metadata LIMIT 1'
        ).fetchone()
        if not dataset_info:
            api.abort(404, 'No dataset currently loaded')
        dataset_id = dataset_info[0]

        # 5. Check if NEW route already exists in favourites
        new_exists = conn.execute(
            'SELECT 1 FROM user_favourites WHERE username = ? AND route_id = ?',
            (username, new_route_id)
        ).fetchone()
        if new_exists:
            api.abort(400, f'Route {new_route_id} is already in your favourites')

        # 6. Add favourite with denormalized route data
        try:
            conn.execute('''
                UPDATE user_favourites
                SET
                    route_id = ?,
                    route_short_name = ?,
                    route_long_name = ?,
                    route_desc = ?,
                    dataset_id = ?,
                    added_at = ?
                WHERE username = ? AND route_id = ?
            ''', (
                route_dict['route_id'],
                route_dict['route_short_name'],
                route_dict['route_long_name'],
                route_dict['route_desc'],
                dataset_id,
                datetime.datetime.now(datetime.timezone.utc).isoformat(),
                username,
                old_route_id
            ))
            conn.commit()
            return {
                'message': f'Favourite updated: {old_route_id} replaced with {new_route_id}',
                'old_route_id': old_route_id,
                'new_route_id': new_route_id
            }, 200
        except Exception as e:
            conn.rollback()
            api.abort(500, f'Failed to update favourite: {str(e)}')

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@favourites_ns.route('/routes/<string:route_id>')
@api.param('route_id', 'Target route ID, e.g.2501_4000')
class FavoriteRouteItem(Resource):
    """
    ^ All authenticated user favourite route operations:
    ^   PUT     favourites/routes/{route_id} - Add a user's favourite route (max 2 favourites)
    ^   DELETE  favourites/routes/{route_id} - Remove a user's favourite route
    """
    @api.doc(
        id='add_favourite',
        summary='Add a favourite route',
        description='Add a route to the authenticated user\'s favourites. '
                   'Maximum 2 favourites allowed per user. '
                   '(All authenticated users)',
        security='AUTH-TOKEN'
    )
    # @api.expect(add_favourite_request, validate=True) #runtime validation
    @api.response(201, 'Favourite added', add_favourite_response)
    @api.response(400, 'Already at max favourites or already exists', error_model)
    @api.response(404, 'Route or dataset not found', error_model)
    @require_auth()
    def put(self, route_id):
        """Add a user's favourite route (max 2 favourites)"""
        # 1. Validate user input
        username = g.current_user['username']
        conn = get_db()

        # 2. Check if route exists AND get its details
        route = conn.execute('''
            SELECT route_id, route_short_name, route_long_name, route_desc
            FROM routes
            WHERE route_id = ?
        ''', (route_id,)).fetchone()
        if not route:
            api.abort(404, f'Route {route_id} not found')
        route_dict = dict(route)

        # 3. Get current dataset_id
        dataset_info = conn.execute(
            'SELECT dataset_id FROM import_metadata LIMIT 1'
        ).fetchone()
        if not dataset_info:
            api.abort(404, 'No dataset currently loaded')
        dataset_id = dataset_info[0]

        # 4. Check current favourites count
        current_count = conn.execute(
            'SELECT COUNT(*) FROM user_favourites WHERE username = ?',
            (username,)
        ).fetchone()[0]
        if current_count >= MAX_ROUTE_FAVOURITES:
            api.abort(400, 'Maximum 2 favourite routes allowed. Remove one first.')

        # 5. Check if route already exists in favourites
        exists = conn.execute(
            'SELECT 1 FROM user_favourites WHERE username = ? AND route_id = ?',
            (username, route_id)
        ).fetchone()
        if exists:
            api.abort(400, f'Route {route_id} is already in your favourites')

        # 6. Add favourite with denormalized route data
        try:
            conn.execute('''
                INSERT INTO user_favourites
                (username, route_id, route_short_name, route_long_name, route_desc, dataset_id, added_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                username,
                route_dict['route_id'],
                route_dict['route_short_name'],
                route_dict['route_long_name'],
                route_dict['route_desc'],
                dataset_id,
                datetime.datetime.now(datetime.timezone.utc).isoformat()
            ))
            conn.commit()
            return {
                'message': f'Route {route_id} added to favourites',
                'route_id': route_id
            }, 201

        except Exception as e:
            conn.rollback()
            api.abort(500, f'Failed to add favourite: {str(e)}')

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    @api.doc(
        id='remove_favourite',
        summary='Remove a favourite route',
        description='Remove a route from the authenticated user\'s favourites. '
                   '(All authenticated users)',
        security='AUTH-TOKEN'
    )
    @api.response(204, 'Favourite removed')
    @api.response(404, 'Favourite not found', error_model)
    @require_auth()
    def delete(self, route_id):
        """Remove a user's favourite route"""
        username = g.current_user['username']
        conn = get_db()

        # Check if favourite exists
        exists = conn.execute(
            'SELECT 1 FROM user_favourites WHERE username = ? AND route_id = ?',
            (username, route_id)
        ).fetchone()
        if not exists:
            api.abort(404, f'Route {route_id} not in your favourites')

        # Delete favourite
        conn.execute(
            'DELETE FROM user_favourites WHERE username = ? AND route_id = ?',
            (username, route_id)
        )
        conn.commit()
        return '', 204

# ==============================================================================
# Requirement Set 6: Visualisation and Data Export
# ==============================================================================
def get_route_shapes(route_id, conn):
    """Get shape data for a route with trip_headsign grouping"""

    # Reduced shapes points first by getting unique shapes with headsigns
    trips_df = pd.read_sql('''
        SELECT DISTINCT shape_id, trip_headsign
        FROM trips
        WHERE route_id = ?
    ''', conn, params=(route_id,))
    if trips_df.empty:
        return None

    # Find most common headsign per shape {76804: 'Tregear', 103142: 'Penrith', ...}
    shape_headsigns = (
        trips_df.groupby("shape_id")["trip_headsign"]
        .agg(lambda s: s.value_counts().idxmax())  # most frequent headsign
        .to_dict()
    )

    # Get shape points
    unique_shape_ids = list(shape_headsigns.keys())
    placeholders = ','.join(['?'] * len(unique_shape_ids))
    shapes_df = pd.read_sql(f'''
        SELECT shape_id, shape_pt_lat, shape_pt_lon, shape_pt_sequence
        FROM shapes
        WHERE shape_id IN ({placeholders})
        ORDER BY shape_id, shape_pt_sequence
    ''', conn, params=unique_shape_ids)
    if shapes_df.empty:
        return None

    # Build result, shape_id as key
    result = {}
    for shape_id, points_group in shapes_df.groupby('shape_id'):
        headsign = shape_headsigns.get(shape_id, 'Unknown')
        points_only = points_group[['shape_pt_lat', 'shape_pt_lon', 'shape_pt_sequence']]

        # [{'shape_pt_lat': -33.7, 'shape_pt_lon': 150.9, 'shape_pt_sequence': 1}, ...]
        points_list = points_only.to_dict('records')

        # Store result
        result[shape_id] = {
            'headsign': headsign,
            'points': points_list
        }
    return result

def generate_favourites_map(favourites_data):
    """Generate map showing favourite routes with different colors"""
    cool_colors = ['#999999', '#ff7f01', '#a55627', '#f681bf']
    warm_colors = ['#e41a1d', '#387eb6', '#4daf4a', '#964fa2']
    fig, ax = plt.subplots(figsize=(10, 8))
    legend_items = []

    # Loop through each favourite route (max 2 routes)
    for route_number, favourite_route in enumerate(favourites_data):
        route_name = favourite_route['route_short_name']
        all_shapes = favourite_route['shape_data']

        if route_number == 0:
            colors_to_use = cool_colors
        else:
            colors_to_use = warm_colors

        grouped_by_headsign = {}
        for shape_id, shape_info in all_shapes.items():
            headsign = shape_info['headsign']
            points = shape_info['points']

            # Create group
            if headsign not in grouped_by_headsign:
                grouped_by_headsign[headsign] = []
            grouped_by_headsign[headsign].append(points)

        # Draw each headsign with its own color
        color_index = 0
        for headsign, list_of_point_groups in grouped_by_headsign.items():
            color = colors_to_use[color_index % len(colors_to_use)]
            color_index += 1

            # Draw all the GPS lines for this headsign
            for points in list_of_point_groups:
                longitudes = []
                latitudes = []
                for point in points:
                    longitudes.append(point['shape_pt_lon'])
                    latitudes.append(point['shape_pt_lat'])
                ax.plot(longitudes, latitudes, linewidth=1.5, color=color)

            legend_label = f"Route {route_name}: {headsign}"
            legend_line = Line2D([0], [0], color=color, linewidth=2, label=legend_label)
            legend_items.append(legend_line)

    # Add labels and title
    ax.set_xlabel('Longitude')
    ax.set_ylabel('Latitude')
    route_names_list = []
    for fav in favourites_data:
        route_names_list.append(fav['route_short_name'])
    ax.set_title(f"Favourite Routes: {', '.join(route_names_list)}")
    ax.grid(True)
    ax.legend(handles=legend_items, title='Routes & Headsigns', loc='best', fontsize=9)

    # Save to bytes
    output = io.BytesIO()
    plt.savefig(output, format='png', dpi=100, bbox_inches='tight')
    plt.close(fig)
    output.seek(0)

    return output.getvalue()

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@favourites_ns.route('/routes/maps')
class FavouriteRoutesMap(Resource):
    """
    ^ All authenticated user visualize favourite routes
    ^   GET     favourites/routes/maps - visualize favourite routes
    """
    @api.doc(
        id='generate_favourites_map',
        summary='Generate map of favourite routes',
        description='Generate a map showing the shapes of all favourite routes (max 2). '
                    'Returns image as byte stream for browser rendering. '
                    '(All authenticated users)',
        security='AUTH-TOKEN'
    )
    @api.produces(['image/png'])
    @api.response(200, 'Success Map generated')
    @api.response(400, 'No favourites found', error_model)
    @require_auth()
    def get(self):
        """Generate PNG map for all favourite routes"""
        username = g.current_user['username']
        conn = get_db()

        # Get user's favourites
        favourites = conn.execute('''
            SELECT route_id, route_short_name, route_long_name, route_desc
            FROM user_favourites
            WHERE username = ?
            ORDER BY added_at
        ''', (username,)).fetchall()
        if not favourites:
            api.abort(400, 'No favourite routes found')

        try:
            # Collect shape data for all favourites
            favourites_data = []
            total_trips = 0
            total_shapes = 0
            total_headsigns = 0
            total_points = 0

            for fav in favourites:
                route_id = fav['route_id']

                # Get shape data group per trip headsign
                shape_data = get_route_shapes(route_id, conn)
                if not shape_data:
                    continue

                # Get trip statistics
                trip_stats = conn.execute('''
                    SELECT
                        COUNT(DISTINCT trip_id) as total_trips,
                        COUNT(DISTINCT shape_id) as total_shapes,
                        COUNT(DISTINCT trip_headsign) as total_headsigns
                    FROM trips
                    WHERE route_id = ?
                ''', (route_id,)).fetchone()

                # Calculate stats
                total_trips += trip_stats['total_trips']
                total_shapes += trip_stats['total_shapes']
                total_headsigns += trip_stats['total_headsigns']
                for shape in shape_data.values():
                    total_points += len(shape['points'])

                favourites_data.append({
                    'route_id': fav['route_id'],
                    'route_short_name': fav['route_short_name'],
                    'route_long_name': fav['route_long_name'],
                    'route_desc': fav['route_desc'],
                    'shape_data': shape_data
                })
            if not favourites_data:
                api.abort(400, 'No shape data found for favourite routes')

            # Generate map for both routes
            image_bytes = generate_favourites_map(favourites_data)

            # Create response
            response = make_response(image_bytes)
            response.headers['Content-Type'] = 'image/png'
            response.headers['Content-Disposition'] = 'inline; filename=favourite_routes_map.png'

            # Need to include the route information for the trip
            response.headers['X-Total-Favourite-Routes'] = str(len(favourites_data))
            response.headers['X-Total-Trips'] = str(total_trips)
            response.headers['X-Total-Unique-Shapes'] = str(total_shapes)
            response.headers['X-Total-Unique-Headsigns'] = str(total_headsigns)
            response.headers['X-Total-Shape-Points'] = str(total_points)
            route_ids = ', '.join([f['route_id'] for f in favourites_data])
            route_names = ', '.join([f['route_short_name'] for f in favourites_data])
            response.headers['X-Route-Ids'] = route_ids
            response.headers['X-Route-Names'] = route_names
            return response

        except Exception as e:
            api.abort(500, f'Failed to generate map: {str(e)}')

# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
# CSV
# - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
@favourites_ns.route('/routes/csv')
class FavouriteRoutesCSV(Resource):
    """
    ^ All authenticated user download csv favourite routes operations:
    ^   GET     favourites/routes/csv - download all routes as csv
    """
    @api.doc(
        id='export_favourites_csv',
        summary='Export favourite routes as CSV',
        description='Export all of the user\'s favourite routes shape data as CSV file. '
                    'Downloads all shape points for all favourite routes (max 2 routes). '
                    '(All authenticated users)',
        security='AUTH-TOKEN'
    )
    @api.produces(['text/csv'])
    @api.response(200, 'Success CSV generated')
    @api.response(400, 'No favourites found', error_model)
    @require_auth()
    def get(self):
        """Export all favourite routes as CSV"""
        username = g.current_user['username']
        conn = get_db()

        # Get user's favourites
        favourites = pd.read_sql('''
            SELECT
                route_id, route_short_name, route_long_name,
                route_desc, dataset_id, added_at
            FROM user_favourites
            WHERE username = ?
        ''', conn, params=(username,))

        if favourites.empty:
            api.abort(400, 'No favourite routes found')

        try:
            route_ids = favourites['route_id'].tolist()
            placeholders = ','.join(['?' for _ in route_ids])

            # Get unique shapes per route
            unique_shapes_df = pd.read_sql(f'''
                SELECT DISTINCT
                    route_id,
                    shape_id,
                    trip_headsign,
                    route_direction
                FROM trips
                WHERE route_id IN ({placeholders})
            ''', conn, params=route_ids)

            if unique_shapes_df.empty:
                dataset_ids = favourites['dataset_id'].unique().tolist()
                datasets_str = ', '.join(dataset_ids)
                api.abort(400,
                    f'No shape data found, your favourites belong to dataset(s): {datasets_str}. '
                    f'Please reimport the correct dataset.')

            # Get shape points
            shape_ids = unique_shapes_df['shape_id'].unique().tolist()
            shape_placeholders = ','.join(['?' for _ in shape_ids])
            shapes_df = pd.read_sql(f'''
                SELECT DISTINCT
                    shape_id,
                    shape_pt_lat,
                    shape_pt_lon,
                    shape_pt_sequence
                FROM shapes
                WHERE shape_id IN ({shape_placeholders})
            ''', conn, params=shape_ids)

            # Merge unique shapes with shape points
            result_df = unique_shapes_df.merge(shapes_df, on='shape_id', how='inner')

            # Merge with route info
            result_df = result_df.merge(
                favourites[['route_id', 'route_short_name', 'route_long_name',
                           'route_desc', 'dataset_id', 'added_at']], on='route_id')

            # Reorder row output
            result_df = result_df.sort_values([
                'dataset_id', 'added_at', 'route_id', 'shape_id', 'shape_pt_sequence'
            ])

            # Reorder columns
            result_df = result_df[[
                'dataset_id', 'added_at',
                'route_id', 'route_short_name', 'route_long_name', 'route_desc',
                'shape_id', 'trip_headsign', 'route_direction',
                'shape_pt_lat', 'shape_pt_lon', 'shape_pt_sequence'
            ]]

            # Convert to CSV
            csv_data = result_df.to_csv(index=False)

            # Response with headers for download
            response = make_response(csv_data)
            response.headers['Content-Type'] = 'text/csv; charset=utf-8'
            response.headers['Content-Disposition'] = f'attachment; filename="favourite_routes_{username}.csv"'
            response.headers['X-Total-Favourite-Routes'] = str(len(favourites))
            response.headers['X-Total-Unique-Shapes'] = str(len(unique_shapes_df))
            response.headers['X-Total-Points'] = str(len(result_df))
            return response

        except Exception as e:
            api.abort(500, f'Failed to generate CSV: {str(e)}')

# ==============================================================================
# Main
# ==============================================================================
if __name__ == "__main__":
    init_db()
    app.run(debug=True, port=5000) # visit http://127.0.0.1:5000/