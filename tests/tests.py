from datetime import datetime, timedelta
from django.test import Client, override_settings, TestCase
from django.contrib.auth import get_user_model
from django.conf import settings
from django.urls import reverse
from unittest.mock import patch, MagicMock


class CustomTestCase(TestCase):
    databases = '__all__'

    @classmethod
    def setUp(self):
        self.testuser = get_user_model().objects.create_user(
            username=settings.TESTS_USER,
            password='userpassword')
        self.testadmin = get_user_model().objects.create_superuser(
            username=settings.TESTS_ADMIN,
            password='adminpassword')

        self.user_client = Client()
        self.user_client.login(username=settings.TESTS_USER, password='userpassword')

        self.admin_client = Client()
        self.admin_client.login(username=settings.TESTS_ADMIN, password='adminpassword')

    def assertJSONKeys(self, response, keys):
        self.assertEqual(set(response.json().keys()), set(keys))


class OAuth2JWTAuthTestCase(TestCase):
    databases = '__all__'

    @override_settings(
        JWT_OAUTH2_AUTH_ENABLED=True,
        JWT_OAUTH2_PROVIDER_URL='https://idp.example.com',
        JWT_OAUTH2_CLIENT_ID='test-client-id',
        JWT_OAUTH2_CLIENT_SECRET='test-client-secret',
        JWT_OAUTH2_VERIFY_SIGNATURE=False,
    )
    def test_login_redirect(self):
        client = Client()
        response = client.get(reverse('oauth2_jwt_login'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('https://idp.example.com/oauth2/authorize/'))
        self.assertIn('client_id=test-client-id', response['Location'])
        self.assertIn('response_type=code', response['Location'])

    @override_settings(
        JWT_OAUTH2_AUTH_ENABLED=True,
        JWT_OAUTH2_PROVIDER_URL='https://idp.example.com',
        JWT_OAUTH2_CLIENT_ID='test-client-id',
        JWT_OAUTH2_CLIENT_SECRET='test-client-secret',
        JWT_OAUTH2_VERIFY_SIGNATURE=False,
        JWT_OAUTH2_STAFF_ATTRIBUTES=[('administrator', True)],
        AUTHENTICATION_BACKENDS=['userportal.authentication.staffOAuth2JWTBackend'] + settings.AUTHENTICATION_BACKENDS,
    )
    @patch('requests.post')
    @patch('jwt.decode')
    def test_callback_success(self, mock_jwt_decode, mock_post):
        # Mock requests.post for token exchange
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'access_token': 'fake-jwt-token'}
        mock_post.return_value = mock_response

        # Mock jwt.decode for payload extraction
        mock_jwt_decode.return_value = {
            'username': 'oauth2user',
            'email': 'oauth2user@example.com',
            'given_name': 'OAuth2',
            'family_name': 'User',
            'administrator': True,
            'superuser': False,
        }

        # Set session state
        client = Client()
        session = client.session
        session['oauth2_jwt_state'] = 'teststate'
        session.save()

        response = client.get(reverse('oauth2_jwt_callback'), {'state': 'teststate', 'code': 'testcode'})

        # Verify redirect to home
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/')

        # Verify user was created
        User = get_user_model()
        user = User.objects.get(username='oauth2user')
        self.assertEqual(user.email, 'oauth2user@example.com')
        self.assertEqual(user.first_name, 'OAuth2')
        self.assertEqual(user.last_name, 'User')
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)


class ParseStartEndTestCase(CustomTestCase):
    # The tests use the public lustre mdt graph endpoint, which is
    # only decorated with parse_start_end. The Prometheus client is
    # mocked, so the tests check the window and the step that the
    # view hands to Prometheus.

    @patch('pages.views.prom')
    def test_clamps_explicit_start(self, mock_prom):
        # A user supplied ?start can be any timestamp. The window
        # handed to Prometheus must not span more than 30 days.
        end = int(datetime.now().timestamp())
        start = end - 60 * 86400
        response = self.client.get('/filesystems/graph/lustre/fs1/mdt.json', {
            'start': start, 'end': end})
        self.assertEqual(response.status_code, 200)
        args, kwargs = mock_prom.query_prometheus_multiple.call_args
        self.assertLessEqual(
            kwargs['end'] - args[1], timedelta(days=30))

    @patch('pages.views.prom')
    def test_clamps_explicit_delta(self, mock_prom):
        # A user supplied ?delta is in seconds and is not bounded
        # otherwise. The window must not span more than 30 days.
        response = self.client.get('/filesystems/graph/lustre/fs1/mdt.json', {
            'delta': 10 ** 10})
        self.assertEqual(response.status_code, 200)
        args, kwargs = mock_prom.query_prometheus_multiple.call_args
        self.assertLessEqual(
            kwargs['end'] - args[1], timedelta(days=30))

    @patch('pages.views.prom')
    def test_mdt_uses_request_step(self, mock_prom):
        # The view must send the computed request.step instead of
        # the query default, otherwise a long window would produce
        # millions of samples.
        response = self.client.get('/filesystems/graph/lustre/fs1/mdt.json', {
            'delta': 10 ** 10})
        self.assertEqual(response.status_code, 200)
        args, kwargs = mock_prom.query_prometheus_multiple.call_args
        # clamped 30 days window -> step = 30*86400/500
        self.assertEqual(kwargs['step'], 5184)
        self.assertLessEqual(kwargs['end'] - args[1], timedelta(days=30))

    @patch('pages.views.prom')
    def test_keeps_short_explicit_window(self, mock_prom):
        # A user supplied window of 30 days or less is not modified.
        end = int(datetime.now().timestamp())
        start = end - 10 * 86400
        response = self.client.get('/filesystems/graph/lustre/fs1/mdt.json', {
            'start': start, 'end': end})
        self.assertEqual(response.status_code, 200)
        args, kwargs = mock_prom.query_prometheus_multiple.call_args
        # 10 days window -> step = 10*86400/500
        self.assertEqual(kwargs['step'], 1728)
        self.assertEqual(kwargs['end'] - args[1], timedelta(days=10))

    @patch('pages.views.prom')
    def test_keeps_code_default_window(self, mock_prom):
        # No user supplied parameters: the view default (1 day) must
        # not be clamped, the same way the 90 day defaults of the
        # account priority and quota graphs must stay unchanged.
        response = self.client.get('/filesystems/graph/lustre/fs1/mdt.json')
        self.assertEqual(response.status_code, 200)
        args, kwargs = mock_prom.query_prometheus_multiple.call_args
        # 1 day window: 86400/500 = 172 is below the exporter
        # minimum (2 * sampling rate), so the step is the minimum
        self.assertEqual(kwargs['step'], 180)
