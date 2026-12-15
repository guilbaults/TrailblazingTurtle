import json
from datetime import datetime, timedelta

from django.test import Client, override_settings, RequestFactory, SimpleTestCase, TestCase
from django.contrib.auth import get_user_model
from django.conf import settings
from django.urls import reverse
from unittest.mock import patch, MagicMock
from prometheus_api_client.exceptions import PrometheusApiClientException
from requests.exceptions import ConnectionError
from urllib3.util.retry import Retry

from userportal.common import Prometheus
from userportal.exceptions import PrometheusUnavailable
from userportal.logging_filters import SkipHandledPrometheusUnavailable
from userportal.middleware import PrometheusUnavailableMiddleware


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


class PrometheusFailureTestCase(SimpleTestCase):
    @patch('userportal.common.PrometheusConnect')
    def test_connection_failure_is_wrapped(self, prometheus_connect):
        prometheus_connect.return_value.custom_query_range.side_effect = ConnectionError('Connection refused')
        prometheus = Prometheus({'url': 'http://prometheus:9090', 'headers': {}})

        with self.assertRaises(PrometheusUnavailable):
            prometheus.query_prometheus_multiple('up', MagicMock(), MagicMock())

        call_kwargs = prometheus_connect.call_args.kwargs
        self.assertEqual(call_kwargs['url'], 'http://prometheus:9090')
        self.assertEqual(call_kwargs['headers'], {})
        self.assertEqual(call_kwargs['timeout'], 5)
        self.assertIsInstance(call_kwargs['retry'], Retry)
        self.assertEqual(call_kwargs['retry'].total, 0)

    @patch('userportal.common.PrometheusConnect')
    def test_server_error_is_wrapped(self, prometheus_connect):
        prometheus_connect.return_value.custom_query.side_effect = PrometheusApiClientException(
            "HTTP Status Code 503 (b'Service Unavailable')"
        )
        prometheus = Prometheus({'url': 'http://prometheus:9090', 'headers': {}})

        with self.assertRaises(PrometheusUnavailable) as raised:
            prometheus.query_last('up')

        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(str(raised.exception), "Prometheus instant query failed")

    @patch('userportal.common.PrometheusConnect')
    def test_client_error_is_not_wrapped(self, prometheus_connect):
        prometheus_connect.return_value.custom_query_range.side_effect = PrometheusApiClientException(
            "HTTP Status Code 400 (b'Bad Request')"
        )
        prometheus = Prometheus({'url': 'http://prometheus:9090', 'headers': {}})

        with self.assertRaises(PrometheusApiClientException):
            prometheus.query_prometheus_multiple('invalid query', MagicMock(), MagicMock())

    def test_json_request_gets_service_unavailable_response(self):
        request = RequestFactory().get('/logins/graph/load/login1.json')
        middleware = PrometheusUnavailableMiddleware(lambda request: None)

        response = middleware.process_exception(
            request,
            PrometheusUnavailable('Prometheus range query failed'),
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(json.loads(response.content), {'error': 'Metrics are temporarily unavailable'})
        self.assertEqual(response['Retry-After'], '30')
        self.assertTrue(request.prometheus_unavailable)

    @patch('userportal.middleware._', return_value='Les métriques sont temporairement indisponibles')
    def test_service_unavailable_response_is_translated(self, gettext):
        request = RequestFactory().get('/logins/graph/load/login1.json')
        middleware = PrometheusUnavailableMiddleware(lambda request: None)

        response = middleware.process_exception(
            request,
            PrometheusUnavailable('Prometheus range query failed'),
        )

        self.assertEqual(
            json.loads(response.content),
            {'error': 'Les métriques sont temporairement indisponibles'},
        )
        gettext.assert_called_once_with('Metrics are temporarily unavailable')

    def test_duplicate_django_request_log_is_filtered(self):
        request = RequestFactory().get('/logins/graph/load/login1.json')
        request.prometheus_unavailable = True
        record = MagicMock(status_code=503, request=request)

        self.assertFalse(SkipHandledPrometheusUnavailable().filter(record))

    def test_html_request_gets_plain_text_response(self):
        request = RequestFactory().get('/secure/jobstats/user01/')
        middleware = PrometheusUnavailableMiddleware(lambda request: None)

        response = middleware.process_exception(
            request,
            PrometheusUnavailable('Prometheus instant query failed'),
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response['Content-Type'], 'text/plain')
        self.assertEqual(response.content, b'Metrics are temporarily unavailable')
        self.assertEqual(response['Retry-After'], '30')

    def test_accept_json_header_gets_json_response(self):
        request = RequestFactory().get('/secure/jobstats/user01/', HTTP_ACCEPT='application/json')
        middleware = PrometheusUnavailableMiddleware(lambda request: None)

        response = middleware.process_exception(
            request,
            PrometheusUnavailable('Prometheus instant query failed'),
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response['Content-Type'].startswith('application/json'), True)
        self.assertEqual(json.loads(response.content), {'error': 'Metrics are temporarily unavailable'})
        self.assertEqual(response['Retry-After'], '30')

    def test_other_exceptions_are_passed_through(self):
        request = RequestFactory().get('/logins/graph/load/login1.json')
        middleware = PrometheusUnavailableMiddleware(lambda request: None)

        self.assertIsNone(middleware.process_exception(request, ValueError('boom')))
        self.assertFalse(hasattr(request, 'prometheus_unavailable'))

    def test_http_500_and_502_are_wrapped(self):
        for status in (500, 502):
            with self.subTest(status=status):
                prometheus_connect = MagicMock()
                prometheus_connect.custom_query.side_effect = PrometheusApiClientException(
                    "HTTP Status Code {} (b'x')".format(status))
                prometheus = Prometheus.__new__(Prometheus)
                prometheus.prom = prometheus_connect

                with self.assertRaises(PrometheusUnavailable) as raised:
                    prometheus.query_last('up')

                self.assertEqual(raised.exception.status_code, status)

    def test_http_404_is_not_wrapped(self):
        prometheus_connect = MagicMock()
        prometheus_connect.custom_query.side_effect = PrometheusApiClientException(
            "HTTP Status Code 404 (b'Not Found')")
        prometheus = Prometheus.__new__(Prometheus)
        prometheus.prom = prometheus_connect

        with self.assertRaises(PrometheusApiClientException):
            prometheus.query_last('up')

    def test_warning_log_includes_cause_and_status(self):
        request = RequestFactory().get('/logins/graph/load/login1.json')
        exception = PrometheusUnavailable('Prometheus range query failed', status_code=503)
        exception.__cause__ = PrometheusApiClientException("HTTP Status Code 503 (b'Service Unavailable')")
        middleware = PrometheusUnavailableMiddleware(lambda request: None)

        with self.assertLogs('userportal.middleware', level='WARNING') as logs:
            middleware.process_exception(request, exception)

        self.assertIn('/logins/graph/load/login1.json', logs.output[0])
        self.assertIn('PrometheusApiClientException', logs.output[0])
        self.assertIn('HTTP 503', logs.output[0])


class PrometheusUnavailableViewTestCase(CustomTestCase):
    # Real requests through the full stack while Prometheus is down:
    # the view raises PrometheusUnavailable, the middleware installed
    # in MIDDLEWARE turns it into a controlled 503.

    def test_json_graph_endpoint_returns_503(self):
        with patch('userportal.common.PrometheusConnect.custom_query',
                   side_effect=ConnectionError('Connection refused')), \
             patch('userportal.common.PrometheusConnect.custom_query_range',
                   side_effect=ConnectionError('Connection refused')):
            response = self.client.get('/filesystems/graph/lustre/fs1/mdt.json')

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'error': 'Metrics are temporarily unavailable'})
        self.assertEqual(response['Retry-After'], '30')

    def test_html_page_returns_503_plain_text(self):
        with patch('userportal.common.PrometheusConnect.custom_query',
                   side_effect=ConnectionError('Connection refused')), \
             patch('userportal.common.PrometheusConnect.custom_query_range',
                   side_effect=ConnectionError('Connection refused')):
            response = self.user_client.get('/secure/jobstats/{}/'.format(settings.TESTS_USER))

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response['Content-Type'], 'text/plain')
        self.assertEqual(response['Retry-After'], '30')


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


