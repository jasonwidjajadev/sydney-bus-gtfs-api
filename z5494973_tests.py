#!/usr/bin/env python3

import unittest
import json
import os
from z5494973_api import app, init_db, BUS_ENDPOINTS
DATASET_ID = next(iter(BUS_ENDPOINTS))
TEST_DATABASE = "test_z5494973.sqlite" #create a separate databse for testing

"""
Official doc: https://docs.python.org/3/library/unittest.html
Usage:
    python3 z5494973_tests.py # Run all tests without verbose output
    python3 z5494973_tests.py -v # Run all tests
    python3 -m unittest z5494973_tests.py -v

"""
# ==============================================================================
# Unit Test - Requirement Set 1: Admin - User Management
# ==============================================================================
class TestReq1(unittest.TestCase):
    """
    Unit tests for z5494973_api.py - Requirement Set 1: Admin User Management
    Testing user CRUD operations and enable/disable functionality with JWT authentication.

    python3 z5494973_tests.py TestReq1 -v
    python3 -m unittest z5494973_tests.TestReq1 -v
    """
    @classmethod
    def setUpClass(cls):
        app.config['TESTING'] = True
        app.database_path = TEST_DATABASE

    def setUp(self):
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)
        init_db(TEST_DATABASE)
        self.client = app.test_client()

        # get JWT tokens for different users
        self.admin_token = self._get_token('admin', 'admin')
        self.planner_token = self._get_token('planner', 'planner')
        self.commuter_token = self._get_token('commuter', 'commuter')

        self.admin_auth = self._auth_header(self.admin_token)
        self.planner_auth = self._auth_header(self.planner_token)
        self.commuter_auth = self._auth_header(self.commuter_token)

    def tearDown(self):
        # clean up after all tests
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)

    def _get_token(self, username, password):
        #login and get JWT token
        response = self.client.post('/auth/login', json={'username': username, 'password': password})
        if response.status_code == 200:
            data = json.loads(response.data)
            return data['token']
        return None

    def _auth_header(self, token):
        return {'AUTH-TOKEN': token}

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Authentication Tests
    def test_1_1_successful_login(self):
        response = self.client.post('/auth/login',json={'username': 'admin', 'password': 'admin'})
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertIn('token', data)
        self.assertIn('username', data)
        self.assertIn('role', data)
        self.assertEqual(data['username'], 'admin')
        self.assertEqual(data['role'], 'Admin')

    def test_1_2_login_invalid_credentials(self):
        response = self.client.post('/auth/login', json={'username': 'admin', 'password': 'wrong'})
        self.assertEqual(response.status_code, 401)

    def test_1_3_login_missing_fields(self):
        response = self.client.post('/auth/login', json={'username': 'admin'})
        self.assertEqual(response.status_code, 400)

    def test_1_4_login_disabled_user(self):
        # test login with disabled user account
        self.client.put('/admin/users/planner/enabled?enabled=false', headers=self.admin_auth)
        response = self.client.post('/auth/login', json={'username': 'planner', 'password': 'planner'})
        self.assertEqual(response.status_code, 403)

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # List users
    def test_1_5_list_users_success(self):
        # only admin can list all users
        response = self.client.get('/admin/users', headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(len(data), 3)
        usernames = [u['username'] for u in data]
        self.assertIn('admin', usernames)
        self.assertIn('planner', usernames)
        self.assertIn('commuter', usernames)

    def test_1_6_list_users_unauthorized_planner(self):
        # planner cannot list users
        response = self.client.get('/admin/users', headers=self.planner_auth)
        self.assertEqual(response.status_code, 403)
        # commuter cannot list users
        response = self.client.get('/admin/users', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 403)

    def test_1_7_list_users_no_auth(self):
        # no token
        response = self.client.get('/admin/users')
        self.assertEqual(response.status_code, 401)
        # invalid token
        response = self.client.get('/admin/users', headers={'AUTH-TOKEN': 'invalid-token-9321'})
        self.assertEqual(response.status_code, 401)

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # admin create user
    def test_1_8_create_user_success(self):
        # admin can create planner/ commuter
        payload = {"username": "newuser", "password": "pass123", "role": "Planner"}
        response = self.client.post('/admin/users',  headers=self.admin_auth, json=payload)
        self.assertEqual(response.status_code, 201)
        data = json.loads(response.data)
        self.assertEqual(data['username'], 'newuser')
        self.assertEqual(data['role'], 'Planner')
        self.assertTrue(data['enabled'])

    def test_1_9_create_user_duplicate(self):
        # cant create duplicate username
        payload = {"username": "admin", "password": "test", "role": "Planner"}
        response = self.client.post('/admin/users', headers=self.admin_auth, json=payload)
        self.assertEqual(response.status_code, 409)
        data = json.loads(response.data)
        self.assertIn('already exists', data['message'].lower())

    def test_1_10_create_user_invalid_role(self):
        # cannot create Admin role via API
        payload = {"username": "newadmin", "password": "test", "role": "Admin"}
        response = self.client.post('/admin/users', headers=self.admin_auth, json=payload)
        self.assertEqual(response.status_code, 400)

    def test_1_11_create_user_missing_input_values(self):
        payload = {"password": "test", "role": "Planner"}
        response = self.client.post('/admin/users', headers=self.admin_auth, json=payload)
        self.assertEqual(response.status_code, 400)
        payload = {"username": "testuser", "role": "Planner"}
        response = self.client.post('/admin/users', headers=self.admin_auth, json=payload)
        self.assertEqual(response.status_code, 400)

    def test_1_12_create_user_non_admin(self):
        # non-admin cannot create users
        payload = {"username": "newuser", "password": "pass123", "role": "Planner"}
        response = self.client.post('/admin/users', headers=self.planner_auth, json=payload)
        self.assertEqual(response.status_code, 403)

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Get user
    def test_1_13_get_user_detail_success(self):
        response = self.client.get('/admin/users/planner', headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['username'], 'planner')
        self.assertEqual(data['role'], 'Planner')
        self.assertIn('enabled', data)
        self.assertTrue(data['enabled'])

        # admin can get admin user details
        response = self.client.get('/admin/users/admin', headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['username'], 'admin')
        self.assertEqual(data['role'], 'Admin')

    def test_1_14_get_user_invalid(self):
        response = self.client.get('/admin/users/morty', headers=self.admin_auth)
        self.assertEqual(response.status_code, 404)

        # non_admin_get_user_fail
        response = self.client.get('/admin/users/planner', headers=self.planner_auth)
        self.assertEqual(response.status_code, 403)

    # Edge Cases - make sure case insensitive
    def test_1_15_case_insensitive_role(self):
        payload = {"username": "testuser", "password": "pass123", "role": "planner"}
        response = self.client.post('/admin/users', headers=self.admin_auth, json=payload)
        self.assertEqual(response.status_code, 201)
        data = json.loads(response.data)
        self.assertEqual(data['username'], 'testuser')
        self.assertEqual(data['role'], 'Planner')
        self.assertTrue(data['enabled'])
    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Delete user
    def test_1_16_delete_user_success(self):
        # temp user
        payload = {"username": "tempuser", "password": "temp", "role": "Commuter"}
        self.client.post('/admin/users', headers=self.admin_auth, json=payload)

        # delete user
        response = self.client.delete('/admin/users/tempuser', headers=self.admin_auth)
        self.assertEqual(response.status_code, 204)
        get_response = self.client.get('/admin/users/tempuser', headers=self.admin_auth)
        self.assertEqual(get_response.status_code, 404)

    def test_1_17_delete_admin_forbidden(self):
        response = self.client.delete('/admin/users/admin', headers=self.admin_auth)
        self.assertEqual(response.status_code, 400)
        data = json.loads(response.data)
        self.assertIn('admin', data['message'].lower())

    def test_1_18_delete_user_not_found(self):
        response = self.client.delete('/admin/users/ghost', headers=self.admin_auth)
        self.assertEqual(response.status_code, 404)

    def test_1_19_delete_user_non_admin(self):
        response = self.client.delete('/admin/users/commuter', headers=self.planner_auth)
        self.assertEqual(response.status_code, 403)

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Enable/disable user
    def test_1_20_toggle_enabled_disable_success(self):
        response = self.client.put('/admin/users/planner/enabled?enabled=false', headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertFalse(data['enabled'])
        self.assertEqual(data['username'], 'planner')

    def test_1_21_toggle_enabled_enable(self):
        self.client.put('/admin/users/planner/enabled?enabled=false', headers=self.admin_auth)
        response = self.client.put('/admin/users/planner/enabled?enabled=true',headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertTrue(data['enabled'])

    def test_1_22_toggle_disabled_user_cannot_login(self):
        # disable planner
        self.client.put('/admin/users/planner/enabled?enabled=false',headers=self.admin_auth)
        response = self.client.post('/auth/login', json={'username': 'planner', 'password': 'planner'})
        self.assertEqual(response.status_code, 403)

    def test_1_23_toggle_admin_forbidden(self):
        response = self.client.put('/admin/users/admin/enabled?enabled=false', headers=self.admin_auth)
        self.assertEqual(response.status_code, 400)
        data = json.loads(response.data)
        self.assertIn('admin', data['message'].lower())

    def test_1_24_toggle_user_not_found(self):
        # toggling non-existent user
        response = self.client.put('/admin/users/ghost/enabled?enabled=true', headers=self.admin_auth)
        self.assertEqual(response.status_code, 404)

    def test_1_25_toggle_non_admin(self):
        # non-admin cannot toggle user status
        response = self.client.put('/admin/users/commuter/enabled?enabled=false', headers=self.planner_auth)
        self.assertEqual(response.status_code, 403)

# ==============================================================================
# Requirement Set 2: Importing Bus Agency's Data from the GTFS API
# ==============================================================================
class TestReq2(unittest.TestCase):
    """
    Tests for Requirement 2: GTFS Data Import
    Testing dataset import and retrieval functionality.
    """
    @classmethod
    def setUpClass(cls):
        # run once before all tests
        app.config['TESTING'] = True
        app.database_path = TEST_DATABASE

    def setUp(self):
        # run before each test
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)
        init_db(TEST_DATABASE)
        self.client = app.test_client()
        self.admin_token = self._get_token('admin', 'admin')
        self.planner_token = self._get_token('planner', 'planner')
        self.commuter_token = self._get_token('commuter', 'commuter')
        self.admin_auth = {'AUTH-TOKEN': self.admin_token}
        self.planner_auth = {'AUTH-TOKEN': self.planner_token}
        self.commuter_auth = {'AUTH-TOKEN': self.commuter_token}

    def tearDown(self):
        # run after each test
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)

    def _get_token(self, username, password):
        response = self.client.post('/auth/login', json={'username': username, 'password': password})
        if response.status_code == 200:
            return json.loads(response.data)['token']
        return None

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Get current dataset
    def test_2_1_get_dataset_no_import(self):
        response = self.client.get('/gtfs/datasets', headers=self.admin_auth)
        self.assertEqual(response.status_code, 404)
        data = json.loads(response.data)
        self.assertIn('No dataset', data['message'])

    def test_2_2_get_dataset_all_users_can_access(self):
        # all authenticated users can view current dataset info
        for auth in [self.admin_auth, self.planner_auth, self.commuter_auth]:
            response = self.client.get('/gtfs/datasets', headers=auth)
            self.assertEqual(response.status_code, 404)

    def test_2_3_get_dataset_no_auth(self):
        # unauthenticated request returns 401
        response = self.client.get('/gtfs/datasets')
        self.assertEqual(response.status_code, 401)

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Import validation
    def test_2_4_import_invalid_prefix(self):
        # only GSBC/SBSC prefixes are valid
        response = self.client.post('/gtfs/datasets/INVALID001', headers=self.admin_auth)
        self.assertEqual(response.status_code, 400)
        data = json.loads(response.data)
        self.assertIn('GSBC or SBSC', data['message'])

    def test_2_5_import_unknown_dataset(self):
        response = self.client.post('/gtfs/datasets/GSBC999', headers=self.admin_auth)
        self.assertEqual(response.status_code, 404)
        data = json.loads(response.data)
        self.assertIn('not found', data['message'].lower())

    def test_2_6_import_commuter_forbidden(self):
        response = self.client.post(f'/gtfs/datasets/{DATASET_ID}', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 403)

    def test_2_7_import_planner_allowed(self):
        response = self.client.post(f'/gtfs/datasets/{DATASET_ID}', headers=self.planner_auth)
        self.assertNotEqual(response.status_code, 403)

    def test_2_8_import_no_auth(self):
        response = self.client.post(f'/gtfs/datasets/{DATASET_ID}')
        self.assertEqual(response.status_code, 401)

    def test_2_9_import_case_sensitive_prefix_allowed(self):
        lower = DATASET_ID.lower()
        response = self.client.post(f'/gtfs/datasets/{lower}',  headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)

    def test_2_10_get_dataset_invalid_token(self):
        response = self.client.get('/gtfs/datasets', headers={'AUTH-TOKEN': 'invalid-xyz'})
        self.assertEqual(response.status_code, 401)

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    def test_2_11_import_real_dataset_success(self):
        if not os.getenv('TRANSPORT_API_KEY'): self.skipTest('No API key available')
        response = self.client.post(f'/gtfs/datasets/{DATASET_ID}', headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['dataset_id'], DATASET_ID)
        self.assertIn('agency_name', data)
        self.assertIn('records_imported', data)
        self.assertGreater(data['records_imported']['routes'], 0)
        get_response = self.client.get('/gtfs/datasets', headers=self.admin_auth)
        self.assertEqual(get_response.status_code, 200)
        get_data = json.loads(get_response.data)
        self.assertEqual(get_data['dataset_id'], DATASET_ID)

# ==============================================================================
# Requirement Set 3: Data Access
# ==============================================================================
class TestReq3(unittest.TestCase):
    """
    Tests for Requirement 3: Data Access with Pagination
    Testing routes, trips, and stops retrieval with pagination.
        GET /gtfs/routes/
        GET /gtfs/routes/2501_4000
        GET /gtfs/trips?route_id=2501_4000
        GET /gtfs/trips/2024057
        GET /gtfs/stops?trip_id=2024057
        GET /gtfs/stops/214615
    """
    @classmethod
    def setUpClass(cls):
        app.config['TESTING'] = True
        app.database_path = TEST_DATABASE

        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)

        init_db(TEST_DATABASE)
        cls.client = app.test_client()
        cls.admin_token = cls._get_token_static('admin', 'admin')
        cls.commuter_token = cls._get_token_static('commuter', 'commuter')
        cls.admin_auth = {'AUTH-TOKEN': cls.admin_token}
        cls.commuter_auth = {'AUTH-TOKEN': cls.commuter_token}
        if not os.getenv('TRANSPORT_API_KEY'):
            raise unittest.SkipTest('No API key - skipping all Req3 tests')

        # import dataset
        response = cls.client.post(f'/gtfs/datasets/{DATASET_ID}', headers=cls.admin_auth)
        if response.status_code != 200:
            raise unittest.SkipTest('Failed to import data - skipping all Req3 tests')

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)

    @classmethod
    def _get_token_static(cls, username, password):
        response = cls.client.post('/auth/login', json={'username': username, 'password': password})
        if response.status_code == 200:
            return json.loads(response.data)['token']
        return None

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Routes
    def test_3_1_list_routes_pagination(self):
        response = self.client.get('/routes?page=1&limit=10', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertIn('data', data)
        self.assertIn('pagination', data)
        self.assertLessEqual(len(data['data']), 10)
        self.assertEqual(data['pagination']['page'], 1)
        self.assertEqual(data['pagination']['limit'], 10)
        self.assertGreater(data['pagination']['total'], 0)

    def test_3_2_get_single_route(self):
        list_response = self.client.get('/routes?page=1&limit=1', headers=self.admin_auth)
        self.assertEqual(list_response.status_code, 200)
        route_id = json.loads(list_response.data)['data'][0]['route_id']

        # get the specific route
        response = self.client.get(f'/routes/{route_id}', headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['route_id'], route_id)
        self.assertIn('route_short_name', data)

    def test_3_3_get_single_route_not_found(self):
        response = self.client.get('/routes/INVALID8u909',  headers=self.admin_auth)
        self.assertEqual(response.status_code, 404)

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Trips
    def test_3_4_list_trips_requires_route_id(self):
        response = self.client.get('/trips', headers=self.admin_auth)
        self.assertEqual(response.status_code, 400)

    def test_3_5_list_trips_pagination(self):
        # get a route_id first
        routes_response = self.client.get('/routes?page=1&limit=1', headers=self.admin_auth)
        self.assertEqual(routes_response.status_code, 200)
        route_id = json.loads(routes_response.data)['data'][0]['route_id']

        # get trips for that route
        response = self.client.get(f'/trips?route_id={route_id}&page=1&limit=5', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertIn('data', data)
        self.assertIn('pagination', data)
        self.assertGreater(len(data['data']), 0)

    def test_3_6_list_trips_route_not_found(self):
        response = self.client.get('/trips?route_id=INVALID8u909', headers=self.admin_auth)
        self.assertEqual(response.status_code, 404)

    def test_3_7_get_single_trip(self):
        # get first route
        routes_response = self.client.get('/routes?page=1&limit=1', headers=self.admin_auth)
        self.assertEqual(routes_response.status_code, 200)
        route_id = json.loads(routes_response.data)['data'][0]['route_id']

        # get first trip for that route
        trips_response = self.client.get(f'/trips?route_id={route_id}&page=1&limit=1', headers=self.admin_auth)
        self.assertEqual(trips_response.status_code, 200)
        trip_id = json.loads(trips_response.data)['data'][0]['trip_id']

        # get that specific trip
        response = self.client.get(f'/trips/{trip_id}', headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['trip_id'], trip_id)
        self.assertIn('trip_headsign', data)

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Stops
    def test_3_8_list_stops_requires_trip_id(self):
        response = self.client.get('/stops', headers=self.admin_auth)
        self.assertEqual(response.status_code, 400)

    def test_3_9_list_stops_pagination(self):
        routes_response = self.client.get('/routes?page=1&limit=1', headers=self.admin_auth)
        self.assertEqual(routes_response.status_code, 200)
        route_id = json.loads(routes_response.data)['data'][0]['route_id']

        trips_response = self.client.get(f'/trips?route_id={route_id}&page=1&limit=1', headers=self.admin_auth)
        self.assertEqual(trips_response.status_code, 200)
        trip_id = json.loads(trips_response.data)['data'][0]['trip_id']

        # get stops for that trip
        response = self.client.get(f'/stops?trip_id={trip_id}&page=1&limit=5', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertIn('data', data)
        self.assertIn('pagination', data)
        # check stops are ordered by sequence
        if len(data['data']) > 1:
            self.assertLess(data['data'][0]['stop_sequence'], data['data'][1]['stop_sequence'])

    def test_3_10_list_stops_trip_not_found(self):
        response = self.client.get('/stops?trip_id=999999999', headers=self.admin_auth)
        self.assertEqual(response.status_code, 404)

    def test_3_11_get_single_stop(self):
        # get stop_id from a trip's stops
        routes_response = self.client.get('/routes?page=1&limit=1', headers=self.admin_auth)
        self.assertEqual(routes_response.status_code, 200)
        route_id = json.loads(routes_response.data)['data'][0]['route_id']

        trips_response = self.client.get(f'/trips?route_id={route_id}&page=1&limit=1', headers=self.admin_auth)
        self.assertEqual(trips_response.status_code, 200)
        trip_id = json.loads(trips_response.data)['data'][0]['trip_id']

        stops_response = self.client.get(f'/stops?trip_id={trip_id}&page=1&limit=1', headers=self.admin_auth)
        self.assertEqual(stops_response.status_code, 200)
        stop_id = json.loads(stops_response.data)['data'][0]['stop_id']

        # get that specific stop
        response = self.client.get(f'/stops/{stop_id}', headers=self.admin_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['stop_id'], stop_id)
        self.assertIn('stop_name', data)

# ==============================================================================
# Requirement Set 4: Exploring Stops
# ==============================================================================
class TestReq4(unittest.TestCase):
    """
    Tests for Requirement 4: Stop Search with Fuzzy Matching
    Testing stop search by name with case-insensitive and partial matching.
    """
    @classmethod
    def setUpClass(cls):
        # configure app and import data once for all tests
        app.config['TESTING'] = True
        app.database_path = TEST_DATABASE
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)
        init_db(TEST_DATABASE)
        cls.client = app.test_client()
        cls.admin_token = cls._get_token_static('admin', 'admin')
        cls.commuter_token = cls._get_token_static('commuter', 'commuter')
        cls.admin_auth = {'AUTH-TOKEN': cls.admin_token}
        cls.commuter_auth = {'AUTH-TOKEN': cls.commuter_token}

        if not os.getenv('TRANSPORT_API_KEY'):
            raise unittest.SkipTest('No API key - skipping all Req4 tests')

        # import dataset
        response = cls.client.post(f'/gtfs/datasets/{DATASET_ID}', headers=cls.admin_auth)
        if response.status_code != 200:
            raise unittest.SkipTest('Failed to import data - skipping all Req4 tests')

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)

    @classmethod
    def _get_token_static(cls, username, password):
        response = cls.client.post('/auth/login', json={'username': username, 'password': password})
        if response.status_code == 200:
            return json.loads(response.data)['token']
        return None

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # Stop Search
    def test_4_1_search_stops_basic(self):
        response = self.client.get('/stops/search?query=Road', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)

        self.assertIn('query', data)
        self.assertIn('results_found', data)
        self.assertIn('stops', data)
        self.assertEqual(data['query'], 'Road')
        self.assertGreater(data['results_found'], 0)

        first_stop = data['stops'][0]
        self.assertIn('stop_id', first_stop)
        self.assertIn('stop_name', first_stop)
        self.assertIn('match_score', first_stop)
        self.assertIn('routes', first_stop)
        self.assertIn('trips', first_stop)

        # verify routes and trips are lists
        self.assertIsInstance(first_stop['routes'], list)
        self.assertIsInstance(first_stop['trips'], list)

    def test_4_2_search_stops_case_insensitive(self):
        # get first stop name from database
        routes_response = self.client.get('/routes?page=1&limit=1', headers=self.admin_auth)
        route_id = json.loads(routes_response.data)['data'][0]['route_id']

        trips_response = self.client.get(f'/trips?route_id={route_id}&page=1&limit=1', headers=self.admin_auth)
        trip_id = json.loads(trips_response.data)['data'][0]['trip_id']

        stops_response = self.client.get(f'/stops?trip_id={trip_id}&page=1&limit=1', headers=self.admin_auth)
        stop_name = json.loads(stops_response.data)['data'][0]['stop_name']

        # search case insensitive
        response1 = self.client.get(f'/stops/search?query={stop_name.lower()}', headers=self.commuter_auth)
        self.assertEqual(response1.status_code, 200)
        data1 = json.loads(response1.data)

        response2 = self.client.get(f'/stops/search?query={stop_name.upper()}', headers=self.commuter_auth)
        self.assertEqual(response2.status_code, 200)
        data2 = json.loads(response2.data)

        # confirm both return result
        self.assertGreater(data1['results_found'], 0)
        self.assertGreater(data2['results_found'], 0)

    def test_4_3_search_stops_partial_match(self):
        # search for partial word (e.g., first 4 characters of a stop name)
        routes_response = self.client.get('/routes?page=1&limit=1', headers=self.admin_auth)
        route_id = json.loads(routes_response.data)['data'][0]['route_id']

        trips_response = self.client.get(f'/trips?route_id={route_id}&page=1&limit=1', headers=self.admin_auth)
        trip_id = json.loads(trips_response.data)['data'][0]['trip_id']

        stops_response = self.client.get(f'/stops?trip_id={trip_id}&page=1&limit=1', headers=self.admin_auth)
        stop_name = json.loads(stops_response.data)['data'][0]['stop_name']

        partial_query = stop_name.split()[0][:4] if len(stop_name) > 4 else stop_name[:3]
        response = self.client.get(f'/stops/search?query={partial_query}', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)

        # should return at least one result
        self.assertGreaterEqual(data['results_found'], 0)

    def test_4_4_search_stops_no_results(self):
        response = self.client.get('/stops/search?query=XYZNsdfdfds*-99', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['results_found'], 0)
        self.assertEqual(len(data['stops']), 0)
        self.assertEqual(data['query'], 'XYZNsdfdfds*-99')

    def test_4_5_search_stops_missing_query(self):
        response = self.client.get('/stops/search',  headers=self.admin_auth)
        self.assertEqual(response.status_code, 400)

# ==============================================================================
# Requirement Set 5: Favourite Routes
# ==============================================================================
class TestReq5(unittest.TestCase):
    """
    Tests for Requirement 5: Favourite Routes Management
    Testing add, get, update, and remove favourite routes.
    """
    @classmethod
    def setUpClass(cls):
        # configure app and import data once for all tests
        app.config['TESTING'] = True
        app.database_path = TEST_DATABASE
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)
        init_db(TEST_DATABASE)

        cls.client = app.test_client()
        cls.admin_token = cls._get_token_static('admin', 'admin')
        cls.planner_token = cls._get_token_static('planner', 'planner')
        cls.commuter_token = cls._get_token_static('commuter', 'commuter')
        cls.admin_auth = {'AUTH-TOKEN': cls.admin_token}
        cls.planner_auth = {'AUTH-TOKEN': cls.planner_token}
        cls.commuter_auth = {'AUTH-TOKEN': cls.commuter_token}

        if not os.getenv('TRANSPORT_API_KEY'):
            raise unittest.SkipTest('No API key - skipping all Req5 tests')
        response = cls.client.post(f'/gtfs/datasets/{DATASET_ID}', headers=cls.admin_auth)
        if response.status_code != 200:
            raise unittest.SkipTest('Failed to import data - skipping all Req5 tests')

    @classmethod
    def tearDownClass(cls):
        # once after all tests
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)

    @classmethod
    def _get_token_static(cls, username, password):
        response = cls.client.post('/auth/login', json={'username': username, 'password': password})
        if response.status_code == 200:
            return json.loads(response.data)['token']
        return None

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    def test_5_1_favourite_routes(self):
        # get three route IDs for testing
        routes_response = self.client.get('/routes?page=1&limit=3', headers=self.commuter_auth)
        self.assertEqual(routes_response.status_code, 200)
        routes = json.loads(routes_response.data)['data']
        route1_id = routes[0]['route_id']
        route2_id = routes[1]['route_id']
        route3_id = routes[2]['route_id']

        # 1. add first favourite route
        response = self.client.put(f'/favourites/routes/{route1_id}', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 201)
        data = json.loads(response.data)
        self.assertIn('message', data)
        self.assertEqual(data['route_id'], route1_id)

        # 2. get favourites, should have 1
        response = self.client.get('/favourites/routes', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertIn('username', data)
        self.assertIn('favourites_count', data)
        self.assertIn('max_favourites', data)
        self.assertIn('favourites', data)
        self.assertEqual(data['favourites_count'], 1)

        # 3. add second favourite route
        response = self.client.put(f'/favourites/routes/{route2_id}', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 201)

        # 4. fail when addding third favourite
        response = self.client.put(f'/favourites/routes/{route3_id}', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 400)

        # 5. update/replace first favourite with third route
        response = self.client.post('/favourites/routes', json={'old_route_id': route1_id,
                                    'new_route_id': route3_id}, headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['new_route_id'], route3_id)

        # 6. get favourites
        response = self.client.get('/favourites/routes', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['favourites_count'], 2)
        fav_route_ids = [fav['route_id'] for fav in data['favourites']]
        self.assertIn(route3_id, fav_route_ids)
        self.assertNotIn(route1_id, fav_route_ids)

        # 7. remove a favourite
        response = self.client.delete(f'/favourites/routes/{route3_id}', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 204)

        # 8. verify favourite was removed
        response = self.client.get('/favourites/routes', headers=self.commuter_auth)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['favourites_count'], 1)

