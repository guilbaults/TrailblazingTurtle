import io
import re
import shlex
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from knox.crypto import hash_token

from tests.tests import CustomTestCase
from tokens.models import AuthToken


class ApiTokensTestCase(CustomTestCase):
    def test_anonymous_user(self):
        # An anonymous user should be redirected to the login page
        response = self.client.get('/secure/api-access/')
        self.assertEqual(response.status_code, 302)

    def test_user_sees_empty_list(self):
        response = self.user_client.get('/secure/api-access/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'You have no API token yet.')
        # The page shows the MCP endpoint and the REST API URL
        self.assertContains(response, settings.BASE_URL + 'mcp/')
        self.assertContains(response, settings.BASE_URL + 'api/')

    def test_page_lists_mcp_tools(self):
        # The page lists the MCP tools, like the tools/list method of
        # the MCP endpoint
        response = self.user_client.get('/secure/api-access/')
        self.assertEqual(response.status_code, 200)
        for name in ['list_jobs', 'job_details', 'job_timeseries', 'user_summary', 'user_timeseries']:
            self.assertContains(response, name)

    def test_page_lists_staff_tools_only_to_staff(self):
        # The staff tools are not listed for a regular user
        response = self.user_client.get('/secure/api-access/')
        self.assertEqual(response.status_code, 200)
        for name in ['top_compute', 'top_gpucompute', 'top_largemem', 'top_lustre']:
            self.assertNotContains(response, name)
        # A staff user sees the staff tools
        response = self.admin_client.get('/secure/api-access/')
        self.assertEqual(response.status_code, 200)
        for name in ['top_compute', 'top_gpucompute', 'top_largemem', 'top_lustre']:
            self.assertContains(response, name)
        # The top_lustre tool is not listed when the lustre exporter is
        # not installed
        with self.settings(EXPORTER_INSTALLED=['slurm_exporter']):
            response = self.admin_client.get('/secure/api-access/')
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, 'top_lustre')

    def test_user_creates_token(self):
        # The full key is shown once, right after creation
        response = self.user_client.post('/secure/api-access/', {'action': 'create', 'label': 'my script'})
        self.assertEqual(response.status_code, 200)
        token = AuthToken.objects.get(user=self.testuser)
        # The key is a 64 character hexadecimal string, only shown in the
        # input of the creation page. The database only stores its hash
        full_key = re.search(rb'value="([a-f0-9]{64})"', response.content).group(1).decode()
        self.assertTrue(full_key.startswith(token.token_key))
        self.assertEqual(token.label, 'my script')
        self.assertTrue(token.portal_created)
        # The token expires TOKEN_EXPIRE_DAYS after its creation
        self.assertAlmostEqual((token.expiry - token.created).total_seconds(),
                               settings.TOKEN_EXPIRE_DAYS * 86400, places=1)

        # The list view never shows the key
        response = self.user_client.get('/secure/api-access/')
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, full_key)

    def test_user_creates_token_with_long_label(self):
        # A label longer than 200 characters is truncated
        response = self.user_client.post('/secure/api-access/', {'action': 'create', 'label': 'a' * 300})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(AuthToken.objects.get(user=self.testuser).label), 200)

    def test_user_creates_multiple_tokens(self):
        # A user can have several tokens, all of them working on the API
        keys = []
        for label in ('my script', 'my mcp client'):
            response = self.user_client.post('/secure/api-access/', {'action': 'create', 'label': label})
            self.assertEqual(response.status_code, 200)
            keys.append(re.search(rb'value="([a-f0-9]{64})"', response.content).group(1).decode())
        self.assertEqual(AuthToken.objects.filter(user=self.testuser).count(), 2)
        for key in keys:
            response = self.client.get('/api/jobs/?format=datatables',
                                       HTTP_AUTHORIZATION='Token {}'.format(key))
            self.assertEqual(response.status_code, 200)

    def test_token_list_sorted_by_last_used(self):
        # The most recently used token comes first. A token that was
        # never used comes last
        _, used = AuthToken.objects.create(user=self.testuser, label='used token')
        AuthToken.objects.create(user=self.testuser, label='unused token')
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(used))
        self.assertEqual(response.status_code, 200)
        response = self.user_client.get('/secure/api-access/')
        content = response.content
        self.assertLess(content.index(b'used token'), content.index(b'unused token'))

    def test_token_works_on_api(self):
        token, key = AuthToken.objects.create(user=self.testuser)
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(key))
        self.assertEqual(response.status_code, 200)
        self.assertJSONKeys(response, ['draw', 'recordsTotal', 'recordsFiltered', 'data'])

    def test_expired_portal_token_rejected(self):
        # A token that is created from the portal (it has a label with an
        # expiry date) stops working after that date
        _, key = AuthToken.objects.create(user=self.testuser,
                                          label='my script', portal_created=True,
                                          expiry=timedelta(days=-1))
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(key))
        self.assertEqual(response.status_code, 401)

    def test_unexpired_portal_token_valid(self):
        # A portal token whose expiry date is in the future still works
        _, key = AuthToken.objects.create(user=self.testuser,
                                          label='my script', portal_created=True,
                                          expiry=timedelta(days=1))
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(key))
        self.assertEqual(response.status_code, 200)

    def test_last_used_updated_on_api_use(self):
        token, key = AuthToken.objects.create(user=self.testuser)
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(key))
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(AuthToken.objects.get(digest=token.digest).last_used)

    def test_unlabeled_token_does_not_expire(self):
        # A token that is created outside of the portal (for example
        # from the Django admin, used by a jobscript) has no expiry date:
        # it stays valid without limit
        token, key = AuthToken.objects.create(user=self.testuser)
        self.assertIsNone(token.expiry)
        AuthToken.objects.filter(digest=token.digest).update(
            created=token.created - timedelta(days=settings.TOKEN_EXPIRE_DAYS + 1))
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(key))
        self.assertEqual(response.status_code, 200)
        self.assertJSONKeys(response, ['draw', 'recordsTotal', 'recordsFiltered', 'data'])

    def test_user_cannot_delete_other_token(self):
        other_token, _ = AuthToken.objects.create(user=self.testadmin)
        response = self.user_client.post('/secure/api-access/',
                                         {'action': 'delete', 'token_digest': other_token.digest})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(AuthToken.objects.filter(digest=other_token.digest).exists())

    def test_user_deletes_own_token(self):
        token, _ = AuthToken.objects.create(user=self.testuser)
        response = self.user_client.post('/secure/api-access/',
                                         {'action': 'delete', 'token_digest': token.digest})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AuthToken.objects.filter(digest=token.digest).exists())

    def test_admin_sees_all_tokens(self):
        AuthToken.objects.create(user=self.testuser, label='my script')
        response = self.admin_client.get('/admin/tokens/authtoken/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'my script')


class DocumentedTokenCommandTestCase(CustomTestCase):
    def test_documented_token_command_works(self):
        # The token command documented in install.md creates a working
        # token. The test extracts the command from the documentation,
        # so a change of the token model breaks the documented command
        # before it reaches the administrator
        doc = Path(__file__).resolve().parents[1] / 'docs' / 'install.md'
        blocks = re.findall(r'```\n(.*?)```', doc.read_text(), re.S)
        command = [block for block in blocks if 'manage.py runscript' in block]
        self.assertEqual(len(command), 1)
        match = re.search(r'python manage\.py runscript (\S+) --script-args (.+)', command[0])
        self.assertIsNotNone(match)
        script_name = match.group(1)
        script_args = shlex.split(match.group(2))
        username_args = [arg for arg in script_args if arg.startswith('username=')]
        self.assertEqual(len(username_args), 1)
        username = username_args[0].split('=', 1)[1]
        get_user_model().objects.create_superuser(username=username, password='password')

        out = io.StringIO()
        with redirect_stdout(out):
            call_command('runscript', script_name, '--script-args', *script_args)
        output = out.getvalue()

        # The command prints the key once, the database stores its hash
        keys = re.findall(r'[a-f0-9]{64}', output)
        self.assertEqual(len(keys), 1)
        token = AuthToken.objects.get(user__username=username)
        self.assertTrue(keys[0].startswith(token.token_key))
        self.assertEqual(hash_token(keys[0]), token.digest)
        # A token created outside of the portal has no expiry date
        self.assertIsNone(token.expiry)
        # The printed key works on the API
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(keys[0]))
        self.assertEqual(response.status_code, 200)