class SchedulerOnlineCpuTestCase(SimpleTestCase):
    def _mock_prom_cpu(self, mock_prom, online_series=None):
        ts = [datetime(2026, 12, 15, 12, 0, 0), datetime(2026, 12, 15, 12, 1, 0)]
        mock_prom.get_filter.return_value = "cluster='testcluster'"
        mock_prom.query_prometheus.side_effect = [
            (ts, [10.0, 12.0]),   # Used
            (ts, [16.0, 16.0]),   # Allocated
            (ts, [128.0, 128.0]),  # Usable
            (ts, [128.0, 128.0]),  # Total
        ]
        if online_series is None:
            online_series = [{'metric': {}, 'x': ts, 'y': [32.0, 32.0]}]
        mock_prom.query_prometheus_multiple.return_value = online_series

    @override_settings(
        EXPORTER_INSTALLED=['slurm_exporter', 'node_exporter'],
        PROM_NODE_HOSTNAME_LABEL='instance',
        HOSTNAME_DOMAIN='',
    )
    @patch('pages.views.prom')
    def test_cpu_graph_includes_online_series(self, mock_prom):
        self._mock_prom_cpu(mock_prom)
        response = self.client.get('/scheduler/graph/allocated_cpu.json?delta=3600')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        names = [series['name'] for series in payload['data']]
        self.assertEqual(names, ['Used', 'Allocated', 'Usable', 'Online', 'Total'])
        online = payload['data'][3]
        self.assertEqual(online['y'], [32.0, 32.0])

        query = mock_prom.query_prometheus_multiple.call_args[0][0]
        self.assertIn('node_cpu_seconds_total{mode="idle", cluster=\'testcluster\'}', query)
        self.assertIn('slurm_node_state_info{state!~".*~", cluster=\'testcluster\'}', query)
        self.assertIn('"^([^.:]+).*"', query)
        self.assertIn('or (count(slurm_node_state_info{ cluster=\'testcluster\' }) * 0)', query)

    @override_settings(
        EXPORTER_INSTALLED=['slurm_exporter', 'node_exporter'],
        PROM_NODE_HOSTNAME_LABEL='instance',
        HOSTNAME_DOMAIN='.int.archimedes.c3.ca',
    )
    @patch('pages.views.prom')
    def test_cpu_graph_online_escapes_hostname_domain(self, mock_prom):
        self._mock_prom_cpu(mock_prom)
        response = self.client.get('/scheduler/graph/allocated_cpu.json?delta=3600')
        self.assertEqual(response.status_code, 200)
        query = mock_prom.query_prometheus_multiple.call_args[0][0]
        self.assertIn(r'"^([^:]+?)(?:\\.int\\.archimedes\\.c3\\.ca)?(?::.*)?$"', query)

    @override_settings(
        EXPORTER_INSTALLED=['slurm_exporter', 'node_exporter'],
        PROM_NODE_HOSTNAME_LABEL='instance',
        HOSTNAME_DOMAIN='',
    )
    @patch('pages.views.prom')
    def test_cpu_graph_omits_online_when_empty(self, mock_prom):
        self._mock_prom_cpu(mock_prom, online_series=[])
        response = self.client.get('/scheduler/graph/allocated_cpu.json?delta=3600')
        self.assertEqual(response.status_code, 200)
        names = [series['name'] for series in response.json()['data']]
        self.assertEqual(names, ['Used', 'Allocated', 'Usable', 'Total'])

    @override_settings(
        EXPORTER_INSTALLED=['slurm_exporter'],
        PROM_NODE_HOSTNAME_LABEL='instance',
        HOSTNAME_DOMAIN='',
    )
    @patch('pages.views.prom')
    def test_cpu_graph_skips_online_without_node_exporter(self, mock_prom):
        self._mock_prom_cpu(mock_prom)
        response = self.client.get('/scheduler/graph/allocated_cpu.json?delta=3600')
        self.assertEqual(response.status_code, 200)
        mock_prom.query_prometheus_multiple.assert_not_called()
        names = [series['name'] for series in response.json()['data']]
        self.assertEqual(names, ['Used', 'Allocated', 'Usable', 'Total'])

    @override_settings(
        EXPORTER_INSTALLED=['slurm_exporter', 'node_exporter'],
        PROM_NODE_HOSTNAME_LABEL='instance',
        HOSTNAME_DOMAIN='',
    )
    @patch('pages.views.prom')
    def test_gpu_graph_does_not_query_online(self, mock_prom):
        ts = [datetime(2026, 12, 15, 12, 0, 0), datetime(2026, 12, 15, 12, 1, 0)]
        mock_prom.get_filter.return_value = "cluster='testcluster'"
        mock_prom.query_prometheus.side_effect = [
            (ts, [1.0, 2.0]),  # Used
            (ts, [2.0, 2.0]),  # Allocated
            (ts, [8.0, 8.0]),  # Usable
            (ts, [2.0, 2.0]),  # Active GPUs
            (ts, [8.0, 8.0]),  # Total
        ]
        response = self.client.get('/scheduler/graph/allocated_gpu.json?delta=3600')
        self.assertEqual(response.status_code, 200)
        mock_prom.query_prometheus_multiple.assert_not_called()
        names = [series['name'] for series in response.json()['data']]
        self.assertEqual(names, ['Used', 'Allocated', 'Usable', 'Active GPUs', 'Total'])
