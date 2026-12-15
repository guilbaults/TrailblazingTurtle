import json

import os
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch
from requests.exceptions import ConnectionError

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from tests.tests import CustomTestCase
from jobstats.models import JobScript
from jobstats.views import GPU_IDLE_POWER
from tokens.models import AuthToken
from slurm.models import AssocTable, JobTable
from userportal.common import username_to_uid


def make_token(user, **kwargs):
    """Create a token, return the raw key (it is only available at creation time)"""
    _, key = AuthToken.objects.create(user=user, **kwargs)
    return key


class JobstatsTestCase(CustomTestCase):
    def test_anonymous_user(self):
        # A anonymous user should be redirected to login page
        response = self.client.get('/secure/jobstats/{user}/'.format(
            user=settings.TESTS_JOBSTATS[0][0]))
        self.assertEqual(response.status_code, 302)
        response = self.client.get('/secure/jobstats/{user}/{jobid}/'.format(
            user=settings.TESTS_JOBSTATS[0][0],
            jobid=settings.TESTS_JOBSTATS[0][1]))
        self.assertEqual(response.status_code, 302)

    def test_user_jobstats_redirect(self):
        # Should redirect to the user own jobstats page
        response = self.user_client.get('/secure/jobstats/')
        self.assertRedirects(response, '/secure/jobstats/{user}/'.format(
            user=settings.TESTS_USER))

    def test_user_jobstats(self):
        # A user can see only his jobstats
        response = self.user_client.get('/secure/jobstats/{user}/'.format(
            user=settings.TESTS_USER))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Internal notes')
        self.assertContains(response, 'Your current use')
        self.assertContains(response, 'Your jobs')

    def test_admin_jobstats(self):
        # A admin user can see all jobstats
        response = self.admin_client.get('/secure/jobstats/{user}/'.format(
            user=settings.TESTS_USER))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Internal notes')

    def test_user_jobstats_graph(self):
        for graph_type in ['cpu', 'mem', 'lustre_mdt', 'lustre_ost']:
            response = self.user_client.get('/secure/jobstats/{user}/graph/{graph_type}.json'.format(
                user=settings.TESTS_USER,
                graph_type=graph_type))
            self.assertEqual(response.status_code, 200)
            self.assertJSONKeys(response, ['data', 'layout'])

    def test_user_jobstats_job_table(self):
        response = self.user_client.get('/api/jobs/?format=datatables&username={user}'.format(
            user=settings.TESTS_USER))
        self.assertEqual(response.status_code, 200)
        self.assertJSONKeys(response, ['draw', 'recordsTotal', 'recordsFiltered', 'data'])

    def test_user_jobstats_job_graph(self):
        for job in settings.TESTS_JOBSTATS:
            for graph_type in [
                'cpu', 'mem', 'lustre_mdt', 'lustre_ost',
                'infiniband_bdw', 'disk_iops', 'disk_bdw', 'disk_used', 'power',
                'gpu_power', 'gpu_memory', 'gpu_utilization',
                'gpu_memory_utilization', 'gpu_pcie', 'gpu_nvlink'
            ]:
                response = self.user_client.get('/secure/jobstats/{user}/{jobid}/graph/{graph_type}.json?step=120'.format(
                    user=job[0],
                    jobid=job[1],
                    graph_type=graph_type))
                self.assertEqual(response.status_code, 200)
                # some views also return a 'config' key for the plotly
                # pan/zoom, so only check for the mandatory keys
                json = response.json()
                self.assertIn('data', json)
                self.assertIn('layout', json)

    def test_job_graph_ipc_access_control(self):
        # Anonymous access to the IPC graph is redirected to login
        response = self.client.get('/secure/jobstats/{user}/{jobid}/graph/ipc.json'.format(
            user=settings.TESTS_JOBSTATS[0][0],
            jobid=settings.TESTS_JOBSTATS[0][1]))
        self.assertEqual(response.status_code, 302)
        # The user can see the IPC graph of his own job
        response = self.user_client.get('/secure/jobstats/{user}/{jobid}/graph/ipc.json'.format(
            user=settings.TESTS_JOBSTATS[0][0],
            jobid=settings.TESTS_JOBSTATS[0][1]))
        self.assertEqual(response.status_code, 200)
        self.assertJSONKeys(response, ['data', 'layout', 'config'])
        # A staff user can see the IPC graph of any job
        response = self.admin_client.get('/secure/jobstats/{user}/{jobid}/graph/ipc.json'.format(
            user=settings.TESTS_JOBSTATS[0][0],
            jobid=settings.TESTS_JOBSTATS[0][1]))
        self.assertEqual(response.status_code, 200)

    def test_job_graph_ipc_other_user_forbidden(self):
        # A user cannot see the IPC graph of another user's job
        User = get_user_model()
        User.objects.create_user(username='otheruser', password='otherpassword')
        client = Client()
        client.login(username='otheruser', password='otherpassword')
        response = client.get('/secure/jobstats/{user}/{jobid}/graph/ipc.json'.format(
            user=settings.TESTS_JOBSTATS[0][0],
            jobid=settings.TESTS_JOBSTATS[0][1]))
        self.assertEqual(response.status_code, 403)

    def test_user_jobstats_table_escapes_job_name(self):
        # The job name comes from the slurm database and is inserted
        # into the page by JavaScript. The render callback must
        # HTML-escape it, otherwise a job name like '<script>...'
        # would run in the browser.
        response = self.user_client.get('/secure/jobstats/{user}/'.format(
            user=settings.TESTS_USER))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "return $('<div>').text(row.job_name).html();")

    def test_user_jobstats_job_cost(self):
        for job in settings.TESTS_JOBSTATS:
            response = self.user_client.get('/secure/jobstats/{user}/{jobid}/value/cost.json'.format(
                user=job[0],
                jobid=job[1]))
            self.assertEqual(response.status_code, 200)
            self.assertJSONKeys(response, [
                'kwh', 'cloud_cost_dollar',
                'co2_emissions_kg', 'cooling_cost_dollar', 'amortization_years',
                'electric_car_range_km', 'hardware_cost_dollar', 'electricity_cost_dollar'
            ])

    def test_user_other_jobstats(self):
        # A user cannot see other user jobstats
        response = self.user_client.get('/secure/jobstats/{user}/'.format(
            user=settings.TESTS_ADMIN))
        self.assertEqual(response.status_code, 403)

    def test_user_jobstats_job(self):
        for job in settings.TESTS_JOBSTATS:
            response = self.user_client.get('/secure/jobstats/{user}/{jobid}/'.format(
                user=job[0],
                jobid=job[1]))
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, 'Internal notes')
            self.assertContains(response, 'Details on job')
            self.assertContains(response, '({jobid})'.format(jobid=job[1]))
            self.assertContains(response, 'Submitted job script is not available')

    def test_user_jobstats_jobscript(self):
        job = settings.TESTS_JOBSTATS[0]
        jobscript = JobScript(
            id_job=job[1],
            submit_script="""#!/bin/bash
echo 'Hello World!'
sleep 60
echo 'Bye World!'"""
        )
        jobscript.save()

        response = self.user_client.get('/secure/jobstats/{user}/{jobid}/'.format(
            user=job[0],
            jobid=job[1]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Submitted job script is not available')
        self.assertContains(response, 'Hello World!')
        self.assertContains(response, 'Line 3: sleep command is used')

    def test_api_jobscript_post_with_admin_generated_token(self):
        # A token generated from the Django admin has no expiry date,
        # so it never expires: a staff user posts a jobscript to the
        # API with it
        job = settings.TESTS_JOBSTATS[0]
        post = {'id_job': job[1], 'submit_script': "#!/bin/bash\necho 'Hello World!'"}
        # Only an admin can post a jobscript: an anonymous client is
        # rejected, and a regular user's token is forbidden
        response = self.client.post('/api/jobscripts/', post)
        self.assertEqual(response.status_code, 401)
        user_token = make_token(self.testuser)
        response = self.client.post('/api/jobscripts/', post,
                                    HTTP_AUTHORIZATION='Token {}'.format(user_token))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(JobScript.objects.filter(id_job=job[1]).exists())
        admin_token = make_token(self.testadmin)
        response = self.client.post('/api/jobscripts/', post,
                                    HTTP_AUTHORIZATION='Token {}'.format(admin_token))
        self.assertEqual(response.status_code, 201)
        jobscript = JobScript.objects.get(id_job=job[1])
        self.assertEqual(jobscript.submit_script, "#!/bin/bash\necho 'Hello World!'")

    def test_user_jobstats_job_range_too_large(self):
        # A range of job ids wider than the limit is rejected
        response = self.user_client.get('/secure/jobstats/{user}/1-999999999999/'.format(
            user=settings.TESTS_USER))
        self.assertEqual(response.status_code, 404)


class McpRequestMixin:
    """Helpers to send JSON-RPC 2.0 requests to the MCP endpoint"""

    def mcp_post(self, client, token, method, params=None):
        payload = {'jsonrpc': '2.0', 'id': 1, 'method': method}
        if params is not None:
            payload['params'] = params
        return client.post(
            '/mcp/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION='Token {}'.format(token))

    def mcp_tool_call(self, client, token, name, arguments=None):
        response = self.mcp_post(client, token, 'tools/call', {'name': name, 'arguments': arguments or {}})
        self.assertEqual(response.status_code, 200)
        result = response.json()['result']
        self.assertIn('content', result)
        return result


class McpTestCase(McpRequestMixin, JobstatsTestCase):
    """Test the MCP endpoint at /mcp"""

    def test_requires_token(self):
        payload = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'})
        # An anonymous client is rejected, with the auth scheme named so
        # that a client stops trying to start an OAuth flow
        response = self.client.post('/mcp/', data=payload, content_type='application/json')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers.get('WWW-Authenticate'), 'Token')
        # A wrong token is rejected
        response = self.user_client.post('/mcp/', data=payload, content_type='application/json',
                                         HTTP_AUTHORIZATION='Token badtoken')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers.get('WWW-Authenticate'), 'Token')

    def test_expired_portal_token_rejected(self):
        # A portal token (one that has a label) that is older than
        # TOKEN_EXPIRE_DAYS is rejected, like on the REST API
        token = make_token(self.testuser, label='my script', portal_created=True,
                           expiry=timedelta(days=-1))
        response = self.mcp_post(self.client, token, 'initialize')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers.get('WWW-Authenticate'), 'Token')

    def test_last_used_updated_on_mcp_use(self):
        token, key = AuthToken.objects.create(user=self.testuser)
        response = self.mcp_post(self.client, key, 'initialize')
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(AuthToken.objects.get(digest=token.digest).last_used)

    def test_deactivated_user_token_rejected(self):
        # A token of a deactivated user is rejected, like on the REST
        # API, even before the token expires
        token = make_token(self.testuser)
        self.testuser.is_active = False
        self.testuser.save()
        response = self.mcp_post(self.client, token, 'initialize')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers.get('WWW-Authenticate'), 'Token')

    def test_get_not_allowed(self):
        token = make_token(self.testuser)
        response = self.client.get('/mcp/', HTTP_AUTHORIZATION='Token {}'.format(token))
        self.assertEqual(response.status_code, 405)

    def test_initialize(self):
        token = make_token(self.testuser)
        response = self.mcp_post(self.client, token, 'initialize')
        self.assertEqual(response.status_code, 200)
        result = response.json()['result']
        self.assertEqual(result['serverInfo']['name'], 'userportal')
        self.assertIn('protocolVersion', result)

    def test_initialize_negotiates_protocol_version(self):
        # The server must answer with a protocol version the client knows,
        # otherwise the client aborts the connection and falls back to
        # its own OAuth flow
        from mcp.types import DEFAULT_NEGOTIATED_VERSION
        token = make_token(self.testuser)
        response = self.mcp_post(self.client, token, 'initialize',
                                 {'protocolVersion': '2025-06-18'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['result']['protocolVersion'], '2025-06-18')
        # An unknown version falls back to the default negotiated version
        response = self.mcp_post(self.client, token, 'initialize',
                                 {'protocolVersion': '1999-01-01'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['result']['protocolVersion'], DEFAULT_NEGOTIATED_VERSION)

    def test_unknown_method(self):
        token = make_token(self.testuser)
        response = self.mcp_post(self.client, token, 'broken/method')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['error']['code'], -32601)

    def test_tools_list(self):
        # A staff user sees all the tools, the staff tools included
        token = make_token(self.testadmin)
        response = self.mcp_post(self.client, token, 'tools/list')
        self.assertEqual(response.status_code, 200)
        tools = response.json()['result']['tools']
        self.assertEqual([tool['name'] for tool in tools],
                         ['list_jobs', 'job_details', 'job_timeseries', 'user_summary', 'user_timeseries',
                          'top_compute', 'top_gpucompute', 'top_largemem', 'top_lustre'])

    def test_tools_list_staff_tools_hidden(self):
        # The staff tools are not listed for a regular user
        token = make_token(self.testuser)
        response = self.mcp_post(self.client, token, 'tools/list')
        self.assertEqual(response.status_code, 200)
        tools = [tool['name'] for tool in response.json()['result']['tools']]
        self.assertEqual(tools,
                         ['list_jobs', 'job_details', 'job_timeseries', 'user_summary', 'user_timeseries'])

    def test_list_jobs(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'list_jobs')
        self.assertFalse(result['isError'])
        data = json.loads(result['content'][0]['text'])
        self.assertIn(settings.TESTS_JOBSTATS[0][1], [job['job_id'] for job in data['jobs']])

    def test_list_jobs_other_user_forbidden(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'list_jobs', {'username': settings.TESTS_ADMIN})
        self.assertTrue(result['isError'])

    def test_list_jobs_staff(self):
        token = make_token(self.testadmin)
        result = self.mcp_tool_call(self.client, token, 'list_jobs', {'username': settings.TESTS_USER})
        self.assertFalse(result['isError'], result['content'][0]['text'])
        data = json.loads(result['content'][0]['text'])
        self.assertGreater(data['count'], 0)

    def test_job_details(self):
        token = make_token(self.testuser)
        username, jobid = settings.TESTS_JOBSTATS[0]
        result = self.mcp_tool_call(self.client, token, 'job_details',
                                    {'username': username, 'job_id': str(jobid)})
        self.assertFalse(result['isError'], result['content'][0]['text'])
        data = json.loads(result['content'][0]['text'])
        self.assertEqual(data['job_id'], jobid)
        self.assertIn('metrics', data)
        self.assertIn('comments', data)
        # gpu_power is the job average power in watts, above the GPU idle power
        gpu_power = data['metrics'].get('gpu_power')
        self.assertIsNotNone(gpu_power)
        self.assertGreaterEqual(gpu_power, GPU_IDLE_POWER[data['gpu_type']])

    def test_job_details_forbidden(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'job_details',
                                    {'username': settings.TESTS_ADMIN, 'job_id': '1'})
        self.assertTrue(result['isError'])

    def test_tool_returns_error_when_prometheus_is_down(self):
        # Prometheus down: the tool answers a structured error result,
        # like the portal answers a 503, instead of failing the request
        token = make_token(self.testuser)
        username, jobid = settings.TESTS_JOBSTATS[0]
        with patch('userportal.common.PrometheusConnect.custom_query',
                   side_effect=ConnectionError('Connection refused')), \
             patch('userportal.common.PrometheusConnect.custom_query_range',
                   side_effect=ConnectionError('Connection refused')):
            result = self.mcp_tool_call(self.client, token, 'job_details',
                                        {'username': username, 'job_id': str(jobid)})
        self.assertTrue(result['isError'])
        self.assertIn('temporarily unavailable', result['content'][0]['text'])

    def test_job_timeseries(self):
        token = make_token(self.testuser)
        username, jobid = settings.TESTS_JOBSTATS[0]
        result = self.mcp_tool_call(self.client, token, 'job_timeseries',
                                    {'username': username, 'job_id': str(jobid), 'metric': 'cpu'})
        self.assertFalse(result['isError'], result['content'][0]['text'])
        data = json.loads(result['content'][0]['text'])
        self.assertIn('data', data)
        self.assertIn('layout', data)

    def test_user_summary(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'user_summary')
        self.assertFalse(result['isError'], result['content'][0]['text'])
        data = json.loads(result['content'][0]['text'])
        self.assertEqual(data['username'], settings.TESTS_USER)

    def test_user_timeseries(self):
        token = make_token(self.testuser)
        for metric in ['cpu', 'mem', 'lustre_mdt', 'lustre_ost', 'gpu_utilization', 'gpu_power']:
            result = self.mcp_tool_call(self.client, token, 'user_timeseries',
                                        {'username': settings.TESTS_USER, 'metric': metric})
            self.assertFalse(result['isError'], result['content'][0]['text'])
            data = json.loads(result['content'][0]['text'])
            self.assertIn('data', data)
            self.assertIn('layout', data)

    def test_user_timeseries_unknown_metric(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'user_timeseries',
                                    {'username': settings.TESTS_USER, 'metric': 'disk_iops'})
        self.assertTrue(result['isError'])

    def test_user_timeseries_other_user_forbidden(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'user_timeseries',
                                    {'username': settings.TESTS_ADMIN, 'metric': 'cpu'})
        self.assertTrue(result['isError'])

    def test_user_timeseries_staff(self):
        token = make_token(self.testadmin)
        result = self.mcp_tool_call(self.client, token, 'user_timeseries',
                                    {'username': settings.TESTS_USER, 'metric': 'cpu'})
        self.assertFalse(result['isError'], result['content'][0]['text'])

    def test_top_compute(self):
        # The fixture Prometheus data is older than the instant query
        # lookback window, so the top list is empty: the computation of
        # a row is tested in top.tests
        token = make_token(self.testadmin)
        result = self.mcp_tool_call(self.client, token, 'top_compute')
        self.assertFalse(result['isError'], result['content'][0]['text'])
        data = json.loads(result['content'][0]['text'])
        self.assertEqual(data['cpu_users'], [])

    def test_top_compute_forbidden(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'top_compute')
        self.assertTrue(result['isError'])

    def test_top_gpucompute(self):
        token = make_token(self.testadmin)
        result = self.mcp_tool_call(self.client, token, 'top_gpucompute')
        self.assertFalse(result['isError'], result['content'][0]['text'])
        data = json.loads(result['content'][0]['text'])
        self.assertEqual(data['gpu_users'], [])

    def test_top_gpucompute_forbidden(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'top_gpucompute')
        self.assertTrue(result['isError'])

    def test_top_largemem(self):
        # The fixture has no job on a large partition: the list is empty
        token = make_token(self.testadmin)
        result = self.mcp_tool_call(self.client, token, 'top_largemem')
        self.assertFalse(result['isError'], result['content'][0]['text'])
        data = json.loads(result['content'][0]['text'])
        self.assertEqual(data['jobs'], [])

    def test_top_largemem_forbidden(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'top_largemem')
        self.assertTrue(result['isError'])

    def test_top_lustre(self):
        token = make_token(self.testadmin)
        result = self.mcp_tool_call(self.client, token, 'top_lustre',
                                    {'fs': settings.LUSTRE_FS_NAMES[0]})
        self.assertFalse(result['isError'], result['content'][0]['text'])
        data = json.loads(result['content'][0]['text'])
        self.assertEqual(data['fs'], settings.LUSTRE_FS_NAMES[0])
        for key in ['mdt', 'ost']:
            self.assertIn('data', data[key])
            self.assertIn('layout', data[key])

    def test_top_lustre_unknown_fs(self):
        token = make_token(self.testadmin)
        result = self.mcp_tool_call(self.client, token, 'top_lustre', {'fs': 'not-a-fs'})
        self.assertTrue(result['isError'])

    def test_top_lustre_forbidden(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'top_lustre',
                                    {'fs': settings.LUSTRE_FS_NAMES[0]})
        self.assertTrue(result['isError'])

    def test_top_lustre_hidden_without_lustre_exporter(self):
        # The top_lustre tool is only exposed when the lustre exporter
        # is installed
        with self.settings(EXPORTER_INSTALLED=['slurm_exporter']):
            token = make_token(self.testadmin)
            response = self.mcp_post(self.client, token, 'tools/list')
            tools = [tool['name'] for tool in response.json()['result']['tools']]
            self.assertNotIn('top_lustre', tools)
            result = self.mcp_tool_call(self.client, token, 'top_lustre',
                                        {'fs': 'fs1'})
            self.assertTrue(result['isError'])

    def test_top_lustre_absent_without_lustre(self):
        # On a cluster without Lustre, LUSTRE_FS_NAMES is not iterable.
        # The endpoint must not touch it when the lustre exporter is not
        # installed: listing the tools and calling top_lustre must not fail.
        with self.settings(EXPORTER_INSTALLED=['slurm_exporter'], LUSTRE_FS_NAMES=None):
            token = make_token(self.testadmin)
            response = self.mcp_post(self.client, token, 'tools/list')
            self.assertEqual(response.status_code, 200)
            tools = {tool['name']: tool for tool in response.json()['result']['tools']}
            self.assertNotIn('top_lustre', tools)
            for name in ['job_timeseries', 'user_timeseries']:
                description = tools[name]['inputSchema']['properties']['metric']['description']
                self.assertNotIn('lustre', description)
            result = self.mcp_tool_call(self.client, token, 'top_lustre', {'fs': 'fs1'})
            self.assertTrue(result['isError'])
            self.assertIn('The Lustre exporter is not installed', result['content'][0]['text'])

    def test_job_timeseries_lustre_without_exporter(self):
        # The lustre metrics are rejected, like on the portal page where
        # the lustre graphs are hidden, when the lustre exporter is not
        # installed
        with self.settings(EXPORTER_INSTALLED=['slurm_exporter']):
            token = make_token(self.testadmin)
            username, jobid = settings.TESTS_JOBSTATS[0]
            result = self.mcp_tool_call(self.client, token, 'job_timeseries',
                                        {'username': username, 'job_id': str(jobid), 'metric': 'lustre_mdt'})
            self.assertTrue(result['isError'])
            # The other metrics are still available
            result = self.mcp_tool_call(self.client, token, 'job_timeseries',
                                        {'username': username, 'job_id': str(jobid), 'metric': 'cpu'})
            self.assertFalse(result['isError'], result['content'][0]['text'])

    def test_user_timeseries_lustre_without_exporter(self):
        with self.settings(EXPORTER_INSTALLED=['slurm_exporter']):
            token = make_token(self.testadmin)
            result = self.mcp_tool_call(self.client, token, 'user_timeseries',
                                        {'username': settings.TESTS_USER, 'metric': 'lustre_ost'})
            self.assertTrue(result['isError'])
            result = self.mcp_tool_call(self.client, token, 'user_timeseries',
                                        {'username': settings.TESTS_USER, 'metric': 'cpu'})
            self.assertFalse(result['isError'], result['content'][0]['text'])

    def test_timeseries_metrics_without_lustre_exporter(self):
        # The lustre metrics are not advertised in the tool descriptions
        # when the lustre exporter is not installed
        with self.settings(EXPORTER_INSTALLED=['slurm_exporter']):
            token = make_token(self.testadmin)
            response = self.mcp_post(self.client, token, 'tools/list')
            tools = {tool['name']: tool for tool in response.json()['result']['tools']}
            for name in ['job_timeseries', 'user_timeseries']:
                description = tools[name]['inputSchema']['properties']['metric']['description']
                self.assertNotIn('lustre', description)

    def test_timeseries_metrics_with_lustre_exporter(self):
        token = make_token(self.testadmin)
        response = self.mcp_post(self.client, token, 'tools/list')
        tools = {tool['name']: tool for tool in response.json()['result']['tools']}
        for name in ['job_timeseries', 'user_timeseries']:
            description = tools[name]['inputSchema']['properties']['metric']['description']
            self.assertIn('lustre_mdt', description)

    def test_token_on_rest_api(self):
        # The API token also authenticates the REST API
        token = make_token(self.testuser)
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(token))
        self.assertEqual(response.status_code, 200)
        self.assertJSONKeys(response, ['draw', 'recordsTotal', 'recordsFiltered', 'data'])

    def test_mcp_batch_too_large(self):
        # A batch is limited to 10 requests
        token = make_token(self.testuser)
        batch = [{'jsonrpc': '2.0', 'id': i, 'method': 'ping'} for i in range(11)]
        response = self.client.post('/mcp/', data=json.dumps(batch),
                                    content_type='application/json',
                                    HTTP_AUTHORIZATION='Token {}'.format(token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['error']['code'], -32600)

    def test_mcp_body_too_large(self):
        # A body larger than 1 MB is rejected
        token = make_token(self.testuser)
        body = '[' + 'null' * (1024 * 1024) + ']'
        response = self.client.post('/mcp/', data=body,
                                    content_type='application/json',
                                    HTTP_AUTHORIZATION='Token {}'.format(token))
        self.assertEqual(response.status_code, 413)

    def test_mcp_invalid_params(self):
        token = make_token(self.testuser)
        response = self.mcp_post(self.client, token, 'tools/call', params=['list_jobs'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['error']['code'], -32602)

    def test_mcp_invalid_arguments(self):
        token = make_token(self.testuser)
        response = self.mcp_post(self.client, token, 'tools/call',
                                 {'name': 'list_jobs', 'arguments': ['PENDING']})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['error']['code'], -32602)

    def test_list_jobs_state_must_be_string(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'list_jobs', {'state': ['PENDING']})
        self.assertTrue(result['isError'])

    def test_job_details_range_too_large(self):
        # A range of job ids wider than the limit is rejected
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'job_details',
                                    {'username': settings.TESTS_USER, 'job_id': '1-999999999999'})
        self.assertTrue(result['isError'])


