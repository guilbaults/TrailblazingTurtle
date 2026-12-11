from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from tests.tests import CustomTestCase
from tokens.models import Token
from tokens.models import TokenInfo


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

    def test_user_creates_token(self):
        # The full key is shown once, right after creation
        response = self.user_client.post('/secure/api-access/', {'action': 'create', 'label': 'my script'})
        self.assertEqual(response.status_code, 200)
        token = Token.objects.get(user=self.testuser)
        self.assertContains(response, token.key)
        token_info = TokenInfo.objects.get(token=token)
        self.assertEqual(token_info.label, 'my script')
        self.assertTrue(token_info.portal_created)
        # The token expires TOKEN_EXPIRE_DAYS after its creation
        self.assertAlmostEqual((token_info.expires - token.created).total_seconds(),
                               settings.TOKEN_EXPIRE_DAYS * 86400, places=1)

        # The list view only shows the last four characters
        response = self.user_client.get('/secure/api-access/')
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, token.key)
        self.assertContains(response, token.key[-4:])

    def test_user_creates_token_with_long_label(self):
        # A label longer than 200 characters is truncated
        response = self.user_client.post('/secure/api-access/', {'action': 'create', 'label': 'a' * 300})
        self.assertEqual(response.status_code, 200)
        token = Token.objects.get(user=self.testuser)
        self.assertEqual(len(TokenInfo.objects.get(token=token).label), 200)

    def test_user_creates_multiple_tokens(self):
        # A user can have several tokens, all of them working on the API
        for label in ('my script', 'my mcp client'):
            response = self.user_client.post('/secure/api-access/', {'action': 'create', 'label': label})
            self.assertEqual(response.status_code, 200)
        tokens = Token.objects.filter(user=self.testuser)
        self.assertEqual(tokens.count(), 2)
        for token in tokens:
            response = self.client.get('/api/jobs/?format=datatables',
                                       HTTP_AUTHORIZATION='Token {}'.format(token.key))
            self.assertEqual(response.status_code, 200)

    def test_token_works_on_api(self):
        token = Token.objects.create(user=self.testuser)
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(token.key))
        self.assertEqual(response.status_code, 200)
        self.assertJSONKeys(response, ['draw', 'recordsTotal', 'recordsFiltered', 'data'])

    def test_expired_portal_token_rejected(self):
        # A token that is created from the portal (it has a label with an
        # expiry date) stops working after that date
        token = Token.objects.create(user=self.testuser)
        TokenInfo.objects.create(token=token, label='my script', portal_created=True,
                                 expires=timezone.now() - timedelta(days=1))
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(token.key))
        self.assertEqual(response.status_code, 401)

    def test_unexpired_portal_token_valid(self):
        # A portal token whose expiry date is in the future still works
        token = Token.objects.create(user=self.testuser)
        TokenInfo.objects.create(token=token, label='my script', portal_created=True,
                                 expires=timezone.now() + timedelta(days=1))
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(token.key))
        self.assertEqual(response.status_code, 200)

    def test_last_used_updated_on_api_use(self):
        token = Token.objects.create(user=self.testuser)
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(token.key))
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(TokenInfo.objects.get(token=token).last_used)

    def test_unlabeled_token_does_not_expire(self):
        # A token that is created outside of the portal (for example
        # from the Django admin, used by a jobscript) has no label:
        # it stays valid without limit
        token = Token.objects.create(user=self.testuser)
        Token.objects.filter(key=token.key).update(
            created=timezone.now() - timedelta(days=settings.TOKEN_EXPIRE_DAYS + 1))
        response = self.client.get('/api/jobs/?format=datatables',
                                   HTTP_AUTHORIZATION='Token {}'.format(token.key))
        self.assertEqual(response.status_code, 200)
        self.assertJSONKeys(response, ['draw', 'recordsTotal', 'recordsFiltered', 'data'])

    def test_user_cannot_delete_other_token(self):
        other_token = Token.objects.create(user=self.testadmin)
        other_token_info = TokenInfo.objects.create(token=other_token, label='my script')
        response = self.user_client.post('/secure/api-access/', {'action': 'delete', 'tokeninfo_id': other_token_info.id})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Token.objects.filter(key=other_token.key).exists())

    def test_user_deletes_own_token(self):
        token = Token.objects.create(user=self.testuser)
        token_info = TokenInfo.objects.create(token=token, label='my script')
        response = self.user_client.post('/secure/api-access/', {'action': 'delete', 'tokeninfo_id': token_info.id})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Token.objects.filter(key=token.key).exists())
        self.assertFalse(TokenInfo.objects.filter(token=token).exists())

    def test_admin_sees_all_tokens(self):
        token = Token.objects.create(user=self.testuser)
        TokenInfo.objects.create(token=token, label='my script')
        response = self.admin_client.get('/admin/tokens/token/')
        self.assertEqual(response.status_code, 200)
        # The key column is masked in the list display
        # (the token key is the primary key of the model, so it is
        # unavoidable in the URL of the change link)
        self.assertContains(response, token.key[:8] + '…')
        self.assertContains(response, 'my script')
