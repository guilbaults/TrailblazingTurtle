# Overrides for the local fixture test stack (tests/run-tests.sh).
#
# tests/run-tests.sh copies this file to userportal/local.py.
# userportal/common.py star-imports that file when it exists
# (see the bottom of common.py).
# The file replaces the LDAP dependent helpers with static values.
# The values match the fixture data in
# tests/fixtures/slurmdb/data.sql.
#
# The fixture users and their uid (slurm user_table convention):
#   user01 -> 1001
#   admin  -> 1002

UID_TO_USERNAME = {1001: 'user01', 1002: 'admin'}
USERNAME_TO_UID = {username: uid for uid, username in UID_TO_USERNAME.items()}


def username_to_uid(username):
    return USERNAME_TO_UID.get(username, 1001)


def uid_to_username(uid):
    return UID_TO_USERNAME.get(uid, 'unknown')


def compute_allocations_by_user(username):
    if username in USERNAME_TO_UID:
        return [{'name': 'def-user01_cpu', 'cpu': 1}]
    return []


def compute_allocations_by_account(account):
    if account == 'def-user01':
        return [{'name': 'def-user01_cpu', 'cpu': 1}]
    return []


def storage_allocations(username):
    return [
        {'name': username, 'type': 'home', 'quota_bytes': 50 * 1024 ** 3, 'quota_inodes': 500000},
        {'name': username, 'type': 'scratch', 'quota_bytes': 20 * 1024 ** 4, 'quota_inodes': 1000000},
    ]


class LdapAllocation:
    # Stand-in for the LDAP model. The account_or_staff decorator
    # works with it without an LDAP server.
    # The fixture users belong to the 'def' allocation.
    # The class rejects every other request.
    class DoesNotExist(Exception):
        pass

    class _QuerySet:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def get(self):
            # account_or_staff looks up the allocation by the account
            # prefix before the first underscore.
            # 'def-user01_cpu' becomes 'def-user01'.
            if self.kwargs.get('name') != 'def-user01':
                raise LdapAllocation.DoesNotExist()
            if self.kwargs.get('members') not in USERNAME_TO_UID:
                raise LdapAllocation.DoesNotExist()
            return object()

    class objects:
        @staticmethod
        def filter(**kwargs):
            return LdapAllocation._QuerySet(**kwargs)