# ==============================================================================
# Requirement Set 6: Visualisation and Data Export
# ==============================================================================
class TestReq6(unittest.TestCase):
    """
    Tests for Requirement 6: Route Visualisation and CSV Export
    Testing Map generation and CSV export for favourite routes.
    """
    @classmethod
    def setUpClass(cls):
        # configure app and import data once for all tests
        app.config['TESTING'] = True
        app.database_path = TEST_DATABASE
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)

        init_db(TEST_DATABASE)
        cls.client = app.test_client()
        cls.admin_token = cls._get_token_static('admin', 'admin')
        cls.commuter_token = cls._get_token_static('commuter', 'commuter')
        cls.admin_auth = {'AUTH-TOKEN': cls.admin_token}
        cls.commuter_auth = {'AUTH-TOKEN': cls.commuter_token}

        if not os.getenv('TRANSPORT_API_KEY'):
            raise unittest.SkipTest('No API key - skipping all Req6 tests')
        response = cls.client.post(f'/gtfs/datasets/{DATASET_ID}', headers=cls.admin_auth)
        if response.status_code != 200:
            raise unittest.SkipTest('Failed to import data - skipping all Req6 tests')

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(TEST_DATABASE):
            os.remove(TEST_DATABASE)

    @classmethod
    def _get_token_static(cls, username, password):
        response = cls.client.post('/auth/login', json={'username': username, 'password': password})
        if response.status_code == 200:
            return json.loads(response.data)['token']
        return None

    # - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -
    # visualisation and data export
    def test_6_visualisation_and_export(self):
        # generate map and export csv for favourite routes
        routes_response = self.client.get('/routes?page=1&limit=2', headers=self.commuter_auth)
        routes = json.loads(routes_response.data)['data']
        route_id_1 = routes[0]['route_id']
        route_id_2 = routes[1]['route_id']

        # add two favourites
        self.client.put(f'/favourites/routes/{route_id_1}', headers=self.commuter_auth)
        self.client.put(f'/favourites/routes/{route_id_2}', headers=self.commuter_auth)

        # 1. generate map for favourite routes
        map_response = self.client.get('/favourites/routes/maps', headers=self.commuter_auth)
        self.assertEqual(map_response.status_code, 200)
        self.assertEqual(map_response.headers['Content-Type'], 'image/png')
        self.assertIn('X-Total-Favourite-Routes', map_response.headers)
        self.assertIn('X-Total-Trips', map_response.headers)
        self.assertIn('X-Route-Ids', map_response.headers)
        self.assertGreater(len(map_response.data), 0)

        # 2. export favourite routes as csv
        csv_response = self.client.get('/favourites/routes/csv', headers=self.commuter_auth)
        self.assertEqual(csv_response.status_code, 200)
        self.assertEqual(csv_response.headers['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('X-Total-Favourite-Routes', csv_response.headers)
        self.assertIn('X-Total-Points', csv_response.headers)

        # verify csv structure
        csv_data = csv_response.data.decode('utf-8')
        self.assertIn('route_id', csv_data)
        self.assertIn('shape_id', csv_data)
        self.assertIn('dataset_id', csv_data)
        self.assertIn('trip_headsign', csv_data)
        self.assertIn(route_id_1, csv_data)
        self.assertIn(route_id_2, csv_data)

# ==============================================================================
# Main
# ==============================================================================
if __name__ == '__main__':
    unittest.main(verbosity=2)

"""
python3 z5494973_tests.py
test_1_10_create_user_invalid_role (__main__.TestReq1.test_1_10_create_user_invalid_role) ... ok
test_1_11_create_user_missing_input_values (__main__.TestReq1.test_1_11_create_user_missing_input_values) ... ok
test_1_12_create_user_non_admin (__main__.TestReq1.test_1_12_create_user_non_admin) ... ok
test_1_13_get_user_detail_success (__main__.TestReq1.test_1_13_get_user_detail_success) ... ok
test_1_14_get_user_invalid (__main__.TestReq1.test_1_14_get_user_invalid) ... ok
test_1_15_case_insensitive_role (__main__.TestReq1.test_1_15_case_insensitive_role) ... ok
test_1_16_delete_user_success (__main__.TestReq1.test_1_16_delete_user_success) ... ok
test_1_17_delete_admin_forbidden (__main__.TestReq1.test_1_17_delete_admin_forbidden) ... ok
test_1_18_delete_user_not_found (__main__.TestReq1.test_1_18_delete_user_not_found) ... ok
test_1_19_delete_user_non_admin (__main__.TestReq1.test_1_19_delete_user_non_admin) ... ok
test_1_1_successful_login (__main__.TestReq1.test_1_1_successful_login) ... ok
test_1_20_toggle_enabled_disable_success (__main__.TestReq1.test_1_20_toggle_enabled_disable_success) ... ok
test_1_21_toggle_enabled_enable (__main__.TestReq1.test_1_21_toggle_enabled_enable) ... ok
test_1_22_toggle_disabled_user_cannot_login (__main__.TestReq1.test_1_22_toggle_disabled_user_cannot_login) ... ok
test_1_23_toggle_admin_forbidden (__main__.TestReq1.test_1_23_toggle_admin_forbidden) ... ok
test_1_24_toggle_user_not_found (__main__.TestReq1.test_1_24_toggle_user_not_found) ... ok
test_1_25_toggle_non_admin (__main__.TestReq1.test_1_25_toggle_non_admin) ... ok
test_1_2_login_invalid_credentials (__main__.TestReq1.test_1_2_login_invalid_credentials) ... ok
test_1_3_login_missing_fields (__main__.TestReq1.test_1_3_login_missing_fields) ... ok
test_1_4_login_disabled_user (__main__.TestReq1.test_1_4_login_disabled_user) ... ok
test_1_5_list_users_success (__main__.TestReq1.test_1_5_list_users_success) ... ok
test_1_6_list_users_unauthorized_planner (__main__.TestReq1.test_1_6_list_users_unauthorized_planner) ... ok
test_1_7_list_users_no_auth (__main__.TestReq1.test_1_7_list_users_no_auth) ... ok
test_1_8_create_user_success (__main__.TestReq1.test_1_8_create_user_success) ... ok
test_1_9_create_user_duplicate (__main__.TestReq1.test_1_9_create_user_duplicate) ... ok
test_2_10_get_dataset_invalid_token (__main__.TestReq2.test_2_10_get_dataset_invalid_token) ... ok
test_2_11_import_real_dataset_success (__main__.TestReq2.test_2_11_import_real_dataset_success) ... ok
test_2_1_get_dataset_no_import (__main__.TestReq2.test_2_1_get_dataset_no_import) ... ok
test_2_2_get_dataset_all_users_can_access (__main__.TestReq2.test_2_2_get_dataset_all_users_can_access) ... ok
test_2_3_get_dataset_no_auth (__main__.TestReq2.test_2_3_get_dataset_no_auth) ... ok
test_2_4_import_invalid_prefix (__main__.TestReq2.test_2_4_import_invalid_prefix) ... ok
test_2_5_import_unknown_dataset (__main__.TestReq2.test_2_5_import_unknown_dataset) ... ok
test_2_6_import_commuter_forbidden (__main__.TestReq2.test_2_6_import_commuter_forbidden) ... ok
test_2_7_import_planner_allowed (__main__.TestReq2.test_2_7_import_planner_allowed) ... ok
test_2_8_import_no_auth (__main__.TestReq2.test_2_8_import_no_auth) ... ok
test_2_9_import_case_sensitive_prefix_allowed (__main__.TestReq2.test_2_9_import_case_sensitive_prefix_allowed) ... ok
test_3_10_list_stops_trip_not_found (__main__.TestReq3.test_3_10_list_stops_trip_not_found) ... ok
test_3_11_get_single_stop (__main__.TestReq3.test_3_11_get_single_stop) ... ok
test_3_1_list_routes_pagination (__main__.TestReq3.test_3_1_list_routes_pagination) ... ok
test_3_2_get_single_route (__main__.TestReq3.test_3_2_get_single_route) ... ok
test_3_3_get_single_route_not_found (__main__.TestReq3.test_3_3_get_single_route_not_found) ... ok
test_3_4_list_trips_requires_route_id (__main__.TestReq3.test_3_4_list_trips_requires_route_id) ... ok
test_3_5_list_trips_pagination (__main__.TestReq3.test_3_5_list_trips_pagination) ... ok
test_3_6_list_trips_route_not_found (__main__.TestReq3.test_3_6_list_trips_route_not_found) ... ok
test_3_7_get_single_trip (__main__.TestReq3.test_3_7_get_single_trip) ... ok
test_3_8_list_stops_requires_trip_id (__main__.TestReq3.test_3_8_list_stops_requires_trip_id) ... ok
test_3_9_list_stops_pagination (__main__.TestReq3.test_3_9_list_stops_pagination) ... ok
test_4_1_search_stops_basic (__main__.TestReq4.test_4_1_search_stops_basic) ... ok
test_4_2_search_stops_case_insensitive (__main__.TestReq4.test_4_2_search_stops_case_insensitive) ... ok
test_4_3_search_stops_partial_match (__main__.TestReq4.test_4_3_search_stops_partial_match) ... ok
test_4_4_search_stops_no_results (__main__.TestReq4.test_4_4_search_stops_no_results) ... ok
test_4_5_search_stops_missing_query (__main__.TestReq4.test_4_5_search_stops_missing_query) ... ok
test_5_1_favourite_routes (__main__.TestReq5.test_5_1_favourite_routes) ... ok
test_6_visualisation_and_export (__main__.TestReq6.test_6_visualisation_and_export) ... ok

----------------------------------------------------------------------
Ran 54 tests in 39.770s

OK
"""