# These tests create and delete a job in the slurm database.
# The slurm account of the development flow is read-only, so the
# tests run only against the writable fixture database of the
# fixture test stack (CI_TESTS).
@skipUnless(os.environ.get('CI_TESTS'), 'needs the fixture test stack')
class ApiAccessControlTestCase(McpRequestMixin, CustomTestCase):
    """A user must not be able to fetch another user's information through the API"""

    OTHER_JOB_ID = 999999

    def tearDown(self):
        # The slurm fixture database is shared by all the tests, so
        # remove the job that the tests create
        JobTable.objects.using('slurm').filter(id_job=self.OTHER_JOB_ID).delete()
        super().tearDown()

    def create_other_user_job(self):
        # A job owned by the other user (admin): if the API leaks
        # another user's information, this job shows up in the results.
        # .using('slurm') targets the slurm alias explicitly, because
        # the database router does not route ORM writes to it
        assoc = AssocTable.objects.get(user=settings.TESTS_ADMIN)
        now = 1799000000
        JobTable.objects.using('slurm').create(
            mod_time=now, deleted=0, account=assoc.acct,
            array_max_tasks=1, array_task_pending=0, cpus_req=1,
            derived_ec=0, exit_code=0, flags=0,
            job_name='other-user-job', id_assoc=assoc,
            id_array_job=0, id_array_task=0, id_job=self.OTHER_JOB_ID,
            id_qos=1, id_resv=0, id_wckey=0,
            id_user=username_to_uid(settings.TESTS_ADMIN), id_group=0,
            kill_requid=0, state_reason_prev=0, mem_req=0,
            nodes_alloc=1, partition='main', priority=0,
            state=JobTable.StatesJob.COMPLETE.value,
            timelimit=3600, time_submit=now, time_eligible=now,
            time_start=now + 36, time_end=now + 36,
            time_suspended=0, gres_used='', wckey='',
            work_dir='/home/admin', tres_alloc='', tres_req='')

    def assert_own_jobs_only(self, response):
        self.assertEqual(response.status_code, 200)
        jobs = response.json()['results']
        self.assertNotIn(self.OTHER_JOB_ID, [job['id_job'] for job in jobs])
        for job in jobs:
            self.assertEqual(job['username'], settings.TESTS_USER)

    def test_rest_api_user_cannot_fetch_other_user_jobs(self):
        self.create_other_user_job()
        # The username filter is staff-only: a regular user only
        # gets their own jobs
        self.assert_own_jobs_only(self.user_client.get(
            '/api/jobs/?format=json&username={}'.format(settings.TESTS_ADMIN)))
        # The other user's account cannot be read either
        assoc = AssocTable.objects.get(user=settings.TESTS_ADMIN)
        self.assert_own_jobs_only(self.user_client.get(
            '/api/jobs/?format=json&account={}'.format(assoc.acct)))

    def test_mcp_user_cannot_fetch_other_user_info(self):
        token = make_token(self.testuser)
        result = self.mcp_tool_call(self.client, token, 'list_jobs',
                                    {'username': settings.TESTS_ADMIN})
        self.assertTrue(result['isError'])
        result = self.mcp_tool_call(self.client, token, 'user_summary',
                                    {'username': settings.TESTS_ADMIN})
        self.assertTrue(result['isError'])


