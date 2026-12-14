from unittest import mock

from django.conf import settings
from tests.tests import CustomTestCase
import top.views as top_views


class TopTestCase(CustomTestCase):
    def test_compute_stats(self):
        # The rows of the top compute table, from the prometheus data
        queries = {
            'topk': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '8']}],
            'used_core': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '2']}],
            'allocated_memory': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '42']},
                                 {'metric': {'user': 'other', 'account': 'def-other'}, 'value': [None, '10']}],
            'max_memory': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '7']}],
        }

        def fake_query_last(query):
            for key, values in queries.items():
                if key in query:
                    return values
            raise AssertionError('Unexpected query: {}'.format(query))

        with mock.patch.object(top_views.prom, 'query_last', side_effect=fake_query_last):
            stats = top_views.compute_stats()

        # The user that is not in the topk query is dropped by a KeyError
        self.assertEqual(len(stats), 1)
        row = stats[0]
        self.assertEqual(row['user'], 'user01')
        self.assertEqual(row['account'], 'def-user01')
        self.assertEqual(row['cpu_asked'], 8.0)
        self.assertEqual(row['cpu_used'], 2.0)
        self.assertEqual(row['cpu_ratio'], 0.25)
        self.assertEqual(row['mem_asked'], 42.0)
        self.assertEqual(row['mem_max'], 7.0)
        self.assertEqual(row['mem_ratio'], 7.0 / 42.0)
        # The cpu ratio is below 0.75. The memory asked is below the
        # reasonable value per core, so there is no memory flag
        self.assertEqual(row['waste_badges'], [('danger', 'Cores')])
        self.assertFalse(row['note_flag'])

    def test_gpucompute_stats(self):
        queries = {
            'allocated_gpu': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '4']}],
            'used_gpu': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '3']}],
            'non_idle_gpu': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '1']}],
            'allocated_core': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '8']}],
            'used_core': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '2']}],
            'allocated_memory': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '42']}],
            'max_memory': [{'metric': {'user': 'user01', 'account': 'def-user01'}, 'value': [None, '7']}],
        }

        def fake_query_last(query):
            for key, values in queries.items():
                if key in query:
                    return values
            raise AssertionError('Unexpected query: {}'.format(query))

        with mock.patch.object(top_views.prom, 'query_last', side_effect=fake_query_last):
            stats = top_views.gpucompute_stats()

        self.assertEqual(len(stats), 1)
        row = stats[0]
        self.assertEqual(row['user'], 'user01')
        self.assertEqual(row['gpu_asked'], 4.0)
        self.assertEqual(row['gpu_util'], 3.0)
        self.assertEqual(row['gpu_used'], 1.0)
        self.assertEqual(row['gpu_ratio'], 0.75)
        self.assertEqual(row['cpu_ratio'], 0.25)

    def test_largemem_stats(self):
        # No job of the fixture is on a large partition
        self.assertEqual(top_views.largemem_stats(), [])

    def test_user_top(self):
        response = self.user_client.get('/secure/top/')
        self.assertEqual(response.status_code, 403)

    def test_admin_top(self):
        response = self.admin_client.get('/secure/top/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Computes')

    def test_top_compute(self):
        response = self.admin_client.get('/secure/top/compute/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Top compute users')
        self.assertContains(response, '<th scope="col">Allocated cores</th>')
        # Check there is a link to jobstats within the table
        self.assertContains(response, '/secure/jobstats/')

    def test_top_gpucompute(self):
        response = self.admin_client.get('/secure/top/gpucompute/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Top GPU compute users')
        self.assertContains(response, '<th scope="col">Allocated GPUs</th>')
        self.assertContains(response, '/secure/jobstats/')

    def test_top_largemem(self):
        response = self.admin_client.get('/secure/top/largemem/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Users on largemem')
        self.assertContains(response, '<th scope="col">Allocated cores</th>')
        self.assertContains(response, '/secure/jobstats/')

    def test_top_lustre(self):
        response = self.admin_client.get('/secure/top/lustre/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Top Lustre users')
        for fs in settings.LUSTRE_FS_NAMES:
            self.assertContains(response, '<h2>{fs}</h2>'.format(fs=fs))
            json_mdt = self.admin_client.get('/secure/top/lustre/graph/lustre_mdt/{fs}.json'.format(fs=fs))
            self.assertEqual(json_mdt.status_code, 200)
            self.assertJSONKeys(json_mdt, ['data', 'layout'])

            json_ost = self.admin_client.get('/secure/top/lustre/graph/lustre_ost/{fs}.json'.format(fs=fs))
            self.assertEqual(json_ost.status_code, 200)
            self.assertJSONKeys(json_ost, ['data', 'layout'])