# tests run only against the writable fixture database of the
# fixture test stack (CI_TESTS).
@skipUnless(os.environ.get('CI_TESTS'), 'needs the fixture test stack')
class JobStateFilterTestCase(CustomTestCase):
    """The status filter of the jobstats page selects the states by
    their display name in /api/jobs/?format=datatables&status=..., so
    the names must match the choices of the state field."""

    JOB_PENDING = 999101
    JOB_RUNNING = 999102
    JOB_TIMEOUT = 999103

    def setUp(self):
        super().setUp()
        self.create_job(self.JOB_PENDING, JobTable.StatesJob.PENDING.value)
        self.create_job(self.JOB_RUNNING, JobTable.StatesJob.RUNNING.value)
        self.create_job(self.JOB_TIMEOUT, JobTable.StatesJob.TIMEOUT.value)

    def tearDown(self):
        # The slurm fixture database is shared by all the tests, so
        # remove the jobs that the tests create
        JobTable.objects.using('slurm').filter(id_job__in=[
            self.JOB_PENDING, self.JOB_RUNNING, self.JOB_TIMEOUT]).delete()
        super().tearDown()

    def create_job(self, job_id, state):
        # .using('slurm') targets the slurm alias explicitly, because
        # the database router does not route ORM writes to it
        assoc = AssocTable.objects.get(user=settings.TESTS_USER)
        now = 1799000000
        JobTable.objects.using('slurm').create(
            mod_time=now, deleted=0, account=assoc.acct,
            array_max_tasks=1, array_task_pending=0, cpus_req=1,
            derived_ec=0, exit_code=0, flags=0,
            job_name='state-filter-job', id_assoc=assoc,
            id_array_job=0, id_array_task=0, id_job=job_id,
            id_qos=1, id_resv=0, id_wckey=0,
            id_user=username_to_uid(settings.TESTS_USER), id_group=0,
            kill_requid=0, state_reason_prev=0, mem_req=0,
            nodelist='compute1', nodes_alloc=1, partition='main',
            priority=0,
            state=state,
            timelimit=3600, time_submit=now, time_eligible=now,
            time_start=now + 36, time_end=now + 36,
            time_suspended=0, gres_used='', wckey='',
            work_dir='/home/{}'.format(settings.TESTS_USER),
            tres_alloc='', tres_req='')

    def filter_jobs(self, status):
        # The same request the DataTables filter of the jobstats page
        # sends when the user selects statuses
        response = self.user_client.get(
            '/api/jobs/?format=datatables&status={}'.format(status))
        self.assertEqual(response.status_code, 200)
        jobs = response.json()['data']
        for job in jobs:
            self.assertEqual(job['username'], settings.TESTS_USER)
        return jobs

    def assert_job_ids(self, jobs, expected):
        self.assertEqual({job['id_job'] for job in jobs}, expected)

    def test_filter_single_state(self):
        jobs = self.filter_jobs('Pending')
        self.assert_job_ids(jobs, {self.JOB_PENDING})
        self.assertEqual({job['get_state_display'] for job in jobs},
                         {'Pending'})

    def test_filter_multiple_states(self):
        jobs = self.filter_jobs('Pending,Timeout')
        self.assert_job_ids(jobs, {self.JOB_PENDING, self.JOB_TIMEOUT})

    def test_filter_includes_fixture_jobs(self):
        # The fixture database has a running job (id 3) and two
        # completed jobs (ids 1 and 2) of the test user
        jobs = self.filter_jobs('Running')
        self.assert_job_ids(jobs, {3, self.JOB_RUNNING})
        jobs = self.filter_jobs('Complete')
        self.assert_job_ids(jobs, {1, 2})

    def test_filter_state_without_jobs_is_empty(self):
        # valid states with no job in the fixture database
        self.assert_job_ids(self.filter_jobs('OOM'), set())
        self.assert_job_ids(self.filter_jobs('Deadline'), set())

    def test_filter_unknown_state_is_empty(self):
        self.assert_job_ids(self.filter_jobs('NotAState'), set())
